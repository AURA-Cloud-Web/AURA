"""Tests for Stages 17.1 (Contract), 17.2 (Fail-Closed Integrity Gate), and 17.3 (Deterministic Router).
Covers E01-E10, E41-E46, and all 9 mandatory security scenarios."""

from __future__ import annotations

import pytest

from pipeline.execution_routing import (
    DeterministicRequirementRouter,
    ExecutionContractBuilder,
    ExecutionIntegrityGate,
    ExecutionRoute,
    ExecutionSemantics,
    ExecutionStatus,
    ExecutorRegistry,
    PublicRAGExecutor,
    RequestBudget,
    RequirementDisposition,
    ResponseStatus,
    SideEffectState,
    TrustedPlanApproval,
    VariableBinding,
    compute_confirmation_digest,
)
from .conftest import make_auth, make_exec_input, make_unit, make_wired_engine


class TestExecutionContractAndGateSecurity:
    """Stages 17.1 & 17.2: Contract invariants + all 9 mandatory security scenarios (E41-E46)."""

    def test_contract_preserves_all_executable_and_non_executable_requirements(self):
        u1 = make_unit("r1", "IE406 grading")
        oos = RequirementDisposition("r2", "r2", "Car repair", False, ExecutionStatus.OUT_OF_SCOPE, "off_topic")
        inp = make_exec_input([u1], non_executable=[oos])
        contract = ExecutionContractBuilder().build(inp)
        assert contract.all_requirement_ids == ("r1", "r2")
        assert len(contract.executable_units) == 1
        assert len(contract.non_executable_dispositions) == 1

    def test_e41_stale_plan_revision_rejected(self):
        u1 = make_unit("r1", plan_revision=1, plan_digest="dig_v1")
        appr = TrustedPlanApproval("req_17", "thr_17", "202301001", plan_revision=2, plan_digest="dig_v1", approved_requirement_ids=frozenset({"r1"}))
        res = make_wired_engine().execute_sync(make_exec_input([u1], approval=appr))
        assert res.status == ResponseStatus.ACCESS_DENIED
        assert res.requirement_outcomes[0].status == ExecutionStatus.BLOCKED

    def test_e42_cross_request_approval_reuse_rejected(self):
        u1 = make_unit("r1")
        appr = TrustedPlanApproval("OTHER_REQ", "thr_17", "202301001", 1, "dig_v1", frozenset({"r1"}))
        res = make_wired_engine().execute_sync(make_exec_input([u1], request_id="req_17", approval=appr))
        assert res.status == ResponseStatus.ACCESS_DENIED

    def test_untrusted_client_supplied_approval_rejected(self):
        u1 = make_unit("r1")
        appr = TrustedPlanApproval("req_17", "thr_17", "202301001", 1, "dig_v1", frozenset({"r1"}), server_issued=False)
        res = make_wired_engine().execute_sync(make_exec_input([u1], approval=appr))
        assert res.status == ResponseStatus.ACCESS_DENIED

    def test_e43_live_authorization_change_before_execution_blocked(self):
        u1 = make_unit("r1", route=ExecutionRoute.PERSONAL_DATA)
        eng = make_wired_engine(live_authorizer=lambda auth, unit: (False, "session_revoked"))
        res = eng.execute_sync(make_exec_input([u1]))
        assert res.status == ResponseStatus.ACCESS_DENIED

    def test_authorization_infrastructure_unavailable_fails_closed(self):
        u1 = make_unit("r1")
        def _down(auth, unit):
            raise ConnectionError("auth service down")
        eng = make_wired_engine(live_authorizer=_down)
        res = eng.execute_sync(make_exec_input([u1]))
        assert res.status == ResponseStatus.ACCESS_DENIED

    def test_e44_unauthorized_other_student_target_blocked(self):
        u1 = make_unit("r1", route=ExecutionRoute.PERSONAL_DATA, target_user_id="202301999")
        res = make_wired_engine().execute_sync(make_exec_input([u1], auth=make_auth(user_id="202301001")))
        assert res.status == ResponseStatus.ACCESS_DENIED

    def test_unauthorized_folder_introduced_after_validation_blocked(self):
        u1 = make_unit("r1", selected_folders=("academics", "admin_confidential"))
        res = make_wired_engine().execute_sync(make_exec_input([u1], auth=make_auth(authorized_folders=("academics",))))
        assert res.status == ResponseStatus.ACCESS_DENIED

    def test_e45_read_only_executor_cannot_mutate(self):
        u1 = make_unit("r1", route=ExecutionRoute.PUBLIC_RAG, execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION)
        res = make_wired_engine().execute_sync(make_exec_input([u1]))
        assert res.status == ResponseStatus.ACCESS_DENIED

    def test_e46_confirmation_invalidated_after_material_parameter_change(self):
        old_digest = compute_confirmation_digest(
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            target_user_id=None,
            action_parameters={"title": "Meeting", "time": "10:00"},
        )
        u1 = make_unit(
            "r1",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            confirmation_digest=old_digest,
            action_parameters={"title": "Meeting", "time": "14:00"},  # mutated after confirmation!
        )
        res = make_wired_engine().execute_sync(make_exec_input([u1]))
        assert res.requirement_outcomes[0].status == ExecutionStatus.DEFERRED
        assert res.requirement_outcomes[0].side_effect_status == SideEffectState.AWAITING_CONFIRMATION

    def test_blocked_requirement_reintroduced_via_dependency_binding_rejected(self):
        oos = RequirementDisposition("r_blocked", "r_blocked", "Secret", False, ExecutionStatus.BLOCKED, "denied")
        u2 = make_unit(
            "r2",
            input_bindings=(VariableBinding("x", "r_blocked", "val"),),
        )
        res = make_wired_engine().execute_sync(make_exec_input([u2], non_executable=[oos]))
        assert res.requirement_outcomes[0].status == ExecutionStatus.BLOCKED_BY_DEPENDENCY


class TestDeterministicRoutingE01ToE10:
    """Stage 17.3: Deterministic 0-LLM routing across all AURA domains (E01-E10)."""

    def test_e01_public_rag_route(self):
        res = make_wired_engine().execute_sync(make_exec_input([make_unit("r1", route=ExecutionRoute.PUBLIC_RAG)]))
        assert res.status == ResponseStatus.SUCCESS
        assert res.requirement_outcomes[0].route == ExecutionRoute.PUBLIC_RAG
        assert res.diagnostics.routing_llm_calls == 0

    def test_e02_personal_data_route(self):
        res = make_wired_engine().execute_sync(make_exec_input([make_unit("r1", route=ExecutionRoute.PERSONAL_DATA, operation="read_grades")]))
        assert res.status == ResponseStatus.SUCCESS
        assert res.requirement_outcomes[0].route == ExecutionRoute.PERSONAL_DATA
        assert res.cache_eligibility.eligible is False
        assert res.cache_eligibility.contains_personal_data is True

    def test_e03_timetable_route_deterministic_rendering_zero_llm_calls(self):
        res = make_wired_engine().execute_sync(make_exec_input([make_unit("r1", route=ExecutionRoute.TIMETABLE, operation="read_timetable")]))
        assert res.status == ResponseStatus.SUCCESS
        assert "IE406" in res.answer
        assert res.diagnostics.model_calls_used == 0

    def test_e04_calendar_mutation_requires_confirmation(self):
        u = make_unit(
            "r1",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=False,
        )
        res = make_wired_engine().execute_sync(make_exec_input([u]))
        assert res.requirement_outcomes[0].status == ExecutionStatus.DEFERRED
        assert res.requirement_outcomes[0].side_effect_status == SideEffectState.AWAITING_CONFIRMATION

    def test_e05_campus_pulse_route(self):
        u = make_unit("r1", route=ExecutionRoute.CAMPUS_PULSE, operation="rankings")
        res = make_wired_engine().execute_sync(make_exec_input([u]))
        assert res.status == ResponseStatus.SUCCESS
        assert res.requirement_outcomes[0].route == ExecutionRoute.CAMPUS_PULSE

    def test_e06_transformation_avoids_unnecessary_retrieval(self):
        rag_called = []
        eng = make_wired_engine(rag_fn=lambda **kw: rag_called.append(1) or {"documents": []})
        u = make_unit(
            "r1",
            text="Summarize in bullets",
            route=ExecutionRoute.TRANSFORMATION,
            operation="summarize",
            execution_semantics=ExecutionSemantics.PURE_TRANSFORMATION,
        )
        res = eng.execute_sync(make_exec_input([u], prior_grounded_context="IE406 has 40% midsem and 40% endsem."))
        assert res.status == ResponseStatus.SUCCESS
        assert rag_called == []

    def test_e07_unsupported_route_controlled_failure_no_public_rag_fallback(self):
        reg = ExecutorRegistry()
        reg.register(PublicRAGExecutor(retriever_fn=lambda **kw: {"documents": []}))
        # Intentionally do NOT register PERSONAL_DATA
        u = make_unit("r1", route=ExecutionRoute.PERSONAL_DATA)
        contract = ExecutionContractBuilder().build(make_exec_input([u]))
        gate = ExecutionIntegrityGate(capabilities_lookup=reg.get_capabilities).verify(contract)
        routed, imm, _ = DeterministicRequirementRouter(reg).route_units(contract, gate)
        assert routed == []
        assert imm["r1"].status == ExecutionStatus.FAILED

    def test_e08_compound_public_and_personal_preserves_both_routes(self):
        u1 = make_unit("r1", "IE406 grading", route=ExecutionRoute.PUBLIC_RAG)
        u2 = make_unit("r2", "My timetable", route=ExecutionRoute.TIMETABLE, operation="read_timetable")
        res = make_wired_engine().execute_sync(make_exec_input([u1, u2]))
        assert res.status == ResponseStatus.SUCCESS
        routes = {o.requirement_id: o.route for o in res.requirement_outcomes}
        assert routes == {"r1": ExecutionRoute.PUBLIC_RAG, "r2": ExecutionRoute.TIMETABLE}

    def test_e09_out_of_scope_requirement_not_executed(self):
        called = []
        eng = make_wired_engine(rag_fn=lambda **kw: called.append(1) or {"documents": []})
        oos = RequirementDisposition("r1", "r1", "Repair car engine", False, ExecutionStatus.OUT_OF_SCOPE, "off_topic")
        res = eng.execute_sync(make_exec_input([], non_executable=[oos]))
        assert res.status == ResponseStatus.OUT_OF_SCOPE
        assert called == []

    def test_e10_unknown_executor_operation_rejected(self):
        u = make_unit("r1", route=ExecutionRoute.PUBLIC_RAG, operation="drop_database")
        res = make_wired_engine().execute_sync(make_exec_input([u]))
        assert res.requirement_outcomes[0].status == ExecutionStatus.FAILED
