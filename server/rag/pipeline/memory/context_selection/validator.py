"""Validate output source integrity and enforce fail-closed fallbacks."""
from __future__ import annotations

from dataclasses import replace
from .schemas import ContextStatus, SelectedContext


def validate_output(context: SelectedContext, *, allowed_indices: set[int], allowed_summary_indices: set[int],
                    expected_thread_id: str | None) -> tuple[bool, tuple[str, ...]]:
    errors = []
    for turn in context.selected_turns:
        if turn.turn_index not in allowed_indices:
            errors.append("selected_turn_missing_from_validated_pool")
        if turn.role not in {"user", "assistant"} or not turn.content.strip():
            errors.append("invalid_selected_turn")
        if turn.source not in {"client_history", "server_history"}:
            errors.append("selected_turn_source_not_permitted")
        if turn.trust not in {"untrusted_client_hint", "authenticated_client_context", "server_verified"}:
            errors.append("selected_turn_provenance_invalid")
        if turn.thread_id != expected_thread_id:
            errors.append("selected_turn_thread_scope_mismatch")
    for entry in context.summary_entries:
        if entry.entry_index not in allowed_summary_indices:
            errors.append("selected_summary_missing_from_validated_pool")
    if context.estimated_tokens > context.token_budget:
        errors.append("serialized_context_exceeds_budget")
    return not errors, tuple(errors)


def fail_closed(context: SelectedContext, errors: tuple[str, ...]) -> SelectedContext:
    return replace(context, status=ContextStatus.DEGRADED, selected_turns=(), summary_entries=(),
                   conversation=(), conversation_summary=(),
                   academic_scope=(), preference_hints=(), estimated_tokens=0,
                   degraded=True, diagnostics=tuple(sorted(set((*context.diagnostics, *errors, "validated_empty_fallback")))))
