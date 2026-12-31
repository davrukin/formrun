"""Discovery using subprocess capture of argparse parsers."""

from __future__ import annotations

import ast
import json
import subprocess
import tempfile
from pathlib import Path

from formrun.run import build_capture_command, resolve_python
from formrun.schema import Command, command_from_dict

NO_PARSER_EXIT_CODE = 3
HELPER_PATH = Path(__file__).resolve().parent.parent / "capture_helper.py"


class DiscoveryError(RuntimeError):
    """Base error for parameter discovery failures."""


class CaptureError(DiscoveryError):
    """Raised when running the argparse capture helper fails."""


class CaptureTimeoutError(CaptureError):
    """Raised when the argparse capture helper exceeds its timeout."""


def imports_argparse(script_path: str | Path) -> bool:
    """Return True if ``script_path`` contains an import of ``argparse``."""
    try:
        source = Path(script_path).read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(script_path))
    except (OSError, UnicodeDecodeError, SyntaxError):
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "argparse" or alias.name.startswith("argparse."):
                    return True
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "argparse" or module.startswith("argparse."):
                return True
    return False


def discover_argparse(
    script_path: str | Path,
    *,
    python: str | Path | None = None,
    timeout: float = 10.0,
) -> Command | None:
    """Capture an ``argparse`` parser from ``script_path`` in a subprocess."""
    script = Path(script_path).resolve()
    if not imports_argparse(script):
        return None

    with tempfile.TemporaryDirectory(prefix="formrun-capture-") as tmpdir:
        out_file = Path(tmpdir) / "schema.json"
        try:
            cmd = build_capture_command(script, HELPER_PATH, out_file, python=python)
        except RuntimeError as exc:
            raise CaptureError(str(exc)) from exc
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise CaptureTimeoutError(
                f"Timed out after {timeout}s capturing argparse schema from {script}"
            ) from exc

        if proc.returncode == NO_PARSER_EXIT_CODE:
            return None
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip() or "no output"
            raise CaptureError(
                f"Capture helper exited with code {proc.returncode} for {script}: {detail}"
            )
        if not out_file.is_file():
            return None

        data = json.loads(out_file.read_text(encoding="utf-8"))
        return command_from_dict(data)


__all__ = [
    "CaptureError",
    "CaptureTimeoutError",
    "DiscoveryError",
    "HELPER_PATH",
    "NO_PARSER_EXIT_CODE",
    "discover_argparse",
    "imports_argparse",
    "resolve_python",
]
