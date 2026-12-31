"""Unit, end-to-end, timeout, and real-world smoke tests for --help parsing."""

from __future__ import annotations

import io
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from formrun.discover import HelpTimeoutError, discover_help, parse_help_text
from formrun.run import can_execute, is_python_script, run_command

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _by_dest(cmd) -> dict[str, object]:
    return {p.dest: p for p in cmd.params}


def test_parse_help_gnu_and_ansi_and_sections() -> None:
    text = (
        "\x1b[1mUsage:\x1b[0m tool [OPTIONS] <input_file> [extra_files...]\n\n"
        "Options:\n"
        "  -o, --output FILE        Write output to FILE (required)\n"
        "      --format {json,csv}  Select output format\n"
        "      --mode <fast|slow>   Execution mode\n"
        "      --[no-]color         Toggle color output\n"
        "  -p, --password SECRET    Auth password\n"
        "  -n, --limit NUM          Max items to emit\n"
        "      --rate FLOAT         Sampling rate\n"
        "      --tags TAG...        Multiple tags\n"
        "  -v, --verbose            Verbose logging\n"
        "  -h, --help               Show help and exit\n"
        "      --version            Show version\n\n"
        "Network Options:\n"
        "      --port PORT          Server port\n\n"
        "Examples:\n"
        "  tool --not-an-option FOO bar.txt\n"
    )
    cmd = parse_help_text(text, name="tool")
    assert cmd is not None
    assert cmd.guessed is True
    assert cmd.invocation == "cli"
    params = _by_dest(cmd)

    assert "help" not in params
    assert "version" not in params
    assert "not_an_option" not in params

    assert params["output"].kind == "path"
    assert params["output"].required is True
    assert params["output"].flags == ["-o", "--output"]
    assert params["format"].kind == "choice"
    assert params["format"].choices == ["json", "csv"]
    assert params["mode"].kind == "choice"
    assert params["mode"].choices == ["fast", "slow"]
    assert params["color"].kind == "tristate"
    assert params["color"].flags == ["--color", "--no-color"]
    assert params["password"].kind == "secret"
    assert params["limit"].kind == "int"
    assert params["rate"].kind == "float"
    assert params["tags"].kind == "list"
    assert params["tags"].nargs == "+"
    assert params["verbose"].kind == "flag"
    assert params["verbose"].default is False
    assert params["port"].kind == "int"
    assert params["port"].group == "Network Options"

    assert params["input_file"].is_positional is True
    assert params["input_file"].required is True
    assert params["input_file"].kind == "path"
    assert params["extra_files"].is_positional is True
    assert params["extra_files"].required is False
    assert params["extra_files"].nargs == "*"


def test_parse_help_argparse_output() -> None:
    proc = subprocess.run(
        [sys.executable, str(FIXTURES_DIR / "all_actions.py"), "--help"],
        capture_output=True,
        text=True,
        check=True,
    )
    cmd = parse_help_text(proc.stdout, name="all_actions.py")
    assert cmd is not None
    assert cmd.guessed is True
    params = _by_dest(cmd)
    assert params["source"].is_positional is True
    assert params["source"].required is True
    assert params["format"].kind == "choice"
    assert params["format"].choices == ["json", "yaml", "toml"]
    assert params["features"].kind == "multichoice"
    assert params["color"].kind == "tristate"
    assert params["db_password"].kind == "secret"


def test_parse_help_returns_none_for_plain_text() -> None:
    assert parse_help_text("Doing real work without handling --help\n", name="job") is None
    assert parse_help_text("", name="empty") is None


def test_discover_help_shell_tool_and_run_end_to_end(
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
) -> None:
    script = FIXTURES_DIR / "shell_tool.sh"
    assert is_python_script(script) is False
    assert can_execute(script) is True

    cmd = discover_help(script)
    assert cmd is not None
    assert cmd.guessed is True
    params = _by_dest(cmd)
    assert params["output"].kind == "path"
    assert params["output"].required is True
    assert params["retries"].kind == "int"
    assert params["format"].kind == "choice"
    assert params["color"].kind == "tristate"
    assert params["api_token"].kind == "secret"
    assert params["input_file"].is_positional is True

    buf = io.StringIO()
    rc = run_command(
        script,
        cmd,
        {
            "output": str(tmp_path / "out.json"),
            "retries": 3,
            "format": "csv",
            "color": "off",
            "verbose": True,
            "api_token": "SHELL-SECRET",
            "input_file": str(tmp_path / "in file.txt"),
        },
        stream=buf,
    )
    assert rc == 0
    assert "SHELL-SECRET" not in buf.getvalue()
    assert "--api-token=***" in buf.getvalue()
    out_lines = capfd.readouterr().out.splitlines()
    assert f"--output={tmp_path / 'out.json'}" in out_lines
    assert "--retries=3" in out_lines
    assert "--format=csv" in out_lines
    assert "--no-color" in out_lines
    assert "--verbose" in out_lines
    assert "--api-token=SHELL-SECRET" in out_lines
    assert out_lines[-2:] == ["--", str(tmp_path / "in file.txt")]


def test_discover_help_manual_python_script(tmp_path: Path) -> None:
    script = tmp_path / "manual_cli.py"
    script.write_text(
        "import sys\n"
        "if '--help' in sys.argv:\n"
        "    print('Usage: manual_cli.py [OPTIONS]')\n"
        "    print('Options:')\n"
        "    print('  --name NAME   Greeting target')\n"
        "    print('  --shout       Uppercase output')\n"
        "    sys.exit(0)\n",
        encoding="utf-8",
    )
    cmd = discover_help(script)
    assert cmd is not None
    assert cmd.guessed is True
    assert set(_by_dest(cmd)) == {"name", "shout"}


def test_discover_help_timeout_and_stdin_devnull(tmp_path: Path) -> None:
    slow = tmp_path / "slow.sh"
    slow.write_text("#!/usr/bin/env bash\nsleep 5\n", encoding="utf-8")
    slow.chmod(0o755)
    with pytest.raises(HelpTimeoutError, match="Timed out"):
        discover_help(slow, timeout=0.3)

    reads_stdin = tmp_path / "stdin_tool.sh"
    reads_stdin.write_text(
        "#!/usr/bin/env bash\n"
        "cat >/dev/null\n"
        "echo 'Options:'\n"
        "echo '  --ok   Did not hang on stdin'\n",
        encoding="utf-8",
    )
    reads_stdin.chmod(0o755)
    cmd = discover_help(reads_stdin, timeout=2.0)
    assert cmd is not None
    assert "ok" in _by_dest(cmd)


def test_discover_help_ignores_non_executable_file(tmp_path: Path) -> None:
    plain = tmp_path / "notes.txt"
    plain.write_text("Options:\n  --foo   Not executable\n", encoding="utf-8")
    assert can_execute(plain) is False
    assert discover_help(plain) is None


def test_discover_help_real_world_jq_and_rg() -> None:
    jq = shutil.which("jq")
    if jq is not None:
        cmd = discover_help(jq)
        assert cmd is not None
        assert cmd.guessed is True
        assert "raw_output" in _by_dest(cmd)

    rg = shutil.which("rg")
    if rg is not None:
        cmd = discover_help(rg)
        assert cmd is not None
        assert cmd.guessed is True
        assert "regexp" in _by_dest(cmd)
        assert "file" in _by_dest(cmd)
