"""Offline regressions for shared history, compaction and memory hygiene."""
import builtins
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from api.routes import chat_routes
from pipeline.generation.answer_generator import history_messages
from pipeline.memory.conversation_memory import ConversationMemory
from pipeline.memory.history_hygiene import safe_history
from pipeline.retrieval import query_rewriter, query_understanding


@pytest.mark.parametrize("aura,legacy,expected", [
    (None, None, 32768), ("65536", "8192", 65536), (None, "8192", 8192),
    ("bad", "4096", 4096), ("0", "-1", 32768), ("-2", "16384", 16384),
])
def test_memory_window_precedence_without_token_budget_import(monkeypatch, aura, legacy, expected):
    for name, value in (("AURA_MAX_MODEL_LEN", aura), ("MAX_MODEL_LEN", legacy)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    original = builtins.__import__
    def guarded(name, *args, **kwargs):
        assert name != "pipeline.token_budget"
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", guarded)
    assert ConversationMemory().model_context_tokens == expected


def test_default_short_chat_does_not_compact_then_preserves_last_six(monkeypatch):
    monkeypatch.delenv("AURA_MAX_MODEL_LEN", raising=False)
    monkeypatch.delenv("MAX_MODEL_LEN", raising=False)
    summariser = MagicMock(return_value="Discussed electives.")
    memory = ConversationMemory(summariser)
    turns = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"turn {i}: " + "x" * 1500}
             for i in range(18)]
    result = memory.prepare("", turns[:6])
    assert result.history == turns[:6] and result.folded_turns == 0
    summariser.assert_not_called()
    result = memory.prepare("", turns)
    assert result.history == turns[-6:]
    assert result.folded_turns == 12
    assert summariser.call_args.args[1] == turns[:12]


def test_long_list_and_shared_window_reach_all_consumers(monkeypatch):
    monkeypatch.setenv("AURA_HISTORY_TURNS", "4")
    answer = "\n".join(f"{i}. Elective {i}: " + "description " * 8 for i in range(1, 31))
    turns = [{"role": "user", "content": "old question"}, {"role": "assistant", "content": "old answer"},
             {"role": "user", "content": "list electives"}, {"role": "assistant", "content": answer},
             {"role": "user", "content": "which are practical?"}, {"role": "assistant", "content": "See the list."}]
    expected = history_messages(turns)
    assert "30. Elective 30" in expected[1]["content"]
    assert len(expected) == 4
    assert query_rewriter.history_messages(turns) == expected
    prompt = query_understanding._build_user_prompt("Explain the last one", turns, "", None)
    assert "30. Elective 30" in prompt and "old question" not in prompt
    monkeypatch.setenv("AURA_HISTORY_ASSISTANT_CHARS", "500")
    assert len(history_messages(turns)[1]["content"]) <= 504
    assert query_rewriter.history_messages(turns) == history_messages(turns)
    assert "30. Elective 30" not in query_understanding._build_user_prompt("last?", turns, "", None)


def test_unified_planner_receives_the_shared_history_window(monkeypatch):
    import json
    from pipeline.retrieval.query_planner import QueryPlanner
    from pipeline.inference_router import InferenceRouter

    monkeypatch.setenv("AURA_HISTORY_TURNS", "2")
    answer = "earlier items " * 220 + "\n30. Final elective: Quantum Computing"
    turns = [{"role": "user", "content": "old question"},
             {"role": "assistant", "content": "old answer"},
             {"role": "user", "content": "list electives"},
             {"role": "assistant", "content": answer}]
    client = MagicMock()
    client.chat.completions.create.return_value = SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=json.dumps({"intent": "public_rag", "safety": "safe", "sub_queries": []})))])
    monkeypatch.setattr(InferenceRouter, "call_with_rotation", lambda fn, **kwargs: fn(client))
    QueryPlanner().plan_turn("Explain the last elective", turns)
    payload = json.loads(client.chat.completions.create.call_args.kwargs["messages"][-1]["content"])
    assert payload["history"] == history_messages(turns)
    assert "Quantum Computing" in payload["history"][-1]["content"]


@pytest.mark.parametrize("prompt,tool", [
    ("Confirm to remove AURA timetable events from Google Calendar.", "unsync_timetable_from_calendar"),
    ("Confirm to sync your timetable to Google Calendar.", "sync_timetable_to_calendar"),
])
def test_sanitized_calendar_confirmation_survives_memory_and_control_gate(prompt, tool):
    from pipeline.timetable.agent import _required_calendar_tool
    turns = [{"role": "user", "content": "Manage my Google Calendar timetable."},
             {"role": "assistant", "content": prompt}]
    prepared = ConversationMemory().prepare("", turns)
    assert _required_calendar_tool("confirm", prepared.history) == tool
    assert _required_calendar_tool("cancel", prepared.history) is None


def test_timetable_confirmation_cannot_be_dispatched_as_calendar_sync():
    from pipeline.timetable.agent import _required_calendar_tool, _is_timetable_edit_confirmation
    turns = [{"role": "user", "content": "Move IT302 to Monday at 5pm"},
             {"role": "assistant", "content": "Confirm to apply the requested timetable change."}]
    prepared = ConversationMemory().prepare("", turns)
    assert _is_timetable_edit_confirmation("confirm", prepared.history)
    assert _required_calendar_tool("confirm", prepared.history) is None


@pytest.mark.parametrize("bad", [
    {"content": "partial failure", "is_error": True},
    {"content": "private grades", "is_personal_data": True},
    {"content": "[Personal data — not stored]"},
    {"content": "Sorry, I encountered an error while generating a response."},
])
def test_bad_exchanges_never_reach_summary_or_history(bad):
    turns = [{"role": "user", "content": "excluded question"}, {"role": "assistant", **bad},
             {"role": "user", "content": "good question"}, {"role": "assistant", "content": "good answer"}]
    clean, positions = safe_history(turns)
    assert clean == turns[2:] and positions == [2, 3]
    assert ConversationMemory().prepare("", turns).history == clean
    assert history_messages(turns) == clean


def test_filtered_compaction_count_maps_to_original_transcript():
    turns = [{"role": "user", "content": str(i)} for i in range(12)]
    turns[1]["is_error"] = True
    summariser = MagicMock(return_value="digest")
    memory = ConversationMemory(summariser)
    memory.max_tail_turns = 8
    result = memory.prepare("", turns)
    assert result.history == turns[-6:]
    assert result.folded_turns == 6
    assert len(summariser.call_args.args[1]) == 5


def test_other_chats_are_not_read_or_injected_by_default(monkeypatch):
    monkeypatch.delenv("AURA_INJECT_USER_MEMORY", raising=False)
    store, aura = MagicMock(), MagicMock()
    aura.ask.return_value = {"answer": "current answer"}
    store.get.return_value = "OTHER CHAT SECRET TOPIC"
    monkeypatch.setattr(chat_routes, "get_aura", lambda: aura)
    monkeypatch.setattr(chat_routes, "get_user_memory_store", lambda: store)
    monkeypatch.setattr(chat_routes, "get_conversation_memory", ConversationMemory)
    request = SimpleNamespace(summary="this chat", question="current question", threadId="one")
    identity = SimpleNamespace(as_dict=lambda: {"role": "student", "erp_id": "a"})
    chat_routes._ask_with_memory_inner(request, identity, [], None, None)
    store.get.assert_not_called()
    assert "OTHER CHAT" not in aura.ask.call_args.kwargs["summary"]
    assert "this chat" in aura.ask.call_args.kwargs["summary"]
    store.merge.assert_called_once()


@pytest.mark.parametrize("result", [
    {"answer": "partial text", "error": "failed"}, {"answer": "private", "is_personal_data": True},
    {"answer": "Sorry, I encountered an error while generating a response."}, {"answer": ""},
    {"answer": "Model-call budget exhausted.", "status": "failed", "failure_stage": "model_budget"},
])
def test_failed_or_private_result_does_not_capture_memory(result):
    store = MagicMock()
    request = SimpleNamespace(question="excluded", threadId="one")
    memory = SimpleNamespace(summary="", history=[])
    chat_routes._capture_success(store, {}, request, memory, result)
    store.merge.assert_not_called()
