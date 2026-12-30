"""Milestone 2/3 CLI: read active Notepad tab and print token table + syntax tree."""

from __future__ import annotations

import argparse
import sys

from parser import (
    SupportedLanguage,
    detect_language_from_title,
    format_syntax_tree,
    parse_code,
)
from reader import list_notepad_windows, read_notepad_text


def main() -> int:
    argp = argparse.ArgumentParser(description="Parse code from an open Notepad window.")
    argp.add_argument("--index", type=int, default=0, help="0-based Notepad window index.")
    argp.add_argument(
        "--lang",
        choices=[lang.value for lang in SupportedLanguage],
        default=None,
        help="Override language if Notepad title is untitled or unknown.",
    )
    argp.add_argument(
        "--full-tree",
        action="store_true",
        help="Include unnamed punctuation/keyword nodes in the syntax tree.",
    )
    args = argp.parse_args()

    windows = list_notepad_windows()
    if not windows:
        print("No open Notepad windows found.", file=sys.stderr)
        return 1
    if args.index < 0 or args.index >= len(windows):
        print(f"Invalid window index {args.index}.", file=sys.stderr)
        return 1

    win = windows[args.index]
    lang = (
        SupportedLanguage(args.lang)
        if args.lang is not None
        else detect_language_from_title(win.title)
    )
    if lang is None:
        print(
            f"Could not detect language from title {win.title!r}. "
            "Pass --lang python (or c / java).",
            file=sys.stderr,
        )
        return 1

    text = read_notepad_text(win.handle)
    result = parse_code(text, lang)

    print(f"Window: {win.title!r} | Language: {result.language.value} | Errors: {result.has_errors}")
    print("\n=== TOKEN TABLE ===")
    for tok in result.tokens:
        print(
            f"{tok.token_type.value:<12} "
            f"{tok.start_line}:{tok.start_col}-{tok.end_line}:{tok.end_col:<6} "
            f"{tok.text!r}"
        )

    if result.syntax_errors:
        print("\n=== SYNTAX ERRORS ===")
        for err in result.syntax_errors:
            print(f"{err.kind:<8} {err.line}:{err.col:<6} expected={err.expected!r}")

    print("\n=== SYNTAX TREE ===")
    print(format_syntax_tree(result.syntax_tree, named_only=not args.full_tree))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
