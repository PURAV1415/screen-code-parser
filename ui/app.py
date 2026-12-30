"""Milestone 4: Read-only Tkinter desktop window for Screen Code Parser."""

from __future__ import annotations

import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Dict, List, Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from parser import (
    ParseResult,
    SupportedLanguage,
    Symbol,
    SyntaxNode,
    Token,
    WarningItem,
    build_symbol_table,
    check_types,
    detect_language_from_title,
    format_syntax_tree,
    parse_code,
)
from reader import (
    LiveWatcher,
    NotepadWindow,
    WatchUpdate,
    format_snapshot_time_and_age,
    list_notepad_windows,
    map_vscode_language,
    normalize_notepad_title,
    read_notepad_text,
    read_vscode_snapshot,
)


class ScreenCodeParserApp:
    """Tkinter GUI that reads an open Notepad window and displays tokens, tree, and errors."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Screen Code Parser (Notepad & VS Code)")
        self.root.geometry("1150x700")

        self._windows: List[NotepadWindow] = []
        self._token_by_iid: Dict[str, Token] = {}
        self._symbol_by_iid: Dict[str, Symbol] = {}
        self._warning_by_iid: Dict[str, WarningItem] = {}
        self._last_result: Optional[ParseResult] = None
        self._last_valid_tree: Optional[SyntaxNode] = None
        self._last_valid_title_key: Optional[str] = None
        self._tree_is_out_of_date: bool = False

        self._watcher: Optional[LiveWatcher] = None
        self._watch_generation: int = 0
        self._pending_lock = threading.Lock()
        self._pending_update: Optional[WatchUpdate] = None
        self._ui_apply_scheduled: bool = False

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.reload_windows()

    def _build_ui(self) -> None:
        toolbar = ttk.Frame(self.root, padding=6)
        toolbar.pack(fill=tk.X)

        ttk.Label(toolbar, text="Source:").pack(side=tk.LEFT, padx=(0, 4))
        self.source_var = tk.StringVar(value="Notepad")
        self.source_combo = ttk.Combobox(
            toolbar,
            textvariable=self.source_var,
            values=["Notepad", "VS Code"],
            state="readonly",
            width=10,
        )
        self.source_combo.pack(side=tk.LEFT, padx=(0, 10))
        self.source_combo.bind("<<ComboboxSelected>>", self._on_source_change)

        ttk.Label(toolbar, text="Notepad Window:").pack(side=tk.LEFT, padx=(0, 4))
        self.window_var = tk.StringVar()
        self.window_combo = ttk.Combobox(
            toolbar, textvariable=self.window_var, state="readonly", width=36
        )
        self.window_combo.pack(side=tk.LEFT, padx=(0, 6))

        self.reload_btn = ttk.Button(
            toolbar, text="Reload Windows", command=self.reload_windows
        )
        self.reload_btn.pack(side=tk.LEFT, padx=(0, 12))

        ttk.Label(toolbar, text="Language:").pack(side=tk.LEFT, padx=(0, 4))
        self.lang_var = tk.StringVar(value="Auto")
        self.lang_combo = ttk.Combobox(
            toolbar,
            textvariable=self.lang_var,
            values=["Auto", "Python", "C", "Java"],
            state="readonly",
            width=10,
        )
        self.lang_combo.pack(side=tk.LEFT, padx=(0, 8))

        self.full_tree_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            toolbar,
            text="Full tree",
            variable=self.full_tree_var,
            command=self._update_syntax_tree_view,
        ).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Button(toolbar, text="Refresh", command=self.refresh).pack(side=tk.LEFT, padx=(0, 6))
        self.start_btn = ttk.Button(toolbar, text="Start", command=self.start_watching)
        self.start_btn.pack(side=tk.LEFT, padx=(0, 4))
        self.stop_btn = ttk.Button(toolbar, text="Stop", command=self.stop_watching, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT)

        self.status_var = tk.StringVar(value="Select a Notepad window and press Refresh.")
        status_bar = ttk.Label(
            self.root, textvariable=self.status_var, relief=tk.SUNKEN, anchor=tk.W, padding=(6, 3)
        )
        status_bar.pack(side=tk.BOTTOM, fill=tk.X)

        paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))

        # Left pane: Captured text (read-only)
        left_frame = ttk.LabelFrame(paned, text="Captured Text (Read-Only)", padding=4)
        self.code_text = tk.Text(left_frame, wrap=tk.NONE, font=("Consolas", 10))
        code_y = ttk.Scrollbar(left_frame, orient=tk.VERTICAL, command=self.code_text.yview)
        code_x = ttk.Scrollbar(left_frame, orient=tk.HORIZONTAL, command=self.code_text.xview)
        self.code_text.configure(yscrollcommand=code_y.set, xscrollcommand=code_x.set)
        self.code_text.tag_configure("highlight", background="#ffe066", foreground="#000000")
        self.code_text.configure(state=tk.DISABLED)

        code_y.pack(side=tk.RIGHT, fill=tk.Y)
        code_x.pack(side=tk.BOTTOM, fill=tk.X)
        self.code_text.pack(fill=tk.BOTH, expand=True)
        paned.add(left_frame, weight=1)

        # Right pane: Notebook with Tokens, Syntax Tree, Syntax Errors
        notebook = ttk.Notebook(paned)
        paned.add(notebook, weight=1)

        # Tokens tab
        tok_frame = ttk.Frame(notebook, padding=4)
        self.token_tree = ttk.Treeview(
            tok_frame, columns=("type", "loc", "text"), show="headings", selectmode="browse"
        )
        self.token_tree.heading("type", text="Type")
        self.token_tree.heading("loc", text="Line:Col")
        self.token_tree.heading("text", text="Text")
        self.token_tree.column("type", width=110, anchor=tk.W)
        self.token_tree.column("loc", width=110, anchor=tk.W)
        self.token_tree.column("text", width=280, anchor=tk.W)
        tok_y = ttk.Scrollbar(tok_frame, orient=tk.VERTICAL, command=self.token_tree.yview)
        self.token_tree.configure(yscrollcommand=tok_y.set)
        self.token_tree.bind("<<TreeviewSelect>>", self._on_token_select)
        tok_y.pack(side=tk.RIGHT, fill=tk.Y)
        self.token_tree.pack(fill=tk.BOTH, expand=True)
        notebook.add(tok_frame, text="Token Table")

        # Syntax Tree tab
        tree_frame = ttk.Frame(notebook, padding=4)
        self.syntax_tree_text = tk.Text(tree_frame, wrap=tk.NONE, font=("Consolas", 10))
        tree_y = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.syntax_tree_text.yview)
        tree_x = ttk.Scrollbar(tree_frame, orient=tk.HORIZONTAL, command=self.syntax_tree_text.xview)
        self.syntax_tree_text.configure(yscrollcommand=tree_y.set, xscrollcommand=tree_x.set)
        self.syntax_tree_text.configure(state=tk.DISABLED)
        tree_y.pack(side=tk.RIGHT, fill=tk.Y)
        tree_x.pack(side=tk.BOTTOM, fill=tk.X)
        self.syntax_tree_text.pack(fill=tk.BOTH, expand=True)
        notebook.add(tree_frame, text="Syntax Tree")

        # Syntax Errors tab
        err_frame = ttk.Frame(notebook, padding=4)
        self.error_tree = ttk.Treeview(
            err_frame, columns=("kind", "loc", "expected"), show="headings", selectmode="browse"
        )
        self.error_tree.heading("kind", text="Kind")
        self.error_tree.heading("loc", text="Line:Col")
        self.error_tree.heading("expected", text="Expected / Detail")
        self.error_tree.column("kind", width=90, anchor=tk.W)
        self.error_tree.column("loc", width=90, anchor=tk.W)
        self.error_tree.column("expected", width=320, anchor=tk.W)
        err_y = ttk.Scrollbar(err_frame, orient=tk.VERTICAL, command=self.error_tree.yview)
        self.error_tree.configure(yscrollcommand=err_y.set)
        err_y.pack(side=tk.RIGHT, fill=tk.Y)
        self.error_tree.pack(fill=tk.BOTH, expand=True)
        notebook.add(err_frame, text="Syntax Errors")

        # Symbols tab
        sym_frame = ttk.Frame(notebook, padding=4)
        self.symbol_tree = ttk.Treeview(
            sym_frame,
            columns=("name", "kind", "scope", "def", "used"),
            show="headings",
            selectmode="browse",
        )
        self.symbol_tree.heading("name", text="Name")
        self.symbol_tree.heading("kind", text="Kind")
        self.symbol_tree.heading("scope", text="Scope")
        self.symbol_tree.heading("def", text="Defined")
        self.symbol_tree.heading("used", text="Used Lines")
        self.symbol_tree.column("name", width=110, anchor=tk.W)
        self.symbol_tree.column("kind", width=85, anchor=tk.W)
        self.symbol_tree.column("scope", width=100, anchor=tk.W)
        self.symbol_tree.column("def", width=75, anchor=tk.W)
        self.symbol_tree.column("used", width=130, anchor=tk.W)
        sym_y = ttk.Scrollbar(sym_frame, orient=tk.VERTICAL, command=self.symbol_tree.yview)
        self.symbol_tree.configure(yscrollcommand=sym_y.set)
        self.symbol_tree.bind("<<TreeviewSelect>>", self._on_symbol_select)
        sym_y.pack(side=tk.RIGHT, fill=tk.Y)
        self.symbol_tree.pack(fill=tk.BOTH, expand=True)
        notebook.add(sym_frame, text="Symbols")

        # Warnings tab
        warn_frame = ttk.Frame(notebook, padding=4)
        self.warning_tree = ttk.Treeview(
            warn_frame,
            columns=("kind", "loc", "message"),
            show="headings",
            selectmode="browse",
        )
        self.warning_tree.heading("kind", text="Kind")
        self.warning_tree.heading("loc", text="Line:Col")
        self.warning_tree.heading("message", text="Message")
        self.warning_tree.column("kind", width=110, anchor=tk.W)
        self.warning_tree.column("loc", width=75, anchor=tk.W)
        self.warning_tree.column("message", width=315, anchor=tk.W)
        warn_y = ttk.Scrollbar(warn_frame, orient=tk.VERTICAL, command=self.warning_tree.yview)
        self.warning_tree.configure(yscrollcommand=warn_y.set)
        self.warning_tree.bind("<<TreeviewSelect>>", self._on_warning_select)
        warn_y.pack(side=tk.RIGHT, fill=tk.Y)
        self.warning_tree.pack(fill=tk.BOTH, expand=True)
        notebook.add(warn_frame, text="Warnings")

    def reload_windows(self) -> None:
        self._windows = list_notepad_windows()
        labels = [f"[{i}] {w.title}" for i, w in enumerate(self._windows)]
        self.window_combo["values"] = labels
        if labels:
            self.window_combo.current(0)
            self.status_var.set(f"Found {len(labels)} open Notepad window(s).")
        else:
            self.window_var.set("")
            self.status_var.set("No open Notepad windows found.")

    def _clear_results(self) -> None:
        self._last_result = None
        self._token_by_iid.clear()
        self._symbol_by_iid.clear()
        self._warning_by_iid.clear()

        self.code_text.configure(state=tk.NORMAL)
        self.code_text.delete("1.0", tk.END)
        self.code_text.configure(state=tk.DISABLED)

        self.token_tree.delete(*self.token_tree.get_children())
        self.error_tree.delete(*self.error_tree.get_children())
        self.symbol_tree.delete(*self.symbol_tree.get_children())
        self.warning_tree.delete(*self.warning_tree.get_children())

        self.syntax_tree_text.configure(state=tk.NORMAL)
        self.syntax_tree_text.delete("1.0", tk.END)
        self.syntax_tree_text.configure(state=tk.DISABLED)

    def _resolve_language(self, title: str) -> Optional[SupportedLanguage]:
        choice = self.lang_var.get()
        if choice == "Auto":
            return detect_language_from_title(title)
        return SupportedLanguage(choice.lower())

    def _on_source_change(self, _event: Optional[tk.Event] = None) -> None:
        self.stop_watching()
        if self.source_var.get() == "VS Code":
            self.window_combo.configure(state=tk.DISABLED)
            self.reload_btn.configure(state=tk.DISABLED)
            self.start_btn.configure(state=tk.DISABLED)
            self.status_var.set(
                "Source: VS Code. Run 'Screen Parser: Send Current File' in VS Code, then click Refresh."
            )
        else:
            self.window_combo.configure(state="readonly")
            self.reload_btn.configure(state=tk.NORMAL)
            self.start_btn.configure(state=tk.NORMAL)
            self.reload_windows()

    def _on_close(self) -> None:
        self.stop_watching()
        self.root.destroy()

    def start_watching(self) -> None:
        if self.source_var.get() != "Notepad":
            self.status_var.set("Live watching is supported for Notepad + Python only.")
            return
        idx = self.window_combo.current()
        if idx < 0 or idx >= len(self._windows):
            self._clear_results()
            self.status_var.set("Error: No Notepad window selected. Click Reload Windows.")
            return
        win = self._windows[idx]
        lang_mode = self.lang_var.get()
        if lang_mode == "Auto":
            detected = detect_language_from_title(win.title)
            if detected != SupportedLanguage.PYTHON:
                self._clear_results()
                self.status_var.set(
                    f"Live watch supports Python only ({win.title!r}). "
                    "Open a .py file or set Language to Python."
                )
                return
        elif lang_mode != "Python":
            self.status_var.set("Live watch supports Python only. Set Language to Auto or Python.")
            return

        self.stop_watching()
        self._watch_generation += 1
        gen = self._watch_generation
        self._last_valid_tree = None
        self._last_valid_title_key = normalize_notepad_title(win.title)
        self._tree_is_out_of_date = False

        self._watcher = LiveWatcher(
            handle=win.handle,
            language_mode=lang_mode,
            generation=gen,
            on_update=self._on_watch_update_bg,
            on_stop=self._on_watch_stop_bg,
        )
        self._watcher.start()
        self.start_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)
        self.status_var.set(f"Watching {win.title} (Python)...")

    def stop_watching(self, status_message: Optional[str] = None) -> None:
        self._watch_generation += 1
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher = None
        with self._pending_lock:
            self._pending_update = None
            self._ui_apply_scheduled = False
        if self.source_var.get() == "Notepad":
            self.start_btn.configure(state=tk.NORMAL)
        self.stop_btn.configure(state=tk.DISABLED)
        if status_message:
            self.status_var.set(status_message)

    def _on_watch_update_bg(self, update: WatchUpdate) -> None:
        if update.generation != self._watch_generation:
            return
        with self._pending_lock:
            # Latest-only slot: never let UI updates pile up.
            self._pending_update = update
            if not self._ui_apply_scheduled:
                self._ui_apply_scheduled = True
                self.root.after(0, self._apply_pending_update)

    def _on_watch_stop_bg(self, reason: str, generation: int) -> None:
        if generation != self._watch_generation:
            return
        self.root.after(0, lambda: self._handle_watch_stop(reason, generation))

    def _handle_watch_stop(self, reason: str, generation: int) -> None:
        if generation != self._watch_generation:
            return
        self.stop_watching(status_message=reason)

    def _apply_pending_update(self) -> None:
        with self._pending_lock:
            update = self._pending_update
            self._pending_update = None
            self._ui_apply_scheduled = False
        if update is None or update.generation != self._watch_generation:
            return

        t_ui_start = time.perf_counter()
        if update.tab_changed or (
            self._last_valid_title_key is not None
            and update.title_key != self._last_valid_title_key
        ):
            self._last_valid_tree = None
        self._last_valid_title_key = update.title_key

        if not update.result.has_errors:
            self._last_valid_tree = update.result.syntax_tree
            self._tree_is_out_of_date = False
        else:
            self._tree_is_out_of_date = self._last_valid_tree is not None

        self._populate_results(
            update.text,
            update.result,
            "",
            symbol_result=update.symbol_result,
            preserve_scroll=True,
        )
        ui_ms = (time.perf_counter() - t_ui_start) * 1000.0
        total_ms = update.poll_wait_ms + update.read_parse_ms + ui_ms
        tree_state = " (tree out of date)" if self._tree_is_out_of_date else ""
        self.status_var.set(
            f"Watching: {update.title} | ~{total_ms:.0f} ms "
            f"(read+parse {update.read_parse_ms:.0f} ms, ui {ui_ms:.0f} ms) | "
            f"Tokens: {len(update.result.tokens)} | "
            f"Errors: {len(update.result.syntax_errors)}{tree_state}"
        )

    def _populate_results(
        self,
        text: str,
        result: ParseResult,
        status_text: str,
        symbol_result=None,
        preserve_scroll: bool = False,
    ) -> None:
        self._last_result = result

        code_y = self.code_text.yview()[0] if preserve_scroll else 0.0
        code_x = self.code_text.xview()[0] if preserve_scroll else 0.0
        tok_y = self.token_tree.yview()[0] if preserve_scroll else 0.0
        sym_y = self.symbol_tree.yview()[0] if preserve_scroll else 0.0
        warn_y = self.warning_tree.yview()[0] if preserve_scroll else 0.0
        tree_y = self.syntax_tree_text.yview()[0] if preserve_scroll else 0.0

        # Captured text
        self.code_text.configure(state=tk.NORMAL)
        self.code_text.delete("1.0", tk.END)
        self.code_text.insert("1.0", text)
        self.code_text.configure(state=tk.DISABLED)
        if preserve_scroll:
            self.code_text.yview_moveto(code_y)
            self.code_text.xview_moveto(code_x)

        # Tokens
        self._token_by_iid.clear()
        self.token_tree.delete(*self.token_tree.get_children())
        for tok in result.tokens:
            loc = f"{tok.start_line}:{tok.start_col}-{tok.end_line}:{tok.end_col}"
            iid = self.token_tree.insert("", tk.END, values=(tok.token_type.value, loc, repr(tok.text)))
            self._token_by_iid[iid] = tok
        if preserve_scroll:
            self.token_tree.yview_moveto(tok_y)

        # Syntax errors
        self.error_tree.delete(*self.error_tree.get_children())
        for err in result.syntax_errors:
            self.error_tree.insert("", tk.END, values=(err.kind, f"{err.line}:{err.col}", err.expected))

        # Symbols & Warnings (Python only)
        self._symbol_by_iid.clear()
        self._warning_by_iid.clear()
        self.symbol_tree.delete(*self.symbol_tree.get_children())
        self.warning_tree.delete(*self.warning_tree.get_children())
        sym_res = symbol_result if symbol_result is not None else build_symbol_table(result)
        if sym_res is None:
            self.symbol_tree.insert("", tk.END, values=("Not supported yet", "", "", "", ""))
            self.warning_tree.insert("", tk.END, values=("", "", "Not supported yet"))
        else:
            for sym in sym_res.symbols:
                used_str = ", ".join(str(ln) for ln in sym.used_lines)
                iid = self.symbol_tree.insert(
                    "",
                    tk.END,
                    values=(sym.name, sym.kind, sym.scope, f"{sym.def_line}:{sym.def_col}", used_str),
                )
                self._symbol_by_iid[iid] = sym
            for warn in sym_res.warnings + check_types(result, sym_res):
                iid = self.warning_tree.insert(
                    "",
                    tk.END,
                    values=(warn.kind, f"{warn.line}:{warn.col}", warn.message),
                )
                self._warning_by_iid[iid] = warn
        if preserve_scroll:
            self.symbol_tree.yview_moveto(sym_y)
            self.warning_tree.yview_moveto(warn_y)

        # Syntax tree
        self._update_syntax_tree_view()
        if preserve_scroll:
            self.syntax_tree_text.yview_moveto(tree_y)
        if status_text:
            self.status_var.set(status_text)

    def refresh(self) -> None:
        if self.source_var.get() == "VS Code":
            self._refresh_vscode()
            return

        idx = self.window_combo.current()
        if idx < 0 or idx >= len(self._windows):
            self._clear_results()
            self.status_var.set("Error: No Notepad window selected. Click Reload Windows.")
            return

        win = self._windows[idx]
        lang = self._resolve_language(win.title)
        if lang is None:
            self._clear_results()
            self.status_var.set(
                f"Cannot detect language from {win.title!r}. Choose Python, C, or Java."
            )
            return

        try:
            text = read_notepad_text(win.handle)
        except Exception as exc:
            self._clear_results()
            self.status_var.set(f"Error reading Notepad window: {exc}")
            return

        result = parse_code(text, lang)
        self._populate_results(
            text,
            result,
            f"{win.title} | Language: {lang.value} | "
            f"Tokens: {len(result.tokens)} | Syntax errors: {len(result.syntax_errors)}",
        )

    def _refresh_vscode(self) -> None:
        try:
            snapshot = read_vscode_snapshot()
        except Exception as exc:
            self._clear_results()
            self.status_var.set(f"Error reading VS Code snapshot: {exc}")
            return

        time_info = format_snapshot_time_and_age(snapshot.timestamp_iso)
        choice = self.lang_var.get()
        if choice == "Auto":
            lang = map_vscode_language(snapshot.language_id)
            if lang is None:
                self._clear_results()
                self.status_var.set(
                    f"VS Code: {snapshot.file_name} | Sent: {time_info} | "
                    f"Language {snapshot.language_id!r} is unsupported. "
                    "Choose Python, C, or Java manually."
                )
                return
        else:
            lang = SupportedLanguage(choice.lower())

        dirty_label = "Yes" if snapshot.is_dirty else "No"
        result = parse_code(snapshot.text, lang)
        self._populate_results(
            snapshot.text,
            result,
            f"VS Code: {snapshot.file_name} | Unsaved changes: {dirty_label} | Sent: {time_info} | "
            f"Language: {lang.value} | Tokens: {len(result.tokens)} | "
            f"Syntax errors: {len(result.syntax_errors)}",
        )

    def _update_syntax_tree_view(self) -> None:
        self.syntax_tree_text.configure(state=tk.NORMAL)
        self.syntax_tree_text.delete("1.0", tk.END)
        tree_to_show = None
        prefix = ""
        if self._tree_is_out_of_date and self._last_valid_tree is not None:
            tree_to_show = self._last_valid_tree
            prefix = "[OUT OF DATE - showing last valid syntax tree]\n"
        elif self._last_result is not None:
            tree_to_show = self._last_result.syntax_tree
        if tree_to_show is not None:
            formatted = format_syntax_tree(
                tree_to_show,
                named_only=not self.full_tree_var.get(),
            )
            self.syntax_tree_text.insert("1.0", prefix + formatted)
        self.syntax_tree_text.configure(state=tk.DISABLED)

    def _highlight_range(self, start_line: int, start_col: int, end_line: int, end_col: int) -> None:
        start_idx = f"{start_line}.{start_col - 1}"
        end_idx = f"{end_line}.{end_col - 1}"
        self.code_text.tag_remove("highlight", "1.0", tk.END)
        self.code_text.tag_add("highlight", start_idx, end_idx)
        self.code_text.see(start_idx)

    def _on_token_select(self, _event: tk.Event) -> None:
        selected = self.token_tree.selection()
        if not selected:
            return
        tok = self._token_by_iid.get(selected[0])
        if tok is None:
            return
        self._highlight_range(tok.start_line, tok.start_col, tok.end_line, tok.end_col)

    def _on_symbol_select(self, _event: tk.Event) -> None:
        selected = self.symbol_tree.selection()
        if not selected:
            return
        sym = self._symbol_by_iid.get(selected[0])
        if sym is None:
            return
        self._highlight_range(sym.def_line, sym.def_col, sym.end_line, sym.end_col)

    def _on_warning_select(self, _event: tk.Event) -> None:
        selected = self.warning_tree.selection()
        if not selected:
            return
        warn = self._warning_by_iid.get(selected[0])
        if warn is None:
            return
        self._highlight_range(warn.line, warn.col, warn.end_line, warn.end_col)


def run_app() -> None:
    root = tk.Tk()
    ScreenCodeParserApp(root)
    root.mainloop()


if __name__ == "__main__":
    run_app()
