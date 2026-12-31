"""ConversationMemory budgeting, compaction, fork logic, history hygiene, and memory capture."""

import builtins
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from api.routes import chat_routes
from pipeline.exceptions import ContextLengthExceeded
from pipeline.generation.answer_generator import history_messages
from pipeline.memory.conversation_memory import (
    ConversationMemory,
    MemoryResult,
    _approx_tokens,
)
from pipeline.memory.history_hygiene import safe_history
from pipeline.retrieval import query_rewriter, query_understanding


def _turn(role: str, chars: int) -> dict:
    return {"role": role, "content": "x" * chars}


def _turns(n: int, content: str = "short") -> list[dict]:
    return [{"role": "user" if i % 2 == 0 else "assistant", "content": f"{content} {i}"} for i in range(n)]


def _mem(**overrides) -> ConversationMemory:
    calls = []

    def fake_summariser(prior, older):
        calls.append((prior, list(older)))
        return "SUMMARY(" + str(len(older)) + " turns)"

    mem = ConversationMemory(summariser=fake_summariser)
    mem.calls = calls  # type: ignore[attr-defined]
    mem.reserved_answer = 0
    mem.reserved_context = 0
    mem.reserved_system = 0
    mem.safety_margin = 0
    mem.model_context_tokens = 400
    mem._forced_summary_max = 20
    mem.keep_verbatim = 4
    for k, v in overrides.items():
        setattr(mem, k, v)
    return mem


# ── Core ConversationMemory compaction & fork logic ──────────────────────────


def test_fast_path_leaves_short_history_untouched():
    mem = _mem()
    history = [_turn("user", 40), _turn("assistant", 40)]
    result = mem.prepare("", history)

    assert isinstance(result, MemoryResult)
    assert result.folded_turns == 0
    assert result.summary_changed is False
    assert result.should_fork is False
    assert result.history == history
    assert mem.calls == []


def test_over_budget_folds_oldest_turns_into_summary():
    mem = _mem()
    history = [_turn("user" if i % 2 == 0 else "assistant", 400) for i in range(8)]
    result = mem.prepare("", history)

    assert result.summary_changed is True
    assert result.folded_turns > 0
    assert len(result.history) <= mem.keep_verbatim
    assert result.history == history[-len(result.history):]
    assert result.folded_turns + len(result.history) == len(history)
    assert len(mem.calls) == 1
    assert mem.calls[0][1] == history[: result.folded_turns]


def test_existing_summary_is_passed_to_summariser_for_merge():
    mem = _mem()
    history = [_turn("user" if i % 2 == 0 else "assistant", 400) for i in range(8)]
    mem.prepare("PRIOR MEMORY", history)
    assert mem.calls[0][0] == "PRIOR MEMORY"


def test_always_keeps_last_exchange_verbatim():
    mem = _mem(min_verbatim=2, keep_verbatim=2)
    history = [_turn("user" if i % 2 == 0 else "assistant", 600) for i in range(6)]
    result = mem.prepare("", history)
    assert len(result.history) == 2
    assert result.history == history[-2:]


def test_should_fork_when_summary_exceeds_its_cap():
    mem = _mem()
    mem._summarise = lambda prior, older: "y" * 5000  # type: ignore[assignment]
    history = [_turn("user" if i % 2 == 0 else "assistant", 400) for i in range(8)]
    result = mem.prepare("", history)

    assert result.should_fork is True
    assert _approx_tokens(result.summary) <= mem.summary_max_tokens
    assert mem.prepare(result.summary, []).should_fork is False


def test_oversized_incoming_continuation_seed_self_heals_once():
    mem = _mem()
    result = mem.prepare("z" * 5000, [])

    assert result.should_fork is True
    assert result.summary_changed is True
    assert _approx_tokens(result.summary) <= mem.summary_max_tokens
    assert mem.prepare(result.summary, []).should_fork is False


def test_summariser_failure_falls_back_without_raising():
    def boom(prior, older):
        raise RuntimeError("vLLM down")

    mem = _mem()
    mem._summarise = boom  # type: ignore[assignment]
    history = [
        {"role": "user", "content": "q" * 400},
        {"role": "assistant", "content": "a" * 400},
        {"role": "user", "content": "latest" + "q" * 400},
        {"role": "assistant", "content": "a" * 400},
        {"role": "user", "content": "z" * 400},
        {"role": "assistant", "content": "a" * 400},
    ]
    result = mem.prepare("PRIOR", history)
    assert result.summary.startswith("PRIOR")
    assert len(result.history) >= mem.min_verbatim
    assert result.folded_turns > 0


def test_blank_and_none_inputs_are_safe():
    mem = _mem()
    assert mem.prepare(None, None) == MemoryResult("", [], 0, False, False)
    result = mem.prepare("  ", [{"role": "user", "content": ""}])
    assert result.history == []


def test_pointer_math_across_two_compactions():
    mem = _mem()
    history = [_turn("user" if i % 2 == 0 else "assistant", 400) for i in range(8)]
    first = mem.prepare("", history)
    tail = history[first.folded_turns:] + [_turn("user", 400), _turn("assistant", 400)]
    second = mem.prepare(first.summary, tail)
    assert second.folded_turns >= 0
    assert second.folded_turns + len(second.history) == len(tail)


# ── Turn-count compaction, budget, and prompt clamping ───────────────────────


def test_prepare_compacts_when_tail_exceeds_max_tail_turns():
    folded: list[list] = []

    def fake_summariser(prior, older):
        folded.append(list(older))
        return (prior + "\n" if prior else "") + f"folded:{len(older)}"

    mem = ConversationMemory(summariser=fake_summariser)
    mem.max_tail_turns = 6
    mem.keep_verbatim = 4
    mem.min_verbatim = 2

    result = mem.prepare("", _turns(10))
    assert result.summary_changed is True
    assert result.folded_turns == 6
    assert len(result.history) == 4
    assert folded and len(folded[0]) == 6


def test_prepare_skips_llm_when_tail_fits_under_max_tail_turns():
    calls = {"n": 0}

    def fake_summariser(prior, older):
        calls["n"] += 1
        return "should not run"

    mem = ConversationMemory(summariser=fake_summariser)
    mem.max_tail_turns = 16
    result = mem.prepare("", _turns(10))
    assert result.summary_changed is False
    assert result.folded_turns == 0
    assert len(result.history) == 10
    assert calls["n"] == 0


def test_max_tail_turns_default_stays_under_api_history_cap():
    mem = ConversationMemory(summariser=lambda p, o: p or "x")
    assert mem.keep_verbatim <= mem.max_tail_turns <= 20


def test_default_budget_leaves_room_at_a_4096_window():
    mem = ConversationMemory(summariser=lambda p, o: "x")
    assert mem._raw_budget > 0
    assert mem.history_budget > mem.summary_max_tokens


def test_summariser_context_length_error_does_not_reach_the_caller(monkeypatch):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", "false")
    mem = ConversationMemory()
    mem.model_context_tokens = 400
    mem.reserved_answer = mem.reserved_context = mem.reserved_system = 0
    mem.safety_margin = 0
    mem._forced_summary_max = 20
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": "x" * 400} for i in range(8)]

    with patch(
        "pipeline.inference_router.InferenceRouter.call_with_rotation",
        side_effect=ContextLengthExceeded(),
    ):
        result = mem.prepare("PRIOR", history)

    assert result.summary.startswith("PRIOR")
    assert result.folded_turns > 0
    assert len(result.history) >= mem.min_verbatim


def test_summariser_prompt_is_clamped_to_the_context_window(monkeypatch):
    sent: list[str] = []

    class _Resp:
        choices = [SimpleNamespace(message=SimpleNamespace(content="digest"))]

    def _capture(call, max_retries=3, *, utility):
        assert utility
        class _Client:
            class chat:
                class completions:
                    @staticmethod
                    def create(**kwargs):
                        sent.extend(m["content"] for m in kwargs["messages"])
                        return _Resp()
        return call(_Client())

    monkeypatch.setenv("AURA_UNIFIED_PLANNER", "false")
    mem = ConversationMemory()
    mem.model_context_tokens = 2048
    mem._forced_summary_max = 200
    older = [{"role": "user", "content": "q" * 100_000}]

    with patch("pipeline.inference_router.InferenceRouter.call_with_rotation", side_effect=_capture), \
         patch("pipeline.inference_router.InferenceRouter.model_name", return_value="m"), \
         patch("pipeline.inference_router.InferenceRouter.minimal_reasoning", return_value={}):
        assert mem._default_summariser("PRIOR", older) == "digest"

    prompt_tokens = sum(_approx_tokens(part) for part in sent)
    assert prompt_tokens + mem.summary_max_tokens <= mem.model_context_tokens


# ── Shared history window, hygiene, and persistent memory budget ─────────────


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
    from pipeline.inference_router import InferenceRouter
    from pipeline.retrieval.query_planner import QueryPlanner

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
    from pipeline.timetable.agent import _is_timetable_edit_confirmation, _required_calendar_tool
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
    store.merge.assert_not_called()

    monkeypatch.setenv("AURA_INJECT_USER_MEMORY", "true")
    chat_routes._ask_with_memory_inner(request, identity, [], None, None)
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


def test_persistent_memory_has_dedicated_generation_budget(monkeypatch):
    monkeypatch.setenv("AURA_INJECT_USER_MEMORY", "true")
    monkeypatch.setenv("AURA_USER_MEMORY_TOKENS", "1")
    monkeypatch.setattr(chat_routes, "get_conversation_memory", lambda: SimpleNamespace(summary_max_tokens=1))

    summary = chat_routes._summary_for_generation(
        "User prefers short direct answers and timetable examples.",
        "Current thread summary that already fills the thread budget.",
    )
    assert "Persistent User Memory" in summary
    assert "User" in summary
    assert "Current Thread Summary" in summary


def test_short_conversation_is_captured_from_questions():
    capture = chat_routes._conversation_capture(
        thread_summary="",
        history=[{"role": "user", "content": "What is the hostel fee?"}, {"role": "assistant", "content": "..."}],
        question="And the mess fee?",
    )
    assert "What is the hostel fee?" in capture
    assert "And the mess fee?" in capture


def test_capture_prefers_thread_digest_when_present():
    capture = chat_routes._conversation_capture(
        thread_summary="## Profile\nB.Tech ICT student comparing electives.",
        history=[{"role": "user", "content": "Which one clashes least?"}],
        question="Which one clashes least?",
    )
    assert "comparing electives" in capture
    assert "Latest question: Which one clashes least?" in capture


def test_capture_empty_when_nothing_to_record():
    assert chat_routes._conversation_capture("", [], "") == ""


def test_a_long_chat_keeps_every_question(monkeypatch):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", "true")
    memory, summary, history = ConversationMemory(), "", []
    asked = [f"Question {n}: what are the rules for course IT{300 + n}?" for n in range(40)]
    for question in asked:
        history.append({"role": "user", "content": question})
        result = memory.prepare(summary, history)
        summary, history = result.summary, list(result.history)
        history.append({"role": "assistant", "content": "The rules are on the course page. " * 20})
    known = summary + "\n" + "\n".join(turn["content"] for turn in history)
    assert [question for question in asked if question not in known] == []
    assert not memory._over_cap(summary)


def test_a_full_summary_drops_the_oldest_lines_first(monkeypatch):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", "true")
    memory = ConversationMemory()
    older = [turn for n in range(200) for turn in (
        {"role": "user", "content": f"question {n} " + "x" * 300}, {"role": "assistant", "content": f"reply {n}"})]
    digest = memory._default_summariser("user: the very first question\nassistant: an old reply", older).splitlines()
    assert digest[-1] == "assistant: reply 199" and digest[-2].startswith("user: question 199 ")
    assert not any("very first" in line or "old reply" in line or "question 0 " in line for line in digest)
    assert all(len(line) <= 166 for line in digest) and len("\n".join(digest)) <= memory.summary_max_tokens * 3
