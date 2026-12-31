"""Execute target scripts outside the TUI with interpreter and PEP 723 resolution."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePath
from typing import Any, TextIO

from formrun.argv import SECRET_MASK, ArgvError, _is_sequence_value, _matches_default, _normalize_tristate, build_argv, validate_values
from formrun.schema import Command

MAIN_SHIM_PATH = Path(__file__).resolve().parent / "main_shim.py"

PEP723_RE = re.compile(
    r"(?m)^# /// (?P<type>[a-zA-Z0-9-]+)$\s(?P<content>(^#(| .*)$\s)+)^# ///$"
)


def has_pep723_metadata(script_path: str | Path) -> bool:
    """Return True if ``script_path`` contains a valid PEP 723 ``# /// script`` block."""
    try:
        text = Path(script_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False

    for match in PEP723_RE.finditer(text):
        if match.group("type") != "script":
            continue
        lines = []
        for line in match.group("content").splitlines():
            if line.startswith("# "):
                lines.append(line[2:])
            elif line == "#":
                lines.append("")
        try:
            tomllib.loads("\n".join(lines))
        except tomllib.TOMLDecodeError:
            return False
        return True
    return False


def resolve_python(script_path: str | Path, python: str | Path | None = None) -> Path:
    """Select the Python interpreter for running discovery or the target script."""
    if python is not None:
        return Path(python)

    venv_bin = Path(script_path).resolve().parent / ".venv" / "bin"
    for candidate_name in ("python", "python3"):
        candidate = venv_bin / candidate_name
        if candidate.is_file():
            return candidate

    return Path(sys.executable)


def _require_uv() -> str:
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError(
            "Script declares PEP 723 inline metadata, but 'uv' was not found on PATH."
        )
    return uv


def is_python_script(script_path: str | Path) -> bool:
    """Return True if ``script_path`` looks like a Python script by suffix or shebang."""
    path = Path(script_path)
    if path.suffix.lower() in {".py", ".pyw"}:
        return True
    try:
        with path.open("rb") as handle:
            head = handle.read(256)
    except OSError:
        return False
    if head.startswith(b"#!"):
        first_line = head.splitlines()[0].decode("latin-1").lower()
        return "python" in first_line or "uv run" in first_line
    return False


def can_execute(script_path: str | Path, *, python: str | Path | None = None) -> bool:
    """Return True if ``script_path`` can be invoked via Python, ``uv``, or directly."""
    script = Path(script_path).resolve()
    if python is not None or has_pep723_metadata(script) or is_python_script(script):
        return True
    return os.access(script, os.X_OK)


def build_script_command(
    script_path: str | Path,
    script_argv: Sequence[str] = (),
    *,
    python: str | Path | None = None,
) -> list[str]:
    """Build the full argv list to execute ``script_path`` with ``script_argv``."""
    script = Path(script_path).resolve()
    if python is not None:
        return [str(Path(python)), str(script), *script_argv]
    if has_pep723_metadata(script):
        uv = _require_uv()
        # Do not insert '--' between script and script_argv: uv forwards args directly.
        return [uv, "run", "--script", str(script), *script_argv]
    if is_python_script(script):
        return [str(resolve_python(script)), str(script), *script_argv]
    if not os.access(script, os.X_OK):
        raise RuntimeError(f"{script} is not executable")
    return [str(script), *script_argv]


def _build_helper_command(
    script_path: str | Path,
    helper_path: str | Path,
    helper_args: Sequence[str],
    *,
    python: str | Path | None = None,
) -> list[str]:
    script = Path(script_path).resolve()
    if python is not None:
        return [str(Path(python)), str(helper_path), str(script), *helper_args]
    if has_pep723_metadata(script):
        uv = _require_uv()
        return [
            uv,
            "run",
            "--no-project",
            "--isolated",
            "--with-requirements",
            str(script),
            "python",
            str(helper_path),
            str(script),
            *helper_args,
        ]
    return [str(resolve_python(script)), str(helper_path), str(script), *helper_args]


def build_capture_command(
    script_path: str | Path,
    helper_path: str | Path,
    out_path: str | Path,
    *,
    python: str | Path | None = None,
) -> list[str]:
    """Build the full argv list to run ``capture_helper.py`` in the target environment."""
    return _build_helper_command(script_path, helper_path, [str(out_path)], python=python)


def build_main_payload(
    command: Command,
    values: Mapping[str, Any],
    *,
    mask_secrets: bool = False,
) -> dict[str, Any]:
    """Validate ``values`` and serialize kwargs/types payload for ``main_shim.py``."""
    errors = validate_values(command, values)
    if errors:
        raise ArgvError(errors)

    kwargs: dict[str, Any] = {}
    types: dict[str, str] = {}

    for param in command.params:
        if param.dest not in values:
            continue
        val = values[param.dest]

        if param.kind == "flag":
            if bool(val):
                kwargs[param.dest] = True
            continue

        if param.kind == "tristate":
            norm, _err = _normalize_tristate(param, val)
            if norm is None:
                continue
            if not param.required and isinstance(param.default, bool) and norm is param.default:
                continue
            kwargs[param.dest] = norm
            continue

        if param.kind == "path":
            if param.is_multi:
                if val is None or not _is_sequence_value(val):
                    continue
                items = [str(item) for item in val]
                if not items:
                    continue
                if not param.required and _matches_default(param, items):
                    continue
                kwargs[param.dest] = items
                types[param.dest] = "list[path]"
            else:
                if val is None or (val == "" and param.default is None):
                    continue
                str_val = str(val)
                if not param.required and _matches_default(param, str_val):
                    continue
                kwargs[param.dest] = str_val
                types[param.dest] = "path"
            continue

        if param.kind == "secret":
            if val is None or (val == "" and param.default is None):
                continue
            if not param.required and _matches_default(param, val):
                continue
            kwargs[param.dest] = SECRET_MASK if mask_secrets else str(val)
            continue

        if param.is_multi:
            if val is None or not _is_sequence_value(val):
                continue
            items = [str(item) if isinstance(item, PurePath) else item for item in val]
            if not items:
                continue
            if not param.required and _matches_default(param, items):
                continue
            kwargs[param.dest] = items
            continue

        if val is None or (val == "" and param.default is None):
            continue
        norm_val = str(val) if isinstance(val, PurePath) else val
        if not param.required and _matches_default(param, norm_val):
            continue
        kwargs[param.dest] = norm_val

    return {"kwargs": kwargs, "types": types}


def build_main_shim_command(
    script_path: str | Path,
    payload: Mapping[str, Any],
    *,
    python: str | Path | None = None,
) -> list[str]:
    """Build the full argv list to run ``main_shim.py`` in the target environment."""
    return _build_helper_command(
        script_path,
        MAIN_SHIM_PATH,
        [json.dumps(payload)],
        python=python,
    )


def format_command_preview(
    script_path: str | Path,
    command: Command,
    values: Mapping[str, Any],
    *,
    subcommands: Sequence[tuple[str, Mapping[str, Any]]] = (),
    python: str | Path | None = None,
) -> str:
    """Format the command line with secret values masked for display."""
    if command.invocation == "main":
        masked_payload = build_main_payload(command, values, mask_secrets=True)
        display_cmd = build_main_shim_command(script_path, masked_payload, python=python)
        return shlex.join(display_cmd)

    masked_argv = build_argv(
        command,
        values,
        subcommands=subcommands,
        mask_secrets=True,
    )
    display_cmd = build_script_command(script_path, masked_argv, python=python)
    return shlex.join(display_cmd)


def run_command(
    script_path: str | Path,
    command: Command,
    values: Mapping[str, Any],
    *,
    subcommands: Sequence[tuple[str, Mapping[str, Any]]] = (),
    python: str | Path | None = None,
    dry_run: bool = False,
    stream: TextIO | None = None,
) -> int:
    """Print the masked command and execute the target script in the real terminal."""
    if command.invocation == "main":
        real_payload = build_main_payload(command, values, mask_secrets=False)
        masked_payload = build_main_payload(command, values, mask_secrets=True)
        real_cmd = build_main_shim_command(script_path, real_payload, python=python)
        display_cmd = build_main_shim_command(script_path, masked_payload, python=python)
    else:
        real_argv = build_argv(command, values, subcommands=subcommands)
        masked_argv = build_argv(
            command,
            values,
            subcommands=subcommands,
            mask_secrets=True,
        )
        real_cmd = build_script_command(script_path, real_argv, python=python)
        display_cmd = build_script_command(script_path, masked_argv, python=python)

    out = stream if stream is not None else sys.stdout
    out.write(f"{shlex.join(display_cmd)}\n")
    out.flush()

    if dry_run:
        return 0

    try:
        proc = subprocess.run(real_cmd, check=False)
    except KeyboardInterrupt:
        return 130
    return proc.returncode
