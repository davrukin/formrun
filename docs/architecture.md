# formrun Architecture

## Pipeline

```text
discover -> Command schema -> form -> argument builder -> runner
```

1. **Discover** (`src/formrun/discover/` + `src/formrun/capture_helper.py`) produces a `Command`.
2. **Schema** (`src/formrun/schema.py`) defines `Param` and `Command` with strict validation and no TUI dependency.
3. **Form** (`src/formrun/form.py` + `src/formrun/path_widgets.py`) renders a Textual 8.x UI from the `Command` schema and returns validated `FormResult`.
4. **Argument builder** (`src/formrun/argv.py`) validates values (required fields, choices, numeric types, `subcommand_required`, `required_exclusive`, `USE_CONST`) and produces a pure `list[str]` (or masked `list[str]` for display).
5. **Runner** (`src/formrun/run.py`) exits the TUI, prints the masked command via `shlex.join`, and runs the target in the real terminal (passing typed `main()` payloads via a private `0600` temp file).

## Module Responsibilities

| Module | Dependencies | Notes |
| --- | --- | --- |
| `src/formrun/schema.py` | stdlib only | `Param` (`const`), `Command` (`invocation`, `guessed`, `subcommand_required`, `required_exclusive`), strict dict & TOML validation |
| `src/formrun/capture_helper.py` | stdlib only | Runs under target script's interpreter; sole consumer of private `argparse` APIs |
| `src/formrun/main_shim.py` | stdlib only | Imports target script without firing `__main__` and calls `main(**values)` (`--payload-file` or inline JSON) |
| `src/formrun/discover/sidecar.py` | stdlib + `tomli_w` + `formrun.schema` | Reads/writes `SCRIPT.formrun.toml` atomically, with XDG config fallback for read-only dirs and guess header comments |
| `src/formrun/discover/argparse_capture.py` | stdlib + `formrun.run` + `formrun.schema` | AST `argparse` import guard (including local indirect imports), capture via `run_with_timeout` (`stdin=DEVNULL`, `cwd=script.parent`, process-group kill) |
| `src/formrun/discover/typed_main.py` | stdlib + `formrun.schema` | Pure-AST typed `def main(...)` discovery (skips CLI frameworks, decorated `main`, `sys.argv`, non-trivial `__main__` blocks) |
| `src/formrun/discover/help_parser.py` | stdlib + `formrun.run` + `formrun.schema` | Best-effort `--help` runner (`run_with_timeout`) and parser (`curl`, `git`, `python3`, `jq`, `rg`, `argparse`, shell formats) |
| `src/formrun/history.py` | stdlib + `formrun.schema` | XDG state history (dir `0o700`, file `0o600`), strips secrets on both save and load |
| `src/formrun/path_widgets.py` | `textual>=8.0` + `formrun.schema` | Drop decoding helpers, `PathInput`, `PathMultiInput`, `PathBrowseModal`, `PathField` |
| `src/formrun/form.py` | `textual>=8.0` + `formrun.path_widgets` + `formrun.argv` + `formrun.run` + `formrun.schema` | `FormApp`, `FormResult`, `OptionalConstField`, subcommand selector with drafts, guess banner, live preview |
| `src/formrun/argv.py` | stdlib + `formrun.schema` | Pure validation & `list[str]` construction, `mask_secrets`, `USE_CONST`, public helpers |
| `src/formrun/run.py` | stdlib + `formrun.argv` + `formrun.schema` | Interpreter/PEP 723/generic-executable resolution, `run_with_timeout`, private `0600` temp-file shim runner |
| `src/formrun/cli.py` | `formrun.*` | CLI flags (`--version`, `--python`, `-y/--yes`, `--no-tui`, `--set`, `--subcommand`, `--dry-run`, `--save-sidecar`), distinct exit codes |

## Kind Inference Priority

Evaluated in order inside `capture_helper.py`:

1. `BooleanOptionalAction` -> `tristate`
2. `store_true`, `store_false`, `store_const` -> `flag` (checked passes the flag; unchecked omits it)
3. `count` -> `count`
4. `choices` set, single value -> `choice`
5. `choices` set, multiple values -> `multichoice`
6. Last `_` token of `dest` in `{password, passwd, token, secret, apikey}` or `dest` ends with `api_key` -> `secret`
7. `type` is `Path` or `FileType`, or last `_` token of `dest` in `{path, file, dir, folder, input, output}` -> `path` (keeps `nargs`/`repeat` for multi-path fields)
8. `type` is `int` / `float` -> `int` / `float` (multi-value numeric flags keep `kind="float"`/`"int"` with `is_multi=True`)
9. Multiple values (`nargs` in `("*", "+")`, `nargs > 1`, `append`/`extend`) -> `list`
10. Fallback -> `text`

## Safety Guarantees

- **Fail-closed discovery**: `discover()` and `discover_with_source()` raise `DiscoveryConfirmationRequiredError` unless `confirm` is passed and returns `True`, or `allow_exec=True`. Sidecars and pure-AST typed `main()` never execute target code.
- **Process-group isolation**: `run_with_timeout()` starts discovery subprocesses with `start_new_session=True`, `stdin=subprocess.DEVNULL`, and kills the entire process group (`os.killpg(..., SIGKILL)`) on timeout.
- **Private shim payload**: Typed `main()` execution writes real kwargs JSON to a `0o600` file inside a `0o700` temp directory, passes `--payload-file`, and deletes it immediately in a context manager.
- **Strict schema validation**: `command_from_dict()` rejects invalid option flags, duplicate `dest` names, duplicate subcommand names, and unknown `exclusive` / `required_exclusive` dest references.

## Argument Ordering & Formatting

- Long single-value options use `--name=value`; short-only options with dash-prefixed values use `-s=-value`.
- `nargs="?"` with `const` emits the bare flag when `USE_CONST` is selected.
- `count` repeats the flag `count - default` times; `repeat` (`append`/`extend`) repeats the flag per item.
- `--` is inserted before positionals **only when at least one positional token is emitted**.
- Subcommand ordering:
  - Without parent positionals: `parent options, subcommand, sub options, --, sub positionals`.
  - With parent positionals: `parent options, --, parent positionals, subcommand, sub options, --, sub positionals`.

## Interpreter & Executable Resolution

Precedence in `src/formrun/run.py`:

1. Explicit `--python PATH` (validated upfront by the CLI)
2. `uv` when valid PEP 723 `# /// script` metadata is present (`tomllib`-validated)
   - Capture: `uv run --no-project --isolated --with-requirements SCRIPT python capture_helper.py SCRIPT OUT_JSON`
   - Typed `main()` shim: `uv run --no-project --isolated --with-requirements SCRIPT python main_shim.py SCRIPT --payload-file PAYLOAD_JSON`
   - CLI run: `uv run --script SCRIPT ...`
3. For Python scripts (`.py`/`.pyw` or Python/`uv run` shebang): script-adjacent `.venv/bin/python` (or `python3`), else `sys.executable`
4. For any other executable file: invoke `[str(resolved_path), *args]` directly
