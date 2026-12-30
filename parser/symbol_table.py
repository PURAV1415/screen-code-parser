"""Two-pass Python symbol table and simple warnings using the Tree-sitter SyntaxNode tree."""

from __future__ import annotations

import builtins
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from .language_detector import SupportedLanguage
from .ts_parser import ParseResult, SyntaxNode

_BUILTINS: Set[str] = set(dir(builtins))
_MODULE_DUNDERS: Set[str] = {
    "__name__",
    "__file__",
    "__doc__",
    "__package__",
    "__spec__",
    "__loader__",
    "__cached__",
    "__builtins__",
    "__annotations__",
    "__dict__",
    "__path__",
    "__all__",
}


@dataclass
class Symbol:
    name: str
    kind: str  # "variable" | "function" | "class" | "parameter" | "import"
    scope: str
    def_line: int
    def_col: int
    end_line: int
    end_col: int
    used_lines: List[int] = field(default_factory=list)

    def record_use(self, line: int) -> None:
        if line not in self.used_lines:
            self.used_lines.append(line)
            self.used_lines.sort()


@dataclass(frozen=True)
class WarningItem:
    kind: str  # "undefined" | "unused_variable" | "unused_import" | "incomplete"
    name: str
    line: int
    col: int
    end_line: int
    end_col: int
    message: str


@dataclass(frozen=True)
class SymbolTableResult:
    symbols: List[Symbol]
    warnings: List[WarningItem]
    is_incomplete: bool


class _Scope:
    def __init__(self, name: str, kind: str, parent: Optional["_Scope"] = None) -> None:
        self.name = name
        self.kind = kind  # "module" | "function" | "class" | "comprehension" | "lambda"
        self.parent = parent
        self.defs: Dict[str, Symbol] = {}
        self.globals: Set[str] = set()
        self.nonlocals: Set[str] = set()

    def define(self, sym: Symbol) -> None:
        # Keep the first definition location in the same scope if already defined.
        if sym.name not in self.defs:
            self.defs[sym.name] = sym

    def get_module_scope(self) -> "_Scope":
        cur = self
        while cur.parent is not None:
            cur = cur.parent
        return cur

    def resolve(self, name: str) -> Optional[Symbol]:
        if name in self.globals:
            return self.get_module_scope().defs.get(name)
        if name in self.nonlocals:
            cur = self.parent
            while cur is not None:
                if cur.kind not in ("class", "module") and name in cur.defs:
                    return cur.defs[name]
                cur = cur.parent
            return None
        if name in self.defs:
            return self.defs[name]
        cur = self.parent
        while cur is not None:
            # Python LEGB: enclosing class bodies are skipped for inner functions/lambdas/comps.
            if cur.kind == "class" and self.kind != "class":
                cur = cur.parent
                continue
            if name in cur.defs:
                return cur.defs[name]
            cur = cur.parent
        return None


def _extract_target_identifiers(node: SyntaxNode) -> List[SyntaxNode]:
    """Extract identifier target nodes from assignment/for/with/except/unpacking targets."""
    if node.node_type == "identifier":
        return [node]
    if node.node_type in (
        "pattern_list",
        "tuple_pattern",
        "list_pattern",
        "tuple",
        "list",
        "parenthesized_expression",
        "list_splat_pattern",
        "as_pattern_target",
        "case_pattern",
        "capture_pattern",
        "union_pattern",
        "sequence_pattern",
        "mapping_pattern",
        "value_pattern",
        "splat_pattern",
    ):
        result: List[SyntaxNode] = []
        for ch in node.children:
            result.extend(_extract_target_identifiers(ch))
        return result
    if node.node_type == "as_pattern":
        for ch in node.children:
            if ch.node_type == "as_pattern_target":
                return _extract_target_identifiers(ch)
        return []
    if node.node_type == "keyword_pattern":
        return []
    if node.node_type in ("attribute", "subscript"):
        return []
    return []


def _extract_param_identifiers(params_node: SyntaxNode) -> List[SyntaxNode]:
    result: List[SyntaxNode] = []
    for ch in params_node.children:
        if ch.node_type == "identifier":
            result.append(ch)
        elif ch.node_type in ("default_parameter", "typed_parameter", "typed_default_parameter"):
            for sub in ch.children:
                if sub.node_type == "identifier":
                    result.append(sub)
                    break
        elif ch.node_type in ("list_splat_pattern", "dictionary_splat_pattern"):
            for sub in ch.children:
                if sub.node_type == "identifier":
                    result.append(sub)
                    break
        elif ch.node_type == "lambda_parameters":
            result.extend(_extract_param_identifiers(ch))
    return result


class _Builder:
    def __init__(self, has_parse_errors: bool) -> None:
        self.has_parse_errors = has_parse_errors
        self.has_wildcard_import = False
        self.module_scope = _Scope("module", "module", None)
        self.all_symbols: List[Symbol] = []
        self.node_scopes: Dict[int, _Scope] = {}
        self.undefined_uses: List[SyntaxNode] = []

    def _add_symbol(self, scope: _Scope, node: SyntaxNode, kind: str) -> None:
        name = node.text
        if not name:
            return
        if name in scope.globals:
            target = self.module_scope
        elif name in scope.nonlocals:
            return
        else:
            target = scope
        if name not in target.defs:
            sym = Symbol(
                name=name,
                kind=kind,
                scope=target.name,
                def_line=node.start_line,
                def_col=node.start_col,
                end_line=node.end_line,
                end_col=node.end_col,
            )
            target.define(sym)
            self.all_symbols.append(sym)

    def _collect_defs(self, node: SyntaxNode, scope: _Scope) -> None:
        nt = node.node_type

        if nt == "global_statement":
            for ch in node.children:
                if ch.node_type == "identifier":
                    scope.globals.add(ch.text)
            return

        if nt == "nonlocal_statement":
            for ch in node.children:
                if ch.node_type == "identifier":
                    scope.nonlocals.add(ch.text)
            return

        if nt == "import_statement":
            for ch in node.children:
                if ch.node_type == "aliased_import":
                    alias = _find_alias_or_last_id(ch)
                    if alias is not None:
                        self._add_symbol(scope, alias, "import")
                elif ch.node_type == "dotted_name":
                    first_id = _find_first_id(ch)
                    if first_id is not None:
                        self._add_symbol(scope, first_id, "import")
            return

        if nt == "import_from_statement":
            for ch in node.children:
                if ch.node_type == "wildcard_import":
                    self.has_wildcard_import = True
                elif ch.node_type == "aliased_import":
                    alias = _find_alias_or_last_id(ch)
                    if alias is not None:
                        self._add_symbol(scope, alias, "import")
                elif ch.node_type == "dotted_name":
                    # Skip the module name before 'import'
                    pass
            # Collect imported names after the 'import' keyword
            seen_import = False
            for ch in node.children:
                if ch.node_type == "import" or ch.text == "import":
                    seen_import = True
                    continue
                if not seen_import:
                    continue
                if ch.node_type == "wildcard_import":
                    self.has_wildcard_import = True
                elif ch.node_type == "aliased_import":
                    alias = _find_alias_or_last_id(ch)
                    if alias is not None:
                        self._add_symbol(scope, alias, "import")
                elif ch.node_type == "dotted_name":
                    first_id = _find_first_id(ch)
                    if first_id is not None:
                        self._add_symbol(scope, first_id, "import")
            return

        if nt == "decorated_definition":
            for ch in node.children:
                if ch.node_type in ("function_definition", "class_definition"):
                    self._collect_defs(ch, scope)
            return

        if nt == "function_definition":
            name_node = _first_child_of_type(node, "identifier")
            if name_node is not None:
                self._add_symbol(scope, name_node, "function")
            fn_name = name_node.text if name_node is not None else "<lambda>"
            fn_scope = _Scope(fn_name, "function", scope)
            self.node_scopes[id(node)] = fn_scope
            for ch in node.children:
                if ch.node_type == "parameters":
                    for p in _extract_param_identifiers(ch):
                        self._add_symbol(fn_scope, p, "parameter")
                elif ch.node_type == "block":
                    self._collect_defs(ch, fn_scope)
            return

        if nt == "class_definition":
            name_node = _first_child_of_type(node, "identifier")
            if name_node is not None:
                self._add_symbol(scope, name_node, "class")
            cls_name = name_node.text if name_node is not None else "<class>"
            cls_scope = _Scope(cls_name, "class", scope)
            self.node_scopes[id(node)] = cls_scope
            for ch in node.children:
                if ch.node_type == "block":
                    self._collect_defs(ch, cls_scope)
            return

        if nt == "lambda":
            lam_scope = _Scope("<lambda>", "lambda", scope)
            self.node_scopes[id(node)] = lam_scope
            for ch in node.children:
                if ch.node_type == "lambda_parameters":
                    for p in _extract_param_identifiers(ch):
                        self._add_symbol(lam_scope, p, "parameter")
                elif ch.node_type != "lambda":
                    self._collect_defs(ch, lam_scope)
            return

        if nt in (
            "list_comprehension",
            "set_comprehension",
            "dictionary_comprehension",
            "generator_expression",
        ):
            comp_scope = _Scope("<comprehension>", "comprehension", scope)
            self.node_scopes[id(node)] = comp_scope
            for ch in node.children:
                if ch.node_type == "for_in_clause":
                    # Collect targets before 'in'
                    for sub in ch.children:
                        if sub.text == "in" or sub.node_type == "in":
                            break
                        for ident in _extract_target_identifiers(sub):
                            self._add_symbol(comp_scope, ident, "variable")
                else:
                    self._collect_defs(ch, comp_scope)
            return

        if nt == "assignment":
            lhs = node.children[0] if node.children else None
            if lhs is not None:
                for ident in _extract_target_identifiers(lhs):
                    self._add_symbol(scope, ident, "variable")
            for ch in node.children[1:]:
                self._collect_defs(ch, scope)
            return

        if nt == "augmented_assignment":
            lhs = node.children[0] if node.children else None
            if lhs is not None:
                for ident in _extract_target_identifiers(lhs):
                    self._add_symbol(scope, ident, "variable")
            for ch in node.children[1:]:
                self._collect_defs(ch, scope)
            return

        if nt == "named_expression":
            if node.children:
                for ident in _extract_target_identifiers(node.children[0]):
                    self._add_symbol(scope, ident, "variable")
                for ch in node.children[1:]:
                    self._collect_defs(ch, scope)
            return

        if nt == "for_statement":
            seen_in = False
            for ch in node.children:
                if ch.text == "in" or ch.node_type == "in":
                    seen_in = True
                    continue
                if not seen_in and ch.node_type != "for":
                    for ident in _extract_target_identifiers(ch):
                        self._add_symbol(scope, ident, "variable")
                elif seen_in:
                    self._collect_defs(ch, scope)
            return

        if nt == "with_item":
            for ch in node.children:
                if ch.node_type == "as_pattern":
                    for ident in _extract_target_identifiers(ch):
                        self._add_symbol(scope, ident, "variable")
                else:
                    self._collect_defs(ch, scope)
            return

        if nt == "except_clause":
            seen_as = False
            for ch in node.children:
                if ch.node_type == "as_pattern":
                    for ident in _extract_target_identifiers(ch):
                        self._add_symbol(scope, ident, "variable")
                elif ch.text == "as" or ch.node_type == "as":
                    seen_as = True
                elif seen_as and ch.node_type == "identifier":
                    self._add_symbol(scope, ch, "variable")
                    seen_as = False
                elif ch.node_type == "block":
                    self._collect_defs(ch, scope)
            return

        if nt == "case_clause":
            for ch in node.children:
                if ch.node_type == "case_pattern":
                    for ident in _extract_target_identifiers(ch):
                        self._add_symbol(scope, ident, "variable")
                else:
                    self._collect_defs(ch, scope)
            return

        for ch in node.children:
            self._collect_defs(ch, scope)

    def _resolve_identifier(self, node: SyntaxNode, scope: _Scope) -> None:
        name = node.text
        if not name:
            return
        sym = scope.resolve(name)
        if sym is not None:
            sym.record_use(node.start_line)
            return
        if name in _BUILTINS or (scope.kind == "module" and name in _MODULE_DUNDERS) or name in _MODULE_DUNDERS:
            return
        self.undefined_uses.append(node)

    def _resolve_uses(self, node: SyntaxNode, scope: _Scope) -> None:
        nt = node.node_type

        if nt in ("global_statement", "nonlocal_statement", "import_statement", "import_from_statement"):
            return

        if nt == "identifier":
            self._resolve_identifier(node, scope)
            return

        if nt == "attribute":
            # Only resolve the object part (e.g., obj in obj.x), never the attribute name.
            if node.children:
                self._resolve_uses(node.children[0], scope)
            return

        if nt == "keyword_argument":
            # Skip keyword name (before '='), resolve value only.
            seen_eq = False
            for ch in node.children:
                if ch.text == "=" or ch.node_type == "=":
                    seen_eq = True
                    continue
                if seen_eq:
                    self._resolve_uses(ch, scope)
            return

        if nt == "decorated_definition":
            for ch in node.children:
                self._resolve_uses(ch, scope)
            return

        if nt == "function_definition":
            fn_scope = self.node_scopes.get(id(node), scope)
            for ch in node.children:
                if ch.node_type == "parameters":
                    self._resolve_param_annotations_and_defaults(ch, scope)
                elif ch.node_type == "type":
                    # Return type annotation belongs to enclosing scope.
                    self._resolve_uses(ch, scope)
                elif ch.node_type == "block":
                    self._resolve_uses(ch, fn_scope)
            return

        if nt == "class_definition":
            cls_scope = self.node_scopes.get(id(node), scope)
            for ch in node.children:
                if ch.node_type == "argument_list":
                    self._resolve_uses(ch, scope)
                elif ch.node_type == "block":
                    self._resolve_uses(ch, cls_scope)
            return

        if nt == "lambda":
            lam_scope = self.node_scopes.get(id(node), scope)
            for ch in node.children:
                if ch.node_type == "lambda_parameters":
                    self._resolve_param_annotations_and_defaults(ch, scope)
                elif ch.node_type != "lambda" and ch.text != ":":
                    self._resolve_uses(ch, lam_scope)
            return

        if nt in (
            "list_comprehension",
            "set_comprehension",
            "dictionary_comprehension",
            "generator_expression",
        ):
            comp_scope = self.node_scopes.get(id(node), scope)
            first_for_seen = False
            for ch in node.children:
                if ch.node_type == "for_in_clause":
                    seen_in = False
                    for sub in ch.children:
                        if sub.text == "in" or sub.node_type == "in":
                            seen_in = True
                            continue
                        if seen_in:
                            target_scope = scope if not first_for_seen else comp_scope
                            self._resolve_uses(sub, target_scope)
                    first_for_seen = True
                else:
                    self._resolve_uses(ch, comp_scope)
            return

        if nt == "assignment":
            # Resolve RHS and any type annotations; skip LHS bare identifiers.
            lhs = node.children[0] if node.children else None
            if lhs is not None and lhs.node_type in ("attribute", "subscript"):
                self._resolve_uses(lhs, scope)
            for ch in node.children[1:]:
                if ch.text == "=":
                    continue
                self._resolve_uses(ch, scope)
            return

        if nt == "augmented_assignment":
            # x += 1 is both a definition and a use.
            for ch in node.children:
                if ch.text in ("+=", "-=", "*=", "/=", "//=", "%=", "**=", "&=", "|=", "^=", ">>=", "<<="):
                    continue
                self._resolve_uses(ch, scope)
            return

        if nt == "named_expression":
            for ch in node.children[1:]:
                if ch.text == ":=":
                    continue
                self._resolve_uses(ch, scope)
            return

        if nt == "for_statement":
            seen_in = False
            for ch in node.children:
                if ch.text == "in" or ch.node_type == "in":
                    seen_in = True
                    continue
                if seen_in:
                    self._resolve_uses(ch, scope)
            return

        if nt == "except_clause":
            for ch in node.children:
                if ch.node_type == "block":
                    self._resolve_uses(ch, scope)
                elif ch.node_type not in ("except", "as", "identifier", ":"):
                    self._resolve_uses(ch, scope)
            return

        for ch in node.children:
            self._resolve_uses(ch, scope)

    def _resolve_param_annotations_and_defaults(self, params_node: SyntaxNode, outer_scope: _Scope) -> None:
        for ch in params_node.children:
            if ch.node_type in ("default_parameter", "typed_default_parameter"):
                seen_eq = False
                for sub in ch.children:
                    if sub.text == "=":
                        seen_eq = True
                        continue
                    if seen_eq or sub.node_type == "type":
                        self._resolve_uses(sub, outer_scope)
            elif ch.node_type == "typed_parameter":
                for sub in ch.children:
                    if sub.node_type == "type":
                        self._resolve_uses(sub, outer_scope)

    def build(self, root: SyntaxNode) -> SymbolTableResult:
        self._collect_defs(root, self.module_scope)
        self._resolve_uses(root, self.module_scope)

        is_incomplete = self.has_parse_errors or self.has_wildcard_import
        warnings: List[WarningItem] = []

        if is_incomplete:
            reason = "syntax errors" if self.has_parse_errors else "'from ... import *'"
            warnings.append(
                WarningItem(
                    kind="incomplete",
                    name="",
                    line=1,
                    col=1,
                    end_line=1,
                    end_col=1,
                    message=f"Results may be incomplete due to {reason}; undefined-name warnings are suppressed.",
                )
            )
        else:
            for node in self.undefined_uses:
                warnings.append(
                    WarningItem(
                        kind="undefined",
                        name=node.text,
                        line=node.start_line,
                        col=node.start_col,
                        end_line=node.end_line,
                        end_col=node.end_col,
                        message=f"Name '{node.text}' is used but never defined.",
                    )
                )

        for sym in self.all_symbols:
            if sym.name.startswith("_") or sym.used_lines:
                continue
            if sym.kind == "import":
                warnings.append(
                    WarningItem(
                        kind="unused_import",
                        name=sym.name,
                        line=sym.def_line,
                        col=sym.def_col,
                        end_line=sym.end_line,
                        end_col=sym.end_col,
                        message=f"Import '{sym.name}' is never used.",
                    )
                )
            elif sym.kind == "variable" and sym.scope != "module":
                warnings.append(
                    WarningItem(
                        kind="unused_variable",
                        name=sym.name,
                        line=sym.def_line,
                        col=sym.def_col,
                        end_line=sym.end_line,
                        end_col=sym.end_col,
                        message=f"Local variable '{sym.name}' is never used.",
                    )
                )

        return SymbolTableResult(
            symbols=self.all_symbols,
            warnings=warnings,
            is_incomplete=is_incomplete,
        )


def _find_first_id(node: SyntaxNode) -> Optional[SyntaxNode]:
    if node.node_type == "identifier":
        return node
    for ch in node.children:
        found = _find_first_id(ch)
        if found is not None:
            return found
    return None


def _find_alias_or_last_id(node: SyntaxNode) -> Optional[SyntaxNode]:
    for i, ch in enumerate(node.children):
        if (ch.node_type == "as" or ch.text == "as") and i + 1 < len(node.children):
            return _find_first_id(node.children[i + 1])
    return _find_first_id(node)


def _first_child_of_type(node: SyntaxNode, node_type: str) -> Optional[SyntaxNode]:
    for ch in node.children:
        if ch.node_type == node_type:
            return ch
    return None


def build_symbol_table(parse_result: ParseResult) -> Optional[SymbolTableResult]:
    """Build a symbol table and warnings for Python ParseResults.

    Returns None for unsupported languages (C, Java).
    """
    if parse_result.language != SupportedLanguage.PYTHON:
        return None
    builder = _Builder(has_parse_errors=parse_result.has_errors)
    return builder.build(parse_result.syntax_tree)
