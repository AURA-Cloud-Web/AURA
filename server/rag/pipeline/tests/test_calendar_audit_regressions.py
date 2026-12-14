"""Regression tests for the Calendar & Timetable full-stack audit fixes."""

from __future__ import annotations

import datetime
import sqlite3
from types import SimpleNamespace

import jwt
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import ALGORITHM, INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER
from pipeline.google_calendar import client as gcal_client, sync_status, token_vault
from pipeline.timetable import (
    booking_service,
    booking_store,
    directory_service,
    goal_engine,
    goal_store,
    intent_extractor,
    notification_coordinator,
    planner_orchestrator,
    preference_service,
    service,
    shared_events_service,
    slot_engine,
)
from pipeline.timetable.booking_schemas import DirectoryParticipant, SharedEventRecord, UnifiedNotificationRecord
from pipeline.timetable.planning_schemas import CalendarIntentType


def _auth_headers(secret: str, *, erp_id: str, role: str = "student", **extra) -> dict[str, str]:
    now = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        "erpId": erp_id,
        "role": role,
        "department": extra.pop("department", "ICT"),
        "fullName": extra.pop("full_name", f"User {erp_id}"),
        "iss": INTERNAL_JWT_ISSUER,
        "aud": INTERNAL_JWT_AUDIENCE,
        "iat": now,
        "exp": now + datetime.timedelta(minutes=15),
        **extra,
    }
    tok = jwt.encode(payload, secret, algorithm=ALGORITHM)
    return {"Authorization": f"Bearer {tok}"}


def test_db_pool_default_and_pg_has_column_cache(monkeypatch, tmp_path):
    from pathlib import Path
    import db.connection as db_conn

    assert db_conn.AUTH_DB_POOL_MAX == 8
    env_example = (Path(__file__).resolve().parents[2] / ".env.example").read_text()
    assert "AUTH_DB_POOL_MAX=8" in env_example

    # Verify gcal_webhook_channels is no longer created in vault SQLite schema
    db_path = tmp_path / "vault.db"
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(db_path))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    token_vault.store_tokens("STU_TV", "acc", "ref", "2030-01-01T00:00:00+00:00", token_vault.SCOPE_EVENTS)
    with sqlite3.connect(db_path) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "gcal_webhook_channels" not in tables

    # _pg_has_column caches verified True results under lock and does not cache False
    token_vault._pg_column_cache.clear()
    calls = {"count": 0, "answer": (1,)}

    class _Cur:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def execute(self, *_a):
            calls["count"] += 1
        def fetchone(self):
            return calls["answer"]

    class _Conn:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def cursor(self):
            return _Cur()

    monkeypatch.setenv("AUTH_DB_URL", "postgresql://test/db1")
    monkeypatch.setattr(db_conn, "get_conn", lambda: _Conn())
    assert token_vault._pg_has_column("gcal_synced_events", "etag") is True
    assert token_vault._pg_has_column("gcal_synced_events", "etag") is True
    assert calls["count"] == 1

    # Different AUTH_DB_URL DSN must not reuse stale column cache from db1
    monkeypatch.setenv("AUTH_DB_URL", "postgresql://test/db2")
    assert token_vault._pg_has_column("gcal_synced_events", "etag") is True
    assert calls["count"] == 2

    token_vault._pg_column_cache.clear()
    calls["answer"] = None
    assert token_vault._pg_has_column("gcal_sync_jobs", "heartbeat_at") is False
    calls["answer"] = (1,)
    assert token_vault._pg_has_column("gcal_sync_jobs", "heartbeat_at") is True
    assert calls["count"] == 4
    token_vault._pg_column_cache.clear()


def test_shared_events_cohort_lookup_fail_closed_dept_and_full_names(monkeypatch):
    monkeypatch.setattr(
        service,
        "get_effective_timetable",
        lambda _id: {"cohort": {"year": 3, "sem": 5, "sec": "B"}, "timetable": []},
    )
    monkeypatch.setattr(service, "_resolve_dept", lambda _id: None)

    uid, role, dept, year, sem, sec, name = shared_events_service._caller_context(
        {"erp_id": "STU_COH", "role": "student", "full_name": "Aarav Mehta"}
    )
    assert (uid, role, dept, year, sem, sec, name) == ("STU_COH", "student", None, 3, 5, "B", "Aarav Mehta")

    # Cohort event restricted to ICT must FAIL CLOSED when viewer's dept is missing!
    ev = SharedEventRecord(
        event_id="ev_1",
        organizer_erp_id="FAC_1",
        title="ICT Lab Briefing",
        event_type="academic_event",
        visibility_scope="cohort",
        department="ICT",
        target_year=3,
        target_sem=5,
        target_sec="B",
        start_at="2030-01-10T10:00:00+05:30",
        end_at="2030-01-10T11:00:00+05:30",
    )
    assert shared_events_service._can_view_event(
        ev, uid="STU_COH", effective_role="student", dept=None, year=3, sem=5, sec="B"
    ) is False
    assert shared_events_service._can_view_event(
        ev, uid="STU_COH", effective_role="student", dept="ICT", year=3, sem=5, sec="B"
    ) is True

    # booking_service._to_directory_participant reads full_name when name is absent
    dp = booking_service._to_directory_participant(
        {"erp_id": "STU_COH", "role": "student", "full_name": "Aarav Mehta", "email": "aarav@dau.ac.in"},
        "STU_COH",
        "student",
    )
    assert dp.display_name == "Aarav Mehta"


def test_notification_url_mapping_and_dead_symbols_removed():
    rec_bkg = UnifiedNotificationRecord(
        notification_id="n1",
        erp_id="S1",
        booking_id="b1",
        kind="booking_confirmed",
        title="Confirmed",
        body="Confirmed",
        idempotency_key="k1",
        payload={"url": "/calendar"},
    )
    rec_goal = UnifiedNotificationRecord(
        notification_id="n2",
        erp_id="S1",
        goal_id="g1",
        kind="goal_replan",
        title="Goal",
        body="Goal",
        idempotency_key="k2",
        payload={},
    )
    rec_ev = UnifiedNotificationRecord(
        notification_id="n3",
        erp_id="S1",
        shared_event_id="e1",
        kind="shared_event_invited",
        title="Event",
        body="Event",
        idempotency_key="k3",
        payload={"url": "/calendar"},
    )
    assert notification_coordinator.resolve_notification_url(rec_bkg) == "/dashboard?tab=appointments"
    assert notification_coordinator.resolve_notification_url(rec_goal) == "/dashboard?tab=goals"
    assert notification_coordinator.resolve_notification_url(rec_ev) == "/dashboard?tab=events"

    assert not hasattr(gcal_client, "get_events_on_date")
    assert not hasattr(sync_status, "mark_cancelled")
    assert not hasattr(preference_service, "PreferenceServiceError")
    assert not hasattr(service, "has_elective_selections")
    assert not hasattr(slot_engine, "_score_candidate")
    assert not hasattr(planner_orchestrator, "_plan_has_calendar_mutations")

    # Naive ISO timestamps default to IST rather than system timezone
    naive_span = planner_orchestrator._booking_span_fields("2030-01-10T14:00:00", "2030-01-10T14:30:00")
    assert naive_span == {"date": "2030-01-10", "time": "14:00–14:30", "duration_minutes": 30}


def test_goals_dashboard_decoupled_from_calendar_and_cached(monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "vault.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AURA_GOAL_DB", str(tmp_path / "goals.db"))
    monkeypatch.setenv("AURA_PREF_DB", str(tmp_path / "prefs.db"))
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    planner_orchestrator.invalidate_goals_optimization_cache()

    calls = []

    def fake_opt(identity, *, context=None, goals=None, range_days=7, now_ist=None, include_calendar=True):
        calls.append(include_calendar)
        from pipeline.timetable.goal_schemas import OptimizationReport
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        return OptimizationReport(
            erp_id="STU_G1",
            generated_at=now_iso,
            range_start=now_iso,
            range_end=now_iso,
            overall_health="healthy",
            findings=[],
        )

    monkeypatch.setattr(goal_engine, "analyze_schedule_optimization", fake_opt)
    res1 = planner_orchestrator.get_goals_dashboard_for_user("STU_G1")
    res2 = planner_orchestrator.get_goals_dashboard_for_user("STU_G1")
    assert res1["recommendations"] == []
    assert res2["recommendations"] == []
    # Default calls use include_calendar=False and hit short-TTL cache on second call
    assert calls == [False]

    res3 = planner_orchestrator.get_goals_dashboard_for_user("STU_G1", include_calendar=True)
    assert res3["recommendations"] == []
    assert calls == [False, True]
    planner_orchestrator.invalidate_goals_optimization_cache()


def test_intent_extractor_skips_double_llm_normalizer_when_already_normalized(monkeypatch):
    norm_calls = {"n": 0}
    from pipeline.timetable import calendar_query_normalizer
    from pipeline.inference_router import InferenceRouter

    monkeypatch.setattr(
        calendar_query_normalizer,
        "normalize_calendar_query",
        lambda *a, **kw: (norm_calls.__setitem__("n", norm_calls["n"] + 1), None)[1],
    )
    fake_resp = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"intent":"CLARIFICATION_REQUIRED","confidence":0.4,"objective":"unclear","clarification_question":"What?"}'))]
    )
    monkeypatch.setattr(InferenceRouter, "call_with_rotation", lambda *a, **kw: fake_resp)

    already_norm = SimpleNamespace(
        intent="NEEDS_CLARIFICATION",
        degraded=False,
        needs_clarification=True,
        domain="calendar",
    )
    out = intent_extractor.extract_calendar_intent(
        "schedule something",
        now_ist=datetime.datetime(2026, 12, 14, 10, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30))),
        role="student",
        normalized_intent=already_norm,
    )
    assert out.intent == CalendarIntentType.CLARIFICATION_REQUIRED
    assert norm_calls["n"] == 0


def test_reschedule_card_payload_and_calendar_routes_filters_and_common_slots(monkeypatch, tmp_path):
    monkeypatch.setenv("INTERNAL_JWT_SECRET", "test-audit-secret-key-min-32-chars!!")
    monkeypatch.setenv("GOOGLE_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "vault.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AURA_BOOKING_DB", str(tmp_path / "bookings.db"))
    monkeypatch.setenv("AURA_GOAL_DB", str(tmp_path / "goals.db"))
    monkeypatch.setenv("AURA_PREF_DB", str(tmp_path / "prefs.db"))
    monkeypatch.delenv("AUTH_DB_URL", raising=False)

    stu_hdrs = _auth_headers("test-audit-secret-key-min-32-chars!!", erp_id="STU1", role="student")
    fac = DirectoryParticipant(erp_id="FAC1", role="faculty", display_name="Prof. Asha Patel", email="asha@dau.ac.in", department="ICT")
    stu = DirectoryParticipant(erp_id="STU1", role="student", display_name="Riya Shah", email="riya@dau.ac.in", department="ICT")
    monkeypatch.setattr(directory_service, "resolve_participant", lambda q, **_kw: fac if str(q) == "FAC1" else stu)
    monkeypatch.setattr(directory_service, "resolve_participants", lambda _req, qs: [fac if q == "FAC1" else stu for q in qs])
    monkeypatch.setattr(directory_service, "resolve_faculty", lambda *_a, **_kw: fac)
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a, **_kw: (True, "ok"))

    ist = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
    target_day = (datetime.datetime.now(ist) + datetime.timedelta(days=3)).date()
    while target_day.weekday() >= 5:
        target_day += datetime.timedelta(days=1)
    target_date_str = target_day.isoformat()

    booking_store.replace_faculty_rules("FAC1", [{
        "rule_id": "r1",
        "rule_kind": "recurring_office_hours",
        "day_of_week": target_day.weekday(),
        "start_time": "09:00",
        "end_time": "17:00",
        "timezone": "Asia/Kolkata",
        "is_active": True,
    }])

    created = booking_service.propose_booking(
        {"erp_id": "STU1", "role": "student", "full_name": "Riya Shah", "email": "riya@dau.ac.in"},
        booking_type="faculty_appointment",
        title="BTP Check-in",
        start_at_iso=f"{target_date_str}T10:00:00+05:30",
        end_at_iso=f"{target_date_str}T10:30:00+05:30",
        host_query="FAC1",
        proposal_only=True,
        sync_to_google_if_auto_confirmed=False,
    )

    # Direct reschedule card returns complete BookingConfirmationCard fields
    resched = planner_orchestrator._handle_direct_booking_reschedule_action(
        {
            "bookingId": created.booking_id,
            "bookingRevision": created.revision,
            "startAt": f"{target_date_str}T14:00:00+05:30",
            "endAt": f"{target_date_str}T14:30:00+05:30",
            "sync_to_google": False,
        },
        {"erp_id": "STU1", "role": "student"},
        now_ist=datetime.datetime.combine(target_day - datetime.timedelta(days=1), datetime.time(10, 0), tzinfo=ist),
    )
    card = resched["action_required"]
    assert card["event_title"] == "BTP Check-in"
    assert card["date"] == target_date_str
    assert card["time"] == "14:00–14:30"
    assert card["duration_minutes"] == 30
    assert card["booking_status"] == card["status"]
    assert card["booking_status"] in ("pending_confirmation", "rescheduled")
    assert card["participants"][0]["name"] == card["participants"][0]["display_name"]
    assert card["participants"][0]["full_name"] == card["participants"][0]["display_name"]

    client = TestClient(create_app())
    # Legacy endpoints are gone (404)
    assert client.get(f"/calendar/meetings?date={target_date_str}", headers=stu_hdrs).status_code == 404
    assert client.get(f"/calendar/slots/FAC1?date={target_date_str}", headers=stu_hdrs).status_code == 404

    # Date filtering on GET /calendar/bookings
    assert len(client.get(f"/calendar/bookings?from_date={target_date_str}&to_date={target_date_str}", headers=stu_hdrs).json()["bookings"]) == 1
    next_day_str = (target_day + datetime.timedelta(days=1)).isoformat()
    assert len(client.get(f"/calendar/bookings?from_date={next_day_str}", headers=stu_hdrs).json()["bookings"]) == 0

    # Notifications carry source + action_url (/dashboard?tab=...) for faculty host
    fac_hdrs = _auth_headers("test-audit-secret-key-min-32-chars!!", erp_id="FAC1", role="faculty")
    notifs = client.get("/calendar/notifications", headers=fac_hdrs).json()["notifications"]
    assert notifs and all(n["action_url"].startswith("/dashboard?tab=") for n in notifs)
    assert all(n["source"] in ("booking", "goal", "shared_event", "system") for n in notifs)

    # Common slots emit both name/availability_state and display_name/state
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"timetable": [], "cohort": {}})
    monkeypatch.setattr(service, "get_faculty_rows", lambda *_a, **_kw: [])
    cs = client.post(
        "/calendar/availability/common-slots",
        headers=stu_hdrs,
        json={
            "participant_erp_ids": ["FAC1"],
            "date": target_date_str,
            "duration_minutes": 30,
            "include_google_calendar": False,
        },
    )
    assert cs.status_code == 200
    cands = cs.json()["candidates"]
    assert len(cands) > 0
    pa = cands[0]["participant_availability"][0]
    assert "name" in pa and "display_name" in pa
    assert "availability_state" in pa and "state" in pa


def test_latency_and_pool_query_reduction_regressions(monkeypatch, tmp_path):
    """Ensure calendar status, goals dashboard, and shared events avoid duplicate/N+1 DB round trips."""
    from api.routes import calendar_routes

    db_path = tmp_path / "vault_opt.db"
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(db_path))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AURA_GOAL_DB", str(tmp_path / "goals.db"))
    monkeypatch.setenv("AURA_PREF_DB", str(tmp_path / "prefs.db"))
    monkeypatch.setenv("INTERNAL_JWT_SECRET", "test-audit-secret-key-min-32-chars!!")
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.delenv("AUTH_DB_URL", raising=False)

    # 1. calendar_status uses single-query get_status_summary when unpatched
    summary_calls = {"n": 0}
    orig_summary = token_vault.get_status_summary

    def counted_summary(erp_id: str):
        summary_calls["n"] += 1
        return orig_summary(erp_id)

    monkeypatch.setattr(calendar_routes, "get_status_summary", counted_summary)
    token_vault.store_tokens("STU_FAST", "acc", "ref", "2030-01-01T00:00:00+00:00", token_vault.SCOPE_EVENTS)
    client = TestClient(create_app())
    resp = client.get("/calendar/status", headers=_auth_headers("test-audit-secret-key-min-32-chars!!", erp_id="STU_FAST"))
    assert resp.status_code == 200
    assert resp.json()["linked"] is True
    assert resp.json()["can_write_calendar"] is True
    assert summary_calls["n"] == 1

    # 2. get_goals_dashboard_for_user uses batched list_revisions_for_user & skips expire_overdue when none overdue
    goal = goal_store.create_goal(
        "STU_FAST",
        {
            "title": "Midsem prep",
            "goal_type": "study_target",
            "target_minutes": 120,
            "deadline_at": (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=5)).isoformat(),
        },
    )
    goal_store.save_goal_revision(goal.goal_id, "STU_FAST", trigger_type="goal_created", status="WAITING_FOR_CONFIRMATION")
    assert goal.goal_id in goal_store.list_revisions_for_user("STU_FAST")

    expire_calls = {"n": 0}
    monkeypatch.setattr(goal_store, "expire_overdue_goals", lambda *_a, **_kw: expire_calls.__setitem__("n", expire_calls["n"] + 1) or 0)
    monkeypatch.setattr(goal_store, "list_goal_revisions", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("N+1 revision query used")))
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"timetable": [], "cohort": {"dept": "ICT"}})
    monkeypatch.setattr(service, "list_my_changes", lambda _id: [])
    planner_orchestrator.invalidate_goals_optimization_cache("STU_FAST")
    dash = planner_orchestrator.get_goals_dashboard_for_user("STU_FAST")
    assert len(dash["goals"]) == 1 and len(dash["action_history"]) == 1
    assert expire_calls["n"] == 0

    # 3. shared_events_service calls get_effective_timetable at most once per list_shared_events call
    tt_calls = {"n": 0}

    def counted_tt(_id):
        tt_calls["n"] += 1
        return {"timetable": [], "cohort": {"year": 2, "sem": 4, "sec": "A"}}

    monkeypatch.setattr(service, "get_effective_timetable", counted_tt)
    monkeypatch.setattr(service, "_resolve_dept", lambda _id: "ICT")
    booking_store.create_shared_event_record(
        SharedEventRecord(
            event_id="evt_fast_1",
            organizer_erp_id="FAC_EV",
            organizer_name="Faculty",
            organizer_role="faculty",
            title="Department Talk",
            visibility_scope="university",
            event_type="seminar",
            start_at="2026-12-20T10:00:00+05:30",
            end_at="2026-12-20T11:00:00+05:30",
            timezone="Asia/Kolkata",
        )
    )
    evs = shared_events_service.list_shared_events({"erp_id": "STU_FAST", "role": "student"})
    assert len(evs) == 1
    assert tt_calls["n"] == 1

    # 4. directory_service.search_directory preloads student timetable once (not per faculty)
    tt_calls["n"] = 0
    monkeypatch.setattr(directory_service, "_query_identity_map", lambda *_a, **_kw: [
        {"erp_id": "FAC_ST", "role": "faculty", "dept": "ICT", "full_name": "Prof. ST", "faculty_initials": "ST"},
        {"erp_id": "FAC_MC", "role": "faculty", "dept": "ICT", "full_name": "Prof. MC", "faculty_initials": "MC"},
    ])
    facs = directory_service.search_directory({"erp_id": "STU_FAST", "role": "student"}, role="faculty", limit=10)
    assert len(facs) >= 2
    assert tt_calls["n"] == 1
