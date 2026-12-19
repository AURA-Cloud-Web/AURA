"""Tests for Stage 11.1 (Ambiguity Inventory) and Stage 11.2 (Domain-Specific Classification)."""
from __future__ import annotations

import pytest

from pipeline.ambiguity.inventory import build_ambiguity_inventory, classify_ambiguity_type
from pipeline.ambiguity.schemas import AmbiguityType, UnresolvedCondition
from pipeline.understanding.semantic_schemas import (
    AmbiguityRecord,
    DependencyEdge,
    EntityMention,
    InformationRequirement,
    OutputVariable,
    ReferenceBinding,
    RequestedAttribute,
    ResolutionStatus,
    VariableBinding,
)

from .conftest import make_input, make_understanding


class TestStage111Inventory:
    def test_clean_unambiguous_query_returns_empty_inventory(self):
        und = make_understanding(
            "What are the credits of IT227?",
            mentions=(
                EntityMention(
                    id="E1",
                    surface_form="IT227",
                    normalized_form="IT227",
                    entity_type="COURSE",
                    canonical_id="IT227",
                    resolution_status=ResolutionStatus.RESOLVED,
                    parent_question_refs=("Q1",),
                    subquery_refs=("R1",),
                ),
            ),
        )
        inv = build_ambiguity_inventory(make_input(und))
        assert inv == ()

    def test_deduplicates_same_mention_across_rewrite_and_extraction(self):
        und = make_understanding(
            "Who is AM?",
            ambiguities=(
                AmbiguityRecord(
                    ambiguity_id="AMB_1",
                    stage="node8_rewrite",
                    kind="entity_abbreviation",
                    mention="AM",
                    candidates=("Amit Mankodi", "Arpit Mehta"),
                    parent_question_id="Q1",
                    subquery_id="R1",
                ),
            ),
            mentions=(
                EntityMention(
                    id="E1",
                    surface_form="AM",
                    normalized_form="AM",
                    entity_type="FACULTY",
                    resolution_status=ResolutionStatus.AMBIGUOUS,
                    candidate_ids=("faculty:amit_mankodi", "faculty:arpit_mehta"),
                    parent_question_refs=("Q1",),
                    subquery_refs=("R1",),
                ),
            ),
        )
        inv = build_ambiguity_inventory(make_input(und))
        am_records = [r for r in inv if r.normalized_mention == "am"]
        assert len(am_records) == 1
        assert am_records[0].ambiguity_type == AmbiguityType.FACULTY_IDENTITY
        assert am_records[0].condition == UnresolvedCondition.USER_INTENT_AMBIGUITY

    def test_detects_invalid_upstream_structure(self):
        und = make_understanding(
            "Compare course A and course B",
            structural_valid=False,
        )
        inv = build_ambiguity_inventory(make_input(und))
        assert any(r.condition == UnresolvedCondition.INVALID_UPSTREAM_STRUCTURE for r in inv)

    def test_detects_unresolved_pronoun_reference(self):
        und = make_understanding(
            "What is his email?",
            unresolved_references=(
                ReferenceBinding(
                    reference_id="REF1",
                    mention="his",
                    reference_kind="pronoun",
                    expected_entity_type="FACULTY",
                    status=ResolutionStatus.UNRESOLVED,
                    parent_question_id="Q1",
                ),
            ),
        )
        inv = build_ambiguity_inventory(make_input(und))
        assert len(inv) == 1
        assert inv[0].ambiguity_type == AmbiguityType.REFERENTIAL
        assert inv[0].condition == UnresolvedCondition.USER_INTENT_AMBIGUITY

    def test_detects_unknown_entity_condition(self):
        und = make_understanding(
            "Tell me about Prof. Zyxwvut",
            mentions=(
                EntityMention(
                    id="E1",
                    surface_form="Prof. Zyxwvut",
                    normalized_form="zyxwvut",
                    entity_type="FACULTY",
                    resolution_status=ResolutionStatus.UNRESOLVED,
                    parent_question_refs=("Q1",),
                    subquery_refs=("R1",),
                ),
            ),
            unknown_mention_ids=("E1",),
        )
        inv = build_ambiguity_inventory(make_input(und))
        assert len(inv) == 1
        assert inv[0].condition == UnresolvedCondition.UNKNOWN_ENTITY

    def test_detects_deferred_retrieval_dependency_in_multihop(self):
        r1 = InformationRequirement(
            id="R1",
            parent_question_id="Q1",
            query="Who teaches IT227?",
            operation="IDENTIFY",
            produces=(OutputVariable(name="instructor", value_type="entity"),),
        )
        r2 = InformationRequirement(
            id="R2",
            parent_question_id="Q1",
            query="What is $R1.instructor office room?",
            operation="RETRIEVE",
            depends_on=("R1",),
            bindings=(VariableBinding(target_field="subject", producer_requirement_id="R1", variable_name="instructor"),),
        )
        und = make_understanding(
            "What is the office room of the professor who teaches IT227?",
            requirements=(r1, r2),
            dependency_edges=(DependencyEdge(source_id="R1", target_id="R2"),),
            mentions=(
                EntityMention(
                    id="E1",
                    surface_form="$R1.instructor",
                    normalized_form="$R1.instructor",
                    entity_type="FACULTY",
                    resolution_status=ResolutionStatus.DEFERRED,
                    parent_question_refs=("Q1",),
                    subquery_refs=("R2",),
                ),
            ),
        )
        inv = build_ambiguity_inventory(make_input(und))
        assert any(r.condition == UnresolvedCondition.DEFERRED_RETRIEVAL_DEPENDENCY for r in inv)

    def test_detects_course_offering_ambiguity_flag(self):
        und = make_understanding(
            "What is the grading policy for IT227?",
            mentions=(
                EntityMention(
                    id="E1",
                    surface_form="IT227",
                    normalized_form="IT227",
                    entity_type="COURSE",
                    canonical_id="IT227",
                    resolution_status=ResolutionStatus.RESOLVED,
                    offering_ambiguous=True,
                    parent_question_refs=("Q1",),
                    subquery_refs=("R1",),
                ),
            ),
            requested_attributes=(
                RequestedAttribute(
                    attribute_id="A1",
                    name="grading_policy",
                    surface_form="grading policy",
                    target_entity_ids=("E1",),
                    subquery_refs=("R1",),
                    parent_question_refs=("Q1",),
                ),
            ),
        )
        inv = build_ambiguity_inventory(make_input(und))
        assert len(inv) == 1
        assert inv[0].ambiguity_type == AmbiguityType.COURSE_OFFERING
        assert "grading_policy" in inv[0].requested_attributes

    def test_detects_source_contradiction_and_missing_required_user_info(self):
        und = make_understanding(
            "What are the graduation requirements?",
            ambiguities=(
                AmbiguityRecord(
                    ambiguity_id="AMB_CONF",
                    stage="node7_followup",
                    kind="conflicting_context",
                    mention="programme",
                    candidates=("B.Tech ICT", "M.Tech ICT"),
                    reason="User mentioned B.Tech earlier but profile says M.Tech",
                    parent_question_id="Q1",
                    subquery_id="R1",
                ),
                AmbiguityRecord(
                    ambiguity_id="AMB_MISS",
                    stage="node8_rewrite",
                    kind="missing_required_field",
                    mention="admission_batch",
                    reason="missing required admission batch",
                    parent_question_id="Q1",
                    subquery_id="R1",
                ),
            ),
        )
        inv = build_ambiguity_inventory(make_input(und))
        conds = {r.condition for r in inv}
        assert UnresolvedCondition.SOURCE_CONTRADICTION in conds
        assert UnresolvedCondition.MISSING_REQUIRED_USER_INFORMATION in conds


class TestStage112DomainTaxonomy:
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
        result = classify_ambiguity_type(kind=kind, entity_type=entity_type, mention=mention)
        assert result == expected
