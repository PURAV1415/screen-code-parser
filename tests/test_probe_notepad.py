"""Automated tests for Milestone 1: Notepad UI Automation probe."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

from reader.notepad_reader import (
    list_notepad_windows,
    normalize_line_endings,
    read_notepad_text,
)


def test_normalize_line_endings_preserves_tabs_and_spaces() -> None:
    raw = "def foo():\r\n\t  return 'a'\r\n# end\r"
    assert normalize_line_endings(raw) == "def foo():\n\t  return 'a'\n# end\n"


def test_read_500_line_file_from_notepad(tmp_path: Path) -> None:
    lines = []
    for i in range(1, 501):
        if i % 3 == 0:
            lines.append(f"\tdef func_{i}(x):  # 日本語テスト αβγ {i}")
        elif i % 3 == 1:
            lines.append(f"    val_{i} = 'नमस्ते_{i}'  # spaces indent")
        else:
            lines.append(f"line_{i} = {i} * 2")
    expected_text = "\n".join(lines) + "\n"

    test_file = tmp_path / "probe_500_lines.py"
    test_file.write_text(expected_text, encoding="utf-8")

    before_handles = {w.handle for w in list_notepad_windows()}
    proc = subprocess.Popen(["notepad.exe", str(test_file)])
    try:
        target_handle = None
        deadline = time.time() + 10.0
        while time.time() < deadline:
            for w in list_notepad_windows():
                if w.handle not in before_handles or "probe_500_lines.py" in w.title:
                    target_handle = w.handle
                    break
            if target_handle is not None:
                break
            time.sleep(0.2)

        assert target_handle is not None, "Notepad window did not appear within 10 seconds."

        # Give Notepad a moment to finish loading the 500-line file into the editor control.
        time.sleep(0.8)
        actual_text = read_notepad_text(target_handle)
        assert actual_text == expected_text
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
