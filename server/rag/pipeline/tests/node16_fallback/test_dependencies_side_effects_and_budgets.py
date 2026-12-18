"""Tests for Stages 16.7 (Dependencies & Reconciliation), 16.9 (Budgets & Loop Guard), and 16.10 (Result & Directives)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import pytest

from pipeline.fallback import (
    CacheEligibility,
    DependencyKind,
    ExecutionReconciler,
    ExecutionRecord,
    FailureType,
    LoopGuard,
    OperationKind,
    Recoverability,
    RecoveryBudgetTracker,
    RecoveryBudgetView,
    RecoveryConfig,
    RecoveryStatus,
    RecoveryStrategy,
    RequirementRecoveryStatus,
    SideEffectStatus,
    build_recovery_directives,
    build_recovery_result,
    capture_failure,
    compute_cache_eligibility,
    plan_stream_recovery,
    resolve_requirement_dependencies,
)
from .conftest import make_input, make_req


class TestDependencyPropagation:
    def test_preserves_independent_requirements_and_blocks_mandatory_dependents(self):
        r1 = make_req("r1", "Step 1")
        r2 = make_req("r2", "Step 2 depends on r1", depends_on=["r1"], dependency_kind=DependencyKind.MANDATORY)
        r3 = make_req("r3", "Step 3 transitive on r2", depends_on=["r2"], dependency_kind=DependencyKind.MANDATORY)
        r4 = make_req("r4", "Independent requirement")

        res = resolve_requirement_dependencies(
            [r1, r2, r3, r4],
            {
                "r1": RequirementRecoveryStatus.FAILED_UNRECOVERABLE,
                "r2": RequirementRecoveryStatus.RECOVERED,
                "r3": RequirementRecoveryStatus.RECOVERED,
                "r4": RequirementRecoveryStatus.SUCCEEDED_BEFORE_FAILURE,
            },
            {"r4": {"answer": "preserved"}},
        )
        assert set(res.keys()) == {"r1", "r2", "r3", "r4"}
        assert res["r1"].status == RequirementRecoveryStatus.FAILED_UNRECOVERABLE
        assert res["r2"].status == RequirementRecoveryStatus.BLOCKED_BY_DEPENDENCY
        assert res["r3"].status == RequirementRecoveryStatus.BLOCKED_BY_DEPENDENCY
        assert res["r4"].status == RequirementRecoveryStatus.SUCCEEDED_BEFORE_FAILURE
        assert res["r4"].result_payload == {"answer": "preserved"}

    def test_optional_dependency_degrades_instead_of_blocking(self):
        r1 = make_req("r1", "Optional enrichment")
        r2 = make_req("r2", "Main answer", depends_on=["r1"], dependency_kind=DependencyKind.OPTIONAL)
        res = resolve_requirement_dependencies(
            [r1, r2],
            {
                "r1": RequirementRecoveryStatus.FAILED_UNRECOVERABLE,
                "r2": RequirementRecoveryStatus.RECOVERED,
            },
            {"r2": {"answer": "base"}},
        )
        assert res["r2"].status == RequirementRecoveryStatus.RECOVERED_DEGRADED
        assert res["r2"].degraded is True

    def test_alternative_dependency_succeeds_if_one_parent_succeeds(self):
        r1 = make_req("r1", "Source A")
        r2 = make_req("r2", "Source B")
        r3 = make_req("r3", "Uses A or B", depends_on=["r1", "r2"], dependency_kind=DependencyKind.ALTERNATIVE)
        res = resolve_requirement_dependencies(
            [r1, r2, r3],
            {
                "r1": RequirementRecoveryStatus.FAILED_UNRECOVERABLE,
                "r2": RequirementRecoveryStatus.RECOVERED,
                "r3": RequirementRecoveryStatus.RECOVERED,
            },
            {"r2": "ok", "r3": "combined"},
        )
        assert res["r3"].status == RequirementRecoveryStatus.RECOVERED

    def test_atomic_comparison_blocks_when_any_side_fails(self):
        r1 = make_req("r1", "Compare CS")
        r2 = make_req("r2", "Compare ECE")
        r3 = make_req("r3", "Comparison table", depends_on=["r1", "r2"], dependency_kind=DependencyKind.ATOMIC_COMPARISON)
        res = resolve_requirement_dependencies(
            [r1, r2, r3],
            {
                "r1": RequirementRecoveryStatus.RECOVERED,
                "r2": RequirementRecoveryStatus.FAILED_UNRECOVERABLE,
                "r3": RequirementRecoveryStatus.RECOVERED,
            },
            {"r1": "cs"},
        )
        assert res["r3"].status == RequirementRecoveryStatus.BLOCKED_BY_DEPENDENCY


class TestSideEffectReconciliation:
    def test_non_idempotent_uncertain_write_never_blindly_retries(self):
        rec = ExecutionRecord(
            execution_id="exec_1",
            requirement_id="req_cal",
            tool_name="calendar_create_event",
            operation_kind=OperationKind.NON_IDEMPOTENT_WRITE,
            idempotency_key="idem_1",
            target_resource="primary_calendar",
            side_effect_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
            dispatched=True,
        )
        reconciler = ExecutionReconciler()
        outcome = reconciler.reconcile(rec)
        assert outcome.safe_to_retry is False
        assert outcome.final_status == SideEffectStatus.DISPATCHED_UNCERTAIN

    def test_reconciler_confirms_committed_calendar_event_via_lookup(self):
        rec = ExecutionRecord(
            execution_id="exec_2",
            requirement_id="req_cal",
            tool_name="calendar_create_event",
            operation_kind=OperationKind.NON_IDEMPOTENT_WRITE,
            idempotency_key="idem_2",
            target_resource="primary_calendar",
            side_effect_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
            dispatched=True,
        )
        reconciler = ExecutionReconciler(
            reconcilers={
                "calendar_create_event": lambda r: {
                    "status": "committed",
                    "external_reference_id": "gcal_evt_999",
                }
            }
        )
        outcome = reconciler.reconcile(rec)
        assert outcome.final_status == SideEffectStatus.RECONCILED_COMMITTED
        assert outcome.external_reference_id == "gcal_evt_999"
        assert outcome.safe_to_retry is False

    def test_confirmation_gated_write_preserves_confirmation_gate(self):
        rec = ExecutionRecord(
            execution_id="exec_3",
            requirement_id="req_post",
            tool_name="campus_pulse_publish",
            operation_kind=OperationKind.CONFIRMATION_GATED_WRITE,
            idempotency_key="idem_3",
            target_resource="campus_pulse",
            side_effect_status=SideEffectStatus.NOT_DISPATCHED,
            confirmation_token="tok_abc",
            confirmed_by_user=False,
            dispatched=False,
        )
        reconciler = ExecutionReconciler()
        outcome = reconciler.reconcile(rec)
        assert outcome.confirmation_preserved is True
        assert outcome.safe_to_retry is False


class TestStreamRecovery:
    def test_silent_replace_before_tokens_emitted(self):
        plan = plan_stream_recovery(stream_started=False, stream_tokens_emitted=0, recovered=True)
        assert plan.can_replace_silently is True
        assert plan.requires_inline_correction_notice is False

    def test_inline_correction_notice_after_tokens_emitted(self):
        plan = plan_stream_recovery(stream_started=True, stream_tokens_emitted=42, recovered=True)
        assert plan.can_replace_silently is False
        assert plan.requires_inline_correction_notice is True
        assert len(plan.notice_text) > 0


class TestBudgetTrackerAndLoopGuard:
    def test_concurrent_atomic_budget_reservations_respect_cap(self):
        tracker = RecoveryBudgetTracker(
            initial_view=RecoveryBudgetView(
                remaining_model_calls=2,
                physical_attempts_used=0,
                hard_attempt_limit=6,
                remaining_seconds=30.0,
                recovery_transitions_used=0,
                max_recovery_transitions=2,
            ),
            config=RecoveryConfig(max_recovery_transitions_per_request=2),
        )

        def _try_reserve(_):
            ok, _ = tracker.reserve_transition(model_calls=1)
            return ok

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_try_reserve, range(8)))

        assert sum(1 for r in results if r) == 2
        view = tracker.current_view()
        assert view.remaining_model_calls == 0
        assert view.recovery_transitions_used == 2

    def test_loop_guard_blocks_identical_repetition_and_detects_no_progress(self):
        from pipeline.fallback import RecoveryAction
        guard = LoopGuard(max_identical_repetitions=0)
        inp = make_input(failure_type=FailureType.PROVIDER_RATE_LIMIT)
        act = RecoveryAction(
            strategy=RecoveryStrategy.PROVIDER_FAILOVER,
            target_stage="generation",
            target_requirement_ids=["req_1"],
            selected_provider="gemini",
        )
        sig1 = guard.compute_signature(inp, act)
        ok1, _ = guard.check_and_record(sig1)
        assert ok1 is True
        ok2, reason = guard.check_and_record(sig1)
        assert ok2 is False
        assert "duplicate" in reason.lower() or "loop" in reason.lower()

        # Metadata-only revision/timestamp bump is NOT semantic progress
        before = {"folders": ["academics"], "revision": 1, "timestamp": "t1"}
        after = {"folders": ["academics"], "revision": 2, "timestamp": "t2"}
        assert guard.has_semantic_progress(before, after) is False
        after_real = {"folders": ["academics", "policies"], "revision": 2}
        assert guard.has_semantic_progress(before, after_real) is True


class TestResultDirectivesAndCacheEligibility:
    def test_cache_eligibility_rules(self):
        fe = capture_failure(stage="generation", explicit_type=FailureType.PROVIDER_RATE_LIMIT)
        assert compute_cache_eligibility(RecoveryStatus.RECOVERED, {}, fe) == CacheEligibility.ELIGIBLE
        assert compute_cache_eligibility(RecoveryStatus.RECOVERED_DEGRADED, {}, fe) == CacheEligibility.SHORT_TTL_ONLY
        assert compute_cache_eligibility(RecoveryStatus.PARTIALLY_RECOVERED, {}, fe) == CacheEligibility.DO_NOT_CACHE
        assert compute_cache_eligibility(RecoveryStatus.TERMINAL_FAILURE, {}, fe) == CacheEligibility.DO_NOT_CACHE
        assert compute_cache_eligibility(RecoveryStatus.RECONCILIATION_PENDING, {}, fe) == CacheEligibility.DO_NOT_CACHE

    def test_build_recovery_result_accounts_for_100_percent_of_requirements(self):
        r1 = make_req("r1")
        r2 = make_req("r2")
        inp = make_input(requirements=[r1, r2], affected_ids=["r2"])
        res = build_recovery_result(
            status=RecoveryStatus.PARTIALLY_RECOVERED,
            failure_event=inp.failure_event,
            recoverability=Recoverability.PARTIALLY_RECOVERABLE,
            actions_taken=[],
            attempts=[],
            requirement_results={},  # intentionally empty to test back-fill accounting
            recovery_input=inp,
        )
        assert res.accounted_requirement_ids() == {"r1", "r2"}
        assert res.response_directive is not None
        assert res.cache_eligibility == CacheEligibility.DO_NOT_CACHE
