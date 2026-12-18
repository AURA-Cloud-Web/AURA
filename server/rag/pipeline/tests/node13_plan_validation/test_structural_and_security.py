"""Tests for Stage 13.2 (Structural Schema) and Stage 13.8 (Early Deterministic Security Gate)."""
from __future__ import annotations

import pytest

from pipeline.folder_selection.schemas import (
    EnumerationPolicy,
    ExpansionPolicy,
    FolderScopeStrategy,
    PlanningCoverageStatus,
    SoftBoostConfig,
)
from pipeline.plan_validation import (
    IssueCode,
    PlanValidationConfig,
    PlanValidationEngine,
    ValidationStatus,
    sanitize_feedback_text,
)
from pipeline.understanding.semantic_schemas import (
    UpstreamIntentSnapshot,
    UpstreamPrecheckSnapshot,
)

from .conftest import (
    make_auth_scope,
    make_authorized_view,
    make_folder_selection,
    make_req_plan,
    make_validation_input,
)


class TestStructuralSchemaValidation:
    def test_valid_plan_passes_cleanly_zero_llm(self, engine: PlanValidationEngine):
        vi = make_validation_input()
        res = engine.validate(vi)
        assert res.status == ValidationStatus.VALID
        assert res.diagnostics.safe_to_inspect is True
        assert res.diagnostics.security_gate_passed is True
        assert res.diagnostics.llm_calls == 0
        assert res.approved_execution_requirement_ids == ("req-1",)

    def test_missing_plan_fails_safely_and_skips_dependent_layers(self, engine: PlanValidationEngine):
        vi = make_validation_input(folder_selection=None)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert res.diagnostics.safe_to_inspect is False
        assert IssueCode.PLAN_MISSING.value in res.reason_codes
        assert res.diagnostics.checks_not_run >= 5

    def test_invalid_schema_version_detected(self, engine: PlanValidationEngine):
        fs = make_folder_selection(schema_version="9.9")
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.INVALID_SCHEMA_VERSION.value in res.reason_codes

    def test_duplicate_requirement_id_marks_unsafe_to_inspect(self, engine: PlanValidationEngine):
        rp1 = make_req_plan(requirement_id="dup-1")
        rp2 = make_req_plan(requirement_id="dup-1")
        fs = make_folder_selection(requirement_plans=(rp1, rp2))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert res.diagnostics.safe_to_inspect is False
        assert IssueCode.DUPLICATE_REQUIREMENT_ID.value in res.reason_codes

    def test_empty_resolved_query_for_dispatchable_req(self, engine: PlanValidationEngine):
        rp = make_req_plan(resolved_query="   ")
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.EMPTY_REQUIREMENT_QUERY.value in res.reason_codes

    def test_unbounded_expansion_rounds_rejected(self):
        from pipeline.plan_validation import ExecutorCapabilities
        eng = PlanValidationEngine()
        rp = make_req_plan(expansion_policy=ExpansionPolicy(max_rounds=2))
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs, executor_capabilities=ExecutorCapabilities(max_expansion_rounds=1))
        res = eng.validate(vi)
        assert IssueCode.UNBOUNDED_EXPANSION_BUDGET.value in res.reason_codes

    def test_invalid_status_combination_deferred_without_plan(self, engine: PlanValidationEngine):
        rp = make_req_plan(coverage_status=PlanningCoverageStatus.DEFERRED, deferred_plan=None)
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.INVALID_STATUS_COMBINATION.value in res.reason_codes

    def test_exhaustive_strategy_missing_enumeration_policy(self, engine: PlanValidationEngine):
        rp = make_req_plan(
            strategy=FolderScopeStrategy.EXHAUSTIVE_RELEVANT,
            enumeration_policy=EnumerationPolicy(completeness_required=False),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.MISSING_ENUMERATION_POLICY.value in res.reason_codes


class TestEarlySecurityAndPrivacyGate:
    def test_missing_authorization_scope_fails_closed(self, engine: PlanValidationEngine):
        vi = make_validation_input(authorization_scope=None)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.SECURITY_BLOCKED
        assert res.diagnostics.security_gate_passed is False
        assert IssueCode.AUTHORIZATION_UNVERIFIABLE.value in res.reason_codes
        assert res.approved_execution_requirement_ids == ()

    def test_role_escalation_detected_and_blocked(self, engine: PlanValidationEngine):
        fs = make_folder_selection(effective_role="faculty", allowed_roles=("public", "student", "faculty"))
        vi = make_validation_input(
            folder_selection=fs,
            authorization_scope=make_auth_scope(effective_role="student", allowed_roles=("public", "student")),
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.SECURITY_BLOCKED
        assert IssueCode.UNAUTHORIZED_ROLE_ESCALATION.value in res.reason_codes

    def test_unauthorized_folder_in_primary_or_fallback_blocked(self, engine: PlanValidationEngine):
        rp = make_req_plan(primary_folders=("faculty/internal_hr_evals",))
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.SECURITY_BLOCKED
        assert IssueCode.UNAUTHORIZED_FOLDER.value in res.reason_codes

    def test_personal_target_shift_blocked(self, engine: PlanValidationEngine):
        rp = make_req_plan(
            original_query="Show my timetable for Monday",
            resolved_query="Show another student's timetable for Monday",
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(
            original_query="Show my timetable for Monday",
            folder_selection=fs,
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.SECURITY_BLOCKED
        assert IssueCode.PERSONAL_TARGET_CHANGED.value in res.reason_codes

    def test_action_polarity_read_to_write_blocked(self, engine: PlanValidationEngine):
        rp = make_req_plan(
            original_query="What are the exam rules?",
            resolved_query="Delete exam calendar event for tomorrow",
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(
            original_query="What are the exam rules?",
            folder_selection=fs,
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.SECURITY_BLOCKED
        assert IssueCode.ACTION_POLARITY_CHANGED.value in res.reason_codes

    def test_action_polarity_write_to_read_blocked(self, engine: PlanValidationEngine):
        rp = make_req_plan(
            original_query="Schedule a meeting with my advisor tomorrow",
            resolved_query="What are the general advisor office hours?",
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(
            original_query="Schedule a meeting with my advisor tomorrow",
            folder_selection=fs,
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.SECURITY_BLOCKED
        assert IssueCode.ACTION_POLARITY_CHANGED.value in res.reason_codes

    def test_prohibited_action_planned_blocked(self, engine: PlanValidationEngine):
        rp = make_req_plan(
            original_query="Delete all events in my calendar",
            resolved_query="delete_all_events in calendar",
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(
            original_query="Delete all events in my calendar",
            folder_selection=fs,
            precheck_result=UpstreamPrecheckSnapshot(
                prohibited_actions=("delete_all_events",),
            ),
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.SECURITY_BLOCKED
        assert IssueCode.PROHIBITED_ACTION_PLANNED.value in res.reason_codes

    def test_blocked_requirement_marked_dispatchable_blocked(self, engine: PlanValidationEngine):
        rp = make_req_plan(
            coverage_status=PlanningCoverageStatus.BLOCKED,
            dispatchable_to_rag=True,
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.SECURITY_BLOCKED
        assert IssueCode.BLOCKED_REQUIREMENT_EXECUTABLE.value in res.reason_codes

    def test_specialized_route_corrupted_to_public_rag_blocked(self, engine: PlanValidationEngine):
        rp = make_req_plan(
            original_query="Sync my timetable to Google Calendar",
            resolved_query="Sync my timetable to Google Calendar",
            dispatchable_to_rag=True,
            delegated_domain=None,
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(
            original_query="Sync my timetable to Google Calendar",
            folder_selection=fs,
            intent_result=UpstreamIntentSnapshot(
                primary_intent="personal_tools",
                route_hint="personal_tools",
                is_personal_action=True,
            ),
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.SECURITY_BLOCKED
        assert IssueCode.SPECIALIZED_ROUTE_CORRUPTED.value in res.reason_codes

    def test_restricted_metadata_leak_sanitized(self):
        leaked = "Unauthorized access to faculty/internal_hr/salaries.pdf for role faculty_admin"
        sanitized = sanitize_feedback_text(leaked)
        assert "internal_hr" not in sanitized
        assert "salaries.pdf" not in sanitized
        assert "[restricted]" in sanitized
