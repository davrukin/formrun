"""Tests for AST import guard, interpreter resolution, and argparse capture."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from formrun.discover import (
    CaptureError,
    CaptureTimeoutError,
    discover_argparse,
    imports_argparse,
    resolve_python,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _by_dest(cmd) -> dict[str, object]:
    return {p.dest: p for p in cmd.params}


def test_capture_all_actions_schema() -> None:
    cmd = discover_argparse(FIXTURES_DIR / "all_actions.py")
    assert cmd is not None
    assert cmd.name == "all_actions.py"
    params = _by_dest(cmd)

    # Skipped actions
    assert "help" not in params
    assert "version" not in params
    assert "hidden" not in params

    # Tristates
    assert params["color"].kind == "tristate"
    assert params["color"].default is None
    assert params["color"].flags == ["--color", "--no-color"]
    assert params["strict"].kind == "tristate"
    assert params["strict"].default is True
    assert params["dry"].kind == "tristate"
    assert params["dry"].default is False

    # Flags
    for dest in ("flag", "cache", "speed"):
        assert params[dest].kind == "flag"
        assert params[dest].default is False
    assert params["cache"].flags == ["--no-cache"]

    # Count
    assert params["verbose"].kind == "count"
    assert params["verbose"].default == 0
    assert params["verbose"].flags == ["-v", "--verbose"]

    # Choice & multichoice
    assert params["format"].kind == "choice"
    assert params["format"].choices == ["json", "yaml", "toml"]
    assert params["format"].default == "json"

    assert params["features"].kind == "multichoice"
    assert params["features"].choices == ["a", "b", "c"]
    assert params["features"].nargs == "+"
    assert params["features"].repeat is False

    assert params["role"].kind == "multichoice"
    assert params["role"].choices == ["admin", "editor", "viewer"]
    assert params["role"].repeat is True

    # Secrets
    for dest in (
        "db_password",
        "ssh_passwd",
        "auth_token",
        "client_secret",
        "service_apikey",
        "openai_api_key",
    ):
        assert params[dest].kind == "secret", dest

    # Paths (including list of paths)
    for dest in (
        "config_item",
        "stream",
        "target_path",
        "data_file",
        "work_dir",
        "out_folder",
        "raw_input",
        "raw_output",
    ):
        assert params[dest].kind == "path", dest
        assert params[dest].is_multi is False, dest

    assert params["extra_paths"].kind == "path"
    assert params["extra_paths"].nargs == "+"
    assert params["extra_paths"].repeat is False
    assert params["extra_paths"].is_multi is True

    assert params["include_dir"].kind == "path"
    assert params["include_dir"].repeat is True
    assert params["include_dir"].is_multi is True

    # Numeric
    assert params["retries"].kind == "int"
    assert params["retries"].default == 3
    assert params["ratio"].kind == "float"
    assert params["ratio"].default == 0.5

    # Lists
    assert params["tag"].kind == "list"
    assert params["tag"].repeat is True
    assert params["items"].kind == "list"
    assert params["items"].repeat is True
    assert params["items"].nargs == "+"
    assert params["words"].kind == "list"
    assert params["words"].nargs == "+"
    assert params["coords"].kind == "float"
    assert params["coords"].nargs == 2
    assert params["coords"].is_multi is True

    # Text, short-only, suppressed default, non-JSON default, group
    assert params["name"].kind == "text"
    assert params["name"].default == "world"
    assert params["short_only"].kind == "text"
    assert params["short_only"].flags == ["-s"]
    assert params["suppressed_default"].default is None
    assert params["sentinel"].default == "<CustomSentinel>"
    assert params["user"].group == "Authentication"
    assert params["name"].group == ""

    # Positionals
    assert params["source"].is_positional is True
    assert params["source"].required is True
    assert params["destination"].is_positional is True
    assert params["destination"].required is False
    assert params["destination"].nargs == "?"
    assert params["destination"].default == "out.txt"


def test_capture_exclusive_groups_and_parse_known_args() -> None:
    cmd = discover_argparse(FIXTURES_DIR / "exclusive_group.py")
    assert cmd is not None
    assert cmd.exclusive == [["json", "yaml"], ["id", "name"]]


def test_capture_subcommands_aliases_and_nesting() -> None:
    cmd = discover_argparse(FIXTURES_DIR / "subcommands.py")
    assert cmd is not None
    sub_names = [s.name for s in cmd.subcommands]
    # Alias 'd' deduplicated and SUPPRESS-described 'internal' skipped.
    assert sub_names == ["build", "deploy", "db"]
    db = next(s for s in cmd.subcommands if s.name == "db")
    assert [s.name for s in db.subcommands] == ["migrate", "seed"]


def test_capture_parse_intermixed_args() -> None:
    cmd = discover_argparse(FIXTURES_DIR / "paths_and_dashes.py")
    assert cmd is not None
    params = _by_dest(cmd)
    assert params["input_file"].kind == "path"
    assert params["extra_files"].kind == "path"
    assert params["extra_files"].nargs == "+"
    assert params["attach"].kind == "list"
    assert params["attach"].repeat is True
    assert params["dest_path"].is_positional is True
    assert params["dest_path"].kind == "path"


def test_capture_prints_on_import_and_except_exception() -> None:
    cmd = discover_argparse(FIXTURES_DIR / "prints_on_import.py")
    assert cmd is not None
    params = _by_dest(cmd)
    assert set(params) == {"greeting", "count"}
    assert params["greeting"].default == "hi"
    assert params["count"].kind == "int"
    assert params["count"].default == 1


def test_no_argparse_is_not_executed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = tmp_path / "should_not_exist.txt"
    monkeypatch.setenv("FORMRUN_SENTINEL_PATH", str(sentinel))

    script = FIXTURES_DIR / "no_argparse.py"
    assert imports_argparse(script) is False
    assert discover_argparse(script) is None
    assert not sentinel.exists()


def test_no_parse_call_returns_none() -> None:
    script = FIXTURES_DIR / "no_parse_call.py"
    assert imports_argparse(script) is True
    assert discover_argparse(script) is None


def test_capture_timeout(tmp_path: Path) -> None:
    script = tmp_path / "slow.py"
    script.write_text(
        "import argparse\nimport time\ntime.sleep(5)\np = argparse.ArgumentParser()\np.parse_args()\n",
        encoding="utf-8",
    )
    with pytest.raises(CaptureTimeoutError, match="Timed out"):
        discover_argparse(script, timeout=0.3)


def test_capture_error_reported(tmp_path: Path) -> None:
    script = tmp_path / "boom.py"
    script.write_text(
        "import argparse\nraise RuntimeError('kaboom')\n",
        encoding="utf-8",
    )
    with pytest.raises(CaptureError, match="kaboom"):
        discover_argparse(script)


def test_imports_argparse_variants(tmp_path: Path) -> None:
    from_imp = tmp_path / "from_imp.py"
    from_imp.write_text("from argparse import ArgumentParser\n", encoding="utf-8")
    assert imports_argparse(from_imp) is True

    alias_imp = tmp_path / "alias_imp.py"
    alias_imp.write_text("import argparse as ap\n", encoding="utf-8")
    assert imports_argparse(alias_imp) is True

    bad_syntax = tmp_path / "bad.py"
    bad_syntax.write_text("def broken(:\n", encoding="utf-8")
    assert imports_argparse(bad_syntax) is False


def test_resolve_python_precedence(tmp_path: Path) -> None:
    script = tmp_path / "tool.py"
    script.write_text("", encoding="utf-8")

    # Default falls back to sys.executable
    assert resolve_python(script) == Path(sys.executable)

    # Local .venv takes precedence over sys.executable
    venv_py = tmp_path / ".venv" / "bin" / "python"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("", encoding="utf-8")
    os.chmod(venv_py, 0o755)
    assert resolve_python(script) == venv_py

    # Explicit --python overrides .venv
    custom = tmp_path / "custom-python"
    assert resolve_python(script, custom) == custom
