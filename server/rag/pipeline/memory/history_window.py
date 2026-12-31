"""The same bounded conversational context for every prompt consumer."""
from __future__ import annotations

import os
import re
from pipeline.memory.history_hygiene import safe_history

_DATA_PERIOD_LINE_RE = re.compile(r"^[^\S\n]*Data period:.*$", re.MULTILINE)


def _positive_env(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, ""))
        return value if value > 0 else default
    except ValueError:
        return default


def history_messages(history: list[dict] | None) -> list[dict]:
    """Retain recent references; earlier answers are context, never evidence."""
    turns = min(_positive_env("AURA_HISTORY_TURNS", 6), 20)
    assistant_chars = _positive_env("AURA_HISTORY_ASSISTANT_CHARS", 8000)
    messages = []
    clean, _ = safe_history(history)
    for turn in clean[-turns:]:
        role = turn.get("role")
        content = str(turn.get("content") or "")
        if role not in ("user", "assistant") or not content.strip():
            continue
        if role == "assistant":
            content = _DATA_PERIOD_LINE_RE.sub("", content).strip()
            if len(content) > assistant_chars:
                content = content[:assistant_chars].rstrip() + " ..."
        if content.strip():
            messages.append({"role": role, "content": content})
    # Gemini requires a user turn first; don't send an orphaned answer.
    while messages and messages[0]["role"] == "assistant":
        messages.pop(0)
    return messages
