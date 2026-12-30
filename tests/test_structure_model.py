"""Automated tests for the Python diagram structure model."""

from __future__ import annotations

import json

from parser import (
    StructureModelTracker,
    SupportedLanguage,
    build_structure_model,
    model_to_json,
    parse_code,
)


def _model(code: str):
    res = parse_code(code, SupportedLanguage.PYTHON)
    m = build_structure_model(res)
    assert m is not None
    return m


def test_nesting_sibling_branches_and_conditions() -> None:
    code = (
        "class MyCls:\n"
        "    @dec\n"
        "    async def run(self, x):\n"
        "        if x > 0:\n"
        "            self.helper()\n"
        "        elif x == 0:\n"
        "            for i in range(3):\n"
        "                print(i)\n"
        "        else:\n"
        "            while x < 0:\n"
        "                x += 1\n"
        "    def helper(self):\n"
        "        try:\n"
        "            pass\n"
        "        except Exception:\n"
        "            pass\n"
    )
    m = _model(code)
    parsed = json.loads(model_to_json(m))
    assert parsed["is_out_of_date"] is False

    ids = [n.id for n in m.nodes]
    assert len(ids) == len(set(ids)), "All node IDs must be unique"

    # if, elif, else are siblings under method 'run'
    run_node = next(n for n in m.nodes if n.type == "method" and n.label == "run")
    if_n = next(n for n in m.nodes if n.type == "if")
    elif_n = next(n for n in m.nodes if n.type == "elif")
    else_n = next(n for n in m.nodes if n.type == "else")
    assert if_n.parent == run_node.id
    assert elif_n.parent == run_node.id
    assert else_n.parent == run_node.id
    assert "x > 0" in if_n.label

    # self.helper() links to MyCls.helper with call_id recorded
    call_edges = [e for e in m.edges if e.type == "calls"]
    assert any(e.from_id == run_node.id and "helper" in e.to_id and e.call_id for e in call_edges)

    # print is listed in external_calls with call_id
    assert any(c.name == "print" and c.call_id for c in m.external_calls)


def test_recursion_and_duplicate_names_and_shadowing() -> None:
    code = (
        "def fact(n):\n"
        "    return fact(n - 1)\n"
        "def dup():\n"
        "    return 1\n"
        "def dup():\n"
        "    return 2\n"
        "def caller(fact):\n"
        "    dup()\n"
        "    fact()\n"
    )
    m = _model(code)
    ids = [n.id for n in m.nodes]
    assert len(ids) == len(set(ids)), "Duplicate functions must have unique IDs"

    call_edges = [e for e in m.edges if e.type == "calls"]
    # Recursion fact -> fact exists
    assert any(e.from_id == "mod/fn:fact" and e.to_id == "mod/fn:fact" for e in call_edges)
    # Neither duplicate dup() nor shadowed parameter fact() gets a calls edge from caller
    assert not any(e.from_id == "mod/fn:caller" for e in call_edges)


def test_stable_ids_after_inserting_line_at_top() -> None:
    code1 = "def a():\n    return 1\nclass C:\n    pass\n"
    code2 = "# inserted comment\n\n" + code1
    m1 = _model(code1)
    m2 = _model(code2)
    ids1 = {n.id for n in m1.nodes if n.type in ("function", "class")}
    ids2 = {n.id for n in m2.nodes if n.type in ("function", "class")}
    assert ids1 == ids2


def test_tracker_keeps_last_valid_and_reset() -> None:
    tracker = StructureModelTracker()
    # No valid model yet -> empty out-of-date model
    empty_err = tracker.update(parse_code("def broken(:", SupportedLanguage.PYTHON))
    assert empty_err.is_out_of_date is True
    assert empty_err.nodes == []

    # Valid model
    ok = tracker.update(parse_code("def ok():\n    return 1\n", SupportedLanguage.PYTHON))
    assert ok.is_out_of_date is False
    assert any(n.label == "ok" for n in ok.nodes)

    # Error keeps last valid model marked out of date
    stale = tracker.update(parse_code("def broken(:", SupportedLanguage.PYTHON))
    assert stale.is_out_of_date is True
    assert any(n.label == "ok" for n in stale.nodes)

    # Reset clears last valid model
    tracker.reset()
    after_reset = tracker.update(parse_code("def broken(:", SupportedLanguage.PYTHON))
    assert after_reset.is_out_of_date is True
    assert after_reset.nodes == []


def test_calls_in_conditions_iterables_decorators_defaults() -> None:
    code = (
        "def make_default():\n"
        "    return 1\n"
        "def check():\n"
        "    return True\n"
        "def keep_going():\n"
        "    return False\n"
        "@my_dec(make_default())\n"
        "def run(x=make_default()):\n"
        "    if check():\n"
        "        for i in range(3):\n"
        "            print(i)\n"
        "    while keep_going():\n"
        "        pass\n"
    )
    m = _model(code)
    ext_names = {c.name for c in m.external_calls}
    assert "range" in ext_names
    assert "print" in ext_names

    call_edges = [(e.from_id, e.to_id) for e in m.edges if e.type == "calls"]
    # Decorator and default value calls belong to module (enclosing scope)
    assert ("mod", "mod/fn:make_default") in call_edges
    # Local function calls in if and while conditions belong to run
    assert ("mod/fn:run", "mod/fn:check") in call_edges
    assert ("mod/fn:run", "mod/fn:keep_going") in call_edges
