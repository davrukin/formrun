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


def test_parse_help_curl_style() -> None:
    text = (
        "Usage: curl [options...] <url>\n"
        " -d, --data <data>          HTTP POST data\n"
        " -f, --fail                 Fail fast with no output on HTTP errors\n"
        " -h, --help <category>      Get help for commands\n"
        " -i, --include              Include protocol response headers in the output\n"
        " -o, --output <file>        Write to file instead of stdout\n"
        " -O, --remote-name          Write output to a file named as the remote file\n"
        " -s, --silent               Silent mode\n"
        " -T, --upload-file <file>   Transfer local FILE to destination\n"
        " -u, --user <user:password> Server user and password\n"
        " -A, --user-agent <name>    Send User-Agent <name> to server\n"
        " -v, --verbose              Make the operation more talkative\n"
        " -V, --version              Show version number and quit\n"
    )
    cmd = parse_help_text(text, name="curl")
    assert cmd is not None
    params = _by_dest(cmd)
    for dest in (
        "data",
        "fail",
        "include",
        "output",
        "remote_name",
        "silent",
        "upload_file",
        "user",
        "user_agent",
        "verbose",
        "url",
    ):
        assert dest in params, dest
    assert params["output"].kind == "path"
    assert params["upload_file"].kind == "path"
    assert params["url"].is_positional is True
    assert params["url"].required is True


def test_parse_help_git_style_usage_options_and_commands() -> None:
    text = (
        "usage: git [-v | --version] [-h | --help] [-C <path>] [-c <name>=<value>]\n"
        "           [--exec-path[=<path>]] [--bare] [--git-dir=<path>]\n"
        "           [--work-tree=<path>] [-p | --paginate | -P | --no-pager]\n"
        "           <command> [<args>]\n\n"
        "These are common Git commands used in various situations:\n\n"
        "start a working area (see also: git help tutorial)\n"
        "   clone      Clone a repository into a new directory\n"
        "   init       Create an empty Git repository\n\n"
        "work on the current change\n"
        "   add        Add file contents to the index\n"
        "   commit     Record changes to the repository\n"
        "   status     Show the working tree status\n"
    )
    cmd = parse_help_text(text, name="git")
    assert cmd is not None
    assert cmd.subcommand_required is True
    params = _by_dest(cmd)
    for dest in ("C", "c", "exec_path", "bare", "git_dir", "work_tree"):
        assert dest in params, dest
    assert params["exec_path"].nargs == "?"
    assert params["exec_path"].const == ""
    assert params["git_dir"].kind == "path"
    assert "command" not in params
    sub_names = {s.name for s in cmd.subcommands}
    assert {"clone", "init", "add", "commit", "status"} <= sub_names


def test_parse_help_python3_col0_colon_style() -> None:
    text = (
        "usage: /usr/bin/python3 [option] ... [-c cmd | -m mod | file | -] [arg] ...\n"
        "Options (and corresponding environment variables):\n"
        "-b     : issue warnings about converting bytes/bytearray to str\n"
        "-B     : don't write .pyc files on import\n"
        "-c cmd : program passed in as string\n"
        "-m mod : run library module as a script\n"
        "-O     : remove assert statements\n"
        "-OO    : do -O changes and also discard docstrings\n"
        "-v     : verbose (trace import statements)\n"
        "-W arg : warning control\n"
        "-X opt : set implementation-specific option\n"
        "--check-hash-based-pycs always|default|never:\n"
        "         control how Python invalidates hash-based .pyc files\n"
    )
    cmd = parse_help_text(text, name="python3")
    assert cmd is not None
    params = _by_dest(cmd)
    for dest in ("b", "B", "c", "m", "O", "OO", "v", "W", "X", "check_hash_based_pycs"):
        assert dest in params, dest
    assert params["check_hash_based_pycs"].kind == "choice"
    assert params["check_hash_based_pycs"].choices == ["always", "default", "never"]


def test_parse_help_jq_positional_and_multitoken_arg() -> None:
    text = (
        "Usage:\tjq [options] <jq filter> [file...]\n"
        "Command options:\n"
        "  -r, --raw-output          output strings without escapes and quotes;\n"
        "      --arg name value      set $name to the string value;\n"
        "      --argjson name value  set $name to the JSON value;\n"
    )
    cmd = parse_help_text(text, name="jq")
    assert cmd is not None
    params = _by_dest(cmd)
    assert params["jq_filter"].is_positional is True
    assert params["jq_filter"].required is True
    assert params["file"].is_positional is True
    assert params["file"].required is False
    assert params["file"].nargs == "*"
    assert params["arg"].nargs == 2
    assert params["arg"].kind == "list"
    assert params["argjson"].nargs == 2


def test_parse_help_explicit_commands_section() -> None:
    text = (
        "Usage: mycli [OPTIONS] <command>\n\n"
        "Options:\n"
        "  --verbose   Verbose output\n\n"
        "Commands:\n"
        "  build       Build the project\n"
        "  deploy      Deploy artifacts\n"
    )
    cmd = parse_help_text(text, name="mycli")
    assert cmd is not None
    assert cmd.subcommand_required is True
    assert [s.name for s in cmd.subcommands] == ["build", "deploy"]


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
    assert params["destination"].is_positional is True
    assert params["destination"].required is False
    assert params["destination"].nargs == "?"
    assert params["coords"].nargs == 2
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


def test_discover_help_real_world_clis() -> None:
    curl = shutil.which("curl")
    if curl is not None:
        cmd = discover_help(curl)
        assert cmd is not None
        params = _by_dest(cmd)
        assert "data" in params and "output" in params and "url" in params

    git = shutil.which("git")
    if git is not None:
        cmd = discover_help(git)
        assert cmd is not None
        params = _by_dest(cmd)
        assert "git_dir" in params and "bare" in params
        assert cmd.subcommand_required is True
        assert {"clone", "commit", "status"} <= {s.name for s in cmd.subcommands}

    py = shutil.which("python3")
    if py is not None:
        cmd = discover_help(py)
        assert cmd is not None
        params = _by_dest(cmd)
        assert "b" in params and "c" in params and "m" in params
        assert params["check_hash_based_pycs"].choices == ["always", "default", "never"]

    jq = shutil.which("jq")
    if jq is not None:
        cmd = discover_help(jq)
        assert cmd is not None
        params = _by_dest(cmd)
        assert "raw_output" in params
        assert "jq_filter" in params and params["jq_filter"].is_positional is True
        assert params["arg"].nargs == 2

    rg = shutil.which("rg")
    if rg is not None:
        cmd = discover_help(rg)
        assert cmd is not None
        params = _by_dest(cmd)
        assert "regexp" in params and "file" in params
