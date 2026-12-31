"""Textual 8.x terminal form, subcommand selector, optional-const fields, and live preview."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.validation import Integer, Number
from textual.widget import Widget
from textual.widgets import (
    Button,
    Checkbox,
    Footer,
    Header,
    Input,
    Select,
    SelectionList,
    Static,
    TextArea,
)
from textual.widgets.selection_list import Selection

from formrun.argv import USE_CONST, validate_values
from formrun.path_widgets import (
    _UNSET,
    PathBrowseModal,
    PathField,
    PathInput,
    PathMultiInput,
    decode_file_url,
    describe_path_existence,
    parse_dropped_paths,
    safe_id,
)
from formrun.run import format_command_preview
from formrun.schema import Command, Param


@dataclass
class FormResult:
    """Submitted form values for the root command and selected subcommand chain."""

    values: dict[str, Any]
    subcommands: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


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


class OptionalConstField(Vertical):
    """Wraps a ``nargs='?'`` option with a toggle to pass the bare flag (``const``)."""

    DEFAULT_CSS = """
    OptionalConstField {
        height: auto;
    }

    OptionalConstField > .const-toggle {
        margin-bottom: 0;
    }
    """

    def __init__(
        self,
        param: Param,
        inner: Widget,
        *,
        id_prefix: str = "",
        use_const: bool = False,
    ) -> None:
        safe = safe_id(param.dest)
        super().__init__(id=f"{id_prefix}opt-const-{safe}", classes="optional-const-field")
        self.param = param
        self.inner = inner
        self._id_prefix = id_prefix
        self._initial_use_const = use_const

    def compose(self) -> ComposeResult:
        safe = safe_id(self.param.dest)
        yield Checkbox(
            f"Use bare flag (const={self.param.const!r})",
            value=self._initial_use_const,
            id=f"{self._id_prefix}const-{safe}",
            classes="const-toggle",
        )
        self.inner.disabled = self._initial_use_const
        yield self.inner

    @property
    def use_const(self) -> bool:
        return self.query_one(".const-toggle", Checkbox).value

    @on(Checkbox.Changed, ".const-toggle")
    def _on_const_toggled(self, event: Checkbox.Changed) -> None:
        self.inner.disabled = event.value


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

    def _make_base_widget(
        self,
        param: Param,
        *,
        id_prefix: str = "",
        initial_override: Any = _UNSET,
    ) -> Widget:
        safe = safe_id(param.dest)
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

    def _make_widget(
        self,
        param: Param,
        *,
        id_prefix: str = "",
        initial_override: Any = _UNSET,
    ) -> Widget:
        if (
            not param.is_positional
            and param.nargs == "?"
            and param.const is not None
            and param.kind not in ("flag", "tristate")
        ):
            use_const = initial_override == USE_CONST
            inner_override = _UNSET if use_const else initial_override
            inner = self._make_base_widget(
                param,
                id_prefix=id_prefix,
                initial_override=inner_override,
            )
            return OptionalConstField(param, inner, id_prefix=id_prefix, use_const=use_const)
        return self._make_base_widget(param, id_prefix=id_prefix, initial_override=initial_override)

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
            allow_blank=not parent_cmd.subcommand_required,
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
            yield from self._build_group_nodes(
                self.command,
                self._root_widgets,
                id_prefix="",
                initial_values=self._initial_values,
            )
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
            inner = widget.inner if isinstance(widget, OptionalConstField) else widget
            if isinstance(inner, PathField):
                fields.append(inner)
        for widget_map in self._subcommand_widgets:
            for _param, widget in widget_map.values():
                inner = widget.inner if isinstance(widget, OptionalConstField) else widget
                if isinstance(inner, PathField):
                    fields.append(inner)
        self._path_fields = fields

    def _snapshot_subcommands_from(self, depth: int) -> None:
        for idx in range(depth, len(self._subcommand_chain)):
            path_key = tuple(cmd.name for cmd in self._subcommand_chain[: idx + 1])
            level_vals, _ = self._collect_level_values(self._subcommand_widgets[idx])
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

        for dest, (param, raw_widget) in widget_map.items():
            if isinstance(raw_widget, OptionalConstField):
                if raw_widget.use_const:
                    values[dest] = USE_CONST
                    continue
                widget = raw_widget.inner
            else:
                widget = raw_widget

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
        for sub_cmd, widget_map in zip(
            self._subcommand_chain, self._subcommand_widgets, strict=True
        ):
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


__all__ = [
    "FormApp",
    "FormResult",
    "OptionalConstField",
    "PathBrowseModal",
    "PathField",
    "PathInput",
    "PathMultiInput",
    "decode_file_url",
    "describe_path_existence",
    "launch_form",
    "parse_dropped_paths",
]
