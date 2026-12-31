"""Best-effort ``--help`` text parser and runner for arbitrary executables."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from formrun.discover.argparse_capture import DiscoveryError
from formrun.run import build_script_command, can_execute
from formrun.schema import Command, Param, ParamKind

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
SECTION_HEADER_RE = re.compile(r"^([A-Za-z][A-Za-z0-9 _/-]{1,40}):\s*$")
INLINE_USAGE_RE = re.compile(r"^[Uu][Ss][Aa][Gg][Ee]:\s*(.*)$")
OPT_LINE_RE = re.compile(r"^( {1,8}|\t)(-.+)$")
POS_LINE_RE = re.compile(r"^( {1,8}|\t)(<?[A-Za-z_][A-Za-z0-9_.-]*>?(?:\s*\.\.\.)?)(.*)$")
NEG_OPT_RE = re.compile(r"^--\[no-\]([A-Za-z0-9][A-Za-z0-9_-]*)$")
FLAG_TOKEN_RE = re.compile(r"^(--?[A-Za-z0-9][A-Za-z0-9_-]*)")

_POSITIONAL_HEADERS = frozenset({"positional arguments", "arguments", "args"})
_GENERIC_OPT_HEADERS = frozenset(
    {"options", "optional arguments", "command options", "flags", "general options"}
)
_SKIP_HEADERS = frozenset(
    {
        "examples",
        "example",
        "commands",
        "subcommands",
        "environment",
        "environment variables",
        "exit status",
        "see also",
        "notes",
        "author",
        "authors",
    }
)

_SECRET_TOKENS = frozenset({"password", "passwd", "token", "secret", "apikey"})
_PATH_TOKENS = frozenset(
    {"path", "file", "dir", "folder", "input", "output", "filename", "directory", "patternfile"}
)
_INT_TOKENS = frozenset(
    {
        "int",
        "integer",
        "num",
        "number",
        "count",
        "port",
        "n",
        "seconds",
        "timeout",
        "limit",
        "max",
        "min",
        "size",
        "width",
        "height",
    }
)
_FLOAT_TOKENS = frozenset({"float", "rate", "ratio", "factor", "weight"})


class HelpParseError(DiscoveryError):
    """Raised when running ``--help`` on an executable fails."""


class HelpTimeoutError(HelpParseError):
    """Raised when ``--help`` exceeds the configured timeout."""


def _strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")


def _split_top_level(text: str, *, sep: str) -> list[str]:
    """Split ``text`` on ``sep`` outside ``{}``, ``<>``, ``[]``, and ``()``."""
    parts: list[str] = []
    depth = 0
    start = 0
    for idx, ch in enumerate(text):
        if ch in "{<[(":
            depth += 1
        elif ch in "}>])" and depth > 0:
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(text[start:idx])
            start = idx + 1
    parts.append(text[start:])
    return parts


def _split_spec_and_help(body: str) -> tuple[str, str]:
    """Split an option/positional specification from inline help on 2+ spaces or tab."""
    depth = 0
    idx = 0
    length = len(body)
    while idx < length:
        ch = body[idx]
        if ch in "{<[(":
            depth += 1
        elif ch in "}>])" and depth > 0:
            depth -= 1
        elif depth == 0 and ch == "\t":
            return body[:idx].rstrip(), body[idx:].strip()
        elif depth == 0 and ch == " " and idx + 1 < length and body[idx + 1] == " ":
            return body[:idx].rstrip(), body[idx:].strip()
        idx += 1
    return body.rstrip(), ""


def _parse_choices(metavar: str) -> tuple[list[Any] | None, bool]:
    """Extract choices from ``{a,b,c}``, ``<a|b|c>``, or ``(a|b|c)`` metavars."""
    stripped = metavar.strip()
    is_multi = "..." in stripped or bool(re.search(r"\]\s*$", stripped) and re.search(r"\b\w+\s+\.\.\.", stripped))

    m_brace = re.search(r"\{([^{}]+)\}", stripped)
    if m_brace:
        items = [item.strip() for item in m_brace.group(1).split(",") if item.strip()]
        if len(items) >= 2:
            # Handle argparse repeated choices like "{a,b,c} [{a,b,c} ...]"
            multi = "..." in stripped or stripped.count("{") >= 2
            return items, multi

    m_pipe = re.search(r"[<(]([^<>()]*\|[^<>()]*)[>)]", stripped)
    if m_pipe:
        items = [item.strip() for item in m_pipe.group(1).split("|") if item.strip()]
        if len(items) >= 2:
            return items, is_multi

    return None, False


def _tokenize_name(name: str) -> set[str]:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", name.lower()).strip("_")
    return {tok for tok in cleaned.split("_") if tok}


def _infer_value_kind(dest: str, metavar: str) -> tuple[ParamKind, list[Any] | None, str | int | None]:
    choices, choice_multi = _parse_choices(metavar)
    if choices is not None:
        if choice_multi:
            return "multichoice", choices, "+"
        return "choice", choices, None

    is_multi = "..." in metavar or bool(re.search(r"\b([A-Za-z_]\w*)\s+\[\1\s+\.\.\.\]", metavar))
    lower_dest = dest.lower()
    dest_tokens = _tokenize_name(dest)
    last_dest_token = lower_dest.rsplit("_", 1)[-1]
    meta_tokens = _tokenize_name(metavar)
    all_tokens = dest_tokens | meta_tokens

    nargs: str | int | None = "+" if is_multi else None

    if last_dest_token in _SECRET_TOKENS or lower_dest.endswith("api_key") or (meta_tokens & _SECRET_TOKENS):
        return "secret", None, nargs
    if last_dest_token in _PATH_TOKENS or (all_tokens & _PATH_TOKENS):
        return "path", None, nargs
    if meta_tokens & _FLOAT_TOKENS or last_dest_token in _FLOAT_TOKENS:
        return "float", None, nargs
    if meta_tokens & _INT_TOKENS or last_dest_token in _INT_TOKENS:
        return "int", None, nargs
    if is_multi:
        return "list", None, nargs
    return "text", None, nargs


def _parse_option_spec(spec: str) -> tuple[list[str], str] | None:
    """Parse an option specification like ``-o, --output FILE`` into ``(flags, metavar)``."""
    raw_aliases = [part.strip() for part in _split_top_level(spec, sep=",") if part.strip()]
    if not raw_aliases:
        return None

    flags: list[str] = []
    metavar = ""

    # Support argparse mutually exclusive display like ``--color | --no-color``
    expanded_aliases: list[str] = []
    for alias in raw_aliases:
        if " | " in alias:
            expanded_aliases.extend(part.strip() for part in alias.split(" | ") if part.strip())
        else:
            expanded_aliases.append(alias)

    for alias in expanded_aliases:
        if not alias.startswith("-"):
            return None

        # Check --[no-]flag [METAVAR]
        m_neg = re.match(r"^(--\[no-\][A-Za-z0-9][A-Za-z0-9_-]*)(.*)$", alias)
        if m_neg:
            tok = m_neg.group(1)
            rest = m_neg.group(2).strip()
            base = tok.removeprefix("--[no-]")
            for fl in (f"--{base}", f"--no-{base}"):
                if fl not in flags:
                    flags.append(fl)
            if rest and not metavar:
                metavar = rest.lstrip("=").strip()
            continue

        # Check --flag=METAVAR or --flag[=METAVAR] or --flag METAVAR
        m_flag = FLAG_TOKEN_RE.match(alias)
        if not m_flag:
            # Handle bare single-dash like "-"
            return None
        flag = m_flag.group(1)
        rest = alias[m_flag.end() :].strip()
        if flag not in flags:
            flags.append(flag)
        if rest:
            if rest.startswith("="):
                candidate = rest[1:].strip()
            elif rest.startswith("[="):
                candidate = rest[2:].rstrip("]").strip()
            else:
                candidate = rest
            if candidate and not metavar:
                metavar = candidate

    if not flags:
        return None
    return flags, metavar


def _dest_from_flags(flags: list[str]) -> str:
    long_pos = [f for f in flags if f.startswith("--") and not f.startswith("--no-")]
    long_any = [f for f in flags if f.startswith("--")]
    if long_pos:
        chosen = max(long_pos, key=len)
    elif long_any:
        chosen = max(long_any, key=len)
    else:
        chosen = flags[0]
    cleaned = chosen.lstrip("-").replace("-", "_")
    return cleaned or "arg"


def _is_tristate_flags(flags: list[str]) -> bool:
    flag_set = set(flags)
    for fl in flags:
        if fl.startswith("--") and not fl.startswith("--no-"):
            if f"--no-{fl[2:]}" in flag_set:
                return True
    return False


def _is_skipped_flags(flags: list[str]) -> bool:
    return set(flags) <= {"-h", "--help"} or set(flags) <= {"-V", "--version"} or set(flags) == {"--version"}


def _collect_continuation(
    lines: list[str],
    start_idx: int,
    base_indent: int,
) -> tuple[list[str], int]:
    """Collect indented continuation lines belonging to the current option/positional entry."""
    collected: list[str] = []
    idx = start_idx
    while idx < len(lines):
        line = lines[idx]
        if not line.strip():
            # Keep only the first paragraph of help text so long man-page blocks stay readable.
            break
        if SECTION_HEADER_RE.match(line):
            break
        indent = len(line) - len(line.lstrip(" \t"))
        if indent <= base_indent:
            break
        if indent <= 8 and (m_next := OPT_LINE_RE.match(line)) is not None:
            next_body = m_next.group(2)
            next_spec, next_help = _split_spec_and_help(next_body)
            if _parse_option_spec(next_spec) is not None and (
                next_help
                or re.match(
                    r"^(?:--\[no-\][A-Za-z0-9][A-Za-z0-9_-]*|--[A-Za-z0-9][A-Za-z0-9_-]*(?:=\S+)?|-[A-Za-z0-9](?:,\s*--|\s+[A-Z<\[{]))",
                    next_body,
                )
            ):
                break
        collected.append(line.strip())
        idx += 1
    return collected, idx


def _parse_usage_positionals(usage_lines: list[str]) -> list[Param]:
    if not usage_lines:
        return []
    first = usage_lines[0].strip()
    tokens = first.split()
    if not tokens:
        return []
    # Skip executable name (first token)
    tokens = tokens[1:]
    params: list[Param] = []
    seen_dests: set[str] = set()
    skip_next = False
    for tok in tokens:
        if skip_next:
            skip_next = False
            continue
        if tok == "--":
            continue
        lower = tok.lower()
        if lower in {"[options]", "[options...]", "[option...]", "[flags]"}:
            continue
        if tok.startswith("-"):
            # Skip single option token and its value placeholder if present in usage line.
            if "=" not in tok and not tok.endswith("]"):
                skip_next = True
            continue
        if tok.startswith("[") and tok.endswith("]"):
            inner = tok[1:-1].strip()
            if inner.startswith("-"):
                continue
            is_optional = True
            is_multi = "..." in inner
            name_raw = inner.replace("...", "").strip().strip("<>")
        elif tok.startswith("<") and tok.endswith(">"):
            inner = tok[1:-1].strip()
            is_optional = False
            is_multi = "..." in inner
            name_raw = inner.replace("...", "").strip()
        elif tok.endswith("..."):
            is_optional = False
            is_multi = True
            name_raw = tok[:-3].strip().strip("<>")
        elif tok.isupper() and re.match(r"^[A-Z][A-Z0-9_-]*$", tok):
            is_optional = False
            is_multi = False
            name_raw = tok
        else:
            continue

        if not name_raw or name_raw in {"...", "command", "COMMAND", "SUBCOMMAND"}:
            continue
        # Ignore stray closing tokens like "file...]" or bare punctuation
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_-]*$", name_raw):
            continue
        dest = name_raw.lower().replace("-", "_")
        if dest in seen_dests:
            continue
        seen_dests.add(dest)
        kind, choices, _ = _infer_value_kind(dest, name_raw)
        nargs: str | int | None = None
        if is_multi:
            nargs = "*" if is_optional else "+"
            if kind == "text":
                kind = "list"
        elif is_optional:
            nargs = "?"
        params.append(
            Param(
                dest=dest,
                flags=[],
                kind=kind,
                required=not is_optional,
                choices=choices,
                nargs=nargs,
            )
        )
    return params


def parse_help_text(text: str, *, name: str) -> Command | None:
    """Parse ``--help`` output into a best-effort guessed ``Command`` schema."""
    cleaned = _strip_ansi(text)
    lines = cleaned.splitlines()
    if not lines:
        return None

    params: list[Param] = []
    seen_dests: set[str] = set()
    usage_lines: list[str] = []
    found_pos_section = False

    section = "preamble"
    current_group = ""
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        stripped = line.strip()
        if not stripped:
            idx += 1
            continue

        m_usage = INLINE_USAGE_RE.match(line)
        if m_usage:
            rest = m_usage.group(1).strip()
            if rest:
                usage_lines.append(rest)
                idx += 1
                while idx < len(lines) and lines[idx].startswith((" ", "\t")) and lines[idx].strip():
                    usage_lines.append(lines[idx].strip())
                    idx += 1
            else:
                section = "usage"
                idx += 1
            continue

        m_header = SECTION_HEADER_RE.match(line)
        if m_header:
            header = m_header.group(1).strip()
            header_low = header.lower()
            if header_low in _POSITIONAL_HEADERS:
                section = "positional"
                found_pos_section = True
                current_group = ""
            elif header_low == "usage":
                section = "usage"
            elif header_low in _SKIP_HEADERS:
                section = "skip"
            else:
                section = "options"
                current_group = "" if header_low in _GENERIC_OPT_HEADERS else header
            idx += 1
            continue

        if section == "usage":
            usage_lines.append(stripped)
            idx += 1
            continue

        if section == "skip":
            idx += 1
            continue

        if section == "positional":
            m_pos = POS_LINE_RE.match(line)
            if m_pos:
                base_indent = len(line) - len(line.lstrip(" \t"))
                raw_rest = m_pos.group(2) + m_pos.group(3)
                spec, inline_help = _split_spec_and_help(raw_rest)
                spec_clean = spec.strip()
                cont, next_idx = _collect_continuation(lines, idx + 1, base_indent)
                help_text = " ".join([p for p in [inline_help, *cont] if p])
                idx = next_idx

                is_optional = spec_clean.startswith("[") and spec_clean.endswith("]")
                is_multi = "..." in spec_clean
                inner = spec_clean.strip("[]<>").replace("...", "").strip()
                if not re.match(r"^[A-Za-z_][A-Za-z0-9_-]*$", inner):
                    continue
                dest = inner.lower().replace("-", "_")
                if dest in seen_dests:
                    continue
                seen_dests.add(dest)
                kind, choices, _ = _infer_value_kind(dest, inner)
                nargs: str | int | None = None
                if is_multi:
                    nargs = "*" if is_optional else "+"
                    if kind == "text":
                        kind = "list"
                elif is_optional:
                    nargs = "?"
                params.append(
                    Param(
                        dest=dest,
                        flags=[],
                        kind=kind,
                        required=not is_optional,
                        choices=choices,
                        nargs=nargs,
                        help=help_text,
                    )
                )
                continue
            idx += 1
            continue

        # Option parsing (active in "options" and "preamble")
        m_opt = OPT_LINE_RE.match(line)
        if m_opt:
            base_indent = len(line) - len(line.lstrip(" \t"))
            body = m_opt.group(2)
            # In preamble, ignore lines like "---" horizontal rules or bullet lists "- item"
            if body.startswith("---"):
                idx += 1
                continue
            spec, inline_help = _split_spec_and_help(body)
            parsed = _parse_option_spec(spec)
            if parsed is None:
                idx += 1
                continue
            flags, metavar = parsed
            # Guard against prose lines starting with "- word" in preamble
            if section == "preamble" and not any(f.startswith("--") for f in flags) and not inline_help:
                idx += 1
                continue
            if _is_skipped_flags(flags):
                _cont, next_idx = _collect_continuation(lines, idx + 1, base_indent)
                idx = next_idx
                continue

            cont, next_idx = _collect_continuation(lines, idx + 1, base_indent)
            help_text = " ".join([p for p in [inline_help, *cont] if p])
            idx = next_idx

            # Handle single-line option wrapped where help is separated by single space only
            if not metavar and _is_tristate_flags(flags):
                kind: ParamKind = "tristate"
                default: object = None
                choices: list[Any] | None = None
                nargs = None
            elif not metavar:
                kind = "flag"
                default = False
                choices = None
                nargs = None
            else:
                kind, choices, nargs = _infer_value_kind(_dest_from_flags(flags), metavar)
                default = None

            dest = _dest_from_flags(flags)
            if dest in seen_dests:
                continue
            seen_dests.add(dest)

            required = bool(re.search(r"[\[(]required[\])]", help_text, re.IGNORECASE))
            params.append(
                Param(
                    dest=dest,
                    flags=flags,
                    kind=kind,
                    required=required,
                    default=default,
                    choices=choices,
                    nargs=nargs,
                    help=help_text,
                    group=current_group,
                )
            )
            continue

        idx += 1

    if not found_pos_section and usage_lines:
        for pos_param in _parse_usage_positionals(usage_lines):
            if pos_param.dest not in seen_dests:
                seen_dests.add(pos_param.dest)
                params.append(pos_param)

    if not params:
        return None

    return Command(name=name, params=params, invocation="cli", guessed=True)


def discover_help(
    script_path: str | Path,
    *,
    python: str | Path | None = None,
    timeout: float = 5.0,
) -> Command | None:
    """Invoke ``script_path --help`` with a timeout and parse the output as a guessed schema."""
    script = Path(script_path).resolve()
    if not can_execute(script, python=python):
        return None

    try:
        cmd = build_script_command(script, ["--help"], python=python)
    except RuntimeError as exc:
        raise HelpParseError(str(exc)) from exc

    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise HelpTimeoutError(
            f"Timed out after {timeout}s running {script} --help"
        ) from exc
    except OSError as exc:
        raise HelpParseError(f"Failed running {script} --help: {exc}") from exc

    if proc.stdout.strip():
        parsed = parse_help_text(proc.stdout, name=script.name)
        if parsed is not None:
            return parsed
    if proc.stderr.strip():
        return parse_help_text(proc.stderr, name=script.name)
    return None
