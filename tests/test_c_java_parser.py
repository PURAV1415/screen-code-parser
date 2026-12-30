"""Automated tests for Milestone 3: C and Java token table and syntax tree."""

from __future__ import annotations

from parser import (
    SupportedLanguage,
    TokenType,
    detect_language_from_title,
    format_syntax_tree,
    parse_code,
)


def test_detect_c_and_java_from_title() -> None:
    assert detect_language_from_title("main.c - Notepad") == SupportedLanguage.C
    assert detect_language_from_title("utils.h - Notepad") == SupportedLanguage.C
    assert detect_language_from_title("*App.java - Notepad") == SupportedLanguage.JAVA


def test_c_normal_code_preprocessor_and_char() -> None:
    code = (
        "#include <stdio.h>\n"
        "#define MAX 10\n"
        "int main() {\n"
        "\tchar c = 'a';\n"
        "\t/* multi\n\t   comment */\n"
        "\treturn 0;\n"
        "}\n"
    )
    res = parse_code(code, SupportedLanguage.C)
    assert not res.has_errors
    assert res.syntax_tree.node_type == "translation_unit"

    preprocs = [t for t in res.tokens if t.token_type == TokenType.PREPROCESSOR]
    assert any("#include" in t.text for t in preprocs)
    assert any("#define" in t.text for t in preprocs)

    chars = [t for t in res.tokens if t.token_type == TokenType.CHAR]
    assert len(chars) == 1 and chars[0].text == "'a'"

    comments = [t for t in res.tokens if t.token_type == TokenType.COMMENT]
    assert len(comments) == 1 and "multi" in comments[0].text


def test_c_broken_code_and_empty() -> None:
    broken = parse_code("int main( { return ;", SupportedLanguage.C)
    assert broken.has_errors
    assert all(not t.text.startswith("<MISSING") for t in broken.tokens)
    tree_str = format_syntax_tree(broken.syntax_tree)
    assert "ERROR" in tree_str or "MISSING" in tree_str

    empty = parse_code("", SupportedLanguage.C)
    assert not empty.has_errors
    assert empty.tokens == []


def test_java_normal_code_text_block_and_char() -> None:
    code = (
        "public class App {\n"
        "\tpublic static void main(String[] args) {\n"
        "\t\tchar ch = 'a';\n"
        '\t\tString tb = """\n'
        "\t\t\thello 日本語\n"
        '\t\t""";\n'
        "\t}\n"
        "}\n"
    )
    res = parse_code(code, SupportedLanguage.JAVA)
    assert not res.has_errors
    assert res.syntax_tree.node_type == "program"

    chars = [t for t in res.tokens if t.token_type == TokenType.CHAR]
    assert len(chars) == 1 and chars[0].text == "'a'"

    strings = [t for t in res.tokens if t.token_type == TokenType.STRING]
    assert len(strings) == 1 and "hello 日本語" in strings[0].text


def test_java_broken_code_and_empty() -> None:
    broken = parse_code("public class App { void foo( }", SupportedLanguage.JAVA)
    assert broken.has_errors
    assert all(not t.text.startswith("<MISSING") for t in broken.tokens)
    tree_str = format_syntax_tree(broken.syntax_tree)
    assert "ERROR" in tree_str or "MISSING" in tree_str

    empty = parse_code("", SupportedLanguage.JAVA)
    assert not empty.has_errors
    assert empty.tokens == []


def test_named_only_vs_full_tree() -> None:
    res = parse_code("x = 1\n", SupportedLanguage.PYTHON)
    named_tree = format_syntax_tree(res.syntax_tree, named_only=True)
    full_tree = format_syntax_tree(res.syntax_tree, named_only=False)
    assert "'='" not in named_tree
    assert "'='" in full_tree


def test_c_broken_multiline_error_splits_into_individual_tokens() -> None:
    code = (
        "int main \n"
        "public static void main \n"
        "null \n"
        "default #include \n"
        "if def"
    )
    res = parse_code(code, SupportedLanguage.C)
    assert res.has_errors
    assert all("\n" not in t.text for t in res.tokens)
    assert all(not t.text.startswith("<MISSING") for t in res.tokens)

    texts = [t.text for t in res.tokens]
    for expected_word in [
        "int",
        "main",
        "public",
        "static",
        "void",
        "null",
        "default",
        "#include",
        "if",
        "def",
    ]:
        assert expected_word in texts, f"Missing token {expected_word!r} in {texts!r}"

    if_tok = next(t for t in res.tokens if t.text == "if")
    assert if_tok.token_type == TokenType.KEYWORD


def test_reserved_words_and_soft_keywords_all_languages() -> None:
    # C: "if" inside broken input is KEYWORD; "if" inside string/comment stays STRING/COMMENT
    c_res = parse_code('if x\nchar *s = "if"; // if\n', SupportedLanguage.C)
    c_ifs = [t for t in c_res.tokens if t.text == "if"]
    assert len(c_ifs) == 1 and c_ifs[0].token_type == TokenType.KEYWORD

    # Python: soft keyword "match" used as identifier stays IDENTIFIER
    py_res = parse_code("match = 1\nif match:\n    pass\n", SupportedLanguage.PYTHON)
    match_toks = [t for t in py_res.tokens if t.text == "match"]
    assert all(t.token_type == TokenType.IDENTIFIER for t in match_toks)
    if_tok = next(t for t in py_res.tokens if t.text == "if")
    assert if_tok.token_type == TokenType.KEYWORD

    # Java: "if" inside broken input is KEYWORD
    java_res = parse_code("class A { if }", SupportedLanguage.JAVA)
    j_if = next(t for t in java_res.tokens if t.text == "if")
    assert j_if.token_type == TokenType.KEYWORD
