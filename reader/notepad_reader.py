"""Read-only Windows Notepad text reader using Windows UI Automation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

import uiautomation as auto


@dataclass(frozen=True)
class NotepadWindow:
    """Represents an open Windows Notepad top-level window."""

    handle: int
    title: str


def normalize_line_endings(text: str) -> str:
    """Normalize CRLF and CR line endings to LF while preserving tabs and spaces."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def list_notepad_windows() -> List[NotepadWindow]:
    """Return all open top-level Windows Notepad windows."""
    windows: List[NotepadWindow] = []
    root = auto.GetRootControl()
    for child in root.GetChildren():
        try:
            if child.ClassName == "Notepad":
                windows.append(
                    NotepadWindow(
                        handle=child.NativeWindowHandle,
                        title=child.Name or "",
                    )
                )
        except Exception:
            continue
    return windows


def _find_editor_control(window: auto.WindowControl) -> Optional[auto.Control]:
    """Find the active tab's text editor control inside a Notepad window."""
    # Windows 11 Notepad uses RichEditD2DPT (DocumentControl); classic Notepad uses Edit.
    doc = window.DocumentControl(searchDepth=8)
    if doc.Exists(0, 0):
        return doc

    edit = window.EditControl(searchDepth=8)
    if edit.Exists(0, 0):
        return edit

    return None


def read_notepad_text(handle: int) -> str:
    """Read the full text of the active tab in the given Notepad window (read-only).

    Raises:
        RuntimeError: If the window or its editor control cannot be found, or if
            UI Automation cannot extract the full text.
    """
    window = auto.ControlFromHandle(handle)
    if window is None or not window.Exists(0, 0):
        raise RuntimeError(f"Notepad window with handle {handle} no longer exists.")

    editor = _find_editor_control(window)
    if editor is None:
        raise RuntimeError(
            f"Could not locate the active editor control in Notepad window '{window.Name}'."
        )

    # Prefer TextPattern because it reads the entire document including off-screen lines.
    try:
        text_pattern = editor.GetTextPattern()
        if text_pattern is not None:
            raw_text = text_pattern.DocumentRange.GetText(-1)
            if raw_text is not None:
                return normalize_line_endings(raw_text)
    except Exception as exc:
        raise RuntimeError(f"UI Automation TextPattern failed: {exc}") from exc

    # Fallback to ValuePattern if TextPattern is unavailable.
    try:
        value_pattern = editor.GetValuePattern()
        if value_pattern is not None:
            raw_text = value_pattern.Value
            if raw_text is not None:
                return normalize_line_endings(raw_text)
    except Exception as exc:
        raise RuntimeError(f"UI Automation ValuePattern failed: {exc}") from exc

    raise RuntimeError(
        "UI Automation could not return text (neither TextPattern nor ValuePattern succeeded)."
    )
