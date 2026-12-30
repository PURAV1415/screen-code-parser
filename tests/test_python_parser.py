"""Automated tests for Milestone 2: Python token table and syntax tree."""

from __future__ import annotations

from parser import (
    SupportedLanguage,
    TokenType,
    detect_language_from_title,
    format_syntax_tree,
    parse_code,
)


def test_detect_language_from_title() -> None:
    assert detect_language_from_title("main.py - Notepad") == SupportedLanguage.PYTHON
    assert detect_language_from_title("*unsaved.py - Notepad") == SupportedLanguage.PYTHON
    assert detect_language_from_title("Untitled - Notepad") is None


def test_python_normal_code() -> None:
    code = "def add(a, b):\n    return a + b\n"
    res = parse_code(code, SupportedLanguage.PYTHON)
    assert not res.has_errors
    assert res.syntax_tree.node_type == "module"
    types_and_texts = [(t.token_type, t.text) for t in res.tokens]
    assert (TokenType.KEYWORD, "def") in types_and_texts
    assert (TokenType.IDENTIFIER, "add") in types_and_texts
    assert (TokenType.OPERATOR, "+") in types_and_texts
    assert (TokenType.PUNCTUATION, ":") in types_and_texts


def test_python_incomplete_code_does_not_crash() -> None:
    code = "def broken(x, "
    res = parse_code(code, SupportedLanguage.PYTHON)
    assert res.has_errors
    assert res.syntax_errors
    assert all(not t.text.startswith("<MISSING") for t in res.tokens)
    tree_str = format_syntax_tree(res.syntax_tree)
    assert "ERROR" in tree_str or "MISSING" in tree_str


def test_python_syntax_error_marks_error() -> None:
    code = "x = 1 + * 2\n"
    res = parse_code(code, SupportedLanguage.PYTHON)
    assert res.has_errors
    tree_str = format_syntax_tree(res.syntax_tree)
    assert "ERROR" in tree_str or "MISSING" in tree_str


def test_python_empty_file() -> None:
    res = parse_code("", SupportedLanguage.PYTHON)
    assert not res.has_errors
    assert res.tokens == []
    assert res.syntax_tree.node_type == "module"
    assert res.syntax_tree.start_line == 1
    assert res.syntax_tree.start_col == 1


def test_python_tabs_and_non_english_char_columns() -> None:
    # '\t' is 1 char (col 1->2), '日本語' is 3 chars (col 2->5) even though 9 UTF-8 bytes
    code = "\t日本語 = 42\n"
    res = parse_code(code, SupportedLanguage.PYTHON)
    assert not res.has_errors
    ident = next(t for t in res.tokens if t.token_type == TokenType.IDENTIFIER)
    assert ident.text == "日本語"
    assert ident.start_line == 1
    assert ident.start_col == 2
    assert ident.end_col == 5
    num = next(t for t in res.tokens if t.token_type == TokenType.NUMBER)
    assert num.start_col == 8


def test_python_multiline_strings_and_comments() -> None:
    code = (
        "# first comment\n"
        's = """line1\n'
        'line2"""\n'
    )
    res = parse_code(code, SupportedLanguage.PYTHON)
    assert not res.has_errors
    comments = [t for t in res.tokens if t.token_type == TokenType.COMMENT]
    strings = [t for t in res.tokens if t.token_type == TokenType.STRING]
    assert len(comments) == 1
    assert comments[0].text == "# first comment"
    assert len(strings) == 1
    assert strings[0].start_line == 2
    assert strings[0].end_line == 3
