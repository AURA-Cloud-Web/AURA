"""Regression tests for timetable/calendar API endpoints, bookings, goals, and intent routing."""

from __future__ import annotations

import datetime
import types
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import calendar_routes, timetable_routes
from helpers import make_auth_headers
from pipeline.google_calendar import reader, token_vault
from pipeline.timetable import (
    agent as timetable_agent_mod,
    booking_service,
    booking_store,
    context_retriever,
    directory_service,
    goal_engine,
    goal_store,
    intent_extractor,
    planner_orchestrator,
    service,
)
from pipeline.timetable.booking_schemas import BookingType, DirectoryParticipant
from pipeline.timetable.goal_schemas import CreateGoalRequest
from pipeline.timetable.planning_schemas import CalendarIntentType

_IST = ZoneInfo("Asia/Kolkata")


def test_date_weekday_resolution_deterministic(monkeypatch):
    monkeypatch.setattr(
        service,
        "get_effective_timetable",
        lambda _id: {
            "timetable": [
                {"day_of_week": 1, "day": "Tuesday", "start_time": "09:00", "end_time": "09:50", "course_code": "IT304"}
            ]
        },
    )
    res = service.check_my_schedule(
        {"role": "student", "erp_id": "DEMO123"},
        date="15/12/2026",
        now=datetime.datetime(2026, 12, 13, 10, 0, tzinfo=_IST),
    )
    assert res["day"] == "Tuesday"
    assert res["date"] == "2026-12-15"
    assert len(res["classes"]) == 1

    ctx_msg = timetable_agent_mod._current_context_message("Show my schedule on 15/12/2026.")
    assert "2026-12-15 (15/12/2026) is Tuesday" in ctx_msg["content"]

    assert intent_extractor._resolve_date_mentions(
        "Show my schedule on 15/12/2026", datetime.date(2026, 12, 13)
    ) == ("2026-12-15", "2026-12-15", "2026-12-15")


def test_master_rows_filters_placeholder_dot_sql(monkeypatch):
    captured = {}
    monkeypatch.setattr(service.db_conn, "query", lambda sql, params=(): captured.setdefault("sql", sql) and [] or [])
    service.get_master_rows(3, 5, "A", "ICT")
    assert "IN ('', '.')" in captured["sql"]


def test_timetable_delete_404_and_calendar_security(isolated_sqlite_vault, monkeypatch):
    app = FastAPI()
    app.include_router(timetable_routes.router)
    app.include_router(calendar_routes.router)
    monkeypatch.setattr(service, "list_my_changes", lambda _id: [])
    stu_hdrs = make_auth_headers("DEMO123", "student")

    with TestClient(app) as client:
        assert client.delete("/timetable/me/changes/00000000-0000-0000-0000-000000000000", headers=stu_hdrs).status_code == 404
        assert client.delete("/timetable/me/changes/not-even-a-uuid", headers=stu_hdrs).status_code == 404

        bad_goal = client.post("/calendar/goals", json={"title": "Test", "target_minutes": 999999}, headers=stu_hdrs)
        assert bad_goal.status_code == 422
        assert "CreateGoalRequest" not in bad_goal.text

        assert client.get("/calendar/directory/search?q=202401243&role=student", headers=stu_hdrs).status_code == 403

        all_res = client.get("/calendar/directory/search?q=202401243&role=all", headers=stu_hdrs)
        assert all_res.status_code == 200
        assert all(p["role"] != "student" for p in all_res.json()["results"])
        assert all("calendar_linked" not in p and "has_write_scope" not in p for p in all_res.json()["results"])


def test_common_slots_dates_completeness_and_privacy(isolated_sqlite_vault, monkeypatch):
    app = FastAPI()
    app.include_router(calendar_routes.router)
    stu_hdrs = make_auth_headers("DEMO123", "student")

    monkeypatch.setattr(
        reader,
        "list_free_busy_normalized",
        lambda *_a, **_k: {"status": "not_connected", "completeness": "calendar_unlinked", "busy": [], "warnings": []},
    )
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"timetable": []})
    monkeypatch.setattr(service, "get_faculty_rows", lambda _init: [])
    monkeypatch.setattr(
        directory_service,
        "resolve_participants",
        lambda _req, qs: [
            DirectoryParticipant(erp_id=q, role="faculty" if q == "FAC123" else "student", display_name=f"User {q}")
            for q in qs
        ],
    )
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a: (True, "ok"))

    with TestClient(app) as client:
        assert client.post(
            "/calendar/availability/common-slots",
            json={"participant_erp_ids": ["FAC123"], "date_start": "2026-02-30", "date_end": "2026-03-01"},
            headers=stu_hdrs,
        ).status_code == 422

        assert client.post(
            "/calendar/availability/common-slots",
            json={"participant_erp_ids": ["FAC123"], "date_start": "2026-12-23", "date_end": "2026-12-21"},
            headers=stu_hdrs,
        ).status_code == 422

        # Past slots are never offered, so the range has to stay in the future.
        monday = datetime.date.today() + datetime.timedelta(days=7 - datetime.date.today().weekday())
        ok_res = client.post(
            "/calendar/availability/common-slots",
            json={"participant_erp_ids": ["FAC123"], "date_start": monday.isoformat(), "date_end": (monday + datetime.timedelta(days=2)).isoformat(), "duration_minutes": 30},
            headers=stu_hdrs,
        )
        assert ok_res.status_code == 200
        body = ok_res.json()
        assert len(body["candidates"]) >= 1
        assert body["completeness"] != "complete"
        assert all("User FAC123" not in w for w in body["warnings"])


def test_booking_enforces_working_days_and_idempotency_race(isolated_sqlite_vault, monkeypatch):
    monkeypatch.setattr(
        directory_service,
        "resolve_faculty",
        lambda q, **_k: DirectoryParticipant(erp_id="FAC1", role="faculty", display_name="Prof One", email="f1@dau.ac.in"),
    )
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(
        reader,
        "list_free_busy_normalized",
        lambda *_a, **_k: {"status": "not_connected", "completeness": "calendar_unlinked", "busy": [], "warnings": []},
    )
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"timetable": []})
    monkeypatch.setattr(service, "get_faculty_rows", lambda _init: [])

    now = datetime.datetime(2026, 12, 13, 10, 0, tzinfo=_IST)
    stu = {"erp_id": "DEMO123", "role": "student", "email": "s@dau.ac.in"}

    for title, start_iso, end_iso in (
        ("Sunday Bad", "2026-12-20T11:00:00+05:30", "2026-12-20T11:30:00+05:30"),
        ("Night Bad", "2026-12-21T21:00:00+05:30", "2026-12-21T21:30:00+05:30"),
    ):
        with pytest.raises(booking_store.BookingStoreError, match="working days"):
            booking_service.propose_booking(
                stu, booking_type=BookingType.OFFICE_HOURS, title=title,
                start_at_iso=start_iso, end_at_iso=end_iso, host_query="FAC1", now=now,
            )

    def _create(_i):
        return booking_service.propose_booking(
            stu, booking_type=BookingType.OFFICE_HOURS, title="Race Ok",
            start_at_iso="2026-12-21T14:00:00+05:30", end_at_iso="2026-12-21T14:30:00+05:30",
            host_query="FAC1", idempotency_key="race-idem-001", now=now,
        )

    with ThreadPoolExecutor(max_workers=4) as ex:
        recs = list(ex.map(_create, range(4)))
    assert len({r.booking_id for r in recs}) == 1


def test_goal_validation_policy_qa_and_longchat_modify_cancel(isolated_sqlite_vault, monkeypatch):
    now = datetime.datetime(2026, 12, 13, 10, 0, tzinfo=_IST)
    stu = {"erp_id": "DEMO123", "role": "student"}
    fac = {"erp_id": "FAC123", "role": "faculty"}

    for bad_q in (
        "Add a study goal of 500 hours before tonight.",
        "Schedule a study session for -30 minutes tomorrow.",
        "Schedule a study session for 0 minutes tomorrow.",
    ):
        r = planner_orchestrator.run_phase2_calendar_turn(bad_q, stu, now_ist=now)
        assert "Connect your Google Calendar" not in r["answer"]
        assert goal_store.list_goals("DEMO123") == []

    with pytest.raises(goal_engine.GoalValidationError):
        goal_engine.validate_and_create_goal(
            stu,
            CreateGoalRequest(title="Impossible", target_minutes=6000, deadline_at="2026-12-13T23:59:00+05:30"),
            now_ist=now,
        )
    assert goal_store.list_goals("DEMO123") == []

    r_fac = planner_orchestrator.run_phase2_calendar_turn("How do students book office hours with me?", fac, now_ist=now)
    assert "Availability Rules" in r_fac["answer"] and "read-only" not in r_fac["answer"]

    r_pol = planner_orchestrator.run_phase2_calendar_turn(
        "What are DAU's appointment booking rules (notice time, max duration, working hours)?", stu, now_ist=now
    )
    assert "09:00" in r_pol["answer"] and "18:00" in r_pol["answer"]

    r_sun = planner_orchestrator.run_phase2_calendar_turn(
        "Schedule a faculty appointment on Sunday at 10 PM.", stu, now_ist=now
    )
    assert "MON" in r_sun["answer"].upper() and "09:00" in r_sun["answer"]

    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"timetable": []})
    monkeypatch.setattr(
        reader, "list_events_in_range", lambda *_a, **_k: {"status": "not_connected", "completeness": "calendar_unlinked", "events": []}
    )
    monkeypatch.setattr(
        planner_orchestrator.intent_extractor.InferenceRouter,
        "call_with_rotation",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("offline-fallback")),
    )

    tid = "reg-longchat-thread"
    t12 = planner_orchestrator.run_phase2_calendar_turn(
        "Create a 2 hour study goal for Software Engineering before Thursday.", stu, thread_id=tid, now_ist=now
    )
    assert "120 min" in t12["answer"]
    assert len([a for a in t12["action_required"]["plan_items"] if a.get("action_type") == "create_calendar_event"]) == 2

    t13 = planner_orchestrator.run_phase2_calendar_turn("Wait make it 1 hour instead.", stu, thread_id=tid, now_ist=now)
    assert len([a for a in t13["action_required"]["plan_items"] if a.get("action_type") == "create_calendar_event"]) == 1
    assert "1 action(s)" in t13["answer"] or "60" in t13["answer"]

    t14 = planner_orchestrator.run_phase2_calendar_turn("Actually cancel that goal.", stu, thread_id=tid, now_ist=now)
    assert "cancel" in t14["answer"].lower()

    t15 = planner_orchestrator.run_phase2_calendar_turn("Yes.", stu, thread_id=tid, now_ist=now)
    assert "cancelled" in t15["answer"].lower() or "no pending" in t15["answer"].lower()


def test_add_meeting_typo_and_time_window_routing_and_planner(isolated_sqlite_vault, monkeypatch):
    now = datetime.datetime(2026, 12, 13, 17, 30, tzinfo=_IST)
    stu = {"erp_id": "202401243", "role": "student"}

    expiry = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)).isoformat()
    token_vault.store_tokens("202401243", "acc", "ref", expiry, scope=token_vault.SCOPE_EVENTS)
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"timetable": []})
    monkeypatch.setattr(
        context_retriever,
        "_call_reader_list_events",
        lambda *_a, **_k: {"status": "connected", "completeness": "complete", "events": []},
    )
    monkeypatch.setattr(
        intent_extractor.InferenceRouter,
        "call_with_rotation",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("offline-fallback")),
    )

    for q in (
        "add meeting of tommorow between 10 AM to 11AM",
        "add meeting of tommorow between 10 AM to 11AM in calender",
        "add meeting of tommorow between 10 AM to 11AM in time table",
    ):
        assert timetable_agent_mod._is_phase2_calendar_query(q) is True, q
        assert timetable_agent_mod._required_calendar_tool(q, []) is None, q
        assert timetable_agent_mod._is_timetable_edit_intent(q) is False, q

        intent = intent_extractor.extract_calendar_intent(q, now_ist=now, role="student")
        assert intent.intent == CalendarIntentType.SCHEDULE_STUDY_SESSION, q
        assert (intent.target_date, intent.preferred_time_start, intent.duration_minutes, intent.subject_or_title) == (
            "2026-12-14", "10:00", 60, "Meeting"
        )

        out = planner_orchestrator.run_phase2_calendar_turn(q, stu, now_ist=now)
        assert "couldn't resolve" not in out["answer"].lower(), q
        assert "synced to google calendar" not in out["answer"].lower(), q
        act = out.get("action_required") or {}
        assert act.get("type") == "calendar_plan" and act.get("task_id"), out
        assert "ready for confirmation" in out["answer"].lower(), out
        items = act.get("plan_items") or []
        assert len(items) == 1
        assert (items[0]["action_type"], items[0]["date"], items[0]["start_time"], items[0]["end_time"], items[0]["title"]) == (
            "create_calendar_event", "2026-12-14", "10:00", "11:00", "Meeting"
        )

    fake_resp = types.SimpleNamespace(
        choices=[
            types.SimpleNamespace(
                message=types.SimpleNamespace(
                    content='{"intent": "MANAGE_PREFERENCES", "confidence": 0.7, "objective": "add meeting"}'
                )
            )
        ]
    )
    monkeypatch.setattr(intent_extractor.InferenceRouter, "call_with_rotation", lambda *_a, **_k: fake_resp)
    rescued = intent_extractor.extract_calendar_intent(
        "add meeting of tommorow between 10 AM to 11AM in time table", now_ist=now, role="student"
    )
    assert rescued.intent == CalendarIntentType.SCHEDULE_STUDY_SESSION
    assert (rescued.target_date, rescued.preferred_time_start, rescued.duration_minutes, rescued.subject_or_title) == (
        "2026-12-14", "10:00", 60, "Meeting"
    )

    assert timetable_agent_mod._is_timetable_edit_intent("Add a class IT401 to my timetable") is True
    assert timetable_agent_mod._is_phase2_calendar_query("Add a class IT401 to my timetable") is False
    assert timetable_agent_mod._required_calendar_tool("can you add my timetable into calender", []) == "sync_timetable_to_calendar"
    assert timetable_agent_mod._is_phase2_calendar_query("can you add my timetable into calender") is False

    q_make = "can you make meeting schedule at 2PM to 3PM in calender"
    assert timetable_agent_mod._is_phase2_calendar_query(q_make) is True
    assert timetable_agent_mod._required_calendar_tool(q_make, []) is None
    assert timetable_agent_mod._is_timetable_edit_intent(q_make) is False

    monkeypatch.setattr(
        intent_extractor.InferenceRouter,
        "call_with_rotation",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("offline-fallback")),
    )
    t_make_1 = planner_orchestrator.run_phase2_calendar_turn(q_make, stu, thread_id="reg-make-meeting", now_ist=now)
    assert "synced to google calendar" not in t_make_1["answer"].lower()
    act_make_1 = t_make_1.get("action_required") or {}
    assert act_make_1.get("phase") == "waiting_for_clarification"
    assert "which date" in t_make_1["answer"].lower()
    assert all(a["start_time"] == "14:00" and a["end_time"] == "15:00" for a in (act_make_1.get("alternatives") or []))

    t_make_2 = planner_orchestrator.run_phase2_calendar_turn("today", stu, thread_id="reg-make-meeting", now_ist=now)
    items_make_2 = (t_make_2.get("action_required") or {}).get("plan_items") or []
    assert (t_make_2.get("action_required") or {}).get("phase") == "waiting_for_confirmation"
    assert len(items_make_2) == 1
    assert (items_make_2[0]["date"], items_make_2[0]["start_time"], items_make_2[0]["end_time"], items_make_2[0]["title"]) == (
        "2026-12-13", "14:00", "15:00", "Meeting"
    )

    t_make_tmrw = planner_orchestrator.run_phase2_calendar_turn(
        "can you make meeting schedule tomorrow at 2PM to 3PM in calender", stu, now_ist=now
    )
    items_tmrw = (t_make_tmrw.get("action_required") or {}).get("plan_items") or []
    assert len(items_tmrw) == 1
    assert (items_tmrw[0]["date"], items_tmrw[0]["start_time"], items_tmrw[0]["end_time"], items_tmrw[0]["title"]) == (
        "2026-12-14", "14:00", "15:00", "Meeting"
    )
