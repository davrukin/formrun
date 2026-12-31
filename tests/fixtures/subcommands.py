"""Fixture with single-level, aliased, and nested subcommands."""

from __future__ import annotations

import argparse
import json


def main() -> None:
    parser = argparse.ArgumentParser(prog="subcommands.py")
    parser.add_argument("--verbose", action="store_true", help="Verbose output")

    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build", help="Build artifact")
    build.add_argument("--release", action="store_true", help="Release build")
    build.add_argument("target", help="Build target")

    deploy = sub.add_parser("deploy", aliases=["d"], help="Deploy artifact")
    deploy.add_argument("--region", default="us-east-1", help="Target region")

    hidden = sub.add_parser("internal", description=argparse.SUPPRESS)
    hidden.add_argument("--debug", action="store_true")

    db = sub.add_parser("db", help="Database commands")
    db_sub = db.add_subparsers(dest="db_command", required=True)

    migrate = db_sub.add_parser("migrate", help="Run migrations")
    migrate.add_argument("--revision", default="head", help="Target revision")
    migrate.add_argument("--dry-run", action="store_true", help="Preview SQL")

    seed = db_sub.add_parser("seed", help="Seed data")
    seed.add_argument("dataset", help="Dataset name")

    args = parser.parse_args()
    print(json.dumps(vars(args)))


if __name__ == "__main__":
    main()
