"""Tests for Stage 11.7: Multilingual Clarification Generation, PendingClarificationStore & ContinuationInterpreter."""
from __future__ import annotations

import pytest

from pipeline.ambiguity.clarification import build_clarification_request
from pipeline.ambiguity.continuation import handle_pending_continuation
from pipeline.ambiguity.schemas import (
    AmbiguityType,
    CandidateCoverage,
    CandidateSetAssessment,
    ClarificationOption,
    ClarificationRequest,
    ClarificationStatus,
    ContinuationAction,
    InventoryAmbiguityRecord,
    Materiality,
    RankedCandidate,
    ResolutionBudget,
    ResolutionDecision,
    ResolutionRecord,
    ResolutionRisk,
    UnresolvedCondition,
)
from pipeline.ambiguity.state_store import (
    ClarificationReplayError,
    ClarificationVersionConflictError,
    PendingClarificationStore,
)
from pipeline.understanding.semantic_schemas import AuthorizationScope

from .conftest import make_input, make_understanding


def _make_blocking_record(mention: str = "AM", candidates: tuple[RankedCandidate, ...] = ()) -> ResolutionRecord:
    amb = InventoryAmbiguityRecord(
        ambiguity_id="AMB_1",
        source_stage="node10",
        condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
        ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
        mention=mention,
        normalized_mention=mention.lower(),
        parent_question_id="Q1",
        subquery_ids=("R1",),
    )
    cands = candidates or (
        RankedCandidate(candidate_id="faculty:amit_mankodi", entity_type="FACULTY", canonical_name="Amit Mankodi", score=0.65),
        RankedCandidate(candidate_id="faculty:arpit_mehta", entity_type="FACULTY", canonical_name="Arpit Mehta", score=0.65),
    )
    ass = CandidateSetAssessment(
        ambiguity_id="AMB_1",
        candidates=cands,
        compatible_candidates=cands,
        coverage=CandidateCoverage.MULTIPLE_CANDIDATES,
    )
    return ResolutionRecord(
        ambiguity_id="AMB_1",
        ambiguity=amb,
        assessment=ass,
        materiality=Materiality.MATERIAL,
        risk=ResolutionRisk.MODERATE,
        decision=ResolutionDecision.ASK_CLARIFICATION,
    )


class TestMultilingualClarificationGeneration:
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
        und = make_understanding(query)
        inp = make_input(und)
        req = build_clarification_request((_make_blocking_record(),), inp)
        assert req is not None
        assert req.language == expected_lang
        assert expected_marker in req.question
        assert len(req.options) == 2
        assert req.allow_free_text is True

    def test_partitions_large_candidate_set_when_exceeding_max_options(self):
        cands = tuple(
            RankedCandidate(
                candidate_id=f"c_{i}",
                entity_type="FACULTY",
                canonical_name=f"Faculty Member {i}",
                score=0.6,
                metadata={"department": "ICT" if i < 4 else "Mathematics"},
            )
            for i in range(8)
        )
        und = make_understanding("Who is Prof. X?")
        inp = make_input(und, budget=ResolutionBudget(max_clarification_options=4))
        req = build_clarification_request((_make_blocking_record("Prof. X", cands),), inp)
        assert req is not None
        assert len(req.options) <= 4
        assert req.is_partitioned is True


class TestPendingClarificationStore:
    def _sample_req(self) -> ClarificationRequest:
        return ClarificationRequest(
            clarification_id="clr_test",
            ambiguity_ids=("AMB_1",),
            question="Which one did you mean for 'AM'?\n1. Amit Mankodi\n2. Arpit Mehta",
            options=(
                ClarificationOption(option_id="opt_1", index=1, label="Amit Mankodi", canonical_id="faculty:amit_mankodi", entity_type="FACULTY"),
                ClarificationOption(option_id="opt_2", index=2, label="Arpit Mehta", canonical_id="faculty:arpit_mehta", entity_type="FACULTY"),
            ),
            allow_multiple_selection=True,
        )

    def test_isolation_by_user_and_thread(self):
        store = PendingClarificationStore()
        rec = store.create(
            user_id="user_a",
            thread_id="thread_1",
            request_id="req_1",
            original_query="Who is AM?",
            clarification_request=self._sample_req(),
            allowed_roles=("public", "student"),
            effective_role="student",
        )
        assert store.get_active("user_a", "thread_1") is not None
        assert store.get_active("user_b", "thread_1") is None
        assert store.get_active("user_a", "thread_2") is None
        assert rec.state_version == 1

    def test_ttl_expiration(self):
        now = 1000.0
        store = PendingClarificationStore(clock=lambda: now)
        store.create(
            user_id="user_a",
            thread_id="thread_1",
            request_id="req_1",
            original_query="Who is AM?",
            clarification_request=self._sample_req(),
            allowed_roles=("public", "student"),
            effective_role="student",
            ttl_seconds=60,
        )
        now = 1061.0
        assert store.get_active("user_a", "thread_1") is None

    def test_cas_version_conflict_and_replay_protection(self):
        store = PendingClarificationStore()
        rec = store.create(
            user_id="user_a",
            thread_id="thread_1",
            request_id="req_1",
            original_query="Who is AM?",
            clarification_request=self._sample_req(),
            allowed_roles=("public", "student"),
            effective_role="student",
        )
        with pytest.raises(ClarificationVersionConflictError):
            store.transition(
                user_id="user_a",
                thread_id="thread_1",
                clarification_id=rec.clarification_id,
                expected_version=99,
                new_status=ClarificationStatus.RESOLVED,
            )
        resolved = store.transition(
            user_id="user_a",
            thread_id="thread_1",
            clarification_id=rec.clarification_id,
            expected_version=1,
            new_status=ClarificationStatus.RESOLVED,
            resolved_selection=("faculty:amit_mankodi",),
        )
        assert resolved.status == ClarificationStatus.RESOLVED
        assert resolved.state_version == 2
        with pytest.raises(ClarificationReplayError):
            store.transition(
                user_id="user_a",
                thread_id="thread_1",
                clarification_id=rec.clarification_id,
                expected_version=2,
                new_status=ClarificationStatus.RESOLVED,
            )


class TestContinuationInterpreter:
    def _seed_store(self, *, clock=None, ttl_seconds: int = 900) -> PendingClarificationStore:
        store = PendingClarificationStore(clock=clock)
        req = ClarificationRequest(
            clarification_id="clr_am",
            ambiguity_ids=("AMB_1",),
            question="Which one did you mean for 'AM'?\n1. Amit Mankodi\n2. Arpit Mehta",
            options=(
                ClarificationOption(option_id="opt_1", index=1, label="Amit Mankodi", canonical_id="faculty:amit_mankodi", entity_type="FACULTY", aliases=("Mankodi",)),
                ClarificationOption(option_id="opt_2", index=2, label="Arpit Mehta", canonical_id="faculty:arpit_mehta", entity_type="FACULTY", aliases=("Mehta",)),
            ),
            allow_multiple_selection=True,
        )
        store.create(
            user_id="202301001",
            thread_id="thread_1",
            request_id="req_prev",
            original_query="What is AM's office room?",
            clarification_request=req,
            allowed_roles=("public", "student"),
            effective_role="student",
            ttl_seconds=ttl_seconds,
        )
        return store

    @pytest.mark.parametrize("reply,expected_label", [
        ("1", "Amit Mankodi"),
        ("the second one", "Arpit Mehta"),
        ("Amit Mankodi", "Amit Mankodi"),
        ("Mankodi", "Amit Mankodi"),
    ])
    def test_selects_single_option_by_number_ordinal_label_or_alias(self, reply, expected_label):
        store = self._seed_store()
        inp = make_input(make_understanding(reply))
        res = handle_pending_continuation(inp, store)
        assert res.matched_pending is True
        assert res.action == ContinuationAction.RESOLVED_SINGLE
        assert res.selected_options[0].label == expected_label

    def test_selects_both_options(self):
        store = self._seed_store()
        inp = make_input(make_understanding("both"))
        res = handle_pending_continuation(inp, store)
        assert res.matched_pending is True
        assert res.action == ContinuationAction.RESOLVED_MULTIPLE
        assert len(res.selected_options) == 2

    def test_handles_neither_and_cancel(self):
        store1 = self._seed_store()
        res_neither = handle_pending_continuation(make_input(make_understanding("neither")), store1)
        assert res_neither.matched_pending is True
        assert res_neither.action == ContinuationAction.NEITHER_RECLARIFY

        store2 = self._seed_store()
        res_cancel = handle_pending_continuation(make_input(make_understanding("cancel")), store2)
        assert res_cancel.matched_pending is True
        assert res_cancel.action == ContinuationAction.CANCELLED

    def test_handles_correction_and_topic_change_superseding(self):
        store1 = self._seed_store()
        res_corr = handle_pending_continuation(make_input(make_understanding("actually I meant Prof. Shruti Bhilare")), store1)
        assert res_corr.matched_pending is True
        assert res_corr.action == ContinuationAction.CORRECTION_RE_EVALUATE
        assert "Shruti Bhilare" in (res_corr.free_text_value or "")

        store2 = self._seed_store()
        res_topic = handle_pending_continuation(
            make_input(make_understanding("What are the hostel mess timings for dinner at DAU?")),
            store2,
        )
        assert res_topic.matched_pending is False
        assert res_topic.action == ContinuationAction.SUPERSEDED_TOPIC_CHANGE
        assert store2.get_active("202301001", "thread_1") is None

    def test_invalidates_when_authorization_roles_downgrade(self):
        store = self._seed_store()
        inp = make_input(
            make_understanding("1"),
            auth_scope=AuthorizationScope(
                effective_role="public",
                allowed_roles=("public",),
                user_id="202301001",
                thread_id="thread_1",
                authenticated=False,
            ),
        )
        res = handle_pending_continuation(inp, store)
        assert res.matched_pending is True
        assert res.action == ContinuationAction.INVALIDATED_AUTH

    def test_never_consumes_pending_calendar_confirmation(self):
        store = self._seed_store()
        class _FakePrecheck:
            pending_task_ref = object()
            reason_codes = ()
            action_candidates = ()
            requires_confirmation = True
            route_hint = "calendar"
            privacy_status = "clear"
            target_scope = "self"
            prohibited_actions = ()

        inp = make_input(make_understanding("1"), precheck_result=_FakePrecheck())
        res = handle_pending_continuation(inp, store)
        assert res.matched_pending is False
        assert res.action == ContinuationAction.NONE
