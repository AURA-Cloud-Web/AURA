from pipeline.memory.context_selection import SelectionRequest, select_context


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
