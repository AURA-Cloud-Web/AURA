"""The timetable agent had no notion of "today" at all, so relative-day
questions ("what do I have today", "when's my next class") couldn't be
answered correctly even once routed to it -- the tool returns the whole
week's rows with no date filter, and the model had nothing telling it which
row is "today". agent.run() now injects a fresh IST date/day/time message
on every call."""

import datetime
import types
from openai.types.chat import ChatCompletionMessageFunctionToolCall

from pipeline.timetable import agent
from pipeline.timetable.agent import SCOPE_PERSONAL, TimetableAgent


def _response(message):
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])


def _msg(content=None, tool_calls=None):
    return types.SimpleNamespace(content=content, tool_calls=tool_calls)


def _capturing_agent(monkeypatch, first_message, follow_up="Here's your answer."):
    orch = TimetableAgent()
    captured = []

    def fake_call_llm(messages, tools=None, tool_choice=None):
        captured.append([dict(m) for m in messages])
        return _response(first_message if len(captured) == 1 else _msg(content=follow_up))

    monkeypatch.setattr(orch, "_call_llm", fake_call_llm)
    return orch, captured


class _FakeDateTime(datetime.datetime):
    """Fixes "now" to a known instant so the injected message is assertable."""
    _fixed = datetime.datetime(2026, 9, 24, 14, 32, tzinfo=agent._IST)  # a Thursday

    @classmethod
    def now(cls, tz=None):
        return cls._fixed.astimezone(tz) if tz else cls._fixed


def test_date_context_message_present_and_second_in_the_list(monkeypatch):
    monkeypatch.setattr(agent.datetime, "datetime", _FakeDateTime)
    orch, captured = _capturing_agent(monkeypatch, _msg(content="No tools needed."))
    orch.run(query="what do I have today", identity={"erp_id": "S1", "role": "student"})

    messages = captured[0]
    assert messages[0]["role"] == "system"  # PERSONAL_SYSTEM_PROMPT stays first (cacheable)
    assert messages[1]["role"] == "system"
    assert "Thursday, 2026-09-24, 14:32" in messages[1]["content"]
    assert "IST" in messages[1]["content"]


def test_date_context_reflects_current_time_not_a_stale_snapshot(monkeypatch):
    """A module-level constant computed once at import time would go stale;
    it must be recomputed on every run() call."""
    orch, captured = _capturing_agent(monkeypatch, _msg(content="No tools needed."))

    monkeypatch.setattr(
        agent.datetime, "datetime",
        type("D1", (_FakeDateTime,), {
            "_fixed": datetime.datetime(2026, 9, 24, 9, 0, tzinfo=agent._IST)
        }),
    )
    orch.run(query="what do I have today", identity={"erp_id": "S1", "role": "student"})

    monkeypatch.setattr(
        agent.datetime, "datetime",
        type("D2", (_FakeDateTime,), {
            "_fixed": datetime.datetime(2026, 9, 25, 9, 0, tzinfo=agent._IST)
        }),
    )
    orch.run(query="what do I have today", identity={"erp_id": "S1", "role": "student"})

    assert "2026-09-24" in captured[0][1]["content"]
    assert "2026-09-25" in captured[1][1]["content"]


def test_date_context_present_for_public_cohort_scope_too(monkeypatch):
    monkeypatch.setattr(agent.datetime, "datetime", _FakeDateTime)
    orch, captured = _capturing_agent(monkeypatch, _msg(content="No tools needed."))
    orch.run(
        query="timetable for btech ict sem 3 section A",
        identity={"erp_id": "S1", "role": "student"},
        tool_scope="public_timetable",
    )
    assert "2026-09-24" in captured[0][1]["content"]


def test_date_context_survives_into_the_follow_up_call_after_a_tool_result(monkeypatch):
    """The same messages list (with the date message) is reused for the
    second LLM call that composes the final answer from tool results."""
    monkeypatch.setattr(agent.datetime, "datetime", _FakeDateTime)
    tool_call = ChatCompletionMessageFunctionToolCall(
        id="c1", type="function",
        function=dict(name="get_my_timetable", arguments="{}"),
    )
    orch, captured = _capturing_agent(
        monkeypatch, _msg(tool_calls=[tool_call]), follow_up="You have IT205 today."
    )
    monkeypatch.setattr(
        agent.TIMETABLE_TOOL_REGISTRY["get_my_timetable"], "handler",
        lambda identity, **kw: {"timetable": [], "cohort": {}},
    )
    result = orch.run(
        query="what do I have today", identity={"erp_id": "S1", "role": "student"},
        tool_scope=SCOPE_PERSONAL,
    )
    assert result["answer"] == "You have IT205 today."
    assert len(captured) == 2
    follow_up_messages = captured[1]
    assert any(
        m["role"] == "system" and "2026-09-24" in m.get("content", "")
        for m in follow_up_messages
    )
