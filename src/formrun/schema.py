"""Schema dataclasses for discovered command definitions (stdlib only)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, get_args

ParamKind = Literal[
    "text",
    "multiline",
    "int",
    "float",
    "flag",
    "tristate",
    "choice",
    "multichoice",
    "path",
    "list",
    "count",
    "secret",
]

VALID_KINDS: frozenset[str] = frozenset(get_args(ParamKind))

InvocationMode = Literal["cli", "main"]
VALID_INVOCATIONS: frozenset[str] = frozenset(get_args(InvocationMode))


@dataclass
class Param:
    dest: str
    flags: list[str]  # empty means positional
    kind: ParamKind
    required: bool = False
    default: object = None  # JSON-safe; otherwise repr() for display only
    choices: list[Any] | None = None
    nargs: str | int | None = None
    repeat: bool = False  # argparse "append" / "extend"
    help: str = ""
    group: str = ""

    @property
    def is_positional(self) -> bool:
        return len(self.flags) == 0

    @property
    def is_multi(self) -> bool:
        return (
            self.repeat
            or self.kind in ("list", "multichoice")
            or (isinstance(self.nargs, int) and not isinstance(self.nargs, bool) and self.nargs > 1)
            or self.nargs in ("*", "+")
        )


@dataclass
class Command:
    name: str
    params: list[Param]
    subcommands: list[Command] = field(default_factory=list)
    exclusive: list[list[str]] = field(default_factory=list)  # dest names
    invocation: InvocationMode = "cli"
    guessed: bool = False


def param_to_dict(param: Param) -> dict[str, Any]:
    return {
        "dest": param.dest,
        "flags": list(param.flags),
        "kind": param.kind,
        "required": param.required,
        "default": param.default,
        "choices": list(param.choices) if param.choices is not None else None,
        "nargs": param.nargs,
        "repeat": param.repeat,
        "help": param.help,
        "group": param.group,
    }


def _param_to_toml_dict(param: Param) -> dict[str, Any]:
    data: dict[str, Any] = {
        "dest": param.dest,
        "flags": list(param.flags),
        "kind": param.kind,
    }
    if param.required:
        data["required"] = True
    if param.default is not None:
        data["default"] = param.default
    if param.choices is not None:
        data["choices"] = list(param.choices)
    if param.nargs is not None:
        data["nargs"] = param.nargs
    if param.repeat:
        data["repeat"] = True
    if param.help:
        data["help"] = param.help
    if param.group:
        data["group"] = param.group
    return data


def param_from_dict(data: dict[str, Any]) -> Param:
    kind = data["kind"]
    if kind not in VALID_KINDS:
        raise ValueError(f"Invalid param kind {kind!r}; expected one of {sorted(VALID_KINDS)}")
    choices_raw = data.get("choices")
    choices = list(choices_raw) if choices_raw is not None else None
    nargs = data.get("nargs")
    if isinstance(nargs, bool) or (nargs is not None and not isinstance(nargs, (int, str))):
        raise ValueError(f"Invalid nargs {nargs!r} for param {data['dest']!r}")
    return Param(
        dest=str(data["dest"]),
        flags=[str(f) for f in data.get("flags", [])],
        kind=kind,
        required=bool(data.get("required", False)),
        default=data.get("default"),
        choices=choices,
        nargs=nargs,
        repeat=bool(data.get("repeat", False)),
        help=str(data.get("help", "")),
        group=str(data.get("group", "")),
    )


def command_to_dict(command: Command) -> dict[str, Any]:
    return {
        "name": command.name,
        "invocation": command.invocation,
        "guessed": command.guessed,
        "params": [param_to_dict(p) for p in command.params],
        "subcommands": [command_to_dict(sub) for sub in command.subcommands],
        "exclusive": [list(group) for group in command.exclusive],
    }


def command_to_toml_dict(command: Command) -> dict[str, Any]:
    """Serialize ``command`` without ``None`` or default-valued fields for clean TOML output."""
    data: dict[str, Any] = {
        "name": command.name,
    }
    if command.invocation != "cli":
        data["invocation"] = command.invocation
    if command.guessed:
        data["guessed"] = True
    data["params"] = [_param_to_toml_dict(p) for p in command.params]
    if command.subcommands:
        data["subcommands"] = [command_to_toml_dict(sub) for sub in command.subcommands]
    if command.exclusive:
        data["exclusive"] = [list(group) for group in command.exclusive]
    return data


def command_from_dict(data: dict[str, Any]) -> Command:
    invocation = data.get("invocation", "cli")
    if invocation not in VALID_INVOCATIONS:
        raise ValueError(
            f"Invalid command invocation {invocation!r}; expected one of {sorted(VALID_INVOCATIONS)}"
        )
    return Command(
        name=str(data["name"]),
        params=[param_from_dict(p) for p in data.get("params", [])],
        subcommands=[command_from_dict(sub) for sub in data.get("subcommands", [])],
        exclusive=[[str(d) for d in group] for group in data.get("exclusive", [])],
        invocation=invocation,
        guessed=bool(data.get("guessed", False)),
    )
