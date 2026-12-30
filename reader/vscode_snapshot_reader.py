"""Read-only reader for the local VS Code extension JSON snapshot."""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from parser.language_detector import SupportedLanguage
from .notepad_reader import normalize_line_endings

SNAPSHOT_DIR = Path(tempfile.gettempdir()) / "screen_code_parser"
SNAPSHOT_PATH = SNAPSHOT_DIR / "vscode_snapshot.json"

_VSCODE_LANG_MAP = {
    "python": SupportedLanguage.PYTHON,
    "c": SupportedLanguage.C,
    "java": SupportedLanguage.JAVA,
}


@dataclass(frozen=True)
class VSCodeSnapshot:
    text: str
    language_id: str
    file_name: str
    timestamp_iso: str
    is_dirty: bool = False


def map_vscode_language(language_id: str) -> Optional[SupportedLanguage]:
    """Map a VS Code languageId to SupportedLanguage, or None if unsupported."""
    return _VSCODE_LANG_MAP.get((language_id or "").strip().lower())


def format_snapshot_time_and_age(timestamp_iso: str, now: Optional[datetime] = None) -> str:
    """Convert an ISO-8601 timestamp to local time and append a human-readable age."""
    try:
        dt = datetime.fromisoformat(timestamp_iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local_dt = dt.astimezone()
        ref = now.astimezone() if now is not None else datetime.now().astimezone()
        seconds = max(0, int((ref - local_dt).total_seconds()))
        if seconds < 60:
            age = f"{seconds}s ago"
        elif seconds < 3600:
            age = f"{seconds // 60}m ago"
        elif seconds < 86400:
            age = f"{seconds // 3600}h ago"
        else:
            age = f"{seconds // 86400}d ago"
        return f"{local_dt.strftime('%Y-%m-%d %H:%M:%S')} ({age})"
    except Exception:
        return timestamp_iso or "unknown time"


def read_vscode_snapshot(path: Path = SNAPSHOT_PATH) -> VSCodeSnapshot:
    """Load and validate the VS Code JSON snapshot file."""
    if not path.exists():
        raise RuntimeError(
            f"No VS Code snapshot found at {path}. "
            "Run 'Screen Parser: Send Current File' in VS Code first."
        )
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except Exception as exc:
        raise RuntimeError(f"Could not read VS Code snapshot: {exc}") from exc

    if not isinstance(data, dict) or "text" not in data:
        raise RuntimeError("Invalid VS Code snapshot format (missing 'text' field).")

    text = data.get("text")
    if not isinstance(text, str):
        raise RuntimeError("Invalid VS Code snapshot format ('text' must be a string).")

    return VSCodeSnapshot(
        text=normalize_line_endings(text),
        language_id=str(data.get("languageId") or ""),
        file_name=str(data.get("fileName") or "Untitled"),
        timestamp_iso=str(data.get("timestamp") or ""),
        is_dirty=bool(data.get("isDirty", False)),
    )
