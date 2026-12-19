"""Stage 16.10: Response Directives (Node 17), Cache Eligibility (Node 18), and RecoveryResult Assembly."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .dependency_and_reconciliation import plan_stream_recovery
from .schemas import (
    CacheEligibility,
    EvidenceSufficiency,
    FailureEvent,
    FailureType,
    Recoverability,
    RecoveryAction,
    RecoveryAttempt,
    RecoveryDiagnostics,
    RecoveryInput,
    RecoveryResponseDirective,
    RecoveryResult,
    RecoveryStatus,
    RequirementRecoveryResult,
    RequirementRecoveryStatus,
    SideEffectStatus,
)


def compute_cache_eligibility(
    status: RecoveryStatus,
    requirement_results: Dict[str, RequirementRecoveryResult],
    failure_event: FailureEvent,
) -> CacheEligibility:
    """Determine Node 18 cache eligibility. Never cache failures, uncertain writes, or auth blocks."""
    if status in (
        RecoveryStatus.TERMINAL_FAILURE,
        RecoveryStatus.CANCELLED,
        RecoveryStatus.RECONCILIATION_PENDING,
        RecoveryStatus.CONFIRMATION_REQUIRED,
        RecoveryStatus.CLARIFICATION_REQUIRED,
        RecoveryStatus.POLICY_BLOCKED,
    ):
        return CacheEligibility.DO_NOT_CACHE

    if status == RecoveryStatus.PARTIALLY_RECOVERED:
        return CacheEligibility.DO_NOT_CACHE

    # Any uncertain side effect or incomplete enumeration must not be cached as authoritative
    for res in requirement_results.values():
        if res.side_effect_status == SideEffectStatus.DISPATCHED_UNCERTAIN:
            return CacheEligibility.DO_NOT_CACHE
        if res.evidence_sufficiency in (
            EvidenceSufficiency.SEARCH_BACKEND_FAILED,
            EvidenceSufficiency.ENUMERATION_TRUNCATED,
        ):
            return CacheEligibility.DO_NOT_CACHE

    if status == RecoveryStatus.RECOVERED_DEGRADED:
        return CacheEligibility.SHORT_TTL_ONLY

    if failure_event.failure_type == FailureType.CACHE_BACKEND_FAILURE:
        return CacheEligibility.DO_NOT_CACHE

    return CacheEligibility.ELIGIBLE


def build_recovery_directives(
    *,
    status: RecoveryStatus,
    failure_event: FailureEvent,
    requirement_results: Dict[str, RequirementRecoveryResult],
    recovery_input: RecoveryInput,
    reconciliation_guidance: Optional[str] = None,
) -> RecoveryResponseDirective:
    """Build privacy-safe, user-appropriate directives for Node 17 response synthesis."""
    preserved = [
        rid
        for rid, r in requirement_results.items()
        if r.status
        in (
            RequirementRecoveryStatus.SUCCEEDED_BEFORE_FAILURE,
            RequirementRecoveryStatus.RECOVERED,
            RequirementRecoveryStatus.RECOVERED_DEGRADED,
        )
    ]
    missing = [rid for rid in requirement_results if rid not in set(preserved)]
    degraded = any(r.degraded for r in requirement_results.values()) or (
        status == RecoveryStatus.RECOVERED_DEGRADED
    )
    incomplete_enum = any(
        r.evidence_sufficiency == EvidenceSufficiency.ENUMERATION_TRUNCATED
        for r in requirement_results.values()
    ) or failure_event.failure_type == FailureType.ENUMERATION_INCOMPLETE
    uncertain_se = any(
        r.side_effect_status == SideEffectStatus.DISPATCHED_UNCERTAIN
        for r in requirement_results.values()
    ) or status == RecoveryStatus.RECONCILIATION_PENDING

    stream_plan = plan_stream_recovery(
        stream_started=recovery_input.stream_started,
        stream_tokens_emitted=recovery_input.stream_tokens_emitted,
        recovered=(status in (RecoveryStatus.RECOVERED, RecoveryStatus.RECOVERED_DEGRADED)),
    )

    if status == RecoveryStatus.CANCELLED:
        return RecoveryResponseDirective(
            mode="cancelled",
            user_safe_notice="The request was cancelled.",
            missing_requirement_ids=missing,
            preserved_requirement_ids=preserved,
            streaming_correction_required=stream_plan.requires_inline_correction_notice,
        )

    if status == RecoveryStatus.CLARIFICATION_REQUIRED:
        return RecoveryResponseDirective(
            mode="clarify",
            user_safe_notice="Could you clarify which specific course, date, or item you mean so I can give an accurate answer?",
            clarification_prompt="Please clarify the ambiguous reference in your question.",
            missing_requirement_ids=missing,
            preserved_requirement_ids=preserved,
        )

    if status == RecoveryStatus.CONFIRMATION_REQUIRED:
        confirm_ids = [
            rid
            for rid, r in requirement_results.items()
            if r.status == RequirementRecoveryStatus.REQUIRES_CONFIRMATION
        ] or missing
        return RecoveryResponseDirective(
            mode="confirm",
            user_safe_notice="This action requires your explicit confirmation before I make any changes.",
            confirmation_required_ids=confirm_ids,
            preserved_requirement_ids=preserved,
        )

    if status == RecoveryStatus.RECONCILIATION_PENDING:
        return RecoveryResponseDirective(
            mode="reconcile",
            user_safe_notice=reconciliation_guidance
            or "I could not verify whether the update completed. To prevent duplicates, I did not automatically retry it.",
            disclose_uncertain_side_effect=True,
            reconciliation_guidance=reconciliation_guidance,
            missing_requirement_ids=missing,
            preserved_requirement_ids=preserved,
            streaming_correction_required=stream_plan.requires_inline_correction_notice,
        )

    if status == RecoveryStatus.POLICY_BLOCKED:
        if failure_event.failure_type == FailureType.AUTHORIZATION_DENIED:
            notice = "You do not have permission to access that information or action."
        elif failure_event.failure_type == FailureType.SAFETY_BLOCKED:
            notice = "I cannot fulfill that request due to safety guidelines."
        else:
            notice = "That request is outside what AURA supports."
        return RecoveryResponseDirective(
            mode="policy_refusal",
            user_safe_notice=notice,
            missing_requirement_ids=missing,
            preserved_requirement_ids=preserved,
        )

    if status == RecoveryStatus.PARTIALLY_RECOVERED:
        notice = (
            "I completed part of your request, but some portions could not be finished right now."
        )
        if incomplete_enum:
            notice = (
                "I found some matching items, but the full list may be incomplete due to a retrieval limit."
            )
        return RecoveryResponseDirective(
            mode="partial",
            user_safe_notice=notice,
            disclose_degradation=degraded,
            disclose_partial_coverage=True,
            disclose_incomplete_enumeration=incomplete_enum,
            disclose_uncertain_side_effect=uncertain_se,
            missing_requirement_ids=missing,
            preserved_requirement_ids=preserved,
            streaming_correction_required=stream_plan.requires_inline_correction_notice,
        )

    if status == RecoveryStatus.RECOVERED_DEGRADED:
        notice = "I answered using a fallback retrieval path; results may be less comprehensive than usual."
        if incomplete_enum:
            notice = "The returned list may be incomplete due to a fallback retrieval path."
        return RecoveryResponseDirective(
            mode="degraded",
            user_safe_notice=notice,
            disclose_degradation=True,
            disclose_incomplete_enumeration=incomplete_enum,
            preserved_requirement_ids=preserved,
            missing_requirement_ids=missing,
            streaming_correction_required=stream_plan.requires_inline_correction_notice,
        )

    if status == RecoveryStatus.RECOVERED:
        return RecoveryResponseDirective(
            mode="normal",
            user_safe_notice="",
            preserved_requirement_ids=preserved,
            missing_requirement_ids=missing,
            streaming_correction_required=stream_plan.requires_inline_correction_notice,
        )

    # Terminal failure — privacy-safe message (never leaks raw tracebacks/keys)
    terminal_notice = _safe_terminal_message(failure_event.failure_type)
    return RecoveryResponseDirective(
        mode="terminal_error",
        user_safe_notice=terminal_notice,
        disclose_uncertain_side_effect=uncertain_se,
        missing_requirement_ids=missing,
        preserved_requirement_ids=preserved,
        streaming_correction_required=stream_plan.requires_inline_correction_notice,
    )


def _safe_terminal_message(ftype: FailureType) -> str:
    if ftype in (FailureType.PROVIDER_RATE_LIMIT, FailureType.PROVIDER_ALL_EXHAUSTED):
        return "AURA's AI service is temporarily busy right now. Please try again in a moment."
    if ftype in (FailureType.PROVIDER_TIMEOUT, FailureType.REQUEST_DEADLINE_EXCEEDED):
        return "That request took too long to finish. Please try again or narrow your question."
    if ftype in (FailureType.MODEL_BUDGET_EXCEEDED, FailureType.TOKEN_BUDGET_EXCEEDED, FailureType.PROVIDER_CONTEXT_OVERFLOW):
        return "Your request exceeded processing limits for a single turn. Try breaking it into smaller questions."
    if ftype == FailureType.EMPTY_RETRIEVAL_RESULT:
        return "I couldn't find matching information in the authorized knowledge base for that question."
    return "Something went wrong while processing your request. Please try again."


def build_recovery_result(
    *,
    status: RecoveryStatus,
    failure_event: FailureEvent,
    recoverability: Recoverability,
    actions_taken: List[RecoveryAction],
    attempts: List[RecoveryAttempt],
    requirement_results: Dict[str, RequirementRecoveryResult],
    recovery_input: RecoveryInput,
    recovered_payload: Any = None,
    reused_checkpoint_id: Optional[str] = None,
    invalidated_stages: Optional[List[str]] = None,
    diagnostics: Optional[RecoveryDiagnostics] = None,
    handoff_to_node14: Optional[Dict[str, Any]] = None,
    reconciliation_guidance: Optional[str] = None,
) -> RecoveryResult:
    """Assemble final RecoveryResult with Node 17 directives and Node 18 cache metadata."""
    full_req_results = dict(requirement_results)
    for req in recovery_input.requirements:
        if req.requirement_id not in full_req_results:
            full_req_results[req.requirement_id] = RequirementRecoveryResult(
                requirement_id=req.requirement_id,
                status=RequirementRecoveryStatus.FAILED_UNRECOVERABLE,
                parent_question_id=req.parent_question_id,
            )

    directive = build_recovery_directives(
        status=status,
        failure_event=failure_event,
        requirement_results=full_req_results,
        recovery_input=recovery_input,
        reconciliation_guidance=reconciliation_guidance,
    )
    cache_elig = compute_cache_eligibility(status, full_req_results, failure_event)
    return RecoveryResult(
        status=status,
        failure_event=failure_event,
        recoverability=recoverability,
        actions_taken=actions_taken,
        attempts=attempts,
        requirement_results=full_req_results,
        recovered_payload=recovered_payload,
        reused_checkpoint_id=reused_checkpoint_id,
        invalidated_stages=list(invalidated_stages or []),
        response_directive=directive,
        cache_eligibility=cache_elig,
        diagnostics=diagnostics,
        handoff_to_node14=handoff_to_node14,
    )
