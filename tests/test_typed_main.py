"""Tests for typed main() AST discovery and stdlib-only main_shim execution."""

from __future__ import annotations

import ast
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from formrun.discover import discover_typed_main, discover_with_source
from formrun.run import run_command

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
SRC_DIR = Path(__file__).resolve().parent.parent / "src" / "formrun"


def _by_dest(cmd) -> dict[str, object]:
    return {p.dest: p for p in cmd.params}


def test_discover_typed_main_fixture() -> None:
    cmd = discover_typed_main(FIXTURES_DIR / "typed_script.py")
    assert cmd is not None
    assert cmd.invocation == "main"
    params = _by_dest(cmd)

    assert params["input_file"].kind == "path"
    assert params["input_file"].required is True
    assert params["count"].kind == "int"
    assert params["count"].default == 2
    assert params["ratio"].kind == "float"
    assert params["ratio"].default == 0.5
    assert params["verbose"].kind == "flag"
    assert params["verbose"].default is False
    assert params["color"].kind == "tristate"
    assert params["color"].default is True
    assert params["mode"].kind == "choice"
    assert params["mode"].choices == ["fast", "slow"]
    assert params["mode"].default == "fast"
    assert params["tags"].kind == "list"
    assert params["tags"].nargs == "*"
    assert params["extra_paths"].kind == "path"
    assert params["extra_paths"].nargs == "*"
    assert params["api_key"].kind == "secret"
    assert params["note"].kind == "text"
    assert params["note"].required is False


def test_discover_typed_main_variants(tmp_path: Path) -> None:
    script = tmp_path / "variants.py"
    script.write_text(
        "import pathlib as pl\n"
        "from typing import Literal, Optional, Sequence, Union\n"
        "def main(\n"
        "    a: Optional[int],\n"
        "    b: Union[float, None] = None,\n"
        "    c: list[Literal['x', 'y']] = ['x'],\n"
        "    d: Sequence[int] = (1, 2),\n"
        "    e: tuple[float, ...] = (),\n"
        "    *,\n"
        "    out_dir: pl.Path = pl.Path('/tmp'),\n"
        "    nullable_flag: bool | None = None,\n"
        ") -> None:\n"
        "    pass\n",
        encoding="utf-8",
    )
    cmd = discover_typed_main(script)
    assert cmd is not None
    params = _by_dest(cmd)
    assert params["a"].kind == "int" and params["a"].required is False
    assert params["b"].kind == "float" and params["b"].default is None
    assert params["c"].kind == "multichoice" and params["c"].choices == ["x", "y"]
    assert params["d"].kind == "int" and params["d"].is_multi is True
    assert params["e"].kind == "float" and params["e"].is_multi is True
    assert params["out_dir"].kind == "path" and params["out_dir"].default == "/tmp"
    assert params["nullable_flag"].kind == "tristate" and params["nullable_flag"].required is False


@pytest.mark.parametrize(
    "source",
    [
        "def main(x): pass\n",
        "async def main(x: int): pass\n",
        "def main(x: int, /): pass\n",
        "def main(*args: str): pass\n",
        "def main(**kwargs: int): pass\n",
        "def main(): pass\n",
        "class Foo: pass\ndef main(x: Foo): pass\n",
        "def main(x: int | str): pass\n",
        "def main(x: tuple[int, str]): pass\n",
    ],
)
def test_discover_typed_main_skips_unrepresentable(tmp_path: Path, source: str) -> None:
    script = tmp_path / "skip.py"
    script.write_text(source, encoding="utf-8")
    assert discover_typed_main(script) is None


def test_discover_typed_main_skips_dict_fixture() -> None:
    assert discover_typed_main(FIXTURES_DIR / "typed_unrepresentable.py") is None
    assert discover_with_source(FIXTURES_DIR / "typed_unrepresentable.py", allow_exec=True) is None


def test_main_shim_is_stdlib_only() -> None:
    path = SRC_DIR / "main_shim.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".", 1)[0])
    assert "formrun" not in imports
    assert "textual" not in imports
    assert imports <= sys.stdlib_module_names


def test_typed_main_end_to_end_via_shim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out_file = tmp_path / "typed_out.json"
    monkeypatch.setenv("FORMRUN_TYPED_OUT", str(out_file))

    script = FIXTURES_DIR / "typed_script.py"
    result = discover_with_source(script)
    assert result is not None
    cmd, source = result
    assert source == "typed_main"

    buf = io.StringIO()
    rc = run_command(
        script,
        cmd,
        {
            "input_file": str(tmp_path / "my input.txt"),
            "count": 4,
            "ratio": 1.5,
            "verbose": True,
            "color": "off",
            "mode": "slow",
            "tags": ["alpha", "beta"],
            "extra_paths": [str(tmp_path / "one.txt"), str(tmp_path / "two.txt")],
            "api_key": "SHIM-SECRET",
            "note": "hello\nworld",
        },
        stream=buf,
    )
    assert rc == 4
    assert "SHIM-SECRET" not in buf.getvalue()
    assert "***" in buf.getvalue()

    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data == {
        "input_file": str(tmp_path / "my input.txt"),
        "input_is_path": True,
        "count": 4,
        "ratio": 1.5,
        "verbose": True,
        "color": False,
        "mode": "slow",
        "tags": ["alpha", "beta"],
        "extra_paths": [str(tmp_path / "one.txt"), str(tmp_path / "two.txt")],
        "extra_all_path": True,
        "api_key": "SHIM-SECRET",
        "note": "hello\nworld",
    }


def test_typed_main_pep723_end_to_end(tmp_path: Path) -> None:
    out_file = tmp_path / "pep_typed.toml"
    script = tmp_path / "pep_typed.py"
    script.write_text(
        "# /// script\n"
        "# requires-python = '>=3.11'\n"
        "# dependencies = ['tomli-w>=1.0']\n"
        "# ///\n"
        "from pathlib import Path\n"
        "import tomli_w\n"
        "def main(label: str, repeat: int = 1) -> int:\n"
        f"    Path({str(out_file)!r}).write_text(tomli_w.dumps({{'label': label, 'repeat': repeat}}), encoding='utf-8')\n"
        "    return 0\n",
        encoding="utf-8",
    )
    cmd = discover_typed_main(script)
    assert cmd is not None
    buf = io.StringIO()
    rc = run_command(script, cmd, {"label": "uv-typed", "repeat": 3}, stream=buf)
    assert rc == 0
    assert "uv" in buf.getvalue()
    assert 'label = "uv-typed"' in out_file.read_text(encoding="utf-8")


def test_main_shim_passes_none_for_required_nullable_param(tmp_path: Path) -> None:
    out_file = tmp_path / "nullable.json"
    script = tmp_path / "nullable.py"
    script.write_text(
        "import json\n"
        "from pathlib import Path\n"
        "def main(opt: int | None) -> int:\n"
        f"    Path({str(out_file)!r}).write_text(json.dumps({{'opt': opt}}), encoding='utf-8')\n"
        "    return 0\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "-I", str(SRC_DIR / "main_shim.py"), str(script), '{"kwargs": {}, "types": {}}'],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(out_file.read_text(encoding="utf-8")) == {"opt": None}


@pytest.mark.parametrize(
    "source",
    [
        "import click\ndef main(name: str): pass\n",
        "from typer import run\ndef main(name: str): pass\n",
        "import getopt\ndef main(name: str): pass\n",
        "def dec(fn): return fn\n@dec\ndef main(name: str): pass\n",
        "import sys\ndef main(name: str):\n    print(sys.argv)\n",
        "def main(name: str): pass\nif __name__ == '__main__':\n    print('setup')\n    main('x')\n",
    ],
)
def test_discover_typed_main_skips_cli_scripts(tmp_path: Path, source: str) -> None:
    script = tmp_path / "cli_like.py"
    script.write_text(source, encoding="utf-8")
    assert discover_typed_main(script) is None


def test_typed_main_passes_secret_via_private_payload_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import stat

    script = tmp_path / "secret_main.py"
    script.write_text(
        "def main(api_key: str) -> int:\n"
        "    return 0\n",
        encoding="utf-8",
    )
    cmd = discover_typed_main(script)
    assert cmd is not None

    seen_cmds: list[list[str]] = []
    seen_modes: list[int] = []
    seen_paths: list[Path] = []

    real_run = subprocess.run

    def spy_run(args, *pargs, **kwargs):
        cmd_list = list(args)
        seen_cmds.append(cmd_list)
        if "--payload-file" in cmd_list:
            p_path = Path(cmd_list[cmd_list.index("--payload-file") + 1])
            seen_paths.append(p_path)
            seen_modes.append(stat.S_IMODE(p_path.stat().st_mode))
            assert "MEGA-SECRET" not in " ".join(cmd_list)
            assert "MEGA-SECRET" in p_path.read_text(encoding="utf-8")
        return real_run(args, *pargs, **kwargs)

    monkeypatch.setattr("formrun.run.subprocess.run", spy_run)
    buf = io.StringIO()
    rc = run_command(script, cmd, {"api_key": "MEGA-SECRET"}, stream=buf)
    assert rc == 0
    assert "MEGA-SECRET" not in buf.getvalue()
    assert seen_modes == [0o600]
    assert not seen_paths[0].exists()

