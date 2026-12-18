"""Invariant checks for the immutable Node 4 output contract."""
from __future__ import annotations

from .schemas import PendingTaskStatus, PreCheckResult, PreCheckStatus, PrivacyStatus, RouteHint

_SUPPORTED_ACTIONS = frozenset({
    "cancel", "delete", "add", "move", "confirm", "reject", "sync", "unsync", "plan", "show", "tell",
    "exclude", "restrict", "require", "create", "schedule", "book", "shift", "reschedule",
    "change", "approve", "remove", "connect", "disconnect", "link", "email", "send", "share",
})


def validate_result(result: PreCheckResult) -> PreCheckResult:
    if result.llm_calls != 0:
        raise ValueError("Node 4 must not make LLM calls")
    if any(item.polarity != "affirmed" for item in result.action_candidates):
        raise ValueError("Only affirmed clauses may be action candidates")
    if any(item.polarity != "negated" for item in result.prohibited_actions):
        raise ValueError("Prohibited actions must preserve negated polarity")
    if any(item.action not in _SUPPORTED_ACTIONS for item in (*result.action_candidates, *result.prohibited_actions)):
        raise ValueError("Unsupported action enum in Node 4 result")
    if result.action_candidates and result.route_hint is RouteHint.CALENDAR_ACTION:
        if not result.requires_authorization:
            raise ValueError("Calendar action candidates must require downstream authorization")
    if result.pending_task_ref and result.pending_task_status is not PendingTaskStatus.VALID:
        raise ValueError("Pending task reference must be marked valid")
    if result.privacy_status is PrivacyStatus.RESTRICTED and (
        result.status is not PreCheckStatus.BLOCKED
        or result.action_candidates
        or result.requires_authorization
        or result.requires_confirmation
    ):
        raise ValueError("Restricted privacy result cannot contain eligible actions")
    return result
