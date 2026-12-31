"""Fixture that prints noisy output and wraps parse_known_intermixed_args in except Exception."""

from __future__ import annotations

import argparse
import json
import sys

print("NOISE ON STDOUT BEFORE PARSING")
print("NOISE ON STDERR BEFORE PARSING", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(prog="prints_on_import.py")
    parser.add_argument("--greeting", default="hi", help="Greeting text")
    parser.add_argument("--count", type=int, default=1, help="Repeat count")

    try:
        args, _unknown = parser.parse_known_intermixed_args()
    except Exception:
        print("SWALLOWED EXCEPTION", file=sys.stderr)
        return

    print(json.dumps(vars(args)))


if __name__ == "__main__":
    main()
