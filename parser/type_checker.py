"""Conservative basic type checking for Python using the Tree-sitter SyntaxNode tree.

Reports only definite mistakes. Returns WarningItem objects compatible with the
existing Warnings tab (click to highlight).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from .language_detector import SupportedLanguage
from .symbol_table import SymbolTableResult, WarningItem
from .ts_parser import ParseResult, SyntaxNode

_NON_SIZED_TYPES: Set[str] = {"int", "float", "bool", "None"}
_NON_CALLABLE_TYPES: Set[str] = {
    "int",
    "float",
    "str",
    "bool",
    "None",
    "list",
    "tuple",
    "dict",
    "set",
}
_NUMERIC_TYPES: Set[str] = {"int", "float", "bool"}
_SEQ_MUL_TYPES: Set[str] = {"str", "list", "tuple"}


@dataclass
class _FuncSig:
    name: str
    pos_only: List[str] = field(default_factory=list)
    pos_or_kw: List[str] = field(default_factory=list)
    kw_only: List[str] = field(default_factory=list)
    defaults: Set[str] = field(default_factory=set)
    has_varargs: bool = False
    has_kwargs: bool = False


class _TypeEnv:
    """Tracks inferred types for a scope where every binding must agree."""

    def __init__(self) -> None:
        self._types: Dict[str, Optional[str]] = {}
        self._poisoned: Set[str] = set()

    def bind(self, name: str, typ: Optional[str]) -> None:
        if not name:
            return
        if name in self._poisoned or typ is None:
            self._poisoned.add(name)
            self._types[name] = None
            return
        if name not in self._types:
            self._types[name] = typ
        elif self._types[name] != typ:
            self._poisoned.add(name)
            self._types[name] = None

    def poison(self, name: str) -> None:
        if name:
            self._poisoned.add(name)
            self._types[name] = None

    def get(self, name: str) -> Optional[str]:
        if name in self._poisoned:
            return None
        return self._types.get(name)


def _literal_type(node: SyntaxNode) -> Optional[str]:
    nt = node.node_type
    if nt == "integer":
        return "int"
    if nt == "float":
        return "float"
    if nt == "string":
        return "str"
    if nt in ("true", "false"):
        return "bool"
    if nt == "none":
        return "None"
    if nt == "list":
        return "list"
    if nt == "tuple":
        return "tuple"
    if nt == "dictionary":
        return "dict"
    if nt == "set":
        return "set"
    return None


def _infer_expr_type(node: SyntaxNode, env: _TypeEnv) -> Optional[str]:
    nt = node.node_type
    lit = _literal_type(node)
    if lit is not None:
        return lit
    if nt == "identifier":
        return env.get(node.text)
    if nt == "parenthesized_expression":
        for ch in node.children:
            if ch.node_type not in ("(", ")"):
                return _infer_expr_type(ch, env)
        return None
    if nt == "unary_operator" and len(node.children) >= 2:
        op = node.children[0].text
        inner = _infer_expr_type(node.children[1], env)
        if op in ("+", "-") and inner in _NUMERIC_TYPES:
            return "int" if inner in ("int", "bool") else "float"
        if op == "not":
            return "bool"
    return None


def _parse_signature(fn_node: SyntaxNode, name: str) -> _FuncSig:
    sig = _FuncSig(name=name)
    params_node = next((c for c in fn_node.children if c.node_type == "parameters"), None)
    if params_node is None:
        return sig

    mode = "pos_or_kw"  # or "kw_only"
    seen_pos_only_slash = False
    collected_before_slash: List[str] = []

    for ch in params_node.children:
        if ch.node_type in ("(", ")", ","):
            continue
        if ch.node_type == "positional_separator" or ch.text == "/":
            sig.pos_only.extend(collected_before_slash)
            collected_before_slash = []
            seen_pos_only_slash = True
            continue
        if ch.node_type == "keyword_separator" or ch.text == "*":
            if not seen_pos_only_slash and collected_before_slash:
                sig.pos_or_kw.extend(collected_before_slash)
                collected_before_slash = []
            mode = "kw_only"
            continue
        if ch.node_type == "list_splat_pattern":
            sig.has_varargs = True
            if not seen_pos_only_slash and collected_before_slash:
                sig.pos_or_kw.extend(collected_before_slash)
                collected_before_slash = []
            mode = "kw_only"
            continue
        if ch.node_type == "dictionary_splat_pattern":
            sig.has_kwargs = True
            continue

        pname: Optional[str] = None
        has_default = ch.node_type in ("default_parameter", "typed_default_parameter")
        if ch.node_type == "identifier":
            pname = ch.text
        elif ch.node_type in ("default_parameter", "typed_parameter", "typed_default_parameter"):
            for sub in ch.children:
                if sub.node_type == "identifier":
                    pname = sub.text
                    break
        if pname is None:
            continue
        if has_default:
            sig.defaults.add(pname)
        if mode == "kw_only":
            sig.kw_only.append(pname)
        else:
            collected_before_slash.append(pname)

    if collected_before_slash:
        sig.pos_or_kw.extend(collected_before_slash)

    return sig


def _check_binop(op: str, lt: str, rt: str) -> Optional[str]:
    if op in ("==", "!=", "is", "is not"):
        return None
    if op == "%" and lt == "str":
        return None
    if op == "+":
        if lt in _NUMERIC_TYPES and rt in _NUMERIC_TYPES:
            return None
        if lt == rt and lt in ("str", "list", "tuple"):
            return None
        return f"Unsupported operand types for '+': '{lt}' and '{rt}'."
    if op == "*":
        if lt in _NUMERIC_TYPES and rt in _NUMERIC_TYPES:
            return None
        if (lt in _SEQ_MUL_TYPES and rt in ("int", "bool")) or (
            rt in _SEQ_MUL_TYPES and lt in ("int", "bool")
        ):
            return None
        return f"Unsupported operand types for '*': '{lt}' and '{rt}'."
    if op in ("-", "/", "//", "%", "**"):
        if lt in _NUMERIC_TYPES and rt in _NUMERIC_TYPES:
            return None
        return f"Unsupported operand types for '{op}': '{lt}' and '{rt}'."
    return None


def _check_call_args(sig: _FuncSig, args_node: SyntaxNode, call_node: SyntaxNode) -> List[WarningItem]:
    warnings: List[WarningItem] = []
    pos_count = 0
    kw_names: List[str] = []

    for ch in args_node.children:
        if ch.node_type in ("(", ")", ","):
            continue
        if ch.node_type in ("list_splat", "dictionary_splat"):
            # Skip argument checks when *x or **x is used.
            return []
        if ch.node_type == "keyword_argument":
            knode = ch.children[0] if ch.children else None
            if knode is not None and knode.node_type == "identifier":
                kw_names.append(knode.text)
        else:
            pos_count += 1

    all_pos = sig.pos_only + sig.pos_or_kw
    max_pos = len(all_pos)
    if not sig.has_varargs and pos_count > max_pos:
        warnings.append(
            WarningItem(
                kind="type_error",
                name=sig.name,
                line=call_node.start_line,
                col=call_node.start_col,
                end_line=call_node.end_line,
                end_col=call_node.end_col,
                message=f"'{sig.name}()' takes at most {max_pos} positional argument(s), got {pos_count}.",
            )
        )

    assigned: Set[str] = set()
    for i in range(min(pos_count, max_pos)):
        assigned.add(all_pos[i])

    allowed_kw = set(sig.pos_or_kw) | set(sig.kw_only)
    for kw in kw_names:
        if kw in assigned:
            warnings.append(
                WarningItem(
                    kind="type_error",
                    name=sig.name,
                    line=call_node.start_line,
                    col=call_node.start_col,
                    end_line=call_node.end_line,
                    end_col=call_node.end_col,
                    message=f"'{sig.name}()' got multiple values for argument '{kw}'.",
                )
            )
        elif kw not in allowed_kw and not sig.has_kwargs:
            warnings.append(
                WarningItem(
                    kind="type_error",
                    name=sig.name,
                    line=call_node.start_line,
                    col=call_node.start_col,
                    end_line=call_node.end_line,
                    end_col=call_node.end_col,
                    message=f"'{sig.name}()' got an unexpected keyword argument '{kw}'.",
                )
            )
        assigned.add(kw)

    missing = [
        p for p in (all_pos + sig.kw_only) if p not in assigned and p not in sig.defaults
    ]
    if missing:
        warnings.append(
            WarningItem(
                kind="type_error",
                name=sig.name,
                line=call_node.start_line,
                col=call_node.start_col,
                end_line=call_node.end_line,
                end_col=call_node.end_col,
                message=f"'{sig.name}()' missing required argument(s): {', '.join(missing)}.",
            )
        )

    return warnings


def _collect_env_and_funcs(
    root: SyntaxNode,
) -> tuple[_TypeEnv, Dict[str, _FuncSig], Set[str], bool]:
    env = _TypeEnv()
    func_counts: Dict[str, int] = {}
    func_sigs: Dict[str, _FuncSig] = {}
    decorated_funcs: Set[str] = set()
    redefined_builtins: Set[str] = set()
    has_wildcard = False

    def walk(node: SyntaxNode, in_class: bool, is_decorated: bool) -> None:
        nonlocal has_wildcard
        nt = node.node_type

        if nt == "import_from_statement":
            for ch in node.children:
                if ch.node_type == "wildcard_import":
                    has_wildcard = True
            return

        if nt == "decorated_definition":
            for ch in node.children:
                if ch.node_type == "function_definition":
                    walk(ch, in_class=in_class, is_decorated=True)
                elif ch.node_type == "class_definition":
                    walk(ch, in_class=True, is_decorated=True)
            return

        if nt == "function_definition":
            name_node = next((c for c in node.children if c.node_type == "identifier"), None)
            if name_node is not None and not in_class:
                fname = name_node.text
                func_counts[fname] = func_counts.get(fname, 0) + 1
                if fname == "len":
                    redefined_builtins.add("len")
                if is_decorated:
                    decorated_funcs.add(fname)
                else:
                    func_sigs[fname] = _parse_signature(node, fname)
                env.poison(fname)
            return

        if nt == "class_definition":
            name_node = next((c for c in node.children if c.node_type == "identifier"), None)
            if name_node is not None:
                if name_node.text == "len":
                    redefined_builtins.add("len")
                env.poison(name_node.text)
            for ch in node.children:
                if ch.node_type == "block":
                    walk(ch, in_class=True, is_decorated=False)
            return

        if nt == "assignment" and len(node.children) >= 3:
            lhs = node.children[0]
            rhs = node.children[-1]
            if lhs.node_type == "identifier":
                if lhs.text == "len":
                    redefined_builtins.add("len")
                inferred = _infer_expr_type(rhs, env)
                env.bind(lhs.text, inferred)
            else:
                # Unpacking / attribute / subscript assignment poisons bare targets.
                for sub in lhs.children:
                    if sub.node_type == "identifier":
                        if sub.text == "len":
                            redefined_builtins.add("len")
                        env.poison(sub.text)
            return

        if nt in ("augmented_assignment", "named_expression"):
            if node.children and node.children[0].node_type == "identifier":
                if node.children[0].text == "len":
                    redefined_builtins.add("len")
                env.poison(node.children[0].text)
            return

        if nt in ("global_statement", "nonlocal_statement"):
            for ch in node.children:
                if ch.node_type == "identifier":
                    env.poison(ch.text)
            return

        if nt == "for_statement":
            for ch in node.children:
                if ch.text == "in" or ch.node_type == "in":
                    break
                if ch.node_type == "identifier":
                    env.poison(ch.text)

        for ch in node.children:
            walk(ch, in_class=in_class, is_decorated=False)

    walk(root, in_class=False, is_decorated=False)

    # Keep only non-decorated functions bound exactly once.
    unique_sigs = {
        name: sig
        for name, sig in func_sigs.items()
        if func_counts.get(name, 0) == 1 and name not in decorated_funcs
    }
    return env, unique_sigs, redefined_builtins, has_wildcard


def check_types(
    parse_result: ParseResult,
    symbol_result: Optional[SymbolTableResult] = None,
) -> List[WarningItem]:
    """Run conservative type checks on a Python ParseResult."""
    if parse_result.language != SupportedLanguage.PYTHON:
        return []

    if parse_result.has_errors:
        return [
            WarningItem(
                kind="type_check_skipped",
                name="",
                line=1,
                col=1,
                end_line=1,
                end_col=1,
                message="Type checking skipped due to syntax errors.",
            )
        ]

    env, unique_sigs, redefined_builtins, has_wildcard = _collect_env_and_funcs(
        parse_result.syntax_tree
    )
    skip_builtins_and_calls = has_wildcard or (
        symbol_result is not None and symbol_result.is_incomplete
    )
    warnings: List[WarningItem] = []

    def walk(node: SyntaxNode) -> None:
        nt = node.node_type

        if nt == "binary_operator" and len(node.children) >= 3:
            lt = _infer_expr_type(node.children[0], env)
            op = node.children[1].text
            rt = _infer_expr_type(node.children[2], env)
            if lt is not None and rt is not None:
                msg = _check_binop(op, lt, rt)
                if msg is not None:
                    warnings.append(
                        WarningItem(
                            kind="type_error",
                            name=op,
                            line=node.start_line,
                            col=node.start_col,
                            end_line=node.end_line,
                            end_col=node.end_col,
                            message=msg,
                        )
                    )

        elif nt == "call" and node.children:
            callee = node.children[0]
            args_node = next((c for c in node.children if c.node_type == "argument_list"), None)

            callee_type = _infer_expr_type(callee, env)
            if callee_type in _NON_CALLABLE_TYPES:
                warnings.append(
                    WarningItem(
                        kind="type_error",
                        name=callee.text or callee_type,
                        line=node.start_line,
                        col=node.start_col,
                        end_line=node.end_line,
                        end_col=node.end_col,
                        message=f"Type '{callee_type}' is not callable.",
                    )
                )
            elif not skip_builtins_and_calls and callee.node_type == "identifier" and args_node is not None:
                cname = callee.text
                if cname == "len" and "len" not in redefined_builtins:
                    pos_args = [
                        c for c in args_node.children if c.node_type not in ("(", ")", ",")
                    ]
                    if len(pos_args) == 1:
                        arg_t = _infer_expr_type(pos_args[0], env)
                        if arg_t in _NON_SIZED_TYPES:
                            warnings.append(
                                WarningItem(
                                    kind="type_error",
                                    name="len",
                                    line=node.start_line,
                                    col=node.start_col,
                                    end_line=node.end_line,
                                    end_col=node.end_col,
                                    message=f"Object of type '{arg_t}' has no len().",
                                )
                            )
                elif cname in unique_sigs:
                    warnings.extend(_check_call_args(unique_sigs[cname], args_node, node))

        for ch in node.children:
            walk(ch)

    walk(parse_result.syntax_tree)
    return warnings
