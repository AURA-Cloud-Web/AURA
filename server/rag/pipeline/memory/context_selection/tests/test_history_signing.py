from pipeline.memory.context_selection.history_signing import sign_history, sign_summary, verify_history, verify_summary
from pipeline.memory.context_selection import ContextStatus, SelectionRequest, select_context


def test_signed_history_binds_user_thread_sequence_revision_and_key_id(monkeypatch):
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
    monkeypatch.setenv("AURA_CONTEXT_SIGNING_KEY_ID", "k1")
    summary = "Semester 4, ICT"
    signature = sign_summary(summary, "u1", "t1", 4, 1, b"secret", "k1")
    envelope = {"summary": summary, "user_id": "u1", "thread_id": "t1", "sequence": 4,
                "revision": 1, "key_id": "k1", "signature": signature}
    assert verify_summary(envelope, user_id="u1", thread_id="t1", key=b"secret")[0]


def test_only_valid_scoped_signature_promotes_client_turns(monkeypatch):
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
