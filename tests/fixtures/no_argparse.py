"""Fixture without argparse that must NEVER execute during capture."""

from __future__ import annotations

import os
from pathlib import Path

sentinel = os.environ.get("FORMRUN_SENTINEL_PATH")
if sentinel:
    Path(sentinel).write_text("EXECUTED", encoding="utf-8")

print("This script does not use argparse.")
