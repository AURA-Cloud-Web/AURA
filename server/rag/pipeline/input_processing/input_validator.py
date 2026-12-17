"""Structural and size validation before any text processing."""
from __future__ import annotations

from collections.abc import Mapping
from .schemas import InputEnvelope, InputValidationError

MAX_QUERY_CHARS = 2_000
MAX_HISTORY_TURNS = 20
MAX_HISTORY_CHARS = 20_000
MAX_TOTAL_HISTORY_CHARS = 40_000
MAX_SUMMARY_CHARS = 20_000
MAX_ACTION_CHARS = 2_000


def validate_input(value: InputEnvelope | Mapping) -> InputEnvelope:
    if isinstance(value, InputEnvelope):
        envelope = value
    elif isinstance(value, Mapping):
        envelope = InputEnvelope(
            query=value.get("query", ""),
            history=tuple(value.get("history") or ()),
            summary=value.get("summary"),
            identity_context=value.get("identity_context"),
            calendar_action=value.get("calendar_action"),
        )
    else:
        raise InputValidationError("input must be an InputEnvelope or mapping")
    if not isinstance(envelope.query, str) or not envelope.query.strip():
        raise InputValidationError("query must be a non-empty string")
    if len(envelope.query) > MAX_QUERY_CHARS:
        raise InputValidationError(f"query exceeds {MAX_QUERY_CHARS} characters")
    if not isinstance(envelope.history, (tuple, list)) or len(envelope.history) > MAX_HISTORY_TURNS:
        raise InputValidationError(f"history must contain at most {MAX_HISTORY_TURNS} turns")
    for i, turn in enumerate(envelope.history):
        if not isinstance(turn, Mapping) or not isinstance(turn.get("role"), str) or not isinstance(turn.get("content"), str):
            raise InputValidationError(f"history[{i}] requires string role and content")
        if len(turn["content"]) > MAX_HISTORY_CHARS:
            raise InputValidationError(f"history[{i}] exceeds {MAX_HISTORY_CHARS} characters")
    if sum(len(turn["content"]) for turn in envelope.history) > MAX_TOTAL_HISTORY_CHARS:
        raise InputValidationError(f"combined history exceeds {MAX_TOTAL_HISTORY_CHARS} characters")
    if envelope.summary is not None and (not isinstance(envelope.summary, str) or len(envelope.summary) > MAX_SUMMARY_CHARS):
        raise InputValidationError(f"summary must be a string of at most {MAX_SUMMARY_CHARS} characters")
    if envelope.identity_context is not None and not isinstance(envelope.identity_context, Mapping):
        raise InputValidationError("identity_context must be a mapping")
    if envelope.calendar_action is not None:
        if not isinstance(envelope.calendar_action, Mapping):
            raise InputValidationError("calendar_action must be a mapping")
        if len(str(envelope.calendar_action)) > MAX_ACTION_CHARS:
            raise InputValidationError(f"calendar_action exceeds {MAX_ACTION_CHARS} characters")
    return InputEnvelope(
        query=envelope.query,
        history=tuple(dict(turn) for turn in envelope.history),
        summary=envelope.summary,
        identity_context=dict(envelope.identity_context) if envelope.identity_context is not None else None,
        calendar_action=dict(envelope.calendar_action) if envelope.calendar_action is not None else None,
    )
