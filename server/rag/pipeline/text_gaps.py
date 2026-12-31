"""Shorten long gaps in what people type or paste, before any other step reads it."""
from __future__ import annotations

import re

# Zero-width characters are removed later on, which would join the gaps around them.
_GAP_CHARACTER = r"[\s\u200b\ufeff]"
_QUESTION_GAP = re.compile(_GAP_CHARACTER + "{2,}")
# Wide enough for the indentation of pasted code.
_HISTORY_GAP = re.compile(_GAP_CHARACTER + "{21,}")


def _shorter(gap: re.Match) -> str:
    return "\n" if "\n" in gap[0] else " "


def tidy_question(text):
    """One space or one line break between words, and none at the ends."""
    return _QUESTION_GAP.sub(_shorter, text).strip() if isinstance(text, str) else text


def limit_gaps(text):
    """Shorten only the very long gaps of an earlier message or summary."""
    return _HISTORY_GAP.sub(_shorter, text) if isinstance(text, str) else text
