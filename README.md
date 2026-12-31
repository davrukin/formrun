# formrun

`formrun` discovers a Python script's CLI parameters, opens an interactive terminal form (TUI), validates your entries, and runs the script in your real terminal — without modifying the target script.

Primary platform: macOS (Terminal.app, iTerm2). Linux is secondary. Windows is out of scope.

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
# Using uv inside the repository
uv run formrun path/to/script.py

# Or via python -m
uv run python -m formrun path/to/script.py

# If installed globally with `uv tool install .`
formrun path/to/script.py
```

### Options

```text
formrun SCRIPT [--python PATH] [--dry-run] [--save-sidecar]
```

- `--python PATH`: Explicit Python interpreter to use for both discovery and execution.
- `--dry-run`: Open the form, validate inputs, print the masked final command (`shlex.join`), and exit without running the target script.
- `--save-sidecar`: Write the discovered schema to `SCRIPT.formrun.toml` so you can customize field kinds (for example, changing `text` to `multiline`), defaults, help text, or groups.

### Discovery Order

`formrun` uses the first source that succeeds:

1. **Sidecar (`SCRIPT.formrun.toml`)** — mirrors the `Command` schema in TOML; skips script execution and confirmation prompts. Also checks `~/.config/formrun/sidecars/<name>-<hash>.formrun.toml` (`XDG_CONFIG_HOME` is respected) when an executable's directory is read-only.
2. **`argparse` capture** — runs the stdlib-only capture helper only after AST-checking for an `argparse` import and confirming with the user.
3. **Typed `main()`** — inspects top-level `def main(...)` annotations via AST without executing the script, then invokes `main(**values)` through the stdlib-only `main_shim.py` without running `if __name__ == "__main__":` guards. Scripts with unrepresentable parameter types (such as `dict[...]`) are skipped.
4. **`--help` parsing (any executable)** — accepts shell scripts, binaries, and bare command names on `PATH`. Because some programs ignore `--help` and perform real work, `formrun` asks for confirmation with a warning first, runs `--help` with `stdin=DEVNULL` and a timeout, shows a guess warning banner in the form, and automatically saves an editable `.formrun.toml` sidecar marked with `guessed = true`. Remove `guessed = true` after reviewing and refining the sidecar.

### Interpreter Selection Order

1. Explicit `--python PATH` if provided.
2. `uv` if `SCRIPT` contains valid PEP 723 `# /// script` metadata:
   - Discovery runs `capture_helper.py` in the script's isolated environment via `uv run --no-project --isolated --with-requirements SCRIPT`.
   - Execution runs `uv run --script SCRIPT ...` for CLI scripts (or `uv run --no-project --isolated --with-requirements SCRIPT python main_shim.py ...` for typed `main()` scripts).
3. A `.venv` directory next to `SCRIPT` (`SCRIPT_DIR/.venv/bin/python`) for Python scripts.
4. `sys.executable` for Python scripts, or direct execution for other executable files.

## Using the Form

- Parameters are grouped into sections matching `argparse` argument groups (ungrouped parameters fall under **Options** and **Positional arguments**).
- Scripts with `argparse` subcommands show a **Subcommand** selector (including nested subcommands) that swaps the parameter form dynamically and preserves drafts when switching back.
- Last-used non-secret values are saved to `~/.local/state/formrun/<sha256-of-script-path>.json` (`XDG_STATE_HOME` is respected when set) with mode `0600` and pre-populated on the next run.
- Help text appears beneath each field.
- The bottom bar shows a live `shlex.join` command preview (with secrets masked as `***`) and any validation errors.
- **Run** is blocked until required fields are filled, numeric/count fields are valid, and no mutually exclusive group has two members filled.
- When you run, `formrun` exits the TUI, prints the masked command, executes the script directly in your terminal (preserving stdin, colors, and `Ctrl+C`), and exits with the script's exit code.

### Keyboard Shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+R` | Run (or Dry Run when `--dry-run` is set) |
| `Ctrl+Q` | Cancel and exit without running |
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

#### Manual Terminal Check (macOS)

To verify real terminal drag-and-drop after Milestone 2:

1. Create two temporary files with spaces in their names:
   ```bash
   touch "/tmp/formrun one.txt" "/tmp/formrun two.txt"
   ```
2. Run `uv run formrun tests/fixtures/paths_and_dashes.py --dry-run` in **Terminal.app** and again in **iTerm2**.
3. Focus the `--extra-files` multi-value path field and drag both files onto the window together.
4. Confirm both paths appear on separate lines with unescaped spaces, no duplicate text, and green `✓` existence indicators.
5. Drag a single file onto `--input-file` and confirm it replaces the field cleanly.
6. Confirm the dry-run preview prints properly quoted paths via `shlex.join`.

## Safety & Security

- **Discovery executes code above `parse_args()`**: To capture an `argparse` parser, `formrun` runs the script inside a subprocess with `parse_*` methods patched to raise a `BaseException` subclass. Any top-level code or setup executed before `parse_args()` still runs during discovery.
- **Safeguards**: `formrun` parses the script with `ast` first (skipping scripts that do not import `argparse`), prompts for confirmation showing the resolved script path before executing discovery, and enforces a 10-second capture timeout.
- **No `shell=True`**: Arguments are always constructed as a `list[str]` and executed directly. Long options use `--name=value` (and short options with dash-prefixed values use `-s=-value`) with `--` before positionals when positionals are present.
- **Secrets**: Fields inferred as `secret` use masked password inputs, display as `***` in the preview and printed command, and are never saved. However, **secrets passed as command-line arguments are still visible in the OS process list (e.g. `ps`) while the target script runs**.

## Development & Testing

```bash
# Run the full test suite (unit, round-trip, PEP 723, runner, CLI, and Textual Pilot tests)
uv run pytest -v

# Verify capture_helper.py remains standard-library only
python3 -I src/formrun/capture_helper.py tests/fixtures/all_actions.py /tmp/formrun_check.json && rm /tmp/formrun_check.json
```

See [docs/architecture.md](./docs/architecture.md) for architecture details and milestone status, and [AGENTS.md](./AGENTS.md) for repository invariants.