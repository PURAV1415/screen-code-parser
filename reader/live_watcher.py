"""Background live watcher for Windows Notepad (Python only)."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import uiautomation as auto

from parser import ParseResult, SupportedLanguage, SymbolTableResult, build_symbol_table, detect_language_from_title, parse_code
from .notepad_reader import read_notepad_text


def normalize_notepad_title(title: str) -> str:
    """Normalize a Notepad title so the leading '*' unsaved marker is ignored."""
    cleaned = (title or "").strip()
    if cleaned.startswith("*"):
        cleaned = cleaned[1:].lstrip()
    return cleaned


@dataclass(frozen=True)
class WatchUpdate:
    generation: int
    title: str
    title_key: str
    tab_changed: bool
    text: str
    result: ParseResult
    symbol_result: Optional[SymbolTableResult]
    poll_wait_ms: float
    read_parse_ms: float


class LiveWatcher:
    """Polls a single Notepad window handle on a background thread.

    Re-parses only when text changes and never lets UI updates pile up.
    """

    def __init__(
        self,
        handle: int,
        language_mode: str,
        generation: int,
        on_update: Callable[[WatchUpdate], None],
        on_stop: Callable[[str, int], None],
        poll_interval: float = 0.08,
        max_read_retries: int = 3,
        read_fn: Optional[Callable[[int], str]] = None,
        title_fn: Optional[Callable[[int], Optional[str]]] = None,
    ) -> None:
        self.handle = handle
        self.language_mode = language_mode  # "Auto" or "Python"
        self.generation = generation
        self._on_update = on_update
        self._on_stop = on_stop
        self.poll_interval = poll_interval
        self.max_read_retries = max_read_retries
        self._read_fn = read_fn or read_notepad_text
        self._title_fn = title_fn or _get_window_title

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        # Initialize COM/UI Automation inside the watcher thread.
        with auto.UIAutomationInitializerInThread():
            last_text: Optional[str] = None
            last_title_key: Optional[str] = None
            consecutive_failures = 0

            while not self._stop_event.is_set():
                loop_start = time.perf_counter()

                title = self._title_fn(self.handle)
                if title is None:
                    consecutive_failures += 1
                    if consecutive_failures >= self.max_read_retries:
                        self._on_stop("Notepad window was closed or became unavailable.", self.generation)
                        return
                    self._stop_event.wait(self.poll_interval)
                    continue

                if self.language_mode == "Auto":
                    detected = detect_language_from_title(title)
                    if detected != SupportedLanguage.PYTHON:
                        self._on_stop(
                            f"Stopped watching: active tab {title!r} is not a Python file.",
                            self.generation,
                        )
                        return

                try:
                    t0 = time.perf_counter()
                    text = self._read_fn(self.handle)
                except Exception as exc:
                    consecutive_failures += 1
                    if consecutive_failures >= self.max_read_retries:
                        self._on_stop(f"Stopped watching: failed to read window ({exc}).", self.generation)
                        return
                    self._stop_event.wait(self.poll_interval)
                    continue

                consecutive_failures = 0
                title_key = normalize_notepad_title(title)
                tab_changed = last_title_key is not None and title_key != last_title_key

                if text != last_text or tab_changed:
                    result = parse_code(text, SupportedLanguage.PYTHON)
                    sym_res = build_symbol_table(result)
                    read_parse_ms = (time.perf_counter() - t0) * 1000.0
                    # Estimate average polling wait as half the poll interval.
                    poll_wait_ms = (self.poll_interval * 1000.0) / 2.0

                    last_text = text
                    last_title_key = title_key

                    if not self._stop_event.is_set():
                        self._on_update(
                            WatchUpdate(
                                generation=self.generation,
                                title=title,
                                title_key=title_key,
                                tab_changed=tab_changed,
                                text=text,
                                result=result,
                                symbol_result=sym_res,
                                poll_wait_ms=poll_wait_ms,
                                read_parse_ms=read_parse_ms,
                            )
                        )

                elapsed = time.perf_counter() - loop_start
                sleep_for = max(0.0, self.poll_interval - elapsed)
                self._stop_event.wait(sleep_for)


def _get_window_title(handle: int) -> Optional[str]:
    try:
        ctrl = auto.ControlFromHandle(handle)
        if ctrl is None or not ctrl.Exists(0, 0):
            return None
        return ctrl.Name or ""
    except Exception:
        return None
