"""Automated tests for the conservative Python type checker."""

from __future__ import annotations

from parser import SupportedLanguage, build_symbol_table, check_types, parse_code


def _type_warnings(code: str):
    res = parse_code(code, SupportedLanguage.PYTHON)
    st = build_symbol_table(res)
    return check_types(res, st)


def test_c_and_java_return_empty() -> None:
    assert check_types(parse_code("int x = 1;", SupportedLanguage.C)) == []
    assert check_types(parse_code("class A {}", SupportedLanguage.JAVA)) == []


def test_definite_mistakes() -> None:
    code = (
        'x = "a" + 5\n'
        "y = len(10)\n"
        "n = 42\n"
        "z = n()\n"
    )
    warns = _type_warnings(code)
    msgs = [w.message for w in warns]
    assert any("'+'" in m and "'str'" in m and "'int'" in m for m in msgs)
    assert any("no len()" in m for m in msgs)
    assert any("not callable" in m for m in msgs)


def test_valid_expressions_stay_silent() -> None:
    code = (
        's = "a" * 3\n'
        "l = [1, 2] * 2\n"
        "n = 1 + 2.5\n"
        "b = True + 1\n"
        'fmt = "text %d" % 5\n'
        'eq = "a" == 5\n'
        'neq = "a" != 5\n'
    )
    assert _type_warnings(code) == []


def test_conflicting_branch_types_stay_silent() -> None:
    code = (
        "flag = True\n"
        "if flag:\n"
        "    x = 1\n"
        "else:\n"
        '    x = "hi"\n'
        "y = x + 2\n"
    )
    assert _type_warnings(code) == []


def test_function_arg_checks_pos_kw_defaults_varargs() -> None:
    code = (
        "def f(a, /, b, c=1, *, d):\n"
        "    return a\n"
        "f(1, 2, d=3)\n"           # valid
        "f(1)\n"                   # missing b, d
        "f(1, 2, d=3, extra=4)\n"  # unexpected kw
        "f(1, 2, b=9, d=3)\n"      # duplicate value for b
    )
    warns = _type_warnings(code)
    msgs = [w.message for w in warns]
    assert any("missing required" in m for m in msgs)
    assert any("unexpected keyword" in m for m in msgs)
    assert any("multiple values" in m for m in msgs)


def test_decorated_and_star_calls_and_redefined_len_stay_silent() -> None:
    code = (
        "@my_dec\n"
        "def g(a, b):\n"
        "    return a\n"
        "g(1)\n"
        "def h(a, b):\n"
        "    return a\n"
        "args = [1, 2]\n"
        "h(*args)\n"
        "def len(x):\n"
        "    return 0\n"
        "len(10)\n"
    )
    assert _type_warnings(code) == []


def test_syntax_errors_skip_type_checking() -> None:
    warns = _type_warnings('x = "a" + 5\ndef broken(:\n')
    assert len(warns) == 1
    assert warns[0].kind == "type_check_skipped"


def test_wildcard_import_skips_builtins_and_call_checks() -> None:
    code = (
        "from math import *\n"
        "def f(a, b):\n"
        "    return a\n"
        "f(1)\n"
        "len(10)\n"
    )
    assert _type_warnings(code) == []
