# Screen Code Parser (Notepad & VS Code)

Read-only code parser using Tree-sitter (Python, C, Java) with a Tkinter desktop window.

## Launch the Desktop Window

From the project folder (`c:\Users\Purav\OneDrive\Desktop\MINI_PROJECT`):

```powershell
.\.venv\Scripts\python.exe main.py
```

## Run Automated Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

## VS Code Extension (Local Snapshot)

Install into normal VS Code:

```powershell
Copy-Item -Recurse -Force "c:\Users\Purav\OneDrive\Desktop\MINI_PROJECT\vscode-extension" "$env:USERPROFILE\.vscode\extensions\local-screen-parser.screen-parser-sender-1.0.0"
```

Reload VS Code (`Ctrl+Shift+P` → **Developer: Reload Window**), open a file, and run:
`Ctrl+Shift+P` → **Screen Parser: Send Current File**

Then in the Tkinter app, set **Source** to **VS Code** and click **Refresh**.
