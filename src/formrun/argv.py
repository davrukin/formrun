"""Pure functions that validate form values and build subprocess argv lists."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import PurePath
from typing import Any

from formrun.schema import Command, Param

SECRET_MASK = "***"
USE_CONST = "__formrun_const__"


class ArgvError(ValueError):
    """Raised when entered values fail validation and cannot produce argv."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


def is_sequence_value(value: Any) -> bool:
    """Return True if ``value`` is a non-string/bytes sequence."""
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))


def _emit_value(param: Param, value: Any, *, mask_secrets: bool) -> str:
    if mask_secrets and param.kind == "secret":
        return SECRET_MASK
    return str(_normalize_scalar(value))


def _preferred_flag(param: Param) -> str:
    long_flags = [f for f in param.flags if f.startswith("--")]
    if long_flags:
        return max(long_flags, key=len)
    return param.flags[0]


def _tristate_flags(param: Param) -> tuple[str, str]:
    neg_flags = [f for f in param.flags if f.startswith("--no-")]
    pos_long = [f for f in param.flags if f.startswith("--") and not f.startswith("--no-")]
    pos_any = [f for f in param.flags if not f.startswith("--no-")]
    if not pos_any or not neg_flags:
        raise ValueError(f"Tristate param {param.dest!r} lacks positive/negative flags: {param.flags!r}")
    pos_flag = max(pos_long, key=len) if pos_long else pos_any[0]
    neg_flag = max(neg_flags, key=len)
    return pos_flag, neg_flag


def _format_single_option(flag: str, value: str) -> list[str]:
    if flag.startswith("--"):
        return [f"{flag}={value}"]
    if value.startswith("-"):
        return [f"{flag}={value}"]
    return [flag, value]


def _normalize_scalar(value: Any) -> Any:
    if isinstance(value, PurePath):
        return str(value)
    return value


def scalars_equal(left: Any, right: Any) -> bool:
    """Compare scalar values cleanly without conflating ``bool`` with ``int``."""
    left_n = _normalize_scalar(left)
    right_n = _normalize_scalar(right)
    if type(left_n) is bool or type(right_n) is bool:
        return type(left_n) is type(right_n) and left_n == right_n
    if isinstance(left_n, (int, float)) and isinstance(right_n, (int, float)):
        return left_n == right_n
    if isinstance(left_n, str) and isinstance(right_n, (int, float)) and not isinstance(right_n, bool):
        return left_n == str(right_n)
    if isinstance(right_n, str) and isinstance(left_n, (int, float)) and not isinstance(left_n, bool):
        return str(left_n) == right_n
    return left_n == right_n


def matches_default(param: Param, value: Any) -> bool:
    """Return True if ``value`` matches ``param.default``."""
    default = param.default
    if default is None:
        return False
    if is_sequence_value(default) and is_sequence_value(value):
        if len(default) != len(value):
            return False
        return all(scalars_equal(a, b) for a, b in zip(value, default, strict=True))
    return scalars_equal(value, default)


def normalize_tristate(param: Param, value: Any) -> tuple[bool | None, str | None]:
    """Normalize a tristate input to ``True``/``False``/``None``, or return an error."""
    if value is None or value == "default":
        return None, None
    if value is True or value == "on":
        return True, None
    if value is False or value == "off":
        return False, None
    return None, (
        f"Invalid value {value!r} for {param.dest!r}; expected 'default', 'on', 'off', True, False, or None"
    )


def _validate_scalar_value(param: Param, value: Any) -> str | None:
    if param.kind == "int":
        if isinstance(value, bool):
            return f"Invalid integer value {value!r} for {param.dest!r}"
        if isinstance(value, int):
            pass
        elif isinstance(value, str):
            try:
                int(value.strip())
            except ValueError:
                return f"Invalid integer value {value!r} for {param.dest!r}"
        else:
            return f"Invalid integer value {value!r} for {param.dest!r}"
    elif param.kind == "float":
        if isinstance(value, bool):
            return f"Invalid number value {value!r} for {param.dest!r}"
        try:
            parsed = float(value) if isinstance(value, (int, float, str)) else math.nan
        except ValueError:
            return f"Invalid number value {value!r} for {param.dest!r}"
        if not math.isfinite(parsed):
            return f"Invalid number value {value!r} for {param.dest!r}"

    if param.choices is not None:
        if not any(scalars_equal(value, choice) for choice in param.choices):
            valid = ", ".join(repr(c) for c in param.choices)
            return f"Invalid choice {value!r} for {param.dest!r} (choose from {valid})"

    return None


def _parse_count(param: Param, value: Any) -> tuple[int | None, str | None]:
    if value is None or value == "":
        return None, None
    if isinstance(value, bool):
        return None, f"Invalid count value {value!r} for {param.dest!r}"
    try:
        if isinstance(value, int):
            count = value
        elif isinstance(value, str):
            count = int(value)
        else:
            return None, f"Invalid count value {value!r} for {param.dest!r}"
    except ValueError:
        return None, f"Invalid count value {value!r} for {param.dest!r}"

    base = param.default if isinstance(param.default, int) and not isinstance(param.default, bool) else 0
    if count < base:
        return None, f"Count value {count} for {param.dest!r} cannot be less than default {base}"
    return count, None


def _build_option(
    param: Param,
    value: Any,
    *,
    present: bool,
    mask_secrets: bool = False,
) -> tuple[list[str], str | None]:
    if not present:
        if param.required:
            return [], f"Missing required option {param.dest!r} ({_preferred_flag(param)})"
        return [], None

    if param.kind == "flag":
        return ([_preferred_flag(param)] if bool(value) else []), None

    if param.kind == "tristate":
        norm, err = normalize_tristate(param, value)
        if err is not None:
            return [], err
        if norm is None:
            if param.required:
                return [], f"Missing required option {param.dest!r}"
            return [], None
        if not param.required and isinstance(param.default, bool) and norm is param.default:
            return [], None
        try:
            pos_flag, neg_flag = _tristate_flags(param)
        except ValueError as exc:
            return [], str(exc)
        return [pos_flag if norm else neg_flag], None

    flag = _preferred_flag(param)

    if param.nargs == "?" and param.const is not None and value == USE_CONST:
        return [flag], None

    if param.kind == "count":
        count, err = _parse_count(param, value)
        if err is not None:
            return [], err
        base = param.default if isinstance(param.default, int) and not isinstance(param.default, bool) else 0
        if count is None:
            if param.required:
                return [], f"Missing required option {param.dest!r} ({flag})"
            return [], None
        if count == base and not param.required:
            return [], None
        return [flag] * (count - base), None

    if param.repeat:
        if value is None:
            if param.required:
                return [], f"Missing required option {param.dest!r} ({flag})"
            return [], None
        if not is_sequence_value(value):
            return [], f"Expected a list of values for repeatable option {param.dest!r}"
        items = list(value)
        if not items:
            if param.required:
                return [], f"Missing required option {param.dest!r} ({flag})"
            return [], None
        if not param.required and matches_default(param, items):
            return [], None
        tokens: list[str] = []
        if isinstance(param.nargs, int) and not isinstance(param.nargs, bool) and param.nargs > 1:
            for item in items:
                if not is_sequence_value(item) or len(item) != param.nargs:
                    return [], (
                        f"Option {param.dest!r} expects items of length {param.nargs}, got {item!r}"
                    )
                for sub_item in item:
                    val_err = _validate_scalar_value(param, sub_item)
                    if val_err is not None:
                        return [], val_err
                tokens.append(flag)
                tokens.extend(_emit_value(param, x, mask_secrets=mask_secrets) for x in item)
        else:
            for item in items:
                val_err = _validate_scalar_value(param, item)
                if val_err is not None:
                    return [], val_err
                tokens.extend(
                    _format_single_option(flag, _emit_value(param, item, mask_secrets=mask_secrets))
                )
        return tokens, None

    if param.is_multi:
        if value is None:
            if param.required:
                return [], f"Missing required option {param.dest!r} ({flag})"
            return [], None
        if not is_sequence_value(value):
            return [], f"Expected a list of values for multi-value option {param.dest!r}"
        items = list(value)
        if not items:
            if param.required:
                return [], f"Missing required option {param.dest!r} ({flag})"
            return [], None
        if isinstance(param.nargs, int) and not isinstance(param.nargs, bool) and len(items) != param.nargs:
            return [], (
                f"Option {param.dest!r} expects exactly {param.nargs} values, got {len(items)}"
            )
        for item in items:
            val_err = _validate_scalar_value(param, item)
            if val_err is not None:
                return [], val_err
        if not param.required and matches_default(param, items):
            return [], None
        return [flag, *(_emit_value(param, item, mask_secrets=mask_secrets) for item in items)], None

    if param.nargs == 1 and is_sequence_value(value):
        items = list(value)
        if not items:
            if param.required:
                return [], f"Missing required option {param.dest!r} ({flag})"
            return [], None
        if len(items) != 1:
            return [], f"Option {param.dest!r} expects exactly 1 value, got {len(items)}"
        val_err = _validate_scalar_value(param, items[0])
        if val_err is not None:
            return [], val_err
        if not param.required and matches_default(param, items):
            return [], None
        value = items[0]
    elif param.nargs == 1 and isinstance(param.default, list) and len(param.default) == 1:
        if not param.required and scalars_equal(value, param.default[0]):
            return [], None

    if value is None or (value == "" and param.default is None):
        if param.required:
            return [], f"Missing required option {param.dest!r} ({flag})"
        return [], None

    val_err = _validate_scalar_value(param, value)
    if val_err is not None:
        return [], val_err

    if not param.required and matches_default(param, value):
        return [], None

    return _format_single_option(flag, _emit_value(param, value, mask_secrets=mask_secrets)), None


def _build_positional(
    param: Param,
    value: Any,
    *,
    present: bool,
    mask_secrets: bool = False,
) -> tuple[list[str], bool, str | None]:
    """Return ``(tokens, supplied, error)`` for a single positional param."""
    if not present:
        if param.required:
            return [], False, f"Missing required positional {param.dest!r}"
        return [], False, None

    if param.is_multi:
        if value is None:
            if param.required:
                return [], False, f"Missing required positional {param.dest!r}"
            return [], False, None
        if not is_sequence_value(value):
            return [], False, f"Expected a list of values for positional {param.dest!r}"
        items = list(value)
        if not items:
            if param.required:
                return [], False, f"Missing required positional {param.dest!r}"
            return [], False, None
        if isinstance(param.nargs, int) and not isinstance(param.nargs, bool) and len(items) != param.nargs:
            return [], False, (
                f"Positional {param.dest!r} expects exactly {param.nargs} values, got {len(items)}"
            )
        for item in items:
            val_err = _validate_scalar_value(param, item)
            if val_err is not None:
                return [], False, val_err
        if not param.required and matches_default(param, items):
            return [], False, None
        return [_emit_value(param, item, mask_secrets=mask_secrets) for item in items], True, None

    if param.nargs == 1 and is_sequence_value(value):
        items = list(value)
        if not items:
            if param.required:
                return [], False, f"Missing required positional {param.dest!r}"
            return [], False, None
        if len(items) != 1:
            return [], False, f"Positional {param.dest!r} expects exactly 1 value, got {len(items)}"
        value = items[0]

    if value is None or (value == "" and param.default is None):
        if param.required:
            return [], False, f"Missing required positional {param.dest!r}"
        return [], False, None

    val_err = _validate_scalar_value(param, value)
    if val_err is not None:
        return [], False, val_err

    if not param.required and matches_default(param, value):
        return [], False, None

    return [_emit_value(param, value, mask_secrets=mask_secrets)], True, None


def _build_level(
    command: Command,
    values: Mapping[str, Any],
    subcommands: Sequence[tuple[str, Mapping[str, Any]]],
    errors: list[str],
    *,
    mask_secrets: bool = False,
) -> list[str]:
    option_tokens: list[str] = []
    filled_dests: set[str] = set()
    positional_entries: list[tuple[Param, list[str], bool]] = []

    for param in command.params:
        present = param.dest in values
        value = values.get(param.dest)
        if param.is_positional:
            tokens, supplied, err = _build_positional(
                param, value, present=present, mask_secrets=mask_secrets
            )
            if err is not None:
                errors.append(err)
            positional_entries.append((param, tokens, supplied))
            if supplied:
                filled_dests.add(param.dest)
        else:
            tokens, err = _build_option(
                param, value, present=present, mask_secrets=mask_secrets
            )
            if err is not None:
                errors.append(err)
            if tokens:
                option_tokens.extend(tokens)
                filled_dests.add(param.dest)

    checked_mx: set[tuple[str, ...]] = set()
    for group in command.exclusive:
        checked_mx.add(tuple(group))
        active = [dest for dest in group if dest in filled_dests]
        if len(active) >= 2:
            errors.append(
                f"Mutually exclusive parameters cannot be set together: {', '.join(active)}"
            )

    for group in command.required_exclusive:
        active = [dest for dest in group if dest in filled_dests]
        if tuple(group) not in checked_mx and len(active) >= 2:
            errors.append(
                f"Mutually exclusive parameters cannot be set together: {', '.join(active)}"
            )
        if len(active) == 0:
            errors.append(
                f"One of the mutually exclusive parameters is required: {', '.join(group)}"
            )

    last_supplied_idx = -1
    for idx, (_param, _tokens, supplied) in enumerate(positional_entries):
        if supplied:
            last_supplied_idx = idx

    positional_tokens: list[str] = []
    for idx, (param, tokens, supplied) in enumerate(positional_entries):
        if idx > last_supplied_idx:
            break
        if supplied:
            positional_tokens.extend(tokens)
        else:
            if param.default is not None and not is_sequence_value(param.default):
                positional_tokens.append(
                    _emit_value(param, param.default, mask_secrets=mask_secrets)
                )
            else:
                errors.append(
                    f"Cannot omit optional positional {param.dest!r} before a later positional without a scalar default"
                )

    argv: list[str] = list(option_tokens)
    if positional_tokens:
        argv.append("--")
        argv.extend(positional_tokens)

    if subcommands:
        sub_name, sub_values = subcommands[0]
        sub_map = {sub.name: sub for sub in command.subcommands}
        sub_cmd = sub_map.get(sub_name)
        if sub_cmd is None:
            valid = ", ".join(sub_map) or "none"
            errors.append(f"Unknown subcommand {sub_name!r} for {command.name!r} (valid: {valid})")
        else:
            argv.append(sub_name)
            argv.extend(
                _build_level(
                    sub_cmd,
                    sub_values,
                    subcommands[1:],
                    errors,
                    mask_secrets=mask_secrets,
                )
            )
    elif command.subcommands and command.subcommand_required:
        valid = ", ".join(sub.name for sub in command.subcommands)
        errors.append(
            f"Missing required subcommand for {command.name!r} (choose from {valid})"
        )

    return argv


def validate_values(
    command: Command,
    values: Mapping[str, Any],
    subcommands: Sequence[tuple[str, Mapping[str, Any]]] = (),
) -> list[str]:
    """Return validation error messages for ``values`` without raising."""
    errors: list[str] = []
    _build_level(command, values, subcommands, errors)
    return errors


def build_argv(
    command: Command,
    values: Mapping[str, Any],
    subcommands: Sequence[tuple[str, Mapping[str, Any]]] = (),
    *,
    mask_secrets: bool = False,
) -> list[str]:
    """Validate ``values`` against ``command`` and return a list of CLI arguments."""
    errors: list[str] = []
    argv = _build_level(command, values, subcommands, errors, mask_secrets=mask_secrets)
    if errors:
        raise ArgvError(errors)
    return argv


__all__ = [
    "SECRET_MASK",
    "USE_CONST",
    "ArgvError",
    "build_argv",
    "is_sequence_value",
    "matches_default",
    "normalize_tristate",
    "scalars_equal",
    "validate_values",
]
