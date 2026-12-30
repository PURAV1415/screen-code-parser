"""Headless Python helper that streams live Notepad structure model JSON over stdout.

Protocol (NDJSON, UTF-8, stdout ONLY; logs go to stderr):
  {"type": "status", "message": "..."}
  {"type": "model", "title": "...", "tab_changed": bool, "model": {...}}
  {"type": "error", "message": "..."}
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from typing import Any, Dict, Optional

# Ensure stdout/stderr are UTF-8 and line-buffered so the Tauri host gets JSON cleanly.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)

from parser import StructureModelTracker
from reader.live_watcher import LiveWatcher, WatchUpdate
from reader.notepad_reader import list_notepad_windows

_stdout_lock = threading.Lock()


def _emit(payload: Dict[str, Any]) -> None:
    line = json.dumps(payload, ensure_ascii=False)
    with _stdout_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def _log(msg: str) -> None:
    sys.stderr.write(f"[diagram_helper] {msg}\n")
    sys.stderr.flush()


def _find_handle(explicit_handle: Optional[int]) -> Optional[int]:
    if explicit_handle is not None:
        return explicit_handle
    windows = list_notepad_windows()
    if not windows:
        return None
    return windows[0].handle


def main() -> int:
    parser = argparse.ArgumentParser(description="Live Notepad structure model JSON helper.")
    parser.add_argument("--list-windows", action="store_true", help="Print open Notepad windows as JSON and exit.")
    parser.add_argument("--handle", type=int, default=None, help="Specific Notepad HWND to watch.")
    parser.add_argument(
        "--mode",
        choices=("Auto", "Python"),
        default="Auto",
        help="Language mode for LiveWatcher (default: Auto).",
    )
    args = parser.parse_args()

    if args.list_windows:
        windows = [{"handle": w.handle, "title": w.title} for w in list_notepad_windows()]
        _emit({"type": "windows", "windows": windows})
        return 0

    stop_event = threading.Event()
    tracker = StructureModelTracker()

    def _watch_stdin() -> None:
        try:
            for _ in sys.stdin:
                pass
        except Exception:
            pass
        _log("stdin closed; shutting down.")
        stop_event.set()

    stdin_thread = threading.Thread(target=_watch_stdin, daemon=True)
    stdin_thread.start()

    handle = _find_handle(args.handle)
    while handle is None and not stop_event.is_set():
        _emit({"type": "status", "message": "Waiting for an open Notepad window..."})
        stop_event.wait(1.0)
        handle = _find_handle(args.handle)

    if stop_event.is_set() or handle is None:
        return 0

    _log(f"Attaching to Notepad HWND={handle} (mode={args.mode})")
    _emit({"type": "status", "message": f"Watching Notepad window (HWND {handle})..."})

    def on_update(update: WatchUpdate) -> None:
        if update.tab_changed:
            tracker.reset()
        model = tracker.update(update.result)
        _emit(
            {
                "type": "model",
                "title": update.title,
                "tab_changed": update.tab_changed,
                "model": model.to_dict(),
            }
        )

    def on_stop(reason: str, _generation: int) -> None:
        _log(f"Watcher stopped: {reason}")
        _emit({"type": "error", "message": reason})
        stop_event.set()

    watcher = LiveWatcher(
        handle=handle,
        language_mode=args.mode,
        generation=1,
        on_update=on_update,
        on_stop=on_stop,
    )
    watcher.start()

    try:
        while not stop_event.is_set():
            time.sleep(0.1)
    except KeyboardInterrupt:
        _log("Interrupted; shutting down.")
    finally:
        watcher.stop()
        _log("Exited cleanly.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
