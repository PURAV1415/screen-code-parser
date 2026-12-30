"""Throwaway VS Code UI Automation probe (read-only, does not modify any app code)."""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import uiautomation as auto


@dataclass
class Candidate:
    name: str
    control_type: str
    pattern: str
    text: str
    char_count: int
    line_count: int
    score: int


def normalize_line_endings(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def list_vscode_windows() -> List[Tuple[int, str]]:
    windows: List[Tuple[int, str]] = []
    root = auto.GetRootControl()
    for child in root.GetChildren():
        try:
            title = child.Name or ""
            if child.ClassName == "Chrome_WidgetWin_1" and "Visual Studio Code" in title:
                windows.append((child.NativeWindowHandle, title))
        except Exception:
            continue
    return windows


def _read_control_text(ctrl: auto.Control) -> Tuple[str, str]:
    try:
        tp = ctrl.GetTextPattern()
        if tp is not None:
            txt = tp.DocumentRange.GetText(-1)
            if txt is not None:
                return (normalize_line_endings(txt), "TextPattern")
    except Exception:
        pass
    try:
        vp = ctrl.GetValuePattern()
        if vp is not None:
            txt = vp.Value
            if txt is not None:
                return (normalize_line_endings(txt), "ValuePattern")
    except Exception:
        pass
    return ("", "none")


def _score_candidate(name: str, control_type: str, text: str) -> int:
    lower = name.lower()
    if any(skip in lower for skip in ("terminal", "search", "chat", "command palette", "quick open")):
        return -1000 + len(text)
    bonus = 0
    if "editor" in lower or "text editor" in lower:
        bonus += 50000
    if control_type == "DocumentControl":
        bonus += 5000
    return bonus + len(text)


def _collect_candidates(window: auto.Control, window_title: str, max_depth: int = 24) -> List[Candidate]:
    results: List[Candidate] = []
    stack: List[Tuple[auto.Control, int]] = [(window, 0)]
    seen = set()

    while stack:
        ctrl, depth = stack.pop()
        if depth > max_depth:
            continue
        try:
            ctype = ctrl.ControlTypeName
            name = ctrl.Name or ""
            rid = tuple(ctrl.GetRuntimeId() or ())
        except Exception:
            continue

        if rid and rid in seen:
            continue
        if rid:
            seen.add(rid)

        is_root_doc = ctype == "DocumentControl" and name.strip() == window_title.strip()
        if ctype in ("EditControl", "DocumentControl") and not is_root_doc:
            text, pattern = _read_control_text(ctrl)
            char_count = len(text)
            line_count = text.count("\n") + 1 if text else 0
            results.append(
                Candidate(
                    name=name,
                    control_type=ctype,
                    pattern=pattern,
                    text=text,
                    char_count=char_count,
                    line_count=line_count,
                    score=_score_candidate(name, ctype, text),
                )
            )

        try:
            children = ctrl.GetChildren()
        except Exception:
            children = []
        for child in reversed(children):
            stack.append((child, depth + 1))

    return results


def _find_first_diff(expected: str, actual: str) -> Optional[Tuple[int, int]]:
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


def _find_continuous_block(expected: str, actual: str) -> Optional[Tuple[int, int]]:
    if not actual:
        return None
    idx = expected.find(actual)
    if idx == -1:
        return None
    start_line = expected[:idx].count("\n") + 1
    end_line = start_line + actual.count("\n")
    return (start_line, end_line)


def main() -> int:
    parser = argparse.ArgumentParser(description="Throwaway VS Code UI Automation probe.")
    parser.add_argument("--list-only", action="store_true", help="List VS Code windows only.")
    parser.add_argument("--index", type=int, default=0, help="0-based VS Code window index.")
    parser.add_argument("--compare", type=Path, default=None, help="File to compare captured text against.")
    parser.add_argument("--retries", type=int, default=4, help="Retries while accessibility tree builds.")
    parser.add_argument("--delay", type=float, default=0.75, help="Seconds to wait between retries.")
    args = parser.parse_args()

    windows = list_vscode_windows()
    if not windows:
        print("No open VS Code windows found.")
        return 1

    print(f"Found {len(windows)} VS Code window(s):")
    for i, (hwnd, title) in enumerate(windows):
        print(f"  [{i}] handle={hwnd} title={title!r}")

    if args.list_only:
        return 0

    if args.index < 0 or args.index >= len(windows):
        print(f"Invalid index {args.index}.", file=sys.stderr)
        return 1

    hwnd, title = windows[args.index]
    if args.compare is not None and args.compare.name.lower() not in title.lower():
        print(
            f"WARNING: --compare filename {args.compare.name!r} is not in VS Code window title {title!r}. Stopping.",
            file=sys.stderr,
        )
        return 1

    win = auto.ControlFromHandle(hwnd)
    if win is None or not win.Exists(0, 0):
        print("Selected VS Code window no longer exists.", file=sys.stderr)
        return 1

    candidates: List[Candidate] = []
    for attempt in range(1, args.retries + 1):
        candidates = _collect_candidates(win, title)
        if any(c.char_count > 0 for c in candidates):
            break
        if attempt < args.retries:
            print(f"Attempt {attempt}: no non-empty Edit/Document text yet, retrying in {args.delay}s...")
            time.sleep(args.delay)

    print(f"\nFound {len(candidates)} candidate Edit/Document control(s):")
    for i, c in enumerate(candidates):
        print(
            f"  [{i}] type={c.control_type} pattern={c.pattern} "
            f"chars={c.char_count} lines={c.line_count} name={c.name!r}"
        )
        preview = c.text.splitlines()[:10]
        if preview:
            print("      First lines:")
            for ln in preview:
                print(f"        {ln}")

    if not candidates:
        print("\nEDITOR NOT FOUND")
        return 1

    chosen = max(candidates, key=lambda c: c.score)
    print(
        f"\nChosen candidate: type={chosen.control_type} pattern={chosen.pattern} "
        f"chars={chosen.char_count} lines={chosen.line_count} name={chosen.name!r}"
    )

    if args.compare is not None:
        expected = normalize_line_endings(args.compare.read_text(encoding="utf-8-sig"))
        actual = normalize_line_endings(chosen.text.lstrip("\ufeff"))
        diff = _find_first_diff(expected, actual)
        if diff is None:
            print("MATCH")
            return 0
        line, col = diff
        print(f"MISMATCH at line {line}, column {col}")
        block = _find_continuous_block(expected, actual)
        if block is not None:
            print(f"Continuous block: YES (lines {block[0]} to {block[1]})")
        else:
            print("Continuous block: NO")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
