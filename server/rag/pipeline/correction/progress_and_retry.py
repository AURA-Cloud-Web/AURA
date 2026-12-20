"""Stages 14.8 & 14.9: Revalidation Progress Analysis, Semantic Cycle Detection, Budget Manager & Adaptive Retry Controller."""
from __future__ import annotations

import time
from typing import Callable

from pipeline.folder_selection.schemas import FolderSelectionResult
from pipeline.plan_validation.issue_codes import ISSUE_SPECS
from pipeline.plan_validation.plan_digest import compute_plan_digest
from pipeline.plan_validation.schemas import PlanValidationResult, ValidationStatus

from .feedback_normalizer import compute_validation_fingerprints
from .schemas import (
    CorrectionBudget,
    CorrectionConfig,
    PatchSafetyReport,
    ProgressReport,
    RepairPlan,
    RepairProgress,
    RepairStrategy,
    RepairTask,
    Repairability,
    RetryDecision,
)


def compute_semantic_plan_fingerprint(plan: FolderSelectionResult | None) -> str:
    """Canonical semantic plan fingerprint independent of revision numbers or timings.

    Uses Node 13's canonical SHA-256 `compute_plan_digest` which already excludes
    revision numbers, latencies, and non-semantic diagnostics.
    """
    return compute_plan_digest(plan)


def _has_security_issue(val: PlanValidationResult) -> bool:
    if val.status == ValidationStatus.SECURITY_BLOCKED:
        return True
    for issue in val.issues:
        spec = ISSUE_SPECS.get(issue.code)
        if spec and spec.is_security:
            return True
    return False


def _blocking_count(val: PlanValidationResult) -> int:
    return sum(1 for i in val.issues if i.blocking)


def _warning_count(val: PlanValidationResult) -> int:
    return sum(1 for i in val.issues if not i.blocking and i.severity == "warning")


class ProgressAnalyzer:
    """Stage 14.8: Strict hard-invariant-first progress comparison between Node 13 validations."""

    @staticmethod
    def analyze(
        *,
        before_validation: PlanValidationResult,
        after_validation: PlanValidationResult,
        safety_report: PatchSafetyReport | None,
        seen_semantic_plan_fps: set[str],
        candidate_semantic_plan_fp: str,
        enable_oscillation_detection: bool = True,
    ) -> ProgressReport:
        before_fps = compute_validation_fingerprints(before_validation)
        after_fps = compute_validation_fingerprints(after_validation)
        before_block = _blocking_count(before_validation)
        after_block = _blocking_count(after_validation)
        before_warn = _warning_count(before_validation)
        after_warn = _warning_count(after_validation)

        resolved = tuple(sorted(before_fps - after_fps))
        remaining = tuple(sorted(after_fps))
        new_fps = tuple(sorted(after_fps - before_fps))

        # 1. Unsafe patch takes highest precedence
        if safety_report is not None and not safety_report.safe:
            return ProgressReport(
                progress=RepairProgress.UNSAFE_PATCH,
                hard_invariant_regressed=True,
                security_regressed=bool(safety_report.touched_immutable_fields),
                resolved_fingerprints=resolved,
                remaining_fingerprints=remaining,
                new_fingerprints=new_fps,
                before_blocking_count=before_block,
                after_blocking_count=after_block,
                before_warning_count=before_warn,
                after_warning_count=after_warn,
                summary=f"Patch rejected by safety verifier: {', '.join(safety_report.violations[:3])}",
            )

        # 2. Hard security / privacy invariant regression ALWAYS overrides issue count reductions
        before_sec = _has_security_issue(before_validation)
        after_sec = _has_security_issue(after_validation)
        if after_sec and not before_sec:
            return ProgressReport(
                progress=RepairProgress.REGRESSED,
                hard_invariant_regressed=True,
                security_regressed=True,
                resolved_fingerprints=resolved,
                remaining_fingerprints=remaining,
                new_fingerprints=new_fps,
                before_blocking_count=before_block,
                after_blocking_count=after_block,
                before_warning_count=before_warn,
                after_warning_count=after_warn,
                summary="Hard security/privacy invariant regressed after repair.",
            )

        # 3. Full resolution
        if after_validation.status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS):
            return ProgressReport(
                progress=RepairProgress.RESOLVED,
                resolved_fingerprints=resolved,
                remaining_fingerprints=remaining,
                new_fingerprints=new_fps,
                before_blocking_count=before_block,
                after_blocking_count=after_block,
                before_warning_count=before_warn,
                after_warning_count=after_warn,
                summary=f"Plan validated with status {after_validation.status.value}.",
            )

        # 4. Semantic oscillation / cycle detection (A -> B -> A)
        if enable_oscillation_detection and candidate_semantic_plan_fp in seen_semantic_plan_fps:
            return ProgressReport(
                progress=RepairProgress.OSCILLATING,
                resolved_fingerprints=resolved,
                remaining_fingerprints=remaining,
                new_fingerprints=new_fps,
                before_blocking_count=before_block,
                after_blocking_count=after_block,
                before_warning_count=before_warn,
                after_warning_count=after_warn,
                summary="Candidate plan matches a previously visited semantic state (oscillation detected).",
            )

        # 5. Regression check: blocking issues increased, or new blocking issues appeared without net reduction
        if after_block > before_block:
            return ProgressReport(
                progress=RepairProgress.REGRESSED,
                resolved_fingerprints=resolved,
                remaining_fingerprints=remaining,
                new_fingerprints=new_fps,
                before_blocking_count=before_block,
                after_blocking_count=after_block,
                before_warning_count=before_warn,
                after_warning_count=after_warn,
                summary=f"Blocking issues increased from {before_block} to {after_block}.",
            )

        # 6. Strict improvement: fewer blocking issues OR same count with fewer warnings & resolved issues
        if after_block < before_block or (
            len(resolved) > 0 and len(new_fps) == 0
        ) or (
            after_block == before_block and after_warn < before_warn and len(new_fps) == 0
        ):
            return ProgressReport(
                progress=RepairProgress.IMPROVED,
                resolved_fingerprints=resolved,
                remaining_fingerprints=remaining,
                new_fingerprints=new_fps,
                before_blocking_count=before_block,
                after_blocking_count=after_block,
                before_warning_count=before_warn,
                after_warning_count=after_warn,
                summary=f"Resolved {len(resolved)} blocking issue(s); {after_block} remaining.",
            )

        # 7. Unchanged (same fingerprint set or zero net progress)
        if after_fps == before_fps or (safety_report is not None and not safety_report.material_change):
            return ProgressReport(
                progress=RepairProgress.UNCHANGED,
                resolved_fingerprints=resolved,
                remaining_fingerprints=remaining,
                new_fingerprints=new_fps,
                before_blocking_count=before_block,
                after_blocking_count=after_block,
                before_warning_count=before_warn,
                after_warning_count=after_warn,
                summary="No net reduction in blocking validation issues.",
            )

        # 8. Swapped blocking issues with same count -> treat as regressed/no-progress to prevent drift
        return ProgressReport(
            progress=RepairProgress.REGRESSED,
            resolved_fingerprints=resolved,
            remaining_fingerprints=remaining,
            new_fingerprints=new_fps,
            before_blocking_count=before_block,
            after_blocking_count=after_block,
            before_warning_count=before_warn,
            after_warning_count=after_warn,
            summary="New blocking issues introduced without net reduction.",
        )


class BudgetManager:
    """Subordinate budget manager coordinating local CorrectionBudget with request-wide model_call_budget."""

    def __init__(
        self,
        config: CorrectionConfig,
        *,
        cancellation_check: Callable[[], bool] | None = None,
    ) -> None:
        self._start_t = time.perf_counter()
        self._cancellation_check = cancellation_check
        self._budget = CorrectionBudget(
            max_total_attempts=config.max_total_attempts,
            max_deterministic_attempts=config.max_deterministic_attempts,
            max_component_attempts=config.max_component_attempts,
            max_semantic_llm_calls=config.max_semantic_llm_calls,
            max_replan_attempts=config.max_replan_attempts,
            max_latency_ms=config.max_latency_ms,
            max_semantic_tokens=config.max_semantic_tokens,
        )

    def snapshot(self) -> CorrectionBudget:
        elapsed = round((time.perf_counter() - self._start_t) * 1000.0, 3)
        return self._budget.model_copy(update={"elapsed_ms": elapsed})

    def is_cancelled_or_timed_out(self) -> tuple[bool, str]:
        if self._cancellation_check is not None:
            try:
                if self._cancellation_check():
                    return (True, "CLIENT_CANCELLED")
            except Exception:
                return (True, "CLIENT_CANCELLED")

        snap = self.snapshot()
        if snap.elapsed_ms >= snap.max_latency_ms:
            return (True, "CORRECTION_LATENCY_BUDGET_EXCEEDED")

        # Check request-wide model_call_budget deadline & disconnect if active
        try:
            from pipeline import model_call_budget as mcb

            if mcb.in_chat_request():
                rem_s = mcb.remaining_seconds()
                if rem_s is not None and rem_s <= 0.25:
                    return (True, "REQUEST_DEADLINE_EXCEEDED")
                try:
                    mcb.check_client_connected()
                except Exception:
                    return (True, "CLIENT_DISCONNECTED")
        except Exception:
            pass

        return (False, "")

    def can_spend_llm_call(self) -> bool:
        snap = self.snapshot()
        if snap.used_semantic_llm_calls >= snap.max_semantic_llm_calls:
            return False
        try:
            from pipeline import model_call_budget as mcb

            if mcb.in_chat_request():
                rem = mcb.remaining_calls()
                if rem is not None and rem <= 0:
                    return False
        except Exception:
            pass
        return True

    def record_attempt(
        self,
        strategy: RepairStrategy,
        *,
        llm_calls: int = 0,
        tokens: int = 0,
    ) -> CorrectionBudget:
        """Record an attempt (even if failed — attempts are never refunded)."""
        updates: dict[str, int] = {
            "used_total_attempts": self._budget.used_total_attempts + 1,
            "used_semantic_llm_calls": self._budget.used_semantic_llm_calls + llm_calls,
            "used_semantic_tokens": self._budget.used_semantic_tokens + tokens,
        }
        if strategy == RepairStrategy.DETERMINISTIC_PATCH:
            updates["used_deterministic_attempts"] = self._budget.used_deterministic_attempts + 1
        elif strategy == RepairStrategy.TARGETED_COMPONENT_REPAIR:
            updates["used_component_attempts"] = self._budget.used_component_attempts + 1
        elif strategy in (RepairStrategy.REQUIREMENT_REPLAN, RepairStrategy.FULL_REPLAN):
            updates["used_replan_attempts"] = self._budget.used_replan_attempts + 1

        self._budget = self._budget.model_copy(update=updates)
        return self.snapshot()


class AdaptiveRetryController:
    """Stage 14.9: Deterministic retry decision controller guaranteeing bounded termination."""

    @staticmethod
    def decide(
        *,
        current_validation: PlanValidationResult,
        last_progress: ProgressReport | None,
        remaining_tasks: tuple[RepairTask, ...],
        next_plan: RepairPlan | None,
        budget: CorrectionBudget,
        config: CorrectionConfig,
        cancelled_reason: str = "",
        oscillation_detected: bool = False,
    ) -> RetryDecision:
        # 1. Hard stop: valid
        if current_validation.status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS):
            return RetryDecision.STOP_VALID

        # 2. Hard stop: security blocked
        if current_validation.status == ValidationStatus.SECURITY_BLOCKED or any(
            t.repairability == Repairability.SECURITY_BLOCKED for t in remaining_tasks if t.blocking
        ):
            return RetryDecision.STOP_SECURITY_BLOCKED

        # 3. Hard stop: clarification required
        if current_validation.status == ValidationStatus.CLARIFICATION_REQUIRED or any(
            t.repairability == Repairability.CLARIFICATION_REQUIRED for t in remaining_tasks if t.blocking
        ):
            return RetryDecision.STOP_CLARIFICATION

        # 4. Cancellation / deadline
        if cancelled_reason:
            return RetryDecision.STOP_BUDGET_EXHAUSTED

        # 5. Oscillation detected
        if oscillation_detected or (last_progress and last_progress.progress == RepairProgress.OSCILLATING):
            return RetryDecision.STOP_OSCILLATION

        # 6. All remaining blocking tasks are non-repairable or infrastructure failures
        blocking = tuple(t for t in remaining_tasks if t.blocking)
        if blocking and all(
            t.repairability in (Repairability.NON_REPAIRABLE, Repairability.INFRASTRUCTURE_FAILURE)
            for t in blocking
        ):
            return RetryDecision.STOP_NON_REPAIRABLE

        # 7. Budget exhausted
        if (
            budget.used_total_attempts >= budget.max_total_attempts
            or budget.elapsed_ms >= budget.max_latency_ms
        ):
            if config.allow_partial_result and current_validation.approved_execution_requirement_ids:
                return RetryDecision.STOP_PARTIAL_VALID
            return RetryDecision.STOP_BUDGET_EXHAUSTED

        # 8. No viable next repair strategy available
        if next_plan is None:
            if last_progress and last_progress.progress in (
                RepairProgress.UNCHANGED,
                RepairProgress.REGRESSED,
                RepairProgress.UNSAFE_PATCH,
            ):
                return RetryDecision.STOP_NO_PROGRESS
            if config.allow_partial_result and current_validation.approved_execution_requirement_ids:
                return RetryDecision.STOP_PARTIAL_VALID
            return RetryDecision.STOP_FALLBACK_NODE16

        # 9. Map next_plan strategy to explicit CONTINUE_* decision
        strategy_to_decision = {
            RepairStrategy.DETERMINISTIC_PATCH: RetryDecision.CONTINUE_DETERMINISTIC,
            RepairStrategy.TARGETED_COMPONENT_REPAIR: RetryDecision.CONTINUE_COMPONENT_REPAIR,
            RepairStrategy.SEMANTIC_PATCH: RetryDecision.CONTINUE_SEMANTIC_REPAIR,
            RepairStrategy.REQUIREMENT_REPLAN: RetryDecision.CONTINUE_REQUIREMENT_REPLAN,
            RepairStrategy.FULL_REPLAN: RetryDecision.CONTINUE_FULL_REPLAN,
        }
        return strategy_to_decision[next_plan.strategy]
