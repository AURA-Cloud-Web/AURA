"""Tests for Node 10: Domain-Aware Academic Entity Extraction & Authorized Lookup."""
from __future__ import annotations

from pathlib import Path

import pytest

from pipeline.understanding.node7_followup import FollowupDetector
from pipeline.understanding.node8_rewriting import StandaloneRewriter
from pipeline.understanding.node9_decomposition import QueryDecomposer
from pipeline.understanding.node10_entities import AuthorizedEntityIndex, EntityExtractor
from pipeline.understanding.semantic_schemas import (
    EntityMention,
    ProcessingMode,
    ResolutionStatus,
    SemanticRelationship,
    SharedSemanticProposal,
    TemporalKind,
)
from pipeline.understanding.signals import analyze_signals
from pipeline.understanding.upstream_adapter import build_understanding_input


def _run_node10(
    query: str,
    *,
    index: AuthorizedEntityIndex,
    role: str = "public",
    proposal: SharedSemanticProposal | None = None,
    history: list[dict] | None = None,
):
    identity = {"erp_id": "u1", "role": role} if role != "public" else None
    req = build_understanding_input(query, identity=identity, history=history)
    sig = analyze_signals(req)
    prop = proposal or SharedSemanticProposal(source=ProcessingMode.DETERMINISTIC)
    fup = FollowupDetector().process(req, sig, prop)
    rew = StandaloneRewriter().process(req, sig, fup, prop)
    dec = QueryDecomposer().process(req, sig, rew, prop)
    ext, lookup_ms = EntityExtractor(index=index).process(req, sig, rew, dec, prop)
    return ext, lookup_ms, dec


class TestNode10CoursesAndOfferings:
    def test_single_course_code_resolved(self, synthetic_index):
        ext, _, _ = _run_node10("What are the credits of SC107?", index=synthetic_index)
        courses = [m for m in ext.mentions if m.entity_type == "COURSE"]
        assert any(m.surface_form.upper() == "SC107" and m.canonical_id == "SC107" for m in courses)
        assert any(m.resolution_status == ResolutionStatus.RESOLVED for m in courses)

    def test_multiple_course_codes(self, synthetic_index):
        ext, _, _ = _run_node10("Compare CS301 and SC107.", index=synthetic_index)
        canon_ids = {m.canonical_id for m in ext.mentions}
        assert "CS301" in canon_ids
        assert "SC107" in canon_ids

    def test_multi_offering_course_without_instructor_flags_offering_ambiguous(self, synthetic_index):
        ext, _, _ = _run_node10("Who teaches IT227?", index=synthetic_index)
        it227 = [m for m in ext.mentions if "IT227" in m.surface_form.upper()]
        assert it227
        assert any(m.offering_ambiguous for m in it227)

    def test_multi_offering_course_with_instructor_and_year_extracts_both(self, synthetic_index):
        ext, _, _ = _run_node10(
            "What is the grading scheme of IT227 taught by Amit Mankodi in 2025-26?",
            index=synthetic_index,
        )
        assert any(m.canonical_id == "faculty:amit_mankodi" for m in ext.mentions)
        assert any(t.kind == TemporalKind.ACADEMIC_YEAR and "2025-26" in t.normalized_value for t in ext.temporal_scopes)

    def test_ambiguous_abbreviation_ml_not_silently_resolved(self, synthetic_index):
        ext, _, _ = _run_node10("What are the prerequisites of ML?", index=synthetic_index)
        ml_mentions = [m for m in ext.mentions if m.surface_form.upper() == "ML"]
        assert ml_mentions
        assert ml_mentions[0].resolution_status == ResolutionStatus.AMBIGUOUS
        assert ml_mentions[0].canonical_id is None
        assert len(ml_mentions[0].candidate_ids) >= 2


class TestNode10ProfessorsProgrammesAndUnknowns:
    def test_exact_professor_resolved(self, synthetic_index):
        ext, _, _ = _run_node10("What is the research area of Prof. Amit Mankodi?", index=synthetic_index)
        profs = [m for m in ext.mentions if m.entity_type == "FACULTY"]
        assert any(
            m.canonical_id == "faculty:amit_mankodi" and m.resolution_status == ResolutionStatus.RESOLVED
            for m in profs
        )

    def test_professor_fuzzy_misspelling(self, synthetic_index):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            entity_mentions=(
                EntityMention(
                    id="sem_1",
                    surface_form="Amit Mankody",
                    normalized_form="Amit Mankody",
                    entity_type="FACULTY",
                    source="semantic_proposal",
                ),
            ),
        )
        ext, _, _ = _run_node10("Office hours of Amit Mankody?", index=synthetic_index, proposal=prop)
        profs = [m for m in ext.mentions if m.entity_type == "FACULTY"]
        assert profs
        assert any("faculty:amit_mankodi" in m.candidate_ids for m in profs)

    def test_unknown_professor_never_fabricates_canonical_id(self, synthetic_index):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            entity_mentions=(
                EntityMention(
                    id="sem_1",
                    surface_form="Prof. Zaphod Beeblebrox",
                    normalized_form="Prof. Zaphod Beeblebrox",
                    entity_type="FACULTY",
                    source="semantic_proposal",
                ),
            ),
        )
        ext, _, _ = _run_node10("What courses does Prof. Zaphod Beeblebrox teach?", index=synthetic_index, proposal=prop)
        unknowns = [m for m in ext.mentions if "Zaphod" in m.surface_form]
        assert unknowns
        assert unknowns[0].resolution_status == ResolutionStatus.UNRESOLVED
        assert unknowns[0].canonical_id is None
        assert unknowns[0].id in ext.unknown_mention_ids or unknowns[0].id in ext.unresolved_mention_ids

    def test_programmes_and_specializations(self, synthetic_index):
        ext, _, _ = _run_node10("Compare B.Tech ICT-CS and B.Tech MnC.", index=synthetic_index)
        canon_ids = {m.canonical_id for m in ext.mentions}
        assert "prog:btech_ict_cs" in canon_ids
        assert "prog:btech_mnc" in canon_ids

    def test_events_policies_and_research_areas(self, synthetic_index):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            entity_mentions=(
                EntityMention(id="e1", surface_form="Synapse 2026", normalized_form="Synapse 2026", entity_type="EVENT"),
                EntityMention(id="e2", surface_form="Attendance Policy 2024", normalized_form="Attendance Policy 2024", entity_type="POLICY"),
            ),
        )
        ext, _, _ = _run_node10(
            "When is Synapse 2026 and what is the Attendance Policy 2024?",
            index=synthetic_index,
            proposal=prop,
        )
        canon_ids = {m.canonical_id for m in ext.mentions}
        assert "event:synapse_2026" in canon_ids
        assert "policy:attendance_2024" in canon_ids

    def test_research_area_extraction(self, synthetic_index):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            entity_mentions=(
                EntityMention(id="r1", surface_form="Cybersecurity", normalized_form="Cybersecurity", entity_type="RESEARCH_AREA"),
                EntityMention(id="r2", surface_form="VLSI", normalized_form="VLSI", entity_type="RESEARCH_AREA"),
            ),
        )
        ext, _, _ = _run_node10("Who works in Cybersecurity and VLSI?", index=synthetic_index, proposal=prop)
        canon_ids = {m.canonical_id for m in ext.mentions}
        assert "research:cybersecurity" in canon_ids
        assert "research:vlsi" in canon_ids


class TestNode10TemporalTaxonomyAndAttributes:
    def test_batch_vs_academic_year_vs_semester_in_same_query(self, synthetic_index):
        ext, _, _ = _run_node10(
            "For 2024 batch in AY 2025-26, what are the electives in Autumn 2025-26?",
            index=synthetic_index,
        )
        kinds = {t.kind for t in ext.temporal_scopes}
        assert TemporalKind.ADMISSION_BATCH in kinds
        assert TemporalKind.ACADEMIC_YEAR in kinds
        assert TemporalKind.SEMESTER in kinds

    def test_relative_date_temporal_scope(self, synthetic_index):
        ext, _, _ = _run_node10("What electives are offered next semester?", index=synthetic_index)
        assert any(t.kind == TemporalKind.RELATIVE_DATE for t in ext.temporal_scopes)

    def test_attributes_separated_from_entities(self, synthetic_index):
        ext, _, _ = _run_node10(
            "What are the credits, prerequisites, and grading scheme of IT227?",
            index=synthetic_index,
        )
        attr_names = {a.name for a in ext.requested_attributes}
        assert "course_credits" in attr_names
        assert "prerequisites" in attr_names
        assert not any(m.surface_form.lower() == "credits" for m in ext.mentions)

    def test_positive_and_negative_relationships(self, synthetic_index):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            entity_mentions=(
                EntityMention(id="m1", surface_form="Amit Mankodi", normalized_form="Amit Mankodi", entity_type="FACULTY"),
                EntityMention(id="m2", surface_form="IT227", normalized_form="IT227", entity_type="COURSE"),
                EntityMention(id="m3", surface_form="Shruti Bhilare", normalized_form="Shruti Bhilare", entity_type="FACULTY"),
            ),
            relationships=(
                SemanticRelationship(
                    relationship_id="rel_1",
                    subject_ref="Amit Mankodi",
                    predicate="TEACHES",
                    object_ref="IT227",
                    polarity="positive",
                ),
                SemanticRelationship(
                    relationship_id="rel_2",
                    subject_ref="Shruti Bhilare",
                    predicate="TEACHES",
                    object_ref="IT227",
                    polarity="negative",
                ),
            ),
        )
        ext, _, _ = _run_node10(
            "Show IT227 by Amit Mankodi, not Shruti Bhilare.",
            index=synthetic_index,
            proposal=prop,
        )
        assert any(r.polarity == "positive" for r in ext.relationships)
        assert any(r.polarity == "negative" for r in ext.relationships)

    def test_entity_to_subquery_mapping(self, synthetic_index):
        ext, _, dec = _run_node10("What are the credits of SC107?", index=synthetic_index)
        assert dec.requirements
        req_id = dec.requirements[0].id
        sc107 = [m for m in ext.mentions if m.canonical_id == "SC107"]
        assert sc107
        assert req_id in sc107[0].subquery_refs
        assert req_id in ext.subquery_entity_map


class TestNode10AuthorizationAndResilience:
    def test_public_user_cannot_see_faculty_or_dean_or_superadmin_entities(self, synthetic_index):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            entity_mentions=(
                EntityMention(id="r1", surface_form="Faculty Promotion Policy 2026", normalized_form="Faculty Promotion Policy 2026", entity_type="POLICY"),
                EntityMention(id="r2", surface_form="Dean Academic Review Board", normalized_form="Dean Academic Review Board", entity_type="ADMINISTRATIVE_UNIT"),
                EntityMention(id="r3", surface_form="Superadmin Audit Vault", normalized_form="Superadmin Audit Vault", entity_type="POLICY"),
            ),
        )
        ext, _, _ = _run_node10(
            "Tell me about Faculty Promotion Policy 2026, Dean Academic Review Board, and Superadmin Audit Vault.",
            index=synthetic_index,
            role="public",
            proposal=prop,
        )
        all_ids = {m.canonical_id for m in ext.mentions} | {
            cid for m in ext.mentions for cid in m.candidate_ids
        }
        assert "policy:faculty_promotion_2026" not in all_ids
        assert "committee:dean_review_board" not in all_ids
        assert "admin:superadmin_audit_vault" not in all_ids
        serialized = ext.model_dump_json()
        assert "FACULTY_ONLY_MARKER" not in serialized
        assert "DEAN_ONLY_MARKER" not in serialized
        assert "SUPERADMIN_ONLY_MARKER" not in serialized

    def test_student_sees_student_entity_but_not_faculty_or_dean(self, synthetic_index):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            entity_mentions=(
                EntityMention(id="r1", surface_form="Student Internal Stipend Circular", normalized_form="Student Internal Stipend Circular", entity_type="POLICY"),
                EntityMention(id="r2", surface_form="Faculty Promotion Policy 2026", normalized_form="Faculty Promotion Policy 2026", entity_type="POLICY"),
            ),
        )
        ext, _, _ = _run_node10(
            "Tell me about Student Internal Stipend Circular and Faculty Promotion Policy 2026.",
            index=synthetic_index,
            role="student",
            proposal=prop,
        )
        all_ids = {m.canonical_id for m in ext.mentions} | {
            cid for m in ext.mentions for cid in m.candidate_ids
        }
        assert "policy:student_stipend_internal" in all_ids
        assert "policy:faculty_promotion_2026" not in all_ids

    def test_faculty_sees_faculty_entity_but_not_superadmin(self, synthetic_index):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            entity_mentions=(
                EntityMention(id="r1", surface_form="Faculty Promotion Policy 2026", normalized_form="Faculty Promotion Policy 2026", entity_type="POLICY"),
                EntityMention(id="r2", surface_form="Superadmin Audit Vault", normalized_form="Superadmin Audit Vault", entity_type="POLICY"),
            ),
        )
        ext, _, _ = _run_node10(
            "Tell me about Faculty Promotion Policy 2026 and Superadmin Audit Vault.",
            index=synthetic_index,
            role="faculty",
            proposal=prop,
        )
        all_ids = {m.canonical_id for m in ext.mentions} | {
            cid for m in ext.mentions for cid in m.candidate_ids
        }
        assert "policy:faculty_promotion_2026" in all_ids
        assert "admin:superadmin_audit_vault" not in all_ids

    def test_superadmin_sees_all_authorized_entities(self, synthetic_index):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            entity_mentions=(
                EntityMention(id="r1", surface_form="Superadmin Audit Vault", normalized_form="Superadmin Audit Vault", entity_type="POLICY"),
            ),
        )
        ext, _, _ = _run_node10(
            "Tell me about Superadmin Audit Vault.",
            index=synthetic_index,
            role="superadmin",
            proposal=prop,
        )
        all_ids = {m.canonical_id for m in ext.mentions} | {
            cid for m in ext.mentions for cid in m.candidate_ids
        }
        assert "admin:superadmin_audit_vault" in all_ids

    def test_corrupted_entity_index_file_degrades_gracefully(self, tmp_path: Path):
        (tmp_path / "entity_index.json").write_text("{corrupt json", encoding="utf-8")
        (tmp_path / "metadata.json").write_text("[not valid", encoding="utf-8")
        idx = AuthorizedEntityIndex.from_vector_store(tmp_path)
        assert idx.is_available is False
        assert idx.load_error is not None
        ext, _, _ = _run_node10("What are the credits of IT227?", index=idx)
        assert ext.diagnostics
        assert any("unavailable" in d.lower() or "corrupted" in d.lower() for d in ext.diagnostics)

    def test_gujarati_mixed_entity_extraction(self, synthetic_index):
        ext, _, _ = _run_node10("IT227 ના credits કેટલા છે?", index=synthetic_index)
        assert any(m.canonical_id == "IT227" for m in ext.mentions)
        assert any(a.name == "course_credits" for a in ext.requested_attributes)

    def test_real_vector_store_smoke_test(self):
        vs_dir = Path("/Users/meetvirugama/AURA/server/rag/pipeline/vector_store")
        if not (vs_dir / "entity_index.json").exists():
            pytest.skip("Real vector_store not present")
        idx = AuthorizedEntityIndex.from_vector_store(vs_dir)
        assert idx.is_available is True
        ext, lookup_ms, _ = _run_node10(
            "Who teaches IT227 in Autumn 2025-26?",
            index=idx,
            role="student",
        )
        assert lookup_ms >= 0.0
        assert any(m.surface_form.upper() == "IT227" for m in ext.mentions)
