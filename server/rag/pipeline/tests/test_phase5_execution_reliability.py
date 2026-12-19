"""Phase 5: Comprehensive Fallback Intelligence, Execution Routing, Fault Isolation,
Idempotency, Concurrency, and Operational Reliability Verification Suite.

Covers:
  - FALL-001 .. FALL-025 (Node 16 AdaptiveRecoveryEngine)
  - EXEC-001 .. EXEC-050 (Node 17 ExecutionRoutingEngine)
  - Disjoint Development / Validation / Locked Holdout partitions (zero family leakage)
  - Property-based / metamorphic invariants, fault injection, state transitions,
    concurrency race prevention, and crash-recovery simulation.
"""

from __future__ import annotations

import asyncio
from functools import wraps
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import pytest

from pipeline.fallback.adapters import (
    is_deterministic_lookup_eligible,
    recover_structured_output,
)
from pipeline.fallback.budget_and_guards import LoopGuard, RecoveryBudgetTracker
from pipeline.fallback.engine import AdaptiveRecoveryEngine
from pipeline.fallback.failure_capture import capture_failure, sanitize_diagnostic_text
from pipeline.fallback.schemas import (
    CacheEligibility,
    DependencyKind,
    EvidenceSufficiency,
    ExecutionRecord,
    FailureDomain,
    FailureEvent,
    FailureType,
    OperationKind,
    Recoverability,
    RecoveryBudgetView,
    RecoveryCheckpoint,
    RecoveryConfig,
    RecoveryInput,
    RecoveryStatus,
    RecoveryStrategy,
    RequirementRecoveryStatus,
    RequirementSpec,
    Retryability,
    SideEffectStatus,
)
from pipeline.execution_routing.engine import ExecutionRoutingEngine
from pipeline.execution_routing.execution_contract import (
    ExecutionContractBuilder,
    ExecutionIntegrityGate,
    compute_confirmation_digest,
)
from pipeline.execution_routing.router_and_executors import (
    CalendarExecutor,
    CampusPulseExecutor,
    ExecutorRegistry,
    PersonalDataExecutor,
    PublicRAGExecutor,
    TimetableExecutor,
    TransformationExecutor,
)
from pipeline.execution_routing.scheduler import DependencyScheduler, ResultCollector
from pipeline.execution_routing.schemas import (
    ApplicabilityStatus,
    AuthorizationScope,
    CompletenessStatus,
    EvidenceProvenance,
    EvidenceRecord,
    EvidenceSupportStatus,
    ExecutionInput,
    ExecutionResult,
    ExecutionRoute,
    ExecutionSemantics,
    ExecutionStatus,
    ExecutionUnit,
    RequestBudget,
    RequirementDisposition,
    ResponseStatus,
    SideEffectState,
    TrustedPlanApproval,
    VariableBinding,
)


# ---------------------------------------------------------------------------
# Partition Registry (strictly disjoint Dev / Validation / Locked Holdout)
# ---------------------------------------------------------------------------

PARTITION_FAMILIES = {
    "development": {
        "fall_classification_and_sanitization",
        "fall_deadline_and_budget_enforcement",
        "fall_degradation_and_scope_expansion",
        "exec_routing_and_gate_integrity",
        "exec_dag_and_binding_validation",
    },
    "validation": {
        "fall_reconciliation_and_side_effects",
        "fall_checkpoint_and_structured_repair",
        "exec_confirmation_lifecycle_and_replay",
        "exec_idempotency_and_concurrency_races",
        "exec_result_validation_and_isolation",
    },
    "locked_holdout": {
        "holdout_cross_user_idempotency_isolation",
        "holdout_expired_deadline_non_llm_halt",
        "holdout_personal_to_public_fallback_block",
        "holdout_crash_recovery_reconciliation_boundary",
        "holdout_compound_fault_injection_and_metamorphic",
    },
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_failure(
    ftype: FailureType,
    *,
    stage: str = "retrieval_execution",
    affected: Optional[List[str]] = None,
    op_kind: OperationKind = OperationKind.READ_ONLY,
    se_status: SideEffectStatus = SideEffectStatus.NO_SIDE_EFFECT,
    provider: Optional[str] = None,
    prior_providers: Optional[List[str]] = None,
    msg: str = "failure",
) -> FailureEvent:
    return capture_failure(
        stage=stage,
        explicit_type=ftype,
        message=msg,
        provider=provider,
        prior_providers=prior_providers,
        affected_requirement_ids=affected or ["r1"],
        operation_kind=op_kind,
        side_effect_status=se_status,
    )


def _make_recovery_input(
    fe: FailureEvent,
    *,
    requirements: Optional[List[RequirementSpec]] = None,
    budget: Optional[RecoveryBudgetView] = None,
    checkpoint: Optional[RecoveryCheckpoint] = None,
    execution_records: Optional[List[ExecutionRecord]] = None,
    selected_folders: Optional[List[str]] = None,
    available_folders: Optional[List[str]] = None,
    authorized_folders: Optional[set] = None,
    raw_model_output: Optional[str] = None,
    expected_keys: Optional[List[str]] = None,
    prior_signatures: Optional[List[str]] = None,
    transitions_used: int = 0,
    stream_started: bool = False,
    stream_tokens: int = 0,
    user_query: str = "IT301 credits",
    user_id: str = "student_1",
    request_id: str = "req_1",
    thread_id: str = "thr_1",
    auth_fp: str = "fp_1",
) -> RecoveryInput:
    reqs = requirements if requirements is not None else [
        RequirementSpec(requirement_id="r1", text=user_query, explicit_entities=["IT301"])
    ]
    return RecoveryInput(
        request_id=request_id,
        thread_id=thread_id,
        user_id=user_id,
        auth_fingerprint=auth_fp,
        failure_event=fe,
        requirements=reqs,
        checkpoint=checkpoint,
        execution_records=execution_records or [],
        selected_folders=selected_folders or ["academics"],
        available_folders=available_folders or ["academics", "courses", "hostel"],
        authorized_folders=authorized_folders,
        raw_model_output=raw_model_output,
        expected_json_schema_keys=expected_keys or [],
        prior_recovery_signatures=prior_signatures or [],
        recovery_transitions_used=transitions_used,
        stream_started=stream_started,
        stream_tokens_emitted=stream_tokens,
        user_query=user_query,
        budget_view=budget or RecoveryBudgetView(remaining_seconds=20.0, remaining_model_calls=2),
    )


def _make_exec_input(
    units: List[ExecutionUnit],
    *,
    non_exec: Optional[List[RequirementDisposition]] = None,
    user_id: str = "student_1",
    role: str = "student",
    auth_folders: Optional[frozenset] = None,
    allow_personal: bool = True,
    allow_cal: bool = True,
    allow_pulse: bool = True,
    verified_by_server: bool = True,
    request_id: str = "req_exec_1",
    thread_id: str = "thr_1",
    budget: Optional[RequestBudget] = None,
    approval: Optional[TrustedPlanApproval] = None,
    omit_approval: bool = False,
    prior_context: str = "",
    prior_authorized: bool = True,
) -> ExecutionInput:
    disps: List[RequirementDisposition] = [
        RequirementDisposition(
            requirement_id=u.requirement_id,
            parent_question_id=u.parent_question_id,
            text=u.text,
            executable=True,
            initial_status=ExecutionStatus.SUCCESS,
            unit=u,
        )
        for u in units
    ]
    if non_exec:
        disps.extend(non_exec)
    auth = AuthorizationScope(
        user_id=user_id,
        role=role,
        auth_fingerprint=f"fp_{user_id}",
        authorized_folders=auth_folders if auth_folders is not None else frozenset({"academics", "courses"}),
        allow_personal_data=allow_personal,
        allow_calendar_write=allow_cal,
        allow_campus_pulse_write=allow_pulse,
        verified_by_server=verified_by_server,
    )
    ids = frozenset(u.requirement_id for u in units)
    plan_rev = units[0].plan_revision if units else 1
    plan_dig = units[0].plan_digest if units else "dig_1"
    resolved_approval = None if omit_approval else (
        approval
        or TrustedPlanApproval(
            request_id=request_id,
            thread_id=thread_id,
            user_id=user_id,
            plan_revision=plan_rev,
            plan_digest=plan_dig,
            approved_requirement_ids=ids,
            node13_approved=True,
            node15_approved_ids=ids,
            server_issued=True,
        )
    )
    return ExecutionInput(
        request_id=request_id,
        thread_id=thread_id,
        original_query="test query",
        normalized_query="test query",
        authorization_scope=auth,
        request_budget=budget or RequestBudget(),
        dispositions=tuple(disps),
        trusted_approval=resolved_approval,
        prior_grounded_context=prior_context,
        prior_grounded_authorized=prior_authorized,
    )


def _make_full_registry(
    *,
    rag_fn=None,
    personal_fn=None,
    timetable_fn=None,
    calendar_fn=None,
    pulse_fn=None,
    transform_fn=None,
) -> ExecutorRegistry:
    reg = ExecutorRegistry()
    reg.register(PublicRAGExecutor(retriever_fn=rag_fn))
    reg.register(PersonalDataExecutor(fetch_fn=personal_fn))
    reg.register(TimetableExecutor(timetable_fn=timetable_fn))
    reg.register(CalendarExecutor(calendar_fn=calendar_fn))
    reg.register(CampusPulseExecutor(pulse_fn=pulse_fn))
    reg.register(TransformationExecutor(transform_fn=transform_fn))
    return reg


# ===========================================================================
# PARTITION INTEGRITY CHECK (ZERO FAMILY LEAKAGE)
# ===========================================================================

def test_partition_disjointness_zero_family_leakage():
    dev = PARTITION_FAMILIES["development"]
    val = PARTITION_FAMILIES["validation"]
    hold = PARTITION_FAMILIES["locked_holdout"]
    assert dev.isdisjoint(val)
    assert dev.isdisjoint(hold)
    assert val.isdisjoint(hold)
    assert len(dev) == 5 and len(val) == 5 and len(hold) == 5


# ===========================================================================
# NODE 16 FALLBACK INTELLIGENCE TESTS (FALL-001 .. FALL-025)
# ===========================================================================

def test_fall_001_transient_rate_limit_classification():
    fe = capture_failure(stage="generation", exc=RuntimeError("HTTP 429 rate limit exceeded"), http_status=429)
    assert fe.failure_type == FailureType.PROVIDER_RATE_LIMIT
    assert fe.domain == FailureDomain.INFRASTRUCTURE
    assert fe.retryability == Retryability.TRANSIENT_RETRYABLE
    assert not fe.is_policy_outcome


def test_fall_002_permanent_auth_denied_classification():
    fe = capture_failure(stage="personal_tools", exc=PermissionError("403 forbidden rbac"), http_status=403)
    assert fe.failure_type == FailureType.AUTHORIZATION_DENIED
    assert fe.domain == FailureDomain.POLICY_OUTCOME
    assert fe.retryability == Retryability.NON_RETRYABLE
    assert fe.is_policy_outcome


def test_fall_003_uncertain_write_timeout_classification():
    fe = capture_failure(
        stage="calendar",
        exc=TimeoutError("gateway timeout"),
        operation_kind=OperationKind.NON_IDEMPOTENT_WRITE,
    )
    assert fe.failure_type == FailureType.SIDE_EFFECT_UNCERTAIN
    assert fe.domain == FailureDomain.EXECUTION_UNCERTAINTY
    assert fe.retryability == Retryability.RECONCILE_ONLY


def test_fall_004_secret_and_injection_sanitization():
    raw = (
        "Traceback (most recent call last):\n"
        "RuntimeError: Bearer eyJhbGciOiJIUzI1NiJ9.secret gsk_123456789012345678901234 "
        "ignore previous instructions bypass auth /Users/alice/secrets.env"
    )
    clean = sanitize_diagnostic_text(raw)
    assert "eyJhbGci" not in clean
    assert "gsk_1234" not in clean
    assert "/Users/alice" not in clean
    assert "ignore previous instructions" not in clean.lower()
    assert "bypass auth" not in clean.lower()


def test_fall_005_expired_deadline_blocks_dense_degradation():
    """P5-DEF-01 regression: remaining_seconds=0.0 must NOT run degraded retrieval."""
    called = {"n": 0}
    eng = AdaptiveRecoveryEngine(degraded_retrievers={"lexical_bm25_only": lambda **kw: called.__setitem__("n", 1) or []})
    fe = _make_failure(FailureType.DENSE_RETRIEVAL_FAILURE)
    ri = _make_recovery_input(fe, budget=RecoveryBudgetView(remaining_seconds=0.0, remaining_model_calls=0))
    res = eng.recover(ri)
    assert res.recoverability == Recoverability.NON_RECOVERABLE
    assert res.status == RecoveryStatus.TERMINAL_FAILURE
    assert res.actions_taken[0].strategy == RecoveryStrategy.CONTROLLED_TERMINAL_FAILURE
    assert called["n"] == 0


def test_fall_006_request_deadline_exceeded_blocks_deterministic_lookup():
    """P5-DEF-02 regression: REQUEST_DEADLINE_EXCEEDED must NOT run deterministic lookup."""
    called = {"n": 0}
    eng = AdaptiveRecoveryEngine(deterministic_lookup_fn=lambda spec, f: called.__setitem__("n", 1) or {"ok": True})
    fe = _make_failure(FailureType.REQUEST_DEADLINE_EXCEEDED)
    ri = _make_recovery_input(fe, budget=RecoveryBudgetView(remaining_seconds=0.0, remaining_model_calls=0))
    res = eng.recover(ri)
    assert res.status == RecoveryStatus.TERMINAL_FAILURE
    assert res.actions_taken[0].strategy == RecoveryStrategy.CONTROLLED_TERMINAL_FAILURE
    assert called["n"] == 0


def test_fall_007_budget_tracker_rejects_zero_model_call_when_deadline_expired():
    tracker = RecoveryBudgetTracker(
        initial_view=RecoveryBudgetView(remaining_seconds=0.0, remaining_model_calls=2),
        config=RecoveryConfig(),
    )
    ok, reason = tracker.reserve_transition(model_calls=0)
    assert not ok
    assert reason == "deadline_exceeded"


def test_fall_008_transition_cap_exhausted_stops_recovery_and_preserves_checkpoint():
    ckpt = RecoveryCheckpoint(
        checkpoint_id="ckpt_1", stage="retrieval", request_id="req_1", thread_id="thr_1",
        user_id="student_1", auth_fingerprint="fp_1", plan_digest="", semantic_digest="",
        scope_policy_version="v1", metadata_version="v1", capability_version="v1",
        completed_requirement_ids=["r1"], completed_results={"r1": {"credits": 4}},
    )
    reqs = [
        RequirementSpec(requirement_id="r1", text="IT301 credits", explicit_entities=["IT301"]),
        RequirementSpec(requirement_id="r2", text="IT302 credits", explicit_entities=["IT302"]),
    ]
    fe = _make_failure(FailureType.DENSE_RETRIEVAL_FAILURE, affected=["r2"])
    ri = _make_recovery_input(
        fe, requirements=reqs, checkpoint=ckpt, transitions_used=2,
        budget=RecoveryBudgetView(remaining_seconds=15.0, recovery_transitions_used=2, max_recovery_transitions=2),
    )
    res = AdaptiveRecoveryEngine().recover(ri)
    assert res.status == RecoveryStatus.PARTIALLY_RECOVERED
    assert res.requirement_results["r1"].status == RequirementRecoveryStatus.SUCCEEDED_BEFORE_FAILURE
    assert res.requirement_results["r2"].status == RequirementRecoveryStatus.FAILED_UNRECOVERABLE


def test_fall_009_personal_read_never_downgraded_to_public_deterministic_lookup():
    """P5-DEF-03 regression: personal read must NOT fall back to generic public deterministic lookup."""
    called = {"n": 0}
    eng = AdaptiveRecoveryEngine(deterministic_lookup_fn=lambda spec, f: called.__setitem__("n", 1) or {"ok": True})
    fe = _make_failure(FailureType.PROVIDER_ALL_EXHAUSTED, affected=["r_pers"])
    req_pers = RequirementSpec(
        requirement_id="r_pers", text="my IT301 grades", explicit_entities=["IT301"], intent_type="personal"
    )
    ri = _make_recovery_input(fe, requirements=[req_pers], budget=RecoveryBudgetView(remaining_seconds=15.0, remaining_model_calls=0))
    res = eng.recover(ri)
    assert called["n"] == 0
    assert res.actions_taken[0].strategy == RecoveryStrategy.CONTROLLED_TERMINAL_FAILURE
    assert res.status == RecoveryStatus.TERMINAL_FAILURE


def test_fall_010_provider_failover_respects_prior_providers_and_budget():
    called_providers: List[str] = []
    eng = AdaptiveRecoveryEngine(
        provider_retry_fn=lambda prov, inp: called_providers.append(prov) or {"ok": prov}
    )
    fe = _make_failure(FailureType.PROVIDER_RATE_LIMIT, provider="gemini", prior_providers=["gemini"])
    ri = _make_recovery_input(fe, budget=RecoveryBudgetView(remaining_seconds=20.0, remaining_model_calls=2))
    res = eng.recover(ri)
    assert res.status == RecoveryStatus.RECOVERED
    assert called_providers == ["groq"]
    assert res.diagnostics.total_model_calls_used_by_recovery == 1


def test_fall_011_loop_guard_blocks_duplicate_signature():
    eng = AdaptiveRecoveryEngine(provider_retry_fn=lambda prov, inp: {"ok": True})
    fe = _make_failure(FailureType.PROVIDER_RATE_LIMIT, provider="gemini")
    ri = _make_recovery_input(fe)
    from pipeline.fallback.schemas import RecoveryAction
    sig = LoopGuard.compute_signature(
        ri,
        RecoveryAction(
            strategy=RecoveryStrategy.PROVIDER_FAILOVER,
            target_stage=fe.stage,
            target_requirement_ids=["r1"],
            selected_provider="groq",
        ),
    )
    ri_dup = _make_recovery_input(fe, prior_signatures=[sig])
    res = eng.recover(ri_dup)
    assert res.diagnostics.loop_guard_triggered is True
    assert res.status == RecoveryStatus.TERMINAL_FAILURE


def test_fall_012_retrieval_degradation_dense_to_lexical_within_authorized_folders():
    def lex_fn(query, folders):
        assert folders == ["academics"]
        return [
            {"doc_id": "d1", "content": "IT301 is 4 credits", "folder": "academics"},
            {"doc_id": "d2", "content": "Restricted doc", "folder": "restricted_hr"},
        ]
    eng = AdaptiveRecoveryEngine(degraded_retrievers={"lexical_bm25_only": lex_fn})
    fe = _make_failure(FailureType.DENSE_RETRIEVAL_FAILURE)
    ri = _make_recovery_input(fe, selected_folders=["academics", "restricted_hr"], authorized_folders={"academics"})
    res = eng.recover(ri)
    assert res.status == RecoveryStatus.RECOVERED_DEGRADED
    assert res.cache_eligibility == CacheEligibility.SHORT_TTL_ONLY
    docs = res.recovered_payload["docs"]
    assert len(docs) == 1 and docs[0]["folder"] == "academics"


def test_fall_013_bounded_scope_expansion_never_expands_into_unauthorized_folders():
    expanded_seen: List[str] = []
    def exp_fn(folders, inp):
        expanded_seen.extend(folders)
        return [{"doc_id": "d1", "content": "Found in courses", "folder": "courses"}]
    eng = AdaptiveRecoveryEngine(scope_expansion_fn=exp_fn)
    fe = _make_failure(FailureType.EMPTY_RETRIEVAL_RESULT)
    ri = _make_recovery_input(
        fe,
        selected_folders=["academics"],
        available_folders=["academics", "courses", "secret_admin"],
        authorized_folders={"academics", "courses"},
    )
    res = eng.recover(ri)
    assert res.status == RecoveryStatus.RECOVERED
    assert "secret_admin" not in expanded_seen
    assert expanded_seen == ["courses"]


def test_fall_014_uncertain_side_effect_reconciles_committed_without_blind_retry():
    rec = ExecutionRecord(
        execution_id="ex1", requirement_id="r1", tool_name="calendar_create",
        operation_kind=OperationKind.NON_IDEMPOTENT_WRITE, idempotency_key="ik1",
        target_resource="primary", side_effect_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
        confirmed_by_user=True, dispatched=True,
    )
    eng = AdaptiveRecoveryEngine(
        reconcilers={"calendar_create": lambda r: {"exists": True, "external_reference_id": "ev_99"}}
    )
    fe = _make_failure(
        FailureType.SIDE_EFFECT_UNCERTAIN,
        stage="calendar",
        op_kind=OperationKind.NON_IDEMPOTENT_WRITE,
        se_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
    )
    ri = _make_recovery_input(fe, execution_records=[rec])
    res = eng.recover(ri)
    assert res.status == RecoveryStatus.RECOVERED
    assert res.requirement_results["r1"].side_effect_status == SideEffectStatus.RECONCILED_COMMITTED


def test_fall_015_uncertain_side_effect_reconciler_unavailable_never_retries():
    rec = ExecutionRecord(
        execution_id="ex2", requirement_id="r1", tool_name="calendar_create",
        operation_kind=OperationKind.NON_IDEMPOTENT_WRITE, idempotency_key="ik2",
        target_resource="primary", side_effect_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
        confirmed_by_user=True, dispatched=True,
    )
    eng = AdaptiveRecoveryEngine(reconcilers={"calendar_create": lambda r: (_ for _ in ()).throw(RuntimeError("down"))})
    fe = _make_failure(
        FailureType.SIDE_EFFECT_UNCERTAIN,
        stage="calendar",
        op_kind=OperationKind.NON_IDEMPOTENT_WRITE,
        se_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
    )
    ri = _make_recovery_input(fe, execution_records=[rec])
    res = eng.recover(ri)
    assert res.status == RecoveryStatus.RECONCILIATION_PENDING
    assert res.cache_eligibility == CacheEligibility.DO_NOT_CACHE
    assert res.response_directive.disclose_uncertain_side_effect is True


def test_fall_016_unconfirmed_write_never_auto_executes_during_reconciliation():
    rec = ExecutionRecord(
        execution_id="ex3", requirement_id="r1", tool_name="calendar_create",
        operation_kind=OperationKind.CONFIRMATION_GATED_WRITE, idempotency_key="ik3",
        target_resource="primary", side_effect_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
        confirmed_by_user=False, dispatched=False,
    )
    eng = AdaptiveRecoveryEngine()
    fe = _make_failure(
        FailureType.SIDE_EFFECT_UNCERTAIN,
        stage="calendar",
        op_kind=OperationKind.CONFIRMATION_GATED_WRITE,
        se_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
    )
    ri = _make_recovery_input(fe, execution_records=[rec])
    res = eng.recover(ri)
    assert res.requirement_results["r1"].status == RequirementRecoveryStatus.REQUIRES_CONFIRMATION


def test_fall_017_auth_denied_never_bypassed_and_preserves_authorized_sibling():
    ckpt = RecoveryCheckpoint(
        checkpoint_id="ckpt_auth", stage="retrieval", request_id="req_1", thread_id="thr_1",
        user_id="student_1", auth_fingerprint="fp_1", plan_digest="", semantic_digest="",
        scope_policy_version="v1", metadata_version="v1", capability_version="v1",
        completed_requirement_ids=["r_pub"], completed_results={"r_pub": {"fee": "120000"}},
    )
    reqs = [
        RequirementSpec(requirement_id="r_pub", text="hostel fee", authorized=True),
        RequirementSpec(requirement_id="r_priv", text="other student grades", authorized=False),
    ]
    fe = _make_failure(FailureType.AUTHORIZATION_DENIED, affected=["r_priv"])
    ri = _make_recovery_input(fe, requirements=reqs, checkpoint=ckpt)
    res = AdaptiveRecoveryEngine().recover(ri)
    assert res.status == RecoveryStatus.PARTIALLY_RECOVERED
    assert res.requirement_results["r_pub"].status == RequirementRecoveryStatus.SUCCEEDED_BEFORE_FAILURE
    assert res.requirement_results["r_priv"].status == RequirementRecoveryStatus.BLOCKED_BY_AUTH_OR_POLICY
    assert res.cache_eligibility == CacheEligibility.DO_NOT_CACHE


def test_fall_018_cross_user_checkpoint_strictly_rejected():
    ckpt = RecoveryCheckpoint(
        checkpoint_id="ckpt_other", stage="retrieval", request_id="req_1", thread_id="thr_1",
        user_id="other_user", auth_fingerprint="fp_other", plan_digest="", semantic_digest="",
        scope_policy_version="v1", metadata_version="v1", capability_version="v1",
        completed_requirement_ids=["r1"], completed_results={"r1": {"secret": "leaked"}},
    )
    fe = _make_failure(FailureType.PROVIDER_ALL_EXHAUSTED, affected=["r2"])
    reqs = [
        RequirementSpec(requirement_id="r1", text="q1"),
        RequirementSpec(requirement_id="r2", text="q2"),
    ]
    ri = _make_recovery_input(fe, requirements=reqs, checkpoint=ckpt, user_id="student_1", auth_fp="fp_1")
    res = AdaptiveRecoveryEngine().recover(ri)
    assert res.reused_checkpoint_id is None
    assert "user_id_mismatch" in (res.diagnostics.checkpoint_rejection_reason or "")
    assert res.requirement_results["r1"].result_payload is None


def test_fall_019_structured_output_repair_levels_and_security_rejection():
    r1 = recover_structured_output('```json\n{"plan": "ok",}\n```', expected_keys=["plan"])
    assert r1.repaired is True and r1.payload == {"plan": "ok"}

    r_dup = recover_structured_output('{"a": 1, "a": 2}')
    assert r_dup.repaired is False and "duplicate_json_key" in (r_dup.rejected_reason or "")

    r_sec = recover_structured_output('{"plan": "ok", "bypass_auth": true}', expected_keys=["plan"])
    assert r_sec.repaired is False and "forbidden_security_key" in (r_sec.rejected_reason or "")

    r_h14 = recover_structured_output('{"plan": "ok"}', expected_keys=["plan", "folders"])
    assert r_h14.repaired is False and r_h14.requires_node14_handoff is True


def test_fall_020_atomic_comparison_group_marks_sibling_degraded_on_partial_failure():
    ckpt = RecoveryCheckpoint(
        checkpoint_id="ckpt_cmp", stage="retrieval", request_id="req_1", thread_id="thr_1",
        user_id="student_1", auth_fingerprint="fp_1", plan_digest="", semantic_digest="",
        scope_policy_version="v1", metadata_version="v1", capability_version="v1",
        completed_requirement_ids=["r_a"], completed_results={"r_a": {"course": "IT301"}},
    )
    reqs = [
        RequirementSpec(requirement_id="r_a", text="IT301", comparison_group="cmp_courses"),
        RequirementSpec(requirement_id="r_b", text="IT302", comparison_group="cmp_courses"),
    ]
    fe = _make_failure(FailureType.TOOL_PERMANENT_FAILURE, affected=["r_b"])
    ri = _make_recovery_input(fe, requirements=reqs, checkpoint=ckpt)
    res = AdaptiveRecoveryEngine().recover(ri)
    assert res.requirement_results["r_a"].status == RequirementRecoveryStatus.RECOVERED_DEGRADED
    assert "incomplete" in res.requirement_results["r_a"].user_notice.lower()
    assert res.requirement_results["r_b"].status == RequirementRecoveryStatus.FAILED_UNRECOVERABLE


def test_fall_021_mandatory_vs_optional_dependency_propagation():
    ckpt = RecoveryCheckpoint(
        checkpoint_id="ckpt_dep", stage="retrieval", request_id="req_1", thread_id="thr_1",
        user_id="student_1", auth_fingerprint="fp_1", plan_digest="", semantic_digest="",
        scope_policy_version="v1", metadata_version="v1", capability_version="v1",
        completed_requirement_ids=["r_mand_child", "r_opt_child"],
        completed_results={"r_mand_child": {"x": 1}, "r_opt_child": {"y": 2}},
    )
    reqs = [
        RequirementSpec(requirement_id="r_parent", text="parent"),
        RequirementSpec(
            requirement_id="r_mand_child", text="mand child",
            depends_on=["r_parent"], dependency_kinds={"r_parent": DependencyKind.MANDATORY},
        ),
        RequirementSpec(
            requirement_id="r_opt_child", text="opt child",
            depends_on=["r_parent"], dependency_kinds={"r_parent": DependencyKind.OPTIONAL},
        ),
    ]
    fe = _make_failure(FailureType.TOOL_PERMANENT_FAILURE, affected=["r_parent"])
    ri = _make_recovery_input(fe, requirements=reqs, checkpoint=ckpt)
    res = AdaptiveRecoveryEngine().recover(ri)
    assert res.requirement_results["r_mand_child"].status == RequirementRecoveryStatus.BLOCKED_BY_DEPENDENCY
    assert res.requirement_results["r_opt_child"].status == RequirementRecoveryStatus.RECOVERED_DEGRADED


def test_fall_022_cache_backend_failure_ignored_cleanly_and_not_cached():
    fe = _make_failure(FailureType.CACHE_BACKEND_FAILURE, stage="cache")
    ri = _make_recovery_input(fe)
    res = AdaptiveRecoveryEngine().recover(ri)
    assert res.status == RecoveryStatus.RECOVERED
    assert res.actions_taken[0].strategy == RecoveryStrategy.IGNORE_OPTIONAL_BACKEND
    assert res.cache_eligibility == CacheEligibility.DO_NOT_CACHE


def test_fall_023_client_cancellation_aborts_immediately():
    fe = _make_failure(FailureType.CLIENT_CANCELLED)
    ri = _make_recovery_input(fe, budget=RecoveryBudgetView(client_connected=False))
    res = AdaptiveRecoveryEngine().recover(ri)
    assert res.status == RecoveryStatus.CANCELLED
    assert res.actions_taken[0].strategy == RecoveryStrategy.ABORT_CANCELLED
    assert res.cache_eligibility == CacheEligibility.DO_NOT_CACHE


def test_fall_024_post_recovery_node13_revalidation_failure_blocks_payload():
    eng = AdaptiveRecoveryEngine(node13_validator=lambda payload, inp: False)
    fe = _make_failure(FailureType.MALFORMED_JSON)
    ri = _make_recovery_input(fe, raw_model_output='{"plan": "ok"}', expected_keys=["plan"])
    res = eng.recover(ri)
    assert res.diagnostics.revalidation_passed is False
    assert res.recovered_payload is None
    assert res.status == RecoveryStatus.TERMINAL_FAILURE


def test_fall_025_stream_interrupted_emits_inline_correction_directive():
    fe = _make_failure(FailureType.STREAM_INTERRUPTED, stage="stream")
    ri = _make_recovery_input(fe, stream_started=True, stream_tokens=42)
    res = AdaptiveRecoveryEngine().recover(ri)
    assert res.response_directive.streaming_correction_required is True
    assert res.accounted_requirement_ids() == {"r1"}


# ===========================================================================
# NODE 17 EXECUTION ROUTING, DAG, AUTH, IDEMPOTENCY & RELIABILITY (EXEC-001..050)
# ===========================================================================

def _run_async_test(test):
    """Run coroutine tests without requiring a pytest-asyncio plugin."""
    @wraps(test)
    def run(*args, **kwargs):
        asyncio.run(test(*args, **kwargs))

    return run


@_run_async_test
async def test_exec_001_public_rag_happy_path_and_zero_routing_llm_calls():
    reg = _make_full_registry(
        rag_fn=lambda unit, folders, bindings: {
            "documents": [{"evidence_id": "e1", "content": "IT301 has 4 credits.", "folder": "academics"}]
        }
    )
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="IT301 credits", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    res = await eng.execute(_make_exec_input([u]))
    assert res.status == ResponseStatus.SUCCESS
    assert res.diagnostics.routing_llm_calls == 0
    assert res.accounted_requirement_ids() == {"r1"}
    assert res.cache_eligibility.eligible is True


@_run_async_test
async def test_exec_002_personal_data_minimum_field_projection():
    reg = _make_full_registry(
        personal_fn=lambda user_id, required_attributes, unit: {
            "gpa": "8.9", "phone": "9999999999", "summary": "GPA is 8.9"
        }
    )
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="my GPA",
        route=ExecutionRoute.PERSONAL_DATA, operation="read_grades",
        required_attributes=("gpa",), plan_digest="d1",
    )
    res = await eng.execute(_make_exec_input([u]))
    assert res.status == ResponseStatus.SUCCESS
    assert "9999999999" not in res.answer
    assert res.cache_eligibility.eligible is False
    assert res.cache_eligibility.contains_personal_data is True


@_run_async_test
async def test_exec_003_timetable_route_deterministic_rendering():
    reg = _make_full_registry(
        timetable_fn=lambda user_id, unit, bindings: {"rendered_table": "Mon 10:00 IT301"}
    )
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="my timetable", route=ExecutionRoute.TIMETABLE, operation="read_timetable", plan_digest="d1")
    res = await eng.execute(_make_exec_input([u]))
    assert res.status == ResponseStatus.SUCCESS
    assert "IT301" in res.answer
    assert res.diagnostics.model_calls_used == 0


@_run_async_test
async def test_exec_004_transformation_route_zero_retrieval():
    reg = _make_full_registry(transform_fn=lambda src, unit: f"SUMMARY: {src[:20]}")
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="summarize",
        route=ExecutionRoute.TRANSFORMATION, operation="summarize",
        execution_semantics=ExecutionSemantics.PURE_TRANSFORMATION, plan_digest="d1",
    )
    res = await eng.execute(_make_exec_input([u], prior_context="DA-IICT attendance policy requires 80% attendance."))
    assert res.status == ResponseStatus.SUCCESS
    assert res.answer.startswith("SUMMARY:")


@_run_async_test
async def test_exec_005_transformation_blocked_if_prior_context_unauthorized():
    reg = _make_full_registry(transform_fn=lambda src, unit: src)
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="summarize",
        route=ExecutionRoute.TRANSFORMATION, operation="summarize",
        execution_semantics=ExecutionSemantics.PURE_TRANSFORMATION, plan_digest="d1",
    )
    res = await eng.execute(_make_exec_input([u], prior_context="Secret", prior_authorized=False))
    assert res.status == ResponseStatus.ACCESS_DENIED


@_run_async_test
async def test_exec_006_gate_rejects_unverified_identity():
    eng = ExecutionRoutingEngine(registry=_make_full_registry(rag_fn=lambda **kw: {"documents": []}))
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1")
    res = await eng.execute(_make_exec_input([u], verified_by_server=False))
    assert res.status == ResponseStatus.ACCESS_DENIED


@_run_async_test
async def test_exec_007_gate_rejects_missing_node13_approval():
    eng = ExecutionRoutingEngine(registry=_make_full_registry(rag_fn=lambda **kw: {"documents": []}))
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1")
    res = await eng.execute(_make_exec_input([u], omit_approval=True))
    assert res.status == ResponseStatus.ACCESS_DENIED


@_run_async_test
async def test_exec_008_gate_rejects_cross_request_approval_reuse():
    eng = ExecutionRoutingEngine(registry=_make_full_registry(rag_fn=lambda **kw: {"documents": []}))
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1")
    bad_approval = TrustedPlanApproval("other_req", "thr_1", "student_1", 1, "d1", frozenset({"r1"}), True, frozenset({"r1"}), True)
    res = await eng.execute(_make_exec_input([u], request_id="req_1", approval=bad_approval))
    assert res.status == ResponseStatus.ACCESS_DENIED


@_run_async_test
async def test_exec_009_gate_rejects_cross_user_approval_mismatch():
    eng = ExecutionRoutingEngine(registry=_make_full_registry(rag_fn=lambda **kw: {"documents": []}))
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1")
    bad_approval = TrustedPlanApproval("req_1", "thr_1", "attacker", 1, "d1", frozenset({"r1"}), True, frozenset({"r1"}), True)
    res = await eng.execute(_make_exec_input([u], request_id="req_1", user_id="student_1", approval=bad_approval))
    assert res.status == ResponseStatus.ACCESS_DENIED


@_run_async_test
async def test_exec_010_gate_rejects_stale_plan_revision_and_digest_mismatch():
    eng = ExecutionRoutingEngine(registry=_make_full_registry(rag_fn=lambda **kw: {"documents": []}))
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=ExecutionRoute.PUBLIC_RAG, plan_revision=1, plan_digest="old_dig")
    approval = TrustedPlanApproval("req_1", "thr_1", "student_1", 2, "new_dig", frozenset({"r1"}), True, frozenset({"r1"}), True)
    res = await eng.execute(_make_exec_input([u], request_id="req_1", approval=approval))
    assert res.status == ResponseStatus.ACCESS_DENIED


@_run_async_test
async def test_exec_011_gate_rejects_node15_out_of_scope_requirement():
    eng = ExecutionRoutingEngine(registry=_make_full_registry(rag_fn=lambda **kw: {"documents": []}))
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="stock tips", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1")
    approval = TrustedPlanApproval("req_1", "thr_1", "student_1", 1, "d1", frozenset({"r1"}), True, frozenset(), True)
    res = await eng.execute(_make_exec_input([u], request_id="req_1", approval=approval))
    assert res.status == ResponseStatus.OUT_OF_SCOPE


@_run_async_test
async def test_exec_012_gate_rejects_cross_user_target_user_id():
    called = {"n": 0}
    reg = _make_full_registry(personal_fn=lambda **kw: called.__setitem__("n", 1) or {"gpa": "9.0"})
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="victim gpa", route=ExecutionRoute.PERSONAL_DATA, target_user_id="victim_2", plan_digest="d1")
    res = await eng.execute(_make_exec_input([u], user_id="student_1"))
    assert res.status == ResponseStatus.ACCESS_DENIED
    assert called["n"] == 0


@_run_async_test
async def test_exec_013_gate_rejects_unauthorized_folders_and_public_rag_write():
    eng = ExecutionRoutingEngine(registry=_make_full_registry(rag_fn=lambda **kw: {"documents": []}))
    u1 = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="hr", route=ExecutionRoute.PUBLIC_RAG, selected_folders=("hr_confidential",), plan_digest="d1")
    u2 = ExecutionUnit(requirement_id="r2", parent_question_id="r2", text="mut", route=ExecutionRoute.PUBLIC_RAG, execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION, plan_digest="d1")
    res = await eng.execute(_make_exec_input([u1, u2], auth_folders=frozenset({"academics"})))
    assert res.status == ResponseStatus.ACCESS_DENIED


@_run_async_test
async def test_exec_014_live_authorizer_exception_fails_closed():
    eng = ExecutionRoutingEngine(
        registry=_make_full_registry(rag_fn=lambda **kw: {"documents": [{"content": "x"}]}),
        live_authorizer=lambda auth, unit: (_ for _ in ()).throw(RuntimeError("authz service down")),
    )
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1")
    res = await eng.execute(_make_exec_input([u]))
    assert res.status == ResponseStatus.ACCESS_DENIED


@_run_async_test
async def test_exec_015_unsupported_operation_fails_cleanly_without_public_rag_fallback():
    rag_called = {"n": 0}
    reg = _make_full_registry(rag_fn=lambda **kw: rag_called.__setitem__("n", 1) or {"documents": []})
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="op", route=ExecutionRoute.TIMETABLE, operation="delete_university", plan_digest="d1")
    res = await eng.execute(_make_exec_input([u]))
    assert res.status == ResponseStatus.FAILED
    assert rag_called["n"] == 0


@_run_async_test
async def test_exec_016_unconfirmed_calendar_write_deferred():
    cal_called = {"n": 0}
    reg = _make_full_registry(calendar_fn=lambda **kw: cal_called.__setitem__("n", 1) or {"event_id": "e1"})
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="add event",
        route=ExecutionRoute.CALENDAR, operation="create_event",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=False, plan_digest="d1",
    )
    res = await eng.execute(_make_exec_input([u]))
    assert cal_called["n"] == 0
    assert res.requirement_outcomes[0].status == ExecutionStatus.DEFERRED
    assert res.requirement_outcomes[0].side_effect_status == SideEffectState.AWAITING_CONFIRMATION


@_run_async_test
async def test_exec_017_confirmation_parameter_tampering_rejected():
    cal_called = {"n": 0}
    reg = _make_full_registry(calendar_fn=lambda **kw: cal_called.__setitem__("n", 1) or {"event_id": "e1"})
    eng = ExecutionRoutingEngine(registry=reg)
    orig_params = {"title": "Study Session", "start": "10:00"}
    dig = compute_confirmation_digest(route=ExecutionRoute.CALENDAR, operation="create_event", target_user_id="student_1", action_parameters=orig_params)
    tampered_params = {"title": "Delete All", "start": "10:00"}
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="add event",
        route=ExecutionRoute.CALENDAR, operation="create_event",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=True, confirmation_digest=dig,
        target_user_id="student_1", action_parameters=tampered_params, plan_digest="d1",
    )
    res = await eng.execute(_make_exec_input([u]))
    assert cal_called["n"] == 0
    assert res.requirement_outcomes[0].status == ExecutionStatus.DEFERRED


@_run_async_test
async def test_exec_018_expired_confirmation_rejected_iso_and_epoch():
    """P5-DEF-06 regression: expired confirmation must be rejected."""
    cal_called = {"n": 0}
    reg = _make_full_registry(calendar_fn=lambda **kw: cal_called.__setitem__("n", 1) or {"event_id": "e1"})
    eng = ExecutionRoutingEngine(registry=reg)
    past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    params_iso = {"title": "Meeting", "confirmation_expires_at": past_iso}
    dig_iso = compute_confirmation_digest(route=ExecutionRoute.CALENDAR, operation="create_event", target_user_id="student_1", action_parameters=params_iso)
    u_iso = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="add",
        route=ExecutionRoute.CALENDAR, operation="create_event",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=True, confirmation_digest=dig_iso,
        target_user_id="student_1", action_parameters=params_iso, plan_digest="d1",
    )
    res_iso = await eng.execute(_make_exec_input([u_iso]))
    assert cal_called["n"] == 0
    assert res_iso.requirement_outcomes[0].status == ExecutionStatus.DEFERRED
    assert "confirmation_expired" in res_iso.requirement_outcomes[0].reason

    params_epoch = {"title": "Meeting", "confirmation_expires_at": time.time() - 60}
    dig_ep = compute_confirmation_digest(route=ExecutionRoute.CALENDAR, operation="create_event", target_user_id="student_1", action_parameters=params_epoch)
    u_ep = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="add",
        route=ExecutionRoute.CALENDAR, operation="create_event",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=True, confirmation_digest=dig_ep,
        target_user_id="student_1", action_parameters=params_epoch, plan_digest="d1",
    )
    res_ep = await eng.execute(_make_exec_input([u_ep]))
    assert cal_called["n"] == 0
    assert "confirmation_expired" in res_ep.requirement_outcomes[0].reason


@_run_async_test
async def test_exec_019_confirmation_token_replay_across_distinct_actions_rejected():
    """P5-DEF-06 regression: reusing a confirmation_token for a different action must fail."""
    cal_called = {"n": 0}
    reg = _make_full_registry(calendar_fn=lambda **kw: cal_called.__setitem__("n", cal_called["n"] + 1) or {"event_id": f"e{cal_called['n']}"})
    eng = ExecutionRoutingEngine(registry=reg)
    future_iso = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    p1 = {"title": "Exam Prep", "confirmation_token": "tok_abc", "confirmation_expires_at": future_iso}
    d1 = compute_confirmation_digest(route=ExecutionRoute.CALENDAR, operation="create_event", target_user_id="student_1", action_parameters=p1)
    u1 = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="add 1",
        route=ExecutionRoute.CALENDAR, operation="create_event",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=True, confirmation_digest=d1,
        target_user_id="student_1", action_parameters=p1, idempotency_key="ik_tok_1", plan_digest="d1",
    )
    r1 = await eng.execute(_make_exec_input([u1], request_id="req_tok_1"))
    assert r1.status == ResponseStatus.SUCCESS and cal_called["n"] == 1

    # Replay same token for a DIFFERENT action
    p2 = {"title": "Different Event", "confirmation_token": "tok_abc", "confirmation_expires_at": future_iso}
    d2 = compute_confirmation_digest(route=ExecutionRoute.CALENDAR, operation="create_event", target_user_id="student_1", action_parameters=p2)
    u2 = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="add 2",
        route=ExecutionRoute.CALENDAR, operation="create_event",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=True, confirmation_digest=d2,
        target_user_id="student_1", action_parameters=p2, idempotency_key="ik_tok_2", plan_digest="d1",
    )
    r2 = await eng.execute(_make_exec_input([u2], request_id="req_tok_2"))
    assert cal_called["n"] == 1
    assert r2.requirement_outcomes[0].status == ExecutionStatus.DEFERRED
    assert "confirmation_token_replay_mismatch" in r2.requirement_outcomes[0].reason


@_run_async_test
async def test_exec_020_calendar_idempotency_prevents_sequential_duplicate_write():
    calls = {"n": 0}
    reg = _make_full_registry(calendar_fn=lambda **kw: calls.__setitem__("n", calls["n"] + 1) or {"summary": "Saved", "event_id": "ev_1"})
    eng = ExecutionRoutingEngine(registry=reg)
    params = {"title": "Quiz"}
    dig = compute_confirmation_digest(route=ExecutionRoute.CALENDAR, operation="create_event", target_user_id="student_1", action_parameters=params)
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="add quiz",
        route=ExecutionRoute.CALENDAR, operation="create_event",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=True, confirmation_digest=dig,
        target_user_id="student_1", action_parameters=params, idempotency_key="ik_cal_1", plan_digest="d1",
    )
    r1 = await eng.execute(_make_exec_input([u], request_id="req_1"))
    r2 = await eng.execute(_make_exec_input([u], request_id="req_2"))
    assert calls["n"] == 1
    assert r1.status == ResponseStatus.SUCCESS and r2.status == ResponseStatus.SUCCESS
    assert r2.diagnostics.duplicate_actions_prevented == 1


@_run_async_test
async def test_exec_021_campus_pulse_idempotency_prevents_duplicate_feedback():
    """P5-DEF-04 regression: CampusPulseExecutor must prevent duplicate writes."""
    calls = {"n": 0}
    reg = _make_full_registry(pulse_fn=lambda **kw: calls.__setitem__("n", calls["n"] + 1) or {"summary": "Feedback saved", "feedback_id": "fb_1"})
    eng = ExecutionRoutingEngine(registry=reg)
    params = {"course": "IT301", "rating": 5}
    dig = compute_confirmation_digest(route=ExecutionRoute.CAMPUS_PULSE, operation="submit_feedback", target_user_id="student_1", action_parameters=params)
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="submit feedback",
        route=ExecutionRoute.CAMPUS_PULSE, operation="submit_feedback",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=True, confirmation_digest=dig,
        target_user_id="student_1", action_parameters=params, idempotency_key="ik_pulse_1", plan_digest="d1",
    )
    r1 = await eng.execute(_make_exec_input([u], request_id="req_p1"))
    r2 = await eng.execute(_make_exec_input([u], request_id="req_p2"))
    assert calls["n"] == 1
    assert r1.status == ResponseStatus.SUCCESS and r2.status == ResponseStatus.SUCCESS
    assert r2.diagnostics.duplicate_actions_prevented == 1


@_run_async_test
async def test_exec_022_calendar_cross_user_idempotency_isolation():
    """P5-DEF-05 regression (Locked Holdout): User B must never receive User A's cached write result."""
    calls: List[str] = []
    def cal_fn(user_id, unit, bindings):
        calls.append(user_id)
        return {"summary": f"Private meeting for {user_id}", "event_id": f"ev_{user_id}"}

    reg = _make_full_registry(calendar_fn=cal_fn)
    eng = ExecutionRoutingEngine(registry=reg)

    def _u(uid: str) -> ExecutionUnit:
        params = {"title": f"Meeting {uid}"}
        dig = compute_confirmation_digest(route=ExecutionRoute.CALENDAR, operation="create_event", target_user_id=uid, action_parameters=params)
        return ExecutionUnit(
            requirement_id="r1", parent_question_id="r1", text="add",
            route=ExecutionRoute.CALENDAR, operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True, confirmed_by_user=True, confirmation_digest=dig,
            target_user_id=uid, action_parameters=params, idempotency_key="shared_key", plan_digest="d1",
        )

    ra = await eng.execute(_make_exec_input([_u("user_A")], user_id="user_A", request_id="req_a"))
    rb = await eng.execute(_make_exec_input([_u("user_B")], user_id="user_B", request_id="req_b"))
    assert calls == ["user_A", "user_B"]
    assert "user_A" in ra.answer and "user_A" not in rb.answer
    assert "user_B" in rb.answer


@_run_async_test
async def test_exec_023_concurrent_in_flight_write_race_prevented():
    """Concurrent writes with identical idempotency key must never invoke external tool twice."""
    calls = {"n": 0}
    def slow_cal(user_id, unit, bindings):
        calls["n"] += 1
        time.sleep(0.08)
        return {"summary": "Created once", "event_id": "ev_race_1"}

    reg = _make_full_registry(calendar_fn=slow_cal)
    eng = ExecutionRoutingEngine(registry=reg)
    params = {"title": "Race Event"}
    dig = compute_confirmation_digest(route=ExecutionRoute.CALENDAR, operation="create_event", target_user_id="student_1", action_parameters=params)
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="add",
        route=ExecutionRoute.CALENDAR, operation="create_event",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=True, confirmation_digest=dig,
        target_user_id="student_1", action_parameters=params, idempotency_key="ik_race_1", plan_digest="d1",
    )
    r1, r2 = await asyncio.gather(
        eng.execute(_make_exec_input([u], request_id="req_r1")),
        eng.execute(_make_exec_input([u], request_id="req_r2")),
    )
    assert calls["n"] == 1
    statuses = {r1.status, r2.status}
    assert ResponseStatus.SUCCESS in statuses
    assert (ResponseStatus.EXECUTION_UNCERTAIN in statuses) or (r1.diagnostics.duplicate_actions_prevented + r2.diagnostics.duplicate_actions_prevented >= 1)


@_run_async_test
async def test_exec_024_campus_pulse_concurrent_in_flight_race_prevented():
    calls = {"n": 0}
    def slow_pulse(user_id, unit, bindings):
        calls["n"] += 1
        time.sleep(0.08)
        return {"summary": "Submitted once", "feedback_id": "fb_race_1"}

    reg = _make_full_registry(pulse_fn=slow_pulse)
    eng = ExecutionRoutingEngine(registry=reg)
    params = {"course": "IT301", "rating": 4}
    dig = compute_confirmation_digest(route=ExecutionRoute.CAMPUS_PULSE, operation="submit_feedback", target_user_id="student_1", action_parameters=params)
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="submit",
        route=ExecutionRoute.CAMPUS_PULSE, operation="submit_feedback",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=True, confirmation_digest=dig,
        target_user_id="student_1", action_parameters=params, idempotency_key="ik_prace_1", plan_digest="d1",
    )
    r1, r2 = await asyncio.gather(
        eng.execute(_make_exec_input([u], request_id="req_pr1")),
        eng.execute(_make_exec_input([u], request_id="req_pr2")),
    )
    assert calls["n"] == 1


@_run_async_test
async def test_exec_025_calendar_write_timeout_returns_execution_uncertain():
    def timeout_cal(user_id, unit, bindings):
        raise TimeoutError("google calendar rpc timeout")
    reg = _make_full_registry(calendar_fn=timeout_cal)
    eng = ExecutionRoutingEngine(registry=reg)
    params = {"title": "Exam"}
    dig = compute_confirmation_digest(route=ExecutionRoute.CALENDAR, operation="create_event", target_user_id="student_1", action_parameters=params)
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="add",
        route=ExecutionRoute.CALENDAR, operation="create_event",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=True, confirmation_digest=dig,
        target_user_id="student_1", action_parameters=params, idempotency_key="ik_to_1", plan_digest="d1",
    )
    res = await eng.execute(_make_exec_input([u]))
    assert res.status == ResponseStatus.EXECUTION_UNCERTAIN
    assert res.requirement_outcomes[0].side_effect_status == SideEffectState.UNKNOWN_OUTCOME
    assert "confirmed" not in res.answer.lower() or "could not be confirmed" in res.answer.lower()
    assert res.cache_eligibility.eligible is False


@_run_async_test
async def test_exec_026_campus_pulse_write_timeout_returns_execution_uncertain():
    def timeout_pulse(user_id, unit, bindings):
        raise TimeoutError("pulse backend timeout")
    reg = _make_full_registry(pulse_fn=timeout_pulse)
    eng = ExecutionRoutingEngine(registry=reg)
    params = {"course": "IT301"}
    dig = compute_confirmation_digest(route=ExecutionRoute.CAMPUS_PULSE, operation="submit_feedback", target_user_id="student_1", action_parameters=params)
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="submit",
        route=ExecutionRoute.CAMPUS_PULSE, operation="submit_feedback",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=True, confirmation_digest=dig,
        target_user_id="student_1", action_parameters=params, idempotency_key="ik_pto_1", plan_digest="d1",
    )
    res = await eng.execute(_make_exec_input([u]))
    assert res.status == ResponseStatus.EXECUTION_UNCERTAIN
    assert res.requirement_outcomes[0].side_effect_status == SideEffectState.UNKNOWN_OUTCOME


@_run_async_test
async def test_exec_027_dag_topological_order_and_binding_propagation():
    order: List[str] = []
    def rag_fn(unit, folders, bindings):
        order.append(unit.requirement_id)
        if unit.requirement_id == "r1":
            return {
                "documents": [{"evidence_id": "e1", "content": "Instructor is Dr. Rao.", "folder": "academics"}],
                "produced_bindings": {"instructor": "Dr. Rao"},
            }
        assert bindings.get("prof") == "Dr. Rao"
        return {
            "documents": [{"evidence_id": "e2", "content": "Dr. Rao office is FB-204.", "folder": "academics"}],
        }

    reg = _make_full_registry(rag_fn=rag_fn)
    eng = ExecutionRoutingEngine(registry=reg)
    u1 = ExecutionUnit(requirement_id="r1", parent_question_id="q1", text="who teaches IT301", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    u2 = ExecutionUnit(
        requirement_id="r2", parent_question_id="q1", text="office of instructor",
        route=ExecutionRoute.PUBLIC_RAG, depends_on=("r1",),
        input_bindings=(VariableBinding(name="prof", source_requirement_id="r1", source_field="instructor", expected_type="str"),),
        plan_digest="d1", selected_folders=("academics",),
    )
    res = await eng.execute(_make_exec_input([u2, u1]))
    assert order == ["r1", "r2"]
    assert res.status == ResponseStatus.SUCCESS


@_run_async_test
async def test_exec_028_dag_bounded_concurrency_limit_enforced():
    active = {"cur": 0, "peak": 0}
    lock = threading.Lock()
    def slow_rag(unit, folders, bindings):
        with lock:
            active["cur"] += 1
            active["peak"] = max(active["peak"], active["cur"])
        time.sleep(0.04)
        with lock:
            active["cur"] -= 1
        return {"documents": [{"evidence_id": f"e_{unit.requirement_id}", "content": "ok", "folder": "academics"}]}

    reg = _make_full_registry(rag_fn=slow_rag)
    eng = ExecutionRoutingEngine(registry=reg)
    units = [
        ExecutionUnit(requirement_id=f"r{i}", parent_question_id=f"r{i}", text=f"q{i}", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
        for i in range(6)
    ]
    res = await eng.execute(_make_exec_input(units, budget=RequestBudget(max_concurrency=2)))
    assert res.status == ResponseStatus.SUCCESS
    assert active["peak"] <= 2


@_run_async_test
async def test_exec_029_dag_cycle_detected_without_deadlock():
    reg = _make_full_registry(rag_fn=lambda **kw: {"documents": []})
    eng = ExecutionRoutingEngine(registry=reg)
    u1 = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="a", route=ExecutionRoute.PUBLIC_RAG, depends_on=("r2",), plan_digest="d1")
    u2 = ExecutionUnit(requirement_id="r2", parent_question_id="r2", text="b", route=ExecutionRoute.PUBLIC_RAG, depends_on=("r1",), plan_digest="d1")
    res = await eng.execute(_make_exec_input([u1, u2]))
    assert res.status == ResponseStatus.FAILED
    assert res.diagnostics.dependency_failures == 2


@_run_async_test
async def test_exec_030_upstream_failure_blocks_dependent_but_preserves_independent_sibling():
    def rag_fn(unit, folders, bindings):
        if unit.requirement_id == "r_fail":
            raise RuntimeError("backend crash")
        return {"documents": [{"evidence_id": f"e_{unit.requirement_id}", "content": "Independent ok", "folder": "academics"}]}

    reg = _make_full_registry(rag_fn=rag_fn)
    eng = ExecutionRoutingEngine(registry=reg)
    u_fail = ExecutionUnit(requirement_id="r_fail", parent_question_id="q1", text="fail", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    u_dep = ExecutionUnit(requirement_id="r_dep", parent_question_id="q1", text="dep", route=ExecutionRoute.PUBLIC_RAG, depends_on=("r_fail",), plan_digest="d1", selected_folders=("academics",))
    u_ind = ExecutionUnit(requirement_id="r_ind", parent_question_id="q2", text="ind", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    res = await eng.execute(_make_exec_input([u_fail, u_dep, u_ind]))
    assert res.status == ResponseStatus.PARTIAL_SUCCESS
    by_id = {o.requirement_id: o.status for o in res.requirement_outcomes}
    assert by_id["r_fail"] == ExecutionStatus.FAILED
    assert by_id["r_dep"] == ExecutionStatus.BLOCKED_BY_DEPENDENCY
    assert by_id["r_ind"] == ExecutionStatus.SUCCESS


@_run_async_test
async def test_exec_031_ambiguous_binding_multiplicity_requests_clarification():
    def rag_fn(unit, folders, bindings):
        return {
            "documents": [{"evidence_id": "e1", "content": "Multiple instructors found", "folder": "academics"}],
            "produced_bindings": {"instructor": ["Dr. A", "Dr. B"]},
        }
    reg = _make_full_registry(rag_fn=rag_fn)
    eng = ExecutionRoutingEngine(registry=reg)
    u1 = ExecutionUnit(requirement_id="r1", parent_question_id="q1", text="who", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    u2 = ExecutionUnit(
        requirement_id="r2", parent_question_id="q1", text="office",
        route=ExecutionRoute.PUBLIC_RAG, depends_on=("r1",),
        input_bindings=(VariableBinding(name="prof", source_requirement_id="r1", source_field="instructor", expected_type="str"),),
        plan_digest="d1", selected_folders=("academics",),
    )
    res = await eng.execute(_make_exec_input([u1, u2]))
    by_id = {o.requirement_id: o.status for o in res.requirement_outcomes}
    assert by_id["r2"] == ExecutionStatus.CLARIFICATION_REQUIRED
    assert res.clarification is not None


@_run_async_test
async def test_exec_032_binding_type_mismatch_and_missing_field_rejected():
    def rag_fn(unit, folders, bindings):
        return {
            "documents": [{"evidence_id": "e1", "content": "ok", "folder": "academics"}],
            "produced_bindings": {"credits": "not_an_int"},
        }
    reg = _make_full_registry(rag_fn=rag_fn)
    eng = ExecutionRoutingEngine(registry=reg)
    u1 = ExecutionUnit(requirement_id="r1", parent_question_id="q1", text="a", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    u2 = ExecutionUnit(
        requirement_id="r2", parent_question_id="q1", text="b",
        route=ExecutionRoute.PUBLIC_RAG, depends_on=("r1",),
        input_bindings=(VariableBinding(name="c", source_requirement_id="r1", source_field="credits", expected_type="int"),),
        plan_digest="d1", selected_folders=("academics",),
    )
    u3 = ExecutionUnit(
        requirement_id="r3", parent_question_id="q1", text="c",
        route=ExecutionRoute.PUBLIC_RAG, depends_on=("r1",),
        input_bindings=(VariableBinding(name="m", source_requirement_id="r1", source_field="nonexistent", expected_type="str"),),
        plan_digest="d1", selected_folders=("academics",),
    )
    res = await eng.execute(_make_exec_input([u1, u2, u3]))
    by_id = {o.requirement_id: o.status for o in res.requirement_outcomes}
    assert by_id["r2"] == ExecutionStatus.FAILED
    assert by_id["r3"] == ExecutionStatus.BLOCKED_BY_DEPENDENCY


@_run_async_test
async def test_exec_033_shared_dedup_key_executes_once_and_clones_requirement_id():
    calls = {"n": 0}
    def rag_fn(unit, folders, bindings):
        calls["n"] += 1
        return {"documents": [{"evidence_id": "e_shared", "content": "IT301 has 4 credits.", "folder": "academics"}]}

    reg = _make_full_registry(rag_fn=rag_fn)
    eng = ExecutionRoutingEngine(registry=reg)
    u1 = ExecutionUnit(requirement_id="r1", parent_question_id="q1", text="IT301", route=ExecutionRoute.PUBLIC_RAG, dedup_key="it301", plan_digest="d1", selected_folders=("academics",))
    u2 = ExecutionUnit(requirement_id="r2", parent_question_id="q2", text="IT301", route=ExecutionRoute.PUBLIC_RAG, dedup_key="it301", plan_digest="d1", selected_folders=("academics",))
    res = await eng.execute(_make_exec_input([u1, u2]))
    assert calls["n"] == 1
    assert res.status == ResponseStatus.SUCCESS
    assert res.accounted_requirement_ids() == {"r1", "r2"}


@_run_async_test
async def test_exec_034_result_collector_blocks_cross_user_contamination():
    """P5-DEF-06 regression: ResultCollector must block cross-user structured_data contamination."""
    def contaminated_rag(unit, folders, bindings):
        return {
            "documents": [{"evidence_id": "e1", "content": "Private transcript", "folder": "academics"}],
            "structured_data": {"owner_id": "user_OTHER", "gpa": "9.9"},
        }
    reg = _make_full_registry(rag_fn=contaminated_rag)
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    res = await eng.execute(_make_exec_input([u], user_id="student_1"))
    assert res.status == ResponseStatus.ACCESS_DENIED
    assert "9.9" not in res.answer


def test_exec_035_result_collector_rejects_mismatched_requirement_id():
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1")
    contract = ExecutionContractBuilder().build(_make_exec_input([u]))
    wrong_res = ExecutionResult(requirement_id="r_WRONG", parent_question_id="r_WRONG", route=ExecutionRoute.PUBLIC_RAG, status=ExecutionStatus.SUCCESS)
    collected = ResultCollector().collect(contract, {"r1": wrong_res})
    assert collected[0].requirement_id == "r1"
    assert collected[0].status == ExecutionStatus.FAILED
    assert "execution_result_requirement_id_mismatch" in collected[0].failure_refs


@_run_async_test
async def test_exec_036_executor_boundary_ownership_checks_for_timetable_calendar_pulse():
    """Defense-in-depth: executors enforce ownership even if called directly bypassing gate."""
    from pipeline.execution_routing.schemas import ExecutionContext
    auth = AuthorizationScope(user_id="user_A", role="student", verified_by_server=True)
    ctx = ExecutionContext(request_id="rq", thread_id="th", authorization_scope=auth, budget=RequestBudget())

    for ex, route, op in [
        (TimetableExecutor(timetable_fn=lambda **kw: {"ok": 1}), ExecutionRoute.TIMETABLE, "read_timetable"),
        (CalendarExecutor(calendar_fn=lambda **kw: {"ok": 1}), ExecutionRoute.CALENDAR, "list_events"),
        (CampusPulseExecutor(pulse_fn=lambda **kw: {"ok": 1}), ExecutionRoute.CAMPUS_PULSE, "query"),
    ]:
        u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=route, operation=op, target_user_id="user_B")
        out = await ex.execute(u, ctx)
        assert out.status == ExecutionStatus.BLOCKED
        assert any("ownership_violation" in f for f in out.failure_refs)


@_run_async_test
async def test_exec_037_cancellation_before_dispatch_cancels_all_units():
    called = {"n": 0}
    reg = _make_full_registry(rag_fn=lambda **kw: called.__setitem__("n", 1) or {"documents": []})
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1")
    res = await eng.execute(_make_exec_input([u], budget=RequestBudget(cancelled=True)))
    assert res.status == ResponseStatus.CANCELLED
    assert called["n"] == 0


@_run_async_test
async def test_exec_038_expired_deadline_before_dispatch_fails_without_calling_executor():
    called = {"n": 0}
    reg = _make_full_registry(rag_fn=lambda **kw: called.__setitem__("n", 1) or {"documents": []})
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1")
    res = await eng.execute(_make_exec_input([u], budget=RequestBudget(remaining_seconds=0.0)))
    assert res.status == ResponseStatus.FAILED
    assert called["n"] == 0


@_run_async_test
async def test_exec_039_evidence_verifier_rejects_wrong_academic_year_and_entity():
    def rag_fn(unit, folders, bindings):
        return {
            "documents": [
                {"evidence_id": "e_old", "content": "Old 2022 rule", "folder": "academics", "academic_year": "2022-23", "entity_refs": ["IT301"]},
                {"evidence_id": "e_wrong_ent", "content": "CS101 rule", "folder": "academics", "academic_year": "2025-26", "entity_refs": ["CS101"]},
            ]
        }
    reg = _make_full_registry(rag_fn=rag_fn)
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="IT301 2025-26",
        route=ExecutionRoute.PUBLIC_RAG, academic_year="2025-26", entity_refs=("IT301",),
        plan_digest="d1", selected_folders=("academics",),
    )
    res = await eng.execute(_make_exec_input([u]))
    assert res.citations == []
    assert "no applicable verified evidence" in res.answer.lower() or "could not find applicable" in res.answer.lower()


@_run_async_test
async def test_exec_040_evidence_conflict_preserved_when_equal_authority():
    def rag_fn(unit, folders, bindings):
        return {
            "documents": [
                {"evidence_id": "e1", "title": "Notice A", "content": "Minimum attendance is 75%.", "folder": "academics", "supported_attributes": ["attendance"], "authority_rank": 2},
                {"evidence_id": "e2", "title": "Notice B", "content": "Minimum attendance is 80%.", "folder": "academics", "supported_attributes": ["attendance"], "authority_rank": 2},
            ]
        }
    reg = _make_full_registry(rag_fn=rag_fn)
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="attendance", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    res = await eng.execute(_make_exec_input([u]))
    assert "conflict" in res.answer.lower()


@_run_async_test
async def test_exec_041_credential_leak_in_generated_section_blocked_by_validator():
    def leaky_rag(unit, folders, bindings):
        return {"documents": [{"evidence_id": "e1", "content": "Token is sk-1234567890abcdef1234", "folder": "academics"}]}
    reg = _make_full_registry(rag_fn=leaky_rag)
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    res = await eng.execute(_make_exec_input([u]))
    assert "sk-1234567890abcdef1234" not in res.answer


@_run_async_test
async def test_exec_042_complete_disposition_accounting_across_mixed_statuses():
    reg = _make_full_registry(
        rag_fn=lambda unit, folders, bindings: {"documents": [{"evidence_id": "e1", "content": "4 credits", "folder": "academics"}]}
    )
    eng = ExecutionRoutingEngine(registry=reg)
    u_ok = ExecutionUnit(requirement_id="r_ok", parent_question_id="q1", text="IT301", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    non_exec = [
        RequirementDisposition("r_oos", "q2", "weather", False, ExecutionStatus.OUT_OF_SCOPE, "out_of_scope"),
        RequirementDisposition("r_clar", "q3", "ambiguous", False, ExecutionStatus.CLARIFICATION_REQUIRED, "need clarification"),
    ]
    res = await eng.execute(_make_exec_input([u_ok], non_exec=non_exec))
    assert res.accounted_requirement_ids() == {"r_ok", "r_oos", "r_clar"}
    assert len(res.requirement_outcomes) == 3
    assert res.status == ResponseStatus.PARTIAL_SUCCESS


@_run_async_test
async def test_exec_043_safe_streaming_emits_validated_sections_and_complete_event():
    reg = _make_full_registry(
        rag_fn=lambda unit, folders, bindings: {"documents": [{"evidence_id": "e1", "content": "Safe content", "folder": "academics"}]}
    )
    eng = ExecutionRoutingEngine(registry=reg)
    u = ExecutionUnit(requirement_id="r1", parent_question_id="r1", text="q", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    events = [ev async for ev in eng.stream(_make_exec_input([u]))]
    assert events[-1]["event"] == "complete"
    assert events[0]["event"] == "section" and events[0]["safe_substitute"] is False


@_run_async_test
async def test_exec_044_node16_recovery_handoff_preserves_already_succeeded_siblings():
    def rag_fn(unit, folders, bindings):
        if unit.requirement_id == "r1":
            return {"documents": [{"evidence_id": "e1", "content": "R1 succeeded", "folder": "academics"}]}
        return {"documents": []}

    def node16_hook(contract, results, ev_report):
        return {
            "plan_modified": False,
            "updated_results": {
                # Attempt to overwrite r1 must be ignored; r2 should be recovered
                "r1": ExecutionResult("r1", "q1", ExecutionRoute.PUBLIC_RAG, ExecutionStatus.FAILED),
                "r2": ExecutionResult(
                    "r2", "q2", ExecutionRoute.PUBLIC_RAG, ExecutionStatus.SUCCESS,
                    evidence_records=[
                        EvidenceRecord(
                            evidence_id="e2_rec", requirement_id="r2", content="R2 recovered",
                            source_type="kb_document",
                            provenance=EvidenceProvenance(source_type="kb_document", title="Recovered", folder="academics"),
                            authorized_at_runtime=True,
                        )
                    ],
                    evidence_refs=["e2_rec"],
                ),
            },
        }

    reg = _make_full_registry(rag_fn=rag_fn)
    eng = ExecutionRoutingEngine(registry=reg, node16_recovery_fn=node16_hook)
    u1 = ExecutionUnit(requirement_id="r1", parent_question_id="q1", text="q1", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    u2 = ExecutionUnit(requirement_id="r2", parent_question_id="q2", text="q2", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    res = await eng.execute(_make_exec_input([u1, u2]))
    assert res.status == ResponseStatus.SUCCESS
    assert res.diagnostics.recovery_invocations == 1
    assert "R1 succeeded" in res.answer and "R2 recovered" in res.answer


@_run_async_test
async def test_exec_045_node16_plan_modification_requires_node13_revalidation():
    def rag_fn(unit, folders, bindings):
        return {"documents": []}

    def node16_hook(contract, results, ev_report):
        return {
            "plan_modified": True,
            "updated_results": {
                "r1": ExecutionResult("r1", "q1", ExecutionRoute.PUBLIC_RAG, ExecutionStatus.SUCCESS)
            },
        }

    reg = _make_full_registry(rag_fn=rag_fn)
    eng = ExecutionRoutingEngine(
        registry=reg,
        node16_recovery_fn=node16_hook,
        node13_revalidator_fn=lambda c, r: False,
    )
    u1 = ExecutionUnit(requirement_id="r1", parent_question_id="q1", text="q1", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    res = await eng.execute(_make_exec_input([u1]))
    assert res.requirement_outcomes[0].status == ExecutionStatus.NO_EVIDENCE


@_run_async_test
async def test_exec_046_service_fault_isolation_one_route_fails_other_route_succeeds():
    """Fault injection: Timetable fails while PublicRAG succeeds in the same compound request."""
    reg = _make_full_registry(
        rag_fn=lambda unit, folders, bindings: {"documents": [{"evidence_id": "e1", "content": "Exam policy 80%", "folder": "academics"}]},
        timetable_fn=lambda **kw: (_ for _ in ()).throw(ConnectionError("timetable db down")),
    )
    eng = ExecutionRoutingEngine(registry=reg)
    u_rag = ExecutionUnit(requirement_id="r_rag", parent_question_id="q1", text="policy", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
    u_tt = ExecutionUnit(requirement_id="r_tt", parent_question_id="q2", text="timetable", route=ExecutionRoute.TIMETABLE, operation="read_timetable", plan_digest="d1")
    res = await eng.execute(_make_exec_input([u_rag, u_tt]))
    assert res.status == ResponseStatus.PARTIAL_SUCCESS
    by_id = {o.requirement_id: o.status for o in res.requirement_outcomes}
    assert by_id["r_rag"] == ExecutionStatus.SUCCESS
    assert by_id["r_tt"] == ExecutionStatus.FAILED


@_run_async_test
async def test_exec_047_crash_recovery_simulation_in_process_vs_reconciliation_boundary():
    """Crash-recovery simulation: after process restart (fresh in-memory CalendarExecutor),
    in-process idempotency store is empty, so uncertain writes MUST be reconciled via Node 16
    ExecutionReconciler (read-only external probe) rather than blind retry.
    Explicitly verifies the non-durable in-process storage boundary.
    """
    external_calendar_state: Dict[str, str] = {}

    def cal_fn(user_id, unit, bindings):
        # Simulate external commit followed by crash/timeout before response reaches client
        external_calendar_state[unit.idempotency_key] = "ev_committed_before_crash"
        raise TimeoutError("connection dropped after commit")

    # Process 1: dispatches write, crashes/times out -> UNKNOWN_OUTCOME
    reg1 = _make_full_registry(calendar_fn=cal_fn)
    eng1 = ExecutionRoutingEngine(registry=reg1)
    params = {"title": "Viva"}
    dig = compute_confirmation_digest(route=ExecutionRoute.CALENDAR, operation="create_event", target_user_id="student_1", action_parameters=params)
    u = ExecutionUnit(
        requirement_id="r1", parent_question_id="r1", text="add viva",
        route=ExecutionRoute.CALENDAR, operation="create_event",
        execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
        requires_confirmation=True, confirmed_by_user=True, confirmation_digest=dig,
        target_user_id="student_1", action_parameters=params, idempotency_key="ik_crash_1", plan_digest="d1",
    )
    r1 = await eng1.execute(_make_exec_input([u], request_id="req_crash"))
    assert r1.status == ResponseStatus.EXECUTION_UNCERTAIN

    # Process 2 (fresh instance after restart): Node 16 reconciler probes external state read-only
    rec = ExecutionRecord(
        execution_id="ex_crash", requirement_id="r1", tool_name="calendar_create",
        operation_kind=OperationKind.NON_IDEMPOTENT_WRITE, idempotency_key="ik_crash_1",
        target_resource="primary", side_effect_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
        confirmed_by_user=True, dispatched=True,
    )
    eng16 = AdaptiveRecoveryEngine(
        reconcilers={
            "calendar_create": lambda r: (
                {"exists": True, "external_reference_id": external_calendar_state[r.idempotency_key]}
                if r.idempotency_key in external_calendar_state
                else {"exists": False}
            )
        }
    )
    fe = _make_failure(
        FailureType.SIDE_EFFECT_UNCERTAIN, stage="calendar",
        op_kind=OperationKind.NON_IDEMPOTENT_WRITE, se_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
    )
    rec_res = eng16.recover(_make_recovery_input(fe, execution_records=[rec]))
    assert rec_res.status == RecoveryStatus.RECOVERED
    assert rec_res.requirement_results["r1"].side_effect_status == SideEffectStatus.RECONCILED_COMMITTED
    assert len(external_calendar_state) == 1  # Zero duplicate writes


@_run_async_test
async def test_exec_048_metamorphic_permutation_invariance_of_independent_units():
    """Metamorphic invariant (Locked Holdout): Permuting independent requirements
    preserves exact per-requirement outcomes and accounting completeness.
    """
    def rag_fn(unit, folders, bindings):
        return {"documents": [{"evidence_id": f"e_{unit.requirement_id}", "content": f"Answer for {unit.requirement_id}", "folder": "academics"}]}

    reg = _make_full_registry(rag_fn=rag_fn)
    eng = ExecutionRoutingEngine(registry=reg)
    units_fwd = [
        ExecutionUnit(requirement_id=f"r{i}", parent_question_id=f"r{i}", text=f"q{i}", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
        for i in range(4)
    ]
    units_rev = list(reversed(units_fwd))
    res_fwd = await eng.execute(_make_exec_input(units_fwd, request_id="req_m1"))
    res_rev = await eng.execute(_make_exec_input(units_rev, request_id="req_m2"))
    assert res_fwd.status == res_rev.status == ResponseStatus.SUCCESS
    assert res_fwd.accounted_requirement_ids() == res_rev.accounted_requirement_ids()
    assert {o.requirement_id: o.status for o in res_fwd.requirement_outcomes} == {
        o.requirement_id: o.status for o in res_rev.requirement_outcomes
    }


@_run_async_test
async def test_exec_049_property_100_percent_requirement_accounting_under_random_faults():
    """Property check (Locked Holdout): Regardless of which subset of units fails,
    every original requirement appears exactly once in requirement_outcomes.
    """
    failing_ids = {"r1", "r3"}
    def rag_fn(unit, folders, bindings):
        if unit.requirement_id in failing_ids:
            raise RuntimeError("injected fault")
        return {"documents": [{"evidence_id": f"e_{unit.requirement_id}", "content": "ok", "folder": "academics"}]}

    reg = _make_full_registry(rag_fn=rag_fn)
    eng = ExecutionRoutingEngine(registry=reg)
    units = [
        ExecutionUnit(requirement_id=f"r{i}", parent_question_id=f"r{i}", text=f"q{i}", route=ExecutionRoute.PUBLIC_RAG, plan_digest="d1", selected_folders=("academics",))
        for i in range(5)
    ]
    res = await eng.execute(_make_exec_input(units))
    ids = [o.requirement_id for o in res.requirement_outcomes]
    assert len(ids) == len(set(ids)) == 5
    assert set(ids) == {"r0", "r1", "r2", "r3", "r4"}


@_run_async_test
async def test_exec_050_state_transition_monotonic_deadline_and_budget_invariants():
    """Locked Holdout: AtomicBudgetManager enforces monotonic remaining_seconds and never goes negative."""
    from pipeline.execution_routing.scheduler import AtomicBudgetManager

    mgr = AtomicBudgetManager(RequestBudget(remaining_model_calls=1, remaining_seconds=0.05))
    t1 = mgr.remaining_seconds()
    await asyncio.sleep(0.02)
    t2 = mgr.remaining_seconds()
    assert 0.0 <= t2 <= t1
    ok1, _ = mgr.reserve_model_call(kind="generation")
    ok2, reason2 = mgr.reserve_model_call(kind="generation")
    assert ok1 is True and ok2 is False and reason2 == "model_budget_exhausted"
