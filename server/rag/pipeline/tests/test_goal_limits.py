"""The settings and the deadline of a study goal are checked, and planning stays quick."""
import datetime
import json
import time
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from pipeline.google_calendar import token_vault
from pipeline.timetable import goal_engine, goal_store, plan_builder, preference_service, slot_engine
from pipeline.timetable.goal_schemas import MAX_GOAL_DAYS, CreateGoalRequest, SchedulingPreferences, UpdateGoalRequest
from pipeline.timetable.planning_schemas import ContextBundle, SlotSearchRequest

IST = ZoneInfo("Asia/Kolkata")
STUDENT = {"erp_id": "202401999", "role": "student"}


def ahead(days, hour=23):
    return (datetime.datetime.now(IST) + datetime.timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0)


def week(classes_a_day=5):
    return [{"id": f"{day}-{hour}", "day_of_week": day, "start_time": f"{hour:02}:00", "end_time": f"{hour:02}:50",
             "course_code": f"IT{day}{hour}", "course_name": "Class", "session_type": "lecture"}
            for day in range(5) for hour in range(9, 9 + classes_a_day)]


def context_for(end, **fields):
    return ContextBundle(**{
        "erp_id": STUDENT["erp_id"], "role": "student", "timezone": "Asia/Kolkata",
        "range_start_iso": ahead(0).isoformat(), "range_end_iso": end.isoformat(),
        "timetable_slots": week(), "timetable_available": True, "calendar_complete": True,
        "calendar_status": "ok", "calendar_events": [], "holidays": [], "context_fingerprint": "test", **fields})


@pytest.fixture(autouse=True)
def goal_database(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "goals.db"))
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    for known in (goal_store._INITIALIZED_DBS, preference_service._INITIALIZED_DBS, token_vault._initialized_sqlite_files):
        known.clear()


@pytest.mark.parametrize("constraints", [
    {"step_minutes": 0}, {"step_minutes": -30}, {"session_minutes": 0}, {"unknown": 1},
    {"range_end_iso": "2099-01-01T00:00:00+05:30"}, {"work_start": "20:00", "work_end": "08:00"},
    {"work_start": "23:00"}, {"blocked_windows": [{"start": "9"}]}, "none",
])
def test_unusable_settings_are_refused(constraints):
    for model, fields in ((CreateGoalRequest, {"title": "x", "target_minutes": 60}), (UpdateGoalRequest, {})):
        with pytest.raises(ValidationError):
            model(constraints=constraints, **fields)


def test_usable_settings_are_kept():
    settings = {"session_minutes": 90, "step_minutes": 15, "avoid_weekends": True,
                "blocked_windows": [{"start": "13:00", "end": "14:00", "day": "mon"}]}
    kept = CreateGoalRequest(title="x", target_minutes=60, constraints=settings).constraints
    assert json.loads(json.dumps(kept)) == settings


def test_deadline_has_a_limit():
    for model, fields in ((CreateGoalRequest, {"title": "x", "target_minutes": 60}), (UpdateGoalRequest, {})):
        assert model(deadline_at=ahead(MAX_GOAL_DAYS - 1).isoformat(), **fields).deadline_at
        with pytest.raises(ValidationError, match="at most"):
            model(deadline_at=ahead(MAX_GOAL_DAYS + 2).isoformat(), **fields)


def test_goal_that_cannot_be_planned_is_not_stored(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise ValueError("no plan")

    monkeypatch.setattr(plan_builder, "build_goal_action_plan", refuse)
    end = ahead(5)
    with pytest.raises(ValueError, match="no plan"):
        goal_engine.validate_and_create_goal(
            STUDENT, {"title": "x", "target_minutes": 60, "deadline_at": end.isoformat()}, context=context_for(end))
    assert goal_store.list_goals(STUDENT["erp_id"]) == []


def test_stored_goal_keeps_the_planned_id():
    end = ahead(5)
    goal, _, plan = goal_engine.validate_and_create_goal(
        STUDENT, {"title": "x", "target_minutes": 60, "deadline_at": end.isoformat()}, context=context_for(end))
    assert plan.goal_id == goal.goal_id == goal_store.list_goals(STUDENT["erp_id"])[0].goal_id


def test_saved_goal_with_old_settings_is_still_evaluated():
    goal = goal_store.create_goal(STUDENT["erp_id"], {"title": "x", "target_minutes": 60})
    with token_vault._connect() as conn:
        conn.execute("UPDATE gcal_scheduling_goals SET constraints_json = ?, deadline_at = ?, expires_at = ?",
                     (json.dumps({"step_minutes": 0, "session_minutes": 45, "old": 1}),
                      ahead(4000).isoformat(), ahead(4000).isoformat()))
    assert goal_store.get_goal(goal.goal_id, STUDENT["erp_id"]).constraints == {"session_minutes": 45}
    start = time.perf_counter()
    _, _, result = goal_engine.evaluate_goal_progress(goal.goal_id, STUDENT, context=context_for(ahead(MAX_GOAL_DAYS)))
    assert result["feasible"] and time.perf_counter() - start < 5


def search(days=1, **fields):
    return SlotSearchRequest(range_start_iso=ahead(1, 0).isoformat(), range_end_iso=ahead(days + 1, 0).isoformat(),
                             duration_minutes=60, **fields)


def test_search_refuses_a_step_that_never_ends():
    for step in (0, -30):
        with pytest.raises(ValueError):
            slot_engine.find_free_slots(context_for(ahead(2)), search().model_copy(update={"step_minutes": step}))
    with pytest.raises(ValueError):
        slot_engine.find_free_slots(context_for(ahead(2)), search(days=4000))


def test_override_that_the_search_refuses_is_ignored():
    merged = slot_engine.resolve_slot_search_request(
        search(), override_fields={"step_minutes": 0, "buffer_minutes": 10,
                                   "blocked_windows": [{"start": "10:00", "end": "11:00"}]})
    assert (merged.step_minutes, merged.buffer_minutes, merged.blocked_windows[0].start) == (30, 10, "10:00")


def test_semester_long_search_is_quick():
    preferences = SchedulingPreferences(erp_id=STUDENT["erp_id"])
    context = context_for(ahead(MAX_GOAL_DAYS), scheduling_preferences=preferences)
    start = time.perf_counter()
    found = slot_engine.find_free_slots(context, search(days=MAX_GOAL_DAYS - 2, max_options=50))
    assert len(found.options) == 50 and time.perf_counter() - start < 5
