# CLAUDE.md

Follow [AGENTS.md](./AGENTS.md) for architecture, invariants, Textual 8.x conventions, PEP 723 `uv` rules, and milestone workflow.

## Quick Reference

- Install / sync: `uv sync`
- Run tests: `uv run pytest -v`
- Verify stdlib-only capture helper:
  `python3 -I src/formrun/capture_helper.py tests/fixtures/all_actions.py /tmp/formrun_check.json && rm /tmp/formrun_check.json`
- Run CLI: `uv run formrun SCRIPT [--python PATH] [--dry-run] [--save-sidecar]`

## Key Invariants

- `schema.py`: stdlib only, no Textual imports.
- `capture_helper.py` & `main_shim.py`: stdlib only; all private `argparse` access confined to `capture_helper.py`.
- `argv.py`: pure `list[str]` builder, never `shell=True`.
- Mask secrets (`***`) in preview and printed command; never persist secrets in history/drafts.
- Always confirm and enforce a timeout before executing a target for `argparse` capture or `--help` parsing; label `--help` output with `guessed = true`.
- Check installed Textual 8.x source before using widget/event APIs (`Select.NULL`, call both `event.prevent_default()` and `event.stop()` in `on_paste` overrides).
