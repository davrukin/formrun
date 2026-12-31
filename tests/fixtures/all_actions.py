"""Fixture exercising every supported argparse action and kind inference rule."""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path


class _CustomSentinel:
    def __repr__(self) -> str:
        return "<CustomSentinel>"


def _to_jsonable(value: object) -> object:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, io.IOBase):
        name = value.name
        value.close()
        return name
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(item) for item in value]
    if isinstance(value, _CustomSentinel):
        return repr(value)
    return value


def main() -> None:
    parser = argparse.ArgumentParser(prog="all_actions.py", description="All actions fixture")

    # Tristate (BooleanOptionalAction) with None / True / False defaults
    parser.add_argument("--color", action=argparse.BooleanOptionalAction, default=None, help="Color output")
    parser.add_argument("--strict", action=argparse.BooleanOptionalAction, default=True, help="Strict mode")
    parser.add_argument("--dry", action=argparse.BooleanOptionalAction, default=False, help="Dry mode")

    # Flags (store_true, store_false, store_const)
    parser.add_argument("--flag", action="store_true", help="Store true flag")
    parser.add_argument("--no-cache", action="store_false", dest="cache", help="Disable cache")
    parser.add_argument("--fast", action="store_const", const="turbo", dest="speed", help="Enable turbo")

    # Count
    parser.add_argument("-v", "--verbose", action="count", default=0, help="Verbosity")

    # Choice & multichoice
    parser.add_argument("--format", choices=["json", "yaml", "toml"], default="json", help="Output format")
    parser.add_argument(
        "--features",
        nargs="+",
        choices=["a", "b", "c"],
        help="Enabled features",
    )
    parser.add_argument(
        "--role",
        action="append",
        choices=["admin", "editor", "viewer"],
        help="Repeatable role",
    )

    # Secrets (every token pattern + api_key suffix)
    parser.add_argument("--db-password", help="Database password")
    parser.add_argument("--ssh-passwd", help="SSH passwd")
    parser.add_argument("--auth-token", help="Auth token")
    parser.add_argument("--client-secret", help="Client secret")
    parser.add_argument("--service-apikey", help="Service apikey")
    parser.add_argument("--openai-api-key", help="OpenAI API key")

    # Paths (Path type, FileType, dest tokens, list of paths)
    parser.add_argument("--config-item", type=Path, help="Config Path")
    parser.add_argument("--stream", type=argparse.FileType("w"), help="Writable stream")
    parser.add_argument("--target-path", help="Target path by dest")
    parser.add_argument("--data-file", help="Data file by dest")
    parser.add_argument("--work-dir", help="Work dir by dest")
    parser.add_argument("--out-folder", help="Out folder by dest")
    parser.add_argument("--raw-input", help="Raw input by dest")
    parser.add_argument("--raw-output", help="Raw output by dest")
    parser.add_argument("--extra-paths", nargs="+", type=Path, help="Multiple paths")
    parser.add_argument("--include-dir", action="append", type=Path, help="Repeatable path")

    # Numeric types
    parser.add_argument("--retries", type=int, default=3, help="Retry count")
    parser.add_argument("--ratio", type=float, default=0.5, help="Sample ratio")

    # Lists (append, extend, nargs="+", nargs=2)
    parser.add_argument("--tag", action="append", help="Repeatable tag")
    parser.add_argument("--items", action="extend", nargs="+", help="Extended items")
    parser.add_argument("--words", nargs="+", help="One or more words")
    parser.add_argument("--coords", nargs=2, type=float, help="Two coordinates")

    # Text, short-only, custom group, suppressed/version/non-JSON defaults
    parser.add_argument("--name", default="world", help="Greeting name")
    parser.add_argument("-s", dest="short_only", help="Short-only flag")
    parser.add_argument("--hidden", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version="1.0.0")
    parser.add_argument("--suppressed-default", default=argparse.SUPPRESS, help="No default attr")
    parser.add_argument("--sentinel", default=_CustomSentinel(), help="Non-JSON default")

    auth_group = parser.add_argument_group("Authentication")
    auth_group.add_argument("--user", help="Username")

    # Positionals
    parser.add_argument("source", help="Required positional source")
    parser.add_argument("destination", nargs="?", default="out.txt", help="Optional positional destination")

    args = parser.parse_args()
    data = {k: _to_jsonable(v) for k, v in vars(args).items()}
    print(json.dumps(data))


if __name__ == "__main__":
    main()
