"""Textual 8.x terminal form, file-drop widgets, browse modal, subcommands, and live preview."""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.validation import Integer, Number
from textual.widget import Widget
from textual.widgets import (
    Button,
    Checkbox,
    DirectoryTree,
    Footer,
    Header,
    Input,
    Select,
    SelectionList,
    Static,
    TextArea,
    Tree,
)
from textual.widgets.selection_list import Selection

from formrun.argv import validate_values
from formrun.run import format_command_preview
from formrun.schema import Command, Param


class _UnsetType:
    pass


_UNSET = _UnsetType()


@dataclass
class FormResult:
    """Submitted form values for the root command and selected subcommand chain."""

    values: dict[str, Any]
    subcommands: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


def decode_file_url(token: str) -> str:
    """Decode a ``file://`` URL into a filesystem path; leave other strings unchanged."""
    parsed = urlparse(token)
    if parsed.scheme == "file" and parsed.netloc in ("", "localhost"):
        return unquote(parsed.path)
    return token


def parse_dropped_paths(text: str) -> list[str] | None:
    """Parse pasted/dropped terminal path text using ``shlex.split`` and ``file://`` decoding.

    Returns ``None`` if parsing fails (e.g. unmatched quotes) or yields no tokens.
    """
    try:
        tokens = shlex.split(text)
    except ValueError:
        return None
    if not tokens:
        return None
    return [decode_file_url(token) for token in tokens]


def describe_path_existence(path_str: str) -> tuple[bool, str]:
    """Return ``(exists, status_text)`` for a path string without blocking missing paths."""
    path = Path(path_str).expanduser()
    if path.is_dir():
        return True, "Exists (directory)"
    if path.exists():
        return True, "Exists (file)"
    return False, "Does not exist yet"


def _safe_id(dest: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "-", dest)


def _param_label(param: Param) -> str:
    name = " / ".join(param.flags) if param.flags else param.dest
    suffix = " *" if param.required else ""
    return f"{name}{suffix}"


def _tristate_default_label(param: Param) -> str:
    if param.default is True:
        return "Default (on)"
    if param.default is False:
        return "Default (off)"
    return "Default (unset)"


def _normalize_tristate_ui(value: Any) -> str:
    if value is True or value == "on":
        return "on"
    if value is False or value == "off":
        return "off"
    return "default"


class PathInput(Input):
    """Single-value path input that decodes terminal drag-and-drop pastes."""

    def on_paste(self, event: events.Paste) -> None:
        # Stop both default MRO handlers (Input._on_paste) and bubbling so text is inserted once.
        event.prevent_default()
        event.stop()
        paths = parse_dropped_paths(event.text)
        if paths is None:
            raw = event.text.splitlines()[0] if event.text.splitlines() else event.text
            selection = self.selection
            if selection.is_empty:
                self.insert_text_at_cursor(raw)
            else:
                self.replace(raw, *selection)
            return
        self.apply_dropped_paths(paths)

    def apply_dropped_paths(self, paths: Sequence[str]) -> None:
        if not paths:
            return
        self.value = paths[0]
        self.cursor_position = len(self.value)


class PathMultiInput(TextArea):
    """Multi-value path field (one path per line) that appends dropped paths."""

    def on_paste(self, event: events.Paste) -> None:
        # Stop both default MRO handlers (TextArea._on_paste) and bubbling so text is inserted once.
        event.prevent_default()
        event.stop()
        paths = parse_dropped_paths(event.text)
        if paths is None:
            self.insert(event.text)
            return
        self.apply_dropped_paths(paths)

    def apply_dropped_paths(self, paths: Sequence[str]) -> None:
        if not paths:
            return
        existing = [line for line in self.text.splitlines() if line != ""]
        self.text = "\n".join([*existing, *paths])
        self.move_cursor(self.document.end)


class PathBrowseModal(ModalScreen[Path | None]):
    """Modal directory browser for picking a file or directory."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    DEFAULT_CSS = """
    PathBrowseModal {
        align: center middle;
    }

    #browse-dialog {
        width: 80%;
        height: 80%;
        background: $surface;
        border: thick $primary;
        padding: 1 2;
    }

    #browse-title {
        text-style: bold;
        margin-bottom: 1;
    }

    #browse-current {
        color: $text-muted;
        margin-bottom: 1;
    }

    #browse-tree {
        height: 1fr;
        border: solid $panel;
        margin-bottom: 1;
    }

    #browse-actions {
        height: auto;
        align-horizontal: right;
    }

    #browse-actions Button {
        margin-left: 1;
    }
    """

    def __init__(self, start_dir: Path) -> None:
        super().__init__()
        self._start_dir = start_dir
        self._selected_path: Path = start_dir

    def compose(self) -> ComposeResult:
        with Vertical(id="browse-dialog"):
            yield Static("Browse Path", id="browse-title")
            yield Static(str(self._start_dir), id="browse-current")
            yield DirectoryTree(self._start_dir, id="browse-tree")
            with Horizontal(id="browse-actions"):
                yield Button("Cancel", id="browse-cancel")
                yield Button("Select", id="browse-select", variant="primary")

    @on(Tree.NodeHighlighted)
    def _on_node_highlighted(self, event: Tree.NodeHighlighted[Any]) -> None:
        path = getattr(event.node.data, "path", None)
        if isinstance(path, Path):
            self._selected_path = path
            self.query_one("#browse-current", Static).update(str(path))

    @on(DirectoryTree.FileSelected)
    def _on_file_selected(self, event: DirectoryTree.FileSelected) -> None:
        self.dismiss(event.path)

    @on(DirectoryTree.DirectorySelected)
    def _on_directory_selected(self, event: DirectoryTree.DirectorySelected) -> None:
        self._selected_path = event.path
        self.query_one("#browse-current", Static).update(str(event.path))

    @on(Button.Pressed, "#browse-select")
    def _on_select_pressed(self) -> None:
        self.dismiss(self._selected_path)

    @on(Button.Pressed, "#browse-cancel")
    def _on_cancel_pressed(self) -> None:
        self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class PathField(Vertical):
    """Composite path field with drop-aware input, browse button, and existence status."""

    DEFAULT_CSS = """
    PathField {
        height: auto;
    }

    PathField > .path-row {
        height: auto;
        width: 1fr;
    }

    PathField PathInput {
        width: 1fr;
    }

    PathField PathMultiInput {
        width: 1fr;
        height: 5;
    }

    PathField .path-browse-btn {
        min-width: 10;
        margin-left: 1;
    }

    PathField .path-status {
        height: auto;
        color: $text-muted;
        padding-left: 1;
    }

    PathField .path-status.-exists {
        color: $success;
    }

    PathField .path-status.-missing {
        color: $warning;
    }
    """

    def __init__(
        self,
        param: Param,
        *,
        id: str | None = None,
        id_prefix: str = "",
        initial_value: Any = _UNSET,
    ) -> None:
        super().__init__(id=id, classes="path-field")
        self.param = param
        self._id_prefix = id_prefix
        self._initial_value = initial_value

    def compose(self) -> ComposeResult:
        safe = _safe_id(self.param.dest)
        source = self.param.default if self._initial_value is _UNSET else self._initial_value
        with Horizontal(classes="path-row"):
            if self.param.is_multi:
                initial = (
                    "\n".join(str(x) for x in source)
                    if isinstance(source, (list, tuple))
                    else ""
                )
                yield PathMultiInput(
                    text=initial,
                    id=f"{self._id_prefix}field-{safe}",
                    classes="param-control",
                    placeholder="One path per line (drop or browse)",
                )
            else:
                initial = "" if source is None else str(source)
                yield PathInput(
                    value=initial,
                    id=f"{self._id_prefix}field-{safe}",
                    classes="param-control",
                    placeholder="Path (drop or browse)",
                )
            yield Button("Browse", id=f"{self._id_prefix}browse-{safe}", classes="path-browse-btn")
        yield Static("", classes="path-status")

    def on_mount(self) -> None:
        self.refresh_status()

    @property
    def control(self) -> PathInput | PathMultiInput:
        if self.param.is_multi:
            return self.query_one(PathMultiInput)
        return self.query_one(PathInput)

    def get_value(self) -> str | list[str]:
        if self.param.is_multi:
            return [line for line in self.control.text.splitlines() if line != ""]
        return self.control.value

    def apply_dropped_paths(self, paths: Sequence[str]) -> None:
        self.control.apply_dropped_paths(paths)
        self.refresh_status()

    def refresh_status(self) -> None:
        status_widget = self.query_one(".path-status", Static)
        status_widget.remove_class("-exists", "-missing")

        if self.param.is_multi:
            lines = [line for line in self.control.text.splitlines() if line != ""]
            if not lines:
                status_widget.update("")
                return
            rendered: list[str] = []
            all_exist = True
            for line in lines:
                exists, desc = describe_path_existence(line)
                if not exists:
                    all_exist = False
                marker = "✓" if exists else "○"
                short = "dir" if "directory" in desc else ("file" if exists else "missing")
                rendered.append(f"{marker} {line} ({short})")
            status_widget.update("\n".join(rendered))
            status_widget.add_class("-exists" if all_exist else "-missing")
            return

        value = self.control.value
        if not value:
            status_widget.update("")
            return
        exists, desc = describe_path_existence(value)
        status_widget.update(f"{'✓' if exists else '○'} {desc}")
        status_widget.add_class("-exists" if exists else "-missing")

    def _start_directory(self) -> Path:
        raw = self.get_value()
        candidate_str = raw[-1] if isinstance(raw, list) and raw else (raw if isinstance(raw, str) else "")
        if candidate_str:
            candidate = Path(candidate_str).expanduser()
            if candidate.is_dir():
                return candidate
            if candidate.parent.is_dir():
                return candidate.parent
        return Path.cwd()

    @on(Input.Changed)
    def _on_path_input_changed(self, _event: Input.Changed) -> None:
        self.refresh_status()

    @on(TextArea.Changed)
    def _on_path_area_changed(self, _event: TextArea.Changed) -> None:
        self.refresh_status()

    @on(Button.Pressed, ".path-browse-btn")
    def _on_browse_pressed(self, event: Button.Pressed) -> None:
        event.stop()

        def _handle_result(chosen: Path | None) -> None:
            if chosen is not None:
                self.apply_dropped_paths([str(chosen)])

        self.app.push_screen(PathBrowseModal(self._start_directory()), callback=_handle_result)


class FormApp(App[FormResult | None]):
    """Interactive Textual form for a discovered ``Command`` schema."""

    TITLE = "formrun"

    BINDINGS = [
        Binding("ctrl+r", "run_form", "Run", priority=True),
        Binding("ctrl+q", "cancel_form", "Quit", priority=True),
    ]

    DEFAULT_CSS = """
    #form-scroll {
        height: 1fr;
        padding: 1 2;
    }

    .param-group {
        border: round $primary;
        padding: 1 2;
        margin-bottom: 1;
        height: auto;
    }

    .group-title {
        text-style: bold;
        color: $accent;
        margin-bottom: 1;
    }

    .param-row {
        margin-bottom: 1;
        height: auto;
    }

    .param-label {
        text-style: bold;
    }

    .param-help {
        color: $text-muted;
        padding-left: 1;
    }

    .param-textarea {
        height: 5;
    }

    .param-multichoice {
        height: auto;
        max-height: 8;
    }

    .subcommand-container {
        height: auto;
    }

    #guess-banner {
        border: round $warning;
        color: $warning;
        padding: 0 2;
        margin-bottom: 1;
        height: auto;
    }

    #bottom-bar {
        dock: bottom;
        height: auto;
        border-top: solid $primary;
        background: $surface;
        padding: 1 2;
    }

    #command-preview {
        color: $text;
        background: $panel;
        padding: 0 1;
        margin-bottom: 1;
    }

    #validation-errors {
        color: $error;
        height: auto;
    }

    #action-buttons {
        height: auto;
        align-horizontal: right;
        margin-top: 1;
    }

    #action-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(
        self,
        command: Command,
        *,
        script_path: str | Path,
        python: str | Path | None = None,
        dry_run: bool = False,
        initial_values: Mapping[str, Any] | None = None,
        initial_subcommands: Sequence[tuple[str, Mapping[str, Any]]] = (),
    ) -> None:
        super().__init__()
        self.command = command
        self.script_path = Path(script_path).resolve()
        self.python = python
        self.dry_run = dry_run
        self._initial_values: dict[str, Any] = dict(initial_values or {})
        self._initial_subcommands: list[tuple[str, dict[str, Any]]] = [
            (name, dict(vals)) for name, vals in initial_subcommands
        ]

        self._root_widgets: dict[str, tuple[Param, Widget]] = {}
        self._subcommand_chain: list[Command] = []
        self._subcommand_widgets: list[dict[str, tuple[Param, Widget]]] = []
        self._subcommand_drafts: dict[tuple[str, ...], dict[str, Any]] = {}
        self._nested_draft_selection: dict[tuple[str, ...], str] = {}
        self._path_fields: list[PathField] = []
        self._subcommand_ready = False
        self._swapping_subcommand = False

        # Seed draft maps from initial subcommand history.
        path_prefix: tuple[str, ...] = ()
        for sub_name, sub_vals in self._initial_subcommands:
            if path_prefix:
                self._nested_draft_selection[path_prefix] = sub_name
            path_prefix = (*path_prefix, sub_name)
            self._subcommand_drafts[path_prefix] = dict(sub_vals)

        self.sub_title = f"{command.name} (guessed from --help)" if command.guessed else command.name

    @property
    def _field_widgets(self) -> dict[str, tuple[Param, Widget]]:
        return self._root_widgets

    def _grouped_params(self, command: Command) -> list[tuple[str, list[Param]]]:
        groups: dict[str, list[Param]] = {}
        for param in command.params:
            if param.group:
                title = param.group
            elif param.is_positional:
                title = "Positional arguments"
            else:
                title = "Options"
            groups.setdefault(title, []).append(param)
        return list(groups.items())

    def _initial_subcommand_name(self, depth: int, parent_cmd: Command) -> str | None:
        if not parent_cmd.subcommands:
            return None
        valid_names = {sub.name for sub in parent_cmd.subcommands}
        if depth < len(self._initial_subcommands):
            cand = self._initial_subcommands[depth][0]
            if cand in valid_names:
                return cand
        return parent_cmd.subcommands[0].name

    def _make_widget(
        self,
        param: Param,
        *,
        id_prefix: str = "",
        initial_override: Any = _UNSET,
    ) -> Widget:
        safe = _safe_id(param.dest)
        wid = f"{id_prefix}field-{safe}"

        # Never pre-populate secrets from history or overrides.
        if param.kind == "secret":
            return Input(
                value="",
                password=True,
                id=wid,
                classes="param-control",
                placeholder="Enter secret...",
            )

        has_override = initial_override is not _UNSET
        source = initial_override if has_override else param.default

        if param.kind == "flag":
            return Checkbox(
                _param_label(param),
                value=bool(source) if has_override else False,
                id=wid,
                classes="param-control",
            )

        if param.kind == "tristate":
            initial_tri = _normalize_tristate_ui(source) if has_override else "default"
            return Select(
                [
                    (_tristate_default_label(param), "default"),
                    ("On", "on"),
                    ("Off", "off"),
                ],
                allow_blank=False,
                value=initial_tri,
                id=wid,
                classes="param-control",
            )

        if param.kind == "choice":
            choices = param.choices or []
            selected = source if source in choices else Select.NULL
            return Select(
                [(str(choice), choice) for choice in choices],
                allow_blank=True,
                prompt="Select...",
                value=selected,
                id=wid,
                classes="param-control",
            )

        if param.kind == "multichoice":
            choices = param.choices or []
            defaults = source if isinstance(source, (list, tuple)) else ()
            selections = [
                Selection(str(choice), choice, initial_state=(choice in defaults))
                for choice in choices
            ]
            return SelectionList(*selections, id=wid, classes="param-control param-multichoice")

        if param.kind == "path":
            return PathField(
                param,
                id=f"{id_prefix}path-field-{safe}",
                id_prefix=id_prefix,
                initial_value=initial_override,
            )

        if param.kind == "multiline":
            initial = "" if source is None else str(source)
            return TextArea(
                text=initial,
                id=wid,
                classes="param-control param-textarea",
                placeholder="Multiline text",
            )

        if param.kind == "list" or param.is_multi:
            initial = (
                "\n".join(str(item) for item in source)
                if isinstance(source, (list, tuple))
                else ""
            )
            return TextArea(
                text=initial,
                id=wid,
                classes="param-control param-textarea",
                placeholder="One item per line",
            )

        if param.kind == "int":
            return Input(
                value="" if source is None else str(source),
                validators=[Integer()],
                valid_empty=not param.required,
                id=wid,
                classes="param-control",
                placeholder="Integer",
            )

        if param.kind == "float":
            return Input(
                value="" if source is None else str(source),
                validators=[Number()],
                valid_empty=not param.required,
                id=wid,
                classes="param-control",
                placeholder="Number",
            )

        if param.kind == "count":
            base = (
                param.default
                if isinstance(param.default, int) and not isinstance(param.default, bool)
                else 0
            )
            initial_count = str(base) if source is None else str(source)
            return Input(
                value=initial_count,
                validators=[Integer(minimum=base)],
                valid_empty=not param.required,
                id=wid,
                classes="param-control",
                placeholder=str(base),
            )

        return Input(
            value="" if source is None else str(source),
            id=wid,
            classes="param-control",
            placeholder="Enter value...",
        )

    def _build_group_nodes(
        self,
        command: Command,
        widget_map: dict[str, tuple[Param, Widget]],
        *,
        id_prefix: str = "",
        initial_values: Mapping[str, Any] | None = None,
    ) -> list[Widget]:
        nodes: list[Widget] = []
        values_map = initial_values or {}
        for group_title, params in self._grouped_params(command):
            group_children: list[Widget] = [Static(group_title, classes="group-title")]
            for param in params:
                override: Any = values_map[param.dest] if param.dest in values_map else _UNSET
                widget = self._make_widget(param, id_prefix=id_prefix, initial_override=override)
                widget_map[param.dest] = (param, widget)
                row_children: list[Widget] = []
                if param.kind != "flag":
                    row_children.append(Static(_param_label(param), classes="param-label"))
                row_children.append(widget)
                if param.help:
                    row_children.append(Static(param.help, classes="param-help"))
                group_children.append(Vertical(*row_children, classes="param-row"))
            nodes.append(Vertical(*group_children, classes="param-group"))
        return nodes

    def _build_subcommand_selector_group(
        self,
        depth: int,
        parent_cmd: Command,
        selected_name: str | None,
    ) -> Widget:
        select = Select(
            [(sub.name, sub.name) for sub in parent_cmd.subcommands],
            allow_blank=True,
            prompt="(no subcommand)",
            value=selected_name if selected_name is not None else Select.NULL,
            id=f"subcommand-select-{depth}",
            classes="subcommand-select",
        )
        return Vertical(
            Static("Subcommand", classes="group-title"),
            select,
            classes="param-group",
        )

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(id="form-scroll"):
            if self.command.guessed:
                yield Static(
                    "⚠ Parameters guessed from --help — review values or edit the saved .formrun.toml sidecar.",
                    id="guess-banner",
                )
            for group_node in self._build_group_nodes(
                self.command,
                self._root_widgets,
                id_prefix="",
                initial_values=self._initial_values,
            ):
                yield group_node
            if self.command.subcommands:
                initial_sub = self._initial_subcommand_name(0, self.command)
                yield self._build_subcommand_selector_group(0, self.command, initial_sub)
                yield Vertical(id="subcommand-container-0", classes="subcommand-container")
        with Vertical(id="bottom-bar"):
            yield Static("", id="command-preview")
            yield Static("", id="validation-errors")
            with Horizontal(id="action-buttons"):
                yield Button("Cancel", id="cancel-button")
                run_label = "Dry Run (Ctrl+R)" if self.dry_run else "Run (Ctrl+R)"
                yield Button(run_label, id="run-button", variant="primary")
        yield Footer()

    def _refresh_path_fields(self) -> None:
        fields: list[PathField] = []
        for _param, widget in self._root_widgets.values():
            if isinstance(widget, PathField):
                fields.append(widget)
        for widget_map in self._subcommand_widgets:
            for _param, widget in widget_map.values():
                if isinstance(widget, PathField):
                    fields.append(widget)
        self._path_fields = fields

    def _snapshot_subcommands_from(self, depth: int) -> None:
        for idx in range(depth, len(self._subcommand_chain)):
            path_key = tuple(cmd.name for cmd in self._subcommand_chain[: idx + 1])
            level_vals, _ = self._collect_level_values(self._subcommand_widgets[idx])
            # Never store secrets in in-memory draft snapshots either.
            clean_vals = {
                dest: val
                for dest, val in level_vals.items()
                if self._subcommand_widgets[idx][dest][0].kind != "secret"
            }
            self._subcommand_drafts[path_key] = clean_vals
            if idx > depth:
                parent_key = tuple(cmd.name for cmd in self._subcommand_chain[:idx])
                self._nested_draft_selection[parent_key] = self._subcommand_chain[idx].name

    async def _mount_subcommand_at(
        self,
        depth: int,
        parent_cmd: Command,
        selected_name: str | None,
        *,
        seed_from_history: bool = False,
    ) -> None:
        container = self.query_one(f"#subcommand-container-{depth}", Vertical)
        await container.remove_children()
        self._subcommand_chain = self._subcommand_chain[:depth]
        self._subcommand_widgets = self._subcommand_widgets[:depth]

        if selected_name is None:
            return

        sub_map = {sub.name: sub for sub in parent_cmd.subcommands}
        sub_cmd = sub_map.get(selected_name)
        if sub_cmd is None:
            return

        path_key = tuple(cmd.name for cmd in self._subcommand_chain) + (sub_cmd.name,)
        draft_vals = self._subcommand_drafts.get(path_key, {})
        widget_map: dict[str, tuple[Param, Widget]] = {}
        id_prefix = f"sub{depth + 1}-"

        nodes = self._build_group_nodes(
            sub_cmd,
            widget_map,
            id_prefix=id_prefix,
            initial_values=draft_vals,
        )

        next_name: str | None = None
        if sub_cmd.subcommands:
            valid_next = {sub.name for sub in sub_cmd.subcommands}
            if seed_from_history and depth + 1 < len(self._initial_subcommands):
                cand = self._initial_subcommands[depth + 1][0]
                if cand in valid_next:
                    next_name = cand
            if next_name is None and path_key in self._nested_draft_selection:
                cand = self._nested_draft_selection[path_key]
                if cand in valid_next:
                    next_name = cand
            if next_name is None:
                next_name = sub_cmd.subcommands[0].name
            nodes.append(self._build_subcommand_selector_group(depth + 1, sub_cmd, next_name))
            nodes.append(
                Vertical(id=f"subcommand-container-{depth + 1}", classes="subcommand-container")
            )

        self._subcommand_chain.append(sub_cmd)
        self._subcommand_widgets.append(widget_map)
        if nodes:
            await container.mount(*nodes)

        if sub_cmd.subcommands and next_name is not None:
            await self._mount_subcommand_at(
                depth + 1,
                sub_cmd,
                next_name,
                seed_from_history=seed_from_history,
            )

    async def on_mount(self) -> None:
        if self.command.subcommands:
            self._swapping_subcommand = True
            try:
                initial_sub = self._initial_subcommand_name(0, self.command)
                await self._mount_subcommand_at(
                    0,
                    self.command,
                    initial_sub,
                    seed_from_history=True,
                )
            finally:
                self._swapping_subcommand = False
        self._subcommand_ready = True
        self._refresh_path_fields()
        self._refresh_preview()

    async def on_event(self, event: events.Event) -> None:
        if (
            isinstance(event, events.Paste)
            and not event.is_forwarded
            and len(self.screen_stack) == 1
            and len(self._path_fields) == 1
            and not isinstance(self.focused, (PathInput, PathMultiInput))
        ):
            tokens = parse_dropped_paths(event.text)
            if tokens and all(Path(token).expanduser().exists() for token in tokens):
                self._path_fields[0].apply_dropped_paths(tokens)
                self._refresh_preview()
                return
        await super().on_event(event)

    def _collect_level_values(
        self,
        widget_map: Mapping[str, tuple[Param, Widget]],
    ) -> tuple[dict[str, Any], list[str]]:
        values: dict[str, Any] = {}
        errors: list[str] = []

        for dest, (param, widget) in widget_map.items():
            if param.kind == "flag":
                assert isinstance(widget, Checkbox)
                values[dest] = widget.value
            elif param.kind == "tristate":
                assert isinstance(widget, Select)
                values[dest] = widget.value
            elif param.kind == "choice":
                assert isinstance(widget, Select)
                values[dest] = None if widget.is_blank() else widget.value
            elif param.kind == "multichoice":
                assert isinstance(widget, SelectionList)
                values[dest] = list(widget.selected)
            elif param.kind == "path":
                assert isinstance(widget, PathField)
                values[dest] = widget.get_value()
            elif param.kind == "multiline":
                assert isinstance(widget, TextArea)
                values[dest] = widget.text
            elif param.kind == "list" or param.is_multi:
                assert isinstance(widget, TextArea)
                lines = [line for line in widget.text.splitlines() if line != ""]
                if param.kind == "int":
                    parsed_ints: list[int] = []
                    for line in lines:
                        try:
                            parsed_ints.append(int(line.strip()))
                        except ValueError:
                            errors.append(f"Invalid integer {line!r} for {dest!r}")
                    values[dest] = parsed_ints
                elif param.kind == "float":
                    parsed_floats: list[float] = []
                    for line in lines:
                        try:
                            parsed_floats.append(float(line.strip()))
                        except ValueError:
                            errors.append(f"Invalid number {line!r} for {dest!r}")
                    values[dest] = parsed_floats
                else:
                    values[dest] = lines
            elif param.kind == "int":
                assert isinstance(widget, Input)
                raw = widget.value.strip()
                if raw == "":
                    values[dest] = None
                else:
                    try:
                        values[dest] = int(raw)
                    except ValueError:
                        errors.append(f"Invalid integer {raw!r} for {dest!r}")
                        values[dest] = raw
            elif param.kind == "float":
                assert isinstance(widget, Input)
                raw = widget.value.strip()
                if raw == "":
                    values[dest] = None
                else:
                    try:
                        values[dest] = float(raw)
                    except ValueError:
                        errors.append(f"Invalid number {raw!r} for {dest!r}")
                        values[dest] = raw
            elif param.kind == "count":
                assert isinstance(widget, Input)
                raw = widget.value.strip()
                base = (
                    param.default
                    if isinstance(param.default, int) and not isinstance(param.default, bool)
                    else 0
                )
                if raw == "":
                    values[dest] = None
                else:
                    try:
                        count = int(raw)
                    except ValueError:
                        errors.append(f"Invalid count {raw!r} for {dest!r}")
                        values[dest] = raw
                    else:
                        if count < base:
                            errors.append(
                                f"Count value {count} for {dest!r} cannot be less than default {base}"
                            )
                        values[dest] = count
            else:
                assert isinstance(widget, Input)
                values[dest] = widget.value

        return values, errors

    def collect_values(self) -> tuple[dict[str, Any], list[tuple[str, dict[str, Any]]], list[str]]:
        root_values, errors = self._collect_level_values(self._root_widgets)
        subcommands: list[tuple[str, dict[str, Any]]] = []
        for sub_cmd, widget_map in zip(self._subcommand_chain, self._subcommand_widgets):
            sub_vals, sub_errs = self._collect_level_values(widget_map)
            subcommands.append((sub_cmd.name, sub_vals))
            for err in sub_errs:
                if err not in errors:
                    errors.append(err)

        for err in validate_values(self.command, root_values, subcommands=subcommands):
            if err not in errors:
                errors.append(err)

        return root_values, subcommands, errors

    def _refresh_preview(self) -> None:
        if not self.is_mounted or self._swapping_subcommand:
            return
        root_values, subcommands, errors = self.collect_values()
        preview = self.query_one("#command-preview", Static)
        error_box = self.query_one("#validation-errors", Static)
        run_button = self.query_one("#run-button", Button)

        if errors:
            error_box.update("\n".join(f"• {err}" for err in errors))
            preview.update("$ (fix validation errors to preview command)")
            run_button.disabled = True
            return

        error_box.update("")
        run_button.disabled = False
        try:
            cmd_text = format_command_preview(
                self.script_path,
                self.command,
                root_values,
                subcommands=subcommands,
                python=self.python,
            )
        except (ValueError, RuntimeError) as exc:
            error_box.update(f"• {exc}")
            preview.update("$ (unable to build command)")
            run_button.disabled = True
            return
        preview.update(f"$ {cmd_text}")

    @on(Select.Changed, ".subcommand-select")
    async def _on_subcommand_changed(self, event: Select.Changed) -> None:
        event.stop()
        if not self._subcommand_ready or self._swapping_subcommand:
            return
        widget_id = event.select.id or ""
        if not widget_id.startswith("subcommand-select-"):
            return
        depth = int(widget_id.removeprefix("subcommand-select-"))
        selected_name = None if event.select.is_blank() else str(event.value)

        current_name = (
            self._subcommand_chain[depth].name
            if depth < len(self._subcommand_chain)
            else None
        )
        if selected_name == current_name:
            return

        parent_cmd = self.command if depth == 0 else self._subcommand_chain[depth - 1]
        self._swapping_subcommand = True
        try:
            self._snapshot_subcommands_from(depth)
            await self._mount_subcommand_at(depth, parent_cmd, selected_name, seed_from_history=False)
        finally:
            self._swapping_subcommand = False
        self._refresh_path_fields()
        self._refresh_preview()

    @on(Input.Changed)
    def _on_any_input_changed(self, _event: Input.Changed) -> None:
        self._refresh_preview()

    @on(TextArea.Changed)
    def _on_any_area_changed(self, _event: TextArea.Changed) -> None:
        self._refresh_preview()

    @on(Checkbox.Changed)
    def _on_any_checkbox_changed(self, _event: Checkbox.Changed) -> None:
        self._refresh_preview()

    @on(Select.Changed)
    def _on_any_select_changed(self, _event: Select.Changed) -> None:
        self._refresh_preview()

    @on(SelectionList.SelectedChanged)
    def _on_any_selection_changed(self, _event: SelectionList.SelectedChanged) -> None:
        self._refresh_preview()

    @on(Button.Pressed, "#run-button")
    def _on_run_pressed(self) -> None:
        self.action_run_form()

    @on(Button.Pressed, "#cancel-button")
    def _on_cancel_pressed(self) -> None:
        self.action_cancel_form()

    def action_run_form(self) -> None:
        root_values, subcommands, errors = self.collect_values()
        if errors:
            self._refresh_preview()
            self.notify(errors[0], severity="error")
            return
        self.exit(FormResult(values=root_values, subcommands=subcommands))

    def action_cancel_form(self) -> None:
        self.exit(None)


def launch_form(
    command: Command,
    *,
    script_path: str | Path,
    python: str | Path | None = None,
    dry_run: bool = False,
    initial_values: Mapping[str, Any] | None = None,
    initial_subcommands: Sequence[tuple[str, Mapping[str, Any]]] = (),
) -> FormResult | None:
    """Run the interactive Textual form and return ``FormResult`` (or ``None`` if cancelled)."""
    app = FormApp(
        command,
        script_path=script_path,
        python=python,
        dry_run=dry_run,
        initial_values=initial_values,
        initial_subcommands=initial_subcommands,
    )
    return app.run()
