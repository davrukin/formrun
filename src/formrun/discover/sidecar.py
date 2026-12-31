"""TOML sidecar discovery and atomic writer (``SCRIPT.formrun.toml``)."""

from __future__ import annotations

import hashlib
import os
import tempfile
import tomllib
from pathlib import Path

import tomli_w

from formrun.discover.argparse_capture import DiscoveryError
from formrun.schema import Command, command_from_dict, command_to_toml_dict

GUESS_HEADER = (
    "# Auto-generated guess from `--help` output by formrun.\n"
    "# Review and edit this file (kinds, required flags, defaults, nargs),\n"
    "# then remove `guessed = true` once verified.\n\n"
)


class SidecarError(DiscoveryError):
    """Raised when reading or validating a ``SCRIPT.formrun.toml`` sidecar fails."""


def default_config_dir() -> Path:
    """Return the XDG config fallback directory for sidecars of read-only executables."""
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg_config) if xdg_config else Path.home() / ".config"
    return base / "formrun" / "sidecars"


def sidecar_path_for(script_path: str | Path) -> Path:
    """Return the sidecar TOML path adjacent to ``script_path``."""
    resolved = Path(script_path).resolve()
    return resolved.parent / f"{resolved.name}.formrun.toml"


def fallback_sidecar_path_for(
    script_path: str | Path,
    *,
    config_dir: Path | None = None,
) -> Path:
    """Return the fallback config-dir sidecar path when the executable dir is read-only."""
    resolved = Path(script_path).resolve()
    digest = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:12]
    target_dir = config_dir if config_dir is not None else default_config_dir()
    return target_dir / f"{resolved.name}-{digest}.formrun.toml"


def _atomic_write_text(target: Path, content: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=".formrun-sidecar-", suffix=".toml", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def discover_sidecar(
    script_path: str | Path,
    *,
    config_dir: Path | None = None,
) -> Command | None:
    """Load and validate ``SCRIPT.formrun.toml`` (or fallback config sidecar) if present."""
    candidates = (
        sidecar_path_for(script_path),
        fallback_sidecar_path_for(script_path, config_dir=config_dir),
    )
    path = next((cand for cand in candidates if cand.is_file()), None)
    if path is None:
        return None
    try:
        raw = path.read_text(encoding="utf-8")
        data = tomllib.loads(raw)
        return command_from_dict(data)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, KeyError, TypeError, ValueError) as exc:
        raise SidecarError(f"Invalid sidecar {path}: {exc}") from exc


def save_sidecar(
    script_path: str | Path,
    command: Command,
    *,
    config_dir: Path | None = None,
) -> Path:
    """Write ``command`` atomically as TOML to ``SCRIPT.formrun.toml`` (or fallback config dir)."""
    header = GUESS_HEADER if command.guessed else ""
    content = header + tomli_w.dumps(command_to_toml_dict(command))
    target = sidecar_path_for(script_path)
    try:
        _atomic_write_text(target, content)
        return target
    except (PermissionError, OSError):
        fallback = fallback_sidecar_path_for(script_path, config_dir=config_dir)
        fallback.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(fallback, content)
        return fallback
