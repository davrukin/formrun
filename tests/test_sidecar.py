"""Tests for TOML sidecar discovery and writing."""

from __future__ import annotations

from pathlib import Path

import pytest

from formrun.discover import (
    SidecarError,
    discover_sidecar,
    discover_with_source,
    save_sidecar,
    sidecar_path_for,
)
from formrun.schema import Command, Param, command_from_dict, command_to_toml_dict


def test_sidecar_round_trip_complex_schema(tmp_path: Path) -> None:
    script = tmp_path / "tool.py"
    script.write_text("print('hi')\n", encoding="utf-8")

    cmd = Command(
        name="tool.py",
        invocation="main",
        params=[
            Param(dest="notes", flags=["--notes"], kind="multiline", help="Notes", group="Text"),
            Param(dest="mode", flags=["--mode"], kind="choice", choices=["fast", "slow"], default="fast"),
            Param(dest="count", flags=["--count"], kind="int", required=True),
            Param(dest="tag", flags=["--tag"], kind="list", repeat=True),
            Param(dest="opt", flags=["--opt"], kind="text", default=None),
        ],
        subcommands=[
            Command(
                name="deploy",
                params=[Param(dest="target", flags=[], kind="text", required=True)],
            )
        ],
        exclusive=[["notes", "mode"]],
    )

    assert command_from_dict(command_to_toml_dict(cmd)) == cmd
    written = save_sidecar(script, cmd)
    assert written == sidecar_path_for(script)
    assert written.name == "tool.py.formrun.toml"

    loaded = discover_sidecar(script)
    assert loaded == cmd


def test_sidecar_overrides_argparse_without_executing_script(tmp_path: Path) -> None:
    sentinel = tmp_path / "ran.txt"
    script = tmp_path / "cli_tool.py"
    script.write_text(
        "import argparse\n"
        "from pathlib import Path\n"
        f"Path({str(sentinel)!r}).write_text('RAN', encoding='utf-8')\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--notes')\n"
        "p.parse_args()\n",
        encoding="utf-8",
    )

    override = Command(
        name="cli_tool.py",
        params=[
            Param(
                dest="notes",
                flags=["--notes"],
                kind="multiline",
                default="hello\nworld",
                help="Overridden to multiline",
                group="Custom",
            )
        ],
    )
    save_sidecar(script, override)

    prompt_called = False

    def confirm(_path: Path) -> bool:
        nonlocal prompt_called
        prompt_called = True
        return True

    result = discover_with_source(script, confirm=confirm)
    assert result is not None
    cmd, source = result
    assert source == "sidecar"
    assert cmd == override
    assert prompt_called is False
    assert not sentinel.exists()


def test_sidecar_invalid_toml_and_kind_raise(tmp_path: Path) -> None:
    script = tmp_path / "bad.py"
    script.write_text("", encoding="utf-8")
    sidecar = sidecar_path_for(script)

    sidecar.write_text("name = [unclosed\n", encoding="utf-8")
    with pytest.raises(SidecarError, match="Invalid sidecar"):
        discover_sidecar(script)

    sidecar.write_text(
        'name = "bad.py"\n[[params]]\ndest = "x"\nflags = ["--x"]\nkind = "bogus"\n',
        encoding="utf-8",
    )
    with pytest.raises(SidecarError, match="Invalid param kind"):
        discover_sidecar(script)


def test_sidecar_guessed_header_and_edit_clears_guess(tmp_path: Path) -> None:
    script = tmp_path / "tool.sh"
    script.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    guessed_cmd = Command(
        name="tool.sh",
        params=[Param(dest="foo", flags=["--foo"], kind="flag", default=False)],
        guessed=True,
    )
    written = save_sidecar(script, guessed_cmd)
    raw = written.read_text(encoding="utf-8")
    assert raw.startswith("# Auto-generated guess from `--help`")
    assert "guessed = true" in raw
    loaded = discover_sidecar(script)
    assert loaded is not None and loaded.guessed is True

    # Removing guessed = true marks sidecar verified
    written.write_text(raw.replace("guessed = true\n", ""), encoding="utf-8")
    verified = discover_sidecar(script)
    assert verified is not None and verified.guessed is False


def test_sidecar_readonly_dir_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = tmp_path / "bin" / "tool"
    script.parent.mkdir()
    script.write_text("", encoding="utf-8")
    config_dir = tmp_path / "config-sidecars"

    real_atomic_write = __import__("formrun.discover.sidecar", fromlist=["_atomic_write_text"])._atomic_write_text

    def fail_adjacent(target: Path, content: str) -> None:
        if target.parent == script.parent:
            raise PermissionError("read-only directory")
        real_atomic_write(target, content)

    monkeypatch.setattr("formrun.discover.sidecar._atomic_write_text", fail_adjacent)

    cmd = Command(name="tool", params=[Param(dest="x", flags=["--x"], kind="text")], guessed=True)
    saved = save_sidecar(script, cmd, config_dir=config_dir)
    assert saved.parent == config_dir
    assert saved.is_file()

    loaded = discover_sidecar(script, config_dir=config_dir)
    assert loaded == cmd

