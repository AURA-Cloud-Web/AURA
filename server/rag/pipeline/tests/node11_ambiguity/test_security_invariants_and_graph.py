"""Security, immutability/property invariants, and AuraChatGraph._n_understand integration tests for Node 11."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from pipeline.ambiguity import (
    AmbiguityResolutionEngine,
    PendingClarificationStore,
    ResolutionDecision,
)
from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.understanding.semantic_schemas import (
    EntityMention,
    InformationRequirement,
    ResolutionStatus,
)

from .conftest import make_input, make_understanding


class TestInvariantsAndAsync:
    def test_original_understanding_never_mutated_across_all_paths(self, engine, initials_choices):
        und = make_understanding(
            "What is PM's office?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="PM", normalized_form="PM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        snapshot_before = und.model_dump()
        res = engine.resolve(make_input(und, faculty_initials_choices=initials_choices))
        assert und.model_dump() == snapshot_before
        assert res.original_understanding.model_dump() == snapshot_before
        assert res.reconciled_understanding.rewrite.standalone_query != und.rewrite.standalone_query

    def test_async_aresolve_matches_sync_resolve(self, engine, initials_choices):
        und = make_understanding(
            "What is PM's office?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="PM", normalized_form="PM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        inp = make_input(und, faculty_initials_choices=initials_choices)
        sync_res = engine.resolve(inp)
        async_res = asyncio.run(engine.aresolve(inp))
        assert async_res.overall_decision == sync_res.overall_decision
        assert async_res.reconciled_understanding.rewrite.standalone_query == sync_res.reconciled_understanding.rewrite.standalone_query
        assert async_res.diagnostics.llm_calls == 0


class TestAuraChatGraphIntegration:
    def _make_stub_graph(self, sem_result, amb_engine):
        g = AuraChatGraph.__new__(AuraChatGraph)
        g.understander = None
        g.semantic_engine = SimpleNamespace(
            understand=lambda _u_input: sem_result,
            entity_index=getattr(amb_engine, "entity_index", None),
        )
        g.ambiguity_engine = amb_engine
        g.pipeline = SimpleNamespace(
            faculty_initials_choices={
                "AM": ("Amit Mankodi", "Arpit Mehta"),
                "PM": ("Prasenjit Majumder",),
            }
        )
        return g

    def test_graph_n_understand_short_circuits_on_ask_clarification(self, sample_entity_index):
        sem = make_understanding(
            "What is AM's office?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="AM", normalized_form="AM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        amb_eng = AmbiguityResolutionEngine(entity_index=sample_entity_index, clarification_store=PendingClarificationStore())
        g = self._make_stub_graph(sem, amb_eng)
        state = {
            "query": "What is AM's office?",
            "history": [],
            "thread_id": "t_graph_1",
            "identity": SimpleNamespace(erp_id="202301001", role="student"),
        }
        out = g._n_understand(state)
        assert out.get("ambiguity_resolution") is not None
        assert out["ambiguity_resolution"].overall_decision == ResolutionDecision.ASK_CLARIFICATION
        assert out.get("result") is not None
        assert out["result"]["needs_clarification"] is True
        assert out["result"]["failure_stage"] == "ambiguity_resolution"
        assert len(out["result"]["clarification_options"]) == 2

    def test_graph_n_understand_reconciles_on_auto_resolve(self, sample_entity_index):
        sem = make_understanding(
            "What is PM's office?",
            mentions=(
                EntityMention(
                    id="E1", surface_form="PM", normalized_form="PM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q1",), subquery_refs=("R1",),
                ),
            ),
        )
        amb_eng = AmbiguityResolutionEngine(entity_index=sample_entity_index, clarification_store=PendingClarificationStore())
        g = self._make_stub_graph(sem, amb_eng)
        state = {
            "query": "What is PM's office?",
            "history": [],
            "thread_id": "t_graph_2",
            "identity": SimpleNamespace(erp_id="202301001", role="student"),
        }
        out = g._n_understand(state)
        assert out.get("result") is None
        assert out["ambiguity_resolution"].overall_decision == ResolutionDecision.AUTO_RESOLVE
        assert "Prasenjit Majumder" in out["standalone_query"]

    def test_graph_n_understand_partial_continue_appends_clarification_prefix(self, sample_entity_index):
        r1 = InformationRequirement(id="R1", parent_question_id="Q1", query="What are the library hours?")
        r2 = InformationRequirement(id="R2", parent_question_id="Q2", query="What is AM's office?")
        sem = make_understanding(
            "What are the library hours and what is AM's office?",
            requirements=(r1, r2),
            mentions=(
                EntityMention(
                    id="E1", surface_form="AM", normalized_form="AM",
                    entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS,
                    parent_question_refs=("Q2",), subquery_refs=("R2",),
                ),
            ),
        )
        amb_eng = AmbiguityResolutionEngine(entity_index=sample_entity_index, clarification_store=PendingClarificationStore())
        g = self._make_stub_graph(sem, amb_eng)
        state = {
            "query": "What are the library hours and what is AM's office?",
            "history": [],
            "thread_id": "t_graph_3",
            "identity": SimpleNamespace(erp_id="202301001", role="student"),
        }
        out = g._n_understand(state)
        assert out.get("result") is None
        assert out["ambiguity_resolution"].overall_decision == ResolutionDecision.PARTIAL_CONTINUE
        assert len(out.get("prefix_parts", [])) >= 1

    def test_graph_n_understand_fault_injection_degrades_safely(self):
        sem = make_understanding("What are the library hours?")
        broken_engine = SimpleNamespace(resolve=lambda _inp: (_ for _ in ()).throw(RuntimeError("boom")))
        g = self._make_stub_graph(sem, broken_engine)
        state = {"query": "What are the library hours?", "history": []}
        out = g._n_understand(state)
        assert out.get("result") is None
        assert out["standalone_query"] == "What are the library hours?"
