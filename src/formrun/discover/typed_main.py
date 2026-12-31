"""AST-based discovery of scripts exposing a typed ``main(...)`` function.

Never imports or executes the target script.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from formrun.schema import Command, Param

_SECRET_TOKENS = frozenset({"password", "passwd", "token", "secret", "apikey"})
_PATH_TOKENS = frozenset({"path", "file", "dir", "folder", "input", "output"})

_SCALAR_BUILTINS = {"str": "str", "int": "int", "float": "float", "bool": "bool"}
_PATH_NAMES = frozenset({"Path", "PurePath", "PosixPath", "PurePosixPath"})
_SEQ_NAMES = frozenset({"list", "List", "Sequence"})


def _collect_imports(tree: ast.Module) -> tuple[dict[str, str], dict[str, str]]:
    """Return ``(symbol_map, module_map)`` mapping local alias -> qualified name."""
    symbols: dict[str, str] = {}
    modules: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".", 1)[0]
                if alias.asname:
                    modules[local] = alias.name
                else:
                    modules[local] = alias.name.split(".", 1)[0]
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                symbols[local] = f"{node.module}.{alias.name}"
    return symbols, modules


def _resolve_name(
    node: ast.AST,
    symbols: dict[str, str],
    modules: dict[str, str],
) -> str | None:
    if isinstance(node, ast.Name):
        return symbols.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        parts: list[str] = [node.attr]
        cur: ast.AST = node.value
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            root = modules.get(cur.id) or symbols.get(cur.id) or cur.id
            parts.append(root)
            return ".".join(reversed(parts))
    return None


def _is_none_annotation(node: ast.AST) -> bool:
    return (isinstance(node, ast.Constant) and node.value is None) or (
        isinstance(node, ast.Name) and node.id == "None"
    )


def _is_literal_name(qualified: str) -> bool:
    return qualified in {"Literal", "typing.Literal", "typing_extensions.Literal"}


def _is_optional_name(qualified: str) -> bool:
    return qualified in {"Optional", "typing.Optional"}


def _is_union_name(qualified: str) -> bool:
    return qualified in {"Union", "typing.Union"}


def _is_path_name(qualified: str) -> bool:
    if qualified in _PATH_NAMES:
        return True
    if qualified.startswith("pathlib.") and qualified.split(".", 1)[1] in _PATH_NAMES:
        return True
    return False


def _is_sequence_name(qualified: str) -> bool:
    return qualified in {
        "list",
        "builtins.list",
        "typing.List",
        "Sequence",
        "typing.Sequence",
        "collections.abc.Sequence",
    }


def _is_tuple_name(qualified: str) -> bool:
    return qualified in {"tuple", "builtins.tuple", "typing.Tuple"}


def _extract_literal_choices(node: ast.AST) -> list[Any] | None:
    if isinstance(node, ast.Tuple):
        items = list(node.elts)
    else:
        items = [node]
    if not items:
        return None
    choices: list[Any] = []
    for item in items:
        val = _eval_scalar_literal(item)
        if val is _UNSET or val is None:
            return None
        choices.append(val)
    return choices


class _UnsetType:
    pass


_UNSET = _UnsetType()


def _eval_scalar_literal(node: ast.AST) -> Any:
    if isinstance(node, ast.Constant):
        if node.value is None or isinstance(node.value, (bool, int, float, str)):
            return node.value
        return _UNSET
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        if isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, (int, float)) and not isinstance(node.operand.value, bool):
            return node.operand.value if isinstance(node.op, ast.UAdd) else -node.operand.value
    return _UNSET


def _eval_default(
    node: ast.AST,
    symbols: dict[str, str],
    modules: dict[str, str],
) -> Any:
    scalar = _eval_scalar_literal(node)
    if scalar is not _UNSET:
        return scalar
    if isinstance(node, ast.Call):
        callee = _resolve_name(node.func, symbols, modules)
        if callee and _is_path_name(callee) and len(node.args) == 1 and not node.keywords:
            arg_val = _eval_scalar_literal(node.args[0])
            if isinstance(arg_val, str):
                return arg_val
        return _UNSET
    if isinstance(node, (ast.List, ast.Tuple)):
        items: list[Any] = []
        for elt in node.elts:
            val = _eval_default(elt, symbols, modules)
            if val is _UNSET:
                return _UNSET
            items.append(val)
        return items
    return _UNSET


def _parse_annotation(
    node: ast.AST,
    symbols: dict[str, str],
    modules: dict[str, str],
) -> tuple[str, bool, list[Any] | None, bool] | None:
    """Parse annotation into ``(base_type, is_list, choices, is_optional)`` or ``None``."""
    # PEP 604 union: A | B
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        members: list[ast.AST] = []

        def _flatten(n: ast.AST) -> None:
            if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr):
                _flatten(n.left)
                _flatten(n.right)
            else:
                members.append(n)

        _flatten(node)
        non_none = [m for m in members if not _is_none_annotation(m)]
        has_none = len(non_none) != len(members)
        if len(non_none) != 1 or not has_none:
            return None
        inner = _parse_annotation(non_none[0], symbols, modules)
        if inner is None:
            return None
        return (inner[0], inner[1], inner[2], True)

    if isinstance(node, ast.Subscript):
        origin = _resolve_name(node.value, symbols, modules)
        if origin is None:
            return None
        slice_node = node.slice

        if _is_optional_name(origin):
            inner = _parse_annotation(slice_node, symbols, modules)
            if inner is None:
                return None
            return (inner[0], inner[1], inner[2], True)

        if _is_union_name(origin):
            if not isinstance(slice_node, ast.Tuple):
                return None
            members = list(slice_node.elts)
            non_none = [m for m in members if not _is_none_annotation(m)]
            has_none = len(non_none) != len(members)
            if len(non_none) != 1 or not has_none:
                return None
            inner = _parse_annotation(non_none[0], symbols, modules)
            if inner is None:
                return None
            return (inner[0], inner[1], inner[2], True)

        if _is_literal_name(origin):
            choices = _extract_literal_choices(slice_node)
            if choices is None:
                return None
            return ("literal", False, choices, False)

        if _is_sequence_name(origin):
            inner = _parse_annotation(slice_node, symbols, modules)
            if inner is None or inner[1] or inner[3]:
                return None
            if inner[0] == "bool":
                return None
            return (inner[0], True, inner[2], False)

        if _is_tuple_name(origin):
            if (
                isinstance(slice_node, ast.Tuple)
                and len(slice_node.elts) == 2
                and isinstance(slice_node.elts[1], ast.Constant)
                and slice_node.elts[1].value is Ellipsis
            ):
                inner = _parse_annotation(slice_node.elts[0], symbols, modules)
                if inner is None or inner[1] or inner[3] or inner[0] == "bool":
                    return None
                return (inner[0], True, inner[2], False)
            return None

        return None

    qualified = _resolve_name(node, symbols, modules)
    if qualified is None:
        return None
    if qualified in _SCALAR_BUILTINS:
        return (_SCALAR_BUILTINS[qualified], False, None, False)
    if _is_path_name(qualified):
        return ("path", False, None, False)
    return None


def _build_param(
    name: str,
    spec: tuple[str, bool, list[Any] | None, bool],
    *,
    has_default: bool,
    default_val: Any,
) -> Param:
    base_type, is_list, choices, is_optional = spec
    flag_name = name.replace("_", "-")
    flags = [f"--{flag_name}"]
    lower_dest = name.lower()
    last_token = lower_dest.rsplit("_", 1)[-1]
    is_secret = last_token in _SECRET_TOKENS or lower_dest.endswith("api_key")
    is_path_dest = last_token in _PATH_TOKENS

    safe_default = None if default_val is _UNSET else default_val
    required = (not has_default) and (not is_optional)

    if choices is not None:
        return Param(
            dest=name,
            flags=flags,
            kind="multichoice" if is_list else "choice",
            required=required,
            default=safe_default,
            choices=choices,
            nargs=("*" if has_default or is_optional else "+") if is_list else None,
        )

    if base_type == "bool" and not is_list:
        if has_default and safe_default is False and not is_optional:
            return Param(
                dest=name,
                flags=flags,
                kind="flag",
                required=False,
                default=False,
            )
        return Param(
            dest=name,
            flags=[f"--{flag_name}", f"--no-{flag_name}"],
            kind="tristate",
            required=required,
            default=(safe_default if isinstance(safe_default, bool) else None),
        )

    if base_type == "path":
        return Param(
            dest=name,
            flags=flags,
            kind="path",
            required=required,
            default=safe_default,
            nargs=("*" if has_default or is_optional else "+") if is_list else None,
        )

    if base_type == "str":
        if is_list:
            kind = "path" if is_path_dest else "list"
            return Param(
                dest=name,
                flags=flags,
                kind=kind,
                required=required,
                default=safe_default,
                nargs=("*" if has_default or is_optional else "+"),
            )
        kind = "secret" if is_secret else ("path" if is_path_dest else "text")
        return Param(
            dest=name,
            flags=flags,
            kind=kind,
            required=required,
            default=safe_default,
        )

    # int / float
    return Param(
        dest=name,
        flags=flags,
        kind=base_type,  # type: ignore[arg-type]
        required=required,
        default=safe_default,
        nargs=("*" if has_default or is_optional else "+") if is_list else None,
    )


_CLI_FRAMEWORK_MODULES = frozenset(
    {
        "argparse",
        "click",
        "typer",
        "optparse",
        "docopt",
        "fire",
        "cyclopts",
        "getopt",
        "plac",
        "argh",
        "defopt",
    }
)


def _is_main_guard(node: ast.If) -> bool:
    test = node.test
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or len(test.comparators) != 1:
        return False
    if not isinstance(test.ops[0], ast.Eq):
        return False
    left, right = test.left, test.comparators[0]
    return (
        isinstance(left, ast.Name)
        and left.id == "__name__"
        and isinstance(right, ast.Constant)
        and right.value == "__main__"
    ) or (
        isinstance(right, ast.Name)
        and right.id == "__name__"
        and isinstance(left, ast.Constant)
        and left.value == "__main__"
    )


def _is_call_to_main(expr: ast.expr) -> bool:
    return isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "main"


def _is_exit_call(expr: ast.expr, sys_aliases: set[str]) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    func = expr.func
    is_exit = (
        (isinstance(func, ast.Name) and func.id in {"exit", "SystemExit"})
        or (
            isinstance(func, ast.Attribute)
            and func.attr == "exit"
            and isinstance(func.value, ast.Name)
            and func.value.id in sys_aliases
        )
    )
    if not is_exit:
        return False
    if not expr.args:
        return True
    if len(expr.args) == 1:
        arg = expr.args[0]
        return _is_call_to_main(arg) or isinstance(arg, ast.Constant)
    return False


def _is_trivial_main_guard(node: ast.If, sys_aliases: set[str]) -> bool:
    if node.orelse:
        return False
    for stmt in node.body:
        if isinstance(stmt, ast.Pass):
            continue
        if isinstance(stmt, ast.Expr) and (
            _is_call_to_main(stmt.value) or _is_exit_call(stmt.value, sys_aliases)
        ):
            continue
        if isinstance(stmt, ast.Raise):
            exc = stmt.exc
            if exc is None:
                return False
            if isinstance(exc, ast.Name) and exc.id == "SystemExit":
                continue
            if _is_exit_call(exc, sys_aliases) and isinstance(exc.func, ast.Name) and exc.func.id == "SystemExit":
                continue
            return False
        return False
    return True


def _has_cli_indicators(tree: ast.Module) -> bool:
    sys_aliases: set[str] = set()
    argv_aliases: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root in _CLI_FRAMEWORK_MODULES:
                    return True
                if alias.name == "sys":
                    sys_aliases.add(alias.asname or "sys")
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".", 1)[0]
            if root in _CLI_FRAMEWORK_MODULES:
                return True
            if node.module == "sys":
                for alias in node.names:
                    if alias.name == "argv":
                        argv_aliases.add(alias.asname or "argv")

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and node.attr == "argv"
            and isinstance(node.value, ast.Name)
            and node.value.id in sys_aliases
        ):
            return True
        if isinstance(node, ast.Name) and node.id in argv_aliases:
            return True

    for stmt in tree.body:
        if isinstance(stmt, ast.If) and _is_main_guard(stmt):
            if not _is_trivial_main_guard(stmt, sys_aliases):
                return True
    return False


def discover_typed_main(script_path: str | Path) -> Command | None:
    """Discover parameters from a top-level typed ``def main(...)`` via AST only."""
    path = Path(script_path)
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (OSError, UnicodeDecodeError, SyntaxError):
        return None

    if _has_cli_indicators(tree):
        return None

    symbols, modules = _collect_imports(tree)
    main_func: ast.FunctionDef | None = None
    for node in tree.body:
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "main":
            return None
        if isinstance(node, ast.FunctionDef) and node.name == "main":
            main_func = node

    if main_func is None or main_func.decorator_list:
        return None

    fn_args = main_func.args
    if fn_args.posonlyargs or fn_args.vararg is not None or fn_args.kwarg is not None:
        return None

    all_params: list[tuple[ast.arg, ast.expr | None]] = []
    pos_args = list(fn_args.args)
    defaults = list(fn_args.defaults)
    first_default_idx = len(pos_args) - len(defaults)
    for idx, arg in enumerate(pos_args):
        default_node = defaults[idx - first_default_idx] if idx >= first_default_idx else None
        all_params.append((arg, default_node))
    for arg, default_node in zip(fn_args.kwonlyargs, fn_args.kw_defaults, strict=True):
        all_params.append((arg, default_node))

    if not all_params:
        return None

    params: list[Param] = []
    for arg, default_node in all_params:
        if arg.annotation is None:
            return None
        spec = _parse_annotation(arg.annotation, symbols, modules)
        if spec is None:
            return None
        has_default = default_node is not None
        default_val = _eval_default(default_node, symbols, modules) if default_node is not None else _UNSET
        params.append(
            _build_param(
                arg.arg,
                spec,
                has_default=has_default,
                default_val=default_val,
            )
        )

    return Command(name=path.name, params=params, invocation="main")
