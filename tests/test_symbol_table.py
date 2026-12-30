"""Automated tests for Python symbol table and simple warnings."""

from __future__ import annotations

from parser import SupportedLanguage, build_symbol_table, parse_code


def _sym_table(code: str):
    res = parse_code(code, SupportedLanguage.PYTHON)
    st = build_symbol_table(res)
    assert st is not None
    return st


def test_c_and_java_return_none() -> None:
    assert build_symbol_table(parse_code("int x = 1;", SupportedLanguage.C)) is None
    assert build_symbol_table(parse_code("class A {}", SupportedLanguage.JAVA)) is None


def test_two_pass_forward_function_call() -> None:
    code = (
        "def caller():\n"
        "    return helper()\n"
        "def helper():\n"
        "    return 1\n"
    )
    st = _sym_table(code)
    assert not any(w.kind == "undefined" for w in st.warnings)
    helper = next(s for s in st.symbols if s.name == "helper")
    assert helper.kind == "function"
    assert helper.used_lines == [2]


def test_shadowing_and_closure_and_nonlocal_and_global() -> None:
    code = (
        "g = 1\n"
        "def outer():\n"
        "    x = 10\n"
        "    def inner():\n"
        "        nonlocal x\n"
        "        global g\n"
        "        x += 1\n"
        "        g += 1\n"
        "        return x + g\n"
        "    return inner()\n"
    )
    st = _sym_table(code)
    assert not st.warnings
    g_sym = next(s for s in st.symbols if s.name == "g" and s.scope == "module")
    assert 8 in g_sym.used_lines
    x_sym = next(s for s in st.symbols if s.name == "x" and s.scope == "outer")
    assert 7 in x_sym.used_lines and 9 in x_sym.used_lines


def test_builtins_and_dunders_and_underscores_not_flagged() -> None:
    code = (
        "print(__file__, __name__)\n"
        "for _i in range(3):\n"
        "    pass\n"
        "def fn(unused_param):\n"
        "    _ignored = 1\n"
    )
    st = _sym_table(code)
    assert not st.warnings


def test_unused_local_and_unused_import_and_undefined() -> None:
    code = (
        "import os\n"
        "def f():\n"
        "    unused_var = 5\n"
        "    return unknown_name\n"
    )
    st = _sym_table(code)
    kinds_names = {(w.kind, w.name) for w in st.warnings}
    assert ("unused_import", "os") in kinds_names
    assert ("unused_variable", "unused_var") in kinds_names
    assert ("undefined", "unknown_name") in kinds_names


def test_wildcard_import_and_syntax_error_suppress_undefined() -> None:
    wc = _sym_table("from math import *\nprint(sin(1))\n")
    assert wc.is_incomplete
    assert any(w.kind == "incomplete" for w in wc.warnings)
    assert not any(w.kind == "undefined" for w in wc.warnings)

    err = _sym_table("def broken(:\n    print(nope)\n")
    assert err.is_incomplete
    assert any(w.kind == "incomplete" for w in err.warnings)
    assert not any(w.kind == "undefined" for w in err.warnings)


def test_comprehensions_loops_attributes_and_kwargs() -> None:
    code = (
        "items = [1, 2, 3]\n"
        "doubled = [n * 2 for n in items]\n"
        "print(doubled, sep=',')\n"
        "def show(obj):\n"
        "    return obj.x\n"
    )
    st = _sym_table(code)
    assert not any(w.kind == "undefined" for w in st.warnings)
    assert not any(s.name == "sep" for s in st.symbols)
    assert not any(s.name == "x" for s in st.symbols)


def test_tuple_unpack_with_except_walrus_lambda_splat() -> None:
    code = (
        "a, b = 1, 2\n"
        "f = lambda *args, **kwargs: (args, kwargs)\n"
        "f(a, b)\n"
        "with open('x') as fh:\n"
        "    print(fh)\n"
        "try:\n"
        "    if (val := 3) > 0:\n"
        "        print(val)\n"
        "except Exception as exc:\n"
        "    print(exc)\n"
    )
    st = _sym_table(code)
    assert not any(w.kind == "undefined" for w in st.warnings)
