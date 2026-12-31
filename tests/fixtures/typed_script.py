"""Fixture with a representable typed ``main()`` function (no argparse)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal


def main(
    input_file: Path,
    count: int = 2,
    ratio: float = 0.5,
    verbose: bool = False,
    color: bool = True,
    mode: Literal["fast", "slow"] = "fast",
    tags: list[str] = [],  # noqa: B006
    extra_paths: list[Path] = [],  # noqa: B006
    api_key: str = "",
    note: str | None = None,
) -> int:
    payload = {
        "input_file": str(input_file),
        "input_is_path": isinstance(input_file, Path),
        "count": count,
        "ratio": ratio,
        "verbose": verbose,
        "color": color,
        "mode": mode,
        "tags": tags,
        "extra_paths": [str(p) for p in extra_paths],
        "extra_all_path": all(isinstance(p, Path) for p in extra_paths),
        "api_key": api_key,
        "note": note,
    }
    encoded = json.dumps(payload)
    out_path = os.environ.get("FORMRUN_TYPED_OUT")
    if out_path:
        Path(out_path).write_text(encoded, encoding="utf-8")
    print(encoded)
    return count


if __name__ == "__main__":
    raise RuntimeError("must not run __main__ block when invoked via main_shim")
