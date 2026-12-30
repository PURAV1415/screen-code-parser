"""Milestone 1 Probe: list open Notepad windows and print the active tab's full text."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from reader import list_notepad_windows, normalize_line_endings, read_notepad_text


def _find_first_diff(expected: str, actual: str) -> tuple[int, int] | None:
    """Return 1-based (line, column) of the first differing character, or None if equal."""
    if expected == actual:
        return None
    line = 1
    col = 1
    for a, b in zip(expected, actual):
        if a != b:
            return (line, col)
        if a == "\n":
            line += 1
            col = 1
        else:
            col += 1
    return (line, col)


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe open Windows Notepad windows.")
    parser.add_argument(
        "--index",
        type=int,
        default=0,
        help="0-based index of the Notepad window to read (default: 0).",
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="Only list open Notepad windows without reading text.",
    )
    parser.add_argument(
        "--compare",
        type=Path,
        default=None,
        help="Compare captured Notepad text against this file (normalizing line endings and BOM).",
    )
    args = parser.parse_args()

    windows = list_notepad_windows()
    if not windows:
        print("No open Notepad windows found.")
        return 1

    print(f"Found {len(windows)} Notepad window(s):")
    for idx, win in enumerate(windows):
        print(f"  [{idx}] handle={win.handle} title={win.title!r}")

    if args.list_only:
        return 0

    if args.index < 0 or args.index >= len(windows):
        print(f"Invalid index {args.index}.", file=sys.stderr)
        return 1

    target = windows[args.index]
    text = read_notepad_text(target.handle)

    if args.compare is not None:
        raw_file = args.compare.read_text(encoding="utf-8-sig")
        expected = normalize_line_endings(raw_file)
        actual = normalize_line_endings(text.lstrip("\ufeff"))
        diff = _find_first_diff(expected, actual)
        if diff is None:
            print("MATCH")
            return 0
        line, col = diff
        print(f"MISMATCH at line {line}, column {col}")
        return 1

    print(f"\n--- Active tab text ({len(text)} chars, {text.count(chr(10)) + 1} lines) ---")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
