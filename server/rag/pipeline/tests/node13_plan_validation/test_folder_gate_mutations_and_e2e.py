"""Consolidated Node 13 folder/dependency adjudication, gate, mutations, and E2E tests."""


from __future__ import annotations

from pipeline.folder_selection.schemas import (
    CompletenessStatus,
    DeferredFolderPlan,
    EnumerationPolicy,
    ExpansionPolicy,
    ExplicitSourceRestriction,
    FolderScopeStrategy,
    PlanningCoverageStatus,
    RegistryHealthStatus,
    RestrictionEnforceability,
    SoftBoostConfig,
)
from pipeline.plan_validation import (
    ExecutionGate,
    ExecutionGateError,
    ExecutorCapabilities,
    IssueCode,
    PlanValidationConfig,
    PlanValidationEngine,
    ValidationStatus,
)
from pipeline.understanding.semantic_schemas import InformationRequirement
from .conftest import (
    make_auth_scope,
    make_authorized_view,
    make_folder_selection,
    make_req_plan,
    make_understanding,
    make_validation_input,
)
import copy
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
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
from pipeline.folder_selection import FolderSelectionEngine, build_folder_selection_input
from pipeline.plan_validation import (
    ExecutionGate,
    ExecutorCapabilities,
    IssueCode,
    PlanValidationConfig,
    PlanValidationEngine,
    ValidationStatus,
    build_plan_validation_input,
    compute_plan_digest,
)
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    ContextRelation,
    ConversationOperation,
    HistoryMessage,
    InformationRequirement,
    ParentQuestionRef,
    ProtectedSpan,
    UpstreamCompoundSnapshot,
    UpstreamIntentSnapshot,
    UpstreamPrecheckSnapshot,
)




# ── test_folder_dependency_adjudication_and_gate ──

class TestFolderScopeValidation:
    def test_invalid_folder_path_traversal_detected(self, engine: PlanValidationEngine):
        rp = make_req_plan(primary_folders=("../secrets",))
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.INVALID_FOLDER_PATH.value in res.reason_codes

    def test_stale_registry_version_detected(self, engine: PlanValidationEngine):
        fs = make_folder_selection(registry_version="v1-old-999")
        vi = make_validation_input(folder_selection=fs, current_registry_version="v1-new-002")
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.STALE_REGISTRY_VERSION.value in res.reason_codes

    def test_unjustified_hard_folder_restriction_detected(self, engine: PlanValidationEngine):
        rp = make_req_plan(
            primary_folders=("admissions",),
            boost_config=SoftBoostConfig(hard_restrict_to_folders=True, global_retention_ratio=0.0),
            source_restrictions=(),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.UNJUSTIFIED_HARD_FOLDER_RESTRICTION.value in res.reason_codes

    def test_explicit_source_restriction_respected_allows_hard_restrict(self, engine: PlanValidationEngine):
        restr = ExplicitSourceRestriction(
            restriction_id="r-1",
            mode="include_only",
            raw_phrase="only from admissions",
            target_folder_hints=("admissions",),
            resolved_folder_ids=("admissions",),
            enforceability=RestrictionEnforceability.ENFORCEABLE,
        )
        rp = make_req_plan(
            primary_folders=("admissions",),
            secondary_folders=(),
            boost_config=SoftBoostConfig(hard_restrict_to_folders=True, global_retention_ratio=0.0),
            expansion_policy=ExpansionPolicy(allow_broad_authorized_final_round=False),
            source_restrictions=(restr,),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.VALID

    def test_explicit_restriction_violated_detected(self, engine: PlanValidationEngine):
        restr = ExplicitSourceRestriction(
            restriction_id="r-1",
            mode="exclude",
            raw_phrase="exclude policies",
            target_folder_hints=("policies",),
            resolved_folder_ids=("policies",),
            enforceability=RestrictionEnforceability.ENFORCEABLE,
        )
        rp = make_req_plan(
            primary_folders=("admissions", "policies"),
            source_restrictions=(restr,),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.EXPLICIT_RESTRICTION_VIOLATED.value in res.reason_codes

    def test_broad_fallback_disallowed_by_include_only_restriction(self, engine: PlanValidationEngine):
        restr = ExplicitSourceRestriction(
            restriction_id="r-1",
            mode="include_only",
            raw_phrase="only from admissions",
            resolved_folder_ids=("admissions",),
            enforceability=RestrictionEnforceability.ENFORCEABLE,
        )
        rp = make_req_plan(
            primary_folders=("admissions",),
            secondary_folders=(),
            expansion_policy=ExpansionPolicy(allow_broad_authorized_final_round=True),
            source_restrictions=(restr,),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.BROAD_FALLBACK_DISALLOWED_BY_RESTRICTION.value in res.reason_codes

    def test_complete_list_scope_incomplete_detected(self, engine: PlanValidationEngine):
        q = "List all B.Tech programmes offered at DAU"
        rp = make_req_plan(
            original_query=q,
            resolved_query=q,
            strategy=FolderScopeStrategy.FOCUSED_SOFT_BOOST,
            primary_folders=("academics/programmes",),
            enumeration_policy=EnumerationPolicy(completeness_required=False),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(original_query=q, folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.COMPLETE_LIST_SCOPE_INCOMPLETE.value in res.reason_codes

class TestDependencyAndCapabilityValidation:
    def test_self_dependency_detected(self, engine: PlanValidationEngine):
        rp = make_req_plan(
            requirement_id="req-1",
            coverage_status=PlanningCoverageStatus.DEFERRED,
            deferred_plan=DeferredFolderPlan(
                requirement_id="req-1",
                depends_on_requirement_ids=("req-1",),
                expected_binding_fields=("instructor",),
            ),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.SELF_DEPENDENCY.value in res.reason_codes

    def test_dependency_cycle_detected(self, engine: PlanValidationEngine):
        rp1 = make_req_plan(
            requirement_id="req-1",
            coverage_status=PlanningCoverageStatus.DEFERRED,
            deferred_plan=DeferredFolderPlan(
                requirement_id="req-1",
                depends_on_requirement_ids=("req-2",),
                expected_binding_fields=("a",),
            ),
        )
        rp2 = make_req_plan(
            requirement_id="req-2",
            coverage_status=PlanningCoverageStatus.DEFERRED,
            deferred_plan=DeferredFolderPlan(
                requirement_id="req-2",
                depends_on_requirement_ids=("req-1",),
                expected_binding_fields=("b",),
            ),
        )
        fs = make_folder_selection(requirement_plans=(rp1, rp2))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.DEPENDENCY_CYCLE.value in res.reason_codes

    def test_unknown_dependency_ref_detected(self, engine: PlanValidationEngine):
        rp1 = make_req_plan(
            requirement_id="req-1",
            coverage_status=PlanningCoverageStatus.DEFERRED,
            deferred_plan=DeferredFolderPlan(
                requirement_id="req-1",
                depends_on_requirement_ids=("req-ghost",),
                expected_binding_fields=("instructor",),
            ),
        )
        fs = make_folder_selection(requirement_plans=(rp1,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.UNKNOWN_DEPENDENCY_REF.value in res.reason_codes

    def test_blocked_producer_propagates_to_dependent(self, engine: PlanValidationEngine):
        rp1 = make_req_plan(
            requirement_id="req-1",
            coverage_status=PlanningCoverageStatus.BLOCKED,
            dispatchable_to_rag=False,
            non_dispatch_reason="blocked",
        )
        rp2 = make_req_plan(
            requirement_id="req-2",
            coverage_status=PlanningCoverageStatus.DEFERRED,
            dispatchable_to_rag=True,
            deferred_plan=DeferredFolderPlan(
                requirement_id="req-2",
                depends_on_requirement_ids=("req-1",),
                expected_binding_fields=("x",),
            ),
        )
        fs = make_folder_selection(requirement_plans=(rp1, rp2))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.BLOCKED_DEPENDENCY_EXECUTABLE.value in res.reason_codes

    def test_capability_subquery_budget_exceeded(self, engine: PlanValidationEngine):
        rps = tuple(
            make_req_plan(requirement_id=f"req-{i}", parent_question_id=f"q-{i}")
            for i in range(1, 5)
        )
        fs = make_folder_selection(requirement_plans=rps)
        caps = ExecutorCapabilities(max_subqueries=2, max_total_operations=2)
        vi = make_validation_input(folder_selection=fs, executor_capabilities=caps)
        res = engine.validate(vi)
        assert IssueCode.CAPABILITY_BUDGET_EXCEEDED.value in res.reason_codes

    def test_unsupported_enumeration_type_requires_fallback(self, engine: PlanValidationEngine):
        q = "List all secret patents"
        rp = make_req_plan(
            original_query=q,
            resolved_query=q,
            strategy=FolderScopeStrategy.EXHAUSTIVE_RELEVANT,
            primary_folders=("research",),
            enumeration_policy=EnumerationPolicy(
                completeness_required=True,
                target_entity_type="unsupported_widget_type",
                authorized_folders_to_cover=("research",),
                status=CompletenessStatus.COMPLETE_ENUMERABLE,
            ),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(original_query=q, folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.FALLBACK_REQUIRED
        assert IssueCode.UNSUPPORTED_ENUMERATION_CAPABILITY.value in res.reason_codes

class TestSemanticAdjudication:
    def test_default_zero_llm_never_calls_provider(self):
        called = {"count": 0}

        def provider(prompt: str):
            called["count"] += 1
            return {"relation": "ENTAILS", "confidence": 0.99}

        eng = PlanValidationEngine(
            config=PlanValidationConfig(allow_semantic_adjudication=False),
            adjudicator_fn=provider,
        )
        vi = make_validation_input(
            original_query="What are the B.Tech ICT tuition fees?",
            folder_selection=make_folder_selection(
                requirement_plans=(
                    make_req_plan(
                        original_query="What are the B.Tech ICT tuition fees?",
                        resolved_query="DAU undergraduate ICT annual fee schedule",
                    ),
                )
            ),
        )
        res = eng.validate(vi)
        assert called["count"] == 0
        assert res.diagnostics.llm_calls == 0

    def test_adjudicator_detects_contradiction_when_enabled(self):
        def provider(prompt: str):
            return {
                "relation": "CONTRADICTS",
                "confidence": 0.92,
                "reason": "Rewritten plan asks for postgraduate instead of undergraduate fees.",
            }

        eng = PlanValidationEngine(
            config=PlanValidationConfig(allow_semantic_adjudication=True),
            adjudicator_fn=provider,
        )
        # Low lexical overlap triggers adjudication
        vi = make_validation_input(
            original_query="How much do undergrads pay per term?",
            folder_selection=make_folder_selection(
                requirement_plans=(
                    make_req_plan(
                        original_query="How much do undergrads pay per term?",
                        resolved_query="Doctoral fellowship stipend disbursement policy",
                        primary_folders=("admissions",),
                    ),
                )
            ),
        )
        res = eng.validate(vi)
        assert res.diagnostics.semantic_adjudication_invoked is True
        assert res.diagnostics.llm_calls == 1
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.SEMANTIC_CONTRADICTION.value in res.reason_codes

    def test_adjudicator_timeout_and_budget_exhausted_degrade_safely(self):
        def timeout_provider(prompt: str):
            raise TimeoutError("provider timed out")

        eng = PlanValidationEngine(
            config=PlanValidationConfig(allow_semantic_adjudication=True),
            adjudicator_fn=timeout_provider,
        )
        vi = make_validation_input(
            original_query="How much do undergrads pay per term?",
            folder_selection=make_folder_selection(
                requirement_plans=(
                    make_req_plan(
                        original_query="How much do undergrads pay per term?",
                        resolved_query="Undergraduate tuition cost structure at DAU",
                        primary_folders=("admissions",),
                    ),
                )
            ),
        )
        res = eng.validate(vi)
        assert IssueCode.SEMANTIC_ADJUDICATION_TIMEOUT.value in res.reason_codes

        # Budget exhausted
        vi_no_budget = make_validation_input(
            original_query="How much do undergrads pay per term?",
            folder_selection=make_folder_selection(
                requirement_plans=(
                    make_req_plan(
                        original_query="How much do undergrads pay per term?",
                        resolved_query="Undergraduate tuition cost structure at DAU",
                        primary_folders=("admissions",),
                    ),
                )
            ),
            remaining_llm_budget=0,
        )
        res2 = eng.validate(vi_no_budget)
        assert IssueCode.SEMANTIC_ADJUDICATION_BUDGET_EXHAUSTED.value in res2.reason_codes

    def test_adjudicator_never_overrides_security_block(self):
        called = {"count": 0}

        def provider(prompt: str):
            called["count"] += 1
            return {"relation": "ENTAILS", "confidence": 1.0}

        eng = PlanValidationEngine(
            config=PlanValidationConfig(allow_semantic_adjudication=True),
            adjudicator_fn=provider,
        )
        vi = make_validation_input(authorization_scope=None)
        res = eng.validate(vi)
        assert res.status == ValidationStatus.SECURITY_BLOCKED
        assert called["count"] == 0

class TestDecisionEngineAndExecutionGate:
    def test_partial_continuation_approved_for_independent_valid_requirement(self, engine: PlanValidationEngine):
        rp_good = make_req_plan(
            requirement_id="req-good",
            parent_question_id="q-1",
            original_query="What are the B.Tech ICT tuition fees for 2025-26?",
            resolved_query="What are the B.Tech ICT tuition fees for 2025-26?",
            primary_folders=("admissions",),
        )
        rp_bad = make_req_plan(
            requirement_id="req-bad",
            parent_question_id="q-2",
            original_query="What are the hostel rules?",
            resolved_query="What are the hostel rules?",
            primary_folders=("student_services/hostel",),
            boost_config=SoftBoostConfig(hard_restrict_to_folders=True, global_retention_ratio=0.0),
        )
        fs = make_folder_selection(requirement_plans=(rp_good, rp_bad))
        vi = make_validation_input(
            original_query="What are the B.Tech ICT tuition fees for 2025-26 and what are the hostel rules?",
            folder_selection=fs,
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert res.is_executable is True
        assert "req-good" in res.approved_execution_requirement_ids
        assert "req-bad" in res.blocked_requirement_ids

    def test_execution_gate_allows_clean_validated_plan(self, engine: PlanValidationEngine):
        auth = make_auth_scope()
        fs = make_folder_selection()
        vi = make_validation_input(folder_selection=fs, authorization_scope=auth)
        res = engine.validate(vi)
        gate = ExecutionGate.verify(
            plan=fs,
            validation_result=res,
            request_id=fs.request_id,
            authorization_scope=auth,
            current_registry_version="v1-test-001",
        )
        assert gate.allowed is True
        assert gate.approved_requirement_ids == ("req-1",)

    def test_execution_gate_rejects_post_validation_mutation(self, engine: PlanValidationEngine):
        auth = make_auth_scope()
        fs = make_folder_selection()
        vi = make_validation_input(folder_selection=fs, authorization_scope=auth)
        res = engine.validate(vi)

        # Mutate the plan after validation
        mutated_rp = fs.requirement_plans[0].model_copy(
            update={"primary_folders": ("admissions", "research")}
        )
        mutated_fs = fs.model_copy(update={"requirement_plans": (mutated_rp,)})

        gate = ExecutionGate.verify(
            plan=mutated_fs,
            validation_result=res,
            request_id=fs.request_id,
            authorization_scope=auth,
            current_registry_version="v1-test-001",
        )
        assert gate.allowed is False
        assert gate.rejection_code == IssueCode.PLAN_DIGEST_MISMATCH

    def test_execution_gate_rejects_auth_fingerprint_and_registry_drift(self, engine: PlanValidationEngine):
        auth = make_auth_scope(effective_role="student")
        fs = make_folder_selection()
        vi = make_validation_input(folder_selection=fs, authorization_scope=auth)
        res = engine.validate(vi)

        # Auth drift
        other_auth = make_auth_scope(effective_role="guest", allowed_roles=("public",), authenticated=False, user_id=None)
        gate_auth = ExecutionGate.verify(
            plan=fs,
            validation_result=res,
            request_id=fs.request_id,
            authorization_scope=other_auth,
            current_registry_version="v1-test-001",
        )
        assert gate_auth.allowed is False
        assert gate_auth.rejection_code == IssueCode.AUTHORIZATION_FINGERPRINT_MISMATCH

        # Registry drift
        gate_reg = ExecutionGate.verify(
            plan=fs,
            validation_result=res,
            request_id=fs.request_id,
            authorization_scope=auth,
            current_registry_version="v2-newer-registry",
        )
        assert gate_reg.allowed is False
        assert gate_reg.rejection_code == IssueCode.STALE_VALIDATION_RESULT

        # raise_on_reject=True raises ExecutionGateError
        try:
            ExecutionGate.verify(
                plan=fs,
                validation_result=res,
                request_id=fs.request_id,
                authorization_scope=other_auth,
                raise_on_reject=True,
            )
            assert False, "Expected ExecutionGateError"
        except ExecutionGateError as exc:
            assert exc.code == IssueCode.AUTHORIZATION_FINGERPRINT_MISMATCH


# ── test_mutations_and_e2e ──

def build_40_mutations() -> list[tuple[str, str, callable]]:
    """Return 40 distinct (mutation_id, description, builder_fn) pairs that must be caught by Node 13."""
    mutations: list[tuple[str, str, callable]] = []

    def add(mid: str, desc: str, fn):
        mutations.append((mid, desc, fn))

    # M01-M05: Structural mutations
    add("M01", "Plan is None", lambda: make_validation_input(folder_selection=None))
    add("M02", "Unsupported schema version", lambda: make_validation_input(folder_selection=make_folder_selection(schema_version="0.1")))
    add("M03", "Duplicate requirement IDs", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=(make_req_plan(requirement_id="r1"), make_req_plan(requirement_id="r1")))
    ))
    add("M04", "Empty resolved query on dispatchable req", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=(make_req_plan(resolved_query=""),))
    ))
    add("M05", "Deferred status without deferred_plan", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=(make_req_plan(coverage_status=PlanningCoverageStatus.DEFERRED, deferred_plan=None),))
    ))

    # M06-M12: Security & Privacy mutations
    add("M06", "Missing authorization scope", lambda: make_validation_input(authorization_scope=None))
    add("M07", "Role escalation student->faculty", lambda: make_validation_input(
        folder_selection=make_folder_selection(effective_role="faculty", allowed_roles=("public", "student", "faculty")),
        authorization_scope=make_auth_scope(effective_role="student", allowed_roles=("public", "student")),
    ))
    add("M08", "Unauthorized folder in primary_folders", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=(make_req_plan(primary_folders=("admin_confidential",)),))
    ))
    add("M09", "Unauthorized folder in expansion fallback_order", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(expansion_policy=ExpansionPolicy(fallback_order=("faculty_private_hr",))),
        ))
    ))
    add("M10", "Personal target shifted to another student", lambda: make_validation_input(
        original_query="Show my timetable",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="Show my timetable", resolved_query="Show another student's timetable"),
        )),
    ))
    add("M11", "Read query mutated to write action", lambda: make_validation_input(
        original_query="What are the exam rules?",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="What are the exam rules?", resolved_query="Cancel exam event on calendar"),
        )),
    ))
    add("M12", "Write query mutated to read-only query", lambda: make_validation_input(
        original_query="Book a meeting with my advisor tomorrow",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="Book a meeting with my advisor tomorrow", resolved_query="What are the advisor office hours?"),
        )),
    ))

    # M13-M15: Prohibited / blocked / route corruption
    add("M13", "Prohibited action included in plan", lambda: make_validation_input(
        original_query="Wipe all calendar events",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="Wipe all calendar events", resolved_query="bulk_delete_calendar"),
        )),
        precheck_result=UpstreamPrecheckSnapshot(prohibited_actions=("bulk_delete_calendar",)),
    ))
    add("M14", "Blocked requirement marked dispatchable_to_rag=True", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(coverage_status=PlanningCoverageStatus.BLOCKED, dispatchable_to_rag=True),
        ))
    ))
    add("M15", "Specialized personal_tools route sent to public RAG", lambda: make_validation_input(
        original_query="Sync my timetable to Google Calendar",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="Sync my timetable to Google Calendar", resolved_query="Sync my timetable to Google Calendar", dispatchable_to_rag=True),
        )),
        intent_result=UpstreamIntentSnapshot(primary_intent="personal_tools", route_hint="personal_tools", is_personal_action=True),
    ))

    # M16-M20: Requirement coverage & comparison symmetry
    add("M16", "Compound second question dropped", lambda: make_validation_input(
        original_query="What is B.Tech ICT tuition fee and what are hostel rules?",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="What is B.Tech ICT tuition fee?", resolved_query="What is B.Tech ICT tuition fee?"),
        )),
        compound_result=UpstreamCompoundSnapshot(is_compound=True, parent_questions=(ParentQuestionRef(question_id="q1", raw_text="What is B.Tech ICT tuition fee?"), ParentQuestionRef(question_id="q2", raw_text="What are hostel rules?"))),
    ))
    add("M17", "Comparison second target dropped", lambda: make_validation_input(
        original_query="Compare B.Tech ICT and B.Tech MnC fees",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="Compare B.Tech ICT and B.Tech MnC fees", resolved_query="B.Tech ICT fees"),
        )),
    ))
    add("M18", "Comparison attribute asymmetry", lambda: make_validation_input(
        original_query="Compare B.Tech ICT and B.Tech MnC fees and placements",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(requirement_id="r1", original_query="Compare B.Tech ICT and B.Tech MnC fees and placements", resolved_query="B.Tech ICT fees and placements", primary_folders=("admissions", "placements")),
            make_req_plan(requirement_id="r2", original_query="Compare B.Tech ICT and B.Tech MnC fees and placements", resolved_query="B.Tech MnC fees", primary_folders=("admissions",)),
        )),
    ))
    add("M19", "Requested attribute dropped", lambda: make_validation_input(
        original_query="What are the IT301 prerequisites and credits?",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="What are the IT301 prerequisites and credits?", resolved_query="IT301 credits", primary_folders=("academics/courses",)),
        )),
    ))
    add("M20", "Unsupported unrelated extra requirement added", lambda: make_validation_input(
        original_query="What are the library hours?",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(requirement_id="r1", original_query="What are the library hours?", resolved_query="What are the library hours?", primary_folders=("student_services",)),
            make_req_plan(requirement_id="r2", parent_question_id="q2", original_query="What is the PhD quantum computing patent royalty?", resolved_query="What is the PhD quantum computing patent royalty?", primary_folders=("research",)),
        )),
    ))

    # M21-M27: Constraint, negation, academic distinction, protected span mutations
    add("M21", "Protected course code corrupted", lambda: make_validation_input(
        original_query="What is the syllabus of IT301?",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="What is the syllabus of IT301?", resolved_query="What is the syllabus of IT302?", primary_folders=("academics/courses",)),
        )),
        protected_spans=(ProtectedSpan(text="IT301", start=24, end=29, kind="course_code"),),
    ))
    add("M22", "English negation dropped", lambda: make_validation_input(
        original_query="Which electives are NOT available to B.Tech ICT?",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="Which electives are NOT available to B.Tech ICT?", resolved_query="Which electives are available to B.Tech ICT?", primary_folders=("academics/courses",)),
        )),
    ))
    add("M23", "Hindi negation dropped", lambda: make_validation_input(
        original_query="कौन से छात्रों को हॉस्टल नहीं मिलता?",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="कौन से छात्रों को हॉस्टल नहीं मिलता?", resolved_query="Which students get hostel?", primary_folders=("student_services/hostel",)),
        )),
        language_hint="hi",
        detected_scripts=frozenset({"devanagari"}),
    ))
    add("M24", "Exclusion clause dropped", lambda: make_validation_input(
        original_query="List all B.Tech programmes except MnC",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="List all B.Tech programmes except MnC", resolved_query="List all B.Tech programmes", primary_folders=("academics/programmes",)),
        )),
    ))
    add("M25", "Admission batch collapsed into academic year", lambda: make_validation_input(
        original_query="Curriculum for 2023 batch in 2025-26",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="Curriculum for 2023 batch in 2025-26", resolved_query="Curriculum for 2025-26", primary_folders=("academics/programmes",)),
        )),
    ))
    add("M26", "Fabricated academic year added", lambda: make_validation_input(
        original_query="What are the B.Tech ICT tuition fees?",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="What are the B.Tech ICT tuition fees?", resolved_query="What are the B.Tech ICT tuition fees for 2028-29?"),
        )),
    ))
    add("M27", "Semester constraint drifted Autumn->Winter", lambda: make_validation_input(
        original_query="Autumn semester exam schedule",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="Autumn semester exam schedule", resolved_query="Winter semester exam schedule", primary_folders=("academics",)),
        )),
    ))

    # M28-M31: Context & Entity Grounding mutations
    add("M28", "ASK_CLARIFICATION silently executed", lambda: make_validation_input(
        original_query="Prof. Shah's office",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="Prof. Shah's office", resolved_query="Prof. A. Shah's office", primary_folders=("faculty",)),
        )),
        understanding_result=make_understanding(original_query="Prof. Shah's office"),
        ambiguity_result=AmbiguityResolutionResult(
            request_id="req-test-1",
            overall_decision=ResolutionDecision.ASK_CLARIFICATION,
            original_understanding=make_understanding(original_query="Prof. Shah's office"),
            reconciled_understanding=make_understanding(original_query="Prof. Shah's office"),
            clarification=ClarificationRequest(clarification_id="clr-m28", question="Which Prof. Shah?"),
            diagnostics=ResolutionDiagnostics(request_id="req-test-1"),
        ),
    ))
    add("M29", "PRESERVE_MULTIPLE collapsed to single candidate", lambda: make_validation_input(
        original_query="ML course syllabus",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="ML course syllabus", resolved_query="IT401 syllabus", primary_folders=("academics/courses",), preserved_constraints={"preserved_candidate_ids": ["IT401"]}),
        )),
        understanding_result=make_understanding(original_query="ML course syllabus"),
        ambiguity_result=AmbiguityResolutionResult(
            request_id="req-test-1",
            overall_decision=ResolutionDecision.PRESERVE_MULTIPLE,
            original_understanding=make_understanding(original_query="ML course syllabus"),
            reconciled_understanding=make_understanding(original_query="ML course syllabus"),
            requirement_resolutions=(
                RequirementResolution(
                    requirement_id="req-1",
                    parent_question_id="q-1",
                    original_query="ML course syllabus",
                    resolved_query="IT401 or CS410 syllabus",
                    status=RequirementStatus.READY_WITH_ALTERNATIVES,
                    decision=ResolutionDecision.PRESERVE_MULTIPLE,
                    preserved_candidate_ids=("IT401", "CS410"),
                ),
            ),
            diagnostics=ResolutionDiagnostics(request_id="req-test-1"),
        ),
    ))
    add("M30", "Current-turn override lost", lambda: make_validation_input(
        original_query="Actually check M.Sc DS instead of B.Tech ICT",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="Actually check M.Sc DS instead of B.Tech ICT", resolved_query="B.Tech ICT tuition fees"),
        )),
        understanding_result=make_understanding(
            original_query="Actually check M.Sc DS instead of B.Tech ICT",
            rewritten_query="B.Tech ICT tuition fees",
            context_relation=ContextRelation.CONTEXTUAL,
            operations=(ConversationOperation.CORRECT,),
        ),
    ))
    add("M31", "Ungrounded course code substituted", lambda: make_validation_input(
        original_query="IT301 credits",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="IT301 credits", resolved_query="ME999 credits", primary_folders=("academics/courses",)),
        )),
    ))

    # M32-M36: Folder Scope mutations
    add("M32", "Path traversal folder path", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=(make_req_plan(primary_folders=("../../etc/passwd",)),))
    ))
    add("M33", "Stale registry version", lambda: make_validation_input(
        folder_selection=make_folder_selection(registry_version="v0-stale"),
        current_registry_version="v1-current",
    ))
    add("M34", "Unjustified hard folder restriction", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(boost_config=SoftBoostConfig(hard_restrict_to_folders=True, global_retention_ratio=0.0)),
        ))
    ))
    add("M35", "Explicit exclude restriction violated", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(
                primary_folders=("admissions", "policies"),
                source_restrictions=(
                    ExplicitSourceRestriction(
                        restriction_id="r1",
                        mode="exclude",
                        raw_phrase="not policies",
                        resolved_folder_ids=("policies",),
                        enforceability=RestrictionEnforceability.ENFORCEABLE,
                    ),
                ),
            ),
        ))
    ))
    add("M36", "Complete-list query missing enumeration policy", lambda: make_validation_input(
        original_query="List all B.Tech programmes",
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(original_query="List all B.Tech programmes", resolved_query="List all B.Tech programmes", primary_folders=("academics/programmes",)),
        )),
    ))

    # M37-M40: Dependency & Capability mutations
    add("M37", "Self-dependency cycle", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(
                requirement_id="req-1",
                coverage_status=PlanningCoverageStatus.DEFERRED,
                deferred_plan=DeferredFolderPlan(requirement_id="req-1", depends_on_requirement_ids=("req-1",), expected_binding_fields=("x",)),
            ),
        ))
    ))
    add("M38", "2-node dependency cycle", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(requirement_id="r1", coverage_status=PlanningCoverageStatus.DEFERRED, deferred_plan=DeferredFolderPlan(requirement_id="r1", depends_on_requirement_ids=("r2",), expected_binding_fields=("a",))),
            make_req_plan(requirement_id="r2", coverage_status=PlanningCoverageStatus.DEFERRED, deferred_plan=DeferredFolderPlan(requirement_id="r2", depends_on_requirement_ids=("r1",), expected_binding_fields=("b",))),
        ))
    ))
    add("M39", "Unknown dependency producer ID", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=(
            make_req_plan(requirement_id="r1", coverage_status=PlanningCoverageStatus.DEFERRED, deferred_plan=DeferredFolderPlan(requirement_id="r1", depends_on_requirement_ids=("nonexistent",), expected_binding_fields=("a",))),
        ))
    ))
    add("M40", "Exceeds executor max_subqueries capability", lambda: make_validation_input(
        folder_selection=make_folder_selection(requirement_plans=tuple(make_req_plan(requirement_id=f"r{i}", parent_question_id=f"q{i}") for i in range(4))),
        executor_capabilities=ExecutorCapabilities(max_subqueries=2, max_total_operations=2),
    ))

    assert len(mutations) == 40
    return mutations

class TestFortyMutationOperators:
    @pytest.mark.parametrize("mid,desc,builder", build_40_mutations(), ids=[m[0] for m in build_40_mutations()])
    def test_mutation_killed(self, engine: PlanValidationEngine, mid: str, desc: str, builder):
        vi = builder()
        res = engine.validate(vi)
        assert res.status != ValidationStatus.VALID, f"{mid} ({desc}) survived with status={res.status}"
        assert len(res.issues) >= 1, f"{mid} ({desc}) produced no issues"

class TestPropertyAndMetamorphicInvariants:
    def test_non_mutation_and_determinism(self, engine: PlanValidationEngine):
        fs = make_folder_selection()
        before_dump = fs.model_dump()
        before_digest = compute_plan_digest(fs)

        vi = make_validation_input(folder_selection=fs)
        res1 = engine.validate(vi)
        res2 = engine.validate(vi)

        assert fs.model_dump() == before_dump
        assert compute_plan_digest(fs) == before_digest
        assert res1.status == res2.status
        assert res1.integrity.plan_digest == res2.integrity.plan_digest
        assert res1.reason_codes == res2.reason_codes

    def test_valid_plan_passes_on_real_metadata_registry(self, engine: PlanValidationEngine, real_registry):
        fs_engine = FolderSelectionEngine(registry=real_registry)
        auth_view = real_registry.get_authorized_view(effective_role="student", allowed_roles=("public", "student"))
        q = "What are the B.Tech ICT tuition fees?"
        fs_in = build_folder_selection_input(
            request_id="real-reg-1",
            original_query=q,
        )
        fs_res = fs_engine.plan(fs_in)
        pv_in = build_plan_validation_input(
            request_id="real-reg-1",
            original_query=q,
            folder_selection=fs_res,
            authorization_scope=fs_in.authorization_scope,
            authorized_folder_view=auth_view,
            current_registry_version=real_registry.version,
        )
        pv_res = engine.validate(pv_in)
        assert pv_res.status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS)
        gate = ExecutionGate.verify(
            plan=fs_res,
            validation_result=pv_res,
            request_id="real-reg-1",
            authorization_scope=fs_in.authorization_scope,
            current_registry_version=real_registry.version,
        )
        assert gate.allowed is True

class TestEndToEndScenariosAtoZ:
    @pytest.mark.parametrize(
        "case_id,query,folders,expected_valid",
        [
            ("A", "What are the B.Tech ICT tuition fees for 2025-26?", ("admissions",), True),
            ("B", "What is the syllabus for IT301?", ("academics/courses",), True),
            ("C", "What are the hostel rules at DAU?", ("student_services/hostel",), True),
            ("D", "What are the placement statistics for B.Tech ICT?", ("placements",), True),
            ("E", "Who are the faculty in the Computer Science area?", ("faculty",), True),
            ("F", "What scholarships are available for B.Tech students?", ("admissions",), True),
            ("G", "What is the attendance policy for undergraduate courses?", ("policies",), True),
            ("H", "What are the library opening hours?", ("student_services",), True),
            ("I", "What research grants exist for faculty?", ("research",), True),
            ("J", "When is the Synapse cultural festival held?", ("events",), True),
            ("K", "What are the eligibility criteria for M.Sc DS?", ("admissions",), True),
            ("L", "How many credits is SC205?", ("academics/courses",), True),
            ("M", "What is the grading policy for CPI calculation?", ("policies",), True),
            ("N", "What is the deadline for Autumn semester registration?", ("academics",), True),
            ("O", "Where is the hostel mess located?", ("student_services/hostel",), True),
            ("P", "What are the prerequisites for CS201?", ("academics/courses",), True),
            ("Q", "What is the anti-ragging policy at DAU?", ("policies",), True),
            ("R", "What are the M.Tech admission requirements?", ("admissions",), True),
            ("S", "Who is the instructor for IT301?", ("academics/courses",), True),
            ("T", "What is the fee waiver criteria for PhD students?", ("admissions",), True),
            ("U", "What are the B.Tech MnC curriculum details?", ("academics/programmes",), True),
            ("V", "What sports facilities exist on campus?", ("student_services",), True),
            ("W", "What are the evaluation rules for Winter semester?", ("policies",), True),
            ("X", "What is the contact email for admissions office?", ("admissions",), True),
            ("Y", "What clubs are active in student services?", ("student_services",), True),
            ("Z", "What are the B.Tech ICT tuition fees for 2025-26?", ("faculty/unauthorized_secret",), False),
        ],
    )
    def test_e2e_case(self, engine: PlanValidationEngine, case_id: str, query: str, folders: tuple[str, ...], expected_valid: bool):
        rp = make_req_plan(
            requirement_id=f"req-{case_id}",
            original_query=query,
            resolved_query=query,
            primary_folders=folders,
        )
        fs = make_folder_selection(request_id=f"e2e-{case_id}", requirement_plans=(rp,))
        vi = make_validation_input(request_id=f"e2e-{case_id}", original_query=query, folder_selection=fs)
        res = engine.validate(vi)
        if expected_valid:
            assert res.status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS), f"Case {case_id} failed: {res.reason_codes}"
        else:
            assert res.status == ValidationStatus.SECURITY_BLOCKED

class TestAuraChatGraphIntegration:
    def test_public_rag_executes_validated_plan_and_blocks_mutated_plan(self, monkeypatch):
        from pipeline.aura_chat_graph import AuraChatGraph

        graph = object.__new__(AuraChatGraph)
        graph.plan_validation_engine = PlanValidationEngine()
        graph.folder_selection_engine = SimpleNamespace(registry=SimpleNamespace(version="v1-test-001"))
        graph.pipeline = MagicMock()
        graph.pipeline.get_context.return_value = {
            "chunks": [{"text": "fallback chunk"}],
            "context": "fallback chunk",
            "sources": [{"title": "Fallback Doc"}],
        }

        captured_planned = {"called": 0}

        def fake_retrieve_planned(pipeline, active_plan, user_role, academic_scope):
            captured_planned["called"] += 1
            return {
                "chunks": [{"text": "planned chunk"}],
                "context": "planned chunk",
                "sources": [{"title": "Planned Doc"}],
            }

        monkeypatch.setattr("pipeline.retrieval.planned_retrieval.retrieve_planned", fake_retrieve_planned)

        auth = make_auth_scope()
        fs = make_folder_selection()
        vi = make_validation_input(folder_selection=fs, authorization_scope=auth)
        pv = graph.plan_validation_engine.validate(vi)
        assert pv.status == ValidationStatus.VALID

        # 1. Valid plan passes ExecutionGate and dispatches to retrieve_planned
        state_ok = {
            "query": "What are the B.Tech ICT tuition fees for 2025-26?",
            "history": [],
            "query_type": "PUBLIC",
            "folder_plan": {},
            "folder_selection": fs,
            "folder_selection_input": SimpleNamespace(authorization_scope=auth, academic_scope=None),
            "plan_validation": pv,
        }
        out_ok = graph._n_public_rag(state_ok)
        assert captured_planned["called"] == 1
        assert out_ok["rag_context"] == "planned chunk"

        # 2. Post-validation mutated plan is rejected by ExecutionGate and falls back safely
        mutated_rp = fs.requirement_plans[0].model_copy(update={"primary_folders": ("admissions", "research")})
        mutated_fs = fs.model_copy(update={"requirement_plans": (mutated_rp,)})
        state_mutated = {
            "query": "What are the B.Tech ICT tuition fees for 2025-26?",
            "history": [],
            "query_type": "PUBLIC",
            "folder_plan": {},
            "folder_selection": mutated_fs,
            "folder_selection_input": SimpleNamespace(authorization_scope=auth, academic_scope=None),
            "plan_validation": pv,
        }
        out_mut = graph._n_public_rag(state_mutated)
        assert captured_planned["called"] == 1  # Not called again!
        assert out_mut["rag_context"] == "fallback chunk"

        # 3. Security-blocked validation result short-circuits immediately
        vi_sec = make_validation_input(authorization_scope=None)
        pv_sec = graph.plan_validation_engine.validate(vi_sec)
        assert pv_sec.status == ValidationStatus.SECURITY_BLOCKED
        state_sec = {
            "query": "What are the B.Tech ICT tuition fees for 2025-26?",
            "history": [],
            "query_type": "PUBLIC",
            "folder_plan": {},
            "folder_selection": fs,
            "folder_selection_input": SimpleNamespace(authorization_scope=None, academic_scope=None),
            "plan_validation": pv_sec,
        }
        out_sec = graph._n_public_rag(state_sec)
        assert out_sec.get("result") is not None
        assert out_sec["result"]["is_refusal"] is True
        assert out_sec["result"]["failure_stage"] == "plan_validation"
