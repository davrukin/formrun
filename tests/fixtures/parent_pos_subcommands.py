"""Fixture combining a parent positional argument with a subcommand."""

from __future__ import annotations

import argparse
import json


def main() -> None:
    parser = argparse.ArgumentParser(prog="parent_pos_subcommands.py")
    parser.add_argument("--verbose", action="store_true", help="Verbose output")
    parser.add_argument("env", help="Target environment")

    sub = parser.add_subparsers(dest="command", required=True)
    deploy = sub.add_parser("deploy", help="Deploy to environment")
    deploy.add_argument("--force", action="store_true", help="Force deploy")
    deploy.add_argument("target", help="Service target")

    args = parser.parse_args()
    print(json.dumps(vars(args)))


if __name__ == "__main__":
    main()
