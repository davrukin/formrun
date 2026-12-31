"""Fixture for paths with spaces/quotes, dash-prefixed values, and parse_intermixed_args."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(prog="paths_and_dashes.py")
    parser.add_argument("--input-file", type=Path, help="Single input path")
    parser.add_argument("--extra-files", nargs="+", type=Path, help="Multiple input paths")
    parser.add_argument("--attach", action="append", help="Repeatable attachment or value")
    parser.add_argument("--pattern", help="Pattern (may start with -)")
    parser.add_argument("-s", dest="short_val", help="Short-only value")
    parser.add_argument("--message", help="Potentially multiline message")
    parser.add_argument("dest_path", type=Path, help="Destination path positional")

    args = parser.parse_intermixed_args()
    data = {
        k: (
            str(v)
            if isinstance(v, Path)
            else [str(x) for x in v]
            if isinstance(v, list)
            else v
        )
        for k, v in vars(args).items()
    }
    print(json.dumps(data))


if __name__ == "__main__":
    main()
