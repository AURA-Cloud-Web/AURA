"""Tests for Stages 16.3 (Checkpoint & State Recovery), 16.4 (Recoverability), and 16.5 (Adaptive Policy)."""

from __future__ import annotations

import pytest

from pipeline.fallback import (
    CheckpointManager,
    FailureType,
    INVALIDATION_MATRIX,
    OperationKind,
    PIPELINE_STAGE_ORDER,
    Recoverability,
    RecoveryBudgetView,
    RecoveryConfig,
    RecoveryStrategy,
    SideEffectStatus,
    assess_recoverability,
    select_recovery_action,
)
from .conftest import make_checkpoint, make_input, make_req


class TestCheckpointManager:
    def test_valid_checkpoint_passes_all_9_checks(self):
        mgr = CheckpointManager()
        r1, r2 = make_req("req_1"), make_req("req_2")
        ckpt = make_checkpoint(completed_ids=["req_1"], completed_results={"req_1": {"answer": "ok"}})
        inp = make_input(requirements=[r1, r2], affected_ids=["req_2"], checkpoint=ckpt)
        res = mgr.validate(ckpt, inp)
        assert res.valid is True
        assert res.rejection_reasons == []
        assert res.preserved_requirement_ids == ["req_1"]

    @pytest.mark.parametrize(
        "override_field,override_value,expected_token",
        [
            ("request_id", "other_req", "request_id"),
            ("thread_id", "other_thread", "thread_id"),
            ("user_id", "other_user", "user_id"),
            ("auth_fingerprint", "other_fp", "auth"),
            ("plan_digest", "stale_plan", "plan"),
            ("semantic_digest", "stale_sem", "semantic"),
            ("scope_policy_version", "v99", "scope"),
            ("metadata_version", "v99", "metadata"),
            ("capability_version", "v99", "capability"),
        ],
    )
    def test_rejects_mismatched_checkpoint_factors(self, override_field, override_value, expected_token):
        mgr = CheckpointManager()
        ckpt = make_checkpoint(**{override_field: override_value})
        inp = make_input(checkpoint=ckpt)
        res = mgr.validate(ckpt, inp)
        assert res.valid is False
        assert any(expected_token in r.lower() for r in res.rejection_reasons)
        assert res.preserved_results == {}

    def test_invalidation_matrix_invalidates_downstream_stages(self):
        mgr = CheckpointManager()
        assert len(PIPELINE_STAGE_ORDER) >= 6
        assert "node12_folder_scope" in INVALIDATION_MATRIX
        inv = mgr.compute_invalidation(["node12_folder_scope"])
        assert "retrieval_execution" in inv
        assert "node17_generation" in inv

    def test_filter_valid_completed_results_excludes_affected_ids(self):
        mgr = CheckpointManager()
        r1, r2 = make_req("req_1"), make_req("req_2")
        ckpt = make_checkpoint(
            completed_ids=["req_1", "req_2"],
            completed_results={"req_1": "ok1", "req_2": "stale2"},
        )
        inp = make_input(requirements=[r1, r2], affected_ids=["req_2"], checkpoint=ckpt)
        ids, preserved = mgr.filter_valid_completed_results(checkpoint=ckpt, recovery_input=inp)
        assert ids == ["req_1"]
        assert "req_1" in preserved
        assert "req_2" not in preserved


class TestRecoverabilityAndPolicyDecisionTable:
    """Decision-table & MC/DC coverage for Stages 16.4 and 16.5."""

    @pytest.mark.parametrize(
        "failure_type,expected_rec,expected_strategy",
        [
            (FailureType.CLIENT_CANCELLED, Recoverability.NON_RECOVERABLE, RecoveryStrategy.ABORT_CANCELLED),
            (FailureType.AUTHORIZATION_DENIED, Recoverability.NON_RECOVERABLE, RecoveryStrategy.CONTROLLED_TERMINAL_FAILURE),
            (FailureType.SAFETY_BLOCKED, Recoverability.NON_RECOVERABLE, RecoveryStrategy.CONTROLLED_TERMINAL_FAILURE),
            (FailureType.CLARIFICATION_REQUIRED, Recoverability.REQUIRES_CLARIFICATION, RecoveryStrategy.REQUEST_CLARIFICATION),
            (FailureType.CONFIRMATION_REQUIRED, Recoverability.CONDITIONALLY_RECOVERABLE, RecoveryStrategy.PRESERVE_CONFIRMATION_GATE),
            (FailureType.SIDE_EFFECT_UNCERTAIN, Recoverability.REQUIRES_RECONCILIATION, RecoveryStrategy.RECONCILE_SIDE_EFFECT),
            (FailureType.PROVIDER_RATE_LIMIT, Recoverability.RECOVERABLE, RecoveryStrategy.PROVIDER_FAILOVER),
            (FailureType.MALFORMED_JSON, Recoverability.CONDITIONALLY_RECOVERABLE, RecoveryStrategy.STRUCTURED_OUTPUT_REPAIR),
            (FailureType.SCHEMA_MISMATCH, Recoverability.CONDITIONALLY_RECOVERABLE, RecoveryStrategy.HANDOFF_NODE14_CORRECTION),
            (FailureType.DENSE_RETRIEVAL_FAILURE, Recoverability.RECOVERABLE, RecoveryStrategy.RETRIEVAL_DEGRADATION),
            (FailureType.RERANKER_FAILURE, Recoverability.RECOVERABLE, RecoveryStrategy.RETRIEVAL_DEGRADATION),
            (FailureType.EMPTY_RETRIEVAL_RESULT, Recoverability.CONDITIONALLY_RECOVERABLE, RecoveryStrategy.BOUNDED_SCOPE_EXPANSION),
            (FailureType.CACHE_BACKEND_FAILURE, Recoverability.RECOVERABLE, RecoveryStrategy.IGNORE_OPTIONAL_BACKEND),
        ],
    )
    def test_decision_table_strategy_selection(self, failure_type, expected_rec, expected_strategy):
        mgr = CheckpointManager()
        cfg = RecoveryConfig()
        inp = make_input(
            failure_type=failure_type,
            available_folders=["academics", "policies"],
            selected_folders=["academics"],
            authorized_folders={"academics", "policies"},
            raw_model_output='{"answer": "ok"}',
        )
        ckpt_val = mgr.validate(None, inp)
        rec = assess_recoverability(inp, ckpt_val, inp.budget_view, cfg)
        assert rec == expected_rec
        action = select_recovery_action(
            inp,
            rec,
            ckpt_val,
            inp.budget_view,
            cfg,
            mgr,
            eligible_provider="gemini",
            deterministic_eligible=False,
        )
        assert action.strategy == expected_strategy

    def test_mcdc_provider_failover_falls_back_to_deterministic_when_budget_zero(self):
        mgr = CheckpointManager()
        cfg = RecoveryConfig()
        inp = make_input(
            failure_type=FailureType.PROVIDER_RATE_LIMIT,
            budget_view=RecoveryBudgetView(remaining_model_calls=0, remaining_seconds=15.0),
        )
        ckpt_val = mgr.validate(None, inp)
        rec = assess_recoverability(inp, ckpt_val, inp.budget_view, cfg)
        action = select_recovery_action(
            inp,
            rec,
            ckpt_val,
            inp.budget_view,
            cfg,
            mgr,
            eligible_provider=None,
            deterministic_eligible=True,
        )
        assert action.strategy == RecoveryStrategy.DETERMINISTIC_DIRECT_LOOKUP
        assert action.estimated_model_calls == 0

    def test_mcdc_client_disconnected_forces_abort(self):
        mgr = CheckpointManager()
        cfg = RecoveryConfig()
        inp = make_input(
            failure_type=FailureType.PROVIDER_TIMEOUT,
            budget_view=RecoveryBudgetView(client_connected=False),
        )
        ckpt_val = mgr.validate(None, inp)
        rec = assess_recoverability(inp, ckpt_val, inp.budget_view, cfg)
        assert rec == Recoverability.NON_RECOVERABLE
        action = select_recovery_action(inp, rec, ckpt_val, inp.budget_view, cfg, mgr)
        assert action.strategy == RecoveryStrategy.ABORT_CANCELLED

    def test_mcdc_partial_preservation_when_checkpoint_has_independent_completed_req(self):
        mgr = CheckpointManager()
        cfg = RecoveryConfig()
        r1 = make_req("req_1", "Hostel rules")
        r2 = make_req("req_2", "Scholarship eligibility")
        ckpt = make_checkpoint(
            completed_ids=["req_1"],
            completed_results={"req_1": {"answer": "Curfew 11 PM"}},
        )
        inp = make_input(
            failure_type=FailureType.PROVIDER_ALL_EXHAUSTED,
            requirements=[r1, r2],
            affected_ids=["req_2"],
            checkpoint=ckpt,
            budget_view=RecoveryBudgetView(remaining_model_calls=0),
        )
        ckpt_val = mgr.validate(ckpt, inp)
        rec = assess_recoverability(inp, ckpt_val, inp.budget_view, cfg)
        assert rec in (Recoverability.PARTIALLY_RECOVERABLE, Recoverability.CONDITIONALLY_RECOVERABLE)
        action = select_recovery_action(inp, rec, ckpt_val, inp.budget_view, cfg, mgr)
        assert action.strategy == RecoveryStrategy.PARTIAL_RESULT_PRESERVATION
        assert "req_1" in action.preserve_requirement_ids

    def test_scope_expansion_never_includes_unauthorized_folders(self):
        mgr = CheckpointManager()
        cfg = RecoveryConfig()
        inp = make_input(
            failure_type=FailureType.EMPTY_RETRIEVAL_RESULT,
            available_folders=["academics", "policies", "admin_secrets"],
            selected_folders=["academics"],
            authorized_folders={"academics", "policies"},
        )
        ckpt_val = mgr.validate(None, inp)
        rec = assess_recoverability(inp, ckpt_val, inp.budget_view, cfg)
        action = select_recovery_action(inp, rec, ckpt_val, inp.budget_view, cfg, mgr)
        assert action.strategy == RecoveryStrategy.BOUNDED_SCOPE_EXPANSION
        assert "admin_secrets" not in action.expansion_folders
        assert "policies" in action.expansion_folders
        assert action.requires_scope_recheck is True
