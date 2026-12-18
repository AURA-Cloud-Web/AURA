"""Tests for Stage 11.5 (Materiality & Risk), Stage 11.6 (10-Step Decision Policy), Reconciliation & DAG Status."""
from __future__ import annotations

from pipeline.ambiguity.decision_policy import decide_single_ambiguity
from pipeline.ambiguity.dependency_status import compute_requirement_statuses
from pipeline.ambiguity.materiality_risk import assess_materiality, assess_risk
from pipeline.ambiguity.reconciliation import reconcile_understanding
from pipeline.ambiguity.schemas import (
    AmbiguityType,
    CandidateCompatibility,
    CandidateCoverage,
    CandidateSetAssessment,
    InventoryAmbiguityRecord,
    Materiality,
    PatchOperation,
    RankedCandidate,
    RequirementStatus,
    ResolutionDecision,
    ResolutionPatch,
    ResolutionRecord,
    ResolutionRisk,
    UnresolvedCondition,
)
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    DependencyEdge,
    InformationRequirement,
)

from .conftest import make_input, make_understanding


class TestStage115MaterialityAndRisk:
    def test_course_credits_across_offerings_is_non_material(self):
        und = make_understanding("How many credits is IT227?")
        inp = make_input(und)
        amb = InventoryAmbiguityRecord(
            ambiguity_id="AMB1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.COURSE_OFFERING,
            mention="IT227",
            normalized_mention="it227",
            requested_attributes=("credits",),
        )
        ass = CandidateSetAssessment(
            ambiguity_id="AMB1",
            coverage=CandidateCoverage.MULTIPLE_CANDIDATES,
        )
        assert assess_materiality(amb, ass, inp) == Materiality.NON_MATERIAL

    def test_course_grading_policy_across_offerings_is_material(self):
        und = make_understanding("What is the grading policy for IT227?")
        inp = make_input(und)
        amb = InventoryAmbiguityRecord(
            ambiguity_id="AMB1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.COURSE_OFFERING,
            mention="IT227",
            normalized_mention="it227",
            requested_attributes=("grading_policy",),
        )
        ass = CandidateSetAssessment(
            ambiguity_id="AMB1",
            coverage=CandidateCoverage.MULTIPLE_CANDIDATES,
        )
        assert assess_materiality(amb, ass, inp) == Materiality.MATERIAL

    def test_risk_levels_cover_all_five_tiers(self):
        und = make_understanding("Check attendance policy")
        amb_policy = InventoryAmbiguityRecord(
            ambiguity_id="A1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.POLICY_VERSION,
            mention="attendance policy",
            normalized_mention="attendance policy",
        )
        assert assess_risk(amb_policy, Materiality.MATERIAL, make_input(und)) == ResolutionRisk.HIGH

        # Security sensitive when privacy_status != clear
        inp_priv = make_input(
            und,
            auth_scope=AuthorizationScope(
                effective_role="student",
                allowed_roles=("public", "student"),
                privacy_status="blocked",
            ),
        )
        assert assess_risk(amb_policy, Materiality.MATERIAL, inp_priv) == ResolutionRisk.SECURITY_SENSITIVE

        # Action sensitive when calendar/action intent
        und_act = make_understanding("Sync my timetable to Google Calendar")
        inp_act = make_input(und_act, folder_plan={"intent": "calendar"})
        assert assess_risk(amb_policy, Materiality.MATERIAL, inp_act) == ResolutionRisk.ACTION_SENSITIVE

        # Non-material -> LOW
        amb_off = InventoryAmbiguityRecord(
            ambiguity_id="A2",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.COURSE_OFFERING,
            mention="IT227",
            normalized_mention="it227",
            requested_attributes=("credits",),
        )
        assert assess_risk(amb_off, Materiality.NON_MATERIAL, make_input(und)) == ResolutionRisk.LOW


class TestStage116DecisionPolicy:
    def test_precedence_1_delegate_calendar_domain(self):
        und = make_understanding("Reschedule my class on Google Calendar")
        inp = make_input(und, folder_plan={"intent": "calendar"})
        amb = InventoryAmbiguityRecord(
            ambiguity_id="A1",
            source_stage="node8",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.TEMPORAL,
            mention="tomorrow",
            normalized_mention="tomorrow",
        )
        rec = decide_single_ambiguity(amb, CandidateSetAssessment(ambiguity_id="A1"), Materiality.MATERIAL, ResolutionRisk.ACTION_SENSITIVE, inp)
        assert rec.decision == ResolutionDecision.DELEGATE_DOMAIN
        assert rec.delegated_domain == "calendar_timetable"

    def test_precedence_1_delegate_campus_pulse_domain(self):
        und = make_understanding("Show student reviews for IT227 on Campus Pulse")
        inp = make_input(und, folder_plan={"intent": "pulse_query"})
        amb = InventoryAmbiguityRecord(
            ambiguity_id="A1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.COURSE_OFFERING,
            mention="IT227",
            normalized_mention="it227",
        )
        rec = decide_single_ambiguity(amb, CandidateSetAssessment(ambiguity_id="A1"), Materiality.MATERIAL, ResolutionRisk.MODERATE, inp)
        assert rec.decision == ResolutionDecision.DELEGATE_DOMAIN
        assert rec.delegated_domain == "campus_pulse"

    def test_precedence_3_deferred_retrieval_dependency(self):
        und = make_understanding("What is the office of the professor who teaches IT227?")
        inp = make_input(und)
        amb = InventoryAmbiguityRecord(
            ambiguity_id="A1",
            source_stage="node9",
            condition=UnresolvedCondition.DEFERRED_RETRIEVAL_DEPENDENCY,
            ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
            mention="$R1.instructor",
            normalized_mention="$r1.instructor",
        )
        rec = decide_single_ambiguity(amb, CandidateSetAssessment(ambiguity_id="A1"), Materiality.MATERIAL, ResolutionRisk.LOW, inp)
        assert rec.decision == ResolutionDecision.DEFER_TO_RETRIEVAL

    def test_precedence_4_unknown_entity_defers_for_low_risk(self):
        und = make_understanding("Tell me about Prof. Zyxwvut")
        inp = make_input(und)
        amb = InventoryAmbiguityRecord(
            ambiguity_id="A1",
            source_stage="node10",
            condition=UnresolvedCondition.UNKNOWN_ENTITY,
            ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
            mention="Prof. Zyxwvut",
            normalized_mention="zyxwvut",
        )
        rec = decide_single_ambiguity(amb, CandidateSetAssessment(ambiguity_id="A1"), Materiality.UNKNOWN, ResolutionRisk.LOW, inp)
        assert rec.decision == ResolutionDecision.DEFER_TO_RETRIEVAL

    def test_precedence_5_non_material_proceeds_unchanged(self):
        und = make_understanding("How many credits is IT227?")
        inp = make_input(und)
        amb = InventoryAmbiguityRecord(
            ambiguity_id="A1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.COURSE_OFFERING,
            mention="IT227",
            normalized_mention="it227",
            requested_attributes=("credits",),
        )
        rec = decide_single_ambiguity(amb, CandidateSetAssessment(ambiguity_id="A1"), Materiality.NON_MATERIAL, ResolutionRisk.LOW, inp)
        assert rec.decision == ResolutionDecision.PROCEED_UNCHANGED

    def test_precedence_6_auto_resolve_with_verified_unique_and_strong_score(self):
        und = make_understanding("What is PM's office?")
        inp = make_input(und)
        amb = InventoryAmbiguityRecord(
            ambiguity_id="A1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
            mention="PM",
            normalized_mention="pm",
            subquery_ids=("R1",),
        )
        cand = RankedCandidate(
            candidate_id="faculty:prasenjit_majumder",
            entity_type="FACULTY",
            canonical_name="Prasenjit Majumder",
            compatibility=CandidateCompatibility.COMPATIBLE,
            score=0.95,
            evidence_tier=2,
        )
        ass = CandidateSetAssessment(
            ambiguity_id="A1",
            candidates=(cand,),
            compatible_candidates=(cand,),
            coverage=CandidateCoverage.VERIFIED_UNIQUE_MATCH,
            top_score=0.95,
            second_score=0.0,
            score_margin=0.95,
        )
        rec = decide_single_ambiguity(amb, ass, Materiality.MATERIAL, ResolutionRisk.LOW, inp)
        assert rec.decision == ResolutionDecision.AUTO_RESOLVE
        assert rec.selected_candidate.canonical_name == "Prasenjit Majumder"
        assert len(rec.patches) == 1

    def test_precedence_7_assume_with_disclosure_for_verified_academic_scope(self):
        und = make_understanding("What are the elective credits required?")
        inp = make_input(
            und,
            academic_scope=AcademicScopeSnapshot(programme_id="B.Tech ICT", server_verified=True),
        )
        amb = InventoryAmbiguityRecord(
            ambiguity_id="A1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.PROGRAMME,
            mention="programme",
            normalized_mention="programme",
            subquery_ids=("R1",),
        )
        c1 = RankedCandidate(
            candidate_id="prog:btech_ict",
            entity_type="PROGRAMME",
            canonical_name="B.Tech ICT",
            score=0.72,
            evidence_tier=2,
        )
        c2 = RankedCandidate(
            candidate_id="prog:mtech_ict",
            entity_type="PROGRAMME",
            canonical_name="M.Tech ICT",
            score=0.60,
            evidence_tier=4,
        )
        ass = CandidateSetAssessment(
            ambiguity_id="A1",
            candidates=(c1, c2),
            compatible_candidates=(c1, c2),
            coverage=CandidateCoverage.MULTIPLE_CANDIDATES,
            top_score=0.72,
            second_score=0.60,
            score_margin=0.12,
        )
        rec = decide_single_ambiguity(amb, ass, Materiality.MATERIAL, ResolutionRisk.LOW, inp)
        assert rec.decision == ResolutionDecision.ASSUME_WITH_DISCLOSURE
        assert rec.assumption is not None
        assert "B.Tech ICT" in rec.assumption.disclosure_text

    def test_precedence_8_preserve_multiple_for_small_low_risk_course_offerings(self):
        und = make_understanding("What is the syllabus for IT227?")
        inp = make_input(und)
        amb = InventoryAmbiguityRecord(
            ambiguity_id="A1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.COURSE_OFFERING,
            mention="IT227",
            normalized_mention="it227",
            requested_attributes=("syllabus",),
            subquery_ids=("R1",),
        )
        c1 = RankedCandidate(candidate_id="IT227:AM", entity_type="COURSE_OFFERING", canonical_name="IT227 (Amit Mankodi)", score=0.65, evidence_tier=4)
        c2 = RankedCandidate(candidate_id="IT227:SB", entity_type="COURSE_OFFERING", canonical_name="IT227 (Shruti Bhilare)", score=0.65, evidence_tier=4)
        ass = CandidateSetAssessment(
            ambiguity_id="A1",
            candidates=(c1, c2),
            compatible_candidates=(c1, c2),
            coverage=CandidateCoverage.MULTIPLE_CANDIDATES,
            top_score=0.65,
            second_score=0.65,
            score_margin=0.0,
        )
        rec = decide_single_ambiguity(amb, ass, Materiality.MATERIAL, ResolutionRisk.LOW, inp)
        assert rec.decision == ResolutionDecision.PRESERVE_MULTIPLE
        assert len(rec.preserved_candidates) == 2

    def test_precedence_9_high_risk_policy_version_asks_clarification(self):
        und = make_understanding("What is the attendance penalty rule?")
        inp = make_input(und)
        amb = InventoryAmbiguityRecord(
            ambiguity_id="A1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.POLICY_VERSION,
            mention="attendance policy",
            normalized_mention="attendance policy",
        )
        c1 = RankedCandidate(candidate_id="p24", entity_type="POLICY", canonical_name="Academic Regulations 2024", score=0.65)
        c2 = RankedCandidate(candidate_id="p26", entity_type="POLICY", canonical_name="Academic Regulations 2026", score=0.65)
        ass = CandidateSetAssessment(
            ambiguity_id="A1",
            candidates=(c1, c2),
            compatible_candidates=(c1, c2),
            coverage=CandidateCoverage.MULTIPLE_CANDIDATES,
            top_score=0.65,
            second_score=0.65,
            score_margin=0.0,
        )
        rec = decide_single_ambiguity(amb, ass, Materiality.MATERIAL, ResolutionRisk.HIGH, inp)
        assert rec.decision == ResolutionDecision.ASK_CLARIFICATION


class TestReconciliationAndDAGStatus:
    def test_reconciliation_is_immutable(self):
        und = make_understanding("What is PM's office?")
        orig_dump = und.model_dump()
        patch = ResolutionPatch(
            patch_id="P1",
            ambiguity_id="A1",
            operation=PatchOperation.SELECT_CANDIDATE,
            target_kind="requirement",
            target_id="R1",
            subquery_ids=("R1",),
            previous_value="PM",
            resolved_value="Prasenjit Majumder",
            resolved_canonical_id="faculty:prasenjit_majumder",
        )
        reconciled, diag = reconcile_understanding(und, (patch,))
        assert und.model_dump() == orig_dump
        assert "Prasenjit Majumder" in reconciled.rewrite.standalone_query
        assert "Prasenjit Majumder" in reconciled.decomposition.requirements[0].query
        assert diag

    def test_dag_dependency_propagation_blocks_downstream_requirement(self):
        r1 = InformationRequirement(id="R1", parent_question_id="Q1", query="Who is AM?")
        r2 = InformationRequirement(id="R2", parent_question_id="Q1", query="What courses does $R1 teach?", depends_on=("R1",))
        und = make_understanding(
            "What courses does AM teach?",
            requirements=(r1, r2),
            dependency_edges=(DependencyEdge(source_id="R1", target_id="R2"),),
        )
        inp = make_input(und)
        amb = InventoryAmbiguityRecord(
            ambiguity_id="A1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
            mention="AM",
            normalized_mention="am",
            subquery_ids=("R1",),
        )
        rec = ResolutionRecord(
            ambiguity_id="A1",
            ambiguity=amb,
            assessment=CandidateSetAssessment(ambiguity_id="A1"),
            materiality=Materiality.MATERIAL,
            risk=ResolutionRisk.MODERATE,
            decision=ResolutionDecision.ASK_CLARIFICATION,
        )
        req_res, overall, _, _ = compute_requirement_statuses(inp, und, (rec,))
        by_id = {r.requirement_id: r for r in req_res}
        assert by_id["R1"].status == RequirementStatus.BLOCKED_BY_AMBIGUITY
        assert by_id["R2"].status == RequirementStatus.BLOCKED_BY_DEPENDENCY
        assert "R1" in by_id["R2"].blocking_dependency_ids
        assert overall == ResolutionDecision.ASK_CLARIFICATION

    def test_compound_query_partial_continue_when_one_ready_one_blocked(self):
        r1 = InformationRequirement(id="R1", parent_question_id="Q1", query="What are the library hours?")
        r2 = InformationRequirement(id="R2", parent_question_id="Q2", query="What is AM's office?")
        und = make_understanding(
            "What are the library hours and what is AM's office?",
            requirements=(r1, r2),
        )
        inp = make_input(und)
        amb = InventoryAmbiguityRecord(
            ambiguity_id="A1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
            mention="AM",
            normalized_mention="am",
            parent_question_id="Q2",
            subquery_ids=("R2",),
        )
        rec = ResolutionRecord(
            ambiguity_id="A1",
            ambiguity=amb,
            assessment=CandidateSetAssessment(ambiguity_id="A1"),
            materiality=Materiality.MATERIAL,
            risk=ResolutionRisk.MODERATE,
            decision=ResolutionDecision.ASK_CLARIFICATION,
        )
        req_res, overall, _, _ = compute_requirement_statuses(inp, und, (rec,))
        by_id = {r.requirement_id: r for r in req_res}
        assert by_id["R1"].status == RequirementStatus.READY
        assert by_id["R2"].status == RequirementStatus.BLOCKED_BY_AMBIGUITY
        assert overall == ResolutionDecision.PARTIAL_CONTINUE
