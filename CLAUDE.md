# CLAUDE.md

Follow [AGENTS.md](./AGENTS.md) for architecture, invariants, Textual 8.x conventions, PEP 723 `uv` rules, and verification commands.

## Quick Reference

- Install / sync: `uv sync`
- Lint: `uv run ruff check src tests`
- Run tests: `uv run pytest -v`
- Build package: `uv build`
- Verify stdlib-only helpers:
  - `python3 -I src/formrun/capture_helper.py tests/fixtures/all_actions.py /tmp/formrun_check.json && rm /tmp/formrun_check.json`
  - `python3 -I src/formrun/main_shim.py tests/fixtures/typed_script.py '{"kwargs": {"input_file": "/tmp/a.txt", "count": 0}, "types": {"input_file": "path"}}'`
- Run CLI: `uv run formrun SCRIPT [--version] [--python PATH] [-y/--yes] [--no-tui] [--set KEY=VALUE] [--subcommand NAME] [--dry-run] [--save-sidecar]`

## Key Invariants

- `schema.py`: stdlib only, no Textual imports, validates flags, unique dests/subcommands, and exclusive-group references.
- `capture_helper.py` & `main_shim.py`: stdlib only; all private `argparse` access confined to `capture_helper.py`.
- `argv.py`: pure `list[str]` builder, never `shell=True`; exports public helpers used by `run.py`.
- Mask secrets (`***`) in preview and printed command; pass typed `main()` payloads via `0600` temp file; never persist secrets in history (`0700` dir / `0600` file) or drafts.
- Fail closed: confirm (or pass `allow_exec=True` / `--yes`) before executing a target for discovery, with `stdin=DEVNULL` and process-group timeout; label `--help` output with `guessed = true`.
- Check installed Textual 8.x source before using widget/event APIs (`Select.NULL`, call both `event.prevent_default()` and `event.stop()` in `on_paste` overrides).
