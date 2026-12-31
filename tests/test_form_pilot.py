"""Textual Pilot tests for formrun.form widgets, file drop, modal, subcommands, history, validation, and preview."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

from textual import events
from textual.widgets import (
    Button,
    Checkbox,
    DirectoryTree,
    Input,
    Select,
    SelectionList,
    Static,
    TextArea,
)

from formrun.argv import build_argv
from formrun.discover import discover_argparse
from formrun.form import FormApp, FormResult, PathBrowseModal, PathInput, PathMultiInput
from formrun.schema import Command, Param

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _all_widgets_command() -> Command:
    return Command(
        name="demo.py",
        params=[
            Param(dest="flag", flags=["--flag"], kind="flag", help="Enable flag"),
            Param(dest="color", flags=["--color", "--no-color"], kind="tristate", default=None, help="Color mode"),
            Param(dest="fmt", flags=["--fmt"], kind="choice", choices=["json", "yaml"], default="json", help="Format"),
            Param(dest="features", flags=["--features"], kind="multichoice", choices=["a", "b", "c"], nargs="+", help="Features"),
            Param(dest="name", flags=["--name"], kind="text", required=True, help="Display name"),
            Param(dest="retries", flags=["--retries"], kind="int", default=2, help="Retries"),
            Param(dest="ratio", flags=["--ratio"], kind="float", default=0.5, help="Ratio"),
            Param(dest="coords", flags=["--coords"], kind="float", nargs=2, help="Two floats"),
            Param(dest="verbose", flags=["-v", "--verbose"], kind="count", default=0, help="Verbosity"),
            Param(dest="api_key", flags=["--api-key"], kind="secret", help="API key"),
            Param(dest="notes", flags=["--notes"], kind="multiline", help="Multiline notes"),
            Param(dest="tags", flags=["--tag"], kind="list", repeat=True, help="Tags"),
            Param(dest="out_file", flags=["--out-file"], kind="path", help="Output file", group="Files"),
            Param(dest="extra_files", flags=["--extra-files"], kind="path", nargs="+", help="Extra files", group="Files"),
        ],
    )


def test_pilot_all_widgets_groups_help_preview_and_run(tmp_path: Path) -> None:
    cmd = _all_widgets_command()
    script = tmp_path / "demo.py"
    script.write_text("", encoding="utf-8")

    async def scenario() -> FormResult | None:
        app = FormApp(cmd, script_path=script)
        async with app.run_test(size=(100, 50)) as pilot:
            await pilot.pause()

            # Groups and help text are rendered
            group_titles = [str(w.content) for w in app.query(".group-title")]
            assert group_titles == ["Options", "Files"]
            help_texts = [str(w.content) for w in app.query(".param-help")]
            assert "API key" in help_texts
            assert "Extra files" in help_texts

            # Initially blocked because --name is required
            assert app.query_one("#run-button", Button).disabled is True
            assert "name" in str(app.query_one("#validation-errors", Static).content)

            # Pressing Ctrl+R while invalid does NOT exit
            await pilot.press("ctrl+r")
            await pilot.pause()
            assert app.return_value is None

            # Populate every widget kind
            app.query_one("#field-flag", Checkbox).value = True
            app.query_one("#field-color", Select).value = "on"
            app.query_one("#field-fmt", Select).value = "yaml"
            feats = app.query_one("#field-features", SelectionList)
            feats.select("a")
            feats.select("c")
            app.query_one("#field-name", Input).value = "Alice"
            app.query_one("#field-retries", Input).value = "5"
            app.query_one("#field-ratio", Input).value = "1.25"
            app.query_one("#field-coords", TextArea).text = "1.5\n-2.5"
            app.query_one("#field-verbose", Input).value = "3"

            secret_input = app.query_one("#field-api_key", Input)
            assert secret_input.password is True
            secret_input.value = "top-secret-value"

            notes = app.query_one("#field-notes", TextArea)
            notes.focus()
            await pilot.pause()
            app.post_message(events.Paste("line 1\nline 2\nline 3"))
            await pilot.pause()
            assert notes.text == "line 1\nline 2\nline 3"

            app.query_one("#field-tags", TextArea).text = "alpha\n-beta"
            app.query_one("#field-out_file", PathInput).value = str(tmp_path / "missing_out.txt")
            app.query_one("#field-extra_files", PathMultiInput).text = "/tmp/x\n/tmp/y"
            await pilot.pause()

            # Missing path does NOT block Run
            assert app.query_one("#run-button", Button).disabled is False
            preview_text = str(app.query_one("#command-preview", Static).content)
            assert "top-secret-value" not in preview_text
            assert "--api-key=***" in preview_text
            assert "--fmt=yaml" in preview_text
            assert "--name=Alice" in preview_text

            # Submit with Ctrl+R
            await pilot.press("ctrl+r")
            await pilot.pause()
        return app.return_value

    result = asyncio.run(scenario())
    assert result is not None
    assert result.subcommands == []
    values = result.values
    assert values["flag"] is True
    assert values["color"] == "on"
    assert values["fmt"] == "yaml"
    assert values["features"] == ["a", "c"]
    assert values["name"] == "Alice"
    assert values["retries"] == 5
    assert values["ratio"] == 1.25
    assert values["coords"] == [1.5, -2.5]
    assert values["verbose"] == 3
    assert values["api_key"] == "top-secret-value"
    assert values["notes"] == "line 1\nline 2\nline 3"
    assert values["tags"] == ["alpha", "-beta"]
    assert values["out_file"] == str(tmp_path / "missing_out.txt")
    assert values["extra_files"] == ["/tmp/x", "/tmp/y"]


def test_pilot_validation_numeric_and_exclusive_group(tmp_path: Path) -> None:
    cmd = Command(
        name="val.py",
        params=[
            Param(dest="json", flags=["--json"], kind="flag"),
            Param(dest="yaml", flags=["--yaml"], kind="flag"),
            Param(dest="num", flags=["--num"], kind="int", default=0),
            Param(dest="rate", flags=["--rate"], kind="float", default=1.0),
            Param(dest="cnt", flags=["-v"], kind="count", default=1),
            Param(dest="coords", flags=["--coords"], kind="float", nargs=2),
        ],
        exclusive=[["json", "yaml"]],
    )

    async def scenario() -> FormResult | None:
        app = FormApp(cmd, script_path=tmp_path / "val.py")
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            run_btn = app.query_one("#run-button", Button)
            assert run_btn.disabled is False

            # Invalid int, float, count (< base), multi-float, and exclusive group
            app.query_one("#field-json", Checkbox).value = True
            app.query_one("#field-yaml", Checkbox).value = True
            app.query_one("#field-num", Input).value = "not-an-int"
            app.query_one("#field-rate", Input).value = "abc"
            app.query_one("#field-cnt", Input).value = "0"
            app.query_one("#field-coords", TextArea).text = "1.0\nbad"
            await pilot.pause()

            assert run_btn.disabled is True
            err_text = str(app.query_one("#validation-errors", Static).content)
            assert "Mutually exclusive" in err_text
            assert "num" in err_text
            assert "rate" in err_text
            assert "cnt" in err_text
            assert "coords" in err_text

            # Fix all errors
            app.query_one("#field-yaml", Checkbox).value = False
            app.query_one("#field-num", Input).value = "7"
            app.query_one("#field-rate", Input).value = "2.5"
            app.query_one("#field-cnt", Input).value = "2"
            app.query_one("#field-coords", TextArea).text = "1.0\n2.0"
            await pilot.pause()

            assert run_btn.disabled is False
            await pilot.click("#run-button")
            await pilot.pause()
        return app.return_value

    result = asyncio.run(scenario())
    assert result is not None
    assert result.values == {
        "json": True,
        "yaml": False,
        "num": 7,
        "rate": 2.5,
        "cnt": 2,
        "coords": [1.0, 2.0],
    }


def test_pilot_path_drop_single_multi_and_existence(tmp_path: Path) -> None:
    f1 = tmp_path / "file one.txt"
    f2 = tmp_path / "file two.txt"
    f3 = tmp_path / "file three.txt"
    for f in (f1, f2, f3):
        f.write_text("data", encoding="utf-8")
    missing = tmp_path / "future_out.txt"

    cmd = Command(
        name="paths.py",
        params=[
            Param(dest="single", flags=["--single"], kind="path"),
            Param(dest="multi", flags=["--multi"], kind="path", nargs="+"),
        ],
    )

    async def scenario() -> None:
        app = FormApp(cmd, script_path=tmp_path / "paths.py")
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()

            single_inp = app.query_one("#field-single", PathInput)
            single_status = app.query_one("#path-field-single .path-status", Static)
            single_inp.focus()
            await pilot.pause()

            # Terminal.app escaped path replaces without double-insertion
            escaped_missing = str(missing).replace(" ", r"\ ") + " "
            app.post_message(events.Paste(escaped_missing))
            await pilot.pause()
            assert single_inp.value == str(missing)
            assert "Does not exist yet" in str(single_status.content)
            assert single_status.has_class("-missing")

            # file:// URL decodes and replaces
            url_f1 = f"file://{str(f1).replace(' ', '%20')}"
            app.post_message(events.Paste(url_f1))
            await pilot.pause()
            assert single_inp.value == str(f1)
            assert "Exists (file)" in str(single_status.content)
            assert single_status.has_class("-exists")

            # Malformed quote falls back to raw text insertion
            single_inp.value = ""
            await pilot.pause()
            app.post_message(events.Paste("'/unclosed quote"))
            await pilot.pause()
            assert single_inp.value == "'/unclosed quote"

            # Multi-value path field appends two dropped files with spaces
            multi_inp = app.query_one("#field-multi", PathMultiInput)
            multi_status = app.query_one("#path-field-multi .path-status", Static)
            multi_inp.focus()
            await pilot.pause()

            two_escaped = (
                str(f1).replace(" ", r"\ ") + " " + str(f2).replace(" ", r"\ ") + " "
            )
            app.post_message(events.Paste(two_escaped))
            await pilot.pause()
            assert multi_inp.text.splitlines() == [str(f1), str(f2)]
            assert "file" in str(multi_status.content)

            # Dropping a third file appends instead of replacing
            app.post_message(events.Paste(str(f3).replace(" ", r"\ ")))
            await pilot.pause()
            assert multi_inp.text.splitlines() == [str(f1), str(f2), str(f3)]

            # Clicking Cancel exits with None
            await pilot.press("ctrl+q")
            await pilot.pause()
        assert app.return_value is None

    asyncio.run(scenario())


def test_pilot_unfocused_paste_routing(tmp_path: Path) -> None:
    existing = tmp_path / "real file.txt"
    existing.write_text("ok", encoding="utf-8")

    single_path_cmd = Command(
        name="one.py",
        params=[
            Param(dest="note", flags=["--note"], kind="text"),
            Param(dest="flag", flags=["--flag"], kind="flag"),
            Param(dest="target", flags=["--target"], kind="path"),
        ],
    )

    async def scenario_single() -> None:
        app = FormApp(single_path_cmd, script_path=tmp_path / "one.py")
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            note = app.query_one("#field-note", Input)
            target = app.query_one("#field-target", PathInput)

            # Focus non-path Input, paste existing path -> routes to PathField
            note.focus()
            await pilot.pause()
            app.post_message(events.Paste(str(existing).replace(" ", r"\ ")))
            await pilot.pause()
            assert note.value == ""
            assert target.value == str(existing)

            # Focus Checkbox, paste quoted existing path -> still routes to PathField
            target.value = ""
            app.query_one("#field-flag", Checkbox).focus()
            await pilot.pause()
            app.post_message(events.Paste(f"'{existing}'"))
            await pilot.pause()
            assert target.value == str(existing)

            # Non-existent text stays in focused Input
            target.value = ""
            note.focus()
            await pilot.pause()
            app.post_message(events.Paste("just plain text"))
            await pilot.pause()
            assert note.value == "just plain text"
            assert target.value == ""

    asyncio.run(scenario_single())

    # Form with 2 path fields must NOT auto-route unfocused pastes
    two_path_cmd = Command(
        name="two.py",
        params=[
            Param(dest="note", flags=["--note"], kind="text"),
            Param(dest="src", flags=["--src"], kind="path"),
            Param(dest="dst", flags=["--dst"], kind="path"),
        ],
    )

    async def scenario_two() -> None:
        app = FormApp(two_path_cmd, script_path=tmp_path / "two.py")
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            note = app.query_one("#field-note", Input)
            note.focus()
            await pilot.pause()
            escaped = str(existing).replace(" ", r"\ ")
            app.post_message(events.Paste(escaped))
            await pilot.pause()
            assert note.value == escaped
            assert app.query_one("#field-src", PathInput).value == ""
            assert app.query_one("#field-dst", PathInput).value == ""

    asyncio.run(scenario_two())


def test_pilot_browse_modal_file_dir_and_escape(tmp_path: Path) -> None:
    chosen_file = tmp_path / "picked.txt"
    chosen_file.write_text("hi", encoding="utf-8")
    chosen_dir = tmp_path / "subdir"
    chosen_dir.mkdir()

    cmd = Command(
        name="browse.py",
        params=[
            Param(dest="single", flags=["--single"], kind="path", default=str(tmp_path / "init.txt")),
            Param(dest="multi", flags=["--multi"], kind="path", nargs="+"),
        ],
    )

    async def scenario() -> None:
        app = FormApp(cmd, script_path=tmp_path / "browse.py")
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()

            # Escape cancels without changing existing value
            await pilot.click("#browse-single")
            await pilot.pause()
            assert isinstance(app.screen, PathBrowseModal)
            await pilot.press("escape")
            await pilot.pause()
            assert app.query_one("#field-single", PathInput).value == str(tmp_path / "init.txt")

            # FileSelected replaces single path field
            await pilot.click("#browse-single")
            await pilot.pause()
            modal = app.screen
            assert isinstance(modal, PathBrowseModal)
            tree = modal.query_one(DirectoryTree)
            tree.post_message(DirectoryTree.FileSelected(tree.root, chosen_file))
            await pilot.pause()
            assert app.query_one("#field-single", PathInput).value == str(chosen_file)

            # DirectorySelected + Select button appends to multi path field
            await pilot.click("#browse-multi")
            await pilot.pause()
            modal = app.screen
            assert isinstance(modal, PathBrowseModal)
            tree = modal.query_one(DirectoryTree)
            tree.post_message(DirectoryTree.DirectorySelected(tree.root, chosen_dir))
            await pilot.pause()
            await pilot.click("#browse-select")
            await pilot.pause()
            assert app.query_one("#field-multi", PathMultiInput).text == str(chosen_dir)

            # FileSelected appends second entry to multi path field
            await pilot.click("#browse-multi")
            await pilot.pause()
            modal = app.screen
            assert isinstance(modal, PathBrowseModal)
            tree = modal.query_one(DirectoryTree)
            tree.post_message(DirectoryTree.FileSelected(tree.root, chosen_file))
            await pilot.pause()
            assert app.query_one("#field-multi", PathMultiInput).text.splitlines() == [
                str(chosen_dir),
                str(chosen_file),
            ]

            await pilot.press("ctrl+q")
            await pilot.pause()

    asyncio.run(scenario())


def test_pilot_subcommand_selector_nested_and_draft_preservation() -> None:
    script = FIXTURES_DIR / "subcommands.py"
    cmd = discover_argparse(script)
    assert cmd is not None

    async def scenario() -> FormResult | None:
        app = FormApp(cmd, script_path=script)
        async with app.run_test(size=(100, 50)) as pilot:
            await pilot.pause()
            # Starts on first subcommand ('build') where 'target' is required
            assert app.query_one("#run-button", Button).disabled is True
            app.query_one("#sub1-field-target", Input).value = "my-bin"
            await pilot.pause()
            assert app.query_one("#run-button", Button).disabled is False
            assert "build -- my-bin" in str(app.query_one("#command-preview", Static).content)

            # Switch to 'deploy'
            app.query_one("#subcommand-select-0", Select).value = "deploy"
            await pilot.pause()
            app.query_one("#sub1-field-region", Input).value = "eu-west-1"
            await pilot.pause()
            assert "deploy --region=eu-west-1" in str(app.query_one("#command-preview", Static).content)

            # Switch back to 'build' -> draft restored!
            app.query_one("#subcommand-select-0", Select).value = "build"
            await pilot.pause()
            assert app.query_one("#sub1-field-target", Input).value == "my-bin"

            # Switch to nested 'db' -> 'migrate'
            app.query_one("#subcommand-select-0", Select).value = "db"
            await pilot.pause()
            assert app.query_one("#subcommand-select-1", Select).value == "migrate"
            app.query_one("#sub2-field-revision", Input).value = "rev42"
            app.query_one("#sub2-field-dry_run", Checkbox).value = True
            await pilot.pause()
            assert "db migrate --revision=rev42 --dry-run" in str(
                app.query_one("#command-preview", Static).content
            )

            await pilot.press("ctrl+r")
            await pilot.pause()
        return app.return_value

    result = asyncio.run(scenario())
    assert result is not None
    assert result.subcommands == [
        ("db", {}),
        ("migrate", {"revision": "rev42", "dry_run": True}),
    ]


def test_pilot_parent_pos_subcommand_roundtrip() -> None:
    script = FIXTURES_DIR / "parent_pos_subcommands.py"
    cmd = discover_argparse(script)
    assert cmd is not None

    async def scenario() -> FormResult | None:
        app = FormApp(cmd, script_path=script)
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            app.query_one("#field-verbose", Checkbox).value = True
            app.query_one("#field-env", Input).value = "-prod"
            app.query_one("#sub1-field-force", Checkbox).value = True
            app.query_one("#sub1-field-target", Input).value = "-web"
            await pilot.pause()
            await pilot.press("ctrl+r")
            await pilot.pause()
        return app.return_value

    result = asyncio.run(scenario())
    assert result is not None
    argv = build_argv(cmd, result.values, subcommands=result.subcommands)
    proc = subprocess.run([sys.executable, str(script), *argv], capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout) == {
        "verbose": True,
        "env": "-prod",
        "command": "deploy",
        "force": True,
        "target": "-web",
    }


def test_pilot_history_prefill_excludes_secrets(tmp_path: Path) -> None:
    cmd = Command(
        name="hist.py",
        params=[
            Param(dest="user", flags=["--user"], kind="text"),
            Param(dest="api_key", flags=["--api-key"], kind="secret"),
            Param(dest="notes", flags=["--notes"], kind="multiline"),
        ],
        subcommands=[
            Command(
                name="deploy",
                params=[
                    Param(dest="region", flags=["--region"], kind="text"),
                    Param(dest="token", flags=["--token"], kind="secret"),
                ],
            )
        ],
    )

    async def scenario() -> None:
        app = FormApp(
            cmd,
            script_path=tmp_path / "hist.py",
            initial_values={"user": "alice", "api_key": "SHOULD-NOT-FILL", "notes": "saved\nnote"},
            initial_subcommands=[("deploy", {"region": "ap-south-1", "token": "NO-FILL"})],
        )
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            assert app.query_one("#field-user", Input).value == "alice"
            assert app.query_one("#field-api_key", Input).value == ""
            assert app.query_one("#field-notes", TextArea).text == "saved\nnote"
            assert app.query_one("#sub1-field-region", Input).value == "ap-south-1"
            assert app.query_one("#sub1-field-token", Input).value == ""
            await pilot.press("ctrl+q")
            await pilot.pause()

    asyncio.run(scenario())


def test_pilot_guess_banner(tmp_path: Path) -> None:
    guessed_cmd = Command(
        name="tool.sh",
        params=[Param(dest="flag", flags=["--flag"], kind="flag")],
        guessed=True,
    )
    verified_cmd = Command(
        name="tool.sh",
        params=[Param(dest="flag", flags=["--flag"], kind="flag")],
        guessed=False,
    )

    async def scenario(cmd: Command) -> tuple[bool, str]:
        app = FormApp(cmd, script_path=tmp_path / "tool.sh")
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            has_banner = bool(app.query("#guess-banner"))
            sub = app.sub_title
            await pilot.press("ctrl+q")
            await pilot.pause()
        return has_banner, sub

    has_b, sub_t = asyncio.run(scenario(guessed_cmd))
    assert has_b is True
    assert "guessed" in sub_t

    has_b2, sub_t2 = asyncio.run(scenario(verified_cmd))
    assert has_b2 is False
    assert "guessed" not in sub_t2


def test_pilot_optional_const_required_subcommand_and_required_exclusive(tmp_path: Path) -> None:
    from formrun.argv import USE_CONST

    cmd = Command(
        name="rich.py",
        params=[
            Param(
                dest="color",
                flags=["--color"],
                kind="choice",
                choices=["auto", "always", "never"],
                default="auto",
                nargs="?",
                const="always",
            ),
            Param(dest="json", flags=["--json"], kind="flag"),
            Param(dest="yaml", flags=["--yaml"], kind="flag"),
        ],
        subcommands=[Command(name="run", params=[])],
        subcommand_required=True,
        exclusive=[["json", "yaml"]],
        required_exclusive=[["json", "yaml"]],
    )

    async def scenario() -> FormResult | None:
        app = FormApp(cmd, script_path=tmp_path / "rich.py")
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            # Required subcommand disallows blank selection
            sub_sel = app.query_one("#subcommand-select-0", Select)
            assert sub_sel._allow_blank is False
            # Required exclusive group blocks Run initially
            run_btn = app.query_one("#run-button", Button)
            assert run_btn.disabled is True
            assert "One of the mutually exclusive" in str(
                app.query_one("#validation-errors", Static).content
            )

            app.query_one("#field-json", Checkbox).value = True
            app.query_one("#const-color", Checkbox).value = True
            await pilot.pause()
            assert run_btn.disabled is False
            assert app.query_one("#field-color", Select).disabled is True
            assert "--color" in str(app.query_one("#command-preview", Static).content)
            assert "--color=" not in str(app.query_one("#command-preview", Static).content)

            await pilot.press("ctrl+r")
            await pilot.pause()
        return app.return_value

    result = asyncio.run(scenario())
    assert result is not None
    assert result.values["color"] == USE_CONST
    assert result.values["json"] is True
    assert result.subcommands == [("run", {})]


