# Screen Code Parser

Read-only desktop code parser for Windows. It reads code from **Windows Notepad** (via UI Automation) or **Visual Studio Code** (via a local JSON snapshot extension), parses it with **Tree-sitter** (Python, C, Java), and displays the captured text, token table, syntax tree, syntax errors, and Python-only symbol table and basic type-check warnings in a **Tkinter** window.

## Architecture & Flow

```mermaid
flowchart LR
    A["Source (Notepad UIA / VS Code Snapshot)"] --> B["Normalized Text (\\n, tabs preserved)"]
    B --> C["Tree-sitter Parser (Python / C / Java)"]
    C --> D["Token Table (10 unified types)"]
    C --> E["Syntax Tree (named-only or full CST)"]
    E --> F["Symbol Table & Warnings (Python only)"]
    E --> G["Basic Type Checker (Python only)"]
    F --> H["Tkinter Desktop UI"]
    G --> H
    D --> H
    E --> H
```

## Project Structure

- `reader/notepad_reader.py`: Read-only Windows UI Automation reader for open Notepad windows (`TextPattern`, with `ValuePattern` fallback).
- `reader/vscode_snapshot_reader.py`: Reads `<tempdir>\screen_code_parser\vscode_snapshot.json`, normalizes line endings, maps `languageId`, and formats snapshot age in local time.
- `parser/language_detector.py`: Infers `python`, `c`, or `java` from Notepad window titles (`.py`, `.c`, `.h`, `.java`).
- `parser/ts_parser.py`: Tree-sitter parser producing unified tokens (`KEYWORD`, `IDENTIFIER`, `NUMBER`, `STRING`, `CHAR`, `OPERATOR`, `PUNCTUATION`, `COMMENT`, `PREPROCESSOR`, `ERROR`), 1-based line and character-based column ranges, syntax errors (`ERROR`/`MISSING`), and formatted syntax trees.
- `parser/symbol_table.py`: Two-pass Python symbol table (`variable`, `function`, `class`, `parameter`, `import`) with LEGB scope resolution (`global`, `nonlocal`, shadowing, closures, comprehensions, lambdas, tuple unpacking, `with`/`except`, `:=`, `match`-`case`), unused variable/import warnings, and undefined-name warnings (suppressed on syntax errors or `from ... import *`).
- `parser/type_checker.py`: Conservative Python type checker reporting only definite mistakes (binary operator mismatches, `len()` on non-sized types, calling non-callable types, wrong argument counts for uniquely bound non-decorated functions).
- `ui/app.py` / `main.py`: Read-only Tkinter desktop window with click-to-highlight for Tokens, Symbols, and Warnings.
- `vscode-extension/`: Local zero-dependency VS Code extension (`Screen Parser: Send Current File`).
- `probe.py` / `parse_notepad.py`: CLI helpers for probing Notepad and printing parsed output.
- `vscode_probe.py`: Unused throwaway UI Automation probe kept for reference (VS Code does not expose editor text via UIA).

## Windows Setup

From the project directory:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Run the Desktop Window

```powershell
.\.venv\Scripts\python.exe main.py
```

### CLI Helpers (Optional)

List open Notepad windows and compare against a file:

```powershell
.\.venv\Scripts\python.exe probe.py --list-only
.\.venv\Scripts\python.exe probe.py --index 0 --compare test_long.py
```

Parse the active tab of a Notepad window from the command line:

```powershell
.\.venv\Scripts\python.exe parse_notepad.py --index 0
.\.venv\Scripts\python.exe parse_notepad.py --index 0 --lang python --full-tree
```

## VS Code Extension (Local Snapshot)

The extension has no network access, never modifies the document, and writes `vscode_snapshot.json` (including `isDirty` for unsaved changes) to `%TEMP%\screen_code_parser\` only when you run the command.

**Install:**

```powershell
Copy-Item -Recurse -Force "c:\Users\Purav\OneDrive\Desktop\MINI_PROJECT\vscode-extension" "$env:USERPROFILE\.vscode\extensions\local-screen-parser.screen-parser-sender-1.0.0"
```

Reload VS Code (`Ctrl+Shift+P` → **Developer: Reload Window**).

**Use:**
1. Open a file in VS Code.
2. Press `Ctrl+Shift+P` → **Screen Parser: Send Current File**.
3. In the Tkinter app, set **Source** to **VS Code** and click **Refresh**.

**Update:** Re-run the `Copy-Item` command above and reload VS Code.

**Remove:**

```powershell
Remove-Item -Recurse -Force "$env:USERPROFILE\.vscode\extensions\local-screen-parser.screen-parser-sender-1.0.0"
```

Then reload VS Code.

## Run Tests

```powershell
.\.venv\Scripts\python.exe -m pytest --ignore=tests/something_test.py -v
```

(`tests/something_test.py` is a scratch file containing an intentional `NameError` and is excluded.)

## Known Limitations

- **Semantic checks are Python only**: Symbol table, scope warnings, and basic type checking return no results (`"Not supported yet"`) for C and Java.
- **No OCR and no browser support**: Only Windows Notepad (UI Automation) and VS Code (local snapshot extension) are supported.
- **Read-only**: The tool never edits, saves, or executes your code.
- **Conservative type checking**: Parameters, imports, function return values, attributes, subscripts, and variables with conflicting bindings remain unknown to avoid false warnings. Type checking is skipped when syntax errors are present.
- **No wildcard/syntax-error undefined checks**: Undefined-name warnings are suppressed when syntax errors or `from ... import *` appear.
