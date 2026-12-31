"""Fixture with mutually exclusive groups using parse_known_args."""

from __future__ import annotations

import argparse
import json


def main() -> None:
    parser = argparse.ArgumentParser(prog="exclusive_group.py")

    fmt = parser.add_mutually_exclusive_group()
    fmt.add_argument("--json", action="store_true", help="Emit JSON")
    fmt.add_argument("--yaml", action="store_true", help="Emit YAML")

    ident = parser.add_mutually_exclusive_group()
    ident.add_argument("--id", type=int, help="Numeric ID")
    ident.add_argument("--name", help="Lookup name")

    args, _unknown = parser.parse_known_args()
    print(json.dumps(vars(args)))


if __name__ == "__main__":
    main()
