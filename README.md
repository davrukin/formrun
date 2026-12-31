# formrun

`formrun` discovers a script or executable's parameters, opens an interactive terminal form (TUI), validates your entries, and runs it in your real terminal — without modifying the target.

Primary platform: macOS (Terminal.app, iTerm2). Linux is secondary. Windows is out of scope.

## Supported CLIs & Known Limits

- **Most reliable:** Python `argparse` scripts (including subcommands, nested subcommands, mutually exclusive groups, required groups/subcommands, `nargs="?"` with `const`, `Path`/`FileType`, `BooleanOptionalAction`, `count`, `append`/`extend`, and local indirect `argparse` imports).
- **Sidecar overrides:** `SCRIPT.formrun.toml` works for any CLI and skips discovery execution.
- **Typed `main()` scripts:** Pure-AST discovery for standalone Python scripts with representable annotations (`str`, `int`, `float`, `bool`, `Path`, `Literal`, `Optional`, homogeneous `list`/`Sequence`/`tuple[T, ...]`). Scripts importing CLI frameworks (`argparse`, `click`, `typer`, `optparse`, `fire`, etc.), using decorators, referencing `sys.argv`, or doing non-trivial work in `if __name__ == "__main__":` are intentionally skipped so `formrun` does not bypass their real CLI.
- **Best-effort fallback (`--help`):** Parses GNU/shell, `argparse`, `ripgrep`/clap, `curl`, `git`, `python3`, and `jq` style `--help` output into a guessed sidecar marked `guessed = true`. Complex tools with subcommand-specific flags, custom `ArgumentParser.parse_args()` overrides without `super()`, or non-standard help formatting may need manual refinement in the `.formrun.toml` sidecar.
- **Out of scope:** Click/Typer native introspection (use Trogon), desktop/web GUIs, Windows, and remote file upload over SSH.

## Requirements

- Python 3.11+
- [`uv`](https://docs.astral.sh/uv/) (recommended for installation and required for scripts with PEP 723 inline metadata)

## Installation

### From a local clone (development)

```bash
uv sync
```

### Global CLI install

```bash
uv tool install .
```

## Running

```bash
# Interactive TUI
uv run formrun path/to/script.py
uv run python -m formrun path/to/script.py
formrun path/to/script.py  # after `uv tool install .`

# Bare executable name on PATH
formrun curl

# Non-interactive / CI usage
formrun path/to/script.py --yes --no-tui --set name=Alice --dry-run
formrun path/to/tool.py --yes --no-tui --subcommand deploy --set target=web
```

### Options

```text
formrun SCRIPT [--version] [--python PATH] [-y | --yes]
               [--no-tui] [--set KEY=VALUE ...] [--subcommand NAME ...]
               [--dry-run] [--save-sidecar]
```

- `--version`: Print the installed `formrun` version and exit.
- `--python PATH`: Explicit Python interpreter to use for both discovery and execution (validated upfront).
- `-y`, `--yes`: Automatically confirm executing the target for discovery (`argparse` capture or `--help`).
- `--no-tui`: Skip the interactive form and run with saved history, defaults, `--subcommand`, and `--set`.
- `--set KEY=VALUE`: Supply a parameter value in non-interactive mode (repeatable for multi-value fields).
- `--subcommand NAME`: Select a subcommand in non-interactive mode (repeatable for nested subcommands).
- `--dry-run`: Validate inputs, print the masked final command (`shlex.join`), and exit without running the target. When stdin is not a TTY and no form callback is provided, `--dry-run` automatically runs non-interactively.
- `--save-sidecar`: Write the discovered schema to `SCRIPT.formrun.toml` so you can customize field kinds (for example, changing `text` to `multiline`), defaults, help text, or groups.

### Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Success (or target exited `0` / `--dry-run` succeeded) |
| `1` | Discovery, missing target/interpreter, sidecar, or runtime error |
| `2` | Validation error (missing required field, invalid choice/type, exclusive group conflict, etc.) |
| `3` | User cancelled the TUI form (`Ctrl+Q` or Cancel button) |
| `130` | Discovery confirmation declined, or interrupted with `Ctrl+C` |

### Discovery Order

`formrun` uses the first source that succeeds:

1. **Sidecar (`SCRIPT.formrun.toml`)** — mirrors the `Command` schema in TOML; skips script execution and confirmation prompts. Also checks `~/.config/formrun/sidecars/<name>-<hash>.formrun.toml` (`XDG_CONFIG_HOME` is respected) when an executable's directory is read-only.
2. **`argparse` capture** — runs the stdlib-only capture helper only after AST-checking for direct or local indirect `argparse` imports and confirming with the user.
3. **Typed `main()`** — inspects top-level `def main(...)` annotations via AST without executing the script (skipping scripts with CLI indicators), then invokes `main(**values)` through the stdlib-only `main_shim.py`.
4. **`--help` parsing (any executable)** — accepts shell scripts, binaries, and bare command names on `PATH`. Because some programs ignore `--help` and perform real work, `formrun` asks for confirmation with a warning first, runs `--help` with `stdin=DEVNULL` in its own process group with a timeout, shows a guess warning banner in the form, and automatically saves an editable `.formrun.toml` sidecar marked with `guessed = true`. Remove `guessed = true` after reviewing and refining the sidecar.

The Python library API (`discover()` and `discover_with_source()`) also fails closed: it raises `DiscoveryConfirmationRequiredError` before executing a target unless callers pass a `confirm` callback or `allow_exec=True`.

### Interpreter Selection Order

1. Explicit `--python PATH` if provided.
2. `uv` if `SCRIPT` contains valid PEP 723 `# /// script` metadata:
   - Discovery runs `capture_helper.py` in the script's isolated environment via `uv run --no-project --isolated --with-requirements SCRIPT`.
   - Execution runs `uv run --script SCRIPT ...` for CLI scripts (or `uv run --no-project --isolated --with-requirements SCRIPT python main_shim.py ...` for typed `main()` scripts).
3. A `.venv` directory next to `SCRIPT` (`SCRIPT_DIR/.venv/bin/python`) for Python scripts.
4. `sys.executable` for Python scripts, or direct execution for other executable files.

## Using the Form

- Parameters are grouped into sections matching `argparse` argument groups (ungrouped parameters fall under **Options** and **Positional arguments**).
- Scripts with `argparse` subcommands show a **Subcommand** selector (including nested subcommands) that swaps the parameter form dynamically and preserves non-secret drafts when switching back. Required subcommands disallow blank selection.
- Optional-value flags (`nargs="?"` with `const`) include a **Use bare flag** checkbox to emit the flag without a value.
- Last-used non-secret values are saved to `~/.local/state/formrun/<sha256-of-script-path>.json` (`XDG_STATE_HOME` is respected) with directory mode `0700` and file mode `0600`, and pre-populated on the next run.
- Help text appears beneath each field.
- The bottom bar shows a live `shlex.join` command preview (with secrets masked as `***`) and any validation errors.
- **Run** is blocked until required fields, choices, numeric/count types, required subcommands, and mutually exclusive groups are all valid.
- When you run, `formrun` exits the TUI, prints the masked command, executes the target directly in your terminal (preserving stdin, colors, and `Ctrl+C`), and returns the target's exit code.

### Keyboard Shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+R` | Run (or Dry Run when `--dry-run` is set) |
| `Ctrl+Q` | Cancel and exit with code `3` |
| `Tab` / `Shift+Tab` | Move between fields |
| `Escape` | Close the directory browser modal |

### Drag-and-Drop Files & Browse Modal

Terminals translate dragged files into bracketed pasted text. `formrun`'s path fields decode:

- Backslash-escaped paths (Terminal.app style, e.g. `/Users/me/My\ Folder/file\ 1.txt`)
- Single- or double-quoted paths (iTerm2 / shell style)
- Percent-encoded `file://` URLs (including `file://localhost/...`)

Behavior:

- **Single-value path field**: replaces the field's value with the dropped path.
- **Multi-value path field** (`nargs="+"`, `nargs="*"`, `append`, etc.): appends dropped paths, one per line.
- **Malformed quotes**: falls back to inserting the raw pasted text.
- **Unfocused drop**: if no path field is focused and the form has **exactly one** path field, pasting text whose every token is an existing path routes directly into that path field.
- **Existence indicator**: displays whether each path currently exists as a file/directory, without blocking missing paths (since output paths may not exist yet).
- **Browse button**: opens a `DirectoryTree` modal; selecting a file fills the field immediately, and **Select** chooses the highlighted directory.

#### Manual macOS Drag-and-Drop Check

To verify real terminal drag-and-drop on macOS:

1. Create two temporary files with spaces in their names:
   ```bash
   touch "/tmp/formrun one.txt" "/tmp/formrun two.txt"
   ```
2. Run `uv run formrun tests/fixtures/paths_and_dashes.py --yes --dry-run` in **Terminal.app** and again in **iTerm2**.
3. Focus the `--extra-files` multi-value path field and drag both files onto the window together.
4. Confirm both paths appear on separate lines with unescaped spaces, no duplicate text, and green `✓` existence indicators.
5. Drag a single file onto `--input-file` and confirm it replaces the field cleanly.
6. Confirm the dry-run preview prints properly quoted paths via `shlex.join`.

## Safety & Security

- **Discovery executes code above `parse_args()`**: To capture an `argparse` parser, `formrun` runs the script inside a subprocess (`stdin=DEVNULL`, `cwd=script.parent`, dedicated process group killed on timeout) with `parse_*` methods patched to raise a `BaseException` subclass. Any top-level code or setup executed before `parse_args()` still runs during discovery.
- **Safeguards**: `formrun` parses the script (and local relative imports) with `ast` first, refuses to execute without confirmation (or explicit `--yes` / `allow_exec=True`), enforces a timeout, and kills the entire process group if discovery hangs or spawns children.
- **No `shell=True`**: Arguments are always constructed as a `list[str]` and executed directly. Long options use `--name=value` (and short options with dash-prefixed values use `-s=-value`) with `--` before positionals when positionals are present.
- **Secrets**: Fields inferred as `secret` use masked password inputs, display as `***` in the preview and printed command, and are never saved in history or drafts. For typed `main()` scripts, the real payload is passed to `main_shim.py` through a temporary `0600` JSON file (removed immediately after exit) rather than on the command line. For CLI scripts, **secrets passed as command-line arguments are still visible in the OS process list (e.g. `ps`) while the target runs**.

## Development & Testing

```bash
# Lint with ruff
uv run ruff check src tests

# Run the full test suite
uv run pytest -v

# Verify capture_helper.py and main_shim.py remain standard-library only
python3 -I src/formrun/capture_helper.py tests/fixtures/all_actions.py /tmp/formrun_check.json && rm /tmp/formrun_check.json
python3 -I src/formrun/main_shim.py tests/fixtures/typed_script.py '{"kwargs": {"input_file": "/tmp/a.txt", "count": 0}, "types": {"input_file": "path"}}'

# Build wheel and sdist
uv build
```

See [docs/architecture.md](./docs/architecture.md) for architecture details and [AGENTS.md](./AGENTS.md) for repository invariants.