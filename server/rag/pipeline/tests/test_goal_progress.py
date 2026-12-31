"""Finished study sessions count, and a goal lasts until its current deadline."""
import datetime
from zoneinfo import ZoneInfo

import pytest

from pipeline.google_calendar import token_vault
from pipeline.timetable import goal_engine, goal_store, preference_service
from pipeline.timetable.goal_schemas import GoalStatus
from pipeline.timetable.planning_schemas import ContextBundle

IST = ZoneInfo("Asia/Kolkata")
STUDENT = {"erp_id": "202401999", "role": "student"}
NOW = datetime.datetime.now(IST).replace(hour=12, minute=0, second=0, microsecond=0)


def at(days, hour):
    return (NOW + datetime.timedelta(days=days)).replace(hour=hour)


def session(event_id, days, hour=15, **fields):
    return {"google_event_id": event_id, "calendar_id": "primary", "summary": "Study",
            "start_iso": at(days, hour).isoformat(), "end_iso": at(days, hour + 1).isoformat(), **fields}


def calendar(events, start=NOW, end=None):
    """What Google returns for a time range: the events that end after it starts and start before it ends."""
    end = end or at(7, 23)
    inside = [event for event in events
              if datetime.datetime.fromisoformat(event["end_iso"]) > start
              and datetime.datetime.fromisoformat(event["start_iso"]) < end]
    return ContextBundle(
        erp_id=STUDENT["erp_id"], role="student", timezone="Asia/Kolkata",
        range_start_iso=start.isoformat(), range_end_iso=end.isoformat(), timetable_slots=[], timetable_available=True,
        calendar_complete=True, calendar_status="ok", calendar_linked=True, has_write_scope=True, holidays=[],
        context_fingerprint="test",
        calendar_events=[{"id": e["google_event_id"], "summary": e["summary"], "status": e.get("status", "confirmed"),
                          "start": {"dateTime": e["start_iso"]}, "end": {"dateTime": e["end_iso"]}} for e in inside])


@pytest.fixture(autouse=True)
def goal_database(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "goals.db"))
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    for known in (goal_store._INITIALIZED_DBS, preference_service._INITIALIZED_DBS, token_vault._initialized_sqlite_files):
        known.clear()


def goal_with(refs, *, target=120, deadline=None):
    goal = goal_store.create_goal(STUDENT["erp_id"], {
        "title": "Revise", "target_minutes": target, "deadline_at": (deadline or at(7, 23)).isoformat()})
    return goal_store.update_goal(goal.goal_id, STUDENT["erp_id"], {"event_refs": refs})


def test_a_finished_session_counts_and_is_not_planned_again():
    refs = [session("done", -1), session("next", 1)]
    goal, summary, info = goal_engine.evaluate_goal_progress(goal_with(refs), STUDENT, context=calendar(refs), now_ist=NOW)
    assert (summary.completed_minutes, summary.scheduled_minutes) == (60, 60)
    assert not info["needs_replan"] and info["missing_events"] == []
    again = goal_engine.replan_goal(goal, STUDENT, trigger_type="test", context=calendar(refs), now_ist=NOW)
    assert again.status == "no_change"


def test_the_last_finished_session_completes_the_goal():
    refs = [session("one", -2), session("two", -1)]
    goal, _, _ = goal_engine.evaluate_goal_progress(goal_with(refs), STUDENT, context=calendar(refs), now_ist=NOW)
    assert goal.status == GoalStatus.COMPLETED


@pytest.mark.parametrize("live", [[], [session("next", 1, status="cancelled")]])
def test_a_deleted_coming_session_is_still_noticed(live):
    goal = goal_with([session("next", 1)])
    _, summary, info = goal_engine.evaluate_goal_progress(goal, STUDENT, context=calendar(live), now_ist=NOW)
    assert summary.completed_minutes == 0 and info["needs_replan"]
    assert [ref["google_event_id"] for ref in info["missing_events"]] == ["next"]


def test_a_past_session_deleted_from_a_calendar_that_was_read_does_not_count():
    goal = goal_with([session("skipped", -1)])
    context = calendar([], start=at(-3, 0))
    _, summary, info = goal_engine.evaluate_goal_progress(goal, STUDENT, context=context, now_ist=NOW)
    assert summary.completed_minutes == 0 and info["missing_events"]


@pytest.mark.parametrize("evaluate", [False, True])
@pytest.mark.parametrize("target, status, minutes", [(60, GoalStatus.COMPLETED, 60), (120, GoalStatus.EXPIRED, 60)])
def test_a_session_that_ends_at_the_deadline_counts(evaluate, target, status, minutes):
    goal = goal_with([session("last", 1, 15)], target=target, deadline=at(1, 16))
    later = at(1, 17)
    if evaluate:
        goal_engine.evaluate_goal_progress(goal, STUDENT, context=calendar([], start=later), now_ist=later)
    else:
        goal_store.expire_overdue_goals(now=later)
    goal = goal_store.get_goal(goal.goal_id, STUDENT["erp_id"])
    assert (goal.status, goal.completed_minutes) == (status, minutes)


def test_a_later_deadline_keeps_the_goal_alive():
    goal = goal_with([], deadline=at(3, 23))
    goal = goal_store.update_goal(goal.goal_id, STUDENT["erp_id"], {"deadline_at": at(10, 23).isoformat()})
    assert goal.expires_at == goal.deadline_at
    goal_store.expire_overdue_goals(now=at(5, 12))
    assert goal_store.get_goal(goal.goal_id, STUDENT["erp_id"]).status == GoalStatus.ACTIVE
    goal_store.expire_overdue_goals(now=at(11, 12))
    assert goal_store.get_goal(goal.goal_id, STUDENT["erp_id"]).status == GoalStatus.EXPIRED


def test_an_expiry_given_explicitly_is_kept():
    goal = goal_store.update_goal(goal_with([]).goal_id, STUDENT["erp_id"],
                                  {"deadline_at": at(10, 23).isoformat(), "expires_at": at(12, 23).isoformat()})
    assert goal.expires_at != goal.deadline_at
