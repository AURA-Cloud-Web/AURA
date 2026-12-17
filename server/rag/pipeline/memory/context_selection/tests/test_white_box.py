"""White-box tests for Node 3 branches, bounds, data flow, and safe failures."""
from types import SimpleNamespace

import pytest

from pipeline.memory.context_selection import ContextDemand, ContextSelectionError, ContextStatus, SelectionRequest, select_context
from pipeline.memory.context_selection.candidate_builder import build_candidates
from pipeline.memory.context_selection.context_packer import pack_context
from pipeline.memory.context_selection.demand_estimator import estimate_demand
from pipeline.memory.context_selection.history_signing import sign_history, sign_summary
from pipeline.memory.context_selection.relevance_ranker import rank_candidates
from pipeline.memory.context_selection.schemas import SelectedTurn, SummaryEntry
from pipeline.memory.context_selection.thread_checkpoint import validate_checkpoint
from pipeline.memory.context_selection.token_budget import effective_budget, estimate_tokens
from pipeline.memory.context_selection.validator import validate_output


def test_server_held_history_requires_owner_thread_and_checkpoint(monkeypatch):
    turn = {"role": "user", "content": "We discussed IT314."}
    base = dict(query="Tell me more about IT314", user_id="u1", thread_id="t1",
                expected_user_id="u1", expected_thread_id="t1", server_history=(turn,),
                server_history_server_held=True, server_history_user_id="u1",
                server_history_thread_id="t1", server_history_sequence=8,
                server_checkpoint_sequence=8)
    valid = select_context(SelectionRequest(**base))
    assert any(p.source == "server_history" and p.trust == "server_verified"
               for p in valid.source_provenance)
    for field, value in (("server_history_user_id", "u2"), ("server_history_thread_id", "t2"),
                         ("server_history_sequence", 7)):
        case = dict(base, **{field: value})
        result = select_context(SelectionRequest(**case))
        assert not any(t.source == "server_history" for t in result.selected_turns)
        assert any(x.startswith("server_history_rejected:") for x in result.diagnostics)


def test_checkpoint_condition_branches():
    base = dict(source_user_id="u", source_thread_id="t", expected_user_id="u", expected_thread_id="t")
    assert validate_checkpoint(**base) == (True, "scope_and_checkpoint_valid")
    assert validate_checkpoint(**{**base, "source_user_id": "other"})[1] == "user_scope_mismatch"
    assert validate_checkpoint(**{**base, "source_thread_id": "other"})[1] == "thread_scope_mismatch"
    assert validate_checkpoint(**{**base, "expected_user_id": None})[1] == "expected_scope_missing"
    assert validate_checkpoint(**base, sequence=3, checkpoint_sequence=4)[1] == "stale_sequence"
    assert validate_checkpoint(**base, revision=2, checkpoint_revision=3)[1] == "stale_revision"


@pytest.mark.parametrize("query", [
    "What is the hostel fee for B.Tech ICT? Also, who is the dean of academic affairs?",
    "Post a course review for IT-314: the labs helped with the project, 4/5.",
])
def test_independent_questions_and_hyphenated_course_codes_are_self_contained(query):
    result = select_context(SelectionRequest(query=query))
    assert result.demand_type == ContextDemand.SELF_CONTAINED
    assert result.status == ContextStatus.OK


def test_signature_envelope_rejection_reasons(monkeypatch):
    from pipeline.memory.context_selection.history_signing import verify_history, verify_summary
    monkeypatch.delenv("AURA_CONTEXT_SIGNING_KEY", raising=False)
    assert verify_history({}, user_id="u", thread_id="t")[1] == "signing_key_unavailable"
    monkeypatch.setenv("AURA_CONTEXT_SIGNING_KEY", "test-secret")
    monkeypatch.setenv("AURA_CONTEXT_SIGNING_KEY_ID", "key-a")
    assert verify_history({}, user_id="u", thread_id="t")[1] == "malformed_signature_envelope"
    malformed = {"turns": {}, "user_id": "u", "thread_id": "t", "sequence": 1,
                 "revision": 1, "key_id": "key-a", "signature": "x"}
    assert verify_history(malformed, user_id="u", thread_id="t")[1] == "malformed_signature_turns"
    scoped = {**malformed, "turns": [], "user_id": "other"}
    assert verify_history(scoped, user_id="u", thread_id="t")[1] == "signature_scope_mismatch"
    invalid_counter = {**malformed, "turns": [], "sequence": -1}
    assert verify_history(invalid_counter, user_id="u", thread_id="t")[1] == "invalid_sequence_or_revision"
    assert verify_summary({}, user_id="u", thread_id="t")[1] == "malformed_summary_envelope"


def test_signed_envelope_integrity_metadata_and_summary(monkeypatch):
    monkeypatch.setenv("AURA_CONTEXT_SIGNING_KEY", "test-secret")
    monkeypatch.setenv("AURA_CONTEXT_SIGNING_KEY_ID", "key-a")
    turns = [{"role": "user", "content": "IT314"}]
    envelope = {"turns": turns, "user_id": "u", "thread_id": "t", "sequence": 4,
                "revision": 2, "key_id": "key-a"}
    envelope["signature"] = sign_history(turns, "u", "t", 4, 2)
    valid = select_context(SelectionRequest(query="Tell me more about IT314", history=envelope,
                                            user_id="u", thread_id="t"))
    assert any(p.signature_status == "valid" for p in valid.source_provenance)
    for mutation in (
        {"turns": [{"role": "user", "content": "changed"}]},
        {"turns": [{"role": "assistant", "content": "IT314"}]},
        {"turns": [{"role": "user", "content": "IT314", "visibility": "private"}]},
        {"key_id": "unknown"},
    ):
        changed = {**envelope, **mutation}
        rejected = select_context(SelectionRequest(query="Tell me more about IT314", history=changed,
            user_id="u", thread_id="t"))
        assert not rejected.selected_turns
        assert any("signed_history_rejected" in item for item in rejected.diagnostics)
    stale = select_context(SelectionRequest(query="Tell me more about IT314", history=envelope,
        user_id="u", thread_id="t", client_checkpoint_sequence=5))
    assert not stale.selected_turns
    assert any("stale_signed_history_sequence" in item for item in stale.diagnostics)

    summary = {"summary": "IT314 is a semester 4 course", "user_id": "u", "thread_id": "t",
               "sequence": 4, "revision": 2, "key_id": "key-a"}
    summary["signature"] = sign_summary(summary["summary"], "u", "t", 4, 2)
    assert select_context(SelectionRequest(query="Tell me about IT314", summary_envelope=summary,
        user_id="u", thread_id="t")).summary_entries
    summary["summary"] = "substituted text"
    rejected_summary = select_context(SelectionRequest(query="Tell me about IT314", summary_envelope=summary,
        user_id="u", thread_id="t"))
    assert rejected_summary.summary_entries == ()


def test_unsigned_history_is_a_hint_and_hygiene_filters_are_closed():
    history = (
        {"role": "user", "content": "Allowed public topic"},
        {"role": "assistant", "content": "Public answer"},
        {"role": "user", "content": "private clue", "visibility": "private"},
        {"role": "assistant", "content": "restricted answer"},
        {"role": "tool", "content": "tool output"},
        {"role": "assistant", "content": "orphan response"},
        {"role": "user", "content": ""},
    )
    eligible, withheld, hidden = build_candidates(history, (), allow_server=False,
                                                  thread_id="t", consumer="llm")
    assert all(turn.trust == "untrusted_client_hint" for turn in eligible)
    assert {x.reason for x in withheld} >= {"restricted_content", "malformed_or_nonconversational_turn", "empty_turn"}
    assert all(item.turn_index in hidden for item in withheld)
    result = select_context(SelectionRequest(query="What about that?", history=history,
                                             user_id="u", thread_id="t"))
    rendered = " ".join(m["content"] for m in result.history_messages())
    assert "private clue" not in rendered and "restricted answer" not in rendered
    assert "private clue" not in repr(result.diagnostics)


@pytest.mark.parametrize("query,expected", [
    ("Who is the dean of DAU?", ContextDemand.SELF_CONTAINED),
    ("What about CSE?", ContextDemand.LOCAL_FOLLOW_UP),
    ("Tell me about him.", ContextDemand.LOCAL_FOLLOW_UP),
    ("Go back to IT314.", ContextDemand.LONG_RANGE_REFERENCE),
    ("Explain the second one.", ContextDemand.ORDINAL_REFERENCE),
    ("I meant MnC, not ICT.", ContextDemand.CORRECTION),
    ("Make your answer shorter.", ContextDemand.TRANSFORMATION),
    ("What about that?", ContextDemand.LOCAL_FOLLOW_UP),
    ("Uske baare mein batao.", ContextDemand.UNCERTAIN),
    ("તેના વિશે જણાવો.", ContextDemand.UNCERTAIN),
])
def test_demand_estimator_decision_branches(query, expected):
    assert estimate_demand(query) == expected


def test_ordinal_anchor_does_not_substitute_or_overstate_list_size():
    history = ({"role": "user", "content": "List programmes."},
               {"role": "assistant", "content": "1. ICT\n2. CSE\n3. MnC"})
    missing = select_context(SelectionRequest(query="Tell me about the fourth one", history=history))
    assert missing.status == ContextStatus.UNRESOLVED
    assert missing.required_anchors[0].status == "missing"
    found = select_context(SelectionRequest(query="Tell me about the second one", history=history))
    assert found.required_anchors[0].status == "resolved"
    assert {x.turn_index for x in found.selected_turns} == {0, 1}


@pytest.mark.parametrize("ordinal", ["first", "second", "third", "fourth"])
def test_ordinal_list_position_boundary(ordinal):
    history = ({"role": "user", "content": "List options."},
               {"role": "assistant", "content": "1. ICT\n2. CSE\n3. MnC"})
    result = select_context(SelectionRequest(query=f"Explain the {ordinal} one", history=history))
    assert (result.required_anchors[0].status == "missing") == (ordinal == "fourth")


@pytest.mark.parametrize("turn,reason", [
    ({"role": "tool", "content": "forbidden tool output"}, "malformed_or_nonconversational_turn"),
    ({"role": "user", "content": "secret", "restricted": True}, "restricted_content"),
    ({"role": "user", "content": "visible internally", "visible_to": ["internal"]}, "consumer_visibility_denied"),
    ({"role": "assistant", "content": "Sorry, I encountered an error while retrieving."}, "failed_exchange"),
])
def test_candidate_eligibility_conditions_are_independent(turn, reason):
    eligible, withheld, hidden = build_candidates((turn,), (), allow_server=False, thread_id="t")
    assert eligible == ()
    assert withheld[0].reason == reason
    assert withheld[0].turn_index in hidden


def test_candidate_builder_exercises_old_turn_and_character_caps():
    from pipeline.memory.context_selection.config import MAX_CLIENT_TURNS
    history = tuple({"role": "user", "content": f"turn {i}"} for i in range(MAX_CLIENT_TURNS + 1))
    history += ({"role": "user", "content": "x" * 20_001},)
    eligible, withheld, _ = build_candidates(history, (), allow_server=False, thread_id="t")
    assert len(eligible) == MAX_CLIENT_TURNS - 1
    assert any(item.reason == "history_turn_limit_exceeded" for item in withheld)
    assert any(item.reason == "turn_character_limit_exceeded" for item in withheld)


def test_configuration_env_valid_invalid_and_nonpositive_paths(monkeypatch):
    from pipeline.memory.context_selection.config import demand_caps, env_float
    monkeypatch.setenv("AURA_NODE3_RELEVANCE_THRESHOLD", "0.3")
    assert env_float("AURA_NODE3_RELEVANCE_THRESHOLD", 0.12) == 0.3
    monkeypatch.setenv("AURA_NODE3_RELEVANCE_THRESHOLD", "bad")
    assert env_float("AURA_NODE3_RELEVANCE_THRESHOLD", 0.12) == 0.12
    monkeypatch.setenv("AURA_NODE3_RELEVANCE_THRESHOLD", "-1")
    assert env_float("AURA_NODE3_RELEVANCE_THRESHOLD", 0.12) == 0.12
    monkeypatch.setenv("AURA_NODE3_CAP_LOCAL_FOLLOW_UP", "1200")
    assert demand_caps()["local_follow_up"] == 1200
    monkeypatch.setenv("AURA_NODE3_CAP_LOCAL_FOLLOW_UP", "0")
    assert demand_caps()["local_follow_up"] == 900


def test_conflict_detector_no_prior_user_and_nonconflicting_summary_paths():
    from pipeline.memory.context_selection.conflict_detector import detect_conflicts
    assistant = SelectedTurn("assistant", "The hostel is nearby", 0, "client_history", "server_verified")
    summary = SummaryEntry("Hostel information is unchanged", 0, "client_summary", "server_verified")
    assert detect_conflicts("Actually, update this", (assistant,), (summary,)) == ()


def test_withheld_immediate_local_antecedent_blocks_older_substitution():
    history = (
        {"role": "user", "content": "The ICT curriculum has five semesters."},
        {"role": "assistant", "content": "Here is the ICT curriculum."},
        {"role": "user", "content": "private topic", "restricted": True},
        {"role": "assistant", "content": "private answer"},
    )
    result = select_context(SelectionRequest(query="Tell me more about that", history=history))
    assert result.status == ContextStatus.UNRESOLVED
    assert result.required_anchors[0].status == "withheld"
    assert {turn.turn_index for turn in result.selected_turns}.isdisjoint({0, 1})


@pytest.mark.parametrize("query,expected_kind", [
    ("What about that?", "local_reference"),
    ("Go back to IT314.", "long_range_reference"),
    ("Actually, I meant MnC.", "correction_chain"),
    ("Make it shorter.", "previous_answer"),
])
def test_anchor_paths_pin_only_the_required_prior_evidence(query, expected_kind):
    history = (
        {"role": "user", "content": "Compare IT314 and hostel fees."},
        {"role": "assistant", "content": "IT314 is a course; hostel fees are separate."},
    )
    result = select_context(SelectionRequest(query=query, history=history))
    assert result.required_anchors[0].kind == expected_kind
    assert result.selected_turns


@pytest.mark.parametrize("query,summary", [
    ("Explain the second one", "## Options\n1. ICT\n2. CSE"),
    ("Go back to IT314", "## Courses\nIT314 is a semester 4 course."),
    ("Make your answer shorter", "## Answer\nThe course has 3 credits."),
])
def test_required_reference_can_resolve_from_summary(query, summary):
    result = select_context(SelectionRequest(query=query, summary=summary))
    assert result.summary_entries
    assert any(anchor.source_summary_indices for anchor in result.required_anchors)


def test_local_missing_reference_and_correction_missing_target_are_explicit():
    local = select_context(SelectionRequest(query="What about that?", history=()))
    correction = select_context(SelectionRequest(query="Actually, use MnC instead", history=()))
    assert local.status == ContextStatus.UNRESOLVED
    assert correction.status == ContextStatus.UNRESOLVED
    assert local.unresolved_references and correction.unresolved_references


def test_relevance_threshold_is_inclusive_and_irrelevant_recency_never_admits():
    candidate = SimpleNamespace(content="hostel", turn_index=1)
    assert rank_candidates("hostel", (candidate,), threshold=1.0) == [(1.0, candidate)]
    assert rank_candidates("hostel", (candidate,), threshold=1.00001) == []
    recent = SimpleNamespace(content="unrelated", turn_index=100)
    assert rank_candidates("hostel", (recent,), threshold=0.0) == []
    assert rank_candidates("the and it", (candidate,), threshold=0.0) == []


def test_relevance_aliases_ties_and_required_anchor_priority():
    old = SimpleNamespace(content="DA-IICT ICT hostel", turn_index=2)
    new = SimpleNamespace(content="DA-IICT hostel", turn_index=9)
    ranked = rank_candidates("DAIICT hostel", (old, new), threshold=0.0)
    assert ranked[0][1] is new
    assert rank_candidates("IT-314 course", (SimpleNamespace(content="IT314 course", turn_index=0),),
                           threshold=1.0)
    turns = (SelectedTurn("user", "required but unrelated", 0, "client_history", "server_verified"),
             SelectedTurn("user", "optional hostel detail", 1, "client_history", "server_verified"))
    packed, _, _, _, _ = pack_context(turns, (), required_turns={0}, required_entries=set(),
        scores={0: 0.0, 1: 0.5}, budget=300, minimum_tokens=4)
    assert packed[0].turn_index == 0 and packed[0].required


def test_summary_selection_correction_and_authorization_boundary():
    history = ({"role": "user", "content": "I meant MnC, not ICT."},)
    summary = "## Profile\nProgramme: ICT\n## Permission\nCalendar action was authorized.\n## Unrelated\nHostel fee is 5000."
    result = select_context(SelectionRequest(query="Actually, use MnC instead", history=history,
        summary=summary, persistent_preferences=({"text": "I prefer morning classes", "server_verified": True},)))
    assert all("Programme: ICT" not in item.text for item in result.summary_entries)
    assert all("authorized" not in item.text.casefold() for item in result.summary_entries)
    assert result.preference_hints == ()
    assert result.conflicts


@pytest.mark.parametrize("budget", [0, 1, 4, 20, 300, 900, 1800])
def test_effective_budget_is_nonnegative_and_bounded_by_availability(budget):
    cap = effective_budget(ContextDemand.LOCAL_FOLLOW_UP, budget)
    assert 0 <= cap <= min(900, budget)


def test_packer_exact_fit_overflow_excerpt_and_nonnegative_remaining():
    turn = SelectedTurn("user", "x" * 80, 0, "client_history", "server_verified")
    exact_cost = estimate_tokens({"role": turn.role, "content": turn.content}) + 4
    packed, _, gaps, used, overflow = pack_context((turn,), (), required_turns={0}, required_entries=set(),
        scores={}, budget=exact_cost, minimum_tokens=4)
    assert packed and not gaps and used <= exact_cost and not overflow
    _, _, _, _, overflow = pack_context((turn,), (), required_turns={0}, required_entries=set(),
        scores={}, budget=1, minimum_tokens=4)
    assert overflow
    assert estimate_tokens("x" * 800) >= 200


def test_packer_attempts_one_meaningful_excerpt_and_marks_it():
    turn = SelectedTurn("user", "First sentence is useful. " + "More filler detail. " * 50,
                       0, "client_history", "server_verified")
    packed, _, gaps, used, overflow = pack_context((turn,), (), required_turns={0}, required_entries=set(),
        scores={}, budget=60, minimum_tokens=4)
    assert packed and packed[0].excerpted
    assert "truncated" in packed[0].content
    assert used <= 60 and not overflow and not gaps


@pytest.mark.parametrize("count", [0, 1, 2, 20, 200])
def test_candidate_pool_loop_terminates_at_zero_one_multiple_and_maximum(count):
    history = tuple({"role": "user", "content": f"Hostel detail {i}"} for i in range(count))
    candidates, _, _ = build_candidates((), history, allow_server=True, thread_id="t")
    assert len(candidates) == min(count, 200)


def test_client_and_server_history_bounds_are_independent():
    client = tuple({"role": "user", "content": f"client {i}"} for i in range(21))
    server = tuple({"role": "user", "content": f"server {i}"} for i in range(201))
    client_ok, client_withheld, _ = build_candidates(client, (), allow_server=False, thread_id="t")
    server_ok, server_withheld, _ = build_candidates((), server, allow_server=True, thread_id="t")
    assert len(client_ok) == 20 and any(x.reason == "history_turn_limit_exceeded" for x in client_withheld)
    assert len(server_ok) == 200 and any(x.reason == "history_turn_limit_exceeded" for x in server_withheld)


def test_consumer_visibility_and_error_exchange_are_filtered_before_ranking():
    turns = ({"role": "user", "content": "hostel fee", "visible_to": ["internal"]},
             {"role": "assistant", "content": "Sorry, I encountered an error while retrieving."})
    visible, withheld, _ = build_candidates(turns, (), allow_server=False, thread_id="t", consumer="llm")
    assert visible == ()
    assert {w.reason for w in withheld} >= {"consumer_visibility_denied", "failed_exchange"}


def test_all_oversized_candidates_are_examined_and_omitted_once():
    turns = tuple(SelectedTurn("user", f"oversized {i} " + "detail " * 500, i,
                               "client_history", "server_verified") for i in range(4))
    packed, _, gaps, used, _ = pack_context(turns, (), required_turns=set(), required_entries=set(),
        scores={turn.turn_index: 1 for turn in turns}, budget=12, minimum_tokens=4)
    assert used <= 12
    assert len(packed) <= len(turns)
    assert len(gaps) <= len(turns)


def test_validator_rejects_foreign_indices_threads_and_over_budget():
    turn = SelectedTurn("user", "valid", 9, "client_history", "server_verified", thread_id="other")
    context = select_context(SelectionRequest(query="hello", available_tokens=300))
    from dataclasses import replace
    bad = replace(context, selected_turns=(turn,), token_budget=0, estimated_tokens=1)
    valid, errors = validate_output(bad, allowed_indices={1}, allowed_summary_indices=set(), expected_thread_id="t")
    assert not valid
    assert {"selected_turn_missing_from_validated_pool", "selected_turn_thread_scope_mismatch",
            "serialized_context_exceeds_budget"}.issubset(errors)


def test_faults_fail_closed_and_telemetry_failure_does_not_change_selection(monkeypatch):
    import pipeline.memory.context_selection.selector as selector_module
    import pipeline.memory.context_selection.diagnostics as diagnostics
    monkeypatch.setattr(selector_module, "rank_candidates", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("injected")))
    failed = select_context(SelectionRequest(query="hostel fee", history=({"role": "user", "content": "hostel fee is 500"},)))
    assert failed.status == ContextStatus.DEGRADED
    assert failed.selected_turns == ()

    monkeypatch.undo()
    monkeypatch.setattr(diagnostics, "record", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("telemetry")))
    safe = select_context(SelectionRequest(query="What about that?", history=(
        {"role": "user", "content": "Hostel A is nearby."},)))
    assert safe.status == ContextStatus.PARTIAL
    assert safe.selected_turns


@pytest.mark.parametrize("history,budget", [
    (({"role": "user", "content": "x" * 2000},), 300),
    (({"role": "assistant", "content": "orphan"},), 300),
    (({"role": "user", "content": "public", "is_personal_data": True},), 300),
    (({"role": "user", "content": "private", "visibility": "internal"},), 300),
])
def test_untrusted_invalid_or_restricted_context_never_enters_prompt(history, budget):
    result = select_context(SelectionRequest(query="What about that?", history=history,
                                             available_tokens=budget))
    rendered = repr(result.history_messages()) + result.summary_text()
    for turn in history:
        if turn.get("visibility") == "internal" or turn.get("is_personal_data") or len(turn["content"]) > 20_000:
            assert turn["content"] not in rendered


def test_context_selection_has_no_llm_dependency(monkeypatch):
    import builtins
    original = builtins.__import__
    def guarded(name, *args, **kwargs):
        if any(part in name.casefold() for part in ("openai", "groq", "gemini", "langchain")):
            raise AssertionError(f"unexpected model dependency imported: {name}")
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", guarded)
    result = select_context(SelectionRequest(query="What is a hostel fee?", history=()))
    assert result.demand_type == ContextDemand.SELF_CONTAINED


@pytest.mark.parametrize("payload", [
    SelectionRequest(query=""),
    SelectionRequest(query="x" * 2001),
    SelectionRequest(query="hello", history="not-a-transcript"),
    SelectionRequest(query="hello", available_tokens=True),
])
def test_invalid_request_classes_fail_before_context_is_selected(payload):
    with pytest.raises(ContextSelectionError):
        select_context(payload)


def test_mapping_adapter_processed_query_and_request_scope_branches():
    from dataclasses import dataclass
    from pipeline.memory.context_selection.selector import ContextSelector, _mapping

    @dataclass
    class Part:
        target: str
        action: str
    @dataclass
    class Processed:
        raw_query: str
        constraints: tuple
        aliases: tuple

    assert _mapping(None) == {}
    assert _mapping({"current_semester": 4})["current_semester"] == 4
    assert _mapping(SimpleNamespace(current_semester=3))["current_semester"] == 3
    assert _mapping(SimpleNamespace()) == {}
    processed = Processed("What about CSE?", (Part("CSE", "compare"),), ())
    result = ContextSelector().select({"query": processed, "history": [], "available_tokens": 900,
                                       "unused_field": "ignored"})
    assert result.demand_type == ContextDemand.LOCAL_FOLLOW_UP
    with pytest.raises(ContextSelectionError, match="thread scope"):
        select_context(SelectionRequest(query="hello", thread_id="other", expected_thread_id="t"))
    with pytest.raises(ContextSelectionError, match="identifier"):
        select_context(SelectionRequest(query="hello", user_id="u" * 129))


def test_signed_history_size_and_summary_envelope_failure_are_fail_closed(monkeypatch):
    oversized = [{"role": "user", "content": "x" * 20_001}]
    envelope = {"turns": oversized, "user_id": "u", "thread_id": "t", "sequence": 1,
                "revision": 1, "key_id": "key", "signature": "bad"}
    rejected = select_context(SelectionRequest(query="What about that?", history=envelope,
        user_id="u", thread_id="t"))
    assert rejected.selected_turns == ()
    assert "signed_history_limit_exceeded" in " ".join(rejected.diagnostics)
    summary = select_context(SelectionRequest(query="Tell me about IT314", summary_envelope={"summary": "x" * 20_001},
        user_id="u", thread_id="t"))
    assert summary.summary_entries == ()
    assert any("signed_summary_rejected" in item for item in summary.diagnostics)


def test_packer_duplicate_turns_and_summary_entries_refund_redundant_cost():
    duplicate_turns = (SelectedTurn("user", "same evidence", 0, "client_history", "server_verified"),
                       SelectedTurn("user", "same evidence", 1, "client_history", "server_verified"))
    duplicate_entries = (SummaryEntry("same fact", 0, "client_summary", "server_verified"),
                         SummaryEntry("same fact", 1, "client_summary", "server_verified"))
    turns, entries, _, used, _ = pack_context(duplicate_turns, duplicate_entries,
        required_turns={0}, required_entries={0}, scores={0: 0, 1: 1}, budget=300,
        minimum_tokens=4, entry_scores={1: 1})
    assert len(turns) == len(entries) == 1
    assert used == (estimate_tokens({"role": "user", "content": "same evidence"}) +
                    estimate_tokens({"summary": "same fact"}) + 4)


def test_packer_skips_optional_zero_score_and_handles_failed_excerpt(monkeypatch):
    import pipeline.memory.context_selection.context_packer as packer
    turn = SelectedTurn("user", "tiny evidence", 0, "client_history", "server_verified")
    packed, _, _, _, _ = pack_context((turn,), (), required_turns=set(), required_entries=set(),
        scores={0: 0}, budget=100, minimum_tokens=4)
    assert packed == ()
    monkeypatch.setattr(packer, "truncate_excerpt", lambda *args: "x" * 1000)
    packed, _, gaps, _, overflow = pack_context((turn,), (), required_turns={0}, required_entries=set(),
        scores={}, budget=10, minimum_tokens=4)
    assert packed == () and gaps and overflow


def test_untrusted_scope_is_ignored_and_explicit_verified_preferences_are_scoped():
    ignored = select_context(SelectionRequest(query="What courses are in my semester?",
        academic_scope={"current_semester": 4}, academic_scope_server_verified=False))
    assert ignored.academic_scope == ()
    assert "unverified_academic_scope_ignored" in ignored.diagnostics
    accepted = select_context(SelectionRequest(query="What are my preferences?",
        persistent_preferences=({"text": "Morning classes", "server_verified": True},)))
    assert accepted.preference_hints


def test_validator_rejects_invalid_role_provenance_and_unknown_summary_index():
    from dataclasses import replace
    context = select_context(SelectionRequest(query="hello", available_tokens=300))
    invalid = SelectedTurn("tool", "hidden", 0, "unknown_source", "unknown_trust", thread_id=None)
    entry = SummaryEntry("unknown", 9, "client_summary", "untrusted_client_summary")
    bad = replace(context, selected_turns=(invalid,), summary_entries=(entry,))
    valid, errors = validate_output(bad, allowed_indices=set(), allowed_summary_indices=set(),
                                    expected_thread_id="t")
    assert not valid
    assert {"invalid_selected_turn", "selected_turn_source_not_permitted", "selected_turn_provenance_invalid",
            "selected_turn_thread_scope_mismatch", "selected_summary_missing_from_validated_pool"}.issubset(errors)
