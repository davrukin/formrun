# AGENTS.md

Instructions for AI coding assistants working in `formrun`.

## Overview

`formrun SCRIPT` discovers a Python script's CLI parameters, displays an interactive Textual TUI form, validates inputs, exits the TUI, prints the masked command (`shlex.join`), and runs the script in the real terminal without modifying the target script.

## Architecture Pipeline

```text
discover -> Command schema -> form -> argument builder -> runner
```

| Module | Responsibility |
| --- | --- |
| `src/formrun/schema.py` | Pure dataclasses (`Param`, `Command` with `invocation`), dict & TOML serialization/validation. **No Textual imports.** |
| `src/formrun/capture_helper.py` | Runs in a subprocess under the target script's interpreter and dumps an `argparse` parser as JSON. **Standard library only.** |
| `src/formrun/main_shim.py` | Imports a target script without triggering `__main__` and calls `main(**values)`. **Standard library only.** |
| `src/formrun/discover/sidecar.py` | TOML sidecar (`SCRIPT.formrun.toml`) discovery and atomic writer (`tomllib` / `tomli-w`). |
| `src/formrun/discover/argparse_capture.py` | AST guard (`imports_argparse`) and subprocess wrapper (`discover_argparse`) with timeout. |
| `src/formrun/discover/typed_main.py` | Pure-AST discovery for scripts with a representable typed `def main(...)`. Never executes target. |
| `src/formrun/discover/help_parser.py` | Runs `--help` (`stdin=DEVNULL`, timeout) for arbitrary executables and saves a guessed sidecar. |
| `src/formrun/history.py` | Persists last-used non-secret values under `~/.local/state/formrun/<sha256>.json` (`0o600`). |
| `src/formrun/form.py` | Textual 8.x `FormApp`, `FormResult`, subcommand selector with drafts, guess warning banner, `PathInput`, `PathMultiInput`, `PathField`, `PathBrowseModal`, live preview, validation, and unfocused paste routing. |
| `src/formrun/argv.py` | Pure `validate_values()` and `build_argv()` (supports `mask_secrets=True`). **No `shell=True`, never builds a shell string.** |
| `src/formrun/run.py` | Interpreter, PEP 723 `uv`, and generic-executable resolution; CLI & typed `main()` preview formatting; `subprocess.run(real_cmd)` outside the TUI. |
| `src/formrun/cli.py` | CLI entrypoint (`formrun SCRIPT [--python PATH] [--dry-run] [--save-sidecar]`) with discovery pipeline, `PATH` lookup, and history. |

## Strict Invariants

1. `src/formrun/schema.py` must use only the Python standard library (never import `textual`).
2. `src/formrun/capture_helper.py` and `src/formrun/main_shim.py` must use only the Python standard library and never import `formrun`. Keep all access to private `argparse` APIs (`_actions`, `_action_groups`, `_mutually_exclusive_groups`, `_positionals`, `_optionals`, `_HelpAction`, `_VersionAction`, `_SubParsersAction`, `_Store*Action`, `_CountAction`, `_AppendAction`) inside `capture_helper.py`.
3. `_CapturedParser` in `capture_helper.py` must inherit from `BaseException` (not `Exception`) so user `except Exception:` blocks cannot swallow it.
4. `src/formrun/argv.py` must return `list[str]` and never construct shell strings or invoke `shell=True`.
5. Never persist secrets (in `history.py`, drafts, or sidecars). Always mask secret values (`***`) in UI previews and printed commands, while keeping in mind (and documenting) that secrets passed as CLI arguments are still visible in the OS process list.
6. Never execute a target for discovery (`argparse` capture or `--help` parsing) without confirming with the user first and applying a timeout; `argparse` capture additionally requires `imports_argparse()` to return `True`. Always label `--help` output as a guess (`guessed = true`).

## Textual 8.x Guidelines

- Always verify Textual APIs against the installed version in `.venv` instead of relying on memory (current project targets `textual>=8.0`, tested on `8.2.8`).
- Use `Select.NULL` (and `select.is_blank()`) — `Select.BLANK` is not the blank sentinel in Textual 8.x.
- In `Input`/`TextArea` subclasses overriding `on_paste(self, event: events.Paste)`, call **both** `event.prevent_default()` and `event.stop()` so Textual's MRO walk does not also execute the default `_on_paste` handler and double-insert text.
- To intercept unfocused file drops before a non-path widget consumes them, override `App.on_event` checking `isinstance(event, events.Paste) and not event.is_forwarded`.

## `uv` and PEP 723 Scripts

- Run `capture_helper.py` inside a PEP 723 script's environment via:
  `uv run --no-project --isolated --with-requirements SCRIPT python capture_helper.py SCRIPT OUT_JSON`
- Run a PEP 723 target script via:
  `uv run --script SCRIPT ...args` (do **not** insert `--` between `SCRIPT` and its args, because `uv` forwards trailing args directly).

## Workflow & Verification

- Build one milestone at a time. Stop after each milestone, report test results, and wait for approval before adding features from later milestones.
- Run these checks after edits:
  - `uv run pytest -v`
  - `python3 -I src/formrun/capture_helper.py tests/fixtures/all_actions.py /tmp/formrun_check.json && rm /tmp/formrun_check.json`
- See `docs/architecture.md` for full design details and milestone roadmap.
