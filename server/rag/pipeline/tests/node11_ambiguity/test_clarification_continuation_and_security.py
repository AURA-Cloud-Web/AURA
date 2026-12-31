"""Node 11 Stage 11.7: Multilingual Clarification, State Store, Continuation, Security & Graph Integration."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from pipeline.ambiguity import (
    AmbiguityResolutionEngine,
    AmbiguityType,
    CandidateCoverage,
    CandidateSetAssessment,
    ClarificationOption,
    ClarificationRequest,
    ClarificationStatus,
    ContinuationAction,
    InventoryAmbiguityRecord,
    Materiality,
    PendingClarificationStore,
    RankedCandidate,
    ResolutionBudget,
    ResolutionDecision,
    ResolutionRecord,
    ResolutionRisk,
    UnresolvedCondition,
)
from pipeline.ambiguity.clarification import build_clarification_request
from pipeline.ambiguity.continuation import handle_pending_continuation
from pipeline.ambiguity.state_store import ClarificationReplayError, ClarificationVersionConflictError
from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.understanding.semantic_schemas import (
    AuthorizationScope,
    EntityMention,
    InformationRequirement,
    ResolutionStatus,
)

from .conftest import make_input, make_understanding


def _make_blocking_record(mention: str = "AM", candidates: tuple[RankedCandidate, ...] = ()) -> ResolutionRecord:
    amb = InventoryAmbiguityRecord(
        ambiguity_id="AMB_1", source_stage="node10", condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
        ambiguity_type=AmbiguityType.FACULTY_IDENTITY, mention=mention, normalized_mention=mention.lower(),
        parent_question_id="Q1", subquery_ids=("R1",),
    )
    cands = candidates or (
        RankedCandidate(candidate_id="faculty:amit_mankodi", entity_type="FACULTY", canonical_name="Amit Mankodi", score=0.65),
        RankedCandidate(candidate_id="faculty:arpit_mehta", entity_type="FACULTY", canonical_name="Arpit Mehta", score=0.65),
    )
    return ResolutionRecord(
        ambiguity_id="AMB_1", ambiguity=amb,
        assessment=CandidateSetAssessment(ambiguity_id="AMB_1", candidates=cands, compatible_candidates=cands, coverage=CandidateCoverage.MULTIPLE_CANDIDATES),
        materiality=Materiality.MATERIAL, risk=ResolutionRisk.MODERATE, decision=ResolutionDecision.ASK_CLARIFICATION,
    )


class TestMultilingualClarificationAndStore:
    @pytest.mark.parametrize(
        "query,expected_lang,expected_marker",
        [
            ("Who is AM?", "en", "Which"),
            ("AM કોણ છે?", "gu", "તમે"),
            ("AM कौन हैं?", "hi", "आप"),
            ("AM kaun hai batao?", "hinglish", "Aap"),
            ("AM kone che batavo?", "gujlish", "Tame"),
        ],
    )
    def test_generates_clarification_in_user_language(self, query, expected_lang, expected_marker):
        req = build_clarification_request((_make_blocking_record(),), make_input(make_understanding(query)))
        assert req is not None and req.language == expected_lang and expected_marker in req.question and len(req.options) == 2 and req.allow_free_text

    def test_partitions_large_candidate_set_and_store_lifecycle(self):
        cands = tuple(RankedCandidate(candidate_id=f"c_{i}", entity_type="FACULTY", canonical_name=f"Faculty Member {i}", score=0.6, metadata={"department": "ICT" if i < 4 else "Mathematics"}) for i in range(8))
        req_part = build_clarification_request((_make_blocking_record("Prof. X", cands),), make_input(make_understanding("Who is Prof. X?"), budget=ResolutionBudget(max_clarification_options=4)))
        assert req_part is not None and len(req_part.options) <= 4 and req_part.is_partitioned is True

        sample_req = ClarificationRequest(
            clarification_id="clr_test", ambiguity_ids=("AMB_1",), question="Which one?",
            options=(
                ClarificationOption(option_id="opt_1", index=1, label="Amit Mankodi", canonical_id="faculty:amit_mankodi", entity_type="FACULTY"),
                ClarificationOption(option_id="opt_2", index=2, label="Arpit Mehta", canonical_id="faculty:arpit_mehta", entity_type="FACULTY"),
            ),
            allow_multiple_selection=True,
        )
        now = 1000.0
        store = PendingClarificationStore(clock=lambda: now)
        rec = store.create(user_id="user_a", thread_id="thread_1", request_id="req_1", original_query="Who is AM?", clarification_request=sample_req, allowed_roles=("public", "student"), effective_role="student", ttl_seconds=60)
        assert store.get_active("user_a", "thread_1") is not None and rec.state_version == 1
        assert store.get_active("user_b", "thread_1") is None and store.get_active("user_a", "thread_2") is None

        with pytest.raises(ClarificationVersionConflictError):
            store.transition(user_id="user_a", thread_id="thread_1", clarification_id=rec.clarification_id, expected_version=99, new_status=ClarificationStatus.RESOLVED)
        resolved = store.transition(user_id="user_a", thread_id="thread_1", clarification_id=rec.clarification_id, expected_version=1, new_status=ClarificationStatus.RESOLVED, resolved_selection=("faculty:amit_mankodi",))
        assert resolved.status == ClarificationStatus.RESOLVED and resolved.state_version == 2
        with pytest.raises(ClarificationReplayError):
            store.transition(user_id="user_a", thread_id="thread_1", clarification_id=rec.clarification_id, expected_version=2, new_status=ClarificationStatus.RESOLVED)

        store.create(user_id="user_a", thread_id="thread_ttl", request_id="req_2", original_query="Who is AM?", clarification_request=sample_req, allowed_roles=("public", "student"), effective_role="student", ttl_seconds=60)
        now = 1061.0
        assert store.get_active("user_a", "thread_ttl") is None


class TestContinuationAndEngineBranches:
    def _seed_store(self, *, clock=None) -> PendingClarificationStore:
        store = PendingClarificationStore(clock=clock)
        req = ClarificationRequest(
            clarification_id="clr_am", ambiguity_ids=("AMB_1",), question="Which one?",
            options=(
                ClarificationOption(option_id="opt_1", index=1, label="Amit Mankodi", canonical_id="faculty:amit_mankodi", entity_type="FACULTY", aliases=("Mankodi",)),
                ClarificationOption(option_id="opt_2", index=2, label="Arpit Mehta", canonical_id="faculty:arpit_mehta", entity_type="FACULTY", aliases=("Mehta",)),
            ),
            allow_multiple_selection=True,
        )
        store.create(user_id="202301001", thread_id="thread_1", request_id="req_prev", original_query="What is AM's office room?", clarification_request=req, allowed_roles=("public", "student"), effective_role="student", ttl_seconds=900)
        return store

    @pytest.mark.parametrize("reply,expected_label", [("1", "Amit Mankodi"), ("the second one", "Arpit Mehta"), ("Amit Mankodi", "Amit Mankodi"), ("Mankodi", "Amit Mankodi")])
    def test_selects_single_option(self, reply, expected_label):
        res = handle_pending_continuation(make_input(make_understanding(reply)), self._seed_store())
        assert res.matched_pending and res.action == ContinuationAction.RESOLVED_SINGLE and res.selected_options[0].label == expected_label

    def test_continuation_actions_unit_and_calendar_guard(self):
        assert handle_pending_continuation(make_input(make_understanding("both")), self._seed_store()).action == ContinuationAction.RESOLVED_MULTIPLE
        assert handle_pending_continuation(make_input(make_understanding("neither")), self._seed_store()).action == ContinuationAction.NEITHER_RECLARIFY
        assert handle_pending_continuation(make_input(make_understanding("cancel")), self._seed_store()).action == ContinuationAction.CANCELLED

        r_corr = handle_pending_continuation(make_input(make_understanding("actually I meant Prof. Shruti Bhilare")), self._seed_store())
        assert r_corr.action == ContinuationAction.CORRECTION_RE_EVALUATE and "Shruti Bhilare" in (r_corr.free_text_value or "")

        s_topic = self._seed_store()
        r_topic = handle_pending_continuation(make_input(make_understanding("What are the hostel mess timings for dinner at DAU?")), s_topic)
        assert not r_topic.matched_pending and r_topic.action == ContinuationAction.SUPERSEDED_TOPIC_CHANGE and s_topic.get_active("202301001", "thread_1") is None

        r_auth = handle_pending_continuation(make_input(make_understanding("1"), auth_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",), user_id="202301001", thread_id="thread_1", authenticated=False)), self._seed_store())
        assert r_auth.action == ContinuationAction.INVALIDATED_AUTH

        class _FakePrecheck:
            pending_task_ref = object()
            reason_codes = ()
            action_candidates = ()
            requires_confirmation = True
            route_hint = "calendar"
            privacy_status = "clear"
            target_scope = "self"
            prohibited_actions = ()

        r_cal = handle_pending_continuation(make_input(make_understanding("1"), precheck_result=_FakePrecheck()), self._seed_store())
        assert not r_cal.matched_pending and r_cal.action == ContinuationAction.NONE

    def test_engine_continuation_and_store_clear_paths(self, sample_entity_index, initials_choices):
        def _start_pending(clock=None):
            store = PendingClarificationStore(clock=clock)
            eng = AmbiguityResolutionEngine(entity_index=sample_entity_index, clarification_store=store)
            und1 = make_understanding("What is AM's office?", mentions=(EntityMention(id="E1", surface_form="AM", normalized_form="AM", entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS, parent_question_refs=("Q1",), subquery_refs=("R1",)),))
            r1 = eng.resolve(make_input(und1, faculty_initials_choices=initials_choices))
            assert r1.overall_decision == ResolutionDecision.ASK_CLARIFICATION
            return eng, store, r1

        eng, store, r1 = _start_pending()
        with pytest.raises(ClarificationVersionConflictError):
            store.transition(user_id="202301001", thread_id="thread_1", clarification_id=r1.pending_clarification.clarification_id, expected_version=99, new_status=ClarificationStatus.CANCELLED)
        store.transition(user_id="202301001", thread_id="thread_1", clarification_id=r1.pending_clarification.clarification_id, expected_version=r1.pending_clarification.state_version, new_status=ClarificationStatus.CANCELLED)
        with pytest.raises(ClarificationReplayError):
            store.transition(user_id="202301001", thread_id="thread_1", clarification_id=r1.pending_clarification.clarification_id, expected_version=r1.pending_clarification.state_version + 1, new_status=ClarificationStatus.RESOLVED)
        store.clear_scope("202301001", "thread_1")
        assert store.get_active("202301001", "thread_1", include_terminal=True) is None

        resumed, _, _ = _start_pending()
        result = resumed.resolve(make_input(make_understanding("1", request_id="resumed")))
        assert "office" in result.reconciled_understanding.decomposition.requirements[0].query

        eng_b, _, _ = _start_pending()
        assert eng_b.resolve(make_input(make_understanding("both", request_id="r2"))).overall_decision == ResolutionDecision.PRESERVE_MULTIPLE

        eng_c, _, _ = _start_pending()
        assert eng_c.resolve(make_input(make_understanding("cancel", request_id="r3"))).continuation.action == ContinuationAction.CANCELLED

        eng_n, _, _ = _start_pending()
        assert eng_n.resolve(make_input(make_understanding("neither", request_id="r4"))).continuation.action == ContinuationAction.NEITHER_RECLARIFY
        assert eng_n.resolve(make_input(make_understanding("neither", request_id="r5"))).continuation.action == ContinuationAction.ATTEMPT_LIMIT_REACHED

        eng_cr, _, _ = _start_pending()
        r_cr = eng_cr.resolve(make_input(make_understanding("actually I meant Prasenjit Majumder", request_id="r6")))
        assert r_cr.continuation.action == ContinuationAction.CORRECTION_RE_EVALUATE and "Prasenjit Majumder" in r_cr.reconciled_understanding.rewrite.standalone_query

        eng_a, _, _ = _start_pending()
        assert eng_a.resolve(make_input(make_understanding("1", request_id="r7"), auth_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",), user_id="202301001", thread_id="thread_1", authenticated=False))).continuation.action == ContinuationAction.INVALIDATED_AUTH

        now = [1_700_000_000.0]
        eng_exp, _, _ = _start_pending(clock=lambda: now[0])
        now[0] += 3600.0
        assert eng_exp.resolve(make_input(make_understanding("What are library hours?", request_id="r8"))).continuation is None


class TestInvariantsAndAuraChatGraphIntegration:
    def test_immutability_and_async_parity(self, engine, initials_choices):
        und = make_understanding("What is PM's office?", mentions=(EntityMention(id="E1", surface_form="PM", normalized_form="PM", entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS, parent_question_refs=("Q1",), subquery_refs=("R1",)),))
        snap = und.model_dump()
        inp = make_input(und, faculty_initials_choices=initials_choices)
        sync_res = engine.resolve(inp)
        async_res = asyncio.run(engine.aresolve(inp))
        assert und.model_dump() == snap and sync_res.original_understanding.model_dump() == snap
        assert async_res.overall_decision == sync_res.overall_decision and async_res.reconciled_understanding.rewrite.standalone_query == sync_res.reconciled_understanding.rewrite.standalone_query

    def test_graph_n_understand_integration_and_fault_resilience(self, sample_entity_index):
        def _graph(sem, amb_eng):
            g = AuraChatGraph.__new__(AuraChatGraph)
            g.understander = None
            g.semantic_engine = SimpleNamespace(understand=lambda _u: sem, entity_index=getattr(amb_eng, "entity_index", None))
            g.ambiguity_engine = amb_eng
            g.pipeline = SimpleNamespace(faculty_initials_choices={"AM": ("Amit Mankodi", "Arpit Mehta"), "PM": ("Prasenjit Majumder",)})
            return g

        amb_eng = AmbiguityResolutionEngine(entity_index=sample_entity_index, clarification_store=PendingClarificationStore())
        ident = SimpleNamespace(erp_id="202301001", role="student")

        # 1. ASK_CLARIFICATION short-circuits
        out1 = _graph(make_understanding("What is AM's office?", mentions=(EntityMention(id="E1", surface_form="AM", normalized_form="AM", entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS, parent_question_refs=("Q1",), subquery_refs=("R1",)),)), amb_eng)._n_understand({"query": "What is AM's office?", "history": [], "thread_id": "t_graph_1", "identity": ident})
        assert out1["ambiguity_resolution"].overall_decision == ResolutionDecision.ASK_CLARIFICATION and out1["result"]["needs_clarification"] and len(out1["result"]["clarification_options"]) == 2

        # 2. AUTO_RESOLVE reconciles
        out2 = _graph(make_understanding("What is PM's office?", mentions=(EntityMention(id="E1", surface_form="PM", normalized_form="PM", entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS, parent_question_refs=("Q1",), subquery_refs=("R1",)),)), amb_eng)._n_understand({"query": "What is PM's office?", "history": [], "thread_id": "t_graph_2", "identity": ident})
        assert out2.get("result") is None and out2["ambiguity_resolution"].overall_decision == ResolutionDecision.AUTO_RESOLVE and "Prasenjit Majumder" in out2["standalone_query"]

        # 3. PARTIAL_CONTINUE appends prefix
        sem3 = make_understanding("What are the library hours and what is AM's office?", requirements=(InformationRequirement(id="R1", parent_question_id="Q1", query="What are the library hours?"), InformationRequirement(id="R2", parent_question_id="Q2", query="What is AM's office?")), mentions=(EntityMention(id="E1", surface_form="AM", normalized_form="AM", entity_type="FACULTY", resolution_status=ResolutionStatus.AMBIGUOUS, parent_question_refs=("Q2",), subquery_refs=("R2",)),))
        out3 = _graph(sem3, amb_eng)._n_understand({"query": sem3.original_query, "history": [], "thread_id": "t_graph_3", "identity": ident})
        assert out3.get("result") is None and out3["ambiguity_resolution"].overall_decision == ResolutionDecision.PARTIAL_CONTINUE and len(out3.get("prefix_parts", [])) >= 1

        # 4. Fault injection degrades safely
        out4 = _graph(make_understanding("What are the library hours?"), SimpleNamespace(resolve=lambda _i: (_ for _ in ()).throw(RuntimeError("boom"))))._n_understand({"query": "What are the library hours?", "history": []})
        assert out4.get("result") is None and out4["standalone_query"] == "What are the library hours?"
