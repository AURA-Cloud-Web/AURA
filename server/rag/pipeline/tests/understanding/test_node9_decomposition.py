"""Tests for Node 9: Dependency-Aware Query Decomposition & Structural Validation."""
from __future__ import annotations

import pytest

from pipeline.understanding.node7_followup import FollowupDetector
from pipeline.understanding.node8_rewriting import StandaloneRewriter
from pipeline.understanding.node9_decomposition import (
    QueryDecomposer,
    compute_dependency_depth,
    validate_decomposition_structure,
)
from pipeline.understanding.semantic_schemas import (
    ConstraintScopeLevel,
    DecompositionLimits,
    DecompositionType,
    DependencyEdge,
    InformationRequirement,
    LogicalOperator,
    OutputVariable,
    ProcessingMode,
    ScopedConstraint,
    SharedSemanticProposal,
    VariableBinding,
)
from pipeline.understanding.signals import analyze_signals
from pipeline.understanding.upstream_adapter import build_understanding_input


def _run_node9(
    query: str,
    *,
    history: list[dict] | None = None,
    proposal: SharedSemanticProposal | None = None,
    compound_analysis=None,
    limits: DecompositionLimits | None = None,
):
    req = build_understanding_input(
        query,
        history=history,
        compound_analysis=compound_analysis,
    )
    sig = analyze_signals(req)
    prop = proposal or SharedSemanticProposal(source=ProcessingMode.DETERMINISTIC)
    fup = FollowupDetector().process(req, sig, prop)
    rew = StandaloneRewriter().process(req, sig, fup, prop)
    dec = QueryDecomposer(limits=limits).process(req, sig, rew, prop)
    return dec, rew, fup


class TestNode9BasicAndCompoundDecomposition:
    def test_atomic_single_query(self):
        dec, _, _ = _run_node9("What are the credits of IT227?")
        assert dec.structural_valid is True
        assert len(dec.requirements) == 1
        assert dec.requirements[0].parent_question_id == "Q1"
        assert dec.requirements[0].depends_on == ()
        assert DecompositionType.ATOMIC in dec.decomposition_types

    def test_parent_question_preservation_from_node5(self):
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
                FakeClause("Q1", "What are the credits of IT227?"),
                FakeClause("Q2", "When is Synapse 2026?"),
            )
            prohibited_actions = ()
            requires_semantic_resolution = False
            requires_clarification = False
            degraded = False

        dec, _, _ = _run_node9(
            "What are the credits of IT227? When is Synapse 2026?",
            compound_analysis=FakeCompound(),
        )
        assert dec.structural_valid is True
        assert len(dec.requirements) == 2
        assert {r.parent_question_id for r in dec.requirements} == {"Q1", "Q2"}
        assert DecompositionType.PARALLEL in dec.decomposition_types

    def test_comparative_decomposition(self):
        dec, _, _ = _run_node9("Compare B.Tech ICT and B.Tech MnC.")
        assert dec.structural_valid is True
        assert DecompositionType.COMPARATIVE in dec.decomposition_types
        assert len(dec.requirements) >= 2

    def test_transformation_only_produces_zero_retrieval_requirements(self):
        hist = [
            {"role": "user", "content": "Explain Attendance Policy 2024."},
            {"role": "assistant", "content": "80% attendance is required."},
        ]
        dec, _, _ = _run_node9("Summarize that in 3 bullets.", history=hist)
        assert dec.structural_valid is True
        assert dec.requirements == ()

    def test_multi_hop_sequential_dag_from_proposal(self):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            standalone_query="Who teaches the prerequisite of IT227 and what are their office hours?",
            decomposition_types=(DecompositionType.MULTI_HOP,),
            requirements=(
                InformationRequirement(
                    id="req_1",
                    parent_question_id="Q1",
                    query="What is the prerequisite course of IT227?",
                    produces=(OutputVariable(name="prereq_course", value_type="course_code"),),
                ),
                InformationRequirement(
                    id="req_2",
                    parent_question_id="Q1",
                    query="Who teaches $req_1.prereq_course and what are their office hours?",
                    depends_on=("req_1",),
                    bindings=(
                        VariableBinding(
                            target_field="course",
                            producer_requirement_id="req_1",
                            variable_name="prereq_course",
                        ),
                    ),
                    executor_supported=False,
                ),
            ),
            dependency_edges=(DependencyEdge(source_id="req_1", target_id="req_2"),),
        )
        dec, _, _ = _run_node9(
            "Who teaches the prerequisite of IT227 and what are their office hours?",
            proposal=prop,
        )
        assert dec.structural_valid is True
        assert len(dec.requirements) == 2
        assert dec.requirements[1].depends_on == ("req_1",)
        assert len(dec.dependency_edges) == 1
        assert compute_dependency_depth(dec.requirements) == 2
        assert DecompositionType.MULTI_HOP in dec.decomposition_types
        assert dec.executor_dependency_supported is False

    def test_hybrid_dag_parallel_roots_and_join(self):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            standalone_query="Compare prerequisites of IT227 and CS301.",
            decomposition_types=(DecompositionType.HYBRID, DecompositionType.COMPARATIVE),
            requirements=(
                InformationRequirement(
                    id="req_1",
                    parent_question_id="Q1",
                    query="Prerequisites of IT227",
                    produces=(OutputVariable(name="it227_prereqs", value_type="list"),),
                ),
                InformationRequirement(
                    id="req_2",
                    parent_question_id="Q1",
                    query="Prerequisites of CS301",
                    produces=(OutputVariable(name="cs301_prereqs", value_type="list"),),
                ),
                InformationRequirement(
                    id="req_3",
                    parent_question_id="Q1",
                    query="Compare $req_1.it227_prereqs and $req_2.cs301_prereqs",
                    operation="COMPARE",
                    depends_on=("req_1", "req_2"),
                    bindings=(
                        VariableBinding(target_field="left", producer_requirement_id="req_1", variable_name="it227_prereqs"),
                        VariableBinding(target_field="right", producer_requirement_id="req_2", variable_name="cs301_prereqs"),
                    ),
                ),
            ),
        )
        dec, _, _ = _run_node9("Compare prerequisites of IT227 and CS301.", proposal=prop)
        assert dec.structural_valid is True
        assert len(dec.requirements) == 3
        assert len(dec.dependency_edges) == 2
        assert compute_dependency_depth(dec.requirements) == 2

    @pytest.mark.parametrize(
        "dtype,q",
        [
            (DecompositionType.AGGREGATION, "How many total credits are required for B.Tech ICT?"),
            (DecompositionType.FILTERED_SET, "List 4-credit electives in Autumn 2025-26 excluding ML."),
            (DecompositionType.CONDITIONAL, "If I fail a core course, what is the repeat policy?"),
        ],
    )
    def test_aggregation_filtered_set_conditional_types(self, dtype, q):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            standalone_query=q,
            decomposition_types=(dtype,),
            requirements=(InformationRequirement(id="req_1", parent_question_id="Q1", query=q),),
        )
        dec, _, _ = _run_node9(q, proposal=prop)
        assert dec.structural_valid is True
        assert dtype in dec.decomposition_types


class TestNode9ConstraintsAndLogicalOperators:
    def test_scoped_constraints_all_scopes(self):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            standalone_query="For 2024 batch, list electives in B.Tech ICT excluding ML.",
            requirements=(
                InformationRequirement(
                    id="req_1",
                    parent_question_id="Q1",
                    query="List electives in B.Tech ICT excluding ML for 2024 batch",
                ),
            ),
            constraints=(
                ScopedConstraint(
                    constraint_id="c1",
                    kind="admission_batch",
                    value="2024",
                    scope=ConstraintScopeLevel.GLOBAL,
                    operator=LogicalOperator.AND,
                    negated=False,
                ),
                ScopedConstraint(
                    constraint_id="c2",
                    kind="exclusion",
                    value="ML",
                    scope=ConstraintScopeLevel.SUBQUERY,
                    target_ids=("req_1",),
                    operator=LogicalOperator.NOT,
                    negated=True,
                ),
                ScopedConstraint(
                    constraint_id="c3",
                    kind="programme",
                    value="B.Tech ICT",
                    scope=ConstraintScopeLevel.ENTITY,
                    target_ids=("prog:btech_ict",),
                    operator=LogicalOperator.OR,
                    negated=False,
                ),
            ),
        )
        dec, _, _ = _run_node9(
            "For 2024 batch, list electives in B.Tech ICT excluding ML.",
            proposal=prop,
        )
        assert dec.structural_valid is True
        scopes = {c.scope for c in dec.constraints}
        assert ConstraintScopeLevel.GLOBAL in scopes
        assert ConstraintScopeLevel.SUBQUERY in scopes
        assert ConstraintScopeLevel.ENTITY in scopes
        assert any(c.negated and c.value == "ML" for c in dec.constraints)
        assert any(c.operator == LogicalOperator.OR for c in dec.constraints)


class TestNode9LocalStructuralValidation:
    def test_duplicate_requirement_ids_rejected(self):
        reqs = (
            InformationRequirement(id="req_1", parent_question_id="Q1", query="A"),
            InformationRequirement(id="req_1", parent_question_id="Q1", query="B"),
        )
        valid, errors = validate_decomposition_structure(reqs, ())
        assert valid is False
        assert any("duplicate" in e.lower() for e in errors)

    def test_dangling_dependency_id_rejected(self):
        reqs = (
            InformationRequirement(id="req_1", parent_question_id="Q1", query="A", depends_on=("req_missing",)),
        )
        valid, errors = validate_decomposition_structure(reqs, ())
        assert valid is False
        assert any("dangling" in e.lower() or "missing" in e.lower() or "unknown" in e.lower() for e in errors)

    def test_self_dependency_rejected(self):
        reqs = (
            InformationRequirement(id="req_1", parent_question_id="Q1", query="A", depends_on=("req_1",)),
        )
        valid, errors = validate_decomposition_structure(reqs, ())
        assert valid is False
        assert any("self" in e.lower() or "cycle" in e.lower() for e in errors)

    def test_two_node_cycle_rejected(self):
        reqs = (
            InformationRequirement(id="req_1", parent_question_id="Q1", query="A", depends_on=("req_2",)),
            InformationRequirement(id="req_2", parent_question_id="Q1", query="B", depends_on=("req_1",)),
        )
        valid, errors = validate_decomposition_structure(reqs, ())
        assert valid is False
        assert any("cycle" in e.lower() for e in errors)

    def test_three_node_cycle_rejected(self):
        reqs = (
            InformationRequirement(id="req_1", parent_question_id="Q1", query="A", depends_on=("req_3",)),
            InformationRequirement(id="req_2", parent_question_id="Q1", query="B", depends_on=("req_1",)),
            InformationRequirement(id="req_3", parent_question_id="Q1", query="C", depends_on=("req_2",)),
        )
        valid, errors = validate_decomposition_structure(reqs, ())
        assert valid is False
        assert any("cycle" in e.lower() for e in errors)

    def test_invalid_binding_producer_variable_rejected(self):
        reqs = (
            InformationRequirement(
                id="req_1",
                parent_question_id="Q1",
                query="A",
                produces=(OutputVariable(name="x", value_type="str"),),
            ),
            InformationRequirement(
                id="req_2",
                parent_question_id="Q1",
                query="B",
                depends_on=("req_1",),
                bindings=(
                    VariableBinding(
                        target_field="slot",
                        producer_requirement_id="req_1",
                        variable_name="nonexistent_var",
                    ),
                ),
            ),
        )
        valid, errors = validate_decomposition_structure(reqs, ())
        assert valid is False
        assert any("binding" in e.lower() or "variable" in e.lower() or "produce" in e.lower() for e in errors)

    def test_binding_without_dependency_edge_rejected(self):
        reqs = (
            InformationRequirement(
                id="req_1",
                parent_question_id="Q1",
                query="A",
                produces=(OutputVariable(name="x", value_type="str"),),
            ),
            InformationRequirement(
                id="req_2",
                parent_question_id="Q1",
                query="B",
                depends_on=(),
                bindings=(
                    VariableBinding(
                        target_field="slot",
                        producer_requirement_id="req_1",
                        variable_name="x",
                    ),
                ),
            ),
        )
        valid, errors = validate_decomposition_structure(reqs, ())
        assert valid is False


class TestNode9LimitsWithoutSilentTruncation:
    def test_max_requirements_per_parent_flags_incomplete_no_silent_truncation(self):
        limits = DecompositionLimits(max_requirements_per_parent=2, max_dependency_depth=3, max_dependency_edges=10)
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            standalone_query="Multi-part query",
            requirements=(
                InformationRequirement(id="req_1", parent_question_id="Q1", query="Part 1"),
                InformationRequirement(id="req_2", parent_question_id="Q1", query="Part 2"),
                InformationRequirement(id="req_3", parent_question_id="Q1", query="Part 3"),
            ),
        )
        dec, _, _ = _run_node9("Multi-part query", proposal=prop, limits=limits)
        assert dec.incomplete_due_to_limits is True
        assert any("limit" in d.lower() for d in dec.diagnostics)

    def test_max_dependency_depth_exceeded_flags_incomplete(self):
        limits = DecompositionLimits(max_requirements_per_parent=5, max_dependency_depth=2, max_dependency_edges=10)
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            standalone_query="Deep chain",
            requirements=(
                InformationRequirement(id="req_1", parent_question_id="Q1", query="Step 1"),
                InformationRequirement(id="req_2", parent_question_id="Q1", query="Step 2", depends_on=("req_1",)),
                InformationRequirement(id="req_3", parent_question_id="Q1", query="Step 3", depends_on=("req_2",)),
            ),
        )
        dec, _, _ = _run_node9("Deep chain", proposal=prop, limits=limits)
        assert dec.incomplete_due_to_limits is True
        assert any("depth" in d.lower() for d in dec.diagnostics)

    def test_max_edges_exceeded_flags_incomplete(self):
        limits = DecompositionLimits(max_requirements_per_parent=5, max_dependency_depth=3, max_dependency_edges=1)
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            standalone_query="Fan-in",
            requirements=(
                InformationRequirement(id="req_1", parent_question_id="Q1", query="A"),
                InformationRequirement(id="req_2", parent_question_id="Q1", query="B"),
                InformationRequirement(id="req_3", parent_question_id="Q1", query="C", depends_on=("req_1", "req_2")),
            ),
        )
        dec, _, _ = _run_node9("Fan-in", proposal=prop, limits=limits)
        assert dec.incomplete_due_to_limits is True
        assert any("edge" in d.lower() for d in dec.diagnostics)

    def test_cycle_in_proposal_marks_structural_invalid(self):
        prop = SharedSemanticProposal(
            source=ProcessingMode.SEMANTIC,
            standalone_query="Cyclic",
            requirements=(
                InformationRequirement(id="req_1", parent_question_id="Q1", query="A", depends_on=("req_2",)),
                InformationRequirement(id="req_2", parent_question_id="Q1", query="B", depends_on=("req_1",)),
            ),
        )
        dec, _, _ = _run_node9("Cyclic", proposal=prop)
        assert dec.structural_valid is False
        assert any("cycle" in d.lower() for d in dec.diagnostics)
