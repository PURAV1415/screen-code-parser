"""Automated tests for the local VS Code JSON snapshot reader."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from parser import SupportedLanguage
from reader import (
    format_snapshot_time_and_age,
    map_vscode_language,
    read_vscode_snapshot,
)


def test_map_vscode_language() -> None:
    assert map_vscode_language("python") == SupportedLanguage.PYTHON
    assert map_vscode_language("c") == SupportedLanguage.C
    assert map_vscode_language("java") == SupportedLanguage.JAVA
    assert map_vscode_language("plaintext") is None
    assert map_vscode_language("javascript") is None


def test_read_500_line_unsaved_snapshot_exact_match(tmp_path: Path) -> None:
    lines = [
        f"\tline_{i:03d} = '{i}'  # 日本語 αβγ unsaved" if i % 2 == 0 else f"    x_{i:03d} = {i}"
        for i in range(1, 501)
    ]
    expected = "\n".join(lines) + "\n"
    # Simulate Windows CRLF inside the JSON payload
    payload = {
        "fileName": "Untitled-1",
        "languageId": "python",
        "isDirty": True,
        "timestamp": "2026-12-30T08:00:00Z",
        "text": expected.replace("\n", "\r\n"),
    }
    snap_path = tmp_path / "vscode_snapshot.json"
    snap_path.write_text(json.dumps(payload), encoding="utf-8")

    snap = read_vscode_snapshot(snap_path)
    assert snap.text == expected
    assert snap.language_id == "python"
    assert snap.file_name == "Untitled-1"
    assert snap.is_dirty is True


def test_missing_or_corrupt_snapshot_raises(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.json"
    with pytest.raises(RuntimeError, match="No VS Code snapshot found"):
        read_vscode_snapshot(missing)

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Could not read VS Code snapshot"):
        read_vscode_snapshot(corrupt)


def test_format_snapshot_time_and_age() -> None:
    now = datetime(2026, 12, 30, 12, 0, 30, tzinfo=timezone.utc)
    ts = (now - timedelta(seconds=15)).isoformat()
    formatted = format_snapshot_time_and_age(ts, now=now)
    assert "15s ago" in formatted

    ts_min = (now - timedelta(minutes=5)).isoformat()
    assert "5m ago" in format_snapshot_time_and_age(ts_min, now=now)
