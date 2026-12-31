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
    const: object = None  # argparse nargs="?" optional-value constant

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
    subcommand_required: bool = False
    required_exclusive: list[list[str]] = field(default_factory=list)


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
        "const": param.const,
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
    if param.const is not None:
        data["const"] = param.const
    return data


def _validate_flag(flag: Any, *, dest: str) -> str:
    if not isinstance(flag, str):
        raise ValueError(f"Invalid flag {flag!r} for param {dest!r}; expected string")
    if len(flag) < 2 or not flag.startswith("-") or any(ch.isspace() for ch in flag):
        raise ValueError(
            f"Invalid flag {flag!r} for param {dest!r}; option strings must start with '-' and contain no whitespace"
        )
    return flag


def param_from_dict(data: dict[str, Any]) -> Param:
    dest = str(data["dest"])
    kind = data["kind"]
    if kind not in VALID_KINDS:
        raise ValueError(f"Invalid param kind {kind!r}; expected one of {sorted(VALID_KINDS)}")
    flags = [_validate_flag(f, dest=dest) for f in data.get("flags", [])]
    choices_raw = data.get("choices")
    choices = list(choices_raw) if choices_raw is not None else None
    nargs = data.get("nargs")
    if isinstance(nargs, bool) or (nargs is not None and not isinstance(nargs, (int, str))):
        raise ValueError(f"Invalid nargs {nargs!r} for param {dest!r}")
    return Param(
        dest=dest,
        flags=flags,
        kind=kind,
        required=bool(data.get("required", False)),
        default=data.get("default"),
        choices=choices,
        nargs=nargs,
        repeat=bool(data.get("repeat", False)),
        help=str(data.get("help", "")),
        group=str(data.get("group", "")),
        const=data.get("const"),
    )


def command_to_dict(command: Command) -> dict[str, Any]:
    return {
        "name": command.name,
        "invocation": command.invocation,
        "guessed": command.guessed,
        "subcommand_required": command.subcommand_required,
        "params": [param_to_dict(p) for p in command.params],
        "subcommands": [command_to_dict(sub) for sub in command.subcommands],
        "exclusive": [list(group) for group in command.exclusive],
        "required_exclusive": [list(group) for group in command.required_exclusive],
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
    if command.subcommand_required:
        data["subcommand_required"] = True
    data["params"] = [_param_to_toml_dict(p) for p in command.params]
    if command.subcommands:
        data["subcommands"] = [command_to_toml_dict(sub) for sub in command.subcommands]
    if command.exclusive:
        data["exclusive"] = [list(group) for group in command.exclusive]
    if command.required_exclusive:
        data["required_exclusive"] = [list(group) for group in command.required_exclusive]
    return data


def _validate_exclusive_groups(
    groups: list[list[str]],
    param_dests: set[str],
    *,
    label: str,
    cmd_name: str,
) -> None:
    for group in groups:
        for dest in group:
            if dest not in param_dests:
                raise ValueError(
                    f"Unknown param dest {dest!r} in {label} group for command {cmd_name!r}"
                )


def command_from_dict(data: dict[str, Any]) -> Command:
    name = str(data["name"])
    invocation = data.get("invocation", "cli")
    if invocation not in VALID_INVOCATIONS:
        raise ValueError(
            f"Invalid command invocation {invocation!r}; expected one of {sorted(VALID_INVOCATIONS)}"
        )

    params: list[Param] = []
    seen_dests: set[str] = set()
    for raw_param in data.get("params", []):
        param = param_from_dict(raw_param)
        if param.dest in seen_dests:
            raise ValueError(f"Duplicate param dest {param.dest!r} in command {name!r}")
        seen_dests.add(param.dest)
        params.append(param)

    subcommands: list[Command] = []
    seen_subs: set[str] = set()
    for raw_sub in data.get("subcommands", []):
        sub = command_from_dict(raw_sub)
        if sub.name in seen_subs:
            raise ValueError(f"Duplicate subcommand {sub.name!r} in command {name!r}")
        seen_subs.add(sub.name)
        subcommands.append(sub)

    exclusive = [[str(d) for d in group] for group in data.get("exclusive", [])]
    required_exclusive = [[str(d) for d in group] for group in data.get("required_exclusive", [])]

    _validate_exclusive_groups(exclusive, seen_dests, label="exclusive", cmd_name=name)
    _validate_exclusive_groups(
        required_exclusive,
        seen_dests,
        label="required_exclusive",
        cmd_name=name,
    )

    return Command(
        name=name,
        params=params,
        subcommands=subcommands,
        exclusive=exclusive,
        invocation=invocation,
        guessed=bool(data.get("guessed", False)),
        subcommand_required=bool(data.get("subcommand_required", False)),
        required_exclusive=required_exclusive,
    )
