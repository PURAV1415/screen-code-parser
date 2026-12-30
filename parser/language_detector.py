"""Detect programming language from Notepad window title / file extension."""

from __future__ import annotations

import re
from enum import Enum
from typing import Optional


class SupportedLanguage(str, Enum):
    PYTHON = "python"
    C = "c"
    JAVA = "java"


_EXT_MAP = {
    ".py": SupportedLanguage.PYTHON,
    ".c": SupportedLanguage.C,
    ".h": SupportedLanguage.C,
    ".java": SupportedLanguage.JAVA,
}

_EXT_PATTERN = re.compile(r"(\.[a-zA-Z0-9]+)(?:\s*[-–—]\s*Notepad|\s*\*?$|\s+)")


def detect_language_from_title(title: str) -> Optional[SupportedLanguage]:
    """Infer language from a Notepad window title (e.g. 'main.py - Notepad').

    Returns None if the title is untitled or has an unknown extension.
    """
    if not title:
        return None
    lower = title.lower()
    # Check common Notepad title formats: "*file.py - Notepad", "file.py - Notepad", "file.py"
    for ext, lang in _EXT_MAP.items():
        if re.search(rf"{re.escape(ext)}(?:\b|\s|[-–—*]|$)", lower):
            return lang
    return None
