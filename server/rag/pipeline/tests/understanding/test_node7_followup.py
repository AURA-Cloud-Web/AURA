"""Tests for Node 7: Advanced Follow-up Detection & InheritancePatch."""
from __future__ import annotations

import pytest

from pipeline.understanding.node7_followup import (
    FollowupDetector,
    build_inheritance_patches,
    extract_turn_facets,
)
from pipeline.understanding.semantic_schemas import (
    ContextDependency,
    ContextRelation,
    ConversationOperation,
    InheritanceOperation,
    InheritancePatch,
    ProcessingMode,
    SharedSemanticProposal,
)
from pipeline.understanding.signals import analyze_signals
from pipeline.understanding.upstream_adapter import build_understanding_input


def _run_node7(
    query: str,
    *,
    history: list[dict] | None = None,
    summary: str | None = None,
    proposal: SharedSemanticProposal | None = None,
    compound_analysis=None,
    selected_context=None,
):
    req = build_understanding_input(
        query,
        history=history,
        summary=summary,
        compound_analysis=compound_analysis,
        selected_context=selected_context,
    )
    sig = analyze_signals(req)
    prop = proposal or SharedSemanticProposal(source=ProcessingMode.DETERMINISTIC)
    return FollowupDetector().process(req, sig, prop), req, sig


class TestNode7NewAndTopicChange:
    def test_new_query_without_history(self):
        res, _, _ = _run_node7("What are the credits of IT227?")
        assert res.context_relation == ContextRelation.NEW
        assert ConversationOperation.ASK in res.operations
        assert res.referenced_turn_ids == ()
        assert res.uncertainties == ()
        assert res.new_evidence_required is True
        assert res.previous_answer_required is False

    def test_new_query_with_unrelated_history(self):
        hist = [
            {"role": "user", "content": "What is the hostel fee?"},
            {"role": "assistant", "content": "Hostel fee is INR 45,000 per semester."},
        ]
        res, _, _ = _run_node7("What are the prerequisites of IT227?", history=hist)
        assert res.context_relation == ContextRelation.NEW
        assert ConversationOperation.ASK in res.operations

    def test_explicit_topic_change_resets_context(self):
        hist = [
            {"role": "user", "content": "Tell me about IT227."},
            {"role": "assistant", "content": "IT227 is Computer Networks."},
        ]
        res, _, _ = _run_node7("Forget that, what is the hostel fee?", history=hist)
        assert res.context_relation == ContextRelation.NEW
        assert not any(
            p.field_id == "course" and p.operation == InheritanceOperation.KEEP
            for p in res.inheritance_patches
        )

    def test_changing_subject_phrase_is_new(self):
        hist = [{"role": "user", "content": "Explain grading policy."}]
        res, _, _ = _run_node7("Never mind that, when is Synapse 2026?", history=hist)
        assert res.context_relation == ContextRelation.NEW


class TestNode7ContextualFollowups:
    def test_pronoun_followup_with_history(self):
        hist = [
            {"role": "user", "content": "Who teaches IT227?"},
            {"role": "assistant", "content": "Prof. Amit Mankodi teaches IT227."},
        ]
        res, _, _ = _run_node7("What are his office hours?", history=hist)
        assert res.context_relation == ContextRelation.CONTEXTUAL
        assert ContextDependency.ENTITY in res.dependencies
        assert res.referenced_turn_ids

    def test_it_pronoun_followup(self):
        hist = [
            {"role": "user", "content": "Tell me about CS301."},
            {"role": "assistant", "content": "CS301 is Machine Learning (3 credits)."},
        ]
        res, _, _ = _run_node7("What are the prerequisites for it?", history=hist)
        assert res.context_relation == ContextRelation.CONTEXTUAL
        assert res.referenced_turn_ids

    def test_missing_subject_implicit_followup(self):
        hist = [
            {"role": "user", "content": "Tell me about B.Tech ICT."},
            {"role": "assistant", "content": "B.Tech ICT is a 4-year programme."},
        ]
        res, _, _ = _run_node7("And for 2026-27?", history=hist)
        assert res.context_relation == ContextRelation.CONTEXTUAL
        assert any(
            op in {ConversationOperation.REFINE, ConversationOperation.EXTEND, ConversationOperation.ASK}
            for op in res.operations
        )

    def test_ordinal_reference_followup(self):
        hist = [
            {"role": "user", "content": "List the ML courses."},
            {"role": "assistant", "content": "1. CS301 Machine Learning\n2. IT410 Machine Learning Systems"},
        ]
        res, _, _ = _run_node7("Tell me more about the second one.", history=hist)
        assert res.context_relation == ContextRelation.CONTEXTUAL
        assert ContextDependency.RESULT_SET in res.dependencies or ContextDependency.ENTITY in res.dependencies

    def test_group_reference_compare_all(self):
        hist = [
            {"role": "user", "content": "List B.Tech programmes."},
            {"role": "assistant", "content": "B.Tech ICT, B.Tech ICT-CS, and B.Tech MnC."},
        ]
        res, _, _ = _run_node7("Compare all three.", history=hist)
        assert res.context_relation == ContextRelation.CONTEXTUAL
        assert ConversationOperation.COMPARE in res.operations
        assert ContextDependency.RESULT_SET in res.dependencies or ContextDependency.ENTITY in res.dependencies

    def test_both_of_them_group_reference(self):
        hist = [
            {"role": "user", "content": "Who are Amit Mankodi and Shruti Bhilare?"},
            {"role": "assistant", "content": "Both are faculty in ICT."},
        ]
        res, _, _ = _run_node7("Which courses do both of them teach?", history=hist)
        assert res.context_relation == ContextRelation.CONTEXTUAL
        assert res.dependencies


class TestNode7OperationsAndTransformations:
    def test_correction_operation(self):
        hist = [
            {"role": "user", "content": "IT227 syllabus for 2025-26"},
            {"role": "assistant", "content": "Here is the 2025-26 IT227 syllabus."},
        ]
        res, _, _ = _run_node7("No, I meant 2026-27.", history=hist)
        assert ConversationOperation.CORRECT in res.operations
        assert res.context_relation == ContextRelation.CONTEXTUAL

    def test_refinement_operation(self):
        hist = [
            {"role": "user", "content": "List electives in ICT."},
            {"role": "assistant", "content": "Electives include CS301, IT410, and more."},
        ]
        res, _, _ = _run_node7("Only for Autumn semester.", history=hist)
        assert ConversationOperation.REFINE in res.operations
        assert res.context_relation == ContextRelation.CONTEXTUAL

    def test_comparison_extension(self):
        hist = [
            {"role": "user", "content": "What is B.Tech ICT?"},
            {"role": "assistant", "content": "B.Tech ICT covers computing and communications."},
        ]
        res, _, _ = _run_node7("Compare it with B.Tech MnC.", history=hist)
        assert ConversationOperation.COMPARE in res.operations
        assert res.context_relation == ContextRelation.CONTEXTUAL

    def test_transformation_only_summarize(self):
        hist = [
            {"role": "user", "content": "Explain the Attendance Policy 2024."},
            {"role": "assistant", "content": "Students need 80% attendance..."},
        ]
        res, _, _ = _run_node7("Summarize that in 3 bullet points.", history=hist)
        assert ConversationOperation.TRANSFORM in res.operations
        assert res.previous_answer_required is True
        assert res.new_evidence_required is False

    def test_transformation_only_translate(self):
        hist = [
            {"role": "user", "content": "Explain the Hostel Policy 2025."},
            {"role": "assistant", "content": "Hostel curfew is 11 PM."},
        ]
        res, _, _ = _run_node7("Translate that to Gujarati.", history=hist)
        assert ConversationOperation.TRANSFORM in res.operations
        assert res.previous_answer_required is True
        assert res.new_evidence_required is False

    def test_mixed_transform_and_new_question(self):
        hist = [
            {"role": "user", "content": "Explain Hostel Policy 2025."},
            {"role": "assistant", "content": "Hostel rules apply to all residents."},
        ]
        res, _, _ = _run_node7(
            "Summarize that in 2 bullets and also tell me the prerequisites of IT227.",
            history=hist,
        )
        assert res.context_relation == ContextRelation.MIXED
        assert ConversationOperation.TRANSFORM in res.operations
        assert res.previous_answer_required is True
        assert res.new_evidence_required is True

    def test_multi_operation_correction_and_compare(self):
        hist = [
            {"role": "user", "content": "Tell me about B.Tech ICT for 2025-26."},
            {"role": "assistant", "content": "B.Tech ICT 2025-26 curriculum..."},
        ]
        res, _, _ = _run_node7("Actually 2026-27, and compare it with B.Tech MnC.", history=hist)
        assert ConversationOperation.CORRECT in res.operations
        assert ConversationOperation.COMPARE in res.operations

    def test_semantic_proposal_operations_preserved(self):
        hist = [{"role": "user", "content": "Tell me about IT227."}]
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            context_relation=ContextRelation.CONTEXTUAL,
            operations=(ConversationOperation.EXTEND, ConversationOperation.REFINE),
            dependencies=(ContextDependency.ENTITY,),
        )
        res, _, _ = _run_node7("What about its lab component?", history=hist, proposal=prop)
        assert res.context_relation == ContextRelation.CONTEXTUAL
        assert ConversationOperation.REFINE in res.operations
        assert ConversationOperation.EXTEND in res.operations


class TestNode7InheritancePatches:
    def test_replace_academic_year_keep_course(self):
        hist = [
            {"role": "user", "content": "What is the IT227 syllabus for 2025-26?"},
            {"role": "assistant", "content": "IT227 2025-26 covers TCP/IP."},
        ]
        res, _, _ = _run_node7("No, I meant 2026-27.", history=hist)
        by_field = {p.field_id: p for p in res.inheritance_patches}
        assert "academic_year" in by_field
        assert by_field["academic_year"].operation == InheritanceOperation.REPLACE
        assert by_field["academic_year"].proposed_value == "2026-27"
        assert by_field["academic_year"].previous_value == "2025-26"
        assert "course_code" in by_field
        assert by_field["course_code"].operation == InheritanceOperation.KEEP
        assert by_field["course_code"].proposed_value == "IT227"

    def test_explicit_current_semester_replaces_prior_semester(self):
        hist = [
            {"role": "user", "content": "Show B.Tech ICT courses for Autumn 2025-26."},
            {"role": "assistant", "content": "Autumn 2025-26 courses..."},
        ]
        res, _, _ = _run_node7("What about Winter 2025-26 instead?", history=hist)
        by_field = {p.field_id: p for p in res.inheritance_patches}
        assert "semester" in by_field
        assert by_field["semester"].operation == InheritanceOperation.REPLACE
        assert "Winter" in (by_field["semester"].proposed_value or "")

    def test_remove_patch_from_proposal_preserved(self):
        hist = [
            {"role": "user", "content": "Show IT227 courses for 2025-26."},
            {"role": "assistant", "content": "Shown."},
        ]
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            context_relation=ContextRelation.CONTEXTUAL,
            operations=(ConversationOperation.REFINE,),
            inheritance_patches=(
                InheritancePatch(
                    field_id="academic_year",
                    operation=InheritanceOperation.REMOVE,
                    previous_value="2025-26",
                ),
            ),
        )
        res, _, _ = _run_node7("Ignore the year, show all offerings.", history=hist, proposal=prop)
        by_field = {p.field_id: p for p in res.inheritance_patches}
        assert by_field["academic_year"].operation == InheritanceOperation.REMOVE

    def test_add_new_academic_year_slot(self):
        hist = [
            {"role": "user", "content": "Tell me about IT227."},
            {"role": "assistant", "content": "IT227 is Computer Networks."},
        ]
        res, _, _ = _run_node7("Only for 2026-27.", history=hist)
        by_field = {p.field_id: p for p in res.inheritance_patches}
        assert "academic_year" in by_field
        assert by_field["academic_year"].operation in {InheritanceOperation.ADD, InheritanceOperation.REPLACE}
        assert by_field["academic_year"].proposed_value == "2026-27"

    def test_unresolved_reference_without_history_marks_unknown(self):
        res, _, _ = _run_node7("What about his office hours?", history=[])
        assert res.context_relation == ContextRelation.UNKNOWN
        assert res.uncertainties

    def test_extract_turn_facets_and_build_inheritance_patches_helpers(self):
        facets = extract_turn_facets("IT227 in Autumn 2025-26 for B.Tech ICT")
        assert "IT227" in facets.course_codes
        assert "2025-26" in facets.academic_years
        req = build_understanding_input(
            "No, for 2026-27",
            history=[{"role": "user", "content": "IT227 syllabus 2025-26"}],
        )
        sig = analyze_signals(req)
        patches = build_inheritance_patches(req, sig)
        assert any(p.field_id == "academic_year" and p.proposed_value == "2026-27" for p in patches)


class TestNode7MultilingualAndPerQuestion:
    def test_gujarati_followup(self):
        hist = [
            {"role": "user", "content": "B.Tech ICT ni fees ketli che?"},
            {"role": "assistant", "content": "B.Tech ICT tuition fee is INR 1,25,000."},
        ]
        res, _, _ = _run_node7("અને તેની hostel fees કેટલી છે?", history=hist)
        assert res.context_relation == ContextRelation.CONTEXTUAL
        assert res.referenced_turn_ids

    def test_hinglish_followup(self):
        hist = [
            {"role": "user", "content": "IT227 ka syllabus kya hai?"},
            {"role": "assistant", "content": "IT227 covers Computer Networks."},
        ]
        res, _, _ = _run_node7("aur uske credits kya hain?", history=hist)
        assert res.context_relation == ContextRelation.CONTEXTUAL

    def test_per_parent_question_analysis(self):
        class FakeClause:
            def __init__(self, cid, text):
                self.clause_id = cid
                self.raw_text = text
                self.start = 0
                self.end = len(text)
                self.polarity = "affirmed"
                self.route_hint = "public_rag"
                self.goal_hint = "fact"
                self.constraint_ids = ()

        class FakeCompound:
            query_structure = "COMPOUND"
            is_compound = True
            clauses = (
                FakeClause("Q1", "What are his office hours?"),
                FakeClause("Q2", "When is Synapse 2026?"),
            )
            prohibited_actions = ()
            requires_semantic_resolution = True
            requires_clarification = False
            degraded = False

        hist = [
            {"role": "user", "content": "Who is Amit Mankodi?"},
            {"role": "assistant", "content": "Prof. Amit Mankodi is faculty in ICT."},
        ]
        res, _, _ = _run_node7(
            "What are his office hours? Also when is Synapse 2026?",
            history=hist,
            compound_analysis=FakeCompound(),
        )
        assert len(res.per_question) == 2
        by_id = {pq.parent_question_id: pq for pq in res.per_question}
        assert by_id["Q1"].context_relation == ContextRelation.CONTEXTUAL
        assert by_id["Q2"].context_relation == ContextRelation.NEW

    def test_degraded_node3_context_marks_unknown(self):
        class FakeSelected:
            status = "unresolved"
            demand_type = "explicit_followup"
            selected_turns = ()
            summary_entries = ()
            unresolved_references = ("his",)

        res, _, _ = _run_node7("What are his office hours?", selected_context=FakeSelected())
        assert res.context_relation == ContextRelation.UNKNOWN
        assert res.uncertainties

    def test_provenance_records_emitted(self):
        hist = [
            {"role": "user", "content": "Tell me about IT227."},
            {"role": "assistant", "content": "IT227 is Computer Networks."},
        ]
        res, _, _ = _run_node7("What are its credits?", history=hist)
        assert res.provenance
        assert all(p.stage == "node7_followup" for p in res.provenance)
