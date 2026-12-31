"""Command-line interface for formrun."""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from formrun.argv import ArgvError
from formrun.discover import (
    DiscoveryAbortedError,
    DiscoveryError,
    discover_with_source,
    save_sidecar,
    sidecar_path_for,
)
from formrun.form import FormResult, launch_form
from formrun.history import load_history, save_history
from formrun.run import run_command
from formrun.schema import Command


def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="formrun",
        description="Discover a script's parameters, show a terminal form, and run it.",
    )
    parser.add_argument(
        "script",
        help="Path to the target script or executable (or command name on PATH).",
    )
    parser.add_argument("--python", default=None, help="Path to the Python interpreter to use.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the final command and do not run it.",
    )
    parser.add_argument(
        "--save-sidecar",
        action="store_true",
        help="Save the discovered schema to SCRIPT.formrun.toml.",
    )
    return parser


def confirm_discovery(script_path: Path, *, mode: str = "argparse") -> bool:
    """Prompt the user before executing ``script_path`` for parameter discovery."""
    if mode == "help":
        prompt = (
            f"Run {script_path} --help to guess parameters? "
            "(Warning: some scripts ignore --help and run normally) [y/N] "
        )
    else:
        prompt = f"Execute {script_path} to discover parameters? [y/N] "
    sys.stderr.write(prompt)
    sys.stderr.flush()
    try:
        answer = sys.stdin.readline()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer.strip().lower() in {"y", "yes"}


def _resolve_target(raw_script: str) -> Path | None:
    candidate = Path(raw_script)
    if candidate.is_file():
        return candidate.resolve()
    if "/" not in raw_script:
        found = shutil.which(raw_script)
        if found is not None:
            return Path(found).resolve()
    return None


def _normalize_form_result(result: FormResult | Mapping[str, Any]) -> FormResult:
    if isinstance(result, FormResult):
        return result
    return FormResult(values=dict(result))


def main(
    argv: Sequence[str] | None = None,
    *,
    confirm: Callable[[Path], bool] | None = None,
    run_form: (
        Callable[
            [
                Command,
                Path,
                str | None,
                bool,
                dict[str, Any],
                list[tuple[str, dict[str, Any]]],
            ],
            FormResult | Mapping[str, Any] | None,
        ]
        | None
    ) = None,
    state_dir: Path | None = None,
    config_dir: Path | None = None,
) -> int:
    parser = build_cli_parser()
    args = parser.parse_args(argv)

    script_path = _resolve_target(args.script)
    if script_path is None:
        sys.stderr.write(f"formrun: script not found: {Path(args.script).resolve()}\n")
        return 1

    if confirm is not None:
        argparse_confirm = confirm
        help_confirm = confirm
    else:
        argparse_confirm = lambda p: confirm_discovery(p, mode="argparse")  # noqa: E731
        help_confirm = lambda p: confirm_discovery(p, mode="help")  # noqa: E731

    try:
        discovered = discover_with_source(
            script_path,
            python=args.python,
            confirm=argparse_confirm,
            confirm_help=help_confirm,
            config_dir=config_dir,
        )
    except DiscoveryAbortedError:
        sys.stderr.write("formrun: discovery aborted.\n")
        return 130
    except DiscoveryError as exc:
        sys.stderr.write(f"formrun: {exc}\n")
        return 1

    if discovered is None:
        sys.stderr.write(
            f"formrun: no sidecar, argparse parser, representable typed main(), or parseable --help output found for {script_path}.\n"
        )
        return 1

    command, source = discovered

    if source == "help":
        saved = save_sidecar(script_path, command, config_dir=config_dir)
        sys.stderr.write(
            f"formrun: guessed parameters from --help; saved editable sidecar to {saved}\n"
        )
    elif args.save_sidecar:
        if source != "sidecar":
            saved = save_sidecar(script_path, command, config_dir=config_dir)
            sys.stderr.write(f"formrun: saved sidecar to {saved}\n")
        else:
            sys.stderr.write(f"formrun: sidecar already exists: {sidecar_path_for(script_path)}\n")

    hist_values, hist_subcommands = load_history(script_path, command, state_dir=state_dir)

    if run_form is not None:
        raw_result = run_form(
            command,
            script_path,
            args.python,
            args.dry_run,
            hist_values,
            hist_subcommands,
        )
    else:
        raw_result = launch_form(
            command,
            script_path=script_path,
            python=args.python,
            dry_run=args.dry_run,
            initial_values=hist_values,
            initial_subcommands=hist_subcommands,
        )

    if raw_result is None:
        return 0

    result = _normalize_form_result(raw_result)
    save_history(
        script_path,
        command,
        result.values,
        result.subcommands,
        state_dir=state_dir,
    )

    try:
        return run_command(
            script_path,
            command,
            result.values,
            subcommands=result.subcommands,
            python=args.python,
            dry_run=args.dry_run,
        )
    except ArgvError as exc:
        sys.stderr.write("formrun: cannot build command:\n")
        for err in exc.errors:
            sys.stderr.write(f"  - {err}\n")
        return 2
    except RuntimeError as exc:
        sys.stderr.write(f"formrun: {exc}\n")
        return 1
