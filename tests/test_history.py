"""Tests for history persistence and secret stripping."""

from __future__ import annotations

import json
import stat
from pathlib import Path

from formrun.history import history_path_for, load_history, save_history
from formrun.schema import Command, Param


def _sample_command() -> Command:
    return Command(
        name="app.py",
        params=[
            Param(dest="user", flags=["--user"], kind="text"),
            Param(dest="out", flags=["--out"], kind="path"),
            Param(dest="api_key", flags=["--api-key"], kind="secret"),
        ],
        subcommands=[
            Command(
                name="deploy",
                params=[
                    Param(dest="region", flags=["--region"], kind="text"),
                    Param(dest="token", flags=["--token"], kind="secret"),
                ],
            )
        ],
    )


def test_history_saves_with_0600_and_never_persists_secrets(tmp_path: Path) -> None:
    script = tmp_path / "app.py"
    script.write_text("", encoding="utf-8")
    state_dir = tmp_path / "state"
    cmd = _sample_command()

    path = save_history(
        script,
        cmd,
        {"user": "alice", "out": Path("/tmp/a.txt"), "api_key": "ROOT-SECRET", "stale": "x"},
        subcommands=[("deploy", {"region": "us-west-2", "token": "SUB-SECRET", "old": 1})],
        state_dir=state_dir,
    )
    assert path == history_path_for(script, state_dir=state_dir)
    assert path.suffix == ".json"
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600

    raw = path.read_text(encoding="utf-8")
    assert "ROOT-SECRET" not in raw
    assert "SUB-SECRET" not in raw
    assert "stale" not in raw
    assert "old" not in raw

    values, subs = load_history(script, cmd, state_dir=state_dir)
    assert values == {"user": "alice", "out": "/tmp/a.txt"}
    assert subs == [("deploy", {"region": "us-west-2"})]


def test_history_strips_injected_secrets_and_handles_corrupt_files(tmp_path: Path) -> None:
    script = tmp_path / "app.py"
    script.write_text("", encoding="utf-8")
    state_dir = tmp_path / "state"
    cmd = _sample_command()

    path = history_path_for(script, state_dir=state_dir)
    assert load_history(script, cmd, state_dir=state_dir) == ({}, [])

    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "values": {"user": "bob", "api_key": "LEAKED", "unknown": 123},
                "subcommands": [["deploy", {"region": "eu", "token": "LEAKED-SUB"}]],
            }
        ),
        encoding="utf-8",
    )
    values, subs = load_history(script, cmd, state_dir=state_dir)
    assert values == {"user": "bob"}
    assert subs == [("deploy", {"region": "eu"})]

    path.write_text("{not valid json", encoding="utf-8")
    assert load_history(script, cmd, state_dir=state_dir) == ({}, [])
