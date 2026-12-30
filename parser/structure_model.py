"""JSON-serializable structure model for Python diagrams (no UI)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .language_detector import SupportedLanguage
from .symbol_table import SymbolTableResult, build_symbol_table
from .ts_parser import ParseResult, SyntaxNode


@dataclass(frozen=True)
class StructureNode:
    id: str
    type: str
    label: str
    start_line: int
    end_line: int
    parent: Optional[str]
    is_external: Optional[bool] = None

    def to_dict(self) -> Dict[str, object]:
        d: Dict[str, object] = {
            "id": self.id,
            "type": self.type,
            "label": self.label,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "parent": self.parent,
        }
        if self.is_external is not None:
            d["is_external"] = self.is_external
        return d


@dataclass(frozen=True)
class StructureEdge:
    from_id: str
    to_id: str
    type: str  # "contains" | "calls"
    call_id: Optional[str] = None

    def to_dict(self) -> Dict[str, object]:
        d: Dict[str, object] = {
            "from": self.from_id,
            "to": self.to_id,
            "type": self.type,
        }
        if self.call_id is not None:
            d["call_id"] = self.call_id
        return d


@dataclass(frozen=True)
class ExternalCall:
    name: str
    line: int
    caller: str
    call_id: str

    def to_dict(self) -> Dict[str, object]:
        return {
            "name": self.name,
            "line": self.line,
            "caller": self.caller,
            "call_id": self.call_id,
        }


@dataclass(frozen=True)
class StructureModel:
    is_out_of_date: bool
    nodes: List[StructureNode] = field(default_factory=list)
    edges: List[StructureEdge] = field(default_factory=list)
    external_calls: List[ExternalCall] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {
            "is_out_of_date": self.is_out_of_date,
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
            "external_calls": [c.to_dict() for c in self.external_calls],
        }


def model_to_json(model: StructureModel, indent: int = 2) -> str:
    return json.dumps(model.to_dict(), indent=indent)


def _node_text(node: SyntaxNode) -> str:
    if node.text:
        return node.text
    parts = [_node_text(c) for c in node.children]
    joined = " ".join(p for p in parts if p)
    for punct in ("(", ")", "[", "]", ",", ":", "."):
        joined = joined.replace(f" {punct}", punct)
    joined = joined.replace("( ", "(").replace("[ ", "[").replace(". ", ".")
    return joined


def _short_label(prefix: str, expr_node: Optional[SyntaxNode]) -> str:
    if expr_node is None:
        return prefix
    expr = _node_text(expr_node).strip()
    if not expr:
        return prefix
    if len(expr) > 40:
        expr = expr[:37] + "..."
    return f"{prefix} {expr}"


class _ModelBuilder:
    def __init__(self, symbol_result: Optional[SymbolTableResult]) -> None:
        self.nodes: List[StructureNode] = []
        self.edges: List[StructureEdge] = []
        self.external_calls: List[ExternalCall] = []
        self._id_counts: Dict[Tuple[str, str, str], int] = {}
        self._used_ids: Set[str] = set()

        # Registry of uniquely defined functions/classes/methods
        self._top_level_targets: Dict[str, List[str]] = {}
        self._class_methods: Dict[str, Dict[str, List[str]]] = {}
        self._pending_calls: List[Tuple[str, str, Optional[str], str, int, Optional[str]]] = []

        # Shadowed names per scope name (from symbol table: parameter, variable, import)
        self._shadowed_by_scope: Dict[str, Set[str]] = {}
        if symbol_result is not None:
            for sym in symbol_result.symbols:
                if sym.kind in ("parameter", "variable", "import"):
                    self._shadowed_by_scope.setdefault(sym.scope, set()).add(sym.name)

    def _make_id(self, parent_id: Optional[str], ntype: str, label: str) -> str:
        if parent_id is None:
            self._used_ids.add("mod")
            return "mod"
        short_type = {
            "function": "fn",
            "method": "method",
            "class": "cls",
            "call": "call",
        }.get(ntype, ntype)
        clean_label = label.split(" ", 1)[0].rstrip("()") if ntype in ("if", "elif", "else", "for", "while", "try", "except", "match") else label.rstrip("()")
        key = (parent_id, short_type, clean_label)
        count = self._id_counts.get(key, 0) + 1
        self._id_counts[key] = count
        base = f"{parent_id}/{short_type}:{clean_label}"
        candidate = base if count == 1 else f"{base}#{count}"
        while candidate in self._used_ids:
            count += 1
            candidate = f"{base}#{count}"
        self._id_counts[key] = count
        self._used_ids.add(candidate)
        return candidate

    def _add_node(
        self,
        ntype: str,
        label: str,
        node: SyntaxNode,
        parent_id: Optional[str],
        is_external: Optional[bool] = None,
    ) -> str:
        nid = self._make_id(parent_id, ntype, label)
        self.nodes.append(
            StructureNode(
                id=nid,
                type=ntype,
                label=label,
                start_line=node.start_line,
                end_line=node.end_line,
                parent=parent_id,
                is_external=is_external,
            )
        )
        if parent_id is not None:
            self.edges.append(StructureEdge(from_id=parent_id, to_id=nid, type="contains"))
        return nid

    def _walk(
        self,
        node: SyntaxNode,
        parent_id: str,
        caller_id: str,
        caller_scope: str,
        in_class_id: Optional[str] = None,
    ) -> None:
        nt = node.node_type

        if nt == "decorated_definition":
            # Decorators belong to the enclosing scope.
            for ch in node.children:
                if ch.node_type == "decorator":
                    self._walk(ch, parent_id, caller_id, caller_scope, in_class_id=in_class_id)
            for ch in node.children:
                if ch.node_type in ("function_definition", "class_definition"):
                    self._walk(ch, parent_id, caller_id, caller_scope, in_class_id=in_class_id)
            return

        if nt == "class_definition":
            name_node = next((c for c in node.children if c.node_type == "identifier"), None)
            cls_name = name_node.text if name_node is not None else "<class>"
            cls_id = self._add_node("class", cls_name, node, parent_id)
            self._top_level_targets.setdefault(cls_name, []).append(cls_id)
            self._class_methods.setdefault(cls_id, {})
            for ch in node.children:
                if ch.node_type == "block":
                    for stmt in ch.children:
                        self._walk(stmt, cls_id, cls_id, cls_name, in_class_id=cls_id)
            return

        if nt == "function_definition":
            name_node = next((c for c in node.children if c.node_type == "identifier"), None)
            fn_name = name_node.text if name_node is not None else "<fn>"
            is_method = in_class_id is not None and parent_id == in_class_id
            ntype = "method" if is_method else "function"
            fn_id = self._add_node(ntype, fn_name, node, parent_id)
            if is_method and in_class_id is not None:
                self._class_methods.setdefault(in_class_id, {}).setdefault(fn_name, []).append(fn_id)
            else:
                self._top_level_targets.setdefault(fn_name, []).append(fn_id)
            # Default parameter values belong to the enclosing scope.
            for ch in node.children:
                if ch.node_type == "parameters":
                    for p in ch.children:
                        if p.node_type in ("default_parameter", "typed_default_parameter"):
                            seen_eq = False
                            for sub in p.children:
                                if sub.text == "=" or sub.node_type == "=":
                                    seen_eq = True
                                    continue
                                if seen_eq:
                                    self._walk(sub, parent_id, caller_id, caller_scope, in_class_id=in_class_id)
            for ch in node.children:
                if ch.node_type == "block":
                    for stmt in ch.children:
                        self._walk(stmt, fn_id, fn_id, fn_name, in_class_id=in_class_id)
            return

        if nt == "if_statement":
            # Emit if, elif, and else as sibling branches under parent_id.
            cond = None
            for i, ch in enumerate(node.children):
                if ch.node_type == "if" and i + 1 < len(node.children):
                    cond = node.children[i + 1]
                    break
            if_id = self._add_node("if", _short_label("if", cond), node, parent_id)
            if cond is not None:
                self._walk(cond, if_id, caller_id, caller_scope, in_class_id=in_class_id)
            for ch in node.children:
                if ch.node_type == "block":
                    for stmt in ch.children:
                        self._walk(stmt, if_id, caller_id, caller_scope, in_class_id=in_class_id)
                elif ch.node_type == "elif_clause":
                    econd = None
                    for i, sub in enumerate(ch.children):
                        if sub.node_type == "elif" and i + 1 < len(ch.children):
                            econd = ch.children[i + 1]
                            break
                    elif_id = self._add_node("elif", _short_label("elif", econd), ch, parent_id)
                    if econd is not None:
                        self._walk(econd, elif_id, caller_id, caller_scope, in_class_id=in_class_id)
                    for sub in ch.children:
                        if sub.node_type == "block":
                            for stmt in sub.children:
                                self._walk(stmt, elif_id, caller_id, caller_scope, in_class_id=in_class_id)
                elif ch.node_type == "else_clause":
                    else_id = self._add_node("else", "else", ch, parent_id)
                    for sub in ch.children:
                        if sub.node_type == "block":
                            for stmt in sub.children:
                                self._walk(stmt, else_id, caller_id, caller_scope, in_class_id=in_class_id)
            return

        if nt == "for_statement":
            cond = _short_label("for", None)
            # Extract "target in iterable"
            parts: List[str] = []
            for ch in node.children:
                if ch.text == ":" or ch.node_type == "block":
                    break
                if ch.node_type == "for":
                    continue
                parts.append(_node_text(ch))
            if parts:
                cond = f"for {' '.join(parts)}"
                if len(cond) > 45:
                    cond = cond[:42] + "..."
            for_id = self._add_node("for", cond, node, parent_id)
            seen_in = False
            for ch in node.children:
                if ch.text == "in" or ch.node_type == "in":
                    seen_in = True
                    continue
                if seen_in and ch.node_type not in (":", "block"):
                    self._walk(ch, for_id, caller_id, caller_scope, in_class_id=in_class_id)
                elif ch.node_type == "block":
                    for stmt in ch.children:
                        self._walk(stmt, for_id, caller_id, caller_scope, in_class_id=in_class_id)
            return

        if nt == "while_statement":
            cond = None
            for i, ch in enumerate(node.children):
                if ch.node_type == "while" and i + 1 < len(node.children):
                    cond = node.children[i + 1]
                    break
            while_id = self._add_node("while", _short_label("while", cond), node, parent_id)
            if cond is not None:
                self._walk(cond, while_id, caller_id, caller_scope, in_class_id=in_class_id)
            for ch in node.children:
                if ch.node_type == "block":
                    for stmt in ch.children:
                        self._walk(stmt, while_id, caller_id, caller_scope, in_class_id=in_class_id)
            return

        if nt == "try_statement":
            try_id = self._add_node("try", "try", node, parent_id)
            for ch in node.children:
                if ch.node_type == "block":
                    for stmt in ch.children:
                        self._walk(stmt, try_id, caller_id, caller_scope, in_class_id=in_class_id)
                elif ch.node_type == "except_clause":
                    exc_id = self._add_node("except", "except", ch, parent_id)
                    for sub in ch.children:
                        if sub.node_type == "block":
                            for stmt in sub.children:
                                self._walk(stmt, exc_id, caller_id, caller_scope, in_class_id=in_class_id)
                        elif sub.node_type not in ("except", "as", ":"):
                            self._walk(sub, exc_id, caller_id, caller_scope, in_class_id=in_class_id)
            return

        if nt == "match_statement":
            subj = None
            for i, ch in enumerate(node.children):
                if ch.node_type == "match" and i + 1 < len(node.children):
                    subj = node.children[i + 1]
                    break
            match_id = self._add_node("match", _short_label("match", subj), node, parent_id)
            for ch in node.children:
                self._walk(ch, match_id, caller_id, caller_scope, in_class_id=in_class_id)
            return

        if nt == "call" and node.children:
            callee = node.children[0]
            callee_label = _node_text(callee)
            call_id = self._add_node("call", f"{callee_label}()", node, parent_id, is_external=False)
            self._pending_calls.append(
                (call_id, caller_id, caller_scope, callee_label, node.start_line, in_class_id)
            )
            # Still walk arguments for nested calls.
            for ch in node.children[1:]:
                self._walk(ch, parent_id, caller_id, caller_scope, in_class_id=in_class_id)
            return

        for ch in node.children:
            self._walk(ch, parent_id, caller_id, caller_scope, in_class_id=in_class_id)

    def build(self, root: SyntaxNode) -> StructureModel:
        mod_id = self._add_node("module", "module", root, None)
        for ch in root.children:
            self._walk(ch, mod_id, mod_id, "module", in_class_id=None)

        # Resolve call edges in a second pass using the symbol table.
        external_call_ids: Set[str] = set()
        for call_id, caller_id, caller_scope, callee_name, line, in_class_id in self._pending_calls:
            target_id: Optional[str] = None
            is_uncertain = False

            if "." in callee_name:
                parts = callee_name.split(".")
                if len(parts) == 2 and parts[0] in ("self", "cls") and in_class_id is not None:
                    methods = self._class_methods.get(in_class_id, {}).get(parts[1], [])
                    if len(methods) == 1:
                        target_id = methods[0]
                    elif len(methods) > 1:
                        is_uncertain = True
                else:
                    is_uncertain = True
            else:
                # Bare call: shadowed by local var/param/import? -> no calls edge.
                shadowed = self._shadowed_by_scope.get(caller_scope, set())
                if callee_name in shadowed:
                    is_uncertain = True
                else:
                    targets = self._top_level_targets.get(callee_name, [])
                    if len(targets) == 1:
                        target_id = targets[0]
                    elif len(targets) > 1:
                        is_uncertain = True

            if target_id is not None:
                self.edges.append(
                    StructureEdge(from_id=caller_id, to_id=target_id, type="calls", call_id=call_id)
                )
            elif not is_uncertain:
                external_call_ids.add(call_id)
                self.external_calls.append(
                    ExternalCall(name=callee_name, line=line, caller=caller_id, call_id=call_id)
                )

        # Update is_external flag on external call nodes.
        final_nodes = [
            StructureNode(
                id=n.id,
                type=n.type,
                label=n.label,
                start_line=n.start_line,
                end_line=n.end_line,
                parent=n.parent,
                is_external=(n.id in external_call_ids) if n.type == "call" else None,
            )
            for n in self.nodes
        ]
        return StructureModel(
            is_out_of_date=False,
            nodes=final_nodes,
            edges=self.edges,
            external_calls=self.external_calls,
        )


def build_structure_model(parse_result: ParseResult) -> Optional[StructureModel]:
    """Build a diagram structure model for Python code. Returns None for C/Java."""
    if parse_result.language != SupportedLanguage.PYTHON:
        return None
    sym_res = build_symbol_table(parse_result)
    builder = _ModelBuilder(sym_res)
    return builder.build(parse_result.syntax_tree)


class StructureModelTracker:
    """Tracks the last valid structure model across live edits."""

    def __init__(self) -> None:
        self._last_valid: Optional[StructureModel] = None

    def reset(self) -> None:
        self._last_valid = None

    def update(self, parse_result: ParseResult) -> StructureModel:
        if parse_result.has_errors:
            if self._last_valid is not None:
                return StructureModel(
                    is_out_of_date=True,
                    nodes=self._last_valid.nodes,
                    edges=self._last_valid.edges,
                    external_calls=self._last_valid.external_calls,
                )
            return StructureModel(is_out_of_date=True)

        model = build_structure_model(parse_result)
        if model is None:
            return StructureModel(is_out_of_date=True)
        self._last_valid = model
        return model
