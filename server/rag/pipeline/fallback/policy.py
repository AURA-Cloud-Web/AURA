"""Stages 16.4 & 16.5: Recoverability Analysis and Deterministic Adaptive Recovery Policy."""

from __future__ import annotations

from typing import List, Optional, Set

from .checkpoint_manager import CheckpointManager, CheckpointValidationResult
from .schemas import (
    FailureEvent,
    FailureType,
    OperationKind,
    Recoverability,
    RecoveryAction,
    RecoveryBudgetView,
    RecoveryConfig,
    RecoveryInput,
    RecoveryStrategy,
    SideEffectStatus,
)


def assess_recoverability(
    recovery_input: RecoveryInput,
    checkpoint_validation: CheckpointValidationResult,
    budget: RecoveryBudgetView,
    config: RecoveryConfig,
) -> Recoverability:
    """Stage 16.4: Determine whether and how the failure can be safely recovered."""
    fe: FailureEvent = recovery_input.failure_event
    ftype = fe.failure_type

    # 1. Cancellation is always immediate non-recoverable abort
    if fe.is_cancelled or ftype == FailureType.CLIENT_CANCELLED or not budget.client_connected:
        return Recoverability.NON_RECOVERABLE

    # 2. Normal policy / auth / safety outcomes are never bypassed or retried
    if ftype in (
        FailureType.AUTHORIZATION_DENIED,
        FailureType.SAFETY_BLOCKED,
        FailureType.SCOPE_RECHECK_ALL_REJECTED,
    ):
        # If other requirements succeeded before failure, we can preserve them (partial)
        if checkpoint_validation.preserved_requirement_ids:
            return Recoverability.PARTIALLY_RECOVERABLE
        return Recoverability.NON_RECOVERABLE

    if ftype == FailureType.CLARIFICATION_REQUIRED:
        return Recoverability.REQUIRES_CLARIFICATION

    if ftype == FailureType.CONFIRMATION_REQUIRED:
        return Recoverability.CONDITIONALLY_RECOVERABLE

    # 3. Uncertain side effects MUST reconcile — never blind retry
    if (
        ftype == FailureType.SIDE_EFFECT_UNCERTAIN
        or fe.side_effect_status == SideEffectStatus.DISPATCHED_UNCERTAIN
    ):
        return Recoverability.REQUIRES_RECONCILIATION

    # 4. Optional backend failure (Redis cache) is trivially recoverable
    if ftype == FailureType.CACHE_BACKEND_FAILURE:
        return Recoverability.RECOVERABLE

    # 5. Transition limit or deadline exhaustion
    if budget.recovery_transitions_used >= config.max_recovery_transitions_per_request:
        if checkpoint_validation.preserved_requirement_ids:
            return Recoverability.PARTIALLY_RECOVERABLE
        return Recoverability.NON_RECOVERABLE

    if budget.remaining_seconds < config.min_remaining_seconds_for_retry or ftype == FailureType.REQUEST_DEADLINE_EXCEEDED:
        if checkpoint_validation.preserved_requirement_ids:
            return Recoverability.PARTIALLY_RECOVERABLE
        return Recoverability.NON_RECOVERABLE

    # 6. Structured output failures
    if ftype in (FailureType.MALFORMED_JSON, FailureType.TRUNCATED_OUTPUT):
        if recovery_input.raw_model_output:
            return Recoverability.CONDITIONALLY_RECOVERABLE
        return (
            Recoverability.PARTIALLY_RECOVERABLE
            if checkpoint_validation.preserved_requirement_ids
            else Recoverability.NON_RECOVERABLE
        )
    if ftype == FailureType.SCHEMA_MISMATCH:
        return Recoverability.CONDITIONALLY_RECOVERABLE
    if ftype == FailureType.DUPLICATE_OR_AMBIGUOUS_PAYLOAD:
        return (
            Recoverability.PARTIALLY_RECOVERABLE
            if checkpoint_validation.preserved_requirement_ids
            else Recoverability.NON_RECOVERABLE
        )

    # 7. Retrieval failures & empty/insufficient evidence
    if ftype in (
        FailureType.DENSE_RETRIEVAL_FAILURE,
        FailureType.LEXICAL_RETRIEVAL_FAILURE,
        FailureType.RERANKER_FAILURE,
    ):
        return (
            Recoverability.RECOVERABLE
            if config.allow_retrieval_degradation
            else Recoverability.NON_RECOVERABLE
        )

    if ftype in (FailureType.EMPTY_RETRIEVAL_RESULT, FailureType.INSUFFICIENT_EVIDENCE):
        if config.allow_bounded_scope_expansion and _has_expandable_authorized_folders(recovery_input):
            return Recoverability.CONDITIONALLY_RECOVERABLE
        if checkpoint_validation.preserved_requirement_ids:
            return Recoverability.PARTIALLY_RECOVERABLE
        return Recoverability.NON_RECOVERABLE

    if ftype == FailureType.ENUMERATION_INCOMPLETE:
        return Recoverability.PARTIALLY_RECOVERABLE

    # 8. Partial scope rejection
    if ftype == FailureType.SCOPE_RECHECK_PARTIAL_REJECTED:
        return Recoverability.PARTIALLY_RECOVERABLE

    # 9. Provider & Budget failures
    if ftype in (
        FailureType.PROVIDER_RATE_LIMIT,
        FailureType.PROVIDER_TIMEOUT,
        FailureType.PROVIDER_UNAVAILABLE,
        FailureType.PROVIDER_AUTH_FAILURE,
    ):
        if budget.remaining_model_calls > 0 and budget.physical_attempts_used < budget.hard_attempt_limit:
            return Recoverability.RECOVERABLE
        if config.allow_deterministic_fallback or checkpoint_validation.preserved_requirement_ids:
            return Recoverability.CONDITIONALLY_RECOVERABLE
        return Recoverability.NON_RECOVERABLE

    if ftype in (
        FailureType.PROVIDER_ALL_EXHAUSTED,
        FailureType.MODEL_BUDGET_EXCEEDED,
        FailureType.TOKEN_BUDGET_EXCEEDED,
        FailureType.PROVIDER_CONTEXT_OVERFLOW,
    ):
        if config.allow_deterministic_fallback or checkpoint_validation.preserved_requirement_ids:
            return Recoverability.CONDITIONALLY_RECOVERABLE
        return Recoverability.NON_RECOVERABLE

    # 10. Planning / Correction exhausted
    if ftype in (
        FailureType.PLAN_VALIDATION_UNRECOVERABLE,
        FailureType.CORRECTION_EXHAUSTED,
        FailureType.CORRECTION_OSCILLATION,
    ):
        if config.allow_deterministic_fallback or checkpoint_validation.preserved_requirement_ids:
            return Recoverability.CONDITIONALLY_RECOVERABLE
        return Recoverability.NON_RECOVERABLE

    # 11. Tool failures
    if ftype == FailureType.TOOL_TRANSIENT_FAILURE:
        if fe.operation_kind == OperationKind.READ_ONLY:
            return Recoverability.RECOVERABLE
        return Recoverability.REQUIRES_RECONCILIATION

    if ftype == FailureType.TOOL_PERMANENT_FAILURE:
        if checkpoint_validation.preserved_requirement_ids:
            return Recoverability.PARTIALLY_RECOVERABLE
        return Recoverability.NON_RECOVERABLE

    if ftype == FailureType.STREAM_INTERRUPTED:
        if checkpoint_validation.preserved_requirement_ids:
            return Recoverability.PARTIALLY_RECOVERABLE
        return Recoverability.CONDITIONALLY_RECOVERABLE

    # Unknown failure: preserve valid completed results if any, else terminal
    if checkpoint_validation.preserved_requirement_ids:
        return Recoverability.PARTIALLY_RECOVERABLE
    return Recoverability.NON_RECOVERABLE


def _has_expandable_authorized_folders(recovery_input: RecoveryInput) -> bool:
    selected = set(recovery_input.selected_folders)
    candidates = [f for f in recovery_input.available_folders if f not in selected]
    if recovery_input.authorized_folders is not None:
        candidates = [f for f in candidates if f in recovery_input.authorized_folders]
    return len(candidates) > 0


def select_recovery_action(
    recovery_input: RecoveryInput,
    recoverability: Recoverability,
    checkpoint_validation: CheckpointValidationResult,
    budget: RecoveryBudgetView,
    config: RecoveryConfig,
    checkpoint_manager: CheckpointManager,
    *,
    eligible_provider: Optional[str] = None,
    deterministic_eligible: bool = False,
) -> RecoveryAction:
    """Stage 16.5: Deterministic 0-LLM recovery strategy selection table."""
    fe = recovery_input.failure_event
    ftype = fe.failure_type
    preserved = list(checkpoint_validation.preserved_requirement_ids)
    affected = list(fe.affected_requirement_ids) or [
        r.requirement_id
        for r in recovery_input.requirements
        if r.requirement_id not in set(preserved)
    ]

    # 1. Immediate cancellation abort
    if fe.is_cancelled or ftype == FailureType.CLIENT_CANCELLED or not budget.client_connected:
        return RecoveryAction(
            strategy=RecoveryStrategy.ABORT_CANCELLED,
            target_stage=fe.stage,
            target_requirement_ids=affected,
            preserve_requirement_ids=preserved,
            rationale="Client disconnected or request cancelled; halting immediately.",
        )

    # 2. Policy / Auth / Safety hard boundary
    if ftype in (
        FailureType.AUTHORIZATION_DENIED,
        FailureType.SAFETY_BLOCKED,
        FailureType.SCOPE_RECHECK_ALL_REJECTED,
    ):
        if preserved:
            return RecoveryAction(
                strategy=RecoveryStrategy.PARTIAL_RESULT_PRESERVATION,
                target_stage="node17_generation",
                target_requirement_ids=affected,
                preserve_requirement_ids=preserved,
                rationale="Preserving authorized completed results while honoring policy block on affected requirements.",
            )
        return RecoveryAction(
            strategy=RecoveryStrategy.CONTROLLED_TERMINAL_FAILURE,
            target_stage=fe.stage,
            target_requirement_ids=affected,
            preserve_requirement_ids=[],
            rationale=f"Hard policy boundary ({ftype.value}); recovery cannot weaken security or scope.",
        )

    if ftype == FailureType.CLARIFICATION_REQUIRED:
        return RecoveryAction(
            strategy=RecoveryStrategy.REQUEST_CLARIFICATION,
            target_stage="node11_ambiguity",
            target_requirement_ids=affected,
            preserve_requirement_ids=preserved,
            rationale="Genuine ambiguity requires user clarification without guessing.",
        )

    if ftype == FailureType.CONFIRMATION_REQUIRED:
        return RecoveryAction(
            strategy=RecoveryStrategy.PRESERVE_CONFIRMATION_GATE,
            target_stage=fe.stage,
            target_requirement_ids=affected,
            preserve_requirement_ids=preserved,
            rationale="Side-effecting action awaits explicit user confirmation.",
        )

    # 3. Uncertain side effects -> mandatory reconciliation
    if recoverability == Recoverability.REQUIRES_RECONCILIATION:
        return RecoveryAction(
            strategy=RecoveryStrategy.RECONCILE_SIDE_EFFECT,
            target_stage=fe.stage,
            target_requirement_ids=affected,
            preserve_requirement_ids=preserved,
            rationale="Write outcome is uncertain; reconciling external state before any retry.",
        )

    # 4. Optional backend failure (cache) -> ignore safely
    if ftype == FailureType.CACHE_BACKEND_FAILURE:
        return RecoveryAction(
            strategy=RecoveryStrategy.IGNORE_OPTIONAL_BACKEND,
            target_stage=fe.stage,
            target_requirement_ids=[],
            preserve_requirement_ids=preserved,
            rationale="Optional cache backend failed; continuing without cache.",
        )

    # 4b. Hard deadline, transition-cap, or non-recoverable gate: never schedule further recovery
    if (
        ftype == FailureType.REQUEST_DEADLINE_EXCEEDED
        or budget.remaining_seconds <= 0.0
        or budget.recovery_transitions_used >= config.max_recovery_transitions_per_request
        or recoverability == Recoverability.NON_RECOVERABLE
    ):
        if preserved:
            return RecoveryAction(
                strategy=RecoveryStrategy.PARTIAL_RESULT_PRESERVATION,
                target_stage="node17_generation",
                target_requirement_ids=affected,
                preserve_requirement_ids=preserved,
                rationale="Deadline/budget/recoverability exhausted; preserving validated completed results.",
            )
        return RecoveryAction(
            strategy=RecoveryStrategy.CONTROLLED_TERMINAL_FAILURE,
            target_stage=fe.stage,
            target_requirement_ids=affected,
            preserve_requirement_ids=[],
            rationale=f"No further recovery permitted ({ftype.value}, recoverability={recoverability.value}).",
        )

    # 5. Structured output failures
    if ftype in (FailureType.MALFORMED_JSON, FailureType.TRUNCATED_OUTPUT):
        if recovery_input.raw_model_output:
            return RecoveryAction(
                strategy=RecoveryStrategy.STRUCTURED_OUTPUT_REPAIR,
                target_stage=fe.stage,
                target_requirement_ids=affected,
                preserve_requirement_ids=preserved,
                invalidated_stages=checkpoint_manager.compute_invalidation(
                    ["structured_output_repair_plan"]
                ),
                requires_revalidation=config.require_revalidation_on_plan_change,
                rationale="Attempting bounded deterministic structured-output repair (Levels 0-3).",
            )

    if ftype == FailureType.SCHEMA_MISMATCH:
        return RecoveryAction(
            strategy=RecoveryStrategy.HANDOFF_NODE14_CORRECTION,
            target_stage="node14_plan_correction",
            target_requirement_ids=affected,
            preserve_requirement_ids=preserved,
            invalidated_stages=checkpoint_manager.compute_invalidation(
                ["node14_plan_correction"]
            ),
            requires_revalidation=True,
            rationale="Syntactically valid JSON with schema mismatch belongs to Node 14 correction.",
        )

    # 6. Retrieval degradation
    if ftype in (
        FailureType.DENSE_RETRIEVAL_FAILURE,
        FailureType.LEXICAL_RETRIEVAL_FAILURE,
        FailureType.RERANKER_FAILURE,
    ) and config.allow_retrieval_degradation:
        degraded_mode = {
            FailureType.DENSE_RETRIEVAL_FAILURE: "lexical_bm25_only",
            FailureType.LEXICAL_RETRIEVAL_FAILURE: "dense_vector_only",
            FailureType.RERANKER_FAILURE: "unreranked_hybrid_rrf",
        }[ftype]
        return RecoveryAction(
            strategy=RecoveryStrategy.RETRIEVAL_DEGRADATION,
            target_stage="retrieval_execution",
            target_requirement_ids=affected,
            preserve_requirement_ids=preserved,
            invalidated_stages=checkpoint_manager.compute_invalidation(
                ["retrieval_degradation"]
            ),
            degraded_mode=degraded_mode,
            rationale=f"Degrading retrieval to {degraded_mode} within authorized folders.",
        )

    # 7. Bounded Node 12 scope expansion for empty / insufficient retrieval
    if ftype in (FailureType.EMPTY_RETRIEVAL_RESULT, FailureType.INSUFFICIENT_EVIDENCE):
        if config.allow_bounded_scope_expansion and _has_expandable_authorized_folders(recovery_input):
            selected = set(recovery_input.selected_folders)
            candidates = [f for f in recovery_input.available_folders if f not in selected]
            if recovery_input.authorized_folders is not None:
                candidates = [f for f in candidates if f in recovery_input.authorized_folders]
            expansion = candidates[: config.max_scope_expansion_folders]
            return RecoveryAction(
                strategy=RecoveryStrategy.BOUNDED_SCOPE_EXPANSION,
                target_stage="node12_folder_scope",
                target_requirement_ids=affected,
                preserve_requirement_ids=preserved,
                invalidated_stages=checkpoint_manager.compute_invalidation(
                    ["bounded_scope_expansion"]
                ),
                expansion_folders=expansion,
                requires_scope_recheck=config.require_scope_recheck_on_scope_change,
                rationale=f"Expanding authorized retrieval scope by {len(expansion)} folder(s).",
            )

    # 8. Partial scope rejection / enumeration incomplete
    if ftype in (FailureType.SCOPE_RECHECK_PARTIAL_REJECTED, FailureType.ENUMERATION_INCOMPLETE):
        return RecoveryAction(
            strategy=RecoveryStrategy.PARTIAL_RESULT_PRESERVATION,
            target_stage="node17_generation",
            target_requirement_ids=affected,
            preserve_requirement_ids=preserved,
            degraded_mode="incomplete_enumeration" if ftype == FailureType.ENUMERATION_INCOMPLETE else None,
            rationale="Preserving approved/completed results and disclosing incomplete or rejected requirements.",
        )

    # 9. Provider failover when eligible provider + budget exist
    if ftype in (
        FailureType.PROVIDER_RATE_LIMIT,
        FailureType.PROVIDER_TIMEOUT,
        FailureType.PROVIDER_UNAVAILABLE,
        FailureType.PROVIDER_AUTH_FAILURE,
    ):
        if (
            eligible_provider is not None
            and budget.remaining_model_calls > 0
            and budget.physical_attempts_used < budget.hard_attempt_limit
            and budget.remaining_seconds >= config.min_remaining_seconds_for_retry
        ):
            return RecoveryAction(
                strategy=RecoveryStrategy.PROVIDER_FAILOVER,
                target_stage=fe.stage,
                target_requirement_ids=affected,
                preserve_requirement_ids=preserved,
                selected_provider=eligible_provider,
                estimated_model_calls=1,
                rationale=f"Failing over to eligible provider '{eligible_provider}' via InferenceRouter.",
            )

    # 10. Deterministic non-LLM fallback when provider/budget/planning exhausted
    if deterministic_eligible and config.allow_deterministic_fallback:
        return RecoveryAction(
            strategy=RecoveryStrategy.DETERMINISTIC_DIRECT_LOOKUP,
            target_stage="retrieval_execution",
            target_requirement_ids=affected,
            preserve_requirement_ids=preserved,
            degraded_mode="deterministic_no_llm",
            rationale="Executing deterministic non-LLM lookup for unambiguous explicit entities.",
        )

    # 11. Partial result preservation if valid completed requirements exist
    if preserved:
        return RecoveryAction(
            strategy=RecoveryStrategy.PARTIAL_RESULT_PRESERVATION,
            target_stage="node17_generation",
            target_requirement_ids=affected,
            preserve_requirement_ids=preserved,
            rationale="Preserving validated completed results from checkpoint for unaffected requirements.",
        )

    # 12. Controlled terminal failure
    return RecoveryAction(
        strategy=RecoveryStrategy.CONTROLLED_TERMINAL_FAILURE,
        target_stage=fe.stage,
        target_requirement_ids=affected,
        preserve_requirement_ids=[],
        rationale=f"No safe recovery strategy available for {ftype.value}.",
    )
