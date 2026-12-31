"""Subprocess helper that captures an argparse ArgumentParser as JSON.

Standard library only so it runs directly under the target script's interpreter.
All access to private argparse APIs is intentionally confined to this file.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import runpy
import sys
from typing import Any

NO_PARSER_EXIT_CODE = 3

_SECRET_TOKENS = frozenset({"password", "passwd", "token", "secret", "apikey"})
_PATH_TOKENS = frozenset({"path", "file", "dir", "folder", "input", "output"})
_PATCHED_METHODS = (
    "parse_args",
    "parse_known_args",
    "parse_intermixed_args",
    "parse_known_intermixed_args",
)


class _CapturedParser(BaseException):
    """Raised from patched parse_* methods so ``except Exception`` cannot catch it."""

    def __init__(self, parser: argparse.ArgumentParser) -> None:
        super().__init__("captured argparse parser")
        self.parser = parser


def _is_skipped_action(action: argparse.Action) -> bool:
    return isinstance(action, (argparse._HelpAction, argparse._VersionAction)) or (
        action.help is argparse.SUPPRESS
    )


def _infer_kind(action: argparse.Action, *, takes_multiple: bool) -> str:
    lower_dest = action.dest.lower()
    last_token = lower_dest.rsplit("_", 1)[-1]

    if isinstance(action, argparse.BooleanOptionalAction):
        return "tristate"
    if isinstance(
        action,
        (argparse._StoreTrueAction, argparse._StoreFalseAction, argparse._StoreConstAction),
    ):
        return "flag"
    if isinstance(action, argparse._CountAction):
        return "count"
    if action.choices is not None:
        return "multichoice" if takes_multiple else "choice"
    if last_token in _SECRET_TOKENS or lower_dest.endswith("api_key"):
        return "secret"
    if (
        isinstance(action.type, argparse.FileType)
        or (isinstance(action.type, type) and issubclass(action.type, pathlib.PurePath))
        or last_token in _PATH_TOKENS
    ):
        return "path"
    if action.type is int:
        return "int"
    if action.type is float:
        return "float"
    if takes_multiple:
        return "list"
    return "text"


def _is_directly_json_safe(value: Any) -> bool:
    if value is None or isinstance(value, (bool, int, float, str, pathlib.PurePath)):
        return True
    if isinstance(value, (list, tuple)):
        return all(_is_directly_json_safe(item) for item in value)
    return False


def _convert_json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, pathlib.PurePath):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_convert_json_safe(item) for item in value]
    return repr(value)


def _serialize_default(action: argparse.Action, kind: str) -> Any:
    if kind == "flag":
        # For store_true, store_false, and store_const, checked means the flag is passed.
        return False
    if action.default is argparse.SUPPRESS or action.default is None:
        return None
    if _is_directly_json_safe(action.default):
        return _convert_json_safe(action.default)
    return repr(action.default)


def _serialize_choices(choices: Any) -> list[Any] | None:
    if choices is None:
        return None
    return [c if isinstance(c, (bool, int, float, str)) else str(c) for c in choices]


def _serialize_parser(
    parser: argparse.ArgumentParser,
    *,
    name: str | None = None,
    fallback_name: str = "",
) -> dict[str, Any]:
    cmd_name = name if name is not None else (parser.prog or fallback_name)

    default_groups = (
        getattr(parser, "_positionals", None),
        getattr(parser, "_optionals", None),
    )
    group_by_action_id: dict[int, str] = {}
    for grp in parser._action_groups:
        if any(grp is default_grp for default_grp in default_groups):
            continue
        title = grp.title or ""
        for action in grp._group_actions:
            group_by_action_id[id(action)] = title

    params: list[dict[str, Any]] = []
    subcommands: list[dict[str, Any]] = []
    subcommand_required = False

    for action in parser._actions:
        if _is_skipped_action(action):
            continue

        if isinstance(action, argparse._SubParsersAction):
            subcommand_required = bool(action.required)
            seen_subparsers: set[int] = set()
            for sub_name, sub_parser in (action.choices or {}).items():
                if not isinstance(sub_parser, argparse.ArgumentParser):
                    continue
                parser_id = id(sub_parser)
                if parser_id in seen_subparsers:
                    continue
                seen_subparsers.add(parser_id)
                if sub_parser.description is argparse.SUPPRESS:
                    continue
                subcommands.append(
                    _serialize_parser(sub_parser, name=str(sub_name), fallback_name=str(sub_name))
                )
            continue

        is_repeat = isinstance(action, argparse._AppendAction)
        takes_multiple = (
            is_repeat
            or action.nargs in ("*", "+")
            or (isinstance(action.nargs, int) and not isinstance(action.nargs, bool) and action.nargs > 1)
        )
        kind = _infer_kind(action, takes_multiple=takes_multiple)

        const_val: Any = None
        if kind not in ("flag", "tristate") and action.nargs == "?" and action.const is not None:
            const_val = (
                _convert_json_safe(action.const)
                if _is_directly_json_safe(action.const)
                else repr(action.const)
            )

        params.append(
            {
                "dest": action.dest,
                "flags": list(action.option_strings),
                "kind": kind,
                "required": bool(action.required),
                "default": _serialize_default(action, kind),
                "choices": _serialize_choices(action.choices),
                "nargs": action.nargs,
                "repeat": is_repeat,
                "help": action.help if isinstance(action.help, str) else "",
                "group": group_by_action_id.get(id(action), ""),
                "const": const_val,
            }
        )

    exclusive: list[list[str]] = []
    required_exclusive: list[list[str]] = []
    for mx_group in parser._mutually_exclusive_groups:
        dests: list[str] = []
        seen_dests: set[str] = set()
        for action in mx_group._group_actions:
            if _is_skipped_action(action) or isinstance(action, argparse._SubParsersAction):
                continue
            if action.dest not in seen_dests:
                seen_dests.add(action.dest)
                dests.append(action.dest)
        if len(dests) >= 2:
            exclusive.append(dests)
            if mx_group.required:
                required_exclusive.append(dests)

    return {
        "name": cmd_name,
        "params": params,
        "subcommands": subcommands,
        "exclusive": exclusive,
        "subcommand_required": subcommand_required,
        "required_exclusive": required_exclusive,
    }


def _make_interceptor():
    def _intercept(self: argparse.ArgumentParser, *args: Any, **kwargs: Any) -> Any:
        raise _CapturedParser(self)

    return _intercept


def capture(script_path: str, output_json_path: str) -> int:
    abs_script = os.path.abspath(script_path)
    script_dir = os.path.dirname(abs_script)

    originals = {
        method_name: getattr(argparse.ArgumentParser, method_name)
        for method_name in _PATCHED_METHODS
    }
    original_argv = sys.argv
    original_sys_path = list(sys.path)

    captured: argparse.ArgumentParser | None = None
    try:
        for method_name in _PATCHED_METHODS:
            setattr(argparse.ArgumentParser, method_name, _make_interceptor())

        sys.argv = [abs_script]
        if sys.path:
            sys.path[0] = script_dir
        else:
            sys.path.insert(0, script_dir)

        try:
            runpy.run_path(abs_script, run_name="__main__")
        except _CapturedParser as exc:
            captured = exc.parser
    finally:
        for method_name, orig in originals.items():
            setattr(argparse.ArgumentParser, method_name, orig)
        sys.argv = original_argv
        sys.path[:] = original_sys_path

    if captured is None:
        return NO_PARSER_EXIT_CODE

    data = _serialize_parser(captured, fallback_name=os.path.basename(abs_script))
    out_path = pathlib.Path(output_json_path)
    out_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        sys.stderr.write("usage: capture_helper.py <script_path> <output_json_path>\n")
        return 2
    return capture(args[0], args[1])


if __name__ == "__main__":
    raise SystemExit(main())
