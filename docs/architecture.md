# formrun Architecture

## Pipeline

```text
discover -> Command schema -> form -> argument builder -> runner
```

1. **Discover** (`src/formrun/discover/` + `src/formrun/capture_helper.py`) produces a `Command`.
2. **Schema** (`src/formrun/schema.py`) defines `Param` and `Command` with no TUI dependency.
3. **Form** (`src/formrun/form.py`) renders a Textual 8.x UI from the `Command` schema and returns validated field values.
4. **Argument builder** (`src/formrun/argv.py`) validates values and produces a pure `list[str]` (or masked `list[str]` for display).
5. **Runner** (`src/formrun/run.py`) exits the TUI, prints the masked command via `shlex.join`, and runs `subprocess.run(real_cmd)` in the real terminal.

## Module Responsibilities

| Module | Dependencies | Notes |
| --- | --- | --- |
| `src/formrun/schema.py` | stdlib only | `Param`, `Command` (`invocation`: `"cli" \| "main"`, `guessed: bool`), `VALID_KINDS`, dict & TOML serialization |
| `src/formrun/capture_helper.py` | stdlib only | Runs under target script's interpreter; sole consumer of private `argparse` APIs |
| `src/formrun/main_shim.py` | stdlib only | Imports target script without firing `__main__` and calls `main(**values)` |
| `src/formrun/discover/sidecar.py` | stdlib + `tomli_w` + `formrun.schema` | Reads/writes `SCRIPT.formrun.toml` atomically, with XDG config fallback for read-only dirs and guess header comments |
| `src/formrun/discover/argparse_capture.py` | stdlib + `formrun.run` + `formrun.schema` | AST `argparse` import guard, subprocess capture with 10s timeout |
| `src/formrun/discover/typed_main.py` | stdlib + `formrun.schema` | Pure-AST typed `def main(...)` discovery (never executes target) |
| `src/formrun/discover/help_parser.py` | stdlib + `formrun.run` + `formrun.schema` | Best-effort `--help` runner (`stdin=DEVNULL`, timeout) and parser for arbitrary executables |
| `src/formrun/history.py` | stdlib + `formrun.schema` | XDG state history (`0o600`), strips secrets on both save and load |
| `src/formrun/form.py` | `textual>=8.0` + `formrun.argv` + `formrun.run` + `formrun.schema` | Form widgets, `FormResult`, subcommand selector with drafts, guess warning banner, file drop, browse modal, live preview |
| `src/formrun/argv.py` | stdlib + `formrun.schema` | Pure validation & `list[str]` construction, `mask_secrets` support |
| `src/formrun/run.py` | stdlib + `formrun.argv` + `formrun.schema` | Interpreter/PEP 723/generic-executable resolution, CLI & typed `main()` preview/runner |
| `src/formrun/cli.py` | `formrun.*` | CLI flags (`--python`, `--dry-run`, `--save-sidecar`), `PATH` lookup, confirmation prompts, guess sidecar saving, orchestration |

## Kind Inference Priority

Evaluated in order inside `capture_helper.py`:

1. `BooleanOptionalAction` -> `tristate`
2. `store_true`, `store_false`, `store_const` -> `flag` (checked passes the flag; unchecked omits it)
3. `count` -> `count`
4. `choices` set, single value -> `choice`
5. `choices` set, multiple values -> `multichoice`
6. Last `_` token of `dest` in `{password, passwd, token, secret, apikey}` or `dest` ends with `api_key` -> `secret`
7. `type` is `Path` or `FileType`, or last `_` token of `dest` in `{path, file, dir, folder, input, output}` -> `path` (keeps `nargs`/`repeat` for multi-path fields)
8. `type` is `int` / `float` -> `int` / `float` (note: multi-value numeric flags like `nargs=2, type=float` keep `kind="float"` with `is_multi=True`)
9. Multiple values (`nargs` in `("*", "+")`, `nargs > 1`, `append`/`extend`) -> `list`
10. Fallback -> `text`

## Widget Mapping (Textual 8.x)

| Kind | Widget |
| --- | --- |
| `choice` | `Select` (`allow_blank=True`, sentinel `Select.NULL`) |
| `tristate` | `Select` (`default` / `on` / `off`, `allow_blank=False`) |
| `multichoice` | `SelectionList` |
| `flag` | `Checkbox` |
| `text` | `Input` |
| `int`, `float` | `Input` with `Integer` / `Number` validator (`TextArea` when `is_multi`) |
| `count` | `Input` with `Integer(minimum=base)` validator |
| `multiline`, `list` | `TextArea` (one item per line for lists) |
| `secret` | `Input(password=True)` |
| `path` | `PathField` (`PathInput` or `PathMultiInput`, `Browse` button -> `PathBrowseModal` with `DirectoryTree`, existence indicator) |

## File Drop & Paste Routing

- Terminals emit dragged files as bracketed paste (`events.Paste`).
- `PathInput` and `PathMultiInput` override `on_paste` and call both `event.prevent_default()` and `event.stop()` so Textual's MRO walk does not also run the base `_on_paste` handler.
- Tokens are parsed via `shlex.split` and decoded with `urllib.parse.urlparse`/`unquote` for `file://` URLs. Parse errors insert raw text.
- Single-value path fields replace; multi-value path fields append one path per line.
- `FormApp.on_event` routes unfocused `events.Paste` to the path field when no modal is open, no path field is focused, the form contains **exactly one** path field, and every parsed token exists on disk.

## Argument Ordering & Formatting

- Long single-value options use `--name=value` so values starting with `-` (and empty strings) parse unambiguously.
- Short-only options with dash-prefixed values use `-s=-value`.
- `count` repeats the flag `count - default` times; `repeat` (`append`/`extend`) repeats the flag per item.
- `--` is inserted before positionals **only when at least one positional token is emitted**.
- Subcommand ordering:
  - Without parent positionals: `parent options, subcommand, sub options, --, sub positionals`.
  - With parent positionals: `parent options, --, parent positionals, subcommand, sub options, --, sub positionals` (Python's `argparse` strictly requires parent positionals before the subcommand token; inserting `--` before them also protects dash-prefixed parent positionals).

## Interpreter & Executable Resolution

Precedence in `src/formrun/run.py`:

1. Explicit `--python PATH`
2. `uv` when valid PEP 723 `# /// script` metadata is present (`tomllib`-validated)
   - Capture: `uv run --no-project --isolated --with-requirements SCRIPT python capture_helper.py SCRIPT OUT_JSON`
   - Typed `main()` shim: `uv run --no-project --isolated --with-requirements SCRIPT python main_shim.py SCRIPT PAYLOAD_JSON`
   - CLI run: `uv run --script SCRIPT ...`
3. For Python scripts (`.py`/`.pyw` or Python/`uv run` shebang): script-adjacent `.venv/bin/python` (or `python3`), else `sys.executable`
4. For any other executable file: invoke `[str(resolved_path), *args]` directly

## Milestones

- **Milestone 1 (Done)**: `schema.py`, `capture_helper.py`, `discover/argparse_capture.py`, `argv.py`, `--dry-run` CLI, fixtures, round-trip tests.
- **Milestone 2 (Done)**: `form.py`, file drop + browse modal, live masked preview, `run.py`, PEP 723 `uv` support, CLI integration, Pilot tests, docs.
- **Milestone 3 (Done)**: TOML sidecars (`SCRIPT.formrun.toml`, `--save-sidecar`), last-values history (`~/.local/state/formrun/<hash>.json`, excluding secrets), nested subcommand selector in TUI with draft preservation, typed `main()` AST discovery + `main_shim.py`.
- **Milestone 4 (Done)**: `--help` parsing for arbitrary executables with confirmation warning, `stdin=DEVNULL`, and timeout, auto-saved as an editable sidecar labeled as a guess (with XDG config fallback for read-only dirs) and a warning banner in the form.
