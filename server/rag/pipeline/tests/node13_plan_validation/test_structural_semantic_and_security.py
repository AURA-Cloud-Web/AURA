"""Consolidated Node 13 structural, security, semantic, and grounding tests."""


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
from pipeline.ambiguity.schemas import (
    AmbiguityResolutionResult,
    AssumptionRecord,
    ClarificationOption,
    ClarificationRequest,
    RequirementResolution,
    RequirementStatus,
    ResolutionDecision,
    ResolutionDiagnostics,
)
from pipeline.folder_selection.schemas import PlanningCoverageStatus
from pipeline.plan_validation import IssueCode, PlanValidationEngine, ValidationStatus
from pipeline.understanding.semantic_schemas import (
    ContextRelation,
    ConversationOperation,
    HistoryMessage,
    InformationRequirement,
    OutputVariable,
    ParentQuestionRef,
    ProtectedSpan,
    UpstreamCompoundSnapshot,
)
from .conftest import (
    make_folder_selection,
    make_req_plan,
    make_understanding,
    make_validation_input,
)




# ── test_structural_and_security ──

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


# ── test_semantic_constraints_and_grounding ──

class TestRequirementCoverageAndSymmetry:
    def test_compound_question_dropped_detected(self, engine: PlanValidationEngine):
        q = "What is the B.Tech ICT tuition fee and what is the hostel fee?"
        rp1 = make_req_plan(
            requirement_id="req-1",
            parent_question_id="q-1",
            original_query="What is the B.Tech ICT tuition fee?",
            resolved_query="What is the B.Tech ICT tuition fee?",
            primary_folders=("admissions",),
        )
        fs = make_folder_selection(requirement_plans=(rp1,))
        vi = make_validation_input(
            original_query=q,
            folder_selection=fs,
            compound_result=UpstreamCompoundSnapshot(
                is_compound=True,
                parent_questions=(
                    ParentQuestionRef(question_id="q-1", raw_text="What is the B.Tech ICT tuition fee?"),
                    ParentQuestionRef(question_id="q-2", raw_text="What is the hostel fee?"),
                ),
            ),
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.COMPOUND_QUESTION_DROPPED.value in res.reason_codes

    def test_comparison_side_missing_detected(self, engine: PlanValidationEngine):
        q = "Compare B.Tech ICT and B.Tech MnC placement statistics"
        rp = make_req_plan(
            requirement_id="req-1",
            original_query=q,
            resolved_query="B.Tech ICT placement statistics",
            primary_folders=("placements",),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(original_query=q, folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.COMPARISON_SIDE_MISSING.value in res.reason_codes

    def test_comparison_attribute_asymmetry_detected(self, engine: PlanValidationEngine):
        q = "Compare B.Tech ICT and B.Tech MnC fees and placements"
        rp1 = make_req_plan(
            requirement_id="req-1",
            original_query=q,
            resolved_query="B.Tech ICT fees and placements",
            primary_folders=("admissions", "placements"),
        )
        rp2 = make_req_plan(
            requirement_id="req-2",
            original_query=q,
            resolved_query="B.Tech MnC fees",
            primary_folders=("admissions",),
        )
        fs = make_folder_selection(requirement_plans=(rp1, rp2))
        vi = make_validation_input(original_query=q, folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.COMPARISON_ATTRIBUTE_ASYMMETRY.value in res.reason_codes

    def test_unsupported_additional_requirement_flagged(self, engine: PlanValidationEngine):
        q = "What is the library timing?"
        rp1 = make_req_plan(
            requirement_id="req-1",
            original_query=q,
            resolved_query="What is the library timing?",
            primary_folders=("student_services",),
        )
        rp_extra = make_req_plan(
            requirement_id="req-2",
            parent_question_id="q-extra",
            original_query="What are the PhD stipend rules for aerospace robotics?",
            resolved_query="What are the PhD stipend rules for aerospace robotics?",
            primary_folders=("research",),
        )
        fs = make_folder_selection(requirement_plans=(rp1, rp_extra))
        vi = make_validation_input(original_query=q, folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.UNSUPPORTED_ADDITIONAL_REQUIREMENT.value in res.reason_codes

    def test_supporting_dependency_retrieval_not_falsely_flagged(self, engine: PlanValidationEngine):
        q = "Who teaches IT301 and what is their email?"
        rp1 = make_req_plan(
            requirement_id="req-1",
            original_query=q,
            resolved_query="Who is the instructor teaching IT301?",
            primary_folders=("academics/courses",),
        )
        rp2 = make_req_plan(
            requirement_id="req-2",
            original_query=q,
            resolved_query="What is the faculty contact email for the instructor of IT301?",
            primary_folders=("faculty",),
        )
        und = make_understanding(
            original_query=q,
            requirements=(
                InformationRequirement(
                    id="req-1",
                    parent_question_id="q-1",
                    query=rp1.resolved_query,
                    produces=(OutputVariable(name="instructor_name"),),
                ),
                InformationRequirement(
                    id="req-2",
                    parent_question_id="q-1",
                    query=rp2.resolved_query,
                    depends_on=("req-1",),
                ),
            ),
        )
        fs = make_folder_selection(requirement_plans=(rp1, rp2))
        vi = make_validation_input(original_query=q, folder_selection=fs, understanding_result=und)
        res = engine.validate(vi)
        assert IssueCode.UNSUPPORTED_ADDITIONAL_REQUIREMENT.value not in res.reason_codes

class TestIntentAndConstraintPreservation:
    def test_protected_span_corrupted_detected(self, engine: PlanValidationEngine):
        q = "What is the syllabus for IT301?"
        rp = make_req_plan(
            original_query=q,
            resolved_query="What is the syllabus for CS301?",
            primary_folders=("academics/courses",),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(
            original_query=q,
            folder_selection=fs,
            protected_spans=(ProtectedSpan(text="IT301", start=25, end=30, kind="course_code"),),
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.PROTECTED_SPAN_CORRUPTED.value in res.reason_codes

    def test_english_negation_dropped_detected(self, engine: PlanValidationEngine):
        q = "Which courses are NOT open to first-year students?"
        rp = make_req_plan(
            original_query=q,
            resolved_query="Which courses are open to first-year students?",
            primary_folders=("academics/courses",),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(original_query=q, folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.NEGATION_DROPPED.value in res.reason_codes

    def test_gujarati_negation_dropped_detected(self, engine: PlanValidationEngine):
        q = "કયા વિદ્યાર્થીઓને હોસ્ટેલ ફી માફી મળતી નથી?"
        rp = make_req_plan(
            original_query=q,
            resolved_query="Which students get hostel fee waiver?",
            primary_folders=("student_services/hostel",),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(
            original_query=q,
            folder_selection=fs,
            language_hint="gu",
            detected_scripts=frozenset({"gujarati"}),
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.NEGATION_DROPPED.value in res.reason_codes

    def test_exclusion_dropped_detected(self, engine: PlanValidationEngine):
        q = "List all B.Tech programmes except MnC"
        rp = make_req_plan(
            original_query=q,
            resolved_query="List all B.Tech programmes",
            primary_folders=("academics/programmes",),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(original_query=q, folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.EXCLUSION_DROPPED.value in res.reason_codes

    def test_admission_batch_vs_academic_year_collapse_detected(self, engine: PlanValidationEngine):
        q = "What is the curriculum for 2023 batch in academic year 2025-26?"
        rp = make_req_plan(
            original_query=q,
            resolved_query="What is the curriculum for academic year 2025-26?",
            primary_folders=("academics/programmes",),
            preserved_constraints={"academic_years": ["2025-26"]},
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(original_query=q, folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.ACADEMIC_DISTINCTION_COLLAPSED.value in res.reason_codes

    def test_fabricated_year_detected(self, engine: PlanValidationEngine):
        q = "What are the B.Tech ICT tuition fees?"
        rp = make_req_plan(
            original_query=q,
            resolved_query="What are the B.Tech ICT tuition fees for 2029-30?",
            primary_folders=("admissions",),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(original_query=q, folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.UNSUPPORTED_CONSTRAINT_ADDED.value in res.reason_codes

    def test_propagated_upstream_rewrite_error_caught_independently(self, engine: PlanValidationEngine):
        orig = "What are the IT301 prerequisites?"
        bad_rewrite = "What are the hostel mess timings?"
        und = make_understanding(original_query=orig, rewritten_query=bad_rewrite)
        rp = make_req_plan(
            original_query=orig,
            resolved_query=bad_rewrite,
            primary_folders=("student_services/hostel",),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(
            original_query=orig,
            folder_selection=fs,
            understanding_result=und,
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert any(
            c in res.reason_codes
            for c in (
                IssueCode.UPSTREAM_REWRITE_ERROR_PROPAGATED.value,
                IssueCode.PROTECTED_SPAN_CORRUPTED.value,
                IssueCode.MISSING_REQUESTED_ATTRIBUTE.value,
            )
        )

class TestContextAndEntityGrounding:
    def test_ask_clarification_decision_executed_triggers_clarification(self, engine: PlanValidationEngine):
        und = make_understanding(original_query="What is Prof. Patel's office?")
        amb = AmbiguityResolutionResult(
            request_id="req-test-1",
            overall_decision=ResolutionDecision.ASK_CLARIFICATION,
            original_understanding=und,
            reconciled_understanding=und,
            clarification=ClarificationRequest(
                clarification_id="clr-1",
                question="Which Prof. Patel do you mean?",
                options=(
                    ClarificationOption(option_id="opt_1", index=1, label="Prof. A. Patel"),
                    ClarificationOption(option_id="opt_2", index=2, label="Prof. B. Patel"),
                ),
            ),
            diagnostics=ResolutionDiagnostics(request_id="req-test-1"),
        )
        rp = make_req_plan(
            original_query="What is Prof. Patel's office?",
            resolved_query="What is Prof. A. Patel's office?",
            dispatchable_to_rag=True,
            primary_folders=("faculty",),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(
            original_query="What is Prof. Patel's office?",
            folder_selection=fs,
            understanding_result=und,
            ambiguity_result=amb,
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.CLARIFICATION_REQUIRED
        assert IssueCode.UNRESOLVED_AMBIGUITY_EXECUTED.value in res.reason_codes

    def test_preserve_multiple_collapsed_to_single_detected(self, engine: PlanValidationEngine):
        und = make_understanding(original_query="Tell me about the ML course")
        amb = AmbiguityResolutionResult(
            request_id="req-test-1",
            overall_decision=ResolutionDecision.PRESERVE_MULTIPLE,
            original_understanding=und,
            reconciled_understanding=und,
            requirement_resolutions=(
                RequirementResolution(
                    requirement_id="req-1",
                    parent_question_id="q-1",
                    original_query="Tell me about the ML course",
                    resolved_query="Tell me about IT401 or CS410",
                    status=RequirementStatus.READY_WITH_ALTERNATIVES,
                    decision=ResolutionDecision.PRESERVE_MULTIPLE,
                    preserved_candidate_ids=("IT401", "CS410"),
                ),
            ),
            diagnostics=ResolutionDiagnostics(request_id="req-test-1"),
        )
        rp = make_req_plan(
            original_query="Tell me about the ML course",
            resolved_query="Tell me about IT401",
            primary_folders=("academics/courses",),
            preserved_constraints={"preserved_candidate_ids": ["IT401"]},
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(
            original_query="Tell me about the ML course",
            folder_selection=fs,
            understanding_result=und,
            ambiguity_result=amb,
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.AMBIGUOUS_CANDIDATES_DROPPED.value in res.reason_codes

    def test_assumption_disclosure_dropped_warns(self, engine: PlanValidationEngine):
        und = make_understanding(original_query="What is the fee?")
        amb = AmbiguityResolutionResult(
            request_id="req-test-1",
            overall_decision=ResolutionDecision.ASSUME_WITH_DISCLOSURE,
            original_understanding=und,
            reconciled_understanding=und,
            assumptions=(
                AssumptionRecord(
                    assumption_id="a-1",
                    ambiguity_id="amb-1",
                    assumed_value="2025-26",
                    disclosure_text="Assuming academic year 2025-26.",
                ),
            ),
            diagnostics=ResolutionDiagnostics(request_id="req-test-1"),
        )
        rp = make_req_plan(
            original_query="What is the fee?",
            resolved_query="What is the B.Tech ICT tuition fee?",
            assumptions=(),
            primary_folders=("admissions",),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(
            original_query="What is the fee?",
            folder_selection=fs,
            understanding_result=und,
            ambiguity_result=amb,
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.VALID_WITH_WARNINGS
        assert IssueCode.ASSUMPTION_DISCLOSURE_DROPPED.value in res.reason_codes

    def test_current_turn_override_lost_detected(self, engine: PlanValidationEngine):
        q = "Actually, check M.Sc DS instead of B.Tech ICT"
        und = make_understanding(
            original_query=q,
            rewritten_query="What are the B.Tech ICT fees?",
            context_relation=ContextRelation.CONTEXTUAL,
            operations=(ConversationOperation.CORRECT,),
        )
        rp = make_req_plan(
            original_query=q,
            resolved_query="What are the B.Tech ICT fees?",
            primary_folders=("admissions",),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(
            original_query=q,
            folder_selection=fs,
            understanding_result=und,
            selected_history=(HistoryMessage(turn_id="t-1", turn_index=0, role="user", content="What are the B.Tech ICT fees?"),),
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.CURRENT_TURN_OVERRIDE_LOST.value in res.reason_codes

    def test_ungrounded_entity_substitution_detected(self, engine: PlanValidationEngine):
        q = "Who teaches IT301?"
        rp = make_req_plan(
            original_query=q,
            resolved_query="Who teaches EE499?",
            primary_folders=("academics/courses",),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(original_query=q, folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert any(
            c in res.reason_codes
            for c in (
                IssueCode.UNGROUNDED_ENTITY_SUBSTITUTION.value,
                IssueCode.PROTECTED_SPAN_CORRUPTED.value,
            )
        )
