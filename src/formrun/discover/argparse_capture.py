"""Discovery using subprocess capture of argparse parsers."""

from __future__ import annotations

import ast
import json
import subprocess
import tempfile
from pathlib import Path

from formrun.run import build_capture_command, resolve_python, run_with_timeout
from formrun.schema import Command, command_from_dict

NO_PARSER_EXIT_CODE = 3
HELPER_PATH = Path(__file__).resolve().parent.parent / "capture_helper.py"


class DiscoveryError(RuntimeError):
    """Base error for parameter discovery failures."""


class CaptureError(DiscoveryError):
    """Raised when running the argparse capture helper fails."""


class CaptureTimeoutError(CaptureError):
    """Raised when the argparse capture helper exceeds its timeout."""


def _resolve_local_module(
    current_file: Path,
    root_dir: Path,
    module_name: str | None,
    level: int = 0,
) -> list[Path]:
    """Resolve an import target strictly inside ``root_dir`` without executing anything."""
    candidates: list[Path] = []
    if level > 0:
        base = current_file.parent
        for _ in range(level - 1):
            base = base.parent
    else:
        base = root_dir

    rel_parts = module_name.split(".") if module_name else []
    target = base.joinpath(*rel_parts) if rel_parts else base
    for possible in (target.with_suffix(".py"), target / "__init__.py"):
        try:
            resolved = possible.resolve()
        except OSError:
            continue
        if resolved.is_file() and resolved.is_relative_to(root_dir):
            candidates.append(resolved)
    return candidates


def _imports_argparse_recursive(
    file_path: Path,
    root_dir: Path,
    depth: int,
    max_depth: int,
    visited: set[Path],
) -> bool:
    if file_path in visited:
        return False
    visited.add(file_path)

    try:
        source = file_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(file_path))
    except (OSError, UnicodeDecodeError, SyntaxError):
        return False

    local_targets: list[Path] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "argparse" or alias.name.startswith("argparse."):
                    return True
                if depth < max_depth:
                    local_targets.extend(_resolve_local_module(file_path, root_dir, alias.name))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level == 0 and (module == "argparse" or module.startswith("argparse.")):
                return True
            if depth < max_depth:
                local_targets.extend(
                    _resolve_local_module(file_path, root_dir, node.module, level=node.level)
                )
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    qualified = f"{module}.{alias.name}" if module else alias.name
                    local_targets.extend(
                        _resolve_local_module(file_path, root_dir, qualified, level=node.level)
                    )

    for target in local_targets:
        if _imports_argparse_recursive(target, root_dir, depth + 1, max_depth, visited):
            return True
    return False


def imports_argparse(script_path: str | Path, *, max_depth: int = 3) -> bool:
    """Return True if ``script_path`` directly or indirectly imports ``argparse``."""
    resolved = Path(script_path).resolve()
    return _imports_argparse_recursive(resolved, resolved.parent, 0, max_depth, set())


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
            proc = run_with_timeout(cmd, timeout=timeout, cwd=script.parent)
        except subprocess.TimeoutExpired as exc:
            raise CaptureTimeoutError(
                f"Timed out after {timeout}s capturing argparse schema from {script}"
            ) from exc
        except OSError as exc:
            raise CaptureError(f"Failed to run capture interpreter for {script}: {exc}") from exc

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
