from pipeline.memory.context_selection import ContextDemand, ContextStatus, SelectionRequest, select_context


def test_self_contained_query_drops_unrelated_history():
    result = select_context(SelectionRequest(
        query="What is the hostel fee?",
        history=({"role": "user", "content": "Explain the campus library hours."},
                 {"role": "assistant", "content": "The library closes at 9 PM."}),
        user_id="u1", thread_id="t1", available_tokens=300,
    ))
    assert result.demand_type == ContextDemand.SELF_CONTAINED
    assert result.selected_turns == ()
    assert result.status == ContextStatus.OK


def test_current_turn_antecedent_does_not_require_previous_chat():
    result = select_context(SelectionRequest(
        query="According to DAU's About Us page, what CGPA out of four did its accreditation receive?",
        history=(), available_tokens=300,
    ))
    assert result.demand_type == ContextDemand.SELF_CONTAINED
    assert result.status == ContextStatus.OK
    assert not result.unresolved_references


def test_hindi_and_gujarati_local_references_pin_the_previous_exchange():
    history = ({"role": "user", "content": "Tell me about DAU's campus library."},
               {"role": "assistant", "content": "The Resource Centre has borrowing facilities."})
    for query in ("और उसी नीति में कर्मचारियों के लिए क्या नियम हैं?", "અને ત્યાં કેટલા પુસ્તકો મળે છે?"):
        result = select_context(SelectionRequest(query=query, history=history, available_tokens=1800))
        assert result.demand_type == ContextDemand.LOCAL_FOLLOW_UP
        assert {t.turn_index for t in result.selected_turns} == {0, 1}
        assert not result.unresolved_references


def test_ordinal_reference_pins_matching_ordered_list_and_marks_client_context():
    history = (
        {"role": "user", "content": "List the nearby hostels."},
        {"role": "assistant", "content": "Options:\n1. Hostel A\n2. Hostel B\n3. Hostel C"},
    )
    result = select_context(SelectionRequest(query="What about the second one?", history=history,
                                             user_id="u1", thread_id="t1", available_tokens=1800))
    assert result.demand_type == ContextDemand.ORDINAL_REFERENCE
    assert result.required_anchors[0].status == "resolved"
    assert {turn.turn_index for turn in result.selected_turns} == {0, 1}
    assert all(turn.required for turn in result.selected_turns)
    assert result.status == ContextStatus.PARTIAL
    assert "Unverified client context" in result.history_messages()[0]["content"]


def test_missing_ordinal_antecedent_is_unresolved_without_older_substitution():
    result = select_context(SelectionRequest(query="What about the second one?", history=(),
                                             user_id="u1", thread_id="t1"))
    assert result.status == ContextStatus.UNRESOLVED
    assert not result.selected_turns
    assert result.unresolved_references


def test_recent_irrelevant_turn_does_not_beat_relevant_older_exchange():
    history = (
        {"role": "user", "content": "Compare hostel A and hostel B."},
        {"role": "assistant", "content": "Hostel A costs 5000; Hostel B costs 7000."},
        {"role": "user", "content": "Tell me about the library."},
        {"role": "assistant", "content": "The library has study rooms."},
    )
    result = select_context(SelectionRequest(query="Which hostel is cheaper?", history=history,
                                             user_id="u1", thread_id="t1", available_tokens=1800))
    assert {t.turn_index for t in result.selected_turns} == {0, 1}


def test_relevant_summary_entry_is_selected_and_labeled_untrusted():
    result = select_context(SelectionRequest(query="What did we decide about hostel fees?",
        summary="## Decisions & Actions\nHostel fee comparison is still open.\n## Profile\nB.Tech ICT student.",
        user_id="u1", thread_id="t1", available_tokens=1800))
    assert result.summary_entries
    assert "hostel fee comparison" in result.summary_text().casefold()
    assert "Unverified client summary" in result.summary_text()
    assert result.status == ContextStatus.PARTIAL


def test_newer_explicit_correction_supersedes_matching_summary_entry():
    result = select_context(SelectionRequest(query="Actually, I am in semester 3.",
        history=({"role": "user", "content": "I am in semester 2."},),
        summary="## Profile\nStudent is in semester 2.", user_id="u1", thread_id="t1"))
    assert result.conflicts
    assert all(conflict.resolution != "unresolved" for conflict in result.conflicts)
    assert "semester 2" not in result.summary_text().casefold()


def test_budget_exceeded_and_required_context_gap_are_explicit():
    too_small = select_context(SelectionRequest(query="What about the second one?", available_tokens=1))
    assert too_small.status == ContextStatus.BUDGET_EXCEEDED
    history = ({"role": "user", "content": "Here are the options."},
               {"role": "assistant", "content": "1. " + "hostel " * 300})
    limited = select_context(SelectionRequest(query="What about the second one?", history=history,
                                              user_id="u1", thread_id="t1", available_tokens=24))
    assert limited.status in {ContextStatus.PARTIAL, ContextStatus.UNRESOLVED}
    assert limited.unresolved_references


def test_failed_exchange_is_withheld_as_a_whole():
    result = select_context(SelectionRequest(query="What about that?", history=(
        {"role": "user", "content": "The hostel closes at 10."},
        {"role": "assistant", "content": "Sorry, I encountered an error while retrieving."},
    ), user_id="u1", thread_id="t1"))
    assert result.selected_turns == ()
    assert result.withheld_turns
    assert result.status == ContextStatus.UNRESOLVED


def test_restricted_turn_is_withheld_and_duplicate_evidence_is_deduplicated():
    history = (
        {"role": "user", "content": "The course is IT314."},
        {"role": "assistant", "content": "IT314 is in semester 4."},
        {"role": "user", "content": "The course is IT314.", "restricted": True},
        {"role": "assistant", "content": "IT314 is in semester 4."},
    )
    result = select_context(SelectionRequest(query="What about IT314?", history=history,
        user_id="u1", thread_id="t1", available_tokens=900))
    assert all("IT314 is in semester 4." == t.content or "The course is IT314." == t.content
               for t in result.selected_turns)
    assert len([t for t in result.selected_turns if t.content == "The course is IT314."]) == 1
    assert any(x.reason == "restricted_content" for x in result.withheld_turns)


def test_verified_academic_scope_is_minimal_and_query_relevant():
    scope = {"programme_id": "ICT", "current_semester": 4, "erp_id": "private-id"}
    irrelevant = select_context(SelectionRequest(query="What is the hostel fee?", academic_scope=scope,
                                                 academic_scope_server_verified=True))
    relevant = select_context(SelectionRequest(query="What courses are in my current semester?", academic_scope=scope,
                                               academic_scope_server_verified=True))
    assert irrelevant.academic_scope == ()
    assert {(x.key, x.value) for x in relevant.academic_scope} == {("programme_id", "ICT"), ("current_semester", "4")}


def test_thread_owner_mismatch_is_rejected():
    import pytest
    from pipeline.memory.context_selection import ContextSelectionError
    with pytest.raises(ContextSelectionError, match="user scope"):
        select_context(SelectionRequest(query="hello", user_id="attacker", expected_user_id="owner"))
