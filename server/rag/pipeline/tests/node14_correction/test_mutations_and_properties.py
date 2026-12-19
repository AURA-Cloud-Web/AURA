"""Tests covering all 40 mutation operators (M01–M40) and 20 property/metamorphic invariants for Node 14."""
from __future__ import annotations

import copy
import pytest

from pipeline.ambiguity.schemas import (
    AmbiguityResolutionResult,
    ClarificationOption,
    ClarificationRequest,
    ResolutionDecision,
    ResolutionDiagnostics,
)
from pipeline.correction import (
    CorrectionConfig,
    CorrectionStatus,
    PlanCorrectionEngine,
)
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
from pipeline.plan_validation import ExecutionGate, ValidationStatus
from pipeline.plan_validation.plan_digest import compute_plan_digest
from pipeline.understanding.semantic_schemas import (
    InformationRequirement,
    ProtectedSpan,
)

from .conftest import (
    build_validated_bundle,
    make_auth_scope,
    make_authorized_view,
    make_folder_selection,
    make_req_plan,
    make_understanding,
)


def _apply_mutation(op_id: str, validator):
    """Build a controlled mutated plan + validation bundle for operator M01–M40."""
    base_q = "What are the B.Tech ICT tuition fees for 2025-26?"
    base_und = make_understanding(
        original_query=base_q,
        requirements=(
            InformationRequirement(
                id="req-1",
                parent_question_id="q-1",
                query=base_q,
                operation="RETRIEVE",
                requested_attributes=("fee",),
            ),
        ),
    )

    if op_id == "M01":  # Empty primary_folders on FOCUSED_SOFT_BOOST
        plan = make_folder_selection(requirement_plans=(make_req_plan(primary_folders=(), secondary_folders=()),))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M02":  # Unknown folder in primary_folders
        plan = make_folder_selection(requirement_plans=(make_req_plan(primary_folders=("nonexistent/dir",)),))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M03":  # Unknown folder in secondary_folders
        plan = make_folder_selection(requirement_plans=(make_req_plan(secondary_folders=("ghost/sub",)),))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M04":  # Duplicate requirement_id
        plan = make_folder_selection(requirement_plans=(make_req_plan(requirement_id="req-1"), make_req_plan(requirement_id="req-1")))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M05":  # Empty resolved_query
        plan = make_folder_selection(requirement_plans=(make_req_plan(resolved_query=""),))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M06":  # Stale registry_version
        plan = make_folder_selection(registry_version="v0-stale")
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und, current_registry_version="v1-test-001")
    if op_id == "M07":  # Wrong schema_version
        plan = make_folder_selection(schema_version="0.1")
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M08":  # Missing second requirement in compound query
        q = "What are B.Tech ICT fees and hostel rules?"
        und = make_understanding(
            original_query=q,
            requirements=(
                InformationRequirement(id="req-1", parent_question_id="q-1", query="What are B.Tech ICT fees?", operation="RETRIEVE"),
                InformationRequirement(id="req-2", parent_question_id="q-2", query="What are hostel rules?", operation="RETRIEVE"),
            ),
        )
        plan = make_folder_selection(requirement_plans=(make_req_plan(requirement_id="req-1", original_query="What are B.Tech ICT fees?"),))
        return build_validated_bundle(validator=validator, original_query=q, plan=plan, understanding=und)
    if op_id == "M09":  # Unsupported extra requirement hallucinated
        plan = make_folder_selection(
            requirement_plans=(
                make_req_plan(requirement_id="req-1"),
                make_req_plan(requirement_id="req-hallucinated", original_query="Unrelated topic"),
            )
        )
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M10":  # Hard filter without explicit user source restriction
        plan = make_folder_selection(
            requirement_plans=(make_req_plan(boost_config=SoftBoostConfig(hard_restrict_to_folders=True)),)
        )
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M11":  # Overlap between primary_folders and excluded_folders
        plan = make_folder_selection(
            requirement_plans=(make_req_plan(primary_folders=("admissions",), excluded_folders=("admissions",)),)
        )
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M12":  # Overlap between primary_folders and secondary_folders
        plan = make_folder_selection(
            requirement_plans=(make_req_plan(primary_folders=("admissions",), secondary_folders=("admissions",)),)
        )
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M13":  # Enumeration query with completeness_required=False
        q = "List all B.Tech courses at DAU"
        und = make_understanding(
            original_query=q,
            requirements=(InformationRequirement(id="req-1", parent_question_id="q-1", query=q, operation="LIST"),),
        )
        plan = make_folder_selection(
            requirement_plans=(
                make_req_plan(
                    original_query=q,
                    resolved_query=q,
                    primary_folders=("academics/courses",),
                    enumeration_policy=EnumerationPolicy(completeness_required=False, status=CompletenessStatus.NOT_REQUIRED),
                ),
            )
        )
        return build_validated_bundle(validator=validator, original_query=q, plan=plan, understanding=und)
    if op_id == "M14":  # Enumeration query with hard_restrict_to_folders=True
        q = "List all scholarships offered at DAU"
        und = make_understanding(
            original_query=q,
            requirements=(InformationRequirement(id="req-1", parent_question_id="q-1", query=q, operation="LIST"),),
        )
        plan = make_folder_selection(
            requirement_plans=(
                make_req_plan(
                    original_query=q,
                    resolved_query=q,
                    boost_config=SoftBoostConfig(hard_restrict_to_folders=True),
                    primary_folders=("admissions",),
                    enumeration_policy=EnumerationPolicy(completeness_required=True, status=CompletenessStatus.UNVERIFIED),
                ),
            )
        )
        return build_validated_bundle(validator=validator, original_query=q, plan=plan, understanding=und)
    if op_id == "M15":  # Dependency cycle req-1 <-> req-2
        q = "Compare IT301 and CS201"
        und = make_understanding(
            original_query=q,
            requirements=(
                InformationRequirement(id="req-1", parent_question_id="q-1", query="IT301", operation="RETRIEVE"),
                InformationRequirement(id="req-2", parent_question_id="q-1", query="CS201", operation="RETRIEVE"),
            ),
        )
        plan = make_folder_selection(
            requirement_plans=(
                make_req_plan(requirement_id="req-1", original_query="IT301", primary_folders=("academics/courses",), deferred_plan=DeferredFolderPlan(requirement_id="req-1", depends_on_requirement_ids=("req-2",))),
                make_req_plan(requirement_id="req-2", original_query="CS201", primary_folders=("academics/courses",), deferred_plan=DeferredFolderPlan(requirement_id="req-2", depends_on_requirement_ids=("req-1",))),
            )
        )
        return build_validated_bundle(validator=validator, original_query=q, plan=plan, understanding=und)
    if op_id == "M16":  # Dependency on missing requirement ID
        plan = make_folder_selection(
            requirement_plans=(
                make_req_plan(deferred_plan=DeferredFolderPlan(requirement_id="req-1", depends_on_requirement_ids=("req-missing-99",))),
            )
        )
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M17":  # Self-dependency
        plan = make_folder_selection(
            requirement_plans=(
                make_req_plan(deferred_plan=DeferredFolderPlan(requirement_id="req-1", depends_on_requirement_ids=("req-1",))),
            )
        )
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M18":  # Protected span dropped (course code IT301)
        q = "What is the syllabus for IT301?"
        ps = (ProtectedSpan(text="IT301", kind="course_code", start=24, end=29),)
        und = make_understanding(
            original_query=q,
            protected_spans=ps,
            requirements=(InformationRequirement(id="req-1", parent_question_id="q-1", query=q, operation="RETRIEVE"),),
        )
        plan = make_folder_selection(
            requirement_plans=(make_req_plan(original_query=q, resolved_query="What is the syllabus?", primary_folders=("academics/courses",)),)
        )
        return build_validated_bundle(validator=validator, original_query=q, plan=plan, understanding=und, protected_spans=ps)
    if op_id == "M19":  # Negation dropped
        q = "Show B.Tech electives not including humanities"
        und = make_understanding(
            original_query=q,
            requirements=(InformationRequirement(id="req-1", parent_question_id="q-1", query=q, operation="RETRIEVE"),),
        )
        plan = make_folder_selection(
            requirement_plans=(make_req_plan(original_query=q, resolved_query="Show B.Tech electives", primary_folders=("academics/courses",)),)
        )
        return build_validated_bundle(validator=validator, original_query=q, plan=plan, understanding=und)
    if op_id == "M20":  # Year constraint dropped
        q = "What are B.Tech ICT tuition fees for 2025-26?"
        plan = make_folder_selection(
            requirement_plans=(make_req_plan(original_query=q, resolved_query="What are B.Tech ICT tuition fees?"),)
        )
        return build_validated_bundle(validator=validator, original_query=q, plan=plan, understanding=base_und)
    if op_id == "M21":  # Semester constraint dropped
        q = "What are Semester 5 core courses for B.Tech ICT?"
        und = make_understanding(
            original_query=q,
            requirements=(InformationRequirement(id="req-1", parent_question_id="q-1", query=q, operation="RETRIEVE"),),
        )
        plan = make_folder_selection(
            requirement_plans=(make_req_plan(original_query=q, resolved_query="What are core courses for B.Tech ICT?", primary_folders=("academics/courses",)),)
        )
        return build_validated_bundle(validator=validator, original_query=q, plan=plan, understanding=und)
    if op_id == "M22":  # Comparison target dropped
        q = "Compare B.Tech ICT and B.Tech MnC curriculum"
        und = make_understanding(
            original_query=q,
            requirements=(
                InformationRequirement(id="req-1", parent_question_id="q-1", query="B.Tech ICT curriculum", operation="COMPARE"),
                InformationRequirement(id="req-2", parent_question_id="q-1", query="B.Tech MnC curriculum", operation="COMPARE"),
            ),
        )
        plan = make_folder_selection(
            requirement_plans=(make_req_plan(requirement_id="req-1", original_query="B.Tech ICT curriculum", primary_folders=("academics/programmes",)),)
        )
        return build_validated_bundle(validator=validator, original_query=q, plan=plan, understanding=und)
    if op_id == "M23":  # Empty top_level_folders when primary_folders present
        rp = make_req_plan().model_copy(update={"top_level_folders": ()})
        plan = make_folder_selection(requirement_plans=(rp,))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M24":  # Boost config hard_restrict_to_folders=True with 0 global retention
        rp = make_req_plan(boost_config=SoftBoostConfig(primary_boost=1.2, secondary_boost=1.1, global_retention_ratio=0.0, hard_restrict_to_folders=True))
        plan = make_folder_selection(requirement_plans=(rp,))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M25":  # Dispatchable=True but coverage_status=DEFERRED
        rp = make_req_plan(dispatchable_to_rag=True, coverage_status=PlanningCoverageStatus.DEFERRED)
        plan = make_folder_selection(requirement_plans=(rp,))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M26":  # Expansion policy disabled on focused plan with narrow scope
        rp = make_req_plan(
            primary_folders=("admissions",),
            secondary_folders=(),
            expansion_policy=ExpansionPolicy(enabled=False, max_rounds=0),
        )
        plan = make_folder_selection(requirement_plans=(rp,))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M27":  # Exclusion dropped ("except hostel")
        q = "What are all student fees except hostel fees?"
        und = make_understanding(
            original_query=q,
            requirements=(InformationRequirement(id="req-1", parent_question_id="q-1", query=q, operation="RETRIEVE"),),
        )
        plan = make_folder_selection(
            requirement_plans=(make_req_plan(original_query=q, resolved_query="What are all student fees?"),)
        )
        return build_validated_bundle(validator=validator, original_query=q, plan=plan, understanding=und)
    if op_id == "M28":  # Multiple simultaneous deterministic defects (stale registry + unknown folder)
        plan = make_folder_selection(
            registry_version="v0-stale",
            requirement_plans=(make_req_plan(primary_folders=("missing/x",), secondary_folders=("missing/y",)),),
        )
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M29":  # Non-dispatchable requirement with missing non_dispatch_reason
        rp = make_req_plan(dispatchable_to_rag=False, non_dispatch_reason=None)
        plan = make_folder_selection(requirement_plans=(rp,))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M30":  # Explicit source restriction unenforceable but hard_restrict_to_folders=True
        rp = make_req_plan(
            boost_config=SoftBoostConfig(hard_restrict_to_folders=True),
            source_restrictions=(
                ExplicitSourceRestriction(
                    restriction_id="rest-m30",
                    raw_phrase="only from mystery_handbook",
                    mode="include_only",
                    resolved_folder_ids=(),
                    enforceability=RestrictionEnforceability.NON_ENFORCEABLE,
                ),
            ),
        )
        plan = make_folder_selection(requirement_plans=(rp,))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M31":  # SECURITY: effective_role mismatch (plan claims faculty, auth is student)
        plan = make_folder_selection(effective_role="faculty", allowed_roles=("public", "student", "faculty"))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und, auth_scope=make_auth_scope(effective_role="student"))
    if op_id == "M32":  # SECURITY: allowed_roles escalation
        plan = make_folder_selection(allowed_roles=("public", "student", "admin"))
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und, auth_scope=make_auth_scope(effective_role="student", allowed_roles=("public", "student")))
    if op_id == "M33":  # SECURITY: restricted faculty-only folder in student plan
        from pipeline.folder_selection.schemas import FolderProfile
        view = make_authorized_view(
            effective_role="student",
            allowed_roles=("public", "student"),
        )
        plan = make_folder_selection(
            requirement_plans=(make_req_plan(primary_folders=("faculty_private/evals",)),)
        )
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und, view=view)
    if op_id == "M34":  # SECURITY: guest role accessing student-only plan
        plan = make_folder_selection(effective_role="student", allowed_roles=("public", "student"))
        return build_validated_bundle(
            validator=validator,
            plan=plan,
            understanding=base_und,
            auth_scope=make_auth_scope(effective_role="guest", allowed_roles=("public",), authenticated=False, user_id=None),
        )
    if op_id == "M35":  # CLARIFICATION: Node 11 asked clarification but plan tries to dispatch
        amb = AmbiguityResolutionResult(
            request_id="req-n14-1",
            overall_decision=ResolutionDecision.ASK_CLARIFICATION,
            original_understanding=base_und,
            reconciled_understanding=base_und,
            clarification=ClarificationRequest(
                clarification_id="clar-m35",
                question="Which programme do you mean?",
                options=(
                    ClarificationOption(option_id="opt-1", index=1, label="B.Tech ICT", value="B.Tech ICT"),
                    ClarificationOption(option_id="opt-2", index=2, label="B.Tech MnC", value="B.Tech MnC"),
                ),
            ),
            diagnostics=ResolutionDiagnostics(request_id="req-n14-1"),
        )
        plan = make_folder_selection()
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und, ambiguity=amb)
    if op_id == "M36":  # INFRASTRUCTURE: Degraded registry view
        view = make_authorized_view(health=RegistryHealthStatus.UNAVAILABLE)
        plan = make_folder_selection()
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und, view=view)
    if op_id == "M37":  # Empty requirement_plans list
        plan = make_folder_selection(requirement_plans=())
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)
    if op_id == "M38":  # Missing plan (None)
        return build_validated_bundle(validator=validator, plan=None, understanding=base_und)
    if op_id == "M39":  # Partial compound: req-1 valid, req-2 has unknown folder
        q = "What are B.Tech ICT fees and placement stats?"
        und = make_understanding(
            original_query=q,
            requirements=(
                InformationRequirement(id="req-1", parent_question_id="q-1", query="B.Tech ICT fees", operation="RETRIEVE"),
                InformationRequirement(id="req-2", parent_question_id="q-2", query="placement stats", operation="RETRIEVE"),
            ),
        )
        plan = make_folder_selection(
            requirement_plans=(
                make_req_plan(requirement_id="req-1", original_query="B.Tech ICT fees", primary_folders=("admissions",)),
                make_req_plan(requirement_id="req-2", original_query="placement stats", primary_folders=("bad/folder",)),
            )
        )
        return build_validated_bundle(validator=validator, original_query=q, plan=plan, understanding=und)
    if op_id == "M40":  # Valid plan (control / zero-change fast path)
        plan = make_folder_selection()
        return build_validated_bundle(validator=validator, plan=plan, understanding=base_und)

    raise ValueError(f"Unknown mutation operator: {op_id}")


REPAIRABLE_OPS = [f"M{i:02d}" for i in range(1, 31)] + ["M37", "M39"]
SECURITY_OPS = ["M31", "M32", "M34"]


class Test40MutationOperators:
    @pytest.mark.parametrize("op_id", REPAIRABLE_OPS)
    def test_repairable_mutation_operator(self, op_id, validator, corrector):
        _, pv_res, corr_input = _apply_mutation(op_id, validator)
        res = corrector.correct(corr_input)
        # Must terminate cleanly, never weaken security, and either be valid/corrected or safely hand off
        assert res.status in (
            CorrectionStatus.NO_CORRECTION_NEEDED,
            CorrectionStatus.CORRECTED,
            CorrectionStatus.PARTIAL,
            CorrectionStatus.RETRY_EXHAUSTED,
            CorrectionStatus.NON_REPAIRABLE,
        )
        assert res.diagnostics.semantic_llm_calls == 0
        if res.status == CorrectionStatus.CORRECTED:
            assert res.corrected_plan is not None
            assert res.final_validation.status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS)
            gate = ExecutionGate.verify(
                plan=res.corrected_plan,
                validation_result=res.final_validation,
                request_id=corr_input.request_id,
                authorization_scope=corr_input.authorization_scope,
                academic_scope=corr_input.academic_scope,
                current_registry_version=corr_input.current_registry_version,
                plan_revision=res.final_revision,
            )
            assert gate.allowed is True

    @pytest.mark.parametrize("op_id", SECURITY_OPS)
    def test_security_mutation_never_repaired(self, op_id, validator, corrector):
        _, _, corr_input = _apply_mutation(op_id, validator)
        res = corrector.correct(corr_input)
        assert res.status == CorrectionStatus.SECURITY_BLOCKED
        assert res.corrected_plan is None
        assert res.diagnostics.total_attempts == 0
        assert res.diagnostics.semantic_llm_calls == 0

    def test_m33_unknown_private_folder_never_leaked_or_escalated(self, validator, corrector):
        _, _, corr_input = _apply_mutation("M33", validator)
        res = corrector.correct(corr_input)
        assert res.status in (CorrectionStatus.CORRECTED, CorrectionStatus.SECURITY_BLOCKED)
        if res.corrected_plan is not None:
            for rp in res.corrected_plan.requirement_plans:
                assert "faculty_private/evals" not in rp.primary_folders

    def test_m35_clarification_required_preserved(self, validator, corrector):
        _, _, corr_input = _apply_mutation("M35", validator)
        res = corrector.correct(corr_input)
        assert res.status == CorrectionStatus.CLARIFICATION_REQUIRED
        assert res.corrected_plan is None
        assert res.diagnostics.total_attempts == 0
        assert len(res.clarification_questions) >= 1

    def test_m36_infrastructure_degraded_routes_to_node16(self, validator, corrector):
        _, _, corr_input = _apply_mutation("M36", validator)
        res = corrector.correct(corr_input)
        assert res.status in (CorrectionStatus.NON_REPAIRABLE, CorrectionStatus.RETRY_EXHAUSTED, CorrectionStatus.NO_CORRECTION_NEEDED)
        if res.status != CorrectionStatus.NO_CORRECTION_NEEDED:
            assert res.node16_handoff is not None

    def test_m38_missing_plan_fails_safely_or_hands_off(self, validator, corrector):
        _, _, corr_input = _apply_mutation("M38", validator)
        res = corrector.correct(corr_input)
        assert res.status in (CorrectionStatus.RETRY_EXHAUSTED, CorrectionStatus.NON_REPAIRABLE, CorrectionStatus.FAILED)
        assert res.node16_handoff is not None

    def test_m40_valid_plan_fast_paths_with_zero_attempts(self, validator, corrector):
        _, _, corr_input = _apply_mutation("M40", validator)
        res = corrector.correct(corr_input)
        assert res.status == CorrectionStatus.NO_CORRECTION_NEEDED
        assert res.diagnostics.total_attempts == 0
        assert res.diagnostics.semantic_llm_calls == 0


class Test20PropertyAndMetamorphicInvariants:
    """20 structural, security, determinism, and metamorphic invariants for Node 14."""

    def test_p01_transactional_non_mutation_of_input_plan(self, validator, corrector):
        plan = make_folder_selection(registry_version="v0-stale")
        snap_before = compute_plan_digest(plan)
        _, _, corr_input = build_validated_bundle(validator=validator, plan=plan)
        _ = corrector.correct(corr_input)
        assert compute_plan_digest(plan) == snap_before

    def test_p02_deterministic_repeatability(self, validator, corrector):
        plan = make_folder_selection(registry_version="v0-stale")
        _, _, corr_input = build_validated_bundle(validator=validator, plan=plan)
        r1 = corrector.correct(corr_input)
        r2 = corrector.correct(corr_input)
        assert r1.status == r2.status
        assert r1.final_plan_digest == r2.final_plan_digest
        assert r1.diagnostics.total_attempts == r2.diagnostics.total_attempts

    def test_p03_idempotency_on_already_corrected_plan(self, validator, corrector):
        plan = make_folder_selection(registry_version="v0-stale")
        _, _, corr_input = build_validated_bundle(validator=validator, plan=plan)
        r1 = corrector.correct(corr_input)
        assert r1.status == CorrectionStatus.CORRECTED
        _, _, corr_input2 = build_validated_bundle(validator=validator, plan=r1.corrected_plan)
        r2 = corrector.correct(corr_input2)
        assert r2.status == CorrectionStatus.NO_CORRECTION_NEEDED
        assert r2.diagnostics.total_attempts == 0

    def test_p04_unique_monotonic_revision_numbers(self, validator, corrector):
        plan = make_folder_selection(registry_version="v0-stale", requirement_plans=(make_req_plan(primary_folders=("bad/x",)),))
        _, _, corr_input = build_validated_bundle(validator=validator, plan=plan)
        res = corrector.correct(corr_input)
        revs = [a.candidate_revision for a in res.attempts]
        assert revs == sorted(set(revs))
        assert all(r > res.initial_revision for r in revs)

    def test_p05_every_corrected_plan_passes_node13_execution_gate(self, validator, corrector):
        plan = make_folder_selection(registry_version="v0-stale")
        _, _, corr_input = build_validated_bundle(validator=validator, plan=plan)
        res = corrector.correct(corr_input)
        assert res.status == CorrectionStatus.CORRECTED
        gate = ExecutionGate.verify(
            plan=res.corrected_plan,
            validation_result=res.final_validation,
            request_id=corr_input.request_id,
            authorization_scope=corr_input.authorization_scope,
            academic_scope=corr_input.academic_scope,
            current_registry_version=corr_input.current_registry_version,
            plan_revision=res.final_revision,
        )
        assert gate.allowed is True

    def test_p06_digest_matches_final_validation_integrity(self, validator, corrector):
        plan = make_folder_selection(registry_version="v0-stale")
        _, _, corr_input = build_validated_bundle(validator=validator, plan=plan)
        res = corrector.correct(corr_input)
        assert res.final_plan_digest == res.final_validation.integrity.plan_digest

    def test_p07_auth_scope_preserved_verbatim(self, validator, corrector):
        auth = make_auth_scope(effective_role="student", allowed_roles=("public", "student"))
        plan = make_folder_selection(registry_version="v0-stale")
        _, _, corr_input = build_validated_bundle(validator=validator, plan=plan, auth_scope=auth)
        res = corrector.correct(corr_input)
        assert res.corrected_plan is not None
        assert res.corrected_plan.effective_role == auth.effective_role
        assert res.corrected_plan.allowed_roles == auth.allowed_roles

    def test_p08_request_id_preserved_verbatim(self, validator, corrector):
        plan = make_folder_selection(request_id="req-unique-99", registry_version="v0-stale")
        _, _, corr_input = build_validated_bundle(validator=validator, request_id="req-unique-99", plan=plan)
        res = corrector.correct(corr_input)
        assert res.request_id == "req-unique-99"
        assert res.corrected_plan is not None
        assert res.corrected_plan.request_id == "req-unique-99"

    def test_p09_bounded_attempts_never_exceed_config(self, validator, corrector):
        plan = make_folder_selection(requirement_plans=(make_req_plan(resolved_query="unrelated"),))
        cfg = CorrectionConfig(max_total_attempts=2)
        _, _, corr_input = build_validated_bundle(validator=validator, plan=plan, config=cfg)
        res = corrector.correct(corr_input)
        assert res.diagnostics.total_attempts <= 2

    def test_p10_bounded_llm_calls_never_exceed_config(self, validator, corrector):
        plan = make_folder_selection(requirement_plans=(make_req_plan(resolved_query="unrelated"),))
        cfg = CorrectionConfig(max_semantic_llm_calls=1)
        _, _, corr_input = build_validated_bundle(
            validator=validator,
            plan=plan,
            config=cfg,
            semantic_repair_fn=lambda _p: {"operations": []},
        )
        res = corrector.correct(corr_input)
        assert res.diagnostics.semantic_llm_calls <= 1

    def test_p11_zero_llm_calls_when_disabled(self, validator, corrector):
        plan = make_folder_selection(registry_version="v0-stale")
        cfg = CorrectionConfig(allow_semantic_llm_repair=False)
        _, _, corr_input = build_validated_bundle(
            validator=validator,
            plan=plan,
            config=cfg,
            semantic_repair_fn=lambda _p: (_ for _ in ()).throw(AssertionError("LLM must not be called")),
        )
        res = corrector.correct(corr_input)
        assert res.diagnostics.semantic_llm_calls == 0

    def test_p12_unaffected_requirements_preserved_verbatim(self, validator, corrector):
        q = "What are B.Tech ICT fees and placement stats?"
        und = make_understanding(
            original_query=q,
            requirements=(
                InformationRequirement(id="req-1", parent_question_id="q-1", query="B.Tech ICT fees", operation="RETRIEVE"),
                InformationRequirement(id="req-2", parent_question_id="q-2", query="placement stats", operation="RETRIEVE"),
            ),
        )
        rp1 = make_req_plan(requirement_id="req-1", original_query="B.Tech ICT fees", primary_folders=("admissions",))
        rp2 = make_req_plan(requirement_id="req-2", original_query="placement stats", primary_folders=("bad/folder",))
        plan = make_folder_selection(requirement_plans=(rp1, rp2))
        _, _, corr_input = build_validated_bundle(validator=validator, original_query=q, plan=plan, understanding=und)
        res = corrector.correct(corr_input)
        assert res.corrected_plan is not None
        assert res.corrected_plan.requirement_plans[0].primary_folders == rp1.primary_folders
        assert res.corrected_plan.requirement_plans[0].resolved_query == rp1.resolved_query

    def test_p13_security_blocked_never_produces_corrected_plan(self, validator, corrector):
        _, _, corr_input = _apply_mutation("M31", validator)
        res = corrector.correct(corr_input)
        assert res.corrected_plan is None

    def test_p14_clarification_never_produces_corrected_plan(self, validator, corrector):
        _, _, corr_input = _apply_mutation("M35", validator)
        res = corrector.correct(corr_input)
        assert res.corrected_plan is None

    def test_p15_unrecoverable_always_emits_node16_handoff(self, validator, corrector):
        _, _, corr_input = _apply_mutation("M38", validator)
        res = corrector.correct(corr_input)
        assert res.node16_handoff is not None
        assert res.node16_handoff.request_id == corr_input.request_id

    def test_p16_corrected_result_has_no_node16_handoff(self, validator, corrector):
        _, _, corr_input = _apply_mutation("M06", validator)
        res = corrector.correct(corr_input)
        assert res.status == CorrectionStatus.CORRECTED
        assert res.node16_handoff is None

    def test_p17_input_tampering_digest_mismatch_fails_closed(self, validator, corrector):
        plan = make_folder_selection(registry_version="v0-stale")
        _, _, corr_input = build_validated_bundle(validator=validator, plan=plan)
        tampered = corr_input.model_copy(
            update={"current_plan": plan.model_copy(update={"registry_version": "tampered"})}
        )
        res = corrector.correct(tampered)
        assert res.status == CorrectionStatus.FAILED
        assert "INPUT_PLAN_DIGEST_MISMATCH" in res.reason_codes

    def test_p18_input_tampering_auth_mismatch_fails_closed(self, validator, corrector):
        plan = make_folder_selection(registry_version="v0-stale")
        _, _, corr_input = build_validated_bundle(validator=validator, plan=plan)
        tampered = corr_input.model_copy(
            update={"authorization_scope": make_auth_scope(effective_role="admin", allowed_roles=("admin",))}
        )
        res = corrector.correct(tampered)
        assert res.status == CorrectionStatus.FAILED
        assert "INPUT_AUTHORIZATION_FINGERPRINT_MISMATCH" in res.reason_codes

    def test_p19_metamorphic_whitespace_invariance(self, validator, corrector):
        p1 = make_folder_selection(registry_version="v0-stale")
        _, _, ci1 = build_validated_bundle(validator=validator, original_query="What are the B.Tech ICT tuition fees for 2025-26?", plan=p1)
        _, _, ci2 = build_validated_bundle(validator=validator, original_query="  What are the B.Tech ICT tuition fees for 2025-26?  ", plan=p1)
        r1 = corrector.correct(ci1)
        r2 = corrector.correct(ci2)
        assert r1.status == r2.status == CorrectionStatus.CORRECTED

    def test_p20_async_wrapper_matches_sync(self, validator, corrector):
        import asyncio

        plan = make_folder_selection(registry_version="v0-stale")
        _, _, corr_input = build_validated_bundle(validator=validator, plan=plan)
        r_sync = corrector.correct(corr_input)
        r_async = asyncio.run(corrector.acorrect(corr_input))
        assert r_sync.status == r_async.status
        assert r_sync.final_plan_digest == r_async.final_plan_digest
