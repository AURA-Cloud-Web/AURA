"""Phase 4 Wave 2 tests: FastAPI REST endpoints, RBAC, IDOR, OAuth scope opt-in, push & unified SSE."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from unittest.mock import Mock

import jwt
import pytest
import requests
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import ALGORITHM, INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER
from pipeline.google_calendar import token_vault
from pipeline.timetable import (
    availability_service,
    booking_service,
    booking_store,
    directory_service,
    notification_coordinator,
    plan_builder,
    service,
    shared_events_service,
    task_store,
)
from pipeline.timetable.booking_schemas import DirectoryParticipant
from pipeline.timetable.planning_schemas import ActionPlan, ActionType, CalendarIntentType, PlanStatus, PlannedAction

_TODAY = date.today()
FUTURE_WED = _TODAY + timedelta(days=((2 - _TODAY.weekday()) % 7 + 7))


def _headers(secret: str, *, erp_id: str, role: str, dept: str = "ICT", email: str | None = None) -> dict[str, str]:
    now = datetime.now(timezone.utc)
    tok = jwt.encode(
        {
            "erpId": erp_id,
            "role": role,
            "department": dept,
            "email": email or f"{erp_id.lower()}@dau.ac.in",
            "fullName": f"User {erp_id}",
            "iss": INTERNAL_JWT_ISSUER,
            "aud": INTERNAL_JWT_AUDIENCE,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=15)).timestamp()),
        },
        secret,
        algorithm=ALGORITHM,
    )
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture()
def api_client(monkeypatch, tmp_path):
    secret = "test-phase4-jwt-secret-key-at-least-32-bytes"
    vault_db = tmp_path / "phase4_api.db"
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("INTERNAL_JWT_SECRET", secret)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(vault_db))
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "cid-test")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "csec-test")
    monkeypatch.setenv("GOOGLE_CALENDAR_REDIRECT_URI", "http://localhost:8000/calendar/callback")
    monkeypatch.setenv("FRONTEND_ORIGIN", "http://localhost:3000")

    fac1 = DirectoryParticipant(
        erp_id="FAC101", role="faculty", display_name="Prof. Mehta", email="fac101@dau.ac.in", department="ICT", faculty_initials="RM", courses_taught=["IT301"]
    )
    stu1 = DirectoryParticipant(
        erp_id="STU101", role="student", display_name="Student One", email="stu101@dau.ac.in", department="ICT"
    )
    stu2 = DirectoryParticipant(
        erp_id="STU202", role="student", display_name="Student Two", email="stu202@dau.ac.in", department="ICT"
    )
    admin1 = DirectoryParticipant(
        erp_id="ADM1", role="admin", display_name="Admin User", email="adm1@dau.ac.in", department="ADMIN"
    )
    people = [fac1, stu1, stu2, admin1]
    by_id = {p.erp_id: p for p in people}

    monkeypatch.setattr(
        directory_service,
        "search_directory",
        lambda _id, q="", role="all", limit=15: [
            p for p in people
            if (role == "all" or p.role == role)
            and (not q or q.lower() in p.display_name.lower() or q.lower() in p.erp_id.lower())
        ][:limit],
    )
    monkeypatch.setattr(directory_service, "resolve_participant", lambda q, **_kw: by_id.get(str(q), stu1) if str(q) in by_id else (_ for _ in ()).throw(directory_service.ParticipantNotFoundError(f"Not found: {q}")))
    monkeypatch.setattr(directory_service, "resolve_participants", lambda _req, qs: [by_id[q] for q in qs if q in by_id])
    monkeypatch.setattr(directory_service, "resolve_faculty", lambda q, **_kw: by_id[str(q)] if str(q) in by_id else fac1)
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"timetable": [], "cohort": {}})
    monkeypatch.setattr(service, "get_faculty_timetable", lambda _id: {"timetable": [], "cohort": {}})

    app = create_app()
    client = TestClient(app)
    return client, secret


# ── §9H & §9J: OAuth Opt-In Scope, Push Subscription & Slots Relationship Fix ──


def test_oauth_faculty_scope_opt_in_and_slots_relationship_access(api_client, monkeypatch):
    client, secret = api_client
    fac_hdrs = _headers(secret, erp_id="FAC101", role="faculty")
    stu_hdrs = _headers(secret, erp_id="STU101", role="student")
    guest_hdrs = _headers(secret, erp_id="GUEST1", role="guest")

    # Guest rejected on /calendar/connect and /calendar/availability/faculty/*
    assert client.get("/calendar/connect", headers=guest_hdrs).status_code == 403
    assert client.get(f"/calendar/availability/faculty/FAC101?date={FUTURE_WED.isoformat()}", headers=guest_hdrs).status_code == 403

    # Faculty default /connect -> readonly; opt-in ?scope=events -> write scope persisted via signed JWT state
    c_ro = client.get("/calendar/connect", headers=fac_hdrs)
    assert c_ro.status_code == 200
    assert "calendar.readonly" in c_ro.json()["url"]

    c_rw = client.get("/calendar/connect?scope=events", headers=fac_hdrs)
    assert c_rw.status_code == 200
    url_rw = c_rw.json()["url"]
    assert "calendar.events" in url_rw

    import urllib.parse
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(url_rw).query)
    state_tok = qs["state"][0]

    resp_tok = Mock(spec=requests.Response)
    resp_tok.ok = True
    resp_tok.status_code = 200
    resp_tok.json = Mock(return_value={"access_token": "acc", "refresh_token": "ref", "expires_in": 3600})
    resp_cal = Mock(spec=requests.Response)
    resp_cal.ok = True
    resp_cal.status_code = 200
    resp_cal.json = Mock(return_value={"timeZone": "Asia/Kolkata"})
    monkeypatch.setattr(requests, "post", Mock(return_value=resp_tok))
    monkeypatch.setattr(requests, "get", Mock(return_value=resp_cal))

    cb = client.get(f"/calendar/callback?code=authcode&state={state_tok}", follow_redirects=False)
    assert cb.status_code in (302, 307)
    assert token_vault.has_write_scope("FAC101") is True

    # Faculty /calendar/status exposes scope & can_write_calendar while keeping can_sync_timetable student-only
    fac_st = client.get("/calendar/status", headers=fac_hdrs).json()
    assert fac_st["linked"] is True and fac_st["can_write_calendar"] is True
    assert "calendar.events" in (fac_st["scope"] or "")
    assert "can_sync_timetable" not in fac_st

    # Student without relationship rejected 403; once published office hours or relationship granted -> 200 (works without ERP_DB_HOST)
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda _id, _f: (False, "No relationship"))
    assert client.get(f"/calendar/availability/faculty/FAC101?date={FUTURE_WED.isoformat()}", headers=stu_hdrs).status_code == 403

    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda _id, _f: (True, "published_office_hours"))
    slots_ok = client.get(f"/calendar/availability/faculty/FAC101?date={FUTURE_WED.isoformat()}", headers=stu_hdrs)
    assert slots_ok.status_code == 200
    assert "slots" in slots_ok.json()


def test_push_subscribe_allows_faculty_and_blocks_guest(api_client, monkeypatch):
    client, secret = api_client
    fac_hdrs = _headers(secret, erp_id="FAC101", role="faculty")
    guest_hdrs = _headers(secret, erp_id="G1", role="guest")

    import db.connection as db_conn
    monkeypatch.setattr(db_conn, "query", Mock(return_value=[]))
    monkeypatch.setattr(db_conn, "execute", Mock())

    payload = {
        "endpoint": "https://fcm.googleapis.com/fcm/send/test-sub-1",
        "keys": {"p256dh": "key1", "auth": "auth1"},
    }
    assert client.post("/push/subscribe", json=payload, headers=guest_hdrs).status_code == 403
    res = client.post("/push/subscribe", json=payload, headers=fac_hdrs)
    assert res.status_code == 200 and res.json()["status"] == "subscribed"


# ── §9A-J: Directory, Rules, Policies, Common Slots, Bookings, Shared Events & SSE ──


def test_phase4_availability_rules_policies_directory_and_common_slots_api(api_client, monkeypatch):
    client, secret = api_client
    fac_hdrs = _headers(secret, erp_id="FAC101", role="faculty")
    fac2_hdrs = _headers(secret, erp_id="FAC202", role="faculty")
    stu_hdrs = _headers(secret, erp_id="STU101", role="student")
    adm_hdrs = _headers(secret, erp_id="ADM1", role="admin")

    # Directory search
    d_res = client.get("/calendar/directory/search?q=Mehta&role=faculty", headers=stu_hdrs)
    assert d_res.status_code == 200
    assert d_res.json()["results"][0]["erp_id"] == "FAC101"

    # Students blocked from writing faculty rules / policies
    assert client.put("/calendar/availability/rules", json={"rules": []}, headers=stu_hdrs).status_code == 403
    assert client.put("/calendar/policies", json={"buffer_minutes": 10}, headers=stu_hdrs).status_code == 403

    # Faculty replaces rules (preserving meeting_link & unavailable alias) and deletes one
    rules_res = client.put(
        "/calendar/availability/rules",
        json={
            "rules": [
                {
                    "rule_type": "recurring_office_hours",
                    "day": "Wednesday",
                    "start_time": "14:00",
                    "end_time": "16:00",
                    "slot_duration_minutes": 30,
                    "location": "FB-204",
                    "meeting_link": "https://meet.google.com/abc-defg-hij",
                    "label": "Office Hours",
                    "auto_confirm_office_hours": True,
                },
                {
                    "rule_type": "unavailable",
                    "day_of_week": 4,
                    "start_time": "12:00",
                    "end_time": "13:00",
                    "label": "Lunch",
                },
            ]
        },
        headers=fac_hdrs,
    )
    assert rules_res.status_code == 200
    saved_rules = rules_res.json()["rules"]
    assert len(saved_rules) == 2
    assert saved_rules[0]["meeting_link"] == "https://meet.google.com/abc-defg-hij"
    assert saved_rules[1]["rule_type"] == "unavailable"

    rid = saved_rules[1]["rule_id"]
    # Another faculty member cannot delete FAC101's rule (IDOR -> 403)
    assert client.delete(f"/calendar/availability/rules/{rid}", headers=fac2_hdrs).status_code == 403
    assert client.delete(f"/calendar/availability/rules/{rid}", headers=fac_hdrs).status_code == 200
    assert client.delete("/calendar/availability/rules/nonexistent", headers=fac_hdrs).status_code == 404

    # Policy updates (faculty scoped + admin scoped)
    p_fac = client.put(
        "/calendar/policies",
        json={"buffer_minutes": 10, "working_hours_start": "09:00", "working_hours_end": "18:00"},
        headers=fac_hdrs,
    )
    assert p_fac.status_code == 200 and p_fac.json()["scope_type"] == "faculty" and p_fac.json()["buffer_minutes"] == 10
    p_adm = client.put(
        "/calendar/policies",
        json={"scope": "university", "cancellation_deadline_minutes": 60},
        headers=adm_hdrs,
    )
    assert p_adm.status_code == 200 and p_adm.json()["cancellation_deadline_minutes"] == 60
    assert client.get("/calendar/policies", headers=fac_hdrs).status_code == 200

    # Faculty availability + common slots endpoints
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda _i, _f: (True, "published_office_hours"))
    avail_res = client.get(
        f"/calendar/availability/faculty/FAC101?start_date={FUTURE_WED.isoformat()}",
        headers=stu_hdrs,
    )
    assert avail_res.status_code == 200
    assert len(avail_res.json()["slots"]) >= 1

    common_res = client.post(
        "/calendar/availability/common-slots",
        json={
            "participant_erp_ids": ["STU101", "FAC101"],
            "date": FUTURE_WED.isoformat(),
            "duration_minutes": 30,
            "preferred_period": "afternoon",
            "limit": 5,
        },
        headers=stu_hdrs,
    )
    assert common_res.status_code == 200
    cands = common_res.json()["candidates"]
    assert len(cands) >= 1
    assert all(12 <= int(c["start_time"][:2]) < 17 for c in cands)


def test_phase4_bookings_shared_events_notifications_and_sse_api(api_client, monkeypatch):
    client, secret = api_client
    fac_hdrs = _headers(secret, erp_id="FAC101", role="faculty")
    stu_hdrs = _headers(secret, erp_id="STU101", role="student")
    other_hdrs = _headers(secret, erp_id="STU202", role="student")
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda _i, _f: (True, "erp_shared_course"))

    # Create booking proposal (non-office hours -> pending_confirmation)
    booking_store.replace_faculty_rules(
        "FAC101",
        [{"rule_kind": "recurring_office_hours", "day_of_week": 2, "start_time": "14:00", "end_time": "17:00", "auto_confirm_office_hours": False, "is_active": True}],
    )
    b_create = client.post(
        "/calendar/bookings",
        json={
            "booking_type": "faculty_appointment",
            "title": "Thesis Sync",
            "host_erp_id": "FAC101",
            "start_at": f"{FUTURE_WED.isoformat()}T14:00:00+05:30",
            "duration_minutes": 30,
            "create_meet_link": False,
        },
        headers=stu_hdrs,
    )
    assert b_create.status_code == 201
    bid = b_create.json()["booking_id"]
    rev = b_create.json()["revision"]

    # Unrelated user blocked with 403 (IDOR check)
    assert client.get(f"/calendar/bookings/{bid}", headers=other_hdrs).status_code == 403
    assert client.post(f"/calendar/bookings/{bid}/cancel", json={}, headers=other_hdrs).status_code == 403

    # Faculty confirms booking; then double-confirm or conflict rejected 409
    b_conf = client.post(
        f"/calendar/bookings/{bid}/confirm",
        json={"revision": rev, "create_meet_link": False},
        headers=fac_hdrs,
    )
    assert b_conf.status_code == 200 and b_conf.json()["status"] == "confirmed"
    rev2 = b_conf.json()["revision"]

    # Overlapping double-booking conflict rejected with 409
    b_dup = client.post(
        "/calendar/bookings",
        json={
            "booking_type": "faculty_appointment",
            "title": "Overlap Attempt",
            "host_erp_id": "FAC101",
            "start_at": f"{FUTURE_WED.isoformat()}T14:00:00+05:30",
            "duration_minutes": 30,
            "create_meet_link": False,
        },
        headers=other_hdrs,
    )
    assert b_dup.status_code == 409

    # Reschedule via /reschedule and audit log lookup
    b_resch = client.post(
        f"/calendar/bookings/{bid}/reschedule",
        json={
            "revision": rev2,
            "start_at": f"{FUTURE_WED.isoformat()}T15:30:00+05:30",
            "duration_minutes": 30,
            "reason": "Updated slot",
        },
        headers=stu_hdrs,
    )
    assert b_resch.status_code == 200 and b_resch.json()["status"] in ("rescheduled", "confirmed")

    # List & audit
    b_list = client.get("/calendar/bookings?booking_type=faculty_appointment", headers=stu_hdrs)
    assert b_list.status_code == 200 and any(b["booking_id"] == bid for b in b_list.json()["bookings"])
    audit = client.get(f"/calendar/bookings/{bid}/audit", headers=stu_hdrs)
    assert audit.status_code == 200
    assert len(audit.json()["audit_log"]) >= 3
    assert audit.json()["audit_log"][0]["audit_id"]

    # Notifications generated for faculty/student -> list & mark read (emits both event_id & shared_event_id)
    notifs = client.get("/calendar/notifications", headers=fac_hdrs)
    assert notifs.status_code == 200 and len(notifs.json()["notifications"]) >= 1
    assert "event_id" in notifs.json()["notifications"][0] and "shared_event_id" in notifs.json()["notifications"][0]
    nid = notifs.json()["notifications"][0]["notification_id"]
    assert client.post(f"/calendar/notifications/{nid}/read", headers=fac_hdrs).status_code == 200
    assert client.post("/calendar/notifications/missing-id/read", headers=fac_hdrs).status_code == 404

    # Cancel booking
    assert client.post(f"/calendar/bookings/{bid}/cancel", json={"reason": "Done"}, headers=stu_hdrs).status_code == 200

    # Shared events lifecycle (student create -> 403; faculty create -> 201; student RSVP -> 200)
    assert client.post(
        "/calendar/shared-events",
        json={"title": "Blocked", "start_at": f"{FUTURE_WED.isoformat()}T10:00:00+05:30", "end_at": f"{FUTURE_WED.isoformat()}T11:00:00+05:30"},
        headers=stu_hdrs,
    ).status_code == 403

    se_res = client.post(
        "/calendar/shared-events",
        json={
            "title": "Systems Colloquium",
            "category": "academic",
            "visibility": "university",
            "start_at": f"{FUTURE_WED.isoformat()}T11:00:00+05:30",
            "end_at": f"{FUTURE_WED.isoformat()}T12:00:00+05:30",
        },
        headers=fac_hdrs,
    )
    assert se_res.status_code == 201
    se_id = se_res.json()["event_id"]
    assert se_res.json()["category"] == "academic" and se_res.json()["status"] == "scheduled"

    se_rsvp = client.post(
        f"/calendar/shared-events/{se_id}/rsvp",
        json={"status": "going", "sync_to_calendar": False},
        headers=stu_hdrs,
    )
    assert se_rsvp.status_code == 200 and se_rsvp.json()["my_rsvp"] == "going"

    se_list = client.get("/calendar/shared-events", headers=stu_hdrs)
    assert se_list.status_code == 200 and any(e["event_id"] == se_id for e in se_list.json()["events"])
    assert client.delete(f"/calendar/shared-events/{se_id}", headers=fac_hdrs).json()["status"] == "cancelled"

    # Unified Phase 4 SSE /calendar/events stream (?once=true emits snapshot cleanly)
    sse = client.get("/calendar/events?once=true", headers=stu_hdrs)
    assert sse.status_code == 200
    assert "event: calendar_snapshot" in sse.text

    # Task confirm endpoint rejects mismatched planHash (409) & allows faculty ONLY on Phase 4 tasks
    act = PlannedAction(
        action_id="a1",
        action_type=ActionType.PROPOSE_APPOINTMENT,
        tool_name="propose_appointment",
        description="Confirm test",
        input_params={
            "title": "Test",
            "start_at": f"{FUTURE_WED.isoformat()}T14:00:00+05:30",
            "end_at": f"{FUTURE_WED.isoformat()}T14:30:00+05:30",
            "host_erp_id": "FAC101",
            "create_meet_link": False,
        },
        expected_result="ok",
        changes_external_state=True,
        requires_confirmation=True,
        verification_method="booking_record_check",
    )
    p4_plan = plan_builder._finalize_plan(
        ActionPlan(
            task_id="t_api_p4",
            erp_id="FAC101",
            user_role="faculty",
            intent=CalendarIntentType.BOOK_APPOINTMENT,
            objective="Test",
            date_range_start=f"{FUTURE_WED.isoformat()}T14:00:00+05:30",
            date_range_end=f"{FUTURE_WED.isoformat()}T14:30:00+05:30",
            planned_actions=[act],
            confirmation_required=True,
            status=PlanStatus.WAITING_FOR_CONFIRMATION,
        )
    )
    task_store.create_task(p4_plan, thread_id="t-api-p4")
    bad_h = client.post(
        "/calendar/tasks/t_api_p4/confirm",
        json={"planRevision": 1, "planHash": "wrong"},
        headers=fac_hdrs,
    )
    assert bad_h.status_code == 409
    good_h = client.post(
        "/calendar/tasks/t_api_p4/confirm",
        json={"planRevision": 1, "planHash": p4_plan.plan_hash},
        headers=fac_hdrs,
    )
    assert good_h.status_code == 200


def test_phase4_api_edge_cases_and_sse_streaming_diffs(api_client, monkeypatch):
    """Exercise remaining API branches: single rule upsert, PATCH booking, PATCH shared event, mark-all-read & live SSE diff."""
    client, secret = api_client
    fac_hdrs = _headers(secret, erp_id="FAC101", role="faculty")
    stu_hdrs = _headers(secret, erp_id="STU101", role="student")
    adm_hdrs = _headers(secret, erp_id="ADM1", role="admin")
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda _i, _f: (True, "ok"))

    # Single-object upsert on PUT /availability/rules
    single_r = client.put(
        "/calendar/availability/rules",
        json={
            "rule_type": "one_time_available",
            "date": FUTURE_WED.isoformat(),
            "start_time": "10:00",
            "end_time": "11:00",
            "label": "Extra OH",
        },
        headers=fac_hdrs,
    )
    assert single_r.status_code == 200 and single_r.json()["rule"]["date"] == FUTURE_WED.isoformat()

    # Admin department-scoped policy update
    p_dept = client.put(
        "/calendar/policies",
        json={"scope": "department", "department": "ICT", "min_notice_minutes": 30},
        headers=adm_hdrs,
    )
    assert p_dept.status_code == 200 and p_dept.json()["scope_type"] == "department"

    # Bookings PATCH lifecycle (reschedule + confirm + cancel + 422 invalid body + audit error)
    b_res = client.post(
        "/calendar/bookings",
        json={
            "booking_type": "faculty_appointment",
            "title": "PATCH Flow",
            "host_erp_id": "FAC101",
            "start_at": f"{FUTURE_WED.isoformat()}T10:00:00+05:30",
            "duration_minutes": 30,
            "create_meet_link": False,
        },
        headers=stu_hdrs,
    )
    assert b_res.status_code == 201
    bid = b_res.json()["booking_id"]
    assert client.get(f"/calendar/bookings/{bid}", headers=stu_hdrs).status_code == 200
    assert client.patch(f"/calendar/bookings/{bid}", json={"status": "confirmed"}, headers=fac_hdrs).status_code == 200
    assert client.patch(
        f"/calendar/bookings/{bid}",
        json={"start_at": f"{FUTURE_WED.isoformat()}T10:30:00+05:30", "duration_minutes": 30},
        headers=stu_hdrs,
    ).status_code == 200
    p_patch1 = client.patch(
        f"/calendar/bookings/{bid}",
        json={"title": "Updated PATCH Title", "location": "Room 302", "add_participants": ["STU202"]},
        headers=stu_hdrs,
    )
    assert p_patch1.status_code == 200 and p_patch1.json()["title"] == "Updated PATCH Title"
    assert any(p["erp_id"] == "STU202" for p in p_patch1.json()["participants"])
    p_patch2 = client.patch(
        f"/calendar/bookings/{bid}",
        json={"remove_participants": ["STU202"]},
        headers=stu_hdrs,
    )
    assert p_patch2.status_code == 200 and not any(p["erp_id"] == "STU202" for p in p_patch2.json()["participants"])
    p_patch3 = client.patch(
        f"/calendar/bookings/{bid}",
        json={"add_participant_erp_ids": ["STU202"]},
        headers=stu_hdrs,
    )
    assert p_patch3.status_code == 200 and any(p["erp_id"] == "STU202" for p in p_patch3.json()["participants"])
    p_patch4 = client.patch(
        f"/calendar/bookings/{bid}",
        json={"remove_participant_erp_ids": ["STU202"]},
        headers=stu_hdrs,
    )
    assert p_patch4.status_code == 200 and not any(p["erp_id"] == "STU202" for p in p_patch4.json()["participants"])
    assert client.patch(f"/calendar/bookings/{bid}", json={"unknown": 1}, headers=stu_hdrs).status_code == 422
    assert client.patch(f"/calendar/bookings/{bid}", json={"status": "cancelled", "reason": "done"}, headers=stu_hdrs).status_code == 200
    assert client.get("/calendar/bookings/nonexistent/audit", headers=stu_hdrs).status_code == 404

    # Shared events PATCH (including lowercase 'scheduled' -> 'ACTIVE' normalization) + GET filters + notifications mark-all-read
    se = client.post(
        "/calendar/shared-events",
        json={
            "title": "Workshop",
            "category": "committee",
            "visibility": "department",
            "department": "ICT",
            "start_at": f"{FUTURE_WED.isoformat()}T12:00:00+05:30",
            "end_at": f"{FUTURE_WED.isoformat()}T13:00:00+05:30",
        },
        headers=fac_hdrs,
    ).json()
    se_patch = client.patch(
        f"/calendar/shared-events/{se['event_id']}",
        json={"title": "Updated Workshop", "category": "workshop", "status": "scheduled"},
        headers=fac_hdrs,
    )
    assert se_patch.status_code == 200 and se_patch.json()["title"] == "Updated Workshop" and se_patch.json()["status"] == "scheduled"
    se_filt = client.get(
        f"/calendar/shared-events?visibility=department&category=workshop&from_date={FUTURE_WED.isoformat()}&to_date={FUTURE_WED.isoformat()}",
        headers=stu_hdrs,
    )
    assert se_filt.status_code == 200 and len(se_filt.json()["events"]) == 1
    assert client.post("/calendar/notifications/all/read", headers=fac_hdrs).status_code == 200

    # Live SSE loop diff detection (using fast sleep override so second tick emits booking_confirmed & terminates cleanly)
    from api.routes import calendar_routes as cr
    ticks = {"n": 0}
    orig_list = booking_store.list_appointments_for_user

    def _mock_list(erp_id, **kw):
        if ticks["n"] == 0:
            return []
        from types import SimpleNamespace
        from pipeline.timetable.booking_schemas import BookingStatus
        return [SimpleNamespace(booking_id="b_sse_1", status=BookingStatus.CONFIRMED, revision=1)]

    async def _fast_sleep(_sec):
        ticks["n"] += 1
        if ticks["n"] >= 2:
            raise cr.asyncio.CancelledError()

    monkeypatch.setattr(booking_store, "list_appointments_for_user", _mock_list)
    monkeypatch.setattr(cr.asyncio, "sleep", _fast_sleep)
    sse_diff = client.get("/calendar/events", headers=stu_hdrs)
    assert sse_diff.status_code == 200
    assert "booking_confirmed" in sse_diff.text
    monkeypatch.setattr(booking_store, "list_appointments_for_user", orig_list)
