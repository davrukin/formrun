"""Parameter discovery entrypoints (sidecar -> argparse -> typed main -> --help)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from formrun.discover.argparse_capture import (
    CaptureError,
    CaptureTimeoutError,
    DiscoveryError,
    discover_argparse,
    imports_argparse,
    resolve_python,
)
from formrun.discover.help_parser import (
    HelpParseError,
    HelpTimeoutError,
    discover_help,
    parse_help_text,
)
from formrun.discover.sidecar import (
    SidecarError,
    discover_sidecar,
    fallback_sidecar_path_for,
    save_sidecar,
    sidecar_path_for,
)
from formrun.discover.typed_main import discover_typed_main
from formrun.run import can_execute
from formrun.schema import Command


class DiscoveryAbortedError(DiscoveryError):
    """Raised when the user declines confirmation before executing a target for discovery."""


class DiscoveryConfirmationRequiredError(DiscoveryAbortedError):
    """Raised when discovery would execute a target without ``confirm`` or ``allow_exec=True``."""


def _authorize_execution(
    script: Path,
    prompter: Callable[[Path], bool] | None,
    *,
    allow_exec: bool,
) -> None:
    if prompter is not None:
        if not prompter(script):
            raise DiscoveryAbortedError(f"discovery aborted for {script}")
        return
    if allow_exec:
        return
    raise DiscoveryConfirmationRequiredError(
        f"Confirmation required before executing {script} for discovery; "
        "pass confirm=... or allow_exec=True"
    )


def discover_with_source(
    script_path: str | Path,
    *,
    python: str | Path | None = None,
    timeout: float = 10.0,
    confirm: Callable[[Path], bool] | None = None,
    confirm_help: Callable[[Path], bool] | None = None,
    allow_exec: bool = False,
    config_dir: Path | None = None,
) -> tuple[Command, str] | None:
    """Discover a command schema using the first source that succeeds.

    Fails closed by default: executing ``argparse`` capture or ``--help`` requires
    either a ``confirm`` callback returning True or ``allow_exec=True``.

    Order:
    1. Adjacent TOML sidecar (``SCRIPT.formrun.toml``) or config-dir fallback
    2. ``argparse`` subprocess capture (requires AST guard and confirmation)
    3. Typed ``main()`` AST inspection (never executes the target script)
    4. ``--help`` parsing for any executable (requires confirmation and timeout)
    """
    script = Path(script_path).resolve()

    sidecar = discover_sidecar(script, config_dir=config_dir)
    if sidecar is not None:
        return sidecar, "sidecar"

    if imports_argparse(script):
        _authorize_execution(script, confirm, allow_exec=allow_exec)
        captured = discover_argparse(script, python=python, timeout=timeout)
        if captured is not None:
            return captured, "argparse"

    typed = discover_typed_main(script)
    if typed is not None:
        return typed, "typed_main"

    if can_execute(script, python=python):
        help_prompter = confirm_help if confirm_help is not None else confirm
        _authorize_execution(script, help_prompter, allow_exec=allow_exec)
        guessed = discover_help(script, python=python, timeout=timeout)
        if guessed is not None:
            return guessed, "help"

    return None


def discover(
    script_path: str | Path,
    *,
    python: str | Path | None = None,
    timeout: float = 10.0,
    confirm: Callable[[Path], bool] | None = None,
    allow_exec: bool = False,
    config_dir: Path | None = None,
) -> Command | None:
    """Discover a command schema using the first source that succeeds (fail closed by default)."""
    result = discover_with_source(
        script_path,
        python=python,
        timeout=timeout,
        confirm=confirm,
        allow_exec=allow_exec,
        config_dir=config_dir,
    )
    return result[0] if result is not None else None


__all__ = [
    "CaptureError",
    "CaptureTimeoutError",
    "DiscoveryAbortedError",
    "DiscoveryConfirmationRequiredError",
    "DiscoveryError",
    "HelpParseError",
    "HelpTimeoutError",
    "SidecarError",
    "discover",
    "discover_argparse",
    "discover_help",
    "discover_sidecar",
    "discover_typed_main",
    "discover_with_source",
    "fallback_sidecar_path_for",
    "imports_argparse",
    "parse_help_text",
    "resolve_python",
    "save_sidecar",
    "sidecar_path_for",
]
