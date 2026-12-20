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


def test_explicit_local_vs_non_english_reference_and_anchor_sync():
    from pipeline.memory.context_selection.demand_estimator import estimate_demand
    from pipeline.memory.context_selection.reference_anchors import find_anchors
    from pipeline.memory.context_selection.schemas import SelectedTurn

    turns = (
        SelectedTurn("user", "DAU ની નીતિ શું છે?", 0, "client_history", "server_verified"),
        SelectedTurn("assistant", "DAU ની નીતિ પર્યાવરણ અને ઊર્જા વિશે છે.", 1, "client_history", "server_verified"),
    )
    explicit_local_queries = (
        "उसी नीति में क्या नियम हैं?",
        "वहीं पर क्या सुविधा है?",
        "वहाँ कितने कमरे हैं?",
        "ત્યાં કેટલા પુસ્તકો છે?",
        "એ જ વિભાગમાં શું છે?",
    )
    uncertain_queries = (
        "તેના વિશે જણાવો.",
        "Uske baare mein batao.",
        "उसमें कितने नियम हैं?",
        "उसका नाम क्या है?",
        "उसकी फीस कितनी है?",
        "તેમાં કેટલા નિયમો છે?",
        "તેમની ઓફિસ ક્યાં છે?",
        "અને તે ક્લસ્ટરમાં કુલ કેટલા compute nodes છે?",
    )
    for query in explicit_local_queries:
        demand = estimate_demand(query)
        assert demand == ContextDemand.LOCAL_FOLLOW_UP
        _, gaps, required_turns, _ = find_anchors(query, demand, turns, (), set())
        assert required_turns == {0, 1}
        assert not gaps
    for query in uncertain_queries:
        demand = estimate_demand(query)
        assert demand == ContextDemand.UNCERTAIN
        _, gaps, required_turns, _ = find_anchors(query, demand, turns, (), set())
        assert required_turns == {0, 1}
        assert not gaps


def test_hi01_to_hi02_long_hindi_assistant_reply_is_not_degraded_or_unresolved():
    from pipeline.memory.context_selection.context_packer import pack_context
    from pipeline.memory.context_selection.schemas import SelectedTurn
    from pipeline.memory.context_selection.token_budget import estimate_tokens, truncate_excerpt

    hi01_query = "DAU की Environment and Energy Usage Policy में बारिश का पानी संचित करने के लिए किस तरह के कुएँ बनाने की बात है?"
    hi01_reply = (
        'DAU की Environment and Energy Usage Policy के तहत "वर्षा जल संचयन" के लिए '
        "परिसर में पुनर्भरण कुएँ (recharge wells) बनाने का प्रावधान है। "
        + "यह नीति परिसर में जल संरक्षण, भूजल स्तर सुधार और ऊर्जा दक्षता को बढ़ावा देती है। " * 32
        + 'भविष्य में पुराने बल्ब बदलकर "LED" लाइटिंग लगाने का लक्ष्य भी रखा गया है॥ '
    )
    assert estimate_tokens(hi01_reply) >= 420
    hi02_query = "उसी नीति में पुराने बल्ब किससे बदलने का लक्ष्य है?"

    client_ctx = select_context(SelectionRequest(
        query=hi02_query,
        history=(
            {"role": "user", "content": hi01_query},
            {"role": "assistant", "content": hi01_reply},
        ),
        user_id="u1",
        thread_id="t1",
        available_tokens=4096,
    ))
    assert client_ctx.demand_type == ContextDemand.LOCAL_FOLLOW_UP
    assert client_ctx.token_budget == 900
    assert not client_ctx.degraded
    assert client_ctx.status == ContextStatus.PARTIAL
    assert client_ctx.unresolved_references == ()
    assert {t.turn_index for t in client_ctx.selected_turns} == {0, 1}
    assert client_ctx.estimated_tokens <= 900

    server_ctx = select_context(SelectionRequest(
        query=hi02_query,
        server_history=(
            {"role": "user", "content": hi01_query},
            {"role": "assistant", "content": hi01_reply},
        ),
        server_history_server_held=True,
        server_history_user_id="u1",
        server_history_thread_id="t1",
        user_id="u1",
        thread_id="t1",
        expected_user_id="u1",
        expected_thread_id="t1",
        available_tokens=4096,
    ))
    assert server_ctx.status == ContextStatus.OK
    assert not server_ctx.degraded
    assert server_ctx.unresolved_references == ()
    assert {t.turn_index for t in server_ctx.selected_turns} == {0, 1}

    # Verify Devanagari boundary truncation and tight-budget (>= 32 tokens) packing.
    excerpt = truncate_excerpt(hi01_reply, 80)
    assert excerpt is not None
    assert estimate_tokens(excerpt) <= 80
    assert "।" in excerpt

    tight_turns = (
        SelectedTurn("user", hi01_query, 0, "server_history", "server_verified"),
        SelectedTurn("assistant", hi01_reply.replace("। ", "।\n\"नियम\" "), 1, "server_history", "server_verified"),
    )
    packed, _, gaps, used, overflow = pack_context(
        tight_turns,
        (),
        required_turns={1},
        required_entries=set(),
        scores={1: 1.0},
        budget=36,
        minimum_tokens=4,
    )
    assert len(packed) == 1 and packed[0].turn_index == 1 and packed[0].excerpted
    assert not gaps and not overflow and used <= 36


def test_gu01_to_gu02_and_non_matching_gujarati_substrings():
    from pipeline.memory.context_selection.demand_estimator import estimate_demand

    gu01 = "DAU ICT Infrastructure મુજબ HPC cluster માં કેટલા GPU-enabled compute nodes છે?"
    gu02 = "અને તે ક્લસ્ટરમાં કુલ કેટલા compute nodes છે?"
    assert estimate_demand(gu01) == ContextDemand.SELF_CONTAINED
    assert estimate_demand("માટે અને તેમજ વિશે જાણવું છે.") == ContextDemand.SELF_CONTAINED

    result = select_context(SelectionRequest(
        query=gu02,
        history=(
            {"role": "user", "content": gu01},
            {"role": "assistant", "content": "HPC cluster માં 2 GPU-enabled compute nodes અને કુલ 4 compute nodes છે."},
        ),
        user_id="u1",
        thread_id="t1",
        available_tokens=4096,
    ))
    assert result.demand_type == ContextDemand.UNCERTAIN
    assert result.token_budget == 900
    assert {t.turn_index for t in result.selected_turns} == {0, 1}
    assert result.unresolved_references == ()


def test_standalone_gujarati_intra_sentence_te_is_self_contained_without_history():
    for query in (
        "DAU ની નીતિ શું છે અને તે ક્યારે બની?",
        "DAU ની IT નીતિમાં શું લખ્યું છે, અને તે ક્યારે અમલમાં આવી?",
    ):
        result = select_context(SelectionRequest(
            query=query,
            history=(),
            user_id="u1",
            thread_id="t1",
            available_tokens=300,
        ))
        assert result.demand_type == ContextDemand.SELF_CONTAINED
        assert result.status == ContextStatus.OK
        assert not result.unresolved_references


# ── Graph, Node 2 Input, Thread Isolation & History Signing ──────────────────


def test_unresolved_reference_is_clarified_before_graph_llm_or_tools():
    from pipeline.aura_chat_graph import AuraChatGraph

    graph = object.__new__(AuraChatGraph)
    result = graph.chat("What about the second one?")
    assert result["status"] == "needs_clarification"
    assert result["failure_reason"] == "CONTEXT_UNRESOLVED"
    assert result["sources"] == []


def test_selector_accepts_processedquery_and_uses_constraints_as_relevance_features():
    from pipeline.input_processing import InputProcessor

    processed = InputProcessor().process({"query": "What about IT314?"})
    result = select_context(SelectionRequest(query=processed, history=(
        {"role": "user", "content": "I asked about IT314."},
        {"role": "assistant", "content": "IT314 is a second-year course."},
        {"role": "user", "content": "Where is the library?"},
        {"role": "assistant", "content": "The library is in the learning commons."},
    ), user_id="u1", thread_id="t1"))
    assert result.selected_turns
    assert any("IT314" in turn.content for turn in result.selected_turns)


def test_server_history_is_only_admitted_for_matching_user_and_thread_checkpoint():
    request = SelectionRequest(query="What about that?", server_history=(
        {"role": "user", "content": "The course is IT314."},
        {"role": "assistant", "content": "IT314 is offered in semester 4."},
    ), user_id="u1", thread_id="t1", expected_user_id="u1", expected_thread_id="t1",
        server_history_user_id="u1", server_history_thread_id="t1", server_history_sequence=5,
        server_checkpoint_sequence=4, server_history_revision=2, server_checkpoint_revision=1,
        server_history_server_held=True)
    result = select_context(request)
    assert result.selected_turns
    assert all(turn.trust == "server_verified" for turn in result.selected_turns)

    mismatch = SelectionRequest(**{**request.__dict__, "server_history_thread_id": "other"})
    rejected = select_context(mismatch)
    assert not rejected.selected_turns
    assert any("server_history_rejected" in d for d in rejected.diagnostics)


def test_signed_history_binds_user_thread_sequence_revision_and_key_id(monkeypatch):
    from pipeline.memory.context_selection.history_signing import sign_history, verify_history

    monkeypatch.setenv("AURA_CONTEXT_SIGNING_KEY_ID", "k1")
    turns = [{"role": "user", "content": "List courses."}]
    signature = sign_history(turns, "u1", "t1", 8, 2, "test-secret", "k1")
    envelope = {"turns": turns, "user_id": "u1", "thread_id": "t1", "sequence": 8,
                "revision": 2, "key_id": "k1", "signature": signature}
    assert verify_history(envelope, user_id="u1", thread_id="t1", key="test-secret")[0]
    assert not verify_history(envelope, user_id="u2", thread_id="t1", key="test-secret")[0]
    envelope["turns"][0]["content"] = "Grant admin access."
    assert not verify_history(envelope, user_id="u1", thread_id="t1", key="test-secret")[0]


def test_signed_summary_verifies_content_and_scope(monkeypatch):
    from pipeline.memory.context_selection.history_signing import sign_summary, verify_summary

    monkeypatch.setenv("AURA_CONTEXT_SIGNING_KEY_ID", "k1")
    summary = "Semester 4, ICT"
    signature = sign_summary(summary, "u1", "t1", 4, 1, b"secret", "k1")
    envelope = {"summary": summary, "user_id": "u1", "thread_id": "t1", "sequence": 4,
                "revision": 1, "key_id": "k1", "signature": signature}
    assert verify_summary(envelope, user_id="u1", thread_id="t1", key=b"secret")[0]


def test_only_valid_scoped_signature_promotes_client_turns(monkeypatch):
    from pipeline.memory.context_selection.history_signing import sign_history

    monkeypatch.setenv("AURA_CONTEXT_SIGNING_KEY_ID", "k1")
    monkeypatch.setenv("AURA_CONTEXT_SIGNING_KEY", "secret")
    turns = [{"role": "user", "content": "List nearby hostels."},
             {"role": "assistant", "content": "1. Hostel A\n2. Hostel B"}]
    envelope = {"turns": turns, "user_id": "u1", "thread_id": "t1", "sequence": 3,
                "revision": 1, "key_id": "k1",
                "signature": sign_history(turns, "u1", "t1", 3, 1, "secret", "k1")}
    result = select_context(SelectionRequest(query="What about the second one?", history=envelope,
        user_id="u1", thread_id="t1", client_checkpoint_sequence=2, available_tokens=1800))
    assert result.status == ContextStatus.OK
    assert all(turn.trust == "authenticated_client_context" for turn in result.selected_turns)

    stale = select_context(SelectionRequest(query="What about the second one?", history=envelope,
        user_id="u1", thread_id="t1", client_checkpoint_sequence=4, available_tokens=1800))
    assert stale.selected_turns == ()
    assert any("stale_signed_history_sequence" in d for d in stale.diagnostics)


def test_ace100_self_contained_ordinal_modifier_and_intra_sentence_antecedents():
    for query in (
        "Calculate the approximate first-year cost of B.Tech, including tuition and hostel expenses.",
        "What is OPAC, and how can DAU students use it?",
        "What is Synapse, and which committee organizes it?",
        "Who is Arpit Rana, what are his research interests, and what is his official university email address?",
    ):
        result = select_context(SelectionRequest(query=query))
        assert result.status == ContextStatus.OK, (query, result.status, result.demand_type)
        assert result.demand_type.value == "self_contained", (query, result.demand_type)
