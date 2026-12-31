"""Tests for formrun.cli."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
from pathlib import Path

import pytest

from formrun import __version__
from formrun.cli import EXIT_CANCELLED, main
from formrun.discover import save_sidecar, sidecar_path_for
from formrun.form import FormResult
from formrun.history import history_path_for
from formrun.schema import Command, Param

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_missing_python_exits_cleanly_before_confirm(
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = (FIXTURES_DIR / "exclusive_group.py").resolve()
    prompt_called = False

    def confirm(_path: Path) -> bool:
        nonlocal prompt_called
        prompt_called = True
        return True

    rc = main([str(script), "--python", "/no/such/python-interpreter"], confirm=confirm)
    captured = capsys.readouterr()
    assert rc == 1
    assert prompt_called is False
    assert "interpreter not found" in captured.err.lower()


def test_dry_run_prints_command_and_asks_confirmation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = (FIXTURES_DIR / "exclusive_group.py").resolve()
    confirmed: list[Path] = []

    def confirm(path: Path) -> bool:
        confirmed.append(path)
        return True

    code = main(
        [str(script), "--dry-run"],
        confirm=confirm,
        run_form=lambda _cmd, _script, _py, _dry, _hv, _hs: FormResult(values={"json": True, "id": 7}),
        state_dir=tmp_path / "state",
    )
    captured = capsys.readouterr()
    assert code == 0
    assert confirmed == [script]
    assert captured.out.strip() == shlex.join([sys.executable, str(script), "--json", "--id=7"])


def test_noninteractive_yes_no_tui_set_and_subcommand(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = (FIXTURES_DIR / "subcommands.py").resolve()
    state_dir = tmp_path / "state"
    rc = main(
        [
            str(script),
            "--yes",
            "--no-tui",
            "--subcommand",
            "db",
            "--subcommand",
            "migrate",
            "--set",
            "verbose=true",
            "--set",
            "revision=rev99",
            "--dry-run",
        ],
        state_dir=state_dir,
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert "--verbose db migrate --revision=rev99" in captured.out
    assert not history_path_for(script, state_dir=state_dir).exists()


def test_dry_run_with_closed_stdin_runs_noninteractively(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import io

    script = (FIXTURES_DIR / "exclusive_group.py").resolve()
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    rc = main(
        [str(script), "--yes", "--dry-run", "--set", "json=true"],
        state_dir=tmp_path / "state",
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert "--json" in captured.out


def test_run_executes_script_and_returns_exit_code(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out_file = tmp_path / "cli_out.json"
    script = tmp_path / "cli_target.py"
    script.write_text(
        "import argparse, json, sys\n"
        "from pathlib import Path\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--token')\n"
        "p.add_argument('--code', type=int, default=0)\n"
        "ns = p.parse_args()\n"
        f"Path({str(out_file)!r}).write_text(json.dumps(vars(ns)), encoding='utf-8')\n"
        "sys.exit(ns.code)\n",
        encoding="utf-8",
    )

    state_dir = tmp_path / "state"
    rc = main(
        [str(script)],
        confirm=lambda _p: True,
        run_form=lambda _cmd, _script, _py, _dry, _hv, _hs: {"token": "my-secret", "code": 5},
        state_dir=state_dir,
    )
    captured = capsys.readouterr()
    assert rc == 5
    assert "my-secret" not in captured.out
    assert "--token=***" in captured.out
    assert json.loads(out_file.read_text(encoding="utf-8")) == {"token": "my-secret", "code": 5}

    hist_text = history_path_for(script, state_dir=state_dir).read_text(encoding="utf-8")
    assert "my-secret" not in hist_text
    assert '"code": 5' in hist_text

    seen_initial: list[dict] = []
    rc2 = main(
        [str(script), "--dry-run"],
        confirm=lambda _p: True,
        run_form=lambda _cmd, _script, _py, _dry, hv, _hs: (seen_initial.append(hv) or None),
        state_dir=state_dir,
    )
    assert rc2 == EXIT_CANCELLED
    assert seen_initial == [{"code": 5}]


def test_save_sidecar_skips_confirm_on_next_run(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = tmp_path / "sc_target.py"
    script.write_text(
        "import argparse\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('--note', default='hi')\n"
        "p.parse_args()\n",
        encoding="utf-8",
    )
    state_dir = tmp_path / "state"
    confirm_calls = 0

    def confirm(_path: Path) -> bool:
        nonlocal confirm_calls
        confirm_calls += 1
        return True

    rc1 = main(
        [str(script), "--dry-run", "--save-sidecar"],
        confirm=confirm,
        run_form=lambda _cmd, _script, _py, _dry, _hv, _hs: FormResult(values={"note": "one"}),
        state_dir=state_dir,
    )
    assert rc1 == 0
    assert confirm_calls == 1
    assert sidecar_path_for(script).is_file()

    rc2 = main(
        [str(script), "--dry-run"],
        confirm=confirm,
        run_form=lambda _cmd, _script, _py, _dry, _hv, _hs: FormResult(values={"note": "two"}),
        state_dir=state_dir,
    )
    assert rc2 == 0
    assert confirm_calls == 1
    captured = capsys.readouterr()
    assert "saved sidecar" in captured.err.lower()


def test_unreviewed_guessed_sidecar_warns_on_stderr(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = tmp_path / "tool.sh"
    script.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    script.chmod(0o755)
    save_sidecar(
        script,
        Command(name="tool.sh", params=[Param(dest="x", flags=["--x"], kind="flag")], guessed=True),
    )
    rc = main(
        [str(script), "--dry-run", "--no-tui"],
        state_dir=tmp_path / "state",
    )
    assert rc == 0
    assert "unreviewed --help guess" in capsys.readouterr().err.lower()


def test_typed_main_runs_via_cli_without_confirm(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out_file = tmp_path / "typed_cli.json"
    monkeypatch.setenv("FORMRUN_TYPED_OUT", str(out_file))
    script = (FIXTURES_DIR / "typed_script.py").resolve()
    prompt_called = False

    def confirm(_path: Path) -> bool:
        nonlocal prompt_called
        prompt_called = True
        return True

    rc = main(
        [str(script)],
        confirm=confirm,
        run_form=lambda _cmd, _script, _py, _dry, _hv, _hs: FormResult(
            values={"input_file": str(tmp_path / "in.txt"), "count": 3, "api_key": "SECRET"}
        ),
        state_dir=tmp_path / "state",
    )
    captured = capsys.readouterr()
    assert rc == 3
    assert prompt_called is False
    assert "SECRET" not in captured.out
    assert json.loads(out_file.read_text(encoding="utf-8"))["input_is_path"] is True


def test_cancelled_form_returns_distinct_exit_code_without_running_or_saving_history(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = (FIXTURES_DIR / "exclusive_group.py").resolve()
    state_dir = tmp_path / "state"
    code = main(
        [str(script)],
        confirm=lambda _p: True,
        run_form=lambda _cmd, _script, _py, _dry, _hv, _hs: None,
        state_dir=state_dir,
    )
    captured = capsys.readouterr()
    assert code == EXIT_CANCELLED
    assert captured.out == ""
    assert not history_path_for(script, state_dir=state_dir).exists()


def test_dry_run_declined_aborts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = (FIXTURES_DIR / "exclusive_group.py").resolve()
    code = main([str(script), "--dry-run"], confirm=lambda _p: False, state_dir=tmp_path / "state")
    captured = capsys.readouterr()
    assert code == 130
    assert captured.out == ""
    assert "aborted" in captured.err.lower()


def test_no_argparse_prompts_before_help_and_declining_does_not_exec(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sentinel = tmp_path / "executed.txt"
    monkeypatch.setenv("FORMRUN_SENTINEL_PATH", str(sentinel))
    script = (FIXTURES_DIR / "no_argparse.py").resolve()
    prompt_called = False

    def confirm(_path: Path) -> bool:
        nonlocal prompt_called
        prompt_called = True
        return False

    code = main([str(script), "--dry-run"], confirm=confirm, state_dir=tmp_path / "state")
    captured = capsys.readouterr()
    assert code == 130
    assert prompt_called is True
    assert not sentinel.exists()
    assert "aborted" in captured.err.lower()


def test_non_executable_plain_file_exits_without_confirm(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    plain = tmp_path / "readme.txt"
    plain.write_text("just text\n", encoding="utf-8")
    prompt_called = False

    def confirm(_path: Path) -> bool:
        nonlocal prompt_called
        prompt_called = True
        return True

    code = main([str(plain), "--dry-run"], confirm=confirm, state_dir=tmp_path / "state")
    captured = capsys.readouterr()
    assert code == 1
    assert prompt_called is False
    assert "parseable --help" in captured.err.lower()


def test_help_executable_saves_guess_sidecar_and_reuses_on_next_run(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tool = tmp_path / "shell_tool.sh"
    shutil.copy2(FIXTURES_DIR / "shell_tool.sh", tool)
    state_dir = tmp_path / "state"
    config_dir = tmp_path / "cfg"
    confirm_calls = 0

    def confirm(_path: Path) -> bool:
        nonlocal confirm_calls
        confirm_calls += 1
        return True

    rc1 = main(
        [str(tool)],
        confirm=confirm,
        run_form=lambda cmd, _s, _p, _d, _hv, _hs: (
            FormResult(values={"output": str(tmp_path / "out.txt"), "input_file": str(tmp_path / "in.txt")})
            if cmd.guessed
            else None
        ),
        state_dir=state_dir,
        config_dir=config_dir,
    )
    assert rc1 == 0
    assert confirm_calls == 1
    captured1 = capsys.readouterr()
    assert "guessed parameters" in captured1.err.lower()
    saved_sidecar = sidecar_path_for(tool)
    assert saved_sidecar.is_file()
    raw = saved_sidecar.read_text(encoding="utf-8")
    assert raw.startswith("# Auto-generated guess")
    assert "guessed = true" in raw

    rc2 = main(
        [str(tool), "--dry-run"],
        confirm=confirm,
        run_form=lambda cmd, _s, _p, _d, _hv, _hs: (
            FormResult(values={"output": str(tmp_path / "out2.txt"), "input_file": str(tmp_path / "in.txt")})
            if cmd.guessed
            else None
        ),
        state_dir=state_dir,
        config_dir=config_dir,
    )
    assert rc2 == 0
    assert confirm_calls == 1
    assert "unreviewed --help guess" in capsys.readouterr().err.lower()


def test_path_lookup_resolves_bare_command_name(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tool = bin_dir / "my-formrun-tool"
    shutil.copy2(FIXTURES_DIR / "shell_tool.sh", tool)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    rc = main(
        ["my-formrun-tool", "--dry-run"],
        confirm=lambda _p: True,
        run_form=lambda _cmd, _s, _p, _d, _hv, _hs: FormResult(
            values={"output": "out.csv", "input_file": "in.csv"}
        ),
        state_dir=tmp_path / "state",
        config_dir=tmp_path / "cfg",
    )
    assert rc == 0


def test_dry_run_reports_missing_required_args(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = (FIXTURES_DIR / "all_actions.py").resolve()
    code = main(
        [str(script), "--dry-run"],
        confirm=lambda _p: True,
        run_form=lambda _cmd, _script, _py, _dry, _hv, _hs: FormResult(values={}),
        state_dir=tmp_path / "state",
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "source" in captured.err


def test_missing_script_returns_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main([str(tmp_path / "missing.py"), "--dry-run"], confirm=lambda _p: True)
    captured = capsys.readouterr()
    assert code == 1
    assert "not found" in captured.err.lower()
