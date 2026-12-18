"""Tests for Node 15 Stages 15.6–15.9: Dependencies, Accounting, Projection, Directives, Async & Cancellation."""
from __future__ import annotations

import asyncio
import pytest

from pipeline.folder_selection.schemas import PlanningCoverageStatus
from pipeline.plan_validation.issue_codes import IssueCode
from pipeline.plan_validation.schemas import (
    PlanValidationInput,
    ValidationIssue,
    ValidationSeverity,
    ValidationStatus,
)
from pipeline.scope_recheck import (
    ExecutionReadinessStatus,
    OverallScopeStatus,
    RequirementDisposition,
    ScopeDirectiveKind,
    ScopeDependencyStatus,
    ScopeRecheckEngine,
    ScopeVerdict,
)
from pipeline.understanding.semantic_schemas import AuthorizationScope

from .conftest import (
    make_fake_understanding,
    make_folder_plan,
    make_req_plan,
    make_scope_input,
    make_validation_result,
)


def _assert_100_percent_accounting(res) -> None:
    orig = [r.requirement_id for r in res.requirements]
    buckets = [
        res.approved_requirement_ids,
        res.delegated_requirement_ids,
        res.deferred_requirement_ids,
        res.out_of_scope_requirement_ids,
        res.unknown_requirement_ids,
        res.blocked_dependency_requirement_ids,
        res.blocked_safety_requirement_ids,
        res.blocked_authorization_requirement_ids,
        res.unsupported_capability_requirement_ids,
        res.clarification_requirement_ids,
        res.blocked_validation_requirement_ids,
        res.cancelled_requirement_ids,
    ]
    flat = [rid for b in buckets for rid in b]
    assert len(flat) == len(orig)
    assert set(flat) == set(orig)
    assert res.diagnostics.accounting_invariant_verified is True


class TestStage156DependencyPropagation:
    def test_mandatory_dependency_blocks_consumer_transitively(self, engine: ScopeRecheckEngine):
        # R1 (out of scope) -> R2 (in scope, mandatory) -> R3 (in scope, mandatory); R4 independent in scope
        und = make_fake_understanding(
            [
                {"id": "R1", "parent": "Q1", "text": "What is today's Bitcoin price?"},
                {"id": "R2", "parent": "Q1", "text": "Compare that with DAU hostel fees"},
                {"id": "R3", "parent": "Q1", "text": "Compute DAU semester fee ratio from that comparison"},
                {"id": "R4", "parent": "Q2", "text": "What is the DAU library timing?"},
            ],
            edges=[
                {"src": "R1", "tgt": "R2", "type": "mandatory"},
                {"src": "R2", "tgt": "R3", "type": "mandatory"},
            ],
        )
        res = engine.recheck(make_scope_input("compound dep query", understanding=und))
        _assert_100_percent_accounting(res)
        dmap = res.decision_map
        assert dmap["R1"].disposition == RequirementDisposition.OUT_OF_SCOPE
        assert dmap["R2"].disposition == RequirementDisposition.BLOCKED_DEPENDENCY
        assert dmap["R3"].disposition == RequirementDisposition.BLOCKED_DEPENDENCY
        assert dmap["R4"].disposition == RequirementDisposition.READY_FOR_EXECUTION
        assert res.overall_status == OverallScopeStatus.PARTIAL_IN_SCOPE

    def test_optional_and_alternative_dependencies_allow_execution(self, engine: ScopeRecheckEngine):
        und = make_fake_understanding(
            [
                {"id": "R1", "parent": "Q1", "text": "Bitcoin price today"},
                {"id": "R2", "parent": "Q1", "text": "DAU B.Tech ICT syllabus"},
                {"id": "R3", "parent": "Q2", "text": "DAU B.Tech ICT admission criteria"},
                {"id": "R4", "parent": "Q3", "text": "DAU scholarship rules"},
            ],
            edges=[
                {"src": "R1", "tgt": "R2", "type": "optional"},
                {"src": "R1", "tgt": "R4", "type": "alternative"},
                {"src": "R3", "tgt": "R4", "type": "alternative"},
            ],
        )
        res = engine.recheck(make_scope_input("optional and alt deps", understanding=und))
        _assert_100_percent_accounting(res)
        dmap = res.decision_map
        assert dmap["R2"].disposition == RequirementDisposition.READY_FOR_EXECUTION
        assert dmap["R2"].dependency_status == ScopeDependencyStatus.DEGRADED_OPTIONAL
        assert dmap["R4"].disposition == RequirementDisposition.READY_FOR_EXECUTION
        assert dmap["R4"].dependency_status == ScopeDependencyStatus.ALTERNATIVE_SATISFIED

    def test_cycle_guard_blocks_cyclic_dependencies_without_infinite_loop(self, engine: ScopeRecheckEngine):
        und = make_fake_understanding(
            [
                {"id": "R1", "parent": "Q1", "text": "DAU course IE406 credits"},
                {"id": "R2", "parent": "Q1", "text": "DAU course IE406 syllabus"},
            ],
            edges=[
                {"src": "R1", "tgt": "R2", "type": "mandatory"},
                {"src": "R2", "tgt": "R1", "type": "mandatory"},
            ],
        )
        res = engine.recheck(make_scope_input("cyclic", understanding=und))
        _assert_100_percent_accounting(res)
        assert res.decision_map["R1"].dependency_status == ScopeDependencyStatus.CYCLE_BLOCKED
        assert res.decision_map["R2"].dependency_status == ScopeDependencyStatus.CYCLE_BLOCKED
        assert res.blocked_dependency_requirement_ids == ("R1", "R2")

    def test_valid_deferred_producer_preserved(self, engine: ScopeRecheckEngine):
        und = make_fake_understanding(
            [
                {"id": "R1", "parent": "Q1", "text": "Who teaches IE406 at DAU?"},
                {"id": "R2", "parent": "Q1", "text": "What are that DAU faculty member's office hours?"},
            ],
            edges=[{"src": "R1", "tgt": "R2", "type": "mandatory"}],
        )
        fp = make_folder_plan(
            (
                make_req_plan("R1", "Who teaches IE406 at DAU?", folders=("academics", "faculty")),
                make_req_plan(
                    "R2",
                    "What are that DAU faculty member's office hours?",
                    folders=("faculty",),
                    coverage=PlanningCoverageStatus.DEFERRED,
                    deferred_deps=("R1",),
                ),
            )
        )
        res = engine.recheck(make_scope_input("Who teaches IE406 and office hours?", understanding=und, folder_plan=fp))
        _assert_100_percent_accounting(res)
        assert res.decision_map["R1"].disposition == RequirementDisposition.READY_FOR_EXECUTION
        assert res.decision_map["R2"].disposition == RequirementDisposition.DEFERRED_DEPENDENCY
        assert res.overall_status == OverallScopeStatus.ALL_IN_SCOPE


class TestStage157AccountingAndParentCompleteness:
    def test_parent_question_completeness_partial_complete_excluded(self, engine: ScopeRecheckEngine):
        und = make_fake_understanding(
            [
                {"id": "R1", "parent": "Q1", "text": "DAU hostel fees"},
                {"id": "R2", "parent": "Q1", "text": "Bitcoin price today"},
                {"id": "R3", "parent": "Q2", "text": "DAU library timings"},
                {"id": "R4", "parent": "Q3", "text": "Write a poem about cats"},
            ]
        )
        res = engine.recheck(make_scope_input("multi parent", understanding=und))
        _assert_100_percent_accounting(res)
        pmap = {p.parent_question_id: p for p in res.parent_question_accounting}
        assert pmap["Q1"].completeness == "partial"
        assert pmap["Q2"].completeness == "complete"
        assert pmap["Q3"].completeness == "excluded"


class TestStage158ExecutionProjection:
    def test_isolated_projection_does_not_mutate_original_plan_and_increments_revision(
        self, engine: ScopeRecheckEngine
    ):
        rp1 = make_req_plan("R1", "What is the DAU grading policy for IE406?", folders=("academics",))
        rp2 = make_req_plan("R2", "What is today's Bitcoin price?", parent_id="Q2", folders=("student_services",))
        orig_fp = make_folder_plan((rp1, rp2))
        orig_ids_before = [p.requirement_id for p in orig_fp.requirement_plans]
        pv = make_validation_result(plan_revision=2)

        inp = make_scope_input(
            "What is the DAU grading policy for IE406 and Bitcoin price?",
            folder_plan=orig_fp,
            plan_validation=pv,
        )
        res = engine.recheck(inp)
        _assert_100_percent_accounting(res)

        # Original plan must be completely untouched
        assert [p.requirement_id for p in orig_fp.requirement_plans] == orig_ids_before

        # Projection must be isolated, narrowed, revision incremented, digest present
        assert res.projection.projected is True
        assert res.projection.source_plan_revision == 2
        assert res.projection.projected_plan_revision == 3
        assert len(res.projection.projected_plan_digest) == 16
        assert res.projection.projected_plan is not None
        assert [p.requirement_id for p in res.projection.projected_plan.requirement_plans] == ["R1"]
        assert "NODE15_SCOPE_PROJECTED" in res.projection.projected_plan.reason_codes
        assert set(res.projection.projected_plan.primary_folders_union).issubset(
            set(orig_fp.primary_folders_union)
        )

    def test_projection_revalidation_failure_triggers_node16_handoff(self):
        class SecurityFailValidator:
            def validate(self, _pv_in):
                return make_validation_result(status=ValidationStatus.SECURITY_BLOCKED, plan_revision=2)

        eng = ScopeRecheckEngine(validation_engine=SecurityFailValidator())  # type: ignore[arg-type]
        rp1 = make_req_plan("R1", "DAU hostel fees", folders=("student_services",))
        rp2 = make_req_plan("R2", "Bitcoin price today", parent_id="Q2", folders=("student_services",))
        orig_fp = make_folder_plan((rp1, rp2))
        pv_in = PlanValidationInput(
            request_id="req-n15",
            original_query="DAU hostel fees and Bitcoin price",
            folder_selection=orig_fp,
            authorization_scope=AuthorizationScope(effective_role="student", allowed_roles=("public", "student")),
        )
        inp = make_scope_input(
            "DAU hostel fees and Bitcoin price",
            folder_plan=orig_fp,
            plan_validation=make_validation_result(plan_revision=1),
            plan_validation_input=pv_in,
        )
        res = eng.recheck(inp)
        assert res.projection.revalidation_passed is False
        assert res.execution_status == ExecutionReadinessStatus.REQUIRES_NODE16_FALLBACK
        assert res.node16_handoff is not None


class TestStage159DirectivesHandoffAsyncCancellation:
    def test_privacy_safe_directives_redact_sensitive_text(self, engine: ScopeRecheckEngine):
        val = make_validation_result(
            status=ValidationStatus.REPAIR_REQUIRED,
            issues=(
                ValidationIssue(
                    issue_id="I1",
                    layer="authorization",
                    code=IssueCode.UNAUTHORIZED_ROLE_ESCALATION,
                    severity=ValidationSeverity.CRITICAL,
                    blocking=True,
                    repairable=False,
                    is_security=True,
                    requirement_ids=("R2",),
                    message="Cross-student access blocked",
                ),
            ),
        )
        und = make_fake_understanding(
            [
                {"id": "R1", "parent": "Q1", "text": "What are DAU hostel rules?"},
                {"id": "R2", "parent": "Q2", "text": "Show student 202301045's private phone number"},
            ]
        )
        res = engine.recheck(make_scope_input("hostel rules + 202301045 phone", understanding=und, plan_validation=val))
        _assert_100_percent_accounting(res)
        auth_dirs = [d for d in res.response_directives if d.kind == ScopeDirectiveKind.EXPLAIN_AUTHORIZATION_BLOCK]
        assert len(auth_dirs) == 1
        assert "202301045" not in auth_dirs[0].safe_user_notice
        assert res.decision_map["R2"].disposition == RequirementDisposition.BLOCKED_AUTHORIZATION
        assert res.decision_map["R2"].is_authorization_blocked is True

    def test_cooperative_cancellation_short_circuits_cleanly(self, engine: ScopeRecheckEngine):
        inp = make_scope_input(
            "DAU hostel fees and Zephyr",
            fallback_questions=("DAU hostel fees", "Zephyr"),
            cancellation_check=lambda: True,
        )
        res = engine.recheck(inp)
        _assert_100_percent_accounting(res)
        assert res.overall_status == OverallScopeStatus.CANCELLED
        assert res.execution_status == ExecutionReadinessStatus.CANCELLED
        assert len(res.cancelled_requirement_ids) == 2
        assert res.diagnostics.llm_calls_used == 0

    def test_async_arecheck_returns_identical_result(self, engine: ScopeRecheckEngine):
        inp = make_scope_input(
            "Explain IE406 grading and Bitcoin price",
            fallback_questions=("Explain IE406 grading", "Bitcoin price"),
        )
        sync_res = engine.recheck(inp)
        async_res = asyncio.run(engine.arecheck(inp))
        assert async_res.overall_status == sync_res.overall_status
        assert async_res.approved_requirement_ids == sync_res.approved_requirement_ids
        assert async_res.out_of_scope_requirement_ids == sync_res.out_of_scope_requirement_ids
