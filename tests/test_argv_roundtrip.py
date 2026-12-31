"""End-to-end round-trip and validation tests for formrun.argv."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from formrun.argv import ArgvError, build_argv, validate_values
from formrun.discover import discover_argparse
from formrun.schema import Command, Param

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _run_fixture(fixture_name: str, argv: list[str]) -> dict[str, Any]:
    script = FIXTURES_DIR / fixture_name
    proc = subprocess.run(
        [sys.executable, str(script), *argv],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"argv={argv!r}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    return json.loads(proc.stdout)


def test_all_actions_defaults_omitted_roundtrip() -> None:
    cmd = discover_argparse(FIXTURES_DIR / "all_actions.py")
    assert cmd is not None

    argv = build_argv(
        cmd,
        {
            "source": "input.csv",
            "format": "json",       # matches default -> omitted
            "retries": 3,           # matches default -> omitted
            "ratio": 0.5,           # matches default -> omitted
            "name": "world",        # matches default -> omitted
            "destination": "out.txt",  # matches default -> omitted
            "color": "default",     # omitted
            "strict": "on",         # matches default True -> omitted
            "dry": "off",           # matches default False -> omitted
            "flag": False,          # omitted
            "cache": False,         # unchecked -> omitted (store_false keeps True)
            "speed": False,         # omitted
            "verbose": 0,           # matches default -> omitted
        },
    )
    assert argv == ["--", "input.csv"]

    parsed = _run_fixture("all_actions.py", argv)
    assert parsed["source"] == "input.csv"
    assert parsed["destination"] == "out.txt"
    assert parsed["format"] == "json"
    assert parsed["retries"] == 3
    assert parsed["ratio"] == 0.5
    assert parsed["name"] == "world"
    assert parsed["color"] is None
    assert parsed["strict"] is True
    assert parsed["dry"] is False
    assert parsed["flag"] is False
    assert parsed["cache"] is True
    assert parsed["speed"] is None
    assert parsed["verbose"] == 0
    assert "suppressed_default" not in parsed


def test_all_actions_populated_roundtrip(tmp_path: Path) -> None:
    cmd = discover_argparse(FIXTURES_DIR / "all_actions.py")
    assert cmd is not None

    stream_file = tmp_path / "stream out.txt"
    values: dict[str, Any] = {
        "color": "on",
        "strict": "off",
        "dry": "on",
        "flag": True,
        "cache": True,      # passes --no-cache -> parsed cache=False
        "speed": True,      # passes --fast -> parsed speed="turbo"
        "verbose": 3,
        "format": "toml",
        "features": ["a", "c"],
        "role": ["admin", "viewer"],
        "db_password": "s3cr3t!value",
        "ssh_passwd": "pw",
        "auth_token": "tok-123",
        "client_secret": "sec",
        "service_apikey": "ak",
        "openai_api_key": "sk-test",
        "config_item": tmp_path / "cfg dir" / "app.toml",
        "stream": stream_file,
        "target_path": "/tmp/target path",
        "data_file": "data.bin",
        "work_dir": "work",
        "out_folder": "out",
        "raw_input": "in.dat",
        "raw_output": "out.dat",
        "extra_paths": [tmp_path / "one file.txt", tmp_path / "two's file.txt"],
        "include_dir": [tmp_path / "dir a", tmp_path / "dir b"],
        "retries": 7,
        "ratio": 1.25,
        "tag": ["alpha", "-beta"],
        "items": ["x", "y", "z"],
        "words": ["hello", "world"],
        "coords": [1.5, -2.5],
        "name": "Alice",
        "short_only": "-shortdash",
        "suppressed_default": "present",
        "user": "alice",
        "source": "src.txt",
        "destination": "dst.txt",
    }

    argv = build_argv(cmd, values)
    assert "--format=toml" in argv
    assert argv.count("--verbose") == 3
    assert "--color" in argv
    assert "--no-strict" in argv
    assert "--dry" in argv
    assert "-s=-shortdash" in argv
    assert "--tag=-beta" in argv
    assert "--" in argv

    parsed = _run_fixture("all_actions.py", argv)
    assert parsed["color"] is True
    assert parsed["strict"] is False
    assert parsed["dry"] is True
    assert parsed["flag"] is True
    assert parsed["cache"] is False
    assert parsed["speed"] == "turbo"
    assert parsed["verbose"] == 3
    assert parsed["format"] == "toml"
    assert parsed["features"] == ["a", "c"]
    assert parsed["role"] == ["admin", "viewer"]
    assert parsed["db_password"] == "s3cr3t!value"
    assert parsed["ssh_passwd"] == "pw"
    assert parsed["auth_token"] == "tok-123"
    assert parsed["client_secret"] == "sec"
    assert parsed["service_apikey"] == "ak"
    assert parsed["openai_api_key"] == "sk-test"
    assert parsed["config_item"] == str(tmp_path / "cfg dir" / "app.toml")
    assert parsed["stream"] == str(stream_file)
    assert parsed["target_path"] == "/tmp/target path"
    assert parsed["data_file"] == "data.bin"
    assert parsed["work_dir"] == "work"
    assert parsed["out_folder"] == "out"
    assert parsed["raw_input"] == "in.dat"
    assert parsed["raw_output"] == "out.dat"
    assert parsed["extra_paths"] == [str(tmp_path / "one file.txt"), str(tmp_path / "two's file.txt")]
    assert parsed["include_dir"] == [str(tmp_path / "dir a"), str(tmp_path / "dir b")]
    assert parsed["retries"] == 7
    assert parsed["ratio"] == 1.25
    assert parsed["tag"] == ["alpha", "-beta"]
    assert parsed["items"] == ["x", "y", "z"]
    assert parsed["words"] == ["hello", "world"]
    assert parsed["coords"] == [1.5, -2.5]
    assert parsed["name"] == "Alice"
    assert parsed["short_only"] == "-shortdash"
    assert parsed["suppressed_default"] == "present"
    assert parsed["user"] == "alice"
    assert parsed["source"] == "src.txt"
    assert parsed["destination"] == "dst.txt"


def test_paths_spaces_quotes_dashes_and_multiline_roundtrip(tmp_path: Path) -> None:
    cmd = discover_argparse(FIXTURES_DIR / "paths_and_dashes.py")
    assert cmd is not None

    input_path = tmp_path / "my 'quoted' \"dir\" file.txt"
    extra_1 = tmp_path / "file with spaces 1.txt"
    extra_2 = tmp_path / "file's \"2\".txt"
    dest_path = Path("-leading-dash dir/out file.txt")
    multiline = "line 1\nline 2\nline 3"

    argv = build_argv(
        cmd,
        {
            "input_file": input_path,
            "extra_files": [extra_1, extra_2],
            "attach": ["-first-dash", "plain item", "--double-dash"],
            "pattern": "--not-a-flag",
            "short_val": "-v",
            "message": multiline,
            "dest_path": dest_path,
        },
    )
    assert "--pattern=--not-a-flag" in argv
    assert "-s=-v" in argv
    assert "--attach=-first-dash" in argv
    assert "--attach=--double-dash" in argv
    assert argv[-2:] == ["--", str(dest_path)]

    parsed = _run_fixture("paths_and_dashes.py", argv)
    assert parsed["input_file"] == str(input_path)
    assert parsed["extra_files"] == [str(extra_1), str(extra_2)]
    assert parsed["attach"] == ["-first-dash", "plain item", "--double-dash"]
    assert parsed["pattern"] == "--not-a-flag"
    assert parsed["short_val"] == "-v"
    assert parsed["message"] == multiline
    assert parsed["dest_path"] == str(dest_path)


def test_exclusive_group_roundtrip_and_conflict() -> None:
    cmd = discover_argparse(FIXTURES_DIR / "exclusive_group.py")
    assert cmd is not None

    argv = build_argv(cmd, {"json": True, "yaml": False, "id": 42})
    assert "--" not in argv  # no positionals
    parsed = _run_fixture("exclusive_group.py", argv)
    assert parsed == {"json": True, "yaml": False, "id": 42, "name": None}

    with pytest.raises(ArgvError, match="Mutually exclusive.*json, yaml"):
        build_argv(cmd, {"json": True, "yaml": True})

    with pytest.raises(ArgvError, match="Mutually exclusive.*id, name"):
        build_argv(cmd, {"id": 1, "name": "alice"})


def test_subcommands_and_nested_roundtrip() -> None:
    cmd = discover_argparse(FIXTURES_DIR / "subcommands.py")
    assert cmd is not None

    argv_build = build_argv(
        cmd,
        {"verbose": True},
        subcommands=[("build", {"release": True, "target": "-weird-target"})],
    )
    assert argv_build == ["--verbose", "build", "--release", "--", "-weird-target"]
    parsed_build = _run_fixture("subcommands.py", argv_build)
    assert parsed_build == {
        "verbose": True,
        "command": "build",
        "release": True,
        "target": "-weird-target",
    }

    argv_deploy = build_argv(
        cmd,
        {},
        subcommands=[("deploy", {"region": "eu-west-1"})],
    )
    assert argv_deploy == ["deploy", "--region=eu-west-1"]
    parsed_deploy = _run_fixture("subcommands.py", argv_deploy)
    assert parsed_deploy == {
        "verbose": False,
        "command": "deploy",
        "region": "eu-west-1",
    }

    argv_nested = build_argv(
        cmd,
        {"verbose": True},
        subcommands=[
            ("db", {}),
            ("migrate", {"revision": "abc123", "dry_run": True}),
        ],
    )
    assert argv_nested == ["--verbose", "db", "migrate", "--revision=abc123", "--dry-run"]
    parsed_nested = _run_fixture("subcommands.py", argv_nested)
    assert parsed_nested == {
        "verbose": True,
        "command": "db",
        "db_command": "migrate",
        "revision": "abc123",
        "dry_run": True,
    }

    with pytest.raises(ArgvError, match="Unknown subcommand 'bogus'"):
        build_argv(cmd, {}, subcommands=[("bogus", {})])


def test_parent_positionals_combined_with_subcommands_roundtrip() -> None:
    cmd = discover_argparse(FIXTURES_DIR / "parent_pos_subcommands.py")
    assert cmd is not None

    argv = build_argv(
        cmd,
        {"verbose": True, "env": "-prod"},
        subcommands=[("deploy", {"force": True, "target": "-web"})],
    )
    assert argv == ["--verbose", "--", "-prod", "deploy", "--force", "--", "-web"]
    parsed = _run_fixture("parent_pos_subcommands.py", argv)
    assert parsed == {
        "verbose": True,
        "env": "-prod",
        "command": "deploy",
        "force": True,
        "target": "-web",
    }


def test_prints_on_import_roundtrip() -> None:
    cmd = discover_argparse(FIXTURES_DIR / "prints_on_import.py")
    assert cmd is not None

    argv = build_argv(cmd, {"greeting": "howdy", "count": 4})
    script = FIXTURES_DIR / "prints_on_import.py"
    proc = subprocess.run([sys.executable, str(script), *argv], capture_output=True, text=True, check=True)
    last_line = proc.stdout.strip().splitlines()[-1]
    assert json.loads(last_line) == {"greeting": "howdy", "count": 4}


def test_validation_errors_and_positional_omission() -> None:
    cmd = Command(
        name="sample",
        params=[
            Param(dest="req_opt", flags=["--req-opt"], kind="text", required=True),
            Param(dest="pair", flags=["--pair"], kind="list", nargs=2),
            Param(dest="verb", flags=["-v"], kind="count", default=0),
            Param(dest="tristate", flags=["--on", "--no-on"], kind="tristate"),
            Param(dest="req_pos", flags=[], kind="text", required=True),
        ],
    )
    errs = validate_values(
        cmd,
        {"pair": ["only-one"], "verb": -1, "tristate": "maybe"},
    )
    assert any("req_opt" in e for e in errs)
    assert any("pair" in e for e in errs)
    assert any("verb" in e for e in errs)
    assert any("tristate" in e for e in errs)
    assert any("req_pos" in e for e in errs)

    # Bool rejected for count
    assert any("verb" in e for e in validate_values(cmd, {"req_opt": "a", "req_pos": "b", "verb": True}))

    # Optional positional omitted when trailing, preserved when before a supplied positional
    pos_cmd = Command(
        name="pos",
        params=[
            Param(dest="first", flags=[], kind="text", nargs="?", default="def1"),
            Param(dest="second", flags=[], kind="text", nargs="?", default="def2"),
        ],
    )
    assert build_argv(pos_cmd, {"first": "def1", "second": "def2"}) == []
    assert build_argv(pos_cmd, {"first": "one", "second": "def2"}) == ["--", "one"]
    assert build_argv(pos_cmd, {"first": "def1", "second": "two"}) == ["--", "def1", "two"]

    no_def_cmd = Command(
        name="pos2",
        params=[
            Param(dest="first", flags=[], kind="text", nargs="?"),
            Param(dest="second", flags=[], kind="text", nargs="?"),
        ],
    )
    with pytest.raises(ArgvError, match="Cannot omit optional positional 'first'"):
        build_argv(no_def_cmd, {"second": "two"})


def test_build_argv_never_uses_shell_and_omits_separator_without_positionals() -> None:
    cmd = Command(
        name="opts",
        params=[Param(dest="note", flags=["--note"], kind="text")],
    )
    argv = build_argv(cmd, {"note": "$(rm -rf /); echo hi"})
    assert argv == ["--note=$(rm -rf /); echo hi"]
    assert "--" not in argv


def test_build_argv_mask_secrets() -> None:
    cmd = Command(
        name="sec",
        params=[
            Param(dest="api_key", flags=["--api-key"], kind="secret", required=True),
            Param(dest="short_tok", flags=["-k"], kind="secret"),
            Param(dest="extra_tok", flags=["--extra-token"], kind="secret", repeat=True),
            Param(dest="user", flags=["--user"], kind="text", default="alice"),
            Param(dest="pos_secret", flags=[], kind="secret"),
        ],
    )
    masked = build_argv(
        cmd,
        {
            "api_key": "s3cr3t",
            "short_tok": "-dashsecret",
            "extra_tok": ["tok1", "tok2"],
            "user": "alice",
            "pos_secret": "posval",
        },
        mask_secrets=True,
    )
    assert masked == [
        "--api-key=***",
        "-k",
        "***",
        "--extra-token=***",
        "--extra-token=***",
        "--",
        "***",
    ]

    with pytest.raises(ArgvError, match="api_key"):
        build_argv(cmd, {}, mask_secrets=True)


def test_optional_const_flag_roundtrip(tmp_path: Path) -> None:
    from formrun.argv import USE_CONST

    script = tmp_path / "const_opt.py"
    script.write_text(
        "import argparse, json\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--color', nargs='?', const='always', default='auto', choices=['auto', 'always', 'never'])\n"
        "print(json.dumps(vars(p.parse_args())))\n",
        encoding="utf-8",
    )
    cmd = discover_argparse(script)
    assert cmd is not None

    bare_argv = build_argv(cmd, {"color": USE_CONST})
    assert bare_argv == ["--color"]
    proc1 = subprocess.run([sys.executable, str(script), *bare_argv], capture_output=True, text=True, check=True)
    assert json.loads(proc1.stdout) == {"color": "always"}

    val_argv = build_argv(cmd, {"color": "never"})
    assert val_argv == ["--color=never"]
    proc2 = subprocess.run([sys.executable, str(script), *val_argv], capture_output=True, text=True, check=True)
    assert json.loads(proc2.stdout) == {"color": "never"}


def test_validate_choices_numeric_required_subcommand_and_required_exclusive() -> None:
    cmd = Command(
        name="strict",
        params=[
            Param(dest="fmt", flags=["--fmt"], kind="choice", choices=["json", "yaml"]),
            Param(dest="n", flags=["--n"], kind="int"),
            Param(dest="rate", flags=["--rate"], kind="float"),
            Param(dest="a", flags=["--a"], kind="flag"),
            Param(dest="b", flags=["--b"], kind="flag"),
        ],
        subcommands=[Command(name="run", params=[])],
        subcommand_required=True,
        exclusive=[["a", "b"]],
        required_exclusive=[["a", "b"]],
    )
    errs = validate_values(cmd, {"fmt": "xml", "n": "abc", "rate": "nan"})
    assert any("Invalid choice 'xml'" in e for e in errs)
    assert any("Invalid integer value 'abc'" in e for e in errs)
    assert any("Invalid number value 'nan'" in e for e in errs)
    assert any("One of the mutually exclusive parameters is required" in e for e in errs)
    assert any("Missing required subcommand" in e for e in errs)

    # Float rejected for int param (even if valid float string) and bool rejected
    int_errs = validate_values(cmd, {"n": "3.14", "a": True}, subcommands=[("run", {})])
    assert any("Invalid integer value '3.14'" in e for e in int_errs)
    bool_errs = validate_values(cmd, {"n": True, "a": True}, subcommands=[("run", {})])
    assert any("Invalid integer value True" in e for e in bool_errs)

    assert validate_values(cmd, {"fmt": "json", "n": "5", "rate": 1.25, "a": True}, subcommands=[("run", {})]) == []


