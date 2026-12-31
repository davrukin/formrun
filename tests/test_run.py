"""Unit and end-to-end tests for formrun.run and PEP 723 uv execution."""

from __future__ import annotations

import io
import json
import os
import shlex
import sys
from pathlib import Path

import pytest

from formrun.discover import discover_argparse
from formrun.run import (
    build_capture_command,
    build_script_command,
    format_command_preview,
    has_pep723_metadata,
    resolve_python,
    run_command,
)
from formrun.schema import Command, Param

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def test_has_pep723_metadata(tmp_path: Path) -> None:
    valid = tmp_path / "valid.py"
    valid.write_text(
        "# /// script\n# requires-python = '>=3.11'\n# dependencies = ['tomli-w>=1.0']\n# ///\nprint('hi')\n",
        encoding="utf-8",
    )
    assert has_pep723_metadata(valid) is True

    invalid_toml = tmp_path / "bad.py"
    invalid_toml.write_text(
        "# /// script\n# dependencies = [\n# ///\n",
        encoding="utf-8",
    )
    assert has_pep723_metadata(invalid_toml) is False

    plain = tmp_path / "plain.py"
    plain.write_text("import argparse\n", encoding="utf-8")
    assert has_pep723_metadata(plain) is False

    other_type = tmp_path / "other.py"
    other_type.write_text("# /// custom\n# foo = 'bar'\n# ///\n", encoding="utf-8")
    assert has_pep723_metadata(other_type) is False


def test_command_builder_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = tmp_path / "pep.py"
    script.write_text(
        "# /// script\n# dependencies = ['tomli-w>=1.0']\n# ///\nimport argparse\n",
        encoding="utf-8",
    )
    venv_py = tmp_path / ".venv" / "bin" / "python"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("", encoding="utf-8")
    os.chmod(venv_py, 0o755)
    helper = tmp_path / "capture_helper.py"
    out = tmp_path / "out.json"
    custom = tmp_path / "custom-py"

    # 1. Explicit --python wins over PEP 723 and .venv
    assert build_script_command(script, ["--a=1"], python=custom) == [
        str(custom),
        str(script.resolve()),
        "--a=1",
    ]
    assert build_capture_command(script, helper, out, python=custom) == [
        str(custom),
        str(helper),
        str(script.resolve()),
        str(out),
    ]

    # 2. PEP 723 wins over .venv when --python is omitted
    monkeypatch.setattr("formrun.run.shutil.which", lambda name: "/usr/bin/uv" if name == "uv" else None)
    assert build_script_command(script, ["--a=1"]) == [
        "/usr/bin/uv",
        "run",
        "--script",
        str(script.resolve()),
        "--a=1",
    ]
    assert build_capture_command(script, helper, out) == [
        "/usr/bin/uv",
        "run",
        "--no-project",
        "--isolated",
        "--with-requirements",
        str(script.resolve()),
        "python",
        str(helper),
        str(script.resolve()),
        str(out),
    ]

    # Missing uv raises RuntimeError
    monkeypatch.setattr("formrun.run.shutil.which", lambda _name: None)
    with pytest.raises(RuntimeError, match="uv"):
        build_script_command(script)

    # 3. Non-PEP-723 script uses adjacent .venv
    plain = tmp_path / "plain.py"
    plain.write_text("import argparse\n", encoding="utf-8")
    assert resolve_python(plain) == venv_py
    assert build_script_command(plain, ["--x=2"]) == [str(venv_py), str(plain.resolve()), "--x=2"]

    # 4. Fallback uses sys.executable
    elsewhere = tmp_path / "other" / "tool.py"
    elsewhere.parent.mkdir()
    elsewhere.write_text("", encoding="utf-8")
    assert build_script_command(elsewhere) == [sys.executable, str(elsewhere.resolve())]


def test_run_command_masks_secret_and_returns_exit_code(tmp_path: Path) -> None:
    out_file = tmp_path / "received.json"
    script = tmp_path / "echo_secret.py"
    script.write_text(
        "import argparse, json, sys\n"
        "from pathlib import Path\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--api-key')\n"
        "p.add_argument('--exit-code', type=int, default=0)\n"
        "ns = p.parse_args()\n"
        f"Path({str(out_file)!r}).write_text(json.dumps(vars(ns)), encoding='utf-8')\n"
        "sys.exit(ns.exit_code)\n",
        encoding="utf-8",
    )
    cmd = Command(
        name="echo_secret.py",
        params=[
            Param(dest="api_key", flags=["--api-key"], kind="secret"),
            Param(dest="exit_code", flags=["--exit-code"], kind="int", default=0),
        ],
    )

    preview = format_command_preview(script, cmd, {"api_key": "super-secret", "exit_code": 42})
    assert "super-secret" not in preview
    assert "--api-key=***" in preview

    buf = io.StringIO()
    rc_dry = run_command(
        script,
        cmd,
        {"api_key": "super-secret", "exit_code": 42},
        dry_run=True,
        stream=buf,
    )
    assert rc_dry == 0
    assert not out_file.exists()
    assert "super-secret" not in buf.getvalue()
    assert "--api-key=***" in buf.getvalue()

    buf2 = io.StringIO()
    rc = run_command(
        script,
        cmd,
        {"api_key": "super-secret", "exit_code": 42},
        dry_run=False,
        stream=buf2,
    )
    assert rc == 42
    assert "super-secret" not in buf2.getvalue()
    assert shlex.join([sys.executable, str(script.resolve()), "--api-key=***", "--exit-code=42"]) in buf2.getvalue()
    assert json.loads(out_file.read_text(encoding="utf-8")) == {
        "api_key": "super-secret",
        "exit_code": 42,
    }


def test_pep723_end_to_end_capture_and_run(tmp_path: Path) -> None:
    out_file = tmp_path / "pep_out.txt"
    script = tmp_path / "pep_app.py"
    script.write_text(
        "# /// script\n"
        "# requires-python = '>=3.11'\n"
        "# dependencies = ['tomli-w>=1.0']\n"
        "# ///\n"
        "import argparse\n"
        "from pathlib import Path\n"
        "import tomli_w\n"
        "p = argparse.ArgumentParser(prog='pep_app.py')\n"
        "p.add_argument('--label', default='ok')\n"
        "ns = p.parse_args()\n"
        f"Path({str(out_file)!r}).write_text(tomli_w.dumps({{'label': ns.label}}), encoding='utf-8')\n",
        encoding="utf-8",
    )

    cmd = discover_argparse(script)
    assert cmd is not None
    assert [p.dest for p in cmd.params] == ["label"]

    buf = io.StringIO()
    rc = run_command(script, cmd, {"label": "from-uv"}, stream=buf)
    assert rc == 0
    assert "uv" in buf.getvalue()
    assert out_file.read_text(encoding="utf-8").strip() == 'label = "from-uv"'
