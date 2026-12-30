"""Automated tests for LiveWatcher (Notepad + Python live updating)."""

from __future__ import annotations

import threading
import time

from reader.live_watcher import LiveWatcher, WatchUpdate, normalize_notepad_title


def test_normalize_title_ignores_unsaved_star_only() -> None:
    assert normalize_notepad_title("*main.py - Notepad") == "main.py - Notepad"
    assert normalize_notepad_title("main.py - Notepad") == "main.py - Notepad"
    assert normalize_notepad_title("other.py - Notepad") != normalize_notepad_title("main.py - Notepad")


def test_tab_change_between_py_files_sets_flag() -> None:
    titles = iter(["a.py - Notepad", "*a.py - Notepad", "b.py - Notepad"])
    texts = iter(["x = 1\n", "x = 2\n", "y = 3\n"])
    updates: list[WatchUpdate] = []
    done = threading.Event()

    def title_fn(_h: int):
        return next(titles, None)

    def read_fn(_h: int):
        return next(texts)

    def on_update(u: WatchUpdate) -> None:
        updates.append(u)
        if len(updates) == 3:
            done.set()

    watcher = LiveWatcher(
        handle=1,
        language_mode="Auto",
        generation=1,
        on_update=on_update,
        on_stop=lambda _r, _g: None,
        poll_interval=0.01,
        read_fn=read_fn,
        title_fn=title_fn,
    )
    watcher.start()
    assert done.wait(timeout=2.0)
    watcher.stop()

    assert updates[0].tab_changed is False
    assert updates[1].tab_changed is False  # '*' does not count as a file change
    assert updates[2].tab_changed is True   # a.py -> b.py counts as a file change


def test_retries_before_stopping_on_read_failure() -> None:
    attempts = 0
    stop_reason: list[str] = []
    stopped = threading.Event()

    def read_fn(_h: int) -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RuntimeError("transient error")
        return "x = 1\n"

    def on_update(_u: WatchUpdate) -> None:
        stopped.set()

    def on_stop(reason: str, _g: int) -> None:
        stop_reason.append(reason)
        stopped.set()

    watcher = LiveWatcher(
        handle=1,
        language_mode="Auto",
        generation=1,
        on_update=on_update,
        on_stop=on_stop,
        poll_interval=0.01,
        max_read_retries=3,
        read_fn=read_fn,
        title_fn=lambda _h: "demo.py - Notepad",
    )
    watcher.start()
    assert stopped.wait(timeout=2.0)
    watcher.stop()

    assert attempts >= 3
    assert stop_reason == []  # recovered on 3rd attempt without stopping


def test_stops_after_max_read_failures() -> None:
    stopped = threading.Event()
    reasons: list[str] = []

    watcher = LiveWatcher(
        handle=1,
        language_mode="Auto",
        generation=2,
        on_update=lambda _u: None,
        on_stop=lambda r, _g: (reasons.append(r), stopped.set()),
        poll_interval=0.01,
        max_read_retries=3,
        read_fn=lambda _h: (_ for _ in ()).throw(RuntimeError("boom")),
        title_fn=lambda _h: "demo.py - Notepad",
    )
    watcher.start()
    assert stopped.wait(timeout=2.0)
    watcher.stop()
    assert len(reasons) == 1
    assert "failed to read" in reasons[0].lower()


def test_stops_when_tab_switches_to_non_python() -> None:
    stopped = threading.Event()
    reasons: list[str] = []
    watcher = LiveWatcher(
        handle=1,
        language_mode="Auto",
        generation=3,
        on_update=lambda _u: None,
        on_stop=lambda r, _g: (reasons.append(r), stopped.set()),
        poll_interval=0.01,
        read_fn=lambda _h: "int x = 1;",
        title_fn=lambda _h: "main.c - Notepad",
    )
    watcher.start()
    assert stopped.wait(timeout=2.0)
    watcher.stop()
    assert reasons and "not a python file" in reasons[0].lower()
