"""Command-line interface for formrun."""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from formrun import __version__
from formrun.argv import USE_CONST, ArgvError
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
from formrun.schema import Command, Param

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_VALIDATION = 2
EXIT_CANCELLED = 3
EXIT_ABORTED = 130


def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="formrun",
        description="Discover a script's parameters, show a terminal form, and run it.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"formrun {__version__}",
    )
    parser.add_argument(
        "script",
        help="Path to the target script or executable (or command name on PATH).",
    )
    parser.add_argument("--python", default=None, help="Path to the Python interpreter to use.")
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Automatically confirm executing the target for parameter discovery.",
    )
    parser.add_argument(
        "--no-tui",
        action="store_true",
        help="Run non-interactively using saved history, defaults, --subcommand, and --set.",
    )
    parser.add_argument(
        "--set",
        dest="set_values",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Set a parameter value in non-interactive mode (repeatable).",
    )
    parser.add_argument(
        "--subcommand",
        dest="subcommands",
        action="append",
        default=[],
        metavar="NAME",
        help="Select a subcommand in non-interactive mode (repeatable for nesting).",
    )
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


def _validate_python(raw_python: str) -> str | None:
    candidate = Path(raw_python)
    if candidate.is_file():
        return str(candidate)
    found = shutil.which(raw_python)
    if found is not None:
        return found
    return None


def _normalize_form_result(result: FormResult | Mapping[str, Any]) -> FormResult:
    if isinstance(result, FormResult):
        return result
    return FormResult(values=dict(result))


def _coerce_param_value(param: Param, raw: str) -> Any:
    if param.nargs == "?" and param.const is not None and raw == USE_CONST:
        return USE_CONST
    if param.kind == "flag":
        low = raw.strip().lower()
        if low in {"1", "true", "yes", "on"}:
            return True
        if low in {"0", "false", "no", "off"}:
            return False
        raise ValueError(f"Invalid boolean {raw!r} for {param.dest!r}")
    if param.kind == "tristate":
        return raw.strip().lower()
    if param.kind in ("int", "count"):
        return int(raw.strip())
    if param.kind == "float":
        return float(raw.strip())
    return raw


def _build_noninteractive_result(
    command: Command,
    hist_values: Mapping[str, Any],
    hist_subcommands: Sequence[tuple[str, Mapping[str, Any]]],
    *,
    requested_subs: Sequence[str],
    raw_assignments: Sequence[str],
) -> FormResult:
    values: dict[str, Any] = dict(hist_values)
    subcommands: list[tuple[str, dict[str, Any]]] = []
    sub_cmds: list[Command] = []

    if requested_subs:
        current = command
        for sub_name in requested_subs:
            sub_map = {sub.name: sub for sub in current.subcommands}
            sub_cmd = sub_map.get(sub_name)
            if sub_cmd is None:
                valid = ", ".join(sub_map) or "none"
                raise ArgvError(
                    [f"Unknown subcommand {sub_name!r} for {current.name!r} (valid: {valid})"]
                )
            sub_cmds.append(sub_cmd)
            subcommands.append((sub_name, {}))
            current = sub_cmd
    else:
        current = command
        for sub_name, sub_vals in hist_subcommands:
            sub_map = {sub.name: sub for sub in current.subcommands}
            sub_cmd = sub_map.get(sub_name)
            if sub_cmd is None:
                break
            sub_cmds.append(sub_cmd)
            subcommands.append((sub_name, dict(sub_vals)))
            current = sub_cmd

    errors: list[str] = []
    for item in raw_assignments:
        if "=" not in item:
            errors.append(f"Invalid --set assignment {item!r}; expected KEY=VALUE")
            continue
        key, raw_val = item.split("=", 1)
        key = key.strip()
        target_cmd = command
        target_dict = values
        for s_cmd, (_s_name, s_dict) in reversed(list(zip(sub_cmds, subcommands, strict=True))):
            if any(p.dest == key for p in s_cmd.params):
                target_cmd = s_cmd
                target_dict = s_dict
                break
        param_map = {p.dest: p for p in target_cmd.params}
        param = param_map.get(key)
        if param is None:
            errors.append(f"Unknown parameter {key!r}")
            continue
        try:
            coerced = _coerce_param_value(param, raw_val)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if param.is_multi:
            existing = target_dict.get(key)
            if isinstance(existing, list):
                existing.append(coerced)
            else:
                target_dict[key] = [coerced]
        else:
            target_dict[key] = coerced

    if errors:
        raise ArgvError(errors)
    return FormResult(values=values, subcommands=subcommands)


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
        return EXIT_ERROR

    resolved_python: str | None = None
    if args.python is not None:
        resolved_python = _validate_python(args.python)
        if resolved_python is None:
            sys.stderr.write(f"formrun: Python interpreter not found: {args.python}\n")
            return EXIT_ERROR

    if confirm is not None:
        argparse_confirm: Callable[[Path], bool] | None = confirm
        help_confirm: Callable[[Path], bool] | None = confirm
    elif args.yes:
        argparse_confirm = None
        help_confirm = None
    else:
        argparse_confirm = lambda p: confirm_discovery(p, mode="argparse")  # noqa: E731
        help_confirm = lambda p: confirm_discovery(p, mode="help")  # noqa: E731

    try:
        discovered = discover_with_source(
            script_path,
            python=resolved_python,
            confirm=argparse_confirm,
            confirm_help=help_confirm,
            allow_exec=args.yes,
            config_dir=config_dir,
        )
    except DiscoveryAbortedError:
        sys.stderr.write("formrun: discovery aborted.\n")
        return EXIT_ABORTED
    except DiscoveryError as exc:
        sys.stderr.write(f"formrun: {exc}\n")
        return EXIT_ERROR

    if discovered is None:
        sys.stderr.write(
            f"formrun: no sidecar, argparse parser, representable typed main(), or parseable --help output found for {script_path}.\n"
        )
        return EXIT_ERROR

    command, source = discovered

    if source == "help":
        saved = save_sidecar(script_path, command, config_dir=config_dir)
        sys.stderr.write(
            f"formrun: guessed parameters from --help; saved editable sidecar to {saved}\n"
        )
    elif source == "sidecar" and command.guessed:
        sys.stderr.write(
            "formrun: warning: using unreviewed --help guess sidecar; "
            "review and remove `guessed = true` once verified.\n"
        )
    elif args.save_sidecar:
        if source != "sidecar":
            saved = save_sidecar(script_path, command, config_dir=config_dir)
            sys.stderr.write(f"formrun: saved sidecar to {saved}\n")
        else:
            sys.stderr.write(f"formrun: sidecar already exists: {sidecar_path_for(script_path)}\n")

    hist_values, hist_subcommands = load_history(script_path, command, state_dir=state_dir)

    use_noninteractive = args.no_tui or (
        args.dry_run and run_form is None and not sys.stdin.isatty()
    )

    if use_noninteractive:
        try:
            result = _build_noninteractive_result(
                command,
                hist_values,
                hist_subcommands,
                requested_subs=args.subcommands,
                raw_assignments=args.set_values,
            )
        except ArgvError as exc:
            sys.stderr.write("formrun: cannot build command:\n")
            for err in exc.errors:
                sys.stderr.write(f"  - {err}\n")
            return EXIT_VALIDATION
    elif run_form is not None:
        raw_result = run_form(
            command,
            script_path,
            resolved_python,
            args.dry_run,
            hist_values,
            hist_subcommands,
        )
        if raw_result is None:
            return EXIT_CANCELLED
        result = _normalize_form_result(raw_result)
    else:
        raw_result = launch_form(
            command,
            script_path=script_path,
            python=resolved_python,
            dry_run=args.dry_run,
            initial_values=hist_values,
            initial_subcommands=hist_subcommands,
        )
        if raw_result is None:
            return EXIT_CANCELLED
        result = _normalize_form_result(raw_result)

    if not args.dry_run:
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
            python=resolved_python,
            dry_run=args.dry_run,
        )
    except ArgvError as exc:
        sys.stderr.write("formrun: cannot build command:\n")
        for err in exc.errors:
            sys.stderr.write(f"  - {err}\n")
        return EXIT_VALIDATION
    except RuntimeError as exc:
        sys.stderr.write(f"formrun: {exc}\n")
        return EXIT_ERROR
