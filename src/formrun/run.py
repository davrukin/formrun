"""Execute target scripts outside the TUI with interpreter and PEP 723 resolution."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePath
from typing import Any, TextIO

from formrun.argv import (
    SECRET_MASK,
    ArgvError,
    build_argv,
    is_sequence_value,
    matches_default,
    normalize_tristate,
    validate_values,
)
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


def run_with_timeout(
    cmd: Sequence[str],
    *,
    timeout: float,
    cwd: str | Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``cmd`` with ``stdin=DEVNULL`` in its own session and kill its process group on timeout."""
    proc = subprocess.Popen(
        list(cmd),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=str(cwd) if cwd is not None else None,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.communicate()
        raise
    return subprocess.CompletedProcess(list(cmd), proc.returncode, stdout, stderr)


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
            norm, _err = normalize_tristate(param, val)
            if norm is None:
                continue
            if not param.required and isinstance(param.default, bool) and norm is param.default:
                continue
            kwargs[param.dest] = norm
            continue

        if param.kind == "path":
            if param.is_multi:
                if val is None or not is_sequence_value(val):
                    continue
                items = [str(item) for item in val]
                if not items:
                    continue
                if not param.required and matches_default(param, items):
                    continue
                kwargs[param.dest] = items
                types[param.dest] = "list[path]"
            else:
                if val is None or (val == "" and param.default is None):
                    continue
                str_val = str(val)
                if not param.required and matches_default(param, str_val):
                    continue
                kwargs[param.dest] = str_val
                types[param.dest] = "path"
            continue

        if param.kind == "secret":
            if val is None or (val == "" and param.default is None):
                continue
            if not param.required and matches_default(param, val):
                continue
            kwargs[param.dest] = SECRET_MASK if mask_secrets else str(val)
            continue

        if param.is_multi:
            if val is None or not is_sequence_value(val):
                continue
            items = [str(item) if isinstance(item, PurePath) else item for item in val]
            if not items:
                continue
            if not param.required and matches_default(param, items):
                continue
            kwargs[param.dest] = items
            continue

        if val is None or (val == "" and param.default is None):
            continue
        norm_val = str(val) if isinstance(val, PurePath) else val
        if not param.required and matches_default(param, norm_val):
            continue
        kwargs[param.dest] = norm_val

    return {"kwargs": kwargs, "types": types}


def build_main_shim_command(
    script_path: str | Path,
    payload: Mapping[str, Any] | None = None,
    *,
    payload_file: str | Path | None = None,
    python: str | Path | None = None,
) -> list[str]:
    """Build the full argv list to run ``main_shim.py`` in the target environment."""
    if payload_file is not None:
        return _build_helper_command(
            script_path,
            MAIN_SHIM_PATH,
            ["--payload-file", str(payload_file)],
            python=python,
        )
    if payload is None:
        raise ValueError("Either payload or payload_file must be provided")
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


def _write_private_payload(directory: Path, payload: Mapping[str, Any]) -> Path:
    os.chmod(directory, 0o700)
    payload_path = directory / "payload.json"
    fd = os.open(payload_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload))
    return payload_path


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
    out = stream if stream is not None else sys.stdout

    if command.invocation == "main":
        real_payload = build_main_payload(command, values, mask_secrets=False)
        masked_payload = build_main_payload(command, values, mask_secrets=True)
        display_cmd = build_main_shim_command(script_path, masked_payload, python=python)
        out.write(f"{shlex.join(display_cmd)}\n")
        out.flush()
        if dry_run:
            return 0
        with tempfile.TemporaryDirectory(prefix="formrun-payload-") as tmpdir:
            payload_path = _write_private_payload(Path(tmpdir), real_payload)
            real_cmd = build_main_shim_command(
                script_path,
                payload_file=payload_path,
                python=python,
            )
            try:
                proc = subprocess.run(real_cmd, check=False)
            except KeyboardInterrupt:
                return 130
            except OSError as exc:
                raise RuntimeError(f"Failed to execute {real_cmd[0]}: {exc}") from exc
            return proc.returncode

    real_argv = build_argv(command, values, subcommands=subcommands)
    masked_argv = build_argv(
        command,
        values,
        subcommands=subcommands,
        mask_secrets=True,
    )
    real_cmd = build_script_command(script_path, real_argv, python=python)
    display_cmd = build_script_command(script_path, masked_argv, python=python)

    out.write(f"{shlex.join(display_cmd)}\n")
    out.flush()

    if dry_run:
        return 0

    try:
        proc = subprocess.run(real_cmd, check=False)
    except KeyboardInterrupt:
        return 130
    except OSError as exc:
        raise RuntimeError(f"Failed to execute {real_cmd[0]}: {exc}") from exc
    return proc.returncode
