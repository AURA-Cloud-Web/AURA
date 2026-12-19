"""Deterministic conservative envelope and context token estimates."""
from __future__ import annotations

import json
from .config import CHARS_PER_TOKEN, DEMAND_CAPS, demand_caps
from .schemas import ContextDemand


def estimate_tokens(value: str | dict | list) -> int:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return (len(text) + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN


def effective_budget(demand: ContextDemand, available_tokens: int) -> int:
    return max(0, min(demand_caps().get(demand.value, DEMAND_CAPS["uncertain"]), available_tokens))


def truncate_excerpt(text: str, budget_tokens: int) -> str | None:
    max_chars = max(0, budget_tokens * CHARS_PER_TOKEN - 12)
    if max_chars < 40 or len(text) <= max_chars:
        return text if estimate_tokens(text) <= budget_tokens else None
    cut = text[:max_chars]
    boundary = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "), cut.rfind("\n"))
    if boundary >= max_chars // 2:
        cut = cut[:boundary + 1]
    else:
        boundary = cut.rfind(" ")
        if boundary < max_chars // 2:
            return None
        cut = cut[:boundary]
    excerpt = cut.rstrip() + " …[truncated]"
    return excerpt if estimate_tokens(excerpt) <= budget_tokens else None
