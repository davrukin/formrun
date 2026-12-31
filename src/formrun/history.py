"""Persist last-used non-secret form values under ``~/.local/state/formrun/<hash>.json``."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePath
from typing import Any

from formrun.schema import Command


def default_state_dir() -> Path:
    """Return the XDG state directory for formrun history files."""
    xdg_state = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg_state) if xdg_state else Path.home() / ".local" / "state"
    return base / "formrun"


def history_path_for(script_path: str | Path, *, state_dir: Path | None = None) -> Path:
    """Return the JSON history file path keyed by the SHA-256 of the resolved script path."""
    digest = hashlib.sha256(str(Path(script_path).resolve()).encode("utf-8")).hexdigest()
    target_dir = state_dir if state_dir is not None else default_state_dir()
    return target_dir / f"{digest}.json"


def _json_safe(value: Any) -> Any:
    if isinstance(value, PurePath):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _filter_level(command: Command, values: Mapping[str, Any]) -> dict[str, Any]:
    non_secret_dests = {param.dest for param in command.params if param.kind != "secret"}
    return {
        dest: _json_safe(value)
        for dest, value in values.items()
        if dest in non_secret_dests
    }


def strip_secrets(
    command: Command,
    values: Mapping[str, Any],
    subcommands: Sequence[tuple[str, Mapping[str, Any]]] = (),
) -> tuple[dict[str, Any], list[tuple[str, dict[str, Any]]]]:
    """Filter ``values`` and ``subcommands`` to keep only known non-secret params."""
    clean_values = _filter_level(command, values)
    clean_subs: list[tuple[str, dict[str, Any]]] = []

    current_cmd = command
    for sub_name, sub_values in subcommands:
        sub_map = {sub.name: sub for sub in current_cmd.subcommands}
        sub_cmd = sub_map.get(sub_name)
        if sub_cmd is None:
            break
        clean_subs.append((sub_name, _filter_level(sub_cmd, sub_values)))
        current_cmd = sub_cmd

    return clean_values, clean_subs


def save_history(
    script_path: str | Path,
    command: Command,
    values: Mapping[str, Any],
    subcommands: Sequence[tuple[str, Mapping[str, Any]]] = (),
    *,
    state_dir: Path | None = None,
) -> Path:
    """Save non-secret values for ``script_path`` atomically with mode ``0o600``."""
    clean_values, clean_subs = strip_secrets(command, values, subcommands)
    target = history_path_for(script_path, state_dir=state_dir)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target.parent, 0o700)

    payload = {
        "values": clean_values,
        "subcommands": [[name, sub_vals] for name, sub_vals in clean_subs],
    }
    encoded = json.dumps(payload, indent=2)

    fd, tmp_name = tempfile.mkstemp(prefix=".formrun-history-", suffix=".json", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(encoded)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


def load_history(
    script_path: str | Path,
    command: Command,
    *,
    state_dir: Path | None = None,
) -> tuple[dict[str, Any], list[tuple[str, dict[str, Any]]]]:
    """Load saved non-secret values for ``script_path``; return empty defaults on error."""
    target = history_path_for(script_path, state_dir=state_dir)
    if not target.is_file():
        return {}, []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}, []

    if not isinstance(data, dict):
        return {}, []

    raw_values = data.get("values")
    raw_subs = data.get("subcommands")
    if not isinstance(raw_values, dict):
        raw_values = {}

    parsed_subs: list[tuple[str, Mapping[str, Any]]] = []
    if isinstance(raw_subs, list):
        for entry in raw_subs:
            if (
                isinstance(entry, list)
                and len(entry) == 2
                and isinstance(entry[0], str)
                and isinstance(entry[1], dict)
            ):
                parsed_subs.append((entry[0], entry[1]))
            else:
                break

    return strip_secrets(command, raw_values, parsed_subs)
