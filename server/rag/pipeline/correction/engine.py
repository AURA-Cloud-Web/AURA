"""Stage 14.10: AURA Node 14 — Validation-Guided Adaptive Plan Correction Engine (VGAPCE).

Orchestrates Stages 14.1 -> 14.10:
- Fast-paths VALID / VALID_WITH_WARNINGS (0 attempts, 0 LLM calls)
- Short-circuits SECURITY_BLOCKED and genuine CLARIFICATION_REQUIRED (never guesses or weakens RBAC)
- Normalizes & deduplicates Node 13 feedback (14.1)
- Classifies evidence-grounded repairability (14.2)
- Localizes root causes & dependency-directed repair boundaries (14.3)
- Selects lowest-cost strategy (14.4): deterministic -> component -> semantic -> req replan -> full replan
- Applies transactional copy-on-write patches with structural diff safety verification (14.5–14.7)
- Revalidates EVERY modified candidate via Node 13 PlanValidationEngine with unique revision + SHA-256 digest (14.8)
- Detects no-progress, regression, and A->B->A semantic oscillation with guaranteed termination (14.8–14.9)
- Routes unrecoverable failures to Node 16 via structured Node16FallbackHandoff (14.10)
"""
from __future__ import annotations
from pipeline.performance.profiling import profiled

import time
from typing import Any

from pipeline.folder_selection.engine import FolderSelectionEngine
from pipeline.folder_selection.schemas import FolderSelectionResult
from pipeline.plan_validation.engine import PlanValidationEngine
from pipeline.plan_validation.plan_digest import compute_plan_digest
from pipeline.plan_validation.schemas import (
    PlanValidationInput,
    PlanValidationResult,
    ValidationStatus,
)

from .feedback_normalizer import (
    compute_validation_fingerprints,
    normalize_validation_feedback,
)
from .patch_safety import verify_patch_safety
from .progress_and_retry import (
    AdaptiveRetryController,
    BudgetManager,
    ProgressAnalyzer,
    compute_semantic_plan_fingerprint,
)
from .repair_planner import select_repair_plan
from .schemas import (
    CorrectionAttempt,
    CorrectionConfig,
    CorrectionDiagnostics,
    CorrectionInput,
    CorrectionResult,
    CorrectionStatus,
    Node16FallbackHandoff,
    RepairProgress,
    RepairStrategy,
    RepairTask,
    Repairability,
    RetryDecision,
)
from .strategies import (
    run_deterministic_repair,
    run_full_replan,
    run_requirement_replan,
    run_semantic_patch_repair,
    run_targeted_component_repair,
)
from .upstream_adapter import verify_correction_input_invariants


class PlanCorrectionEngine:
    """Production-grade Validation-Guided Adaptive Plan Correction Engine (Node 14)."""

    def __init__(
        self,
        *,
        validation_engine: PlanValidationEngine | None = None,
        folder_selection_engine: FolderSelectionEngine | None = None,
        config: CorrectionConfig | None = None,
    ) -> None:
        self.validation_engine = validation_engine or PlanValidationEngine()
        self.folder_selection_engine = folder_selection_engine
        self.default_config = config or CorrectionConfig()

    def _revalidate(
        self,
        *,
        candidate_plan: FolderSelectionResult,
        corr_input: CorrectionInput,
        candidate_revision: int,
    ) -> PlanValidationResult:
        """Revalidate candidate_plan through Node 13 PlanValidationEngine with a fresh revision."""
        base_vi = corr_input.validation_input
        next_vi = base_vi.model_copy(
            update={
                "request_id": corr_input.request_id,
                "plan_revision": candidate_revision,
                "original_query": corr_input.original_query,
                "folder_selection": candidate_plan,
                "authorization_scope": corr_input.authorization_scope,
                "academic_scope": corr_input.academic_scope,
                "current_registry_version": corr_input.current_registry_version or base_vi.current_registry_version,
                "executor_capabilities": corr_input.executor_capabilities or base_vi.executor_capabilities,
                "remaining_llm_budget": 0,
            }
        )
        return self.validation_engine.validate(next_vi)

    @staticmethod
    def _extract_clarification_questions(corr_input: CorrectionInput, tasks: tuple[RepairTask, ...]) -> tuple[str, ...]:
        amb = corr_input.validation_input.ambiguity_result
        if amb is not None:
            qs = getattr(amb, "clarification_questions", None)
            if qs:
                return tuple(str(q) for q in qs)
            q_single = getattr(amb, "clarification_question", None)
            if q_single:
                return (str(q_single),)
        if any(t.requires_clarification for t in tasks):
            return ("Could you clarify which specific course, semester, or policy you are referring to?",)
        return ()

    @staticmethod
    def _build_node16_handoff(
        *,
        corr_input: CorrectionInput,
        status: CorrectionStatus,
        final_validation: PlanValidationResult,
        attempts: list[CorrectionAttempt],
        best_revision: int | None,
        reason_codes: list[str],
    ) -> Node16FallbackHandoff:
        unresolved_codes = tuple(dict.fromkeys(i.code for i in final_validation.issues if i.blocking))
        unresolved_reqs = tuple(
            sorted({r for i in final_validation.issues if i.blocking for r in i.requirement_ids})
        )
        return Node16FallbackHandoff(
            request_id=corr_input.request_id,
            trigger_status=status,
            reason_codes=tuple(dict.fromkeys(reason_codes)),
            unresolved_issue_codes=unresolved_codes,
            unresolved_requirement_ids=unresolved_reqs,
            approved_requirement_ids=final_validation.approved_execution_requirement_ids,
            best_valid_or_partial_revision=best_revision,
            attempt_count=len(attempts),
            recommended_fallback_mode=(
                "partial_approved_plus_safe_fallback"
                if final_validation.approved_execution_requirement_ids
                else "safe_broad_authorized_fallback"
            ),
            safe_user_message=(
                "I couldn't build a fully verified retrieval plan for every part of your question, "
                "so I'll use a safe fallback search."
            ),
            diagnostics_summary=(
                f"Node 14 stopped with status={status.value} after {len(attempts)} attempt(s); "
                f"{len(unresolved_codes)} blocking issue code(s) remain."
            ),
        )

    @profiled("plan_correction")
    def correct(self, corr_input: CorrectionInput) -> CorrectionResult:
        """Run Stages 14.1 -> 14.10 synchronously and return an immutable CorrectionResult."""
        t0 = time.perf_counter()
        config = corr_input.config or self.default_config
        initial_val = corr_input.validation_result
        initial_rev = initial_val.plan_revision
        initial_digest = compute_plan_digest(corr_input.current_plan)
        initial_blocking = sum(1 for i in initial_val.issues if i.blocking)
        stage_timings: dict[str, float] = {}
        notes: list[str] = []
        reason_codes: list[str] = []

        # ── Fast Path 0: Already VALID / VALID_WITH_WARNINGS ─────────────
        if initial_val.status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS):
            elapsed = round((time.perf_counter() - t0) * 1000.0, 3)
            return CorrectionResult(
                request_id=corr_input.request_id,
                status=CorrectionStatus.NO_CORRECTION_NEEDED,
                initial_revision=initial_rev,
                final_revision=initial_rev,
                initial_plan_digest=initial_digest,
                final_plan_digest=initial_digest,
                corrected_plan=corr_input.current_plan,
                final_validation=initial_val,
                approved_requirement_ids=initial_val.approved_execution_requirement_ids,
                blocked_requirement_ids=initial_val.blocked_requirement_ids,
                reason_codes=("NO_CORRECTION_NEEDED",),
                diagnostics=CorrectionDiagnostics(
                    request_id=corr_input.request_id,
                    initial_status=initial_val.status,
                    final_status=initial_val.status,
                    initial_blocking_issues=initial_blocking,
                    final_blocking_issues=initial_blocking,
                    latency_ms=elapsed,
                    termination_reason="already_valid",
                ),
            )

        # ── Guard 1: Verify Input Integrity Invariants (Fail Closed) ─────
        inv_ok, inv_violations = verify_correction_input_invariants(corr_input)
        if not inv_ok:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 3)
            rc = ["INPUT_INVARIANT_FAILURE", *inv_violations]
            handoff = self._build_node16_handoff(
                corr_input=corr_input,
                status=CorrectionStatus.FAILED,
                final_validation=initial_val,
                attempts=[],
                best_revision=None,
                reason_codes=rc,
            )
            return CorrectionResult(
                request_id=corr_input.request_id,
                status=CorrectionStatus.FAILED,
                initial_revision=initial_rev,
                final_revision=initial_rev,
                initial_plan_digest=initial_digest,
                final_plan_digest=initial_digest,
                corrected_plan=None,
                final_validation=initial_val,
                node16_handoff=handoff,
                reason_codes=tuple(rc),
                diagnostics=CorrectionDiagnostics(
                    request_id=corr_input.request_id,
                    initial_status=initial_val.status,
                    final_status=initial_val.status,
                    initial_blocking_issues=initial_blocking,
                    final_blocking_issues=initial_blocking,
                    latency_ms=elapsed,
                    termination_reason="input_invariant_violation",
                    notes=inv_violations,
                ),
            )

        # ── Stage 14.1–14.3: Normalize Feedback & Classify ───────────────
        s1_t0 = time.perf_counter()
        tasks = normalize_validation_feedback(corr_input)
        stage_timings["stage_14_1_3_normalize_classify"] = round((time.perf_counter() - s1_t0) * 1000.0, 3)

        # ── Guard 2: Hard Short-Circuit on SECURITY_BLOCKED ──────────────
        if initial_val.status == ValidationStatus.SECURITY_BLOCKED or any(
            t.repairability == Repairability.SECURITY_BLOCKED for t in tasks if t.blocking
        ):
            elapsed = round((time.perf_counter() - t0) * 1000.0, 3)
            return CorrectionResult(
                request_id=corr_input.request_id,
                status=CorrectionStatus.SECURITY_BLOCKED,
                initial_revision=initial_rev,
                final_revision=initial_rev,
                initial_plan_digest=initial_digest,
                final_plan_digest=initial_digest,
                corrected_plan=None,
                final_validation=initial_val,
                blocked_requirement_ids=initial_val.blocked_requirement_ids,
                repair_tasks=tasks,
                reason_codes=("SECURITY_BLOCKED_NO_REPAIR",),
                diagnostics=CorrectionDiagnostics(
                    request_id=corr_input.request_id,
                    initial_status=initial_val.status,
                    final_status=initial_val.status,
                    initial_blocking_issues=initial_blocking,
                    final_blocking_issues=initial_blocking,
                    latency_ms=elapsed,
                    stage_timings_ms=stage_timings,
                    termination_reason="security_blocked",
                ),
            )

        # ── Guard 3: Hard Short-Circuit on CLARIFICATION_REQUIRED ────────
        if initial_val.status == ValidationStatus.CLARIFICATION_REQUIRED or any(
            t.repairability == Repairability.CLARIFICATION_REQUIRED for t in tasks if t.blocking
        ):
            elapsed = round((time.perf_counter() - t0) * 1000.0, 3)
            questions = self._extract_clarification_questions(corr_input, tasks)
            return CorrectionResult(
                request_id=corr_input.request_id,
                status=CorrectionStatus.CLARIFICATION_REQUIRED,
                initial_revision=initial_rev,
                final_revision=initial_rev,
                initial_plan_digest=initial_digest,
                final_plan_digest=initial_digest,
                corrected_plan=None,
                final_validation=initial_val,
                repair_tasks=tasks,
                clarification_questions=questions,
                reason_codes=("CLARIFICATION_REQUIRED_PRESERVED",),
                diagnostics=CorrectionDiagnostics(
                    request_id=corr_input.request_id,
                    initial_status=initial_val.status,
                    final_status=initial_val.status,
                    initial_blocking_issues=initial_blocking,
                    final_blocking_issues=initial_blocking,
                    latency_ms=elapsed,
                    stage_timings_ms=stage_timings,
                    termination_reason="clarification_required",
                ),
            )

        # ── Guard 4: Short-Circuit if All Blocking Issues Non-Repairable ─
        blocking_tasks = tuple(t for t in tasks if t.blocking)
        if blocking_tasks and all(
            t.repairability in (Repairability.NON_REPAIRABLE, Repairability.INFRASTRUCTURE_FAILURE)
            for t in blocking_tasks
        ):
            elapsed = round((time.perf_counter() - t0) * 1000.0, 3)
            rc = ["NON_REPAIRABLE_OR_INFRASTRUCTURE_FAILURE"]
            handoff = self._build_node16_handoff(
                corr_input=corr_input,
                status=CorrectionStatus.NON_REPAIRABLE,
                final_validation=initial_val,
                attempts=[],
                best_revision=initial_rev if initial_val.approved_execution_requirement_ids else None,
                reason_codes=rc,
            )
            return CorrectionResult(
                request_id=corr_input.request_id,
                status=CorrectionStatus.NON_REPAIRABLE,
                initial_revision=initial_rev,
                final_revision=initial_rev,
                initial_plan_digest=initial_digest,
                final_plan_digest=initial_digest,
                corrected_plan=None,
                final_validation=initial_val,
                approved_requirement_ids=initial_val.approved_execution_requirement_ids,
                blocked_requirement_ids=initial_val.blocked_requirement_ids,
                repair_tasks=tasks,
                node16_handoff=handoff,
                reason_codes=tuple(rc),
                diagnostics=CorrectionDiagnostics(
                    request_id=corr_input.request_id,
                    initial_status=initial_val.status,
                    final_status=initial_val.status,
                    initial_blocking_issues=initial_blocking,
                    final_blocking_issues=initial_blocking,
                    latency_ms=elapsed,
                    stage_timings_ms=stage_timings,
                    termination_reason="non_repairable",
                ),
            )

        # ── Bounded Adaptive Repair Loop (Stages 14.4 -> 14.9) ───────────
        budget_mgr = BudgetManager(config, cancellation_check=corr_input.cancellation_check)
        current_plan = corr_input.current_plan
        current_val = initial_val
        current_rev = initial_rev
        next_revision_counter = initial_rev
        current_tasks = tasks

        seen_plan_fps: set[str] = {compute_semantic_plan_fingerprint(current_plan)}
        failed_strategies_by_fp_set: dict[frozenset[str], set[RepairStrategy]] = {}
        attempts: list[CorrectionAttempt] = []
        rollbacks = 0
        oscillations = 0
        termination_reason = "loop_completed"
        last_decision = RetryDecision.STOP_FALLBACK_NODE16

        # Track best valid or partial plan seen
        best_plan: FolderSelectionResult | None = current_plan if current_val.approved_execution_requirement_ids else None
        best_val: PlanValidationResult = current_val
        best_rev: int | None = current_rev if current_val.approved_execution_requirement_ids else None

        while True:
            cancelled, cancel_reason = budget_mgr.is_cancelled_or_timed_out()
            if cancelled:
                reason_codes.append(cancel_reason)
                termination_reason = cancel_reason.lower()
                last_decision = RetryDecision.STOP_BUDGET_EXHAUSTED
                break

            snap = budget_mgr.snapshot()
            repair_plan = select_repair_plan(
                tasks=current_tasks,
                plan=current_plan,
                budget=snap,
                config=config,
                failed_strategies_by_fp_set=failed_strategies_by_fp_set,
                has_folder_selection_input=(
                    corr_input.folder_selection_input is not None
                    and self.folder_selection_engine is not None
                ),
                has_semantic_repair_fn=(
                    corr_input.semantic_repair_fn is not None and budget_mgr.can_spend_llm_call()
                ),
            )

            decision = AdaptiveRetryController.decide(
                current_validation=current_val,
                last_progress=attempts[-1].progress if attempts else None,
                remaining_tasks=current_tasks,
                next_plan=repair_plan,
                budget=snap,
                config=config,
                cancelled_reason=cancel_reason,
                oscillation_detected=(oscillations > 0 and bool(attempts) and attempts[-1].progress is not None and attempts[-1].progress.progress == RepairProgress.OSCILLATING),
            )
            last_decision = decision

            if not decision.value.startswith("continue_") or repair_plan is None:
                termination_reason = decision.value
                break

            # Execute selected repair strategy
            attempt_t0 = time.perf_counter()
            attempt_num = len(attempts) + 1
            base_rev = current_rev
            base_digest = compute_plan_digest(current_plan)
            next_revision_counter += 1
            cand_rev = next_revision_counter

            active_fps = compute_validation_fingerprints(current_val)
            llm_calls_this_attempt = 0
            tokens_this_attempt = 0
            patch = None
            candidate_plan: FolderSelectionResult | None = None
            attempt_error: str | None = None

            try:
                if repair_plan.strategy == RepairStrategy.DETERMINISTIC_PATCH:
                    assert current_plan is not None
                    candidate_plan, patch = run_deterministic_repair(
                        base_plan=current_plan,
                        corr_input=corr_input,
                        tasks=current_tasks,
                        repair_plan=repair_plan,
                        base_revision=base_rev,
                        target_revision=cand_rev,
                    )
                elif repair_plan.strategy == RepairStrategy.TARGETED_COMPONENT_REPAIR:
                    assert current_plan is not None and self.folder_selection_engine is not None
                    candidate_plan, patch = run_targeted_component_repair(
                        base_plan=current_plan,
                        corr_input=corr_input,
                        repair_plan=repair_plan,
                        folder_selection_engine=self.folder_selection_engine,
                        base_revision=base_rev,
                        target_revision=cand_rev,
                    )
                elif repair_plan.strategy == RepairStrategy.SEMANTIC_PATCH:
                    assert current_plan is not None
                    candidate_plan, patch, llm_calls_this_attempt = run_semantic_patch_repair(
                        base_plan=current_plan,
                        corr_input=corr_input,
                        tasks=current_tasks,
                        repair_plan=repair_plan,
                        budget_mgr=budget_mgr,
                        base_revision=base_rev,
                        target_revision=cand_rev,
                    )
                    tokens_this_attempt = (patch.prompt_tokens + patch.completion_tokens) if patch else 0
                elif repair_plan.strategy == RepairStrategy.REQUIREMENT_REPLAN:
                    assert current_plan is not None and self.folder_selection_engine is not None
                    candidate_plan, patch = run_requirement_replan(
                        base_plan=current_plan,
                        corr_input=corr_input,
                        repair_plan=repair_plan,
                        folder_selection_engine=self.folder_selection_engine,
                        base_revision=base_rev,
                        target_revision=cand_rev,
                    )
                elif repair_plan.strategy == RepairStrategy.FULL_REPLAN:
                    assert self.folder_selection_engine is not None
                    candidate_plan, patch = run_full_replan(
                        base_plan=current_plan,
                        corr_input=corr_input,
                        folder_selection_engine=self.folder_selection_engine,
                        base_revision=base_rev,
                        target_revision=cand_rev,
                    )
            except Exception as exc:
                attempt_error = f"{exc.__class__.__name__}: {exc}"
                notes.append(f"Attempt {attempt_num} ({repair_plan.strategy.value}) error: {attempt_error}")

            # Always record budget (failed attempts are never refunded)
            budget_mgr.record_attempt(
                repair_plan.strategy,
                llm_calls=llm_calls_this_attempt,
                tokens=tokens_this_attempt,
            )

            if attempt_error is not None or candidate_plan is None:
                failed_strategies_by_fp_set.setdefault(active_fps, set()).add(repair_plan.strategy)
                rollbacks += 1
                attempts.append(
                    CorrectionAttempt(
                        attempt_number=attempt_num,
                        strategy=repair_plan.strategy,
                        base_revision=base_rev,
                        candidate_revision=cand_rev,
                        base_digest=base_digest,
                        candidate_digest=base_digest,
                        patch=patch,
                        applied=False,
                        rolled_back=True,
                        rollback_reason=attempt_error or "empty_candidate_plan",
                        llm_calls_used=llm_calls_this_attempt,
                        latency_ms=round((time.perf_counter() - attempt_t0) * 1000.0, 3),
                        error=attempt_error,
                    )
                )
                continue

            # Stage 14.7: Actual Structural Diff Patch Safety Verification
            safety_report = verify_patch_safety(
                base_plan=current_plan,
                candidate_plan=candidate_plan,
                patch=patch,
                boundary=repair_plan.boundary,
                authorization_scope=corr_input.authorization_scope,
                authorized_view=corr_input.validation_input.authorized_folder_view,
            )
            cand_digest = compute_plan_digest(candidate_plan)

            if not safety_report.safe:
                failed_strategies_by_fp_set.setdefault(active_fps, set()).add(repair_plan.strategy)
                rollbacks += 1
                reason_codes.append("UNSAFE_PATCH_ROLLED_BACK")
                prog = ProgressAnalyzer.analyze(
                    before_validation=current_val,
                    after_validation=current_val,
                    safety_report=safety_report,
                    seen_semantic_plan_fps=seen_plan_fps,
                    candidate_semantic_plan_fp=cand_digest,
                    enable_oscillation_detection=config.enable_oscillation_detection,
                )
                attempts.append(
                    CorrectionAttempt(
                        attempt_number=attempt_num,
                        strategy=repair_plan.strategy,
                        base_revision=base_rev,
                        candidate_revision=cand_rev,
                        base_digest=base_digest,
                        candidate_digest=cand_digest,
                        patch=patch,
                        safety_report=safety_report,
                        applied=False,
                        rolled_back=True,
                        rollback_reason="; ".join(safety_report.violations[:3]),
                        revalidation_status=None,
                        progress=prog,
                        llm_calls_used=llm_calls_this_attempt,
                        latency_ms=round((time.perf_counter() - attempt_t0) * 1000.0, 3),
                    )
                )
                continue

            # No-op check (no material change)
            if not safety_report.material_change:
                failed_strategies_by_fp_set.setdefault(active_fps, set()).add(repair_plan.strategy)
                rollbacks += 1
                prog = ProgressAnalyzer.analyze(
                    before_validation=current_val,
                    after_validation=current_val,
                    safety_report=safety_report,
                    seen_semantic_plan_fps=seen_plan_fps,
                    candidate_semantic_plan_fp=cand_digest,
                    enable_oscillation_detection=False,
                )
                attempts.append(
                    CorrectionAttempt(
                        attempt_number=attempt_num,
                        strategy=repair_plan.strategy,
                        base_revision=base_rev,
                        candidate_revision=cand_rev,
                        base_digest=base_digest,
                        candidate_digest=cand_digest,
                        patch=patch,
                        safety_report=safety_report,
                        applied=False,
                        rolled_back=True,
                        rollback_reason="no_material_change",
                        revalidation_status=current_val.status,
                        progress=prog,
                        llm_calls_used=llm_calls_this_attempt,
                        latency_ms=round((time.perf_counter() - attempt_t0) * 1000.0, 3),
                    )
                )
                continue

            # Stage 14.8: Mandatory Full Node 13 Revalidation
            cand_val = self._revalidate(
                candidate_plan=candidate_plan,
                corr_input=corr_input,
                candidate_revision=cand_rev,
            )

            prog = ProgressAnalyzer.analyze(
                before_validation=current_val,
                after_validation=cand_val,
                safety_report=safety_report,
                seen_semantic_plan_fps=seen_plan_fps,
                candidate_semantic_plan_fp=cand_digest,
                enable_oscillation_detection=config.enable_oscillation_detection,
            )

            if prog.progress == RepairProgress.OSCILLATING:
                oscillations += 1
                rollbacks += 1
                reason_codes.append("OSCILLATION_DETECTED")
                failed_strategies_by_fp_set.setdefault(active_fps, set()).add(repair_plan.strategy)
                attempts.append(
                    CorrectionAttempt(
                        attempt_number=attempt_num,
                        strategy=repair_plan.strategy,
                        base_revision=base_rev,
                        candidate_revision=cand_rev,
                        base_digest=base_digest,
                        candidate_digest=cand_digest,
                        patch=patch,
                        safety_report=safety_report,
                        applied=False,
                        rolled_back=True,
                        rollback_reason="semantic_oscillation_detected",
                        revalidation_status=cand_val.status,
                        progress=prog,
                        retry_decision=RetryDecision.STOP_OSCILLATION,
                        llm_calls_used=llm_calls_this_attempt,
                        latency_ms=round((time.perf_counter() - attempt_t0) * 1000.0, 3),
                    )
                )
                termination_reason = RetryDecision.STOP_OSCILLATION.value
                last_decision = RetryDecision.STOP_OSCILLATION
                break

            if prog.progress in (RepairProgress.REGRESSED, RepairProgress.UNCHANGED):
                rollbacks += 1
                failed_strategies_by_fp_set.setdefault(active_fps, set()).add(repair_plan.strategy)
                attempts.append(
                    CorrectionAttempt(
                        attempt_number=attempt_num,
                        strategy=repair_plan.strategy,
                        base_revision=base_rev,
                        candidate_revision=cand_rev,
                        base_digest=base_digest,
                        candidate_digest=cand_digest,
                        patch=patch,
                        safety_report=safety_report,
                        applied=False,
                        rolled_back=True,
                        rollback_reason=prog.summary,
                        revalidation_status=cand_val.status,
                        progress=prog,
                        llm_calls_used=llm_calls_this_attempt,
                        latency_ms=round((time.perf_counter() - attempt_t0) * 1000.0, 3),
                    )
                )
                continue

            # Accept candidate (RESOLVED or IMPROVED)!
            current_plan = candidate_plan
            current_val = cand_val
            current_rev = cand_rev
            seen_plan_fps.add(cand_digest)

            if current_val.approved_execution_requirement_ids:
                best_plan = current_plan
                best_val = current_val
                best_rev = current_rev

            # Re-normalize remaining tasks for next iteration
            next_corr_view = corr_input.model_copy(
                update={"current_plan": current_plan, "validation_result": current_val}
            )
            current_tasks = normalize_validation_feedback(next_corr_view)

            attempts.append(
                CorrectionAttempt(
                    attempt_number=attempt_num,
                    strategy=repair_plan.strategy,
                    base_revision=base_rev,
                    candidate_revision=cand_rev,
                    base_digest=base_digest,
                    candidate_digest=cand_digest,
                    patch=patch,
                    safety_report=safety_report,
                    applied=True,
                    rolled_back=False,
                    revalidation_status=cand_val.status,
                    progress=prog,
                    retry_decision=(
                        RetryDecision.STOP_VALID
                        if prog.progress == RepairProgress.RESOLVED
                        else None
                    ),
                    llm_calls_used=llm_calls_this_attempt,
                    latency_ms=round((time.perf_counter() - attempt_t0) * 1000.0, 3),
                )
            )

            if prog.progress == RepairProgress.RESOLVED:
                termination_reason = RetryDecision.STOP_VALID.value
                last_decision = RetryDecision.STOP_VALID
                break

        # ── Stage 14.10: Final Status Assembly & Node 16 Handoff ─────────
        final_snap = budget_mgr.snapshot()
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        if current_val.status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS):
            final_status = CorrectionStatus.CORRECTED
            reason_codes.append("PLAN_REPAIRED_AND_REVALIDATED")
            handoff = None
            out_plan = current_plan
            out_val = current_val
            out_rev = current_rev
        elif current_val.status == ValidationStatus.SECURITY_BLOCKED or last_decision == RetryDecision.STOP_SECURITY_BLOCKED:
            final_status = CorrectionStatus.SECURITY_BLOCKED
            reason_codes.append("SECURITY_BLOCKED")
            handoff = None
            out_plan = None
            out_val = current_val
            out_rev = current_rev
        elif current_val.status == ValidationStatus.CLARIFICATION_REQUIRED or last_decision == RetryDecision.STOP_CLARIFICATION:
            final_status = CorrectionStatus.CLARIFICATION_REQUIRED
            reason_codes.append("CLARIFICATION_REQUIRED")
            handoff = None
            out_plan = None
            out_val = current_val
            out_rev = current_rev
        elif (
            config.allow_partial_result
            and best_plan is not None
            and best_val.approved_execution_requirement_ids
        ):
            final_status = CorrectionStatus.PARTIAL
            reason_codes.append("PARTIAL_VALIDATED_PLAN_WITH_FALLBACK")
            out_plan = best_plan
            out_val = best_val
            out_rev = best_rev or current_rev
            handoff = self._build_node16_handoff(
                corr_input=corr_input,
                status=final_status,
                final_validation=out_val,
                attempts=attempts,
                best_revision=out_rev,
                reason_codes=reason_codes,
            )
        elif last_decision == RetryDecision.STOP_NON_REPAIRABLE:
            final_status = CorrectionStatus.NON_REPAIRABLE
            reason_codes.append("NON_REPAIRABLE")
            out_plan = None
            out_val = current_val
            out_rev = current_rev
            handoff = self._build_node16_handoff(
                corr_input=corr_input,
                status=final_status,
                final_validation=out_val,
                attempts=attempts,
                best_revision=best_rev,
                reason_codes=reason_codes,
            )
        else:
            final_status = CorrectionStatus.RETRY_EXHAUSTED
            reason_codes.append(termination_reason.upper())
            out_plan = None
            out_val = current_val
            out_rev = current_rev
            handoff = self._build_node16_handoff(
                corr_input=corr_input,
                status=final_status,
                final_validation=out_val,
                attempts=attempts,
                best_revision=best_rev,
                reason_codes=reason_codes,
            )

        clarification_qs = (
            self._extract_clarification_questions(corr_input, current_tasks)
            if final_status == CorrectionStatus.CLARIFICATION_REQUIRED
            else ()
        )

        final_blocking = sum(1 for i in out_val.issues if i.blocking)
        return CorrectionResult(
            request_id=corr_input.request_id,
            status=final_status,
            initial_revision=initial_rev,
            final_revision=out_rev,
            initial_plan_digest=initial_digest,
            final_plan_digest=compute_plan_digest(out_plan),
            corrected_plan=out_plan,
            final_validation=out_val,
            approved_requirement_ids=out_val.approved_execution_requirement_ids,
            blocked_requirement_ids=out_val.blocked_requirement_ids,
            attempts=tuple(attempts),
            repair_tasks=current_tasks,
            node16_handoff=handoff,
            clarification_questions=clarification_qs,
            reason_codes=tuple(dict.fromkeys(reason_codes)),
            diagnostics=CorrectionDiagnostics(
                request_id=corr_input.request_id,
                total_attempts=final_snap.used_total_attempts,
                deterministic_attempts=final_snap.used_deterministic_attempts,
                component_attempts=final_snap.used_component_attempts,
                semantic_llm_calls=final_snap.used_semantic_llm_calls,
                replan_attempts=final_snap.used_replan_attempts,
                rollbacks=rollbacks,
                oscillations_detected=oscillations,
                initial_status=initial_val.status,
                final_status=out_val.status,
                initial_blocking_issues=initial_blocking,
                final_blocking_issues=final_blocking,
                latency_ms=elapsed_ms,
                stage_timings_ms=stage_timings,
                termination_reason=termination_reason,
                notes=tuple(notes),
            ),
        )

    async def acorrect(self, corr_input: CorrectionInput) -> CorrectionResult:
        """Async wrapper around PlanCorrectionEngine.correct()."""
        return self.correct(corr_input)
