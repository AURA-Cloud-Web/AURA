"""Node 11 Stages 11.1-11.6: Inventory, Classification, Evidence, Ranking, Materiality/Risk, Decision Policy & Reconciliation."""
from __future__ import annotations

import pytest

from pipeline.ambiguity.candidate_resolution import apply_bounded_joint_resolution, assess_candidates
from pipeline.ambiguity.decision_policy import decide_single_ambiguity
from pipeline.ambiguity.dependency_status import compute_requirement_statuses
from pipeline.ambiguity.evidence import collect_authorized_evidence
from pipeline.ambiguity.inventory import build_ambiguity_inventory, classify_ambiguity_type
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
from pipeline.understanding.node10_entities.candidate_lookup import AuthorizedEntityIndex, EntityRecord
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AmbiguityRecord,
    AuthorizationScope,
    DependencyEdge,
    EntityMention,
    HistoryMessage,
    InformationRequirement,
    OutputVariable,
    ReferenceBinding,
    RequestedAttribute,
    ResolutionStatus,
    ScopedConstraint,
    VariableBinding,
)

from .conftest import make_input, make_understanding


class TestStages111And112InventoryAndTaxonomy:
    def test_clean_unambiguous_query_returns_empty_inventory(self):
        und = make_understanding(
            "What are the credits of IT227?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="IT227", normalized_form="IT227", entity_type="COURSE",
                    canonical_id="IT227", resolution_status=ResolutionStatus.RESOLVED,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        assert build_ambiguity_inventory(make_input(und)) == ()

    def test_inventory_dedup_invalid_structure_pronoun_unknown_multihop_offering_and_contradiction(self):
        # 1. Deduplicates same mention across rewrite and extraction
        und_dup = make_understanding(
            "Who is AM?",
            ambiguities=(AmbiguityRecord(ambiguity_id="AMB_1", stage="node8_rewrite", kind="entity_abbreviation", mention="AM", candidates=("Amit Mankodi", "Arpit Mehta"), parent_question_id="Q1", subquery_id="R1"),),
            mentions=(EntityMention(id="E1", surface_form="AM", normalized_form="AM", entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS, candidate_ids=("faculty:amit_mankodi", "faculty:arpit_mehta"), parent_question_refs=("Q1",), subquery_refs=("R1",)),),
        )
        am_recs = [r for r in build_ambiguity_inventory(make_input(und_dup)) if r.normalized_mention == "am"]
        assert len(am_recs) == 1 and am_recs[0].ambiguity_type == AmbiguityType.FACULTY_IDENTITY

        # 2. Invalid upstream structure
        assert any(r.condition == UnresolvedCondition.INVALID_UPSTREAM_STRUCTURE for r in build_ambiguity_inventory(make_input(make_understanding("Compare A and B", structural_valid=False))))

        # 3. Unresolved pronoun reference
        inv_pro = build_ambiguity_inventory(make_input(make_understanding("What is his email?", unresolved_references=(ReferenceBinding(reference_id="REF1", mention="his", reference_kind="pronoun", expected_entity_type="FACULTY", status=ResolutionStatus.UNRESOLVED, parent_question_id="Q1"),))))
        assert len(inv_pro) == 1 and inv_pro[0].ambiguity_type == AmbiguityType.REFERENTIAL

        # 4. Unknown entity condition
        inv_unk = build_ambiguity_inventory(make_input(make_understanding("Tell me about Prof. Zyxwvut", mentions=(EntityMention(id="E1", surface_form="Prof. Zyxwvut", normalized_form="zyxwvut", entity_type="FACULTY", resolution_status=ResolutionStatus.UNRESOLVED, parent_question_refs=("Q1",), subquery_refs=("R1",)),), unknown_mention_ids=("E1",))))
        assert len(inv_unk) == 1 and inv_unk[0].condition == UnresolvedCondition.UNKNOWN_ENTITY

        # 5. Deferred retrieval dependency in multi-hop
        r1 = InformationRequirement(id="R1", parent_question_id="Q1", query="Who teaches IT227?", operation="IDENTIFY", produces=(OutputVariable(name="instructor", value_type="entity"),))
        r2 = InformationRequirement(id="R2", parent_question_id="Q1", query="What is $R1.instructor office room?", operation="RETRIEVE", depends_on=("R1",), bindings=(VariableBinding(target_field="subject", producer_requirement_id="R1", variable_name="instructor"),))
        inv_dep = build_ambiguity_inventory(make_input(make_understanding("Office room?", requirements=(r1, r2), dependency_edges=(DependencyEdge(source_id="R1", target_id="R2"),), mentions=(EntityMention(id="E1", surface_form="$R1.instructor", normalized_form="$R1.instructor", entity_type="FACULTY", resolution_status=ResolutionStatus.DEFERRED, parent_question_refs=("Q1",), subquery_refs=("R2",)),))))
        assert any(r.condition == UnresolvedCondition.DEFERRED_RETRIEVAL_DEPENDENCY for r in inv_dep)

        # 6. Course offering ambiguity flag
        inv_off = build_ambiguity_inventory(make_input(make_understanding("Grading policy for IT227?", mentions=(EntityMention(id="E1", surface_form="IT227", normalized_form="IT227", entity_type="COURSE", canonical_id="IT227", resolution_status=ResolutionStatus.RESOLVED, offering_ambiguous=True, parent_question_refs=("Q1",), subquery_refs=("R1",)),), requested_attributes=(RequestedAttribute(attribute_id="A1", name="grading_policy", surface_form="grading policy", target_entity_ids=("E1",), subquery_refs=("R1",), parent_question_refs=("Q1",)),))))
        assert len(inv_off) == 1 and inv_off[0].ambiguity_type == AmbiguityType.COURSE_OFFERING and "grading_policy" in inv_off[0].requested_attributes

        # 7. Source contradiction & missing required user info
        inv_sc = build_ambiguity_inventory(make_input(make_understanding("Graduation reqs?", ambiguities=(AmbiguityRecord(ambiguity_id="AMB_CONF", stage="node7_followup", kind="conflicting_context", mention="programme", candidates=("B.Tech ICT", "M.Tech ICT"), reason="conflict", parent_question_id="Q1", subquery_id="R1"), AmbiguityRecord(ambiguity_id="AMB_MISS", stage="node8_rewrite", kind="missing_required_field", mention="admission_batch", reason="missing", parent_question_id="Q1", subquery_id="R1")))))
        conds = {r.condition for r in inv_sc}
        assert {UnresolvedCondition.SOURCE_CONTRADICTION, UnresolvedCondition.MISSING_REQUIRED_USER_INFORMATION} <= conds

    @pytest.mark.parametrize(
        "kind,entity_type,mention,expected",
        [
            ("pronoun", None, "he", AmbiguityType.REFERENTIAL),
            ("entity_abbreviation", "FACULTY", "AM", AmbiguityType.FACULTY_IDENTITY),
            ("entity_abbreviation", "COURSE", "ML", AmbiguityType.COURSE_IDENTITY),
            ("course_offering", "COURSE_OFFERING", "IT227", AmbiguityType.COURSE_OFFERING),
            ("scope", "PROGRAMME", "programme", AmbiguityType.PROGRAMME),
            ("specialization", "SPECIALIZATION", "CS specialization", AmbiguityType.SPECIALIZATION),
            ("academic_year", "ACADEMIC_YEAR", "academic year", AmbiguityType.ACADEMIC_YEAR),
            ("admission_batch", "ADMISSION_BATCH", "2023 batch", AmbiguityType.ADMISSION_BATCH),
            ("semester", "SEMESTER", "semester", AmbiguityType.SEMESTER),
            ("temporal", "TEMPORAL", "last year", AmbiguityType.TEMPORAL),
            ("policy_version", "POLICY", "attendance policy", AmbiguityType.POLICY_VERSION),
            ("policy_applicability", "POLICY", "policy applicability", AmbiguityType.POLICY_APPLICABILITY),
            ("attribute", None, "attribute", AmbiguityType.ATTRIBUTE),
            ("relationship", None, "teaches", AmbiguityType.RELATIONSHIP),
            ("constraint_scope", None, "only", AmbiguityType.CONSTRAINT_SCOPE),
            ("result_set", None, "those courses", AmbiguityType.RESULT_SET),
            ("comparison_target", None, "compare", AmbiguityType.COMPARISON_TARGET),
            ("output_target", None, "format", AmbiguityType.OUTPUT_TARGET),
            ("missing_required_field", None, "roll_number", AmbiguityType.MISSING_REQUIRED_FIELD),
            ("conflicting_context", None, "conflict", AmbiguityType.CONFLICTING_CONTEXT),
            ("completely_unrecognized_xyz", None, "xyz", AmbiguityType.UNKNOWN),
        ],
    )
    def test_all_21_ambiguity_types_classified(self, kind, entity_type, mention, expected):
        assert classify_ambiguity_type(kind=kind, entity_type=entity_type, mention=mention) == expected


class TestStages113And114EvidenceRankingAndConstraints:
    def test_rbac_hides_restricted_from_student_and_exposes_to_superadmin(self, sample_entity_index):
        und = make_understanding("Who is AM?")
        amb = InventoryAmbiguityRecord(ambiguity_id="AMB1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.FACULTY_IDENTITY, mention="AM", normalized_mention="am")

        b_stu = collect_authorized_evidence(amb, make_input(und, auth_scope=AuthorizationScope(effective_role="student", allowed_roles=("public", "student"), user_id="202301001", thread_id="t1", authenticated=True)), entity_index=sample_entity_index)
        names_stu = {c.canonical_name for c in b_stu.candidates}
        assert {"Amit Mankodi", "Arpit Mehta"} <= names_stu and "Arjun Malhotra" not in names_stu

        b_adm = collect_authorized_evidence(amb, make_input(und, auth_scope=AuthorizationScope(effective_role="superadmin", allowed_roles=("public", "student", "faculty", "superadmin", "dean_academic"), user_id="admin1", thread_id="t1", authenticated=True)), entity_index=sample_entity_index)
        assert "Arjun Malhotra" in {c.canonical_name for c in b_adm.candidates}

    def test_budget_truncation_initials_open_world_joint_resolution_and_history_boost(self, sample_entity_index, initials_choices):
        # 1. Budget truncation
        idx_many = AuthorizedEntityIndex.from_records([EntityRecord(canonical_id=f"course:ML{i}", entity_type="COURSE", canonical_name=f"ML{i}", aliases=("ML", "Machine Learning"), authorization_scope=("public",)) for i in range(10)])
        amb_ml = InventoryAmbiguityRecord(ambiguity_id="AMB1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.COURSE_IDENTITY, mention="ML", normalized_mention="ml")
        inp_trunc = make_input(make_understanding("Syllabus of ML"), budget=ResolutionBudget_helper(3))
        b_trunc = collect_authorized_evidence(amb_ml, inp_trunc, entity_index=idx_many)
        assert b_trunc.truncated and len(b_trunc.candidates) <= 3 and assess_candidates(amb_ml, b_trunc, inp_trunc).coverage == CandidateCoverage.INCOMPLETE_CANDIDATE_SET

        # 2. Initials choices
        amb_pm = InventoryAmbiguityRecord(ambiguity_id="AMB1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.FACULTY_IDENTITY, mention="PM", normalized_mention="pm")
        assert any(c.canonical_name == "Prasenjit Majumder" for c in collect_authorized_evidence(amb_pm, make_input(make_understanding("What is PM's office?"), faculty_initials_choices=initials_choices), entity_index=sample_entity_index).candidates)

        # 3. Missing metadata is UNKNOWN, never INCOMPATIBLE; single fuzzy match is SINGLE_KNOWN_CANDIDATE
        idx_ow = AuthorizedEntityIndex.from_records([
            EntityRecord(canonical_id="IT441", entity_type="COURSE", canonical_name="IT441", aliases=("ML", "Machine Learning"), authorization_scope=("public",), metadata={}),
            EntityRecord(canonical_id="CS612", entity_type="COURSE", canonical_name="CS612", aliases=("ML", "Machine Learning"), authorization_scope=("public",), metadata={"programme": "M.Tech ICT"}),
        ])
        inp_ow = make_input(make_understanding("ML syllabus for B.Tech ICT?"), academic_scope=AcademicScopeSnapshot(programme_id="B.Tech ICT", server_verified=True))
        ass_ow = assess_candidates(amb_ml, collect_authorized_evidence(amb_ml, inp_ow, entity_index=idx_ow), inp_ow)
        by_id = {c.candidate_id: c for c in ass_ow.candidates}
        assert by_id["IT441"].compatibility != CandidateCompatibility.INCOMPATIBLE and by_id["CS612"].compatibility == CandidateCompatibility.INCOMPATIBLE

        idx_fuzzy = AuthorizedEntityIndex.from_records([EntityRecord(canonical_id="faculty:single_fuzzy", entity_type="FACULTY", canonical_name="Rameshwar Patel", aliases=(), authorization_scope=("public",))])
        amb_ram = InventoryAmbiguityRecord(ambiguity_id="AMB1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.FACULTY_IDENTITY, mention="Rameshwar", normalized_mention="rameshwar")
        inp_ram = make_input(make_understanding("Who is Rameshwar?"))
        assert assess_candidates(amb_ram, collect_authorized_evidence(amb_ram, inp_ram, entity_index=idx_fuzzy), inp_ram).coverage == CandidateCoverage.SINGLE_KNOWN_CANDIDATE

        # 4. Bounded joint resolution + prior turn boost
        inp_j = make_input(make_understanding("What is AM's grading policy for IT227?"))
        amb_fac = InventoryAmbiguityRecord(ambiguity_id="AMB_FAC", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.FACULTY_IDENTITY, mention="AM", normalized_mention="am", parent_question_id="Q1", subquery_ids=("R1",))
        amb_off = InventoryAmbiguityRecord(ambiguity_id="AMB_OFF", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.COURSE_OFFERING, mention="IT227", normalized_mention="it227", parent_question_id="Q1", subquery_ids=("R1",))
        joint = apply_bounded_joint_resolution((amb_fac, amb_off), {a.ambiguity_id: assess_candidates(a, collect_authorized_evidence(a, inp_j, entity_index=sample_entity_index), inp_j) for a in (amb_fac, amb_off)}, inp_j)
        assert joint["AMB_FAC"].joint_constrained and joint["AMB_FAC"].compatible_candidates[0].canonical_name == "Amit Mankodi"
        assert joint["AMB_OFF"].compatible_candidates[0].metadata.get("instructor") == "Amit Mankodi"

        inp_hist = make_input(make_understanding("What is AM's office room?"), selected_history=(HistoryMessage(turn_id="T1", turn_index=0, role="user", content="Tell me about Prof. Amit Mankodi's research in ICT"),))
        ass_h = assess_candidates(amb_fac, collect_authorized_evidence(amb_fac, inp_hist, entity_index=sample_entity_index), inp_hist)
        assert ass_h.compatible_candidates[0].canonical_name == "Amit Mankodi" and ass_h.score_margin > 0.15

    def test_hard_constraints_scope_evidence_and_empty_index_branches(self):
        idx = AuthorizedEntityIndex.from_records([
            EntityRecord(canonical_id="IT227_2025_A", entity_type="COURSE_OFFERING", canonical_name="IT227 (2025-26, Autumn, Prof. Amit Mankodi)", aliases=("IT227",), authorization_scope=("public",), metadata={"academic_year": "2025-26", "semester": "Autumn", "programme": "B.Tech ICT", "instructor": "Amit Mankodi"}),
            EntityRecord(canonical_id="IT227_2024_B", entity_type="COURSE_OFFERING", canonical_name="IT227 (2024-25, Winter, Prof. Shruti Bhilare)", aliases=("IT227",), authorization_scope=("public",), metadata={"academic_year": "2024-25", "semester": "Winter", "programme": "M.Tech ICT", "instructor": "Shruti Bhilare"}),
            EntityRecord(canonical_id="IT227_NOMETA", entity_type="COURSE_OFFERING", canonical_name="IT227 (General)", aliases=("IT227",), authorization_scope=("public",), metadata={}),
        ])
        constraints = (
            ScopedConstraint(constraint_id="C1", kind="academic_year", value="2025-26", scope="global"),
            ScopedConstraint(constraint_id="C2", kind="semester", value="Autumn", scope="global"),
            ScopedConstraint(constraint_id="C3", kind="programme", value="B.Tech ICT", scope="global"),
            ScopedConstraint(constraint_id="C4", kind="instructor", value="Amit Mankodi", scope="global"),
            ScopedConstraint(constraint_id="C5", kind="exclusion", value="Shruti Bhilare", negated=True, scope="global"),
        )
        und = make_understanding("IT227 syllabus by Amit Mankodi for Autumn 2025-26?")
        und = und.model_copy(update={"decomposition": und.decomposition.model_copy(update={"constraints": constraints})})
        inp = make_input(und, thread_summary="Earlier we discussed IT227 (2025-26, Autumn, Prof. Amit Mankodi).", academic_scope=AcademicScopeSnapshot(programme_id="B.Tech ICT", branch_id="ICT", current_semester=5, admission_year=2025, server_verified=True))
        amb = InventoryAmbiguityRecord(ambiguity_id="AMB1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.COURSE_OFFERING, mention="IT227", normalized_mention="it227")
        ass = assess_candidates(amb, collect_authorized_evidence(amb, inp, entity_index=idx), inp)
        by_id = {c.candidate_id: c for c in ass.candidates}
        assert by_id["IT227_2025_A"].compatibility == CandidateCompatibility.COMPATIBLE
        assert by_id["IT227_2024_B"].compatibility == CandidateCompatibility.INCOMPATIBLE
        assert by_id["IT227_NOMETA"].compatibility == CandidateCompatibility.UNKNOWN

        idx2 = AuthorizedEntityIndex.from_records([EntityRecord(canonical_id="course:CS501", entity_type="COURSE", canonical_name="CS501 ICT Sem 5", aliases=("CS501",), authorization_scope=("public",), metadata={"branch_id": "ICT", "semester": "5", "academic_year": "2023"})])
        amb2 = InventoryAmbiguityRecord(ambiguity_id="AMB1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.COURSE_IDENTITY, mention="CS501", normalized_mention="cs501")
        inp2 = make_input(make_understanding("CS501"), academic_scope=AcademicScopeSnapshot(branch_id="ICT", current_semester=5, admission_year=2023, server_verified=True))
        ev_kinds = {e.evidence_id.split(":")[1] for e in collect_authorized_evidence(amb2, inp2, entity_index=idx2).candidates[0].evidence if e.evidence_id.startswith("scope:")}
        assert {"branch", "sem", "batch"} <= ev_kinds

        b_empty = collect_authorized_evidence(amb2, inp2, entity_index=AuthorizedEntityIndex.from_records([]))
        assert any("entity_index_unavailable" in d for d in b_empty.diagnostics) or not b_empty.candidates


def ResolutionBudget_helper(n: int):
    from pipeline.ambiguity import ResolutionBudget
    return ResolutionBudget(max_candidates_per_ambiguity=n, max_total_candidates=n)


class TestStages115And116PolicyReconciliationAndDAG:
    def test_materiality_and_all_five_risk_tiers(self):
        und = make_understanding("Check attendance policy")
        amb_off = InventoryAmbiguityRecord(ambiguity_id="A2", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.COURSE_OFFERING, mention="IT227", normalized_mention="it227", requested_attributes=("credits",))
        amb_grd = InventoryAmbiguityRecord(ambiguity_id="A3", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.COURSE_OFFERING, mention="IT227", normalized_mention="it227", requested_attributes=("grading_policy",))
        ass = CandidateSetAssessment(ambiguity_id="A", coverage=CandidateCoverage.MULTIPLE_CANDIDATES)
        assert assess_materiality(amb_off, ass, make_input(und)) == Materiality.NON_MATERIAL
        assert assess_materiality(amb_grd, ass, make_input(und)) == Materiality.MATERIAL

        amb_pol = InventoryAmbiguityRecord(ambiguity_id="A1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.POLICY_VERSION, mention="attendance policy", normalized_mention="attendance policy")
        assert assess_risk(amb_pol, Materiality.MATERIAL, make_input(und)) == ResolutionRisk.HIGH
        assert assess_risk(amb_pol, Materiality.MATERIAL, make_input(und, auth_scope=AuthorizationScope(effective_role="student", allowed_roles=("public", "student"), privacy_status="blocked"))) == ResolutionRisk.SECURITY_SENSITIVE
        assert assess_risk(amb_pol, Materiality.MATERIAL, make_input(make_understanding("Sync calendar"), folder_plan={"intent": "calendar"})) == ResolutionRisk.ACTION_SENSITIVE
        assert assess_risk(amb_off, Materiality.NON_MATERIAL, make_input(und)) == ResolutionRisk.LOW

    def test_decision_policy_precedences_and_reconciliation(self):
        # Precedence 1: calendar & campus_pulse delegation
        assert decide_single_ambiguity(InventoryAmbiguityRecord(ambiguity_id="A1", source_stage="node8", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.TEMPORAL, mention="tomorrow", normalized_mention="tomorrow"), CandidateSetAssessment(ambiguity_id="A1"), Materiality.MATERIAL, ResolutionRisk.ACTION_SENSITIVE, make_input(make_understanding("Reschedule"), folder_plan={"intent": "calendar"})).delegated_domain == "calendar_timetable"
        assert decide_single_ambiguity(InventoryAmbiguityRecord(ambiguity_id="A1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.COURSE_OFFERING, mention="IT227", normalized_mention="it227"), CandidateSetAssessment(ambiguity_id="A1"), Materiality.MATERIAL, ResolutionRisk.MODERATE, make_input(make_understanding("Reviews"), folder_plan={"intent": "pulse_query"})).delegated_domain == "campus_pulse"

        # Precedence 3-5
        assert decide_single_ambiguity(InventoryAmbiguityRecord(ambiguity_id="A1", source_stage="node9", condition=UnresolvedCondition.DEFERRED_RETRIEVAL_DEPENDENCY, ambiguity_type=AmbiguityType.FACULTY_IDENTITY, mention="$R1.instructor", normalized_mention="$r1.instructor"), CandidateSetAssessment(ambiguity_id="A1"), Materiality.MATERIAL, ResolutionRisk.LOW, make_input(make_understanding("Office?"))).decision == ResolutionDecision.DEFER_TO_RETRIEVAL
        assert decide_single_ambiguity(InventoryAmbiguityRecord(ambiguity_id="A1", source_stage="node10", condition=UnresolvedCondition.UNKNOWN_ENTITY, ambiguity_type=AmbiguityType.FACULTY_IDENTITY, mention="Prof. Z", normalized_mention="z"), CandidateSetAssessment(ambiguity_id="A1"), Materiality.UNKNOWN, ResolutionRisk.LOW, make_input(make_understanding("Prof Z"))).decision == ResolutionDecision.DEFER_TO_RETRIEVAL
        assert decide_single_ambiguity(InventoryAmbiguityRecord(ambiguity_id="A1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.COURSE_OFFERING, mention="IT227", normalized_mention="it227", requested_attributes=("credits",)), CandidateSetAssessment(ambiguity_id="A1"), Materiality.NON_MATERIAL, ResolutionRisk.LOW, make_input(make_understanding("Credits"))).decision == ResolutionDecision.PROCEED_UNCHANGED

        # Precedence 6: AUTO_RESOLVE
        cand_pm = RankedCandidate(candidate_id="faculty:prasenjit_majumder", entity_type="FACULTY", canonical_name="Prasenjit Majumder", compatibility=CandidateCompatibility.COMPATIBLE, score=0.95, evidence_tier=2)
        rec6 = decide_single_ambiguity(InventoryAmbiguityRecord(ambiguity_id="A1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.FACULTY_IDENTITY, mention="PM", normalized_mention="pm", subquery_ids=("R1",)), CandidateSetAssessment(ambiguity_id="A1", candidates=(cand_pm,), compatible_candidates=(cand_pm,), coverage=CandidateCoverage.VERIFIED_UNIQUE_MATCH, top_score=0.95, second_score=0.0, score_margin=0.95), Materiality.MATERIAL, ResolutionRisk.LOW, make_input(make_understanding("PM office")))
        assert rec6.decision == ResolutionDecision.AUTO_RESOLVE and rec6.selected_candidate.canonical_name == "Prasenjit Majumder"

        # Precedence 7: ASSUME_WITH_DISCLOSURE
        c1, c2 = RankedCandidate(candidate_id="prog:btech_ict", entity_type="PROGRAMME", canonical_name="B.Tech ICT", score=0.72, evidence_tier=2), RankedCandidate(candidate_id="prog:mtech_ict", entity_type="PROGRAMME", canonical_name="M.Tech ICT", score=0.60, evidence_tier=4)
        rec7 = decide_single_ambiguity(InventoryAmbiguityRecord(ambiguity_id="A1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.PROGRAMME, mention="programme", normalized_mention="programme", subquery_ids=("R1",)), CandidateSetAssessment(ambiguity_id="A1", candidates=(c1, c2), compatible_candidates=(c1, c2), coverage=CandidateCoverage.MULTIPLE_CANDIDATES, top_score=0.72, second_score=0.60, score_margin=0.12), Materiality.MATERIAL, ResolutionRisk.LOW, make_input(make_understanding("Electives"), academic_scope=AcademicScopeSnapshot(programme_id="B.Tech ICT", server_verified=True)))
        assert rec7.decision == ResolutionDecision.ASSUME_WITH_DISCLOSURE and "B.Tech ICT" in rec7.assumption.disclosure_text

        # Precedence 8-9: PRESERVE_MULTIPLE & ASK_CLARIFICATION
        o1, o2 = RankedCandidate(candidate_id="IT227:AM", entity_type="COURSE_OFFERING", canonical_name="IT227 (AM)", score=0.65, evidence_tier=4), RankedCandidate(candidate_id="IT227:SB", entity_type="COURSE_OFFERING", canonical_name="IT227 (SB)", score=0.65, evidence_tier=4)
        assert decide_single_ambiguity(InventoryAmbiguityRecord(ambiguity_id="A1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.COURSE_OFFERING, mention="IT227", normalized_mention="it227", requested_attributes=("syllabus",), subquery_ids=("R1",)), CandidateSetAssessment(ambiguity_id="A1", candidates=(o1, o2), compatible_candidates=(o1, o2), coverage=CandidateCoverage.MULTIPLE_CANDIDATES, top_score=0.65, second_score=0.65), Materiality.MATERIAL, ResolutionRisk.LOW, make_input(make_understanding("IT227"))).decision == ResolutionDecision.PRESERVE_MULTIPLE
        assert decide_single_ambiguity(InventoryAmbiguityRecord(ambiguity_id="A1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.POLICY_VERSION, mention="attendance policy", normalized_mention="attendance policy"), CandidateSetAssessment(ambiguity_id="A1", candidates=(o1, o2), compatible_candidates=(o1, o2), coverage=CandidateCoverage.MULTIPLE_CANDIDATES, top_score=0.65, second_score=0.65), Materiality.MATERIAL, ResolutionRisk.HIGH, make_input(make_understanding("Policy"))).decision == ResolutionDecision.ASK_CLARIFICATION

        # Immutable reconciliation + BIND_REFERENCE + PRESERVE_CANDIDATES
        und_r = make_understanding(
            "What is his syllabus for IT227?",
            unresolved_references=(ReferenceBinding(reference_id="REF1", mention="his", reference_kind="pronoun", expected_entity_type="FACULTY", status=ResolutionStatus.UNRESOLVED, parent_question_id="Q1"),),
            mentions=(EntityMention(id="E1", surface_form="IT227", normalized_form="IT227", entity_type="COURSE", resolution_status=ResolutionStatus.AMBIGUOUS, parent_question_refs=("Q1",), subquery_refs=("R1",)),),
        )
        orig_dump = und_r.model_dump()
        reconciled, diags = reconcile_understanding(
            und_r,
            (
                ResolutionPatch(patch_id="P1", ambiguity_id="AMB1", operation=PatchOperation.BIND_REFERENCE, target_kind="reference", target_id="REF1", parent_question_id="Q1", subquery_ids=("R1",), previous_value="his", resolved_value="Amit Mankodi", resolved_canonical_id="faculty:amit_mankodi"),
                ResolutionPatch(patch_id="P2", ambiguity_id="AMB2", operation=PatchOperation.PRESERVE_CANDIDATES, target_kind="entity_mention", target_id="E1", parent_question_id="Q1", subquery_ids=("R1",), previous_value="IT227", preserved_candidates=("IT227_A", "IT227_B")),
            ),
        )
        assert und_r.model_dump() == orig_dump
        assert "Amit Mankodi" in reconciled.rewrite.standalone_query and not reconciled.rewrite.unresolved_references
        assert reconciled.extraction.mentions[0].candidate_ids == ("IT227_A", "IT227_B") and any("applied_patches:2" in d for d in diags)

    def test_dag_dependency_propagation_and_partial_continue(self):
        r1 = InformationRequirement(id="R1", parent_question_id="Q1", query="Who is AM?")
        r2 = InformationRequirement(id="R2", parent_question_id="Q1", query="What courses does $R1 teach?", depends_on=("R1",))
        und_dag = make_understanding("What courses does AM teach?", requirements=(r1, r2), dependency_edges=(DependencyEdge(source_id="R1", target_id="R2"),))
        amb = InventoryAmbiguityRecord(ambiguity_id="A1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.FACULTY_IDENTITY, mention="AM", normalized_mention="am", subquery_ids=("R1",))
        rec = ResolutionRecord(ambiguity_id="A1", ambiguity=amb, assessment=CandidateSetAssessment(ambiguity_id="A1"), materiality=Materiality.MATERIAL, risk=ResolutionRisk.MODERATE, decision=ResolutionDecision.ASK_CLARIFICATION)
        req_res, overall, _, _ = compute_requirement_statuses(make_input(und_dag), und_dag, (rec,))
        by_id = {r.requirement_id: r for r in req_res}
        assert by_id["R1"].status == RequirementStatus.BLOCKED_BY_AMBIGUITY and by_id["R2"].status == RequirementStatus.BLOCKED_BY_DEPENDENCY and overall == ResolutionDecision.ASK_CLARIFICATION

        und_pc = make_understanding("Library hours and AM office?", requirements=(InformationRequirement(id="R1", parent_question_id="Q1", query="Library hours?"), InformationRequirement(id="R2", parent_question_id="Q2", query="AM office?")))
        amb2 = InventoryAmbiguityRecord(ambiguity_id="A1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY, ambiguity_type=AmbiguityType.FACULTY_IDENTITY, mention="AM", normalized_mention="am", parent_question_id="Q2", subquery_ids=("R2",))
        rec2 = ResolutionRecord(ambiguity_id="A1", ambiguity=amb2, assessment=CandidateSetAssessment(ambiguity_id="A1"), materiality=Materiality.MATERIAL, risk=ResolutionRisk.MODERATE, decision=ResolutionDecision.ASK_CLARIFICATION)
        req_res2, overall2, _, _ = compute_requirement_statuses(make_input(und_pc), und_pc, (rec2,))
        by_id2 = {r.requirement_id: r for r in req_res2}
        assert by_id2["R1"].status == RequirementStatus.READY and by_id2["R2"].status == RequirementStatus.BLOCKED_BY_AMBIGUITY and overall2 == ResolutionDecision.PARTIAL_CONTINUE
