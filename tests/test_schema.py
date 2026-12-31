"""Tests for formrun.schema and isolation constraints."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from formrun.schema import (
    VALID_KINDS,
    Command,
    Param,
    command_from_dict,
    command_to_dict,
    param_from_dict,
)

SRC_DIR = Path(__file__).resolve().parent.parent / "src" / "formrun"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _top_level_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".", 1)[0])
    return names


def test_schema_round_trip_dict() -> None:
    cmd = Command(
        name="tool.py",
        params=[
            Param(dest="verbose", flags=["-v", "--verbose"], kind="count", default=0, help="Verbosity"),
            Param(
                dest="files",
                flags=["--files"],
                kind="path",
                required=True,
                nargs="+",
                help="Input paths",
                group="IO",
            ),
            Param(dest="target", flags=[], kind="text", required=True),
            Param(dest="json", flags=["--json"], kind="flag"),
            Param(dest="yaml", flags=["--yaml"], kind="flag"),
        ],
        subcommands=[
            Command(
                name="run",
                params=[
                    Param(dest="role", flags=["--role"], kind="choice", choices=["admin", "user"], default="user"),
                    Param(dest="tag", flags=["--tag"], kind="list", repeat=True),
                    Param(dest="a", flags=["--a"], kind="flag"),
                    Param(dest="b", flags=["--b"], kind="flag"),
                ],
                exclusive=[["a", "b"]],
            )
        ],
        exclusive=[["json", "yaml"]],
    )
    assert cmd.params[0].is_positional is False
    assert cmd.params[0].is_multi is False
    assert cmd.params[1].is_multi is True
    assert cmd.params[2].is_positional is True
    assert cmd.subcommands[0].params[1].is_multi is True

    rebuilt = command_from_dict(command_to_dict(cmd))
    assert rebuilt == cmd


def test_param_from_dict_rejects_invalid_kind() -> None:
    with pytest.raises(ValueError, match="Invalid param kind"):
        param_from_dict({"dest": "x", "flags": ["--x"], "kind": "unknown_kind"})


def test_param_from_dict_rejects_bool_nargs() -> None:
    with pytest.raises(ValueError, match="Invalid nargs"):
        param_from_dict({"dest": "x", "flags": ["--x"], "kind": "text", "nargs": True})


def test_valid_kinds_matches_plan() -> None:
    assert VALID_KINDS == {
        "text",
        "multiline",
        "int",
        "float",
        "flag",
        "tristate",
        "choice",
        "multichoice",
        "path",
        "list",
        "count",
        "secret",
    }


def test_schema_has_no_textual_imports() -> None:
    imports = _top_level_imports(SRC_DIR / "schema.py")
    assert "textual" not in imports
    assert imports <= sys.stdlib_module_names


def test_schema_imports_cleanly_in_isolated_python() -> None:
    proc = subprocess.run(
        [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(SRC_DIR.parent)!r}); import formrun.schema"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_capture_helper_is_stdlib_only() -> None:
    imports = _top_level_imports(SRC_DIR / "capture_helper.py")
    assert "formrun" not in imports
    assert "textual" not in imports
    assert imports <= sys.stdlib_module_names


def test_capture_helper_runs_in_isolated_python(tmp_path: Path) -> None:
    out_file = tmp_path / "captured.json"
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            str(SRC_DIR / "capture_helper.py"),
            str(FIXTURES_DIR / "all_actions.py"),
            str(out_file),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert out_file.is_file()


def test_command_from_dict_strict_validation() -> None:
    with pytest.raises(ValueError, match="Invalid flag"):
        param_from_dict({"dest": "x", "flags": ["no_dash"], "kind": "text"})
    with pytest.raises(ValueError, match="Invalid flag"):
        param_from_dict({"dest": "x", "flags": ["--bad flag"], "kind": "text"})
    with pytest.raises(ValueError, match="Duplicate param dest"):
        command_from_dict(
            {
                "name": "dup",
                "params": [
                    {"dest": "x", "flags": ["--x"], "kind": "text"},
                    {"dest": "x", "flags": ["--y"], "kind": "text"},
                ],
            }
        )
    with pytest.raises(ValueError, match="Duplicate subcommand"):
        command_from_dict(
            {
                "name": "dupsub",
                "subcommands": [
                    {"name": "run", "params": []},
                    {"name": "run", "params": []},
                ],
            }
        )
    with pytest.raises(ValueError, match="Unknown param dest 'ghost'"):
        command_from_dict(
            {
                "name": "badmx",
                "params": [{"dest": "a", "flags": ["--a"], "kind": "flag"}],
                "exclusive": [["a", "ghost"]],
            }
        )
    with pytest.raises(ValueError, match="Unknown param dest 'ghost'"):
        command_from_dict(
            {
                "name": "badrmx",
                "params": [{"dest": "a", "flags": ["--a"], "kind": "flag"}],
                "required_exclusive": [["a", "ghost"]],
            }
        )

