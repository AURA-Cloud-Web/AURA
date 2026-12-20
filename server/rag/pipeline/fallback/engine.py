"""Node 16: Failure-Aware Adaptive Recovery Engine (FAARE) Orchestrator."""

from __future__ import annotations
from pipeline.performance.profiling import profiled

import asyncio
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .adapters import (
    ProviderFailoverAdapter,
    evaluate_evidence_sufficiency,
    execute_degraded_retrieval,
    is_deterministic_lookup_eligible,
    recover_structured_output,
)
from .budget_and_guards import LoopGuard, RecoveryBudgetTracker
from .checkpoint_manager import CheckpointManager
from .dependency_and_reconciliation import (
    ExecutionReconciler,
    resolve_requirement_dependencies,
)
from .policy import assess_recoverability, select_recovery_action
from .result_and_directives import build_recovery_result
from .schemas import (
    EvidenceSufficiency,
    FailureType,
    Recoverability,
    RecoveryAction,
    RecoveryAttempt,
    RecoveryConfig,
    RecoveryDiagnostics,
    RecoveryInput,
    RecoveryResult,
    RecoveryStatus,
    RecoveryStrategy,
    RequirementRecoveryStatus,
    RequirementSpec,
    SideEffectStatus,
)


class AdaptiveRecoveryEngine:
    """Deterministic-first Failure-Aware Adaptive Recovery Engine (Stages 16.1–16.10).

    Never calls an LLM to select a recovery strategy; reuses existing InferenceRouter,
    model_call_budget, Node 13 revalidation, and Node 15 scope verification.
    """

    def __init__(
        self,
        *,
        config: Optional[RecoveryConfig] = None,
        inference_router: Any = None,
        degraded_retrievers: Optional[Dict[str, Callable[..., List[Dict[str, Any]]]]] = None,
        deterministic_lookup_fn: Optional[Callable[[RequirementSpec, Optional[Set[str]]], Any]] = None,
        provider_retry_fn: Optional[Callable[[str, RecoveryInput], Any]] = None,
        scope_expansion_fn: Optional[Callable[[List[str], RecoveryInput], List[Dict[str, Any]]]] = None,
        reconcilers: Optional[Dict[str, Callable[..., Dict[str, Any]]]] = None,
        node13_validator: Optional[Callable[[Dict[str, Any], RecoveryInput], bool]] = None,
        node15_scope_checker: Optional[Callable[[List[str], RecoveryInput], bool]] = None,
    ) -> None:
        self.config = config or RecoveryConfig()
        self.checkpoint_manager = CheckpointManager()
        self.provider_adapter = ProviderFailoverAdapter(router=inference_router)
        self.reconciler = ExecutionReconciler(reconcilers=reconcilers)
        self._degraded_retrievers = degraded_retrievers or {}
        self._deterministic_lookup_fn = deterministic_lookup_fn
        self._provider_retry_fn = provider_retry_fn
        self._scope_expansion_fn = scope_expansion_fn
        self._node13_validator = node13_validator
        self._node15_scope_checker = node15_scope_checker

    @profiled("fallback_recovery")
    def recover(self, recovery_input: RecoveryInput) -> RecoveryResult:
        """Execute synchronous Failure-Aware Adaptive Recovery (Stages 16.1–16.10)."""
        t0 = time.monotonic()
        fe = recovery_input.failure_event

        # Ensure at least one RequirementSpec exists so 100% requirement accounting holds
        requirements = list(recovery_input.requirements)
        if not requirements:
            ids = fe.affected_requirement_ids or ["req_0"]
            requirements = [
                RequirementSpec(requirement_id=rid, text=recovery_input.user_query or "")
                for rid in ids
            ]
            recovery_input = RecoveryInput(
                **{
                    **recovery_input.__dict__,
                    "requirements": requirements,
                }
            )

        # Stage 16.3: Strict checkpoint validation
        ckpt_val = self.checkpoint_manager.validate(
            recovery_input.checkpoint,
            recovery_input,
            strict=self.config.strict_checkpoint_validation,
        )
        reused_ckpt_id = (
            recovery_input.checkpoint.checkpoint_id
            if (ckpt_val.valid and recovery_input.checkpoint is not None)
            else None
        )

        # Stage 16.9: Shared budget view & loop guard
        budget_tracker = RecoveryBudgetTracker(
            initial_view=recovery_input.budget_view,
            config=self.config,
        )
        # Seed prior transitions from input if present
        if recovery_input.recovery_transitions_used > 0:
            budget_tracker._view.recovery_transitions_used = max(
                budget_tracker._view.recovery_transitions_used,
                recovery_input.recovery_transitions_used,
            )
        budget_view = budget_tracker.current_view()

        loop_guard = LoopGuard(
            prior_signatures=recovery_input.prior_recovery_signatures,
            max_identical_repetitions=self.config.max_identical_recovery_repetitions,
        )

        # Stage 16.4: Recoverability analysis
        recoverability = assess_recoverability(
            recovery_input=recovery_input,
            checkpoint_validation=ckpt_val,
            budget=budget_view,
            config=self.config,
        )

        # Stage 16.6 pre-checks (purely deterministic, 0 LLM calls)
        eligible_provider, _ = self.provider_adapter.select_next_provider(
            recovery_input, self.config
        )
        det_eligible, det_req_ids = is_deterministic_lookup_eligible(
            requirements, recovery_input.user_query
        )

        # Stage 16.5: Deterministic strategy selection
        action = select_recovery_action(
            recovery_input=recovery_input,
            recoverability=recoverability,
            checkpoint_validation=ckpt_val,
            budget=budget_view,
            config=self.config,
            checkpoint_manager=self.checkpoint_manager,
            eligible_provider=eligible_provider,
            deterministic_eligible=det_eligible,
        )

        # Prepare per-requirement tracking seeded from validated checkpoint
        req_statuses: Dict[str, RequirementRecoveryStatus] = {}
        req_payloads: Dict[str, Any] = {}
        degraded_ids: Set[str] = set()
        evidence_map: Dict[str, EvidenceSufficiency] = {}
        side_effect_map: Dict[str, SideEffectStatus] = {}

        for rid in ckpt_val.preserved_requirement_ids:
            req_statuses[rid] = RequirementRecoveryStatus.SUCCEEDED_BEFORE_FAILURE
            req_payloads[rid] = ckpt_val.preserved_results[rid]

        actions_taken: List[RecoveryAction] = []
        attempts: List[RecoveryAttempt] = []
        invalidated_stages: List[str] = list(action.invalidated_stages)
        revalidation_passed: Optional[bool] = None
        scope_recheck_passed: Optional[bool] = None
        loop_guard_triggered = False
        budget_exhausted = (
            budget_view.remaining_seconds < self.config.min_remaining_seconds_for_retry
            or fe.failure_type
            in (
                FailureType.MODEL_BUDGET_EXCEEDED,
                FailureType.TOKEN_BUDGET_EXCEEDED,
                FailureType.REQUEST_DEADLINE_EXCEEDED,
            )
        )
        recovered_payload: Any = None
        handoff_to_node14: Optional[Dict[str, Any]] = None
        reconciliation_guidance: Optional[str] = None
        model_calls_used = 0

        # Check Loop Guard before executing active recovery transitions
        non_transition_strategies = {
            RecoveryStrategy.ABORT_CANCELLED,
            RecoveryStrategy.CONTROLLED_TERMINAL_FAILURE,
            RecoveryStrategy.REQUEST_CLARIFICATION,
            RecoveryStrategy.PRESERVE_CONFIRMATION_GATE,
            RecoveryStrategy.IGNORE_OPTIONAL_BACKEND,
            RecoveryStrategy.PARTIAL_RESULT_PRESERVATION,
        }

        signature = loop_guard.compute_signature(recovery_input, action)
        if action.strategy not in non_transition_strategies:
            allowed, _ = loop_guard.check_and_record(signature)
            if not allowed:
                loop_guard_triggered = True
                action = RecoveryAction(
                    strategy=(
                        RecoveryStrategy.PARTIAL_RESULT_PRESERVATION
                        if ckpt_val.preserved_requirement_ids
                        else RecoveryStrategy.CONTROLLED_TERMINAL_FAILURE
                    ),
                    target_stage=fe.stage,
                    target_requirement_ids=action.target_requirement_ids,
                    preserve_requirement_ids=ckpt_val.preserved_requirement_ids,
                    rationale="Loop guard blocked repeated identical recovery signature.",
                )

        # Reserve budget transition if executing an active recovery strategy
        if action.strategy not in non_transition_strategies:
            ok_budget, budget_reason = budget_tracker.reserve_transition(
                model_calls=action.estimated_model_calls
            )
            if not ok_budget:
                budget_exhausted = True
                action = RecoveryAction(
                    strategy=(
                        RecoveryStrategy.PARTIAL_RESULT_PRESERVATION
                        if ckpt_val.preserved_requirement_ids
                        else RecoveryStrategy.CONTROLLED_TERMINAL_FAILURE
                    ),
                    target_stage=fe.stage,
                    target_requirement_ids=action.target_requirement_ids,
                    preserve_requirement_ids=ckpt_val.preserved_requirement_ids,
                    rationale=f"Budget guard prevented transition: {budget_reason}.",
                )
            else:
                model_calls_used += action.estimated_model_calls

        actions_taken.append(action)

        # Stage 16.8: Execute the selected recovery action
        overall_status = self._execute_action(
            action=action,
            signature=signature,
            recovery_input=recovery_input,
            requirements=requirements,
            det_req_ids=det_req_ids,
            req_statuses=req_statuses,
            req_payloads=req_payloads,
            degraded_ids=degraded_ids,
            evidence_map=evidence_map,
            side_effect_map=side_effect_map,
            attempts=attempts,
        )

        # Unpack execution side-results stored on attempts/payloads
        if attempts:
            last_attempt = attempts[-1]
            if last_attempt.succeeded and "recovered_payload" in recovery_input.metadata:
                recovered_payload = recovery_input.metadata.pop("recovered_payload", None)
        if "_recovered_payload" in req_payloads:
            recovered_payload = req_payloads.pop("_recovered_payload")
        if "_handoff_to_node14" in req_payloads:
            handoff_to_node14 = req_payloads.pop("_handoff_to_node14")
        if "_reconciliation_guidance" in req_payloads:
            reconciliation_guidance = req_payloads.pop("_reconciliation_guidance")

        # Mandatory post-recovery Node 13 revalidation if plan/payload changed
        if (
            action.requires_revalidation
            and recovered_payload is not None
            and isinstance(recovered_payload, dict)
            and self._node13_validator is not None
        ):
            revalidation_passed = bool(
                self._node13_validator(recovered_payload, recovery_input)
            )
            if not revalidation_passed:
                recovered_payload = None
                for rid in action.target_requirement_ids:
                    if rid not in ckpt_val.preserved_requirement_ids:
                        req_statuses[rid] = RequirementRecoveryStatus.FAILED_UNRECOVERABLE
                overall_status = (
                    RecoveryStatus.PARTIALLY_RECOVERED
                    if ckpt_val.preserved_requirement_ids
                    else RecoveryStatus.TERMINAL_FAILURE
                )

        # Mandatory post-recovery Node 15 scope verification if folders expanded
        if (
            action.requires_scope_recheck
            and action.expansion_folders
            and self._node15_scope_checker is not None
        ):
            scope_recheck_passed = bool(
                self._node15_scope_checker(action.expansion_folders, recovery_input)
            )
            if not scope_recheck_passed:
                for rid in action.target_requirement_ids:
                    if rid not in ckpt_val.preserved_requirement_ids:
                        req_statuses[rid] = RequirementRecoveryStatus.BLOCKED_BY_AUTH_OR_POLICY
                overall_status = (
                    RecoveryStatus.PARTIALLY_RECOVERED
                    if ckpt_val.preserved_requirement_ids
                    else RecoveryStatus.POLICY_BLOCKED
                )

        # Stage 16.7: Dependency-aware propagation & 100% requirement accounting
        req_results = resolve_requirement_dependencies(
            requirements=requirements,
            initial_statuses=req_statuses,
            initial_payloads=req_payloads,
            degraded_ids=degraded_ids,
            evidence_map=evidence_map,
            side_effect_map=side_effect_map,
        )

        # Reconcile overall_status with final dependency-propagated requirement outcomes
        overall_status = self._finalize_overall_status(
            tentative=overall_status,
            req_results=req_results,
            fe_type=fe.failure_type,
        )

        elapsed_ms = (time.monotonic() - t0) * 1000.0
        diagnostics = RecoveryDiagnostics(
            failure_type=fe.failure_type.value,
            failure_domain=fe.domain.value,
            recoverability=recoverability.value,
            selected_strategies=[a.strategy.value for a in actions_taken],
            checkpoint_reused=(reused_ckpt_id is not None),
            checkpoint_rejection_reason=(
                ",".join(ckpt_val.rejection_reasons) if not ckpt_val.valid else None
            ),
            invalidated_stages=invalidated_stages,
            revalidation_passed=revalidation_passed,
            scope_recheck_passed=scope_recheck_passed,
            loop_guard_triggered=loop_guard_triggered,
            budget_exhausted=budget_exhausted,
            total_recovery_attempts=len(attempts),
            total_model_calls_used_by_recovery=model_calls_used,
            recovery_latency_ms=round(elapsed_ms, 3),
        )

        return build_recovery_result(
            status=overall_status,
            failure_event=fe,
            recoverability=recoverability,
            actions_taken=actions_taken,
            attempts=attempts,
            requirement_results=req_results,
            recovery_input=recovery_input,
            recovered_payload=recovered_payload,
            reused_checkpoint_id=reused_ckpt_id,
            invalidated_stages=invalidated_stages,
            diagnostics=diagnostics,
            handoff_to_node14=handoff_to_node14,
            reconciliation_guidance=reconciliation_guidance,
        )

    async def arecover(self, recovery_input: RecoveryInput) -> RecoveryResult:
        """Async wrapper executing recover() without blocking the event loop."""
        return await asyncio.to_thread(self.recover, recovery_input)

    def _execute_action(
        self,
        *,
        action: RecoveryAction,
        signature: str,
        recovery_input: RecoveryInput,
        requirements: List[RequirementSpec],
        det_req_ids: List[str],
        req_statuses: Dict[str, RequirementRecoveryStatus],
        req_payloads: Dict[str, Any],
        degraded_ids: Set[str],
        evidence_map: Dict[str, EvidenceSufficiency],
        side_effect_map: Dict[str, SideEffectStatus],
        attempts: List[RecoveryAttempt],
    ) -> RecoveryStatus:
        strat = action.strategy
        fe = recovery_input.failure_event
        req_by_id = {r.requirement_id: r for r in requirements}

        # 1. Cancellation
        if strat == RecoveryStrategy.ABORT_CANCELLED:
            for rid in action.target_requirement_ids:
                if rid not in req_statuses:
                    req_statuses[rid] = RequirementRecoveryStatus.CANCELLED
            return RecoveryStatus.CANCELLED

        # 2. Clarification
        if strat == RecoveryStrategy.REQUEST_CLARIFICATION:
            for rid in action.target_requirement_ids:
                if rid not in req_statuses:
                    req_statuses[rid] = RequirementRecoveryStatus.REQUIRES_CLARIFICATION
            return RecoveryStatus.CLARIFICATION_REQUIRED

        # 3. Confirmation gate preservation
        if strat == RecoveryStrategy.PRESERVE_CONFIRMATION_GATE:
            for rid in action.target_requirement_ids:
                if rid not in req_statuses:
                    req_statuses[rid] = RequirementRecoveryStatus.REQUIRES_CONFIRMATION
            return RecoveryStatus.CONFIRMATION_REQUIRED

        # 4. Ignore optional backend (Redis cache)
        if strat == RecoveryStrategy.IGNORE_OPTIONAL_BACKEND:
            for r in requirements:
                if r.requirement_id not in req_statuses:
                    req_statuses[r.requirement_id] = RequirementRecoveryStatus.RECOVERED
            attempts.append(
                RecoveryAttempt(
                    attempt_number=1,
                    strategy=strat,
                    signature=signature,
                    succeeded=True,
                    semantic_progress=True,
                    detail="Bypassed optional cache backend failure cleanly.",
                )
            )
            return RecoveryStatus.RECOVERED

        # 5. Side-effect reconciliation
        if strat == RecoveryStrategy.RECONCILE_SIDE_EFFECT:
            guidance_parts: List[str] = []
            any_uncertain = False
            any_committed = False
            for rec in recovery_input.execution_records:
                outcome = self.reconciler.reconcile(
                    rec, cancelled_after_dispatch=fe.is_cancelled
                )
                side_effect_map[rec.requirement_id] = outcome.final_status
                if outcome.user_guidance:
                    guidance_parts.append(outcome.user_guidance)
                if outcome.final_status == SideEffectStatus.RECONCILED_COMMITTED:
                    any_committed = True
                    req_statuses[rec.requirement_id] = RequirementRecoveryStatus.RECOVERED
                    req_payloads[rec.requirement_id] = {
                        "reconciled": True,
                        "external_reference_id": outcome.external_reference_id,
                    }
                elif outcome.final_status == SideEffectStatus.NOT_DISPATCHED and not outcome.safe_to_retry:
                    req_statuses[rec.requirement_id] = RequirementRecoveryStatus.REQUIRES_CONFIRMATION
                else:
                    any_uncertain = True
                    req_statuses[rec.requirement_id] = RequirementRecoveryStatus.UNCERTAIN_SIDE_EFFECT

            # If no explicit execution_records were attached, still mark affected reqs uncertain
            for rid in action.target_requirement_ids:
                if rid not in req_statuses:
                    any_uncertain = True
                    side_effect_map[rid] = SideEffectStatus.DISPATCHED_UNCERTAIN
                    req_statuses[rid] = RequirementRecoveryStatus.UNCERTAIN_SIDE_EFFECT

            if guidance_parts:
                req_payloads["_reconciliation_guidance"] = " ".join(guidance_parts)

            attempts.append(
                RecoveryAttempt(
                    attempt_number=1,
                    strategy=strat,
                    signature=signature,
                    succeeded=(any_committed and not any_uncertain),
                    semantic_progress=True,
                    detail="Reconciled side-effecting execution state without blind retry.",
                )
            )
            if any_uncertain:
                return RecoveryStatus.RECONCILIATION_PENDING
            return RecoveryStatus.RECOVERED

        # 6. Structured-output repair (Levels 0-6)
        if strat == RecoveryStrategy.STRUCTURED_OUTPUT_REPAIR:
            repair = recover_structured_output(
                recovery_input.raw_model_output,
                expected_keys=recovery_input.expected_json_schema_keys,
            )
            if repair.repaired and repair.payload is not None:
                req_payloads["_recovered_payload"] = repair.payload
                for rid in action.target_requirement_ids:
                    if rid not in req_statuses:
                        req_statuses[rid] = RequirementRecoveryStatus.RECOVERED
                        req_payloads[rid] = repair.payload
                attempts.append(
                    RecoveryAttempt(
                        attempt_number=1,
                        strategy=strat,
                        signature=signature,
                        succeeded=True,
                        semantic_progress=True,
                        detail=f"Repaired structured output at Level {repair.level}.",
                    )
                )
                return RecoveryStatus.RECOVERED

            if repair.requires_node14_handoff:
                req_payloads["_handoff_to_node14"] = {
                    "parsed_payload": repair.payload,
                    "missing_schema_keys": repair.missing_schema_keys,
                    "reason": repair.rejected_reason,
                }
                for rid in action.target_requirement_ids:
                    if rid not in req_statuses:
                        req_statuses[rid] = RequirementRecoveryStatus.FAILED_UNRECOVERABLE
                attempts.append(
                    RecoveryAttempt(
                        attempt_number=1,
                        strategy=RecoveryStrategy.HANDOFF_NODE14_CORRECTION,
                        signature=signature,
                        succeeded=False,
                        semantic_progress=True,
                        detail="Valid JSON missing schema keys; handed off to Node 14.",
                    )
                )
                return (
                    RecoveryStatus.PARTIALLY_RECOVERED
                    if action.preserve_requirement_ids
                    else RecoveryStatus.TERMINAL_FAILURE
                )

            for rid in action.target_requirement_ids:
                if rid not in req_statuses:
                    req_statuses[rid] = RequirementRecoveryStatus.FAILED_UNRECOVERABLE
            attempts.append(
                RecoveryAttempt(
                    attempt_number=1,
                    strategy=strat,
                    signature=signature,
                    succeeded=False,
                    semantic_progress=False,
                    detail=f"Structured output rejected ({repair.rejected_reason}).",
                )
            )
            return (
                RecoveryStatus.PARTIALLY_RECOVERED
                if action.preserve_requirement_ids
                else RecoveryStatus.TERMINAL_FAILURE
            )

        # 7. Schema mismatch -> Node 14 handoff
        if strat == RecoveryStrategy.HANDOFF_NODE14_CORRECTION:
            req_payloads["_handoff_to_node14"] = {
                "stage": fe.stage,
                "reason": fe.sanitized_message,
                "affected_requirement_ids": list(action.target_requirement_ids),
            }
            for rid in action.target_requirement_ids:
                if rid not in req_statuses:
                    req_statuses[rid] = RequirementRecoveryStatus.FAILED_UNRECOVERABLE
            attempts.append(
                RecoveryAttempt(
                    attempt_number=1,
                    strategy=strat,
                    signature=signature,
                    succeeded=False,
                    semantic_progress=True,
                    detail="Routed schema mismatch to Node 14 correction.",
                )
            )
            return (
                RecoveryStatus.PARTIALLY_RECOVERED
                if action.preserve_requirement_ids
                else RecoveryStatus.TERMINAL_FAILURE
            )

        # 8. Retrieval degradation
        if strat == RecoveryStrategy.RETRIEVAL_DEGRADATION:
            docs, sufficiency = execute_degraded_retrieval(
                degraded_mode=action.degraded_mode or "lexical_bm25_only",
                query=recovery_input.user_query,
                authorized_folders=recovery_input.authorized_folders,
                selected_folders=recovery_input.selected_folders,
                retrievers=self._degraded_retrievers,
            )
            succeeded = sufficiency in (
                EvidenceSufficiency.SUFFICIENT,
                EvidenceSufficiency.PARTIAL,
            )
            for rid in action.target_requirement_ids:
                evidence_map[rid] = sufficiency
                if rid not in req_statuses:
                    if succeeded:
                        degraded_ids.add(rid)
                        req_statuses[rid] = RequirementRecoveryStatus.RECOVERED_DEGRADED
                        req_payloads[rid] = {"docs": docs, "mode": action.degraded_mode}
                    else:
                        req_statuses[rid] = RequirementRecoveryStatus.FAILED_UNRECOVERABLE
            if succeeded:
                req_payloads["_recovered_payload"] = {"docs": docs, "mode": action.degraded_mode}
            attempts.append(
                RecoveryAttempt(
                    attempt_number=1,
                    strategy=strat,
                    signature=signature,
                    succeeded=succeeded,
                    semantic_progress=succeeded,
                    degraded=True,
                    detail=f"Degraded retrieval ({action.degraded_mode}) returned {len(docs)} doc(s) [{sufficiency.value}].",
                )
            )
            if succeeded:
                return RecoveryStatus.RECOVERED_DEGRADED
            return (
                RecoveryStatus.PARTIALLY_RECOVERED
                if action.preserve_requirement_ids
                else RecoveryStatus.TERMINAL_FAILURE
            )

        # 9. Bounded Node 12 scope expansion
        if strat == RecoveryStrategy.BOUNDED_SCOPE_EXPANSION:
            docs: List[Dict[str, Any]] = []
            backend_failed = False
            if self._scope_expansion_fn is not None:
                try:
                    docs = self._scope_expansion_fn(action.expansion_folders, recovery_input) or []
                    if recovery_input.authorized_folders is not None:
                        docs = [
                            d
                            for d in docs
                            if d.get("folder") is None
                            or d.get("folder") in recovery_input.authorized_folders
                        ]
                except Exception:
                    backend_failed = True
            else:
                backend_failed = False

            sufficiency = evaluate_evidence_sufficiency(
                docs_returned=len(docs),
                backend_failed=backend_failed,
            )
            succeeded = len(docs) > 0 and not backend_failed
            for rid in action.target_requirement_ids:
                evidence_map[rid] = sufficiency
                if rid not in req_statuses:
                    if succeeded:
                        req_statuses[rid] = RequirementRecoveryStatus.RECOVERED
                        req_payloads[rid] = {"docs": docs, "expanded_folders": action.expansion_folders}
                    else:
                        req_statuses[rid] = RequirementRecoveryStatus.FAILED_UNRECOVERABLE
            if succeeded:
                req_payloads["_recovered_payload"] = {
                    "docs": docs,
                    "expanded_folders": action.expansion_folders,
                }
            attempts.append(
                RecoveryAttempt(
                    attempt_number=1,
                    strategy=strat,
                    signature=signature,
                    succeeded=succeeded,
                    semantic_progress=succeeded,
                    detail=f"Bounded scope expansion across {len(action.expansion_folders)} folder(s) returned {len(docs)} doc(s).",
                )
            )
            if succeeded:
                return RecoveryStatus.RECOVERED
            return (
                RecoveryStatus.PARTIALLY_RECOVERED
                if action.preserve_requirement_ids
                else RecoveryStatus.TERMINAL_FAILURE
            )

        # 10. Provider failover
        if strat == RecoveryStrategy.PROVIDER_FAILOVER:
            provider = action.selected_provider or "groq"
            succeeded = False
            result_obj: Any = None
            if self._provider_retry_fn is not None:
                try:
                    result_obj = self._provider_retry_fn(provider, recovery_input)
                    succeeded = result_obj is not None
                except Exception:
                    succeeded = False
            for rid in action.target_requirement_ids:
                if rid not in req_statuses:
                    if succeeded:
                        req_statuses[rid] = RequirementRecoveryStatus.RECOVERED
                        req_payloads[rid] = result_obj
                    else:
                        req_statuses[rid] = RequirementRecoveryStatus.FAILED_UNRECOVERABLE
            if succeeded:
                req_payloads["_recovered_payload"] = result_obj
            attempts.append(
                RecoveryAttempt(
                    attempt_number=1,
                    strategy=strat,
                    signature=signature,
                    succeeded=succeeded,
                    semantic_progress=succeeded,
                    provider_used=provider,
                    model_calls_consumed=1,
                    detail=f"Provider failover to {provider} {'succeeded' if succeeded else 'failed'}.",
                )
            )
            if succeeded:
                return RecoveryStatus.RECOVERED
            return (
                RecoveryStatus.PARTIALLY_RECOVERED
                if action.preserve_requirement_ids
                else RecoveryStatus.TERMINAL_FAILURE
            )

        # 11. Deterministic non-LLM lookup
        if strat == RecoveryStrategy.DETERMINISTIC_DIRECT_LOOKUP:
            any_recovered = False
            for rid in action.target_requirement_ids:
                if rid in req_statuses:
                    continue
                if rid in det_req_ids and self._deterministic_lookup_fn is not None:
                    spec = req_by_id.get(rid)
                    if spec is not None:
                        try:
                            val = self._deterministic_lookup_fn(
                                spec, recovery_input.authorized_folders
                            )
                            if val is not None:
                                any_recovered = True
                                degraded_ids.add(rid)
                                req_statuses[rid] = RequirementRecoveryStatus.RECOVERED_DEGRADED
                                req_payloads[rid] = val
                                continue
                        except Exception:
                            pass
                req_statuses[rid] = RequirementRecoveryStatus.FAILED_UNRECOVERABLE
            attempts.append(
                RecoveryAttempt(
                    attempt_number=1,
                    strategy=strat,
                    signature=signature,
                    succeeded=any_recovered,
                    semantic_progress=any_recovered,
                    degraded=True,
                    detail="Deterministic non-LLM lookup executed without guessing.",
                )
            )
            if any_recovered:
                all_ok = all(
                    req_statuses.get(r.requirement_id)
                    in (
                        RequirementRecoveryStatus.SUCCEEDED_BEFORE_FAILURE,
                        RequirementRecoveryStatus.RECOVERED,
                        RequirementRecoveryStatus.RECOVERED_DEGRADED,
                    )
                    for r in requirements
                    if r.authorized and r.in_scope
                )
                return RecoveryStatus.RECOVERED_DEGRADED if all_ok else RecoveryStatus.PARTIALLY_RECOVERED
            return (
                RecoveryStatus.PARTIALLY_RECOVERED
                if action.preserve_requirement_ids
                else RecoveryStatus.TERMINAL_FAILURE
            )

        # 12. Partial result preservation
        if strat == RecoveryStrategy.PARTIAL_RESULT_PRESERVATION:
            for rid in action.target_requirement_ids:
                if rid not in req_statuses:
                    if fe.failure_type in (
                        FailureType.AUTHORIZATION_DENIED,
                        FailureType.SAFETY_BLOCKED,
                        FailureType.SCOPE_RECHECK_ALL_REJECTED,
                        FailureType.SCOPE_RECHECK_PARTIAL_REJECTED,
                    ):
                        req_statuses[rid] = RequirementRecoveryStatus.BLOCKED_BY_AUTH_OR_POLICY
                    else:
                        req_statuses[rid] = RequirementRecoveryStatus.FAILED_UNRECOVERABLE
                    if fe.failure_type == FailureType.ENUMERATION_INCOMPLETE:
                        evidence_map[rid] = EvidenceSufficiency.ENUMERATION_TRUNCATED
            return RecoveryStatus.PARTIALLY_RECOVERED

        # 13. Controlled terminal failure
        for rid in action.target_requirement_ids:
            if rid not in req_statuses:
                if fe.failure_type in (
                    FailureType.AUTHORIZATION_DENIED,
                    FailureType.SAFETY_BLOCKED,
                    FailureType.SCOPE_RECHECK_ALL_REJECTED,
                ):
                    req_statuses[rid] = RequirementRecoveryStatus.BLOCKED_BY_AUTH_OR_POLICY
                else:
                    req_statuses[rid] = RequirementRecoveryStatus.FAILED_UNRECOVERABLE

        if fe.failure_type in (
            FailureType.AUTHORIZATION_DENIED,
            FailureType.SAFETY_BLOCKED,
            FailureType.SCOPE_RECHECK_ALL_REJECTED,
        ):
            return RecoveryStatus.POLICY_BLOCKED
        return RecoveryStatus.TERMINAL_FAILURE

    @staticmethod
    def _finalize_overall_status(
        *,
        tentative: RecoveryStatus,
        req_results: Dict[str, Any],
        fe_type: FailureType,
    ) -> RecoveryStatus:
        if tentative in (
            RecoveryStatus.CANCELLED,
            RecoveryStatus.CLARIFICATION_REQUIRED,
            RecoveryStatus.CONFIRMATION_REQUIRED,
            RecoveryStatus.RECONCILIATION_PENDING,
            RecoveryStatus.POLICY_BLOCKED,
        ):
            return tentative

        if not req_results:
            return tentative

        ok_set = {
            RequirementRecoveryStatus.SUCCEEDED_BEFORE_FAILURE,
            RequirementRecoveryStatus.RECOVERED,
            RequirementRecoveryStatus.RECOVERED_DEGRADED,
        }
        statuses = [r.status for r in req_results.values()]
        n_ok = sum(1 for s in statuses if s in ok_set)
        n_total = len(statuses)

        if n_ok == 0:
            if all(s == RequirementRecoveryStatus.BLOCKED_BY_AUTH_OR_POLICY for s in statuses):
                return RecoveryStatus.POLICY_BLOCKED
            return RecoveryStatus.TERMINAL_FAILURE
        if n_ok < n_total:
            return RecoveryStatus.PARTIALLY_RECOVERED
        if any(s == RequirementRecoveryStatus.RECOVERED_DEGRADED for s in statuses):
            return RecoveryStatus.RECOVERED_DEGRADED
        return RecoveryStatus.RECOVERED
