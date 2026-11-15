"""Exclude failed and private exchanges from prompts and rolling memory."""
from __future__ import annotations
from pipeline.generation.grounding_notices import MISSING_CITATIONS_NOTICE

_FAILURE_PREFIXES = (
    "sorry, i encountered an error",
    "i'm having trouble retrieving information",
    "i'm having trouble reaching the student records",
    "i'm experiencing a temporary connection",
    "your question and the retrieved context together exceed",
    "something went wrong while processing your request",
)


def is_failed_reply(text: str) -> bool:
    return text.strip().lower().startswith(_FAILURE_PREFIXES)


def is_unverified_reply(text: str) -> bool:
    return MISSING_CITATIONS_NOTICE in text


def safe_history(history: list[dict] | None) -> tuple[list[dict], list[int]]:
    """Return safe exchanges and their positions in the original transcript."""
    groups: list[list[tuple[int, dict]]] = []
    for index, turn in enumerate(history or []):
        if turn.get("role") not in {"user", "assistant"}:
            continue
        if turn.get("role") == "user" or not groups:
            groups.append([])
        groups[-1].append((index, turn))
    kept = []
    for group in groups:
        if any(
            turn.get("is_error") or turn.get("is_personal_data")
            or str(turn.get("content", "")).startswith("[Personal data")
            or (turn.get("role") == "assistant"
                and (is_failed_reply(str(turn.get("content", "")))
                     or is_unverified_reply(str(turn.get("content", "")))))
            for _, turn in group
        ):
            continue
        kept.extend((index, turn) for index, turn in group if turn.get("content"))
    return [turn for _, turn in kept], [index for index, _ in kept]
