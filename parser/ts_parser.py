"""Tree-sitter based parser producing unified tokens and syntax trees."""

from __future__ import annotations

import keyword
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Tuple

import tree_sitter_c as tsc
import tree_sitter_java as tsjava
import tree_sitter_python as tspython
from tree_sitter import Language, Node, Parser

from .language_detector import SupportedLanguage


class TokenType(str, Enum):
    KEYWORD = "KEYWORD"
    IDENTIFIER = "IDENTIFIER"
    NUMBER = "NUMBER"
    STRING = "STRING"
    CHAR = "CHAR"
    OPERATOR = "OPERATOR"
    PUNCTUATION = "PUNCTUATION"
    COMMENT = "COMMENT"
    PREPROCESSOR = "PREPROCESSOR"
    ERROR = "ERROR"


@dataclass(frozen=True)
class Token:
    token_type: TokenType
    text: str
    start_line: int
    start_col: int
    end_line: int
    end_col: int


@dataclass
class SyntaxNode:
    node_type: str
    start_line: int
    start_col: int
    end_line: int
    end_col: int
    is_named: bool
    is_error: bool
    is_missing: bool
    text: str = ""
    children: List["SyntaxNode"] = field(default_factory=list)


@dataclass(frozen=True)
class SyntaxErrorInfo:
    kind: str  # "MISSING" or "ERROR"
    expected: str
    line: int
    col: int


@dataclass(frozen=True)
class ParseResult:
    language: SupportedLanguage
    tokens: List[Token]
    syntax_tree: SyntaxNode
    has_errors: bool
    syntax_errors: List[SyntaxErrorInfo] = field(default_factory=list)


_LANGUAGES: Dict[SupportedLanguage, Language] = {
    SupportedLanguage.PYTHON: Language(tspython.language()),
    SupportedLanguage.C: Language(tsc.language()),
    SupportedLanguage.JAVA: Language(tsjava.language()),
}

_PUNCTUATION_SET = {
    "(", ")", "[", "]", "{", "}", ",", ":", ";", ".", "->", "...",
}

_OPERATOR_SET = {
    "+", "-", "*", "/", "//", "%", "**",
    "=", "+=", "-=", "*=", "/=", "//=", "%=", "**=", "&=", "|=", "^=", ">>=", "<<=", ":=",
    "==", "!=", "<", ">", "<=", ">=",
    "&", "|", "^", "~", "<<", ">>",
    "@",
}

_RESERVED_KEYWORDS: Dict[SupportedLanguage, set[str]] = {
    # keyword.kwlist excludes soft/contextual keywords like "match", "case", "type".
    SupportedLanguage.PYTHON: set(keyword.kwlist),
    SupportedLanguage.C: {
        "auto", "break", "case", "char", "const", "continue", "default", "do",
        "double", "else", "enum", "extern", "float", "for", "goto", "if",
        "inline", "int", "long", "register", "restrict", "return", "short",
        "signed", "sizeof", "static", "struct", "switch", "typedef", "union",
        "unsigned", "void", "volatile", "while",
        "_Alignas", "_Alignof", "_Atomic", "_Bool", "_Complex", "_Generic",
        "_Imaginary", "_Noreturn", "_Static_assert", "_Thread_local",
    },
    SupportedLanguage.JAVA: {
        "abstract", "assert", "boolean", "break", "byte", "case", "catch",
        "char", "class", "const", "continue", "default", "do", "double",
        "else", "enum", "extends", "final", "finally", "float", "for", "goto",
        "if", "implements", "import", "instanceof", "int", "interface", "long",
        "native", "new", "package", "private", "protected", "public", "return",
        "short", "static", "strictfp", "super", "switch", "synchronized",
        "this", "throw", "throws", "transient", "try", "void", "volatile",
        "while", "true", "false", "null",
    },
}


class _PositionConverter:
    """Converts Tree-sitter (row, byte_col) to 1-based (line, char_col)."""

    def __init__(self, text: str) -> None:
        self._line_bytes: List[bytes] = [line.encode("utf-8") for line in text.split("\n")]

    def to_1based(self, point: Tuple[int, int]) -> Tuple[int, int]:
        row, byte_col = point
        if row < 0 or row >= len(self._line_bytes):
            return (max(1, row + 1), 1)
        prefix = self._line_bytes[row][:byte_col].decode("utf-8", errors="replace")
        return (row + 1, len(prefix) + 1)


_NUMBER_NODE_TYPES = {
    "integer",
    "float",
    "number_literal",
    "decimal_integer_literal",
    "hex_integer_literal",
    "octal_integer_literal",
    "binary_integer_literal",
    "decimal_floating_point_literal",
    "hex_floating_point_literal",
}

_IDENTIFIER_NODE_TYPES = {
    "identifier",
    "type_identifier",
    "field_identifier",
    "statement_identifier",
}

_KEYWORD_NODE_TYPES = {
    "true",
    "false",
    "none",
    "null",
    "null_literal",
    "void_type",
    "primitive_type",
    "boolean_type",
    "integral_type",
    "floating_point_type",
    "this",
    "super",
}


def _classify_leaf(node: Node, text: str, language: SupportedLanguage) -> TokenType:
    if node.type == "ERROR" or node.is_error or node.is_missing:
        return TokenType.ERROR
    if node.type in ("comment", "line_comment", "block_comment"):
        return TokenType.COMMENT
    if node.type == "preproc_directive" or text.startswith("#"):
        return TokenType.PREPROCESSOR
    if text in _RESERVED_KEYWORDS[language]:
        return TokenType.KEYWORD
    if node.type in _NUMBER_NODE_TYPES:
        return TokenType.NUMBER
    if node.type in _IDENTIFIER_NODE_TYPES:
        return TokenType.IDENTIFIER
    if node.type in _KEYWORD_NODE_TYPES:
        return TokenType.KEYWORD
    if text in _PUNCTUATION_SET:
        return TokenType.PUNCTUATION
    if text in _OPERATOR_SET:
        return TokenType.OPERATOR
    if not node.is_named and text.replace("_", "").isalpha():
        return TokenType.KEYWORD
    return TokenType.PUNCTUATION if len(text) == 1 and not text.isalnum() else TokenType.IDENTIFIER


def _build_syntax_node(node: Node, source_bytes: bytes, conv: _PositionConverter) -> SyntaxNode:
    s_line, s_col = conv.to_1based(node.start_point)
    e_line, e_col = conv.to_1based(node.end_point)
    children = [_build_syntax_node(c, source_bytes, conv) for c in node.children]
    node_text = ""
    if node.child_count == 0:
        node_text = source_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="replace")
    return SyntaxNode(
        node_type=node.type,
        start_line=s_line,
        start_col=s_col,
        end_line=e_line,
        end_col=e_col,
        is_named=node.is_named,
        is_error=node.is_error or node.type == "ERROR",
        is_missing=node.is_missing,
        text=node_text,
        children=children,
    )


def _emit_gap_tokens(
    gap_start: int,
    gap_end: int,
    source_bytes: bytes,
    conv: _PositionConverter,
    tokens: List[Token],
    language: SupportedLanguage,
) -> None:
    """Emit any non-whitespace source text skipped between child nodes."""
    if gap_end <= gap_start:
        return
    raw = source_bytes[gap_start:gap_end].decode("utf-8", errors="replace")
    if not raw.strip():
        return
    # Split on whitespace so no emitted token contains a newline.
    offset = 0
    for part in raw.split():
        idx = raw.find(part, offset)
        part_start_bytes = gap_start + len(raw[:idx].encode("utf-8"))
        part_end_bytes = part_start_bytes + len(part.encode("utf-8"))
        offset = idx + len(part)
        # Convert byte offsets via line counting
        prefix_start = source_bytes[:part_start_bytes].decode("utf-8", errors="replace")
        s_line = prefix_start.count("\n") + 1
        s_col = len(prefix_start) - prefix_start.rfind("\n")
        prefix_end = source_bytes[:part_end_bytes].decode("utf-8", errors="replace")
        e_line = prefix_end.count("\n") + 1
        e_col = len(prefix_end) - prefix_end.rfind("\n")
        if part.startswith("#"):
            tok_type = TokenType.PREPROCESSOR
        elif part in _RESERVED_KEYWORDS[language]:
            tok_type = TokenType.KEYWORD
        else:
            tok_type = TokenType.ERROR
        tokens.append(Token(tok_type, part, s_line, s_col, e_line, e_col))


def _collect_tokens(
    node: Node,
    source_bytes: bytes,
    conv: _PositionConverter,
    tokens: List[Token],
    syntax_errors: List[SyntaxErrorInfo],
    language: SupportedLanguage,
) -> None:
    if node.is_missing:
        s_line, s_col = conv.to_1based(node.start_point)
        syntax_errors.append(
            SyntaxErrorInfo(
                kind="MISSING",
                expected=node.type,
                line=s_line,
                col=s_col,
            )
        )
        return

    if node.type == "ERROR" and node.child_count == 0:
        err_text = source_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="replace")
        if err_text.strip():
            _emit_gap_tokens(node.start_byte, node.end_byte, source_bytes, conv, tokens, language)
        s_line, s_col = conv.to_1based(node.start_point)
        syntax_errors.append(
            SyntaxErrorInfo(
                kind="ERROR",
                expected=err_text.strip() or "unexpected syntax",
                line=s_line,
                col=s_col,
            )
        )
        return

    # Treat whole string, char, and comment nodes (without internal errors) as single tokens.
    if node.type in (
        "string",
        "string_literal",
        "system_lib_string",
        "multiline_string_literal",
        "char_literal",
        "character_literal",
        "comment",
        "line_comment",
        "block_comment",
    ) and not node.has_error:
        s_line, s_col = conv.to_1based(node.start_point)
        e_line, e_col = conv.to_1based(node.end_point)
        tok_text = source_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="replace")
        if node.type in ("char_literal", "character_literal"):
            tok_type = TokenType.CHAR
        elif node.type in ("comment", "line_comment", "block_comment"):
            tok_type = TokenType.COMMENT
        else:
            tok_type = TokenType.STRING
        tokens.append(Token(tok_type, tok_text, s_line, s_col, e_line, e_col))
        return

    if node.child_count == 0:
        tok_text = source_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="replace")
        if not tok_text or tok_text.isspace():
            return
        s_line, s_col = conv.to_1based(node.start_point)
        e_line, e_col = conv.to_1based(node.end_point)
        tok_type = _classify_leaf(node, tok_text, language)
        tokens.append(Token(tok_type, tok_text, s_line, s_col, e_line, e_col))
        return

    if node.type == "ERROR" and node.child_count > 0:
        s_line, s_col = conv.to_1based(node.start_point)
        syntax_errors.append(
            SyntaxErrorInfo(
                kind="ERROR",
                expected="valid syntax",
                line=s_line,
                col=s_col,
            )
        )

    # Always descend into children (including ERROR nodes with children) and check gaps.
    cursor = node.start_byte
    for child in node.children:
        if child.start_byte > cursor:
            _emit_gap_tokens(cursor, child.start_byte, source_bytes, conv, tokens, language)
        _collect_tokens(child, source_bytes, conv, tokens, syntax_errors, language)
        if child.end_byte > cursor:
            cursor = child.end_byte
    if node.end_byte > cursor:
        _emit_gap_tokens(cursor, node.end_byte, source_bytes, conv, tokens, language)


def parse_code(text: str, language: SupportedLanguage) -> ParseResult:
    """Parse source code into a unified token table and syntax tree."""
    if language not in _LANGUAGES:
        raise ValueError(f"Language '{language.value}' is not yet supported.")

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    source_bytes = normalized.encode("utf-8")
    conv = _PositionConverter(normalized)

    ts_parser = Parser(_LANGUAGES[language])
    tree = ts_parser.parse(source_bytes)
    root = tree.root_node

    tokens: List[Token] = []
    syntax_errors: List[SyntaxErrorInfo] = []
    _collect_tokens(root, source_bytes, conv, tokens, syntax_errors, language)
    syntax_tree = _build_syntax_node(root, source_bytes, conv)

    return ParseResult(
        language=language,
        tokens=tokens,
        syntax_tree=syntax_tree,
        has_errors=root.has_error,
        syntax_errors=syntax_errors,
    )


def format_syntax_tree(node: SyntaxNode, indent: int = 0, named_only: bool = True) -> str:
    """Format a SyntaxNode tree into a readable indented string."""
    if named_only and not node.is_named and not node.is_error and not node.is_missing:
        return ""

    prefix = "  " * indent
    flags = ""
    if node.is_error:
        flags += " [ERROR]"
    if node.is_missing:
        flags += " [MISSING]"
    loc = f"({node.start_line}:{node.start_col}-{node.end_line}:{node.end_col})"
    leaf_val = f" {node.text!r}" if not node.children and node.text else ""
    lines = [f"{prefix}{node.node_type} {loc}{flags}{leaf_val}"]
    for child in node.children:
        formatted = format_syntax_tree(child, indent + 1, named_only=named_only)
        if formatted:
            lines.append(formatted)
    return "\n".join(lines)
