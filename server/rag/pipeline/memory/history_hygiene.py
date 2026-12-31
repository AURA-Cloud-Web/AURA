"""Exclude failed and private exchanges from prompts and rolling memory."""
from __future__ import annotations
from pipeline.generation.grounding_notices import (
    MISSING_CITATIONS_NOTICE, UNSUPPORTED_FIGURES_NOTICE, is_incomplete_reply,
)

_FAILURE_PREFIXES = (
    "sorry, i encountered an error",
    "i'm sorry, i encountered an error",
    "i am sorry, i encountered an error",
    "an error occurred while processing",
    "unable to process your request",
    "i'm having trouble retrieving information",
    "i'm having trouble reaching the student records",
    "i'm experiencing a temporary connection",
    "your question and the retrieved context together exceed",
    "something went wrong while processing your request",
    "aura is busy, please try again",
)


def is_failed_reply(text: str) -> bool:
    return text.strip().lower().startswith(_FAILURE_PREFIXES)


def is_unverified_reply(text: str) -> bool:
    return (MISSING_CITATIONS_NOTICE in text or UNSUPPORTED_FIGURES_NOTICE in text
            or is_incomplete_reply(text))


def _exchange_groups(history: list[dict] | None) -> list[list[tuple[int, dict]]]:
    groups: list[list[tuple[int, dict]]] = []
    for index, turn in enumerate(history or []):
        if turn.get("role") not in {"user", "assistant"}:
            continue
        if turn.get("role") == "user" or not groups:
            groups.append([])
        groups[-1].append((index, turn))
    return groups


def _is_unsafe_turn(turn: dict, *, allow_personal: bool) -> bool:
    content = str(turn.get("content", ""))
    return bool(
        turn.get("is_error")
        or (not allow_personal and turn.get("is_personal_data"))
        or content.startswith("[Personal data")
        or (
            turn.get("role") == "assistant"
            and (is_failed_reply(content) or is_unverified_reply(content))
        )
    )


def safe_history(history: list[dict] | None) -> tuple[list[dict], list[int]]:
    """Return safe exchanges and their positions in the original transcript."""
    kept = []
    for group in _exchange_groups(history):
        if any(_is_unsafe_turn(turn, allow_personal=False) for _, turn in group):
            continue
        kept.extend((index, turn) for index, turn in group if turn.get("content"))
    return [turn for _, turn in kept], [index for index, _ in kept]


def session_tool_history(history: list[dict] | None, *, max_turns: int = 20) -> list[dict]:
    """Return valid live-session exchanges (including own personal turns) for timetable/calendar routing.

    Never includes failed/error turns, unverified notices, or `[Personal data ...]` placeholders.
    Returned dicts are normalized to `{role, content}` so private metadata is never mixed into public RAG.
    """
    kept: list[dict] = []
    for group in _exchange_groups(history):
        if any(_is_unsafe_turn(turn, allow_personal=True) for _, turn in group):
            continue
        for _, turn in group:
            content = turn.get("content")
            if isinstance(content, str) and content.strip():
                kept.append({"role": turn["role"], "content": content})
    return kept[-max_turns:] if max_turns > 0 else kept
