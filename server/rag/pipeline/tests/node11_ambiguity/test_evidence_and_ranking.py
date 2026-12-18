"""Tests for Stage 11.3 (Authorized Evidence Collection) and Stage 11.4 (Filtering, Ranking & Joint Resolution)."""
from __future__ import annotations

from pipeline.ambiguity.candidate_resolution import (
    apply_bounded_joint_resolution,
    assess_candidates,
)
from pipeline.ambiguity.evidence import collect_authorized_evidence
from pipeline.ambiguity.schemas import (
    AmbiguityType,
    CandidateCompatibility,
    CandidateCoverage,
    InventoryAmbiguityRecord,
    ResolutionBudget,
    UnresolvedCondition,
)
from pipeline.understanding.node10_entities.candidate_lookup import (
    AuthorizedEntityIndex,
    EntityRecord,
)
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    HistoryMessage,
)

from .conftest import make_input, make_understanding


class TestStage113AuthorizedEvidence:
    def test_rbac_hides_unauthorized_candidates_before_visibility(self, sample_entity_index):
        """Public/student user looking up 'AM' must NEVER see superadmin-only Arjun Malhotra."""
        und = make_understanding("Who is AM?")
        inp = make_input(
            und,
            auth_scope=AuthorizationScope(
                effective_role="student",
                allowed_roles=("public", "student"),
                user_id="202301001",
                thread_id="t1",
                authenticated=True,
            ),
        )
        amb = InventoryAmbiguityRecord(
            ambiguity_id="AMB1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
            mention="AM",
            normalized_mention="am",
        )
        bundle = collect_authorized_evidence(amb, inp, entity_index=sample_entity_index)
        names = {c.canonical_name for c in bundle.candidates}
        assert "Amit Mankodi" in names
        assert "Arpit Mehta" in names
        assert "Arjun Malhotra" not in names

    def test_superadmin_can_see_restricted_candidate(self, sample_entity_index):
        und = make_understanding("Who is AM?")
        inp = make_input(
            und,
            auth_scope=AuthorizationScope(
                effective_role="superadmin",
                allowed_roles=("public", "student", "faculty", "superadmin", "dean_academic"),
                user_id="admin1",
                thread_id="t1",
                authenticated=True,
            ),
        )
        amb = InventoryAmbiguityRecord(
            ambiguity_id="AMB1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
            mention="AM",
            normalized_mention="am",
        )
        bundle = collect_authorized_evidence(amb, inp, entity_index=sample_entity_index)
        names = {c.canonical_name for c in bundle.candidates}
        assert "Arjun Malhotra" in names

    def test_budget_truncation_sets_incomplete_candidate_set(self):
        records = [
            EntityRecord(
                canonical_id=f"course:ML{i}",
                entity_type="COURSE",
                canonical_name=f"ML{i}",
                aliases=("ML", "Machine Learning"),
                authorization_scope=("public",),
            )
            for i in range(10)
        ]
        idx = AuthorizedEntityIndex.from_records(records)
        und = make_understanding("Syllabus of ML")
        inp = make_input(
            und,
            budget=ResolutionBudget(max_candidates_per_ambiguity=3, max_total_candidates=3),
        )
        amb = InventoryAmbiguityRecord(
            ambiguity_id="AMB1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.COURSE_IDENTITY,
            mention="ML",
            normalized_mention="ml",
        )
        bundle = collect_authorized_evidence(amb, inp, entity_index=idx)
        assert bundle.truncated is True
        assert len(bundle.candidates) <= 3
        ass = assess_candidates(amb, bundle, inp)
        assert ass.coverage == CandidateCoverage.INCOMPLETE_CANDIDATE_SET

    def test_faculty_initials_choices_evidence_collected(self, sample_entity_index, initials_choices):
        und = make_understanding("What is PM's office?")
        inp = make_input(und, faculty_initials_choices=initials_choices)
        amb = InventoryAmbiguityRecord(
            ambiguity_id="AMB1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
            mention="PM",
            normalized_mention="pm",
        )
        bundle = collect_authorized_evidence(amb, inp, entity_index=sample_entity_index)
        assert any(c.canonical_name == "Prasenjit Majumder" for c in bundle.candidates)


class TestStage114FilteringRankingAndJointResolution:
    def test_missing_metadata_is_unknown_never_incompatible(self):
        """Open-world invariant: a candidate missing programme metadata is UNKNOWN, NOT INCOMPATIBLE."""
        idx = AuthorizedEntityIndex.from_records([
            EntityRecord(
                canonical_id="IT441",
                entity_type="COURSE",
                canonical_name="IT441",
                aliases=("ML", "Machine Learning"),
                authorization_scope=("public",),
                metadata={},  # programme metadata intentionally missing
            ),
            EntityRecord(
                canonical_id="CS612",
                entity_type="COURSE",
                canonical_name="CS612",
                aliases=("ML", "Machine Learning"),
                authorization_scope=("public",),
                metadata={"programme": "M.Tech ICT"},
            ),
        ])
        und = make_understanding("What is the ML syllabus for B.Tech ICT?")
        inp = make_input(
            und,
            academic_scope=AcademicScopeSnapshot(programme_id="B.Tech ICT", server_verified=True),
        )
        amb = InventoryAmbiguityRecord(
            ambiguity_id="AMB1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.COURSE_IDENTITY,
            mention="ML",
            normalized_mention="ml",
        )
        bundle = collect_authorized_evidence(amb, inp, entity_index=idx)
        ass = assess_candidates(amb, bundle, inp)
        by_id = {c.candidate_id: c for c in ass.candidates}
        # IT441 has no programme metadata -> must NOT be marked INCOMPATIBLE
        assert by_id["IT441"].compatibility != CandidateCompatibility.INCOMPATIBLE
        # CS612 explicitly says M.Tech ICT while query explicitly asks B.Tech ICT -> INCOMPATIBLE
        assert by_id["CS612"].compatibility == CandidateCompatibility.INCOMPATIBLE

    def test_single_known_candidate_vs_verified_unique(self):
        """A single fuzzy/alias match without closed-world authority is SINGLE_KNOWN_CANDIDATE, not VERIFIED_UNIQUE_MATCH."""
        idx = AuthorizedEntityIndex.from_records([
            EntityRecord(
                canonical_id="faculty:single_fuzzy",
                entity_type="FACULTY",
                canonical_name="Rameshwar Patel",
                aliases=(),
                authorization_scope=("public",),
            ),
        ])
        und = make_understanding("Who is Rameshwar?")
        inp = make_input(und)
        amb = InventoryAmbiguityRecord(
            ambiguity_id="AMB1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
            mention="Rameshwar",
            normalized_mention="rameshwar",
        )
        bundle = collect_authorized_evidence(amb, inp, entity_index=idx)
        ass = assess_candidates(amb, bundle, inp)
        assert ass.coverage == CandidateCoverage.SINGLE_KNOWN_CANDIDATE

    def test_bounded_joint_resolution_narrows_faculty_and_course_together(self, sample_entity_index):
        """Joint constraint: 'AM' + 'IT227' narrows AM -> Amit Mankodi (who teaches IT227) and IT227 offering -> Amit Mankodi."""
        und = make_understanding("What is AM's grading policy for IT227?")
        inp = make_input(und)
        amb_fac = InventoryAmbiguityRecord(
            ambiguity_id="AMB_FAC",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
            mention="AM",
            normalized_mention="am",
            parent_question_id="Q1",
            subquery_ids=("R1",),
        )
        amb_off = InventoryAmbiguityRecord(
            ambiguity_id="AMB_OFF",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.COURSE_OFFERING,
            mention="IT227",
            normalized_mention="it227",
            parent_question_id="Q1",
            subquery_ids=("R1",),
        )
        inv = (amb_fac, amb_off)
        bundles = {a.ambiguity_id: collect_authorized_evidence(a, inp, entity_index=sample_entity_index) for a in inv}
        assessments = {a.ambiguity_id: assess_candidates(a, bundles[a.ambiguity_id], inp) for a in inv}
        joint = apply_bounded_joint_resolution(inv, assessments, inp)
        assert joint["AMB_FAC"].joint_constrained is True
        assert joint["AMB_FAC"].compatible_candidates[0].canonical_name == "Amit Mankodi"
        assert joint["AMB_OFF"].compatible_candidates[0].metadata.get("instructor") == "Amit Mankodi"

    def test_prior_turn_history_boosts_matching_candidate(self, sample_entity_index):
        und = make_understanding("What is AM's office room?")
        inp = make_input(
            und,
            selected_history=(
                HistoryMessage(
                    turn_id="T1",
                    turn_index=0,
                    role="user",
                    content="Tell me about Prof. Amit Mankodi's research in ICT",
                ),
            ),
        )
        amb = InventoryAmbiguityRecord(
            ambiguity_id="AMB1",
            source_stage="node10",
            condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
            ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
            mention="AM",
            normalized_mention="am",
        )
        bundle = collect_authorized_evidence(amb, inp, entity_index=sample_entity_index)
        ass = assess_candidates(amb, bundle, inp)
        assert ass.compatible_candidates[0].canonical_name == "Amit Mankodi"
        assert ass.score_margin > 0.15
