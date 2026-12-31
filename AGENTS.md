# AGENTS.md

Instructions for AI coding assistants working in `formrun`.

## Overview

`formrun SCRIPT` discovers a script or executable's CLI parameters, displays an interactive Textual TUI form (or runs non-interactively with `--no-tui`), validates inputs, exits the TUI, prints the masked command (`shlex.join`), and runs the target in the real terminal without modifying it.

## Architecture Pipeline

```text
discover -> Command schema -> form -> argument builder -> runner
```

| Module | Responsibility |
| --- | --- |
| `src/formrun/schema.py` | Pure dataclasses (`Param` with `const`, `Command` with `invocation`, `guessed`, `subcommand_required`, `required_exclusive`), dict & TOML serialization with strict validation. **No Textual imports.** |
| `src/formrun/capture_helper.py` | Runs in a subprocess under the target script's interpreter and dumps an `argparse` parser as JSON. **Standard library only.** |
| `src/formrun/main_shim.py` | Imports a target script without triggering `__main__` and calls `main(**values)` (supports `--payload-file`). **Standard library only.** |
| `src/formrun/discover/sidecar.py` | TOML sidecar (`SCRIPT.formrun.toml` + XDG config fallback) discovery and atomic writer (`tomllib` / `tomli-w`). |
| `src/formrun/discover/argparse_capture.py` | AST guard (`imports_argparse`, including bounded local indirect imports) and subprocess wrapper (`discover_argparse`) using `run_with_timeout` (`stdin=DEVNULL`, `cwd=script.parent`, process-group kill). |
| `src/formrun/discover/typed_main.py` | Pure-AST discovery for standalone typed `def main(...)` scripts (skips CLI frameworks, decorated `main`, `sys.argv`, and non-trivial `__main__` blocks). Never executes target. |
| `src/formrun/discover/help_parser.py` | Best-effort `--help` runner (`run_with_timeout`) and parser (supports `curl`, `git`, `python3`, `jq`, `rg`, `argparse`, and shell formats). Always sets `guessed=True`. |
| `src/formrun/history.py` | Persists last-used non-secret values under `~/.local/state/formrun/<sha256>.json` (dir `0o700`, file `0o600`). |
| `src/formrun/path_widgets.py` | Path drop decoding helpers, `PathInput`, `PathMultiInput`, `PathBrowseModal`, and `PathField`. |
| `src/formrun/form.py` | Textual 8.x `FormApp`, `FormResult`, `OptionalConstField`, nested subcommand selector with drafts, guess warning banner, live preview, validation, and unfocused paste routing. |
| `src/formrun/argv.py` | Pure `validate_values()` and `build_argv()` (supports `mask_secrets=True`, `USE_CONST`, choices, numeric types, `subcommand_required`, `required_exclusive`) plus public helpers. **No `shell=True`, never builds a shell string.** |
| `src/formrun/run.py` | Interpreter, PEP 723 `uv`, and generic-executable resolution; `run_with_timeout` process-group helper; private `0600` temp-file payload runner for typed `main()`. |
| `src/formrun/cli.py` | CLI entrypoint (`formrun SCRIPT [--version] [--python PATH] [-y/--yes] [--no-tui] [--set KEY=VALUE] [--subcommand NAME] [--dry-run] [--save-sidecar]`) with distinct exit codes (`0`, `1`, `2`, `3`, `130`). |

## Strict Invariants

1. `src/formrun/schema.py` must use only the Python standard library (never import `textual`).
2. `src/formrun/capture_helper.py` and `src/formrun/main_shim.py` must use only the Python standard library and never import `formrun`. Keep all access to private `argparse` APIs inside `capture_helper.py`.
3. `_CapturedParser` in `capture_helper.py` must inherit from `BaseException` (not `Exception`) so user `except Exception:` blocks cannot swallow it.
4. `src/formrun/argv.py` must return `list[str]` and never construct shell strings or invoke `shell=True`. Do not import private `_` helpers from `argv.py` in other modules.
5. Never persist secrets (in `history.py`, drafts, or sidecars). Always mask secret values (`***`) in UI previews and printed commands, and pass typed `main()` payloads through a `0600` temp file (deleted after exit). Document that CLI-arg secrets remain visible in `ps`.
6. **Fail closed:** never execute a target for discovery (`argparse` capture or `--help` parsing) in either the CLI or library API without explicit confirmation (`confirm=...`) or `allow_exec=True` (`--yes`), always with `stdin=DEVNULL` and a process-group-killing timeout. Always label `--help` output as a guess (`guessed = true`).

## Textual 8.x Guidelines

- Always verify Textual APIs against the installed version in `.venv` instead of relying on memory (`textual>=8.0`, tested on `8.2.8`).
- Use `Select.NULL` (and `select.is_blank()`) — `Select.BLANK` is not the blank sentinel in Textual 8.x.
- In `Input`/`TextArea` subclasses overriding `on_paste(self, event: events.Paste)`, call **both** `event.prevent_default()` and `event.stop()` so Textual's MRO walk does not also execute the default `_on_paste` handler and double-insert text.
- To intercept unfocused file drops before a non-path widget consumes them, override `App.on_event` checking `isinstance(event, events.Paste) and not event.is_forwarded`.

## `uv` and PEP 723 Scripts

- Run `capture_helper.py` inside a PEP 723 script's environment via:
  `uv run --no-project --isolated --with-requirements SCRIPT python capture_helper.py SCRIPT OUT_JSON`
- Run a PEP 723 target script via:
  `uv run --script SCRIPT ...args` (do **not** insert `--` between `SCRIPT` and its args, because `uv` forwards trailing args directly).

## Verification

Run these checks after edits (CI runs the same checks on Python 3.11–3.13):

- `uv run ruff check src tests`
- `uv run pytest -v`
- `python3 -I src/formrun/capture_helper.py tests/fixtures/all_actions.py /tmp/formrun_check.json && rm /tmp/formrun_check.json`
- `python3 -I src/formrun/main_shim.py tests/fixtures/typed_script.py '{"kwargs": {"input_file": "/tmp/a.txt", "count": 0}, "types": {"input_file": "path"}}'`
- `uv build`

See `docs/architecture.md` for full architecture details.
