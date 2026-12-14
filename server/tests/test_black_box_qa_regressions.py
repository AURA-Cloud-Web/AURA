"""Regression tests for bugs uncovered during the Black-Box Extreme QA campaign (REG-*)."""

from __future__ import annotations

import datetime
import types
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import jwt
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth import ALGORITHM, INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER
from api.routes import calendar_routes, timetable_routes
from pipeline.aura_chat import is_greeting_or_meta
from pipeline.aura_chat_graph import PERSONAL_RECORDS_UNAVAILABLE_RESPONSE, AuraChatGraph, SimpleIdentity
from pipeline.exceptions import RAGPipelineError
from pipeline.google_calendar import reader, token_vault
from pipeline.timetable import (
    agent as timetable_agent_mod,
    availability_service,
    booking_service,
    booking_store,
    directory_service,
    goal_engine,
    goal_store,
    intent_extractor,
    planner_orchestrator,
    service,
    task_store,
)
from pipeline.timetable.booking_schemas import BookingType, DirectoryParticipant
from pipeline.timetable.goal_schemas import CreateGoalRequest

_IST = ZoneInfo("Asia/Kolkata")


def _auth_headers(secret: str, erp_id: str, role: str, dept: str = "ICT") -> dict[str, str]:
    now = datetime.datetime.now(datetime.timezone.utc)
    tok = jwt.encode(
        {
            "erpId": erp_id,
            "role": role,
            "department": dept,
            "iss": INTERNAL_JWT_ISSUER,
            "aud": INTERNAL_JWT_AUDIENCE,
            "iat": int(now.timestamp()),
            "exp": int((now + datetime.timedelta(minutes=15)).timestamp()),
        },
        secret,
        algorithm=ALGORITHM,
    )
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture()
def isolated_p4(tmp_path, monkeypatch):
    db_file = tmp_path / "qa_reg.sqlite"
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(token_vault, "uses_postgres", lambda: False)
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(db_file))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "test-client")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("INTERNAL_JWT_SECRET", "reg-test-secret-key-at-least-32-bytes")
    yield db_file


# ---------------------------------------------------------------------------
# REG-ERP / REG-429 / REG-CAP / REG-GUEST
# ---------------------------------------------------------------------------

def test_reg_hinglish_followup_and_capabilities_routing():
    for q in (
        "kal kya hai mera",
        "when i am free",
        "i have class tmrw?",
        "my next lecture when",
        "show my time table pls",
    ):
        assert timetable_agent_mod.is_own_timetable_query(q), q

    hist = [
        {"role": "user", "content": "Show my timetable tomorrow."},
        {"role": "assistant", "content": "Tomorrow (Monday) you have IT314 at 08:00."},
    ]
    for fq in ("Show me tomorrow.", "What about Friday?", "What about after lunch?", "Same time."):
        assert timetable_agent_mod.is_own_timetable_followup(fq, hist), fq

    assert is_greeting_or_meta("What can you help me with?")
    assert is_greeting_or_meta("Hi, what can you help a faculty member with?")

    graph = AuraChatGraph.__new__(AuraChatGraph)
    res_state = AuraChatGraph._n_greeting_check(graph, {"query": "What can you help me with?", "history": []})
    ans = res_state["result"]["answer"]
    assert "Timetable" in ans and "Alumni" not in ans and "placement" not in ans.lower()


def test_reg_agent_429_does_not_degrade_to_erp_refusal():
    def failing_run(**_kw):
        raise RAGPipelineError("API request failed with retryable status 429: Rate limit reached")

    fake = types.SimpleNamespace(
        timetable_agent=types.SimpleNamespace(run=failing_run),
        _tool_role=AuraChatGraph._tool_role,
    )
    out = AuraChatGraph._n_timetable_read(
        fake,
        {"query": "What classes do I have on Friday?", "identity": SimpleIdentity({"role": "student", "erp_id": "DEMO123"}), "history": []},
    )
    assert out["result"] is not None
    assert out["result"]["failure_stage"] == "vllm_timeout"
    assert PERSONAL_RECORDS_UNAVAILABLE_RESPONSE not in out["result"]["answer"]


def test_reg_guest_timetable_query_gets_signin_prompt_not_academic_office():
    fake = types.SimpleNamespace(timetable_agent=types.SimpleNamespace(run=lambda **_k: {}))
    out = AuraChatGraph._n_personal_tools(
        fake,
        {"query": "What is my timetable today?", "identity": SimpleIdentity({"role": "guest", "erp_id": "GUEST1"}), "history": []},
    )
    assert out["result"]["failure_stage"] == "guest_gate"
    assert "@dau.ac.in" in out["result"]["answer"]
    assert "Academic Office" not in out["result"]["answer"]


# ---------------------------------------------------------------------------
# REG-DATE / REG-DATA
# ---------------------------------------------------------------------------

def test_reg_date_weekday_resolution_deterministic(monkeypatch):
    # 2026-12-15 is strictly Tuesday (never Thursday).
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

    td, rs, re_d = intent_extractor._resolve_date_mentions("Show my schedule on 15/12/2026", datetime.date(2026, 12, 13))
    assert (td, rs, re_d) == ("2026-12-15", "2026-12-15", "2026-12-15")


def test_reg_master_rows_filters_placeholder_dot_sql(monkeypatch):
    captured = {}

    def fake_query(sql, params=()):
        captured["sql"] = sql
        return []

    monkeypatch.setattr(service.db_conn, "query", fake_query)
    service.get_master_rows(3, 5, "A", "ICT")
    assert "IN ('', '.')" in captured["sql"]


# ---------------------------------------------------------------------------
# REG-DEL-404 / REG-PRIV / REG-422 / REG-COMMON
# ---------------------------------------------------------------------------

def test_reg_timetable_delete_404_and_calendar_security(isolated_p4, monkeypatch):
    app = FastAPI()
    app.include_router(timetable_routes.router)
    app.include_router(calendar_routes.router)
    monkeypatch.setattr(service, "list_my_changes", lambda _id: [])
    secret = "reg-test-secret-key-at-least-32-bytes"
    stu_hdrs = _auth_headers(secret, "DEMO123", "student")

    with TestClient(app) as client:
        assert client.delete("/timetable/me/changes/00000000-0000-0000-0000-000000000000", headers=stu_hdrs).status_code == 404
        assert client.delete("/timetable/me/changes/not-even-a-uuid", headers=stu_hdrs).status_code == 404

        # Pydantic 422 should never leak model class names
        bad_goal = client.post("/calendar/goals", json={"title": "Test", "target_minutes": 999999}, headers=stu_hdrs)
        assert bad_goal.status_code == 422
        assert "CreateGoalRequest" not in bad_goal.text

        # Student directory enumeration blocked
        enum_res = client.get("/calendar/directory/search?q=202401243&role=student", headers=stu_hdrs)
        assert enum_res.status_code == 403

        all_res = client.get("/calendar/directory/search?q=202401243&role=all", headers=stu_hdrs)
        assert all_res.status_code == 200
        assert all(p["role"] != "student" for p in all_res.json()["results"])
        assert all("calendar_linked" not in p and "has_write_scope" not in p for p in all_res.json()["results"])


def test_reg_common_slots_dates_completeness_and_privacy(isolated_p4, monkeypatch):
    app = FastAPI()
    app.include_router(calendar_routes.router)
    secret = "reg-test-secret-key-at-least-32-bytes"
    stu_hdrs = _auth_headers(secret, "DEMO123", "student")

    monkeypatch.setattr(reader, "list_free_busy_normalized", lambda *_a, **_k: {"status": "not_connected", "completeness": "calendar_unlinked", "busy": [], "warnings": []})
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

    with TestClient(app) as client:
        # Invalid Feb 30 date (date_start alias) -> 422, not 200 today fallback
        feb30 = client.post(
            "/calendar/availability/common-slots",
            json={"participant_erp_ids": ["FAC123"], "date_start": "2026-02-30", "date_end": "2026-03-01"},
            headers=stu_hdrs,
        )
        assert feb30.status_code == 422

        # Reversed range -> 422
        rev = client.post(
            "/calendar/availability/common-slots",
            json={"participant_erp_ids": ["FAC123"], "date_start": "2026-12-23", "date_end": "2026-12-21"},
            headers=stu_hdrs,
        )
        assert rev.status_code == 422

        # Valid range on Mon..Wed returns slots + honest unlinked completeness + no peer link status leak
        ok_res = client.post(
            "/calendar/availability/common-slots",
            json={"participant_erp_ids": ["FAC123"], "date_start": "2026-12-21", "date_end": "2026-12-23", "duration_minutes": 30},
            headers=stu_hdrs,
        )
        assert ok_res.status_code == 200
        body = ok_res.json()
        assert len(body["candidates"]) >= 1
        assert body["completeness"] != "complete"
        assert all("User FAC123" not in w for w in body["warnings"])


# ---------------------------------------------------------------------------
# REG-BOOK-POL / REG-BOOK-RACE
# ---------------------------------------------------------------------------

def test_reg_booking_enforces_working_days_and_idempotency_race(isolated_p4, monkeypatch):
    monkeypatch.setattr(directory_service, "resolve_faculty", lambda q, **_k: DirectoryParticipant(erp_id="FAC1", role="faculty", display_name="Prof One", email="f1@dau.ac.in"))
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a, **_k: (True, "ok"))
    monkeypatch.setattr(reader, "list_free_busy_normalized", lambda *_a, **_k: {"status": "not_connected", "completeness": "calendar_unlinked", "busy": [], "warnings": []})
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"timetable": []})
    monkeypatch.setattr(service, "get_faculty_rows", lambda _init: [])

    now = datetime.datetime(2026, 12, 13, 10, 0, tzinfo=_IST)
    stu = {"erp_id": "DEMO123", "role": "student", "email": "s@dau.ac.in"}

    # Sunday 11:00 rejected
    with pytest.raises(booking_store.BookingStoreError, match="working days"):
        booking_service.propose_booking(
            stu, booking_type=BookingType.OFFICE_HOURS, title="Sunday Bad",
            start_at_iso="2026-12-20T11:00:00+05:30", end_at_iso="2026-12-20T11:30:00+05:30",
            host_query="FAC1", now=now,
        )

    # Monday 21:00 rejected
    with pytest.raises(booking_store.BookingStoreError, match="working days"):
        booking_service.propose_booking(
            stu, booking_type=BookingType.OFFICE_HOURS, title="Night Bad",
            start_at_iso="2026-12-21T21:00:00+05:30", end_at_iso="2026-12-21T21:30:00+05:30",
            host_query="FAC1", now=now,
        )

    # Concurrent calls with identical idempotency_key must replay same booking without 409
    def _create(_i):
        return booking_service.propose_booking(
            stu, booking_type=BookingType.OFFICE_HOURS, title="Race Ok",
            start_at_iso="2026-12-21T14:00:00+05:30", end_at_iso="2026-12-21T14:30:00+05:30",
            host_query="FAC1", idempotency_key="race-idem-001", now=now,
        )

    with ThreadPoolExecutor(max_workers=4) as ex:
        recs = list(ex.map(_create, range(4)))
    assert len({r.booking_id for r in recs}) == 1


# ---------------------------------------------------------------------------
# REG-GOAL / REG-POLICY / REG-LONGCHAT
# ---------------------------------------------------------------------------

def test_reg_goal_validation_policy_qa_and_longchat_modify_cancel(isolated_p4, monkeypatch):
    now = datetime.datetime(2026, 12, 13, 10, 0, tzinfo=_IST)
    stu = {"erp_id": "DEMO123", "role": "student"}
    fac = {"erp_id": "FAC123", "role": "faculty"}

    # BREAK-006 / DATE-018 / DATE-019 rejected before DB goal creation
    for bad_q in (
        "Add a study goal of 500 hours before tonight.",
        "Schedule a study session for -30 minutes tomorrow.",
        "Schedule a study session for 0 minutes tomorrow.",
    ):
        r = planner_orchestrator.run_phase2_calendar_turn(bad_q, stu, now_ist=now)
        assert "Connect your Google Calendar" not in r["answer"]
        assert goal_store.list_goals("DEMO123") == []

    # goal_engine rejects target_minutes exceeding available span
    with pytest.raises(goal_engine.GoalValidationError):
        goal_engine.validate_and_create_goal(
            stu,
            CreateGoalRequest(title="Impossible", target_minutes=6000, deadline_at="2026-12-13T23:59:00+05:30"),
            now_ist=now,
        )
    assert goal_store.list_goals("DEMO123") == []

    # Policy & Faculty workflow Q&A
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

    # LONGCHAT-01 T12 -> T13 -> T14 -> T15 resize + cancel loop fix
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"timetable": []})
    monkeypatch.setattr(reader, "list_events_in_range", lambda *_a, **_k: {"status": "not_connected", "completeness": "calendar_unlinked", "events": []})
    monkeypatch.setattr(planner_orchestrator.intent_extractor.InferenceRouter, "call_with_rotation", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("offline-fallback")))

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


def test_reg_add_meeting_typo_and_time_window_routing_and_planner(isolated_p4, monkeypatch):
    from pipeline.timetable import context_retriever
    from pipeline.timetable.planning_schemas import CalendarIntentType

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

    prompts = (
        "add meeting of tommorow between 10 AM to 11AM",
        "add meeting of tommorow between 10 AM to 11AM in calender",
        "add meeting of tommorow between 10 AM to 11AM in time table",
    )
    for q in prompts:
        assert timetable_agent_mod._is_phase2_calendar_query(q) is True, q
        assert timetable_agent_mod._required_calendar_tool(q, []) is None, q
        assert timetable_agent_mod._is_timetable_edit_intent(q) is False, q

        intent = intent_extractor.extract_calendar_intent(q, now_ist=now, role="student")
        assert intent.intent == CalendarIntentType.SCHEDULE_STUDY_SESSION, q
        assert intent.target_date == "2026-12-14", q
        assert intent.preferred_time_start == "10:00", q
        assert intent.duration_minutes == 60, q
        assert intent.subject_or_title == "Meeting", q

        out = planner_orchestrator.run_phase2_calendar_turn(q, stu, now_ist=now)
        assert "couldn't resolve" not in out["answer"].lower(), q
        assert "synced to google calendar" not in out["answer"].lower(), q
        act = out.get("action_required") or {}
        assert act.get("type") == "calendar_plan", out
        assert act.get("task_id"), out
        assert "ready for confirmation" in out["answer"].lower(), out
        items = act.get("plan_items") or []
        assert len(items) == 1
        assert items[0]["action_type"] == "create_calendar_event"
        assert items[0]["date"] == "2026-12-14"
        assert items[0]["start_time"] == "10:00"
        assert items[0]["end_time"] == "11:00"
        assert items[0]["title"] == "Meeting"

    # Simulate an LLM misclassifying "add meeting ... in time table" as MANAGE_PREFERENCES; deterministic guards rescue it.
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
    assert rescued.target_date == "2026-12-14"
    assert rescued.preferred_time_start == "10:00"
    assert rescued.duration_minutes == 60
    assert rescued.subject_or_title == "Meeting"

    # Existing timetable edits & calendar sync prompts must preserve their original routing.
    assert timetable_agent_mod._is_timetable_edit_intent("Add a class IT401 to my timetable") is True
    assert timetable_agent_mod._is_phase2_calendar_query("Add a class IT401 to my timetable") is False
    assert timetable_agent_mod._required_calendar_tool("can you add my timetable into calender", []) == "sync_timetable_to_calendar"
    assert timetable_agent_mod._is_phase2_calendar_query("can you add my timetable into calender") is False

    # Unqualified date "can you make meeting schedule at 2PM to 3PM in calender" must NOT trigger timetable sync;
    # clarifies date with 14:00-15:00 alternatives and schedules 14:00-15:00 once date is given.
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
    act_make_2 = t_make_2.get("action_required") or {}
    assert act_make_2.get("phase") == "waiting_for_confirmation"
    items_make_2 = act_make_2.get("plan_items") or []
    assert len(items_make_2) == 1
    assert items_make_2[0]["date"] == "2026-12-13"
    assert items_make_2[0]["start_time"] == "14:00"
    assert items_make_2[0]["end_time"] == "15:00"
    assert items_make_2[0]["title"] == "Meeting"

    t_make_tmrw = planner_orchestrator.run_phase2_calendar_turn(
        "can you make meeting schedule tomorrow at 2PM to 3PM in calender", stu, now_ist=now
    )
    items_tmrw = (t_make_tmrw.get("action_required") or {}).get("plan_items") or []
    assert len(items_tmrw) == 1
    assert items_tmrw[0]["date"] == "2026-12-14"
    assert items_tmrw[0]["start_time"] == "14:00"
    assert items_tmrw[0]["end_time"] == "15:00"
    assert items_tmrw[0]["title"] == "Meeting"
