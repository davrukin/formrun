"""Path drop decoding helpers, PathInput/PathMultiInput, PathBrowseModal, and PathField."""

from __future__ import annotations

import re
import shlex
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DirectoryTree, Input, Static, TextArea, Tree

from formrun.schema import Param


class _UnsetType:
    pass


_UNSET = _UnsetType()


def safe_id(dest: str) -> str:
    """Convert a parameter ``dest`` name into a safe Textual widget ID segment."""
    return re.sub(r"[^a-zA-Z0-9_-]", "-", dest)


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
        safe = safe_id(self.param.dest)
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
        candidate_str = (
            raw[-1] if isinstance(raw, list) and raw else (raw if isinstance(raw, str) else "")
        )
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
