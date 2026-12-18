"""Node 17 Tests: Stages 17.4–17.5 — Dependency Scheduler, Executors, Bindings, Budgets & Result Collector."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List

import pytest

from pipeline.execution_routing import (
    AtomicBudgetManager,
    EvidenceProvenance,
    EvidenceRecord,
    ExecutionContractBuilder,
    ExecutionResult,
    ExecutionRoute,
    ExecutionSemantics,
    ExecutionStatus,
    RequestBudget,
    ResultCollector,
    RuntimeBindingValidator,
    SideEffectState,
    VariableBinding,
)

from .conftest import make_auth, make_exec_input, make_unit, make_wired_engine


class TestDependencySchedulerAndConcurrency:
    """Tests E11–E16: DAG cycle detection, bounded concurrency, shared dedup, propagation."""

    def test_e11_kahn_cycle_detection_fails_closed(self):
        u1 = make_unit("r1", "Step 1", depends_on=("r2",))
        u2 = make_unit("r2", "Step 2", depends_on=("r1",))
        engine = make_wired_engine()
        resp = engine.execute_sync(make_exec_input([u1, u2], original_query="Cyclic plan"))
        statuses = {o.requirement_id: o.status for o in resp.requirement_outcomes}
        assert statuses["r1"] in (ExecutionStatus.BLOCKED_BY_DEPENDENCY, ExecutionStatus.FAILED, ExecutionStatus.BLOCKED)
        assert statuses["r2"] in (ExecutionStatus.BLOCKED_BY_DEPENDENCY, ExecutionStatus.FAILED, ExecutionStatus.BLOCKED)
        assert len(resp.requirement_outcomes) == 2

    def test_e12_concurrent_independent_read_only_bounded_by_semaphore(self):
        active = 0
        peak = 0

        async def slow_rag(unit, folders, bindings):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.05)
            active -= 1
            return {
                "documents": [
                    {
                        "evidence_id": f"ev_{unit.requirement_id}",
                        "document_id": f"doc_{unit.requirement_id}",
                        "title": f"Doc {unit.requirement_id}",
                        "folder": "academics",
                        "content": f"Verified content for {unit.requirement_id}",
                    }
                ]
            }

        units = [make_unit(f"r{i}", f"Query {i}") for i in range(6)]
        budget = RequestBudget(max_concurrency=2)
        engine = make_wired_engine(rag_fn=slow_rag)
        t0 = time.monotonic()
        resp = engine.execute_sync(make_exec_input(units, budget=budget, original_query="6 parallel queries"))
        elapsed = time.monotonic() - t0

        assert peak <= 2
        assert peak == 2
        assert elapsed < 0.28
        assert len(resp.requirement_outcomes) == 6
        assert all(o.status == ExecutionStatus.SUCCESS for o in resp.requirement_outcomes)

    def test_e13_shared_read_only_dependency_deduplication(self):
        calls: List[str] = []

        def rag_fn(unit, folders, bindings):
            calls.append(unit.requirement_id)
            return {
                "documents": [
                    {
                        "evidence_id": "ev_shared",
                        "document_id": "doc_ie406",
                        "title": "IE406 Syllabus",
                        "folder": "academics",
                        "content": "IE406 instructor is Dr. Sharma.",
                    }
                ],
                "produced_bindings": {"instructor": "Dr. Sharma"},
            }

        u1 = make_unit("r1", "Find IE406 syllabus", dedup_key="shared_ie406_syllabus")
        u2 = make_unit("r2", "Also read IE406 syllabus", dedup_key="shared_ie406_syllabus")
        engine = make_wired_engine(rag_fn=rag_fn)
        resp = engine.execute_sync(make_exec_input([u1, u2], original_query="Two requirements sharing syllabus"))
        assert len(calls) == 1
        assert len(resp.requirement_outcomes) == 2
        assert all(o.status == ExecutionStatus.SUCCESS for o in resp.requirement_outcomes)

    def test_e14_mandatory_dependency_failure_propagates_while_preserving_independent_sibling(self):
        def rag_fn(unit, folders, bindings):
            if unit.requirement_id == "r_fail":
                raise RuntimeError("Upstream retrieval backend error")
            return {
                "documents": [
                    {
                        "evidence_id": f"ev_{unit.requirement_id}",
                        "document_id": f"doc_{unit.requirement_id}",
                        "title": "Policy",
                        "folder": "academics",
                        "content": "Independent sibling result is available.",
                    }
                ]
            }

        u_fail = make_unit("r_fail", "Step A that fails")
        u_dep = make_unit("r_dep", "Step B depending on A", depends_on=("r_fail",))
        u_ind = make_unit("r_ind", "Independent query C")
        engine = make_wired_engine(rag_fn=rag_fn)
        resp = engine.execute_sync(make_exec_input([u_fail, u_dep, u_ind], original_query="Mixed DAG"))
        by_id = {o.requirement_id: o for o in resp.requirement_outcomes}
        assert by_id["r_fail"].status == ExecutionStatus.FAILED
        assert by_id["r_dep"].status == ExecutionStatus.BLOCKED_BY_DEPENDENCY
        assert by_id["r_ind"].status == ExecutionStatus.SUCCESS

    def test_e15_multi_hop_runtime_binding_success_and_multiplicity_ambiguity(self):
        def rag_single(unit, folders, bindings):
            if unit.requirement_id == "r1":
                return {
                    "documents": [
                        {
                            "evidence_id": "ev_r1",
                            "document_id": "doc_ie406",
                            "title": "IE406",
                            "folder": "academics",
                            "content": "IE406 is taught by Dr. Rao.",
                        }
                    ],
                    "produced_bindings": {"instructor_name": "Dr. Rao"},
                }
            inst = bindings.get("instructor")
            return {
                "documents": [
                    {
                        "evidence_id": "ev_r2",
                        "document_id": "doc_pubs",
                        "title": f"{inst} Publications",
                        "folder": "academics",
                        "content": f"{inst} published 5 papers on Graph Neural Networks.",
                    }
                ]
            }

        binding = VariableBinding(
            name="instructor",
            source_requirement_id="r1",
            source_field="instructor_name",
            required=True,
            expected_type="str",
        )
        u1 = make_unit("r1", "Who teaches IE406?")
        u2 = make_unit("r2", "List their publications", depends_on=("r1",), input_bindings=(binding,))
        engine = make_wired_engine(rag_fn=rag_single)
        resp = engine.execute_sync(make_exec_input([u1, u2], original_query="Who teaches IE406 and what are their publications?"))
        by_id = {o.requirement_id: o for o in resp.requirement_outcomes}
        assert by_id["r1"].status == ExecutionStatus.SUCCESS
        assert by_id["r2"].status == ExecutionStatus.SUCCESS
        assert "Dr. Rao" in resp.answer

        def rag_ambiguous(unit, folders, bindings):
            if unit.requirement_id == "r1":
                return {
                    "documents": [
                        {
                            "evidence_id": "ev_r1",
                            "document_id": "doc_ie406",
                            "title": "IE406",
                            "folder": "academics",
                            "content": "IE406 is co-taught by Dr. Rao and Dr. Mehta.",
                        }
                    ],
                    "produced_bindings": {"instructor_name": ["Dr. Rao", "Dr. Mehta"]},
                }
            raise AssertionError("r2 must not execute when scalar binding has ambiguous multiplicity")

        engine2 = make_wired_engine(rag_fn=rag_ambiguous)
        resp2 = engine2.execute_sync(make_exec_input([u1, u2], original_query="Who teaches IE406 and what are their publications?"))
        by_id2 = {o.requirement_id: o for o in resp2.requirement_outcomes}
        assert by_id2["r1"].status == ExecutionStatus.SUCCESS
        assert by_id2["r2"].status == ExecutionStatus.CLARIFICATION_REQUIRED

    def test_e16_runtime_binding_validator_unit_checks(self):
        validator = RuntimeBindingValidator()
        completed = {
            "r1": ExecutionResult(
                requirement_id="r1",
                parent_question_id="r1",
                route=ExecutionRoute.PUBLIC_RAG,
                status=ExecutionStatus.SUCCESS,
                produced_bindings={"items": ["a", "b"], "name": "IE406", "meta": {"k": 1}},
            )
        }
        u_amb = make_unit("r2", "Need scalar", depends_on=("r1",), input_bindings=(VariableBinding("x", "r1", "items", True, "scalar"),))
        ok, vals, fail_status, _ = validator.resolve_and_validate(u_amb, completed)
        assert not ok
        assert fail_status == ExecutionStatus.CLARIFICATION_REQUIRED

        u_opt = make_unit("r3", "Optional", depends_on=("r1",), input_bindings=(VariableBinding("opt", "r1", "missing", False, "str"),))
        ok2, vals2, fail_status2, _ = validator.resolve_and_validate(u_opt, completed)
        assert ok2 and vals2 == {} and fail_status2 is None

        u_list = make_unit("r4", "List", depends_on=("r1",), input_bindings=(VariableBinding("courses", "r1", "items", True, "list"),))
        ok3, vals3, fail_status3, _ = validator.resolve_and_validate(u_list, completed)
        assert ok3 and vals3["courses"] == ["a", "b"]


class TestBudgetCancellationAndDeadline:
    """Tests E17–E18: AtomicBudgetManager, deadline expiration, cancellation."""

    def test_e17_atomic_budget_manager_enforces_hard_ceilings(self):
        mgr = AtomicBudgetManager(RequestBudget(remaining_model_calls=1, max_model_calls=1, remaining_tokens=500))
        ok1, _ = mgr.reserve_model_call(kind="generation", tokens=300)
        assert ok1 is True
        ok2, reason2 = mgr.reserve_model_call(kind="generation", tokens=100)
        assert ok2 is False
        assert reason2

        mgr_tok = AtomicBudgetManager(RequestBudget(remaining_model_calls=5, max_model_calls=5, remaining_tokens=100))
        ok3, _ = mgr_tok.reserve_model_call(kind="generation", tokens=250)
        assert ok3 is False

    def test_e18_cancellation_and_deadline_stop_unstarted_work(self):
        executed: List[str] = []

        def rag_fn(unit, folders, bindings):
            executed.append(unit.requirement_id)
            return {"documents": []}

        budget_expired = RequestBudget(remaining_seconds=0.0)
        u1 = make_unit("r1", "Query after deadline")
        engine = make_wired_engine(rag_fn=rag_fn)
        resp = engine.execute_sync(make_exec_input([u1], budget=budget_expired))
        assert executed == []
        assert resp.requirement_outcomes[0].status in (ExecutionStatus.CANCELLED, ExecutionStatus.BLOCKED, ExecutionStatus.FAILED)

        budget_cancelled = RequestBudget(cancelled=True)
        u2 = make_unit("r2", "Cancelled query")
        resp2 = engine.execute_sync(make_exec_input([u2], budget=budget_cancelled))
        assert executed == []
        assert resp2.requirement_outcomes[0].status in (ExecutionStatus.CANCELLED, ExecutionStatus.BLOCKED)


class TestExecutorsAndResultCollector:
    """Tests E19–E20, E47–E48: Idempotency, uncertain writes, transformation, defense-in-depth collector."""

    def test_e19_calendar_idempotency_prevents_duplicate_side_effects(self):
        write_calls = 0

        def cal_fn(user_id, unit, bindings):
            nonlocal write_calls
            write_calls += 1
            return {"event_id": f"evt_{write_calls}", "summary": "Exam Prep"}

        engine = make_wired_engine(calendar_fn=cal_fn)
        u = make_unit(
            "r_cal",
            "Add Exam Prep to calendar",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="idem_exam_prep_1",
            action_parameters={"title": "Exam Prep", "start": "2026-12-20T10:00:00Z"},
            selected_folders=(),
        )
        r1 = engine.execute_sync(make_exec_input([u], original_query="Add Exam Prep to calendar"))
        r2 = engine.execute_sync(make_exec_input([u], original_query="Add Exam Prep to calendar"))
        assert write_calls == 1
        assert r1.requirement_outcomes[0].status == ExecutionStatus.SUCCESS
        assert r2.requirement_outcomes[0].status == ExecutionStatus.SUCCESS
        assert r2.diagnostics.duplicate_actions_prevented >= 1

    def test_e20_calendar_timeout_returns_uncertain_never_blindly_retried(self):
        attempts = 0

        def cal_timeout(user_id, unit, bindings):
            nonlocal attempts
            attempts += 1
            raise TimeoutError("Google Calendar API timed out after request dispatch")

        engine = make_wired_engine(calendar_fn=cal_timeout)
        u = make_unit(
            "r_cal",
            "Create meeting",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            idempotency_key="idem_timeout_1",
            action_parameters={"title": "Meeting", "start": "2026-12-21T11:00:00Z"},
            selected_folders=(),
        )
        resp = engine.execute_sync(make_exec_input([u], original_query="Create meeting"))
        assert attempts == 1
        outcome = resp.requirement_outcomes[0]
        assert outcome.status == ExecutionStatus.EXECUTION_UNCERTAIN
        assert outcome.side_effect_status == SideEffectState.UNKNOWN_OUTCOME
        assert any(w in resp.answer.lower() for w in ("uncertain", "confirm", "verify", "timeout", "could not"))

    def test_e47_transformation_executor_requires_grounded_authorized_source(self):
        engine = make_wired_engine()
        u = make_unit(
            "r_tr",
            "Summarize the prior answer into 2 bullet points",
            route=ExecutionRoute.TRANSFORMATION,
            operation="summarize",
            selected_folders=(),
        )
        resp_ok = engine.execute_sync(
            make_exec_input(
                [u],
                original_query="Summarize into bullets",
                prior_grounded_context="IE406 has 40% midsem, 40% endsem, and 20% labs.",
                prior_grounded_authorized=True,
            )
        )
        assert resp_ok.requirement_outcomes[0].status == ExecutionStatus.SUCCESS

        resp_denied = engine.execute_sync(
            make_exec_input(
                [u],
                original_query="Summarize into bullets",
                prior_grounded_context="Secret admin memo",
                prior_grounded_authorized=False,
            )
        )
        assert resp_denied.requirement_outcomes[0].status in (ExecutionStatus.BLOCKED, ExecutionStatus.FAILED)
        assert "Secret admin memo" not in resp_denied.answer

    def test_e48_result_collector_defense_in_depth_strips_unauthorized_evidence(self):
        auth = make_auth(user_id="202301001", authorized_folders=("academics",))
        u = make_unit("r1", "Check policy", selected_folders=("academics",))
        exec_input = make_exec_input([u], auth=auth)
        contract = ExecutionContractBuilder().build(exec_input)

        bad_folder_ev = EvidenceRecord(
            evidence_id="ev_bad_folder",
            requirement_id="r1",
            content="Confidential salary sheet",
            source_type="kb_document",
            provenance=EvidenceProvenance(source_type="kb_document", document_id="doc_secret", title="Admin Secret", folder="admin_confidential"),
            authorized_at_runtime=True,
        )
        unauth_ev = EvidenceRecord(
            evidence_id="ev_unauth",
            requirement_id="r1",
            content="Student 202399999 CGPA is 9.8",
            source_type="structured_record",
            provenance=EvidenceProvenance(source_type="structured_record", document_id="doc_other", title="Other Student"),
            authorized_at_runtime=False,
        )
        good_ev = EvidenceRecord(
            evidence_id="ev_good",
            requirement_id="r1",
            content="Attendance minimum is 80%.",
            source_type="kb_document",
            provenance=EvidenceProvenance(source_type="kb_document", document_id="doc_ok", title="Academic Policy", folder="academics"),
            authorized_at_runtime=True,
        )
        raw_results = {
            "r1": ExecutionResult(
                requirement_id="r1",
                parent_question_id="r1",
                route=ExecutionRoute.PUBLIC_RAG,
                status=ExecutionStatus.SUCCESS,
                evidence_records=[bad_folder_ev, unauth_ev, good_ev],
            )
        }
        collected = ResultCollector().collect(contract, raw_results)
        assert len(collected) == 1
        kept_ids = [e.evidence_id for e in collected[0].evidence_records]
        assert kept_ids == ["ev_good"]
