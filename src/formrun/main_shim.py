"""Subprocess shim that imports a target script and calls ``main(**values)``.

Standard library only so it runs directly under the target script's interpreter
(including PEP 723 isolated ``uv`` environments).
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import os
import pathlib
import sys
from typing import Any


def _convert_value(value: Any, type_tag: str | None) -> Any:
    if value is None or type_tag is None:
        return value
    if type_tag == "path":
        return pathlib.Path(value)
    if type_tag == "list[path]":
        return [pathlib.Path(item) for item in value]
    return value


def invoke(script_path: str, payload_json: str) -> int:
    abs_script = os.path.abspath(script_path)
    script_dir = os.path.dirname(abs_script)

    payload = json.loads(payload_json)
    raw_kwargs: dict[str, Any] = payload.get("kwargs", {})
    types: dict[str, str] = payload.get("types", {})

    sys.argv = [abs_script]
    if sys.path:
        sys.path[0] = script_dir
    else:
        sys.path.insert(0, script_dir)

    spec = importlib.util.spec_from_file_location("__formrun_target__", abs_script)
    if spec is None or spec.loader is None:
        sys.stderr.write(f"formrun: unable to load module from {abs_script}\n")
        return 1
    module = importlib.util.module_from_spec(spec)
    sys.modules["__formrun_target__"] = module
    spec.loader.exec_module(module)

    main_fn = getattr(module, "main", None)
    if not callable(main_fn):
        sys.stderr.write(f"formrun: no callable main() found in {abs_script}\n")
        return 1

    converted: dict[str, Any] = {
        key: _convert_value(val, types.get(key)) for key, val in raw_kwargs.items()
    }

    # For optional annotations with no Python default (e.g. ``def main(x: int | None):``),
    # pass ``None`` when the user omitted the field.
    sig = inspect.signature(main_fn)
    for param_name, param in sig.parameters.items():
        if (
            param_name not in converted
            and param.default is inspect.Parameter.empty
            and param.kind
            in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        ):
            converted[param_name] = None

    result = main_fn(**converted)
    if isinstance(result, int) and not isinstance(result, bool):
        return result
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 3 and args[1] == "--payload-file":
        payload_json = pathlib.Path(args[2]).read_text(encoding="utf-8")
        return invoke(args[0], payload_json)
    if len(args) == 2:
        return invoke(args[0], args[1])
    sys.stderr.write(
        "usage: main_shim.py <script_path> (<payload_json> | --payload-file <json_path>)\n"
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
