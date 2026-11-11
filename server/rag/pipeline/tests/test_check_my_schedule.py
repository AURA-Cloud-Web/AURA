"""service.check_my_schedule and its check_my_schedule tool wrapper.

This exists because "am I free Friday 2-4pm" needs interval-overlap
arithmetic across a day's rows in one LLM turn with no chain-of-thought
(the agent runs in no_think mode) -- unreliable to leave to the model.
check_my_schedule does the day resolution and overlap check in plain code
and hands back a definite answer instead of a pile of rows.
"""

import datetime

import pytest

from pipeline.timetable import service, tool_registry
from pipeline.timetable.service import TimetableError, TimetableForbiddenError

IST = service._IST
A_THURSDAY = datetime.datetime(2026, 9, 24, 10, 0, tzinfo=IST)  # fixed "now" for tests


def _slot(day_of_week, start, end, course_code="IT205", **extra):
    row = {
        "day_of_week": day_of_week, "day": service.day_name(day_of_week),
        "start_time": start, "end_time": end, "course_code": course_code,
        "course_name": "Networks", "session_type": "lecture", "room": "CEP-101",
        "faculty_name": "AG1",
    }
    row.update(extra)
    return row


def _student():
    return {"role": "student", "erp_id": "S1"}


def _faculty():
    return {"role": "faculty", "erp_id": "FAC_X"}


@pytest.fixture(autouse=True)
def _patch_lookups(monkeypatch):
    """Isolate check_my_schedule's own logic (day resolution, overlap check,
    role dispatch) from get_effective_timetable/get_faculty_timetable's own
    DB-querying logic, which is covered by its own tests elsewhere."""
    week = {
        "timetable": [
            _slot(0, "09:00", "10:00", course_code="IT101"),   # Monday
            _slot(4, "10:00", "11:30", course_code="IT205"),   # Friday
            _slot(4, "14:00", "15:30", course_code="IT301"),   # Friday, overlaps 14-16
            _slot(4, "16:00", "17:00", course_code="IT302"),   # Friday, right after the window
        ],
    }
    monkeypatch.setattr(service, "get_effective_timetable", lambda identity: week)
    monkeypatch.setattr(service, "get_faculty_timetable", lambda identity: {**week, "faculty": "AG1"})
    return week


# ── Day resolution ───────────────────────────────────────────────────────

def test_explicit_weekday_name():
    result = service.check_my_schedule(_student(), day="Friday", now=A_THURSDAY)
    assert result["day"] == "Friday"
    assert [c["course_code"] for c in result["classes"]] == ["IT205", "IT301", "IT302"]


def test_weekday_name_case_insensitive_and_abbreviated():
    assert service.check_my_schedule(_student(), day="friday", now=A_THURSDAY)["day"] == "Friday"
    assert service.check_my_schedule(_student(), day="Fri", now=A_THURSDAY)["day"] == "Friday"


def test_today_resolves_from_the_supplied_now():
    result = service.check_my_schedule(_student(), day="today", now=A_THURSDAY)
    assert result["day"] == "Thursday"  # A_THURSDAY is a Thursday
    assert result["classes"] == []


def test_omitting_day_defaults_to_today():
    result = service.check_my_schedule(_student(), now=A_THURSDAY)
    assert result["day"] == "Thursday"


def test_tomorrow_resolves_relative_to_now():
    result = service.check_my_schedule(_student(), day="tomorrow", now=A_THURSDAY)
    assert result["day"] == "Friday"
    assert len(result["classes"]) == 3


def test_tomorrow_wraps_sunday_to_monday():
    a_sunday = datetime.datetime(2026, 9, 27, 10, 0, tzinfo=IST)
    result = service.check_my_schedule(_student(), day="tomorrow", now=a_sunday)
    assert result["day"] == "Monday"
    assert [c["course_code"] for c in result["classes"]] == ["IT101"]


def test_unrecognised_day_raises_clear_error():
    with pytest.raises(TimetableError, match="Could not understand the day"):
        service.check_my_schedule(_student(), day="someday", now=A_THURSDAY)


# ── Window / free-busy check ─────────────────────────────────────────────

def test_no_window_just_lists_the_day():
    result = service.check_my_schedule(_student(), day="Friday", now=A_THURSDAY)
    assert "free" not in result and "window" not in result


def test_free_window_with_no_conflicts():
    result = service.check_my_schedule(
        _student(), day="Friday", start_time="11:30", end_time="14:00", now=A_THURSDAY
    )
    assert result["free"] is True
    assert result["conflicts"] == []


def test_busy_window_reports_the_conflicting_class():
    """The exact reported case: 'am I free Friday between 2 and 4'."""
    result = service.check_my_schedule(
        _student(), day="Friday", start_time="14:00", end_time="16:00", now=A_THURSDAY
    )
    assert result["free"] is False
    assert [c["course_code"] for c in result["conflicts"]] == ["IT301"]


def test_partial_overlap_at_either_edge_counts_as_a_conflict():
    # window ends exactly when IT301 starts -> no overlap
    result = service.check_my_schedule(
        _student(), day="Friday", start_time="12:00", end_time="14:00", now=A_THURSDAY
    )
    assert result["free"] is True
    # window starts one minute before IT301 ends -> overlap
    result = service.check_my_schedule(
        _student(), day="Friday", start_time="15:29", end_time="17:30", now=A_THURSDAY
    )
    assert result["free"] is False
    assert {c["course_code"] for c in result["conflicts"]} == {"IT301", "IT302"}


def test_window_fully_inside_a_class_is_a_conflict():
    result = service.check_my_schedule(
        _student(), day="Friday", start_time="14:15", end_time="14:45", now=A_THURSDAY
    )
    assert result["free"] is False


def test_only_start_time_given_is_a_usage_error():
    with pytest.raises(TimetableError, match="both start_time and end_time"):
        service.check_my_schedule(_student(), day="Friday", start_time="14:00", now=A_THURSDAY)


def test_only_end_time_given_is_a_usage_error():
    with pytest.raises(TimetableError, match="both start_time and end_time"):
        service.check_my_schedule(_student(), day="Friday", end_time="16:00", now=A_THURSDAY)


def test_end_before_start_is_rejected():
    with pytest.raises(TimetableError, match="end_time must be after start_time"):
        service.check_my_schedule(
            _student(), day="Friday", start_time="16:00", end_time="14:00", now=A_THURSDAY
        )


def test_end_equal_start_is_rejected():
    with pytest.raises(TimetableError, match="end_time must be after start_time"):
        service.check_my_schedule(
            _student(), day="Friday", start_time="14:00", end_time="14:00", now=A_THURSDAY
        )


@pytest.mark.parametrize("bad_time", ["2pm", "14:00pm", "25:00", "9:5", "not-a-time"])
def test_malformed_time_is_rejected(bad_time):
    with pytest.raises(TimetableError, match="24-hour"):
        service.check_my_schedule(
            _student(), day="Friday", start_time=bad_time, end_time="16:00", now=A_THURSDAY
        )


# ── Role dispatch ────────────────────────────────────────────────────────

def test_faculty_uses_teaching_schedule():
    result = service.check_my_schedule(_faculty(), day="Friday", now=A_THURSDAY)
    assert result["day"] == "Friday"
    assert len(result["classes"]) == 3


def test_other_roles_are_rejected():
    with pytest.raises(TimetableForbiddenError):
        service.check_my_schedule({"role": "admin", "erp_id": "A1"}, now=A_THURSDAY)


# ── Tool registration and the handler wrapper ────────────────────────────

def test_tool_is_registered_for_students_and_faculty():
    assert "check_my_schedule" in tool_registry.TOOL_REGISTRY
    tool = tool_registry.TOOL_REGISTRY["check_my_schedule"]
    assert set(tool.allowed_roles) == {"student", "faculty"}
    assert "check_my_schedule" not in tool_registry.PUBLIC_TOOL_NAMES  # personal, not a public lookup


def test_handler_supplies_now_itself_not_from_the_model(monkeypatch):
    """The model must never be able to spoof 'today' via a tool argument --
    only day/start_time/end_time are in the tool's schema (no 'now' param)."""
    schema_props = tool_registry.CHECK_MY_SCHEDULE.parameters["properties"]
    assert "now" not in schema_props

    seen = {}

    def fake_check(identity, now=None, **kw):
        seen["now"] = now
        return {"day": "Friday", "classes": []}

    monkeypatch.setattr(service, "check_my_schedule", fake_check)
    tool_registry._handle_check_my_schedule(_student(), day="Friday")
    assert isinstance(seen["now"], datetime.datetime) and seen["now"].tzinfo is not None


def test_handler_drops_request_context_and_forwards_other_kwargs(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        service, "check_my_schedule",
        lambda identity, **kw: seen.update(kw) or {"day": "Friday", "classes": []},
    )
    tool_registry._handle_check_my_schedule(
        _student(), day="Friday", start_time="14:00", end_time="16:00", request_context=object()
    )
    assert "request_context" not in seen
    assert seen["day"] == "Friday" and seen["start_time"] == "14:00"


def test_handler_turns_timetable_error_into_an_error_dict_not_a_raise(monkeypatch):
    monkeypatch.setattr(
        service, "check_my_schedule",
        lambda identity, **kw: (_ for _ in ()).throw(TimetableError("bad day")),
    )
    result = tool_registry._handle_check_my_schedule(_student(), day="whenever")
    assert result == {"error": "bad day"}


# ── End to end through TimetableAgent.run() ──────────────────────────────

def test_agent_calls_check_my_schedule_for_a_free_busy_question(monkeypatch):
    """The exact reported case, through the full agent.run() round trip:
    the model calls check_my_schedule with parsed args, the tool computes a
    definite answer in code, and that answer reaches the follow-up call."""
    import types
    from openai.types.chat import ChatCompletionMessageFunctionToolCall

    from pipeline.timetable.agent import SCOPE_PERSONAL, TimetableAgent

    monkeypatch.setattr(service, "check_my_schedule", lambda identity, **kw: {
        "day": "Friday", "window": {"start_time": "14:00", "end_time": "16:00"},
        "free": False, "conflicts": [_slot(4, "14:00", "15:30", course_code="IT301")],
        "classes": [],
    })

    orch = TimetableAgent()
    tool_call = ChatCompletionMessageFunctionToolCall(
        id="c1", type="function",
        function=dict(
            name="check_my_schedule",
            arguments='{"day": "Friday", "start_time": "14:00", "end_time": "16:00"}',
        ),
    )
    calls = []

    def fake_call_llm(messages, tools=None, tool_choice=None):
        calls.append(messages)
        if len(calls) == 1:
            # First call: confirm check_my_schedule was offered to the model.
            names = {t["function"]["name"] for t in tools}
            assert "check_my_schedule" in names
            return types.SimpleNamespace(choices=[types.SimpleNamespace(
                message=types.SimpleNamespace(content=None, tool_calls=[tool_call])
            )])
        # Second call: the tool's exact result must be visible as a tool message.
        tool_msg = next(m for m in messages if m.get("role") == "tool")
        assert '"free": false' in tool_msg["content"]
        assert "IT301" in tool_msg["content"]
        return types.SimpleNamespace(choices=[types.SimpleNamespace(
            message=types.SimpleNamespace(content="You're not free then -- IT301 runs 14:00-15:30.")
        )])

    monkeypatch.setattr(orch, "_call_llm", fake_call_llm)
    result = orch.run(
        query="am i free on friday between 2 to 4",
        identity=_student(),
        tool_scope=SCOPE_PERSONAL,
    )
    assert result["used_tools"] is True
    assert "IT301" in result["answer"]
