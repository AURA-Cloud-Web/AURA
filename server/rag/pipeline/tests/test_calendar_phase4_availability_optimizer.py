"""Phase 4 unit & integration tests: migration 025, FreeBusy, directory, and availability optimizer."""

from __future__ import annotations

import datetime
from pathlib import Path
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
import requests
from cryptography.fernet import Fernet

from pipeline.google_calendar import client as gcal_client
from pipeline.google_calendar import reader, token_vault
from pipeline.timetable import availability_service, booking_store, context_retriever, directory_service, service
from pipeline.timetable.booking_schemas import (
    AvailabilityRuleUpdate,
    BookingParticipantInput,
    BookingPolicy,
    BookingPolicyUpdate,
    BookingStatus,
    BookingType,
    DirectoryParticipant,
    FacultyAvailabilityRule,
    SharedEventRecord,
    UnifiedNotificationRecord,
)
from pipeline.timetable.goal_schemas import SchedulingPreferences

_IST = ZoneInfo("Asia/Kolkata")
_MIGRATION_025 = Path(__file__).resolve().parents[3] / "db" / "migrations" / "025_calendar_phase4_coordination.sql"


def _resp(status_code: int, payload=None, *, text: str = "") -> Mock:
    resp = Mock(spec=requests.Response)
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.headers = {}
    resp.text = text
    resp.json = Mock(return_value={} if payload is None else payload)
    if status_code >= 400:
        err = requests.HTTPError(f"HTTP {status_code}", response=resp)
        resp.raise_for_status = Mock(side_effect=err)
    else:
        resp.raise_for_status = Mock()
    return resp


@pytest.fixture
def isolated_env(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.delenv("ERP_DB_HOST", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "cid-test")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "csec-test")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "p4_avail.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2030-12-31")
    booking_store._INITIALIZED_DBS.clear()
    yield tmp_path
    booking_store._INITIALIZED_DBS.clear()


def _link(erp_id: str, *, scope: str = token_vault.SCOPE_READONLY, expired: bool = False) -> None:
    delta = datetime.timedelta(minutes=-5) if expired else datetime.timedelta(hours=2)
    expiry = (datetime.datetime.now(datetime.timezone.utc) + delta).isoformat()
    token_vault.store_tokens(
        erp_id=erp_id,
        access_token="access-tok",
        refresh_token="" if expired else "refresh-tok",
        token_expiry=expiry,
        scope=scope,
    )


def test_migration_025_contains_safe_btree_gist_and_grants():
    sql = _MIGRATION_025.read_text(encoding="utf-8")
    assert "CREATE EXTENSION IF NOT EXISTS btree_gist;" in sql
    assert "WHEN insufficient_privilege OR undefined_file THEN" in sql
    for table in (
        "gcal_booking_policies",
        "gcal_faculty_availability_rules",
        "gcal_appointments",
        "gcal_appointment_participants",
        "gcal_shared_events",
        "gcal_shared_event_rsvps",
        "gcal_appointment_audit_log",
        "gcal_notifications",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql
    assert "EXCLUDE USING gist" in sql
    assert "PENDING_CONFIRMATION', 'CONFIRMING', 'CONFIRMED', 'RESCHEDULED'" in sql
    assert "GRANT SELECT, INSERT ON gcal_appointment_audit_log TO aura_app" in sql
    assert "REVOKE UPDATE, DELETE ON gcal_appointment_audit_log FROM aura_app" in sql


def test_booking_schemas_validation_boundaries():
    rule = FacultyAvailabilityRule(
        rule_id="r1",
        faculty_erp_id="FAC_001",
        rule_kind="recurring_office_hours",
        day_of_week=1,
        start_time="14:00",
        end_time="16:00",
        timezone="Asia/Kolkata",
    )
    assert rule.auto_confirm_office_hours is False

    with pytest.raises(ValueError):
        FacultyAvailabilityRule(
            rule_id="r2",
            faculty_erp_id="FAC_001",
            rule_kind="recurring_office_hours",
            day_of_week=None,
            start_time="14:00",
            end_time="16:00",
        )
    with pytest.raises(ValueError):
        FacultyAvailabilityRule(
            rule_id="r3",
            faculty_erp_id="FAC_001",
            rule_kind="one_time_available",
            specific_date=None,
            start_time="10:00",
            end_time="11:00",
        )
    with pytest.raises(ValueError):
        AvailabilityRuleUpdate(
            rule_kind="unavailable_block",
            start_time="15:00",
            end_time="14:00",
        )
    with pytest.raises(ValueError):
        BookingPolicy(min_duration_minutes=90, max_duration_minutes=60)
    with pytest.raises(ValueError):
        BookingPolicyUpdate(work_start_hhmm="99:00")
    with pytest.raises(ValueError):
        BookingParticipantInput(participant_erp_id="   ")
    with pytest.raises(ValueError):
        SharedEventRecord(
            event_id="e1",
            title="Bad window",
            organizer_erp_id="FAC_1",
            start_at="2030-05-01T12:00:00+05:30",
            end_at="2030-05-01T11:00:00+05:30",
        )
    ntf = UnifiedNotificationRecord(
        notification_id="n1",
        erp_id="220000101",
        kind="booking_confirmed",
        title="Confirmed",
        body="Confirmed at 10:00",
        idempotency_key="k1",
    )
    assert ntf.delivery_status == "PENDING"


def test_freebusy_client_and_reader_opaque_normalization(isolated_env, monkeypatch):
    _link("FAC_01")
    captured_posts = []

    def fake_post(url, headers=None, json=None, timeout=10):
        captured_posts.append((url, json))
        return _resp(
            200,
            {
                "calendars": {
                    "primary": {
                        "busy": [
                            {"start": "2030-05-06T09:00:00+05:30", "end": "2030-05-06T10:00:00+05:30"}
                        ]
                    }
                }
            },
        )

    monkeypatch.setattr(gcal_client.requests, "post", fake_post)
    monkeypatch.setattr(reader.requests, "post", fake_post)

    start_dt = datetime.datetime(2030, 5, 6, 8, 0, tzinfo=_IST)
    end_dt = datetime.datetime(2030, 5, 6, 18, 0, tzinfo=_IST)
    fb = reader.list_free_busy_normalized("FAC_01", start_dt, end_dt)

    assert len(captured_posts) == 1
    assert captured_posts[0][0] == gcal_client.GOOGLE_FREEBUSY_URL
    assert fb["status"] == "ok"
    assert fb["completeness"] == "complete"
    assert len(fb["busy"]) == 1
    assert set(fb["busy"][0].keys()) == {"start", "end", "availability_state"}
    assert fb["busy"][0]["availability_state"] == "busy"


def test_freebusy_fallback_and_unlinked_error_states(isolated_env, monkeypatch):
    # Unlinked account never reports complete
    start_dt = datetime.datetime(2030, 5, 6, 8, 0, tzinfo=_IST)
    end_dt = datetime.datetime(2030, 5, 6, 18, 0, tzinfo=_IST)
    unlinked = reader.list_free_busy_normalized("UNLINKED_1", start_dt, end_dt)
    assert unlinked["status"] == "not_connected"
    assert unlinked["completeness"] == "calendar_unlinked"
    assert unlinked["busy"] == []

    # Vault error fails safe (link first with valid key, then corrupt key like broken rotation)
    _link("FAC_BAD")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", "not-valid-key")
    vault_bad = reader.list_free_busy_normalized("FAC_BAD", start_dt, end_dt)
    assert vault_bad["status"] == "vault_error"
    assert vault_bad["completeness"] == "calendar_unlinked"

    # Restore valid key and simulate freeBusy 403 -> list_events_in_range fallback
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    _link("FAC_FALLBACK")

    def fail_fb_post(*args, **kwargs):
        return _resp(403, {"error": {"message": "Forbidden"}})

    monkeypatch.setattr(gcal_client.requests, "post", fail_fb_post)
    monkeypatch.setattr(
        reader,
        "list_events_in_range",
        lambda *_a, **_kw: {
            "status": "ok",
            "completeness": "complete",
            "events": [
                {
                    "id": "secret-id-1",
                    "summary": "Confidential Thesis Defense",
                    "description": "Private details",
                    "location": "Room 999",
                    "start": "2030-05-06T10:00:00+05:30",
                    "end": "2030-05-06T11:00:00+05:30",
                    "transparency": "opaque",
                    "status": "confirmed",
                },
                {
                    "id": "free-reminder",
                    "summary": "Optional reminder",
                    "start": "2030-05-06T11:00:00+05:30",
                    "end": "2030-05-06T12:00:00+05:30",
                    "transparency": "transparent",
                    "status": "confirmed",
                },
                {
                    "id": "tentative-1",
                    "summary": "Secret Tentative Hold",
                    "start": "2030-05-06T13:00:00+05:30",
                    "end": "2030-05-06T14:00:00+05:30",
                    "status": "tentative",
                },
            ],
            "warnings": [],
        },
    )

    fb_fallback = reader.list_free_busy_normalized("FAC_FALLBACK", start_dt, end_dt)
    assert fb_fallback["status"] == "ok"
    assert fb_fallback["completeness"] == "complete"
    assert len(fb_fallback["busy"]) == 2
    assert fb_fallback["busy"][0]["availability_state"] == "busy"
    assert fb_fallback["busy"][1]["availability_state"] == "tentative"
    serialized = str(fb_fallback)
    assert "Confidential Thesis Defense" not in serialized
    assert "Secret Tentative Hold" not in serialized
    assert "Room 999" not in serialized


def test_directory_resolution_ambiguity_and_access_control(isolated_env, monkeypatch):
    # Guests denied everywhere
    with pytest.raises(directory_service.DirectoryError) as exc:
        directory_service.resolve_faculty("SP", requester_identity={"erp_id": "GUEST_1", "role": "guest"})
    assert exc.value.status_code == 403

    with pytest.raises(directory_service.ParticipantNotFoundError):
        directory_service.resolve_faculty("NONEXISTENT_XYZ_999", requester_identity={"erp_id": "220000101", "role": "student"})

    # Ambiguous first/surname query in static catalog must NOT guess silently
    all_fac = directory_service.search_directory(
        {"erp_id": "FAC_DIR", "role": "faculty"},
        query="",
        role="faculty",
        limit=100,
    )
    assert len(all_fac) > 5

    # Find a shared token occurring in >= 2 faculty names so ambiguity is exercised deterministically
    token_hits: dict[str, int] = {}
    for p in all_fac:
        for tok in p.display_name.split():
            low = tok.strip(".").lower()
            if len(low) >= 4:
                token_hits[low] = token_hits.get(low, 0) + 1
    dup_token = next(k for k, v in token_hits.items() if v >= 2)
    with pytest.raises(directory_service.AmbiguousParticipantError) as amb_exc:
        directory_service.resolve_faculty(dup_token, requester_identity={"erp_id": "FAC_DIR", "role": "faculty"})
    assert len(amb_exc.value.candidates) >= 2

    # Specific initials resolution works cleanly
    first_with_initials = next(p for p in all_fac if p.faculty_initials)
    resolved_one = directory_service.resolve_faculty(
        first_with_initials.faculty_initials,
        requester_identity={"erp_id": "FAC_DIR", "role": "faculty"},
    )
    assert resolved_one.erp_id == first_with_initials.erp_id

    # Access check: unrelated student denied when no ERP, no timetable course, and no office hours
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"slots": []})
    ok, msg = directory_service.verify_relationship_or_availability_access(
        {"erp_id": "220000101", "role": "student"},
        "FAC_PRIVATE_999",
    )
    assert ok is False
    assert "enrolled courses" in msg.lower() or "office hours" in msg.lower()

    # Publishing active office hours makes availability visible to students
    booking_store.upsert_faculty_rule(
        "FAC_PRIVATE_999",
        AvailabilityRuleUpdate(
            rule_kind="recurring_office_hours",
            day_of_week=0,
            start_time="14:00",
            end_time="16:00",
        ),
    )
    ok_oh, _ = directory_service.verify_relationship_or_availability_access(
        {"erp_id": "220000101", "role": "student"},
        "FAC_PRIVATE_999",
    )
    assert ok_oh is True

    # Student directory search exposes minimal fields and filters students/faculty
    peers = directory_service.search_directory(
        {"erp_id": "220000101", "role": "student"},
        query=first_with_initials.faculty_initials or "",
        role="all",
        limit=10,
    )
    assert any(p.erp_id == first_with_initials.erp_id for p in peers)


def test_faculty_availability_unlinked_and_configured_rules(isolated_env, monkeypatch):
    # Target Monday 2030-05-06
    target_date = "2030-05-06"
    now = datetime.datetime(2030, 5, 5, 10, 0, tzinfo=_IST)

    monkeypatch.setattr(
        directory_service,
        "resolve_faculty",
        lambda q, **_kw: DirectoryParticipant(
            erp_id="FAC_CS1",
            role="faculty",
            display_name="Dr. Ada Lovelace",
            email="ada@dau.ac.in",
            faculty_initials="AL",
            department="CSE",
        ),
    )
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a, **_kw: (True, "ok"))
    monkeypatch.setattr(
        service,
        "get_faculty_rows",
        lambda _init: [
            {
                "id": 101,
                "day_of_week": 0,
                "start_time": "10:00",
                "end_time": "11:00",
                "course_code": "CS301",
                "course_name": "Algorithms",
                "slot_type": "lecture",
                "program": "BTech",
                "year": 3,
                "sem": 6,
                "sec": "A",
            }
        ],
    )

    # 1. Missing office hours + unlinked Google Calendar -> refuses to invent slots
    res_unlinked = availability_service.get_faculty_availability(
        "FAC_CS1",
        target_date,
        duration_minutes=30,
        requester_identity={"erp_id": "220000101", "role": "student"},
        allow_working_hours_fallback=True,
        now=now,
    )
    assert res_unlinked["office_hours_configured"] is False
    assert res_unlinked["completeness"] == "calendar_unlinked"
    assert res_unlinked["available_slots"] == []
    assert "no_published_office_hours" in res_unlinked["limitations"]

    # 1b. Missing office hours + linked GCal -> fallback working-hour windows explicitly flagged, class blocked
    _link("FAC_CS1", scope=token_vault.SCOPE_READONLY)
    monkeypatch.setattr(
        reader,
        "list_free_busy_normalized",
        lambda *_a, **_kw: {
            "status": "ok",
            "completeness": "complete",
            "busy": [],
            "calendars_checked": ["primary"],
            "warnings": [],
            "error": None,
        },
    )
    res_fallback = availability_service.get_faculty_availability(
        "FAC_CS1",
        target_date,
        duration_minutes=30,
        requester_identity={"erp_id": "220000101", "role": "student"},
        allow_working_hours_fallback=True,
        now=now,
    )
    assert res_fallback["office_hours_configured"] is False
    assert res_fallback["available_slots"]
    assert all(not s["office_hours_aligned"] for s in res_fallback["available_slots"])
    assert not any("10:00" <= s["start_time"] < "11:00" for s in res_fallback["available_slots"])

    res_no_fallback = availability_service.get_faculty_availability(
        "FAC_CS1",
        target_date,
        duration_minutes=30,
        requester_identity={"erp_id": "220000101", "role": "student"},
        allow_working_hours_fallback=False,
        now=now,
    )
    assert res_no_fallback["available_slots"] == []

    # 2. Configure recurring office hours (14:00-17:00) + unavailable block + FreeBusy busy block
    booking_store.replace_faculty_rules(
        "FAC_CS1",
        [
            AvailabilityRuleUpdate(
                rule_kind="recurring_office_hours",
                day_of_week=0,
                start_time="14:00",
                end_time="17:00",
                location="Room F-204",
                meeting_mode="in_person",
                slot_duration_minutes=30,
                buffer_minutes=0,
            ),
            AvailabilityRuleUpdate(
                rule_kind="unavailable_block",
                specific_date=target_date,
                start_time="15:00",
                end_time="16:00",
                note="Department Dean Review",
            ),
        ],
    )
    monkeypatch.setattr(
        reader,
        "list_free_busy_normalized",
        lambda erp_id, *_a, **_kw: {
            "status": "ok",
            "completeness": "complete",
            "busy": [
                {
                    "start": "2030-05-06T14:30:00+05:30",
                    "end": "2030-05-06T15:00:00+05:30",
                    "availability_state": "busy",
                }
            ],
            "calendars_checked": ["primary"],
            "warnings": [],
            "error": None,
        },
    )

    res_configured = availability_service.get_faculty_availability(
        "FAC_CS1",
        target_date,
        duration_minutes=30,
        requester_identity={"erp_id": "220000101", "role": "student"},
        now=now,
    )
    assert res_configured["office_hours_configured"] is True
    assert res_configured["completeness"] == "complete"
    starts = [s["start_time"] for s in res_configured["available_slots"]]
    # 14:30-16:00 is blocked; 10m default buffer trims 14:00-14:30 and 16:00-16:30, leaving 16:15 & 16:30.
    assert "16:15" in starts
    assert "14:30" not in starts
    assert not any("15:00" <= st < "16:00" for st in starts)
    assert all(s["office_hours_aligned"] is True for s in res_configured["available_slots"])
    assert res_configured["available_slots"][0]["location"] == "Room F-204"

    # With 0-minute policy buffer, 14:00-14:30 becomes available cleanly too
    booking_store.upsert_booking_policy(
        scope_type="faculty",
        scope_id="FAC_CS1",
        patch=BookingPolicyUpdate(buffer_minutes=0),
        updated_by_erp_id="FAC_CS1",
    )
    res_zero_buf = availability_service.get_faculty_availability(
        "FAC_CS1",
        target_date,
        duration_minutes=30,
        requester_identity={"erp_id": "220000101", "role": "student"},
        now=now,
    )
    assert "14:00" in [s["start_time"] for s in res_zero_buf["available_slots"]]


def test_group_common_slot_optimizer_ranking_privacy_and_fingerprint(isolated_env, monkeypatch):
    monkeypatch.setenv("AURA_ACADEMIC_HOLIDAYS", "2030-05-07")
    start_dt = datetime.datetime(2030, 5, 6, 9, 0, tzinfo=_IST)
    end_dt = datetime.datetime(2030, 5, 7, 18, 0, tzinfo=_IST)
    now = datetime.datetime(2030, 5, 5, 10, 0, tzinfo=_IST)

    # Required: FAC_1, STU_1. Optional: STU_2
    fac = DirectoryParticipant(erp_id="FAC_1", role="faculty", display_name="Prof One")
    stu1 = DirectoryParticipant(erp_id="STU_1", role="student", display_name="Student One")
    stu2 = DirectoryParticipant(erp_id="STU_2", role="student", display_name="Student Two")

    booking_store.upsert_faculty_rule(
        "FAC_1",
        AvailabilityRuleUpdate(
            rule_kind="recurring_office_hours",
            day_of_week=0,
            start_time="13:00",
            end_time="16:00",
            location="Lab 2",
            slot_duration_minutes=60,
        ),
    )

    monkeypatch.setattr(service, "get_faculty_rows", lambda _init: [])
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"slots": []})

    _link("FAC_1", scope=token_vault.SCOPE_READONLY)
    _link("STU_1", scope=token_vault.SCOPE_EVENTS)
    # STU_2 unlinked -> unknown state check

    def fake_fb(erp_id, s, e, **kwargs):
        if erp_id == "FAC_1":
            return {
                "status": "ok",
                "completeness": "complete",
                "busy": [
                    {"start": "2030-05-06T09:00:00+05:30", "end": "2030-05-06T12:00:00+05:30", "availability_state": "busy"}
                ],
                "warnings": [],
            }
        if erp_id == "STU_1":
            return {
                "status": "ok",
                "completeness": "complete",
                "busy": [
                    {"start": "2030-05-06T15:00:00+05:30", "end": "2030-05-06T17:00:00+05:30", "availability_state": "busy"}
                ],
                "warnings": [],
            }
        return {"status": "not_connected", "completeness": "calendar_unlinked", "busy": [], "warnings": ["Calendar not linked"]}

    monkeypatch.setattr(reader, "list_free_busy_normalized", fake_fb)
    holidays = context_retriever.parse_academic_holidays()
    assert "2030-05-07" in holidays

    av_fac = availability_service.get_participant_availability(fac, start_dt, end_dt, holidays=holidays)
    av_s1 = availability_service.get_participant_availability(stu1, start_dt, end_dt, holidays=holidays)
    av_s2 = availability_service.get_participant_availability(stu2, start_dt, end_dt, holidays=holidays)

    assert av_fac.completeness == "complete"
    assert av_s2.completeness == "calendar_unlinked"

    policy = BookingPolicy(min_notice_minutes=60, buffer_minutes=10, slot_step_minutes=30)
    prefs = SchedulingPreferences(erp_id="FAC_1", morning_evening_bias="afternoon")
    result = availability_service.find_common_meeting_slots(
        [av_fac, av_s1, av_s2],
        start_dt=start_dt,
        end_dt=end_dt,
        duration_minutes=60,
        required_erp_ids=["FAC_1", "STU_1"],
        optional_erp_ids=["STU_2"],
        policy=policy,
        organizer_preferences=prefs,
        holidays=holidays,
        allow_unknown_calendar=True,
        now=now,
    )

    assert result["candidates"]
    top = result["candidates"][0]
    # STU_1 busy 15:00-17:00 (+10m buffer -> 14:50), so 13:30-14:30 / 13:00-14:00 align cleanly!
    assert "13:" in top.start_time
    assert top.office_hours_aligned is True
    assert top.all_required_available is True
    assert top.participant_states["STU_2"] == "unknown"

    # Deterministic fingerprint stability
    fp1 = availability_service.compute_multi_user_context_fingerprint(
        [av_fac, av_s1, av_s2],
        policy=policy,
        duration_minutes=60,
        holidays=holidays,
    )
    fp2 = availability_service.compute_multi_user_context_fingerprint(
        [av_fac, av_s1, av_s2],
        policy=policy,
        duration_minutes=60,
        holidays=holidays,
    )
    assert fp1 == fp2 and len(fp1) == 64

    # When allow_unknown_calendar=False and all 3 are required -> blocks candidates with unknown STU_2
    strict = availability_service.find_common_meeting_slots(
        [av_fac, av_s1, av_s2],
        start_dt=start_dt,
        end_dt=end_dt,
        duration_minutes=60,
        required_erp_ids=["FAC_1", "STU_1", "STU_2"],
        policy=policy,
        holidays=holidays,
        allow_unknown_calendar=False,
        now=now,
    )
    assert strict["candidates"] == []


def test_directory_pg_erp_and_student_branches(isolated_env, monkeypatch):
    import sys
    import types
    import db.connection as db_conn

    # 1. PostgreSQL identity_map + timetable_master branches
    monkeypatch.setattr(token_vault, "uses_postgres", lambda: True)

    def fake_query(sql, params=()):
        if "FROM user_identity_map" in sql:
            if params and params[0] == "faculty":
                return [
                    {
                        "erp_id": "FAC_PG1",
                        "email": "pg.prof@dau.ac.in",
                        "role": "faculty",
                        "dept": "CSE",
                        "full_name": "Prof. Postgres One",
                        "faculty_initials": "PG1",
                    }
                ]
            if params and params[0] == "student":
                return [
                    {
                        "erp_id": "220000301",
                        "email": "220000301@dau.ac.in",
                        "role": "student",
                        "dept": "CSE",
                        "full_name": "Meera Nair",
                        "faculty_initials": None,
                    },
                    {
                        "erp_id": "220000302",
                        "email": "220000302@dau.ac.in",
                        "role": "student",
                        "dept": "ICT",
                        "full_name": "Meera Joshi",
                        "faculty_initials": None,
                    },
                ]
        if "FROM timetable_master" in sql:
            return [{"faculty_name": "PG1 / AL", "course_code": "CS401"}]
        return []

    monkeypatch.setattr(db_conn, "query", fake_query)

    # Restore SQLite for vault connection while mocking db queries above
    class FakeERP:
        available = True

        def get_faculty_courses(self, q):
            return [{"course_code": "IT402"}] if q == "FAC_ERP_ONLY" else []

        def get_shared_courses(self, f, s):
            return [{"course_code": "CS401"}] if (f == "FAC_SHARED" and s == "220000301") else []

        def get_btp_students(self, f):
            return [{"student_roll": "220000301"}] if f == "FAC_BTP" else []

        def is_advisee(self, f, s):
            return f == "FAC_ADV" and s == "220000301"

        def get_exploration_mentees(self, f):
            return [{"student_roll": "220000301"}] if f == "FAC_EXP" else []

        def get_student_profile(self, roll):
            return {"full_name": "ERP Student Name"} if roll == "220000999" else None

    monkeypatch.setitem(sys.modules, "erp_connector", types.SimpleNamespace(ERPConnector=FakeERP))
    monkeypatch.setattr(directory_service, "_published_office_hours_faculty_ids", lambda: {"FAC_PG1"})

    pg_fac = directory_service.resolve_faculty("PG1", requester_identity={"erp_id": "220000301", "role": "student"})
    assert pg_fac.erp_id == "FAC_PG1"
    assert "CS401" in pg_fac.courses_taught

    erp_only = directory_service.resolve_faculty("FAC_ERP_ONLY", requester_identity={"erp_id": "220000301", "role": "student"})
    assert erp_only.erp_id == "FAC_ERP_ONLY"

    assert directory_service.verify_relationship_or_availability_access({"erp_id": "220000301", "role": "student"}, "FAC_SHARED")[0] is True
    assert directory_service.verify_relationship_or_availability_access({"erp_id": "220000301", "role": "student"}, "FAC_BTP")[0] is True
    assert directory_service.verify_relationship_or_availability_access({"erp_id": "220000301", "role": "student"}, "FAC_ADV")[0] is True
    assert directory_service.verify_relationship_or_availability_access({"erp_id": "220000301", "role": "student"}, "FAC_EXP")[0] is True

    # Student resolution: exact roll, email, ERP fallback, unique name, ambiguous name
    st_exact = directory_service.resolve_participant("220000301@dau.ac.in", requester_identity={"erp_id": "FAC_PG1", "role": "faculty"})
    assert st_exact.erp_id == "220000301"
    st_erp = directory_service.resolve_participant("220000999", requester_identity={"erp_id": "FAC_PG1", "role": "faculty"})
    assert st_erp.display_name == "ERP Student Name"
    st_name = directory_service.resolve_participant("Meera Nair", requester_identity={"erp_id": "FAC_PG1", "role": "faculty"})
    assert st_name.erp_id == "220000301"
    with pytest.raises(directory_service.AmbiguousParticipantError):
        directory_service.resolve_participant("Meera", requester_identity={"erp_id": "FAC_PG1", "role": "faculty"})
    with pytest.raises(directory_service.ParticipantNotFoundError):
        directory_service.resolve_participant("Unknown Student Person", requester_identity={"erp_id": "FAC_PG1", "role": "faculty"})

    batch = directory_service.resolve_participants(
        {"erp_id": "FAC_PG1", "role": "faculty"},
        ["220000301", "Meera Nair", "PG1"],
    )
    assert [p.erp_id for p in batch] == ["220000301", "FAC_PG1"]

    stu_search = directory_service.search_directory({"erp_id": "FAC_PG1", "role": "faculty"}, query="Meera", role="student")
    assert len(stu_search) == 2

    # Guest & blank queries rejected
    with pytest.raises(directory_service.DirectoryError):
        directory_service.resolve_faculty("", requester_identity={"erp_id": "FAC_PG1", "role": "faculty"})
    with pytest.raises(directory_service.DirectoryError):
        directory_service.resolve_participant("220000301", requester_identity={"erp_id": "G", "role": "guest"})
    with pytest.raises(directory_service.DirectoryError):
        directory_service.search_directory({"erp_id": "G", "role": "guest"})


def test_availability_service_rules_edge_cases_and_tentative_scoring(isolated_env, monkeypatch):
    # Exercise date-only parse, naive dt parse, invalid parse, one-time window, dow unavailable block, effective bounds
    target_date = datetime.date(2030, 5, 13)  # Monday
    now = datetime.datetime(2030, 5, 10, 10, 0, tzinfo=_IST)
    fac = DirectoryParticipant(erp_id="FAC_EDGE", role="faculty", display_name="Prof Edge", faculty_initials="AL")

    booking_store.replace_faculty_rules(
        "FAC_EDGE",
        [
            AvailabilityRuleUpdate(
                rule_kind="one_time_available",
                specific_date="2030-05-13",
                start_time="09:00",
                end_time="12:00",
                location="Room E1",
                meeting_mode="online",
                slot_duration_minutes=30,
                effective_from="2030-05-01",
                effective_until="2030-05-31",
            ),
            AvailabilityRuleUpdate(
                rule_kind="unavailable_block",
                day_of_week=0,
                start_time="10:00",
                end_time="11:00",
            ),
            AvailabilityRuleUpdate(
                rule_kind="recurring_office_hours",
                day_of_week=0,
                start_time="17:00",
                end_time="18:00",
                is_active=False,
            ),
        ],
    )

    monkeypatch.setattr(service, "get_faculty_rows", lambda _init: [])
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"timetable": [], "needs_configuration": True})

    # Tentative freeBusy span inside 09:00-10:00 + skipped GCal branch
    _link("FAC_EDGE", scope=token_vault.SCOPE_READONLY)
    monkeypatch.setattr(
        reader,
        "list_free_busy_normalized",
        lambda *_a, **_kw: {
            "status": "ok",
            "completeness": "complete",
            "busy": [
                {
                    "start": "2030-05-13T09:00:00+05:30",
                    "end": "2030-05-13T09:30:00+05:30",
                    "availability_state": "tentative",
                }
            ],
            "warnings": [],
        },
    )

    av_fac = availability_service.get_participant_availability(
        fac,
        datetime.datetime(2030, 5, 13, 9, 0),  # naive datetime path
        datetime.datetime(2030, 5, 13, 12, 0),
        include_google_calendar=True,
        holidays=[],
    )
    av_stu_skip = availability_service.get_participant_availability(
        {"erp_id": "220000101", "role": "student", "display_name": "Student Skip"},
        datetime.datetime(2030, 5, 13, 9, 0, tzinfo=_IST),
        datetime.datetime(2030, 5, 13, 12, 0, tzinfo=_IST),
        include_google_calendar=False,
        holidays=[],
    )
    assert av_stu_skip.completeness == "calendar_unlinked"

    # allow_tentative=True includes 09:00 window, allow_tentative=False excludes it!
    policy = BookingPolicy(min_notice_minutes=60, buffer_minutes=0, slot_step_minutes=30)
    res_tent_ok = availability_service.find_common_meeting_slots(
        [av_fac, av_stu_skip],
        start_dt=datetime.datetime(2030, 5, 13, 9, 0, tzinfo=_IST),
        end_dt=datetime.datetime(2030, 5, 13, 12, 0, tzinfo=_IST),
        duration_minutes=30,
        required_erp_ids=["FAC_EDGE", "220000101"],
        policy=policy,
        organizer_preferences=SchedulingPreferences(erp_id="FAC_EDGE", morning_evening_bias="morning"),
        allow_tentative=True,
        allow_unknown_calendar=True,
        now=now,
    )
    assert any(c.start_time == "09:00" for c in res_tent_ok["candidates"])

    res_no_tent = availability_service.find_common_meeting_slots(
        [av_fac, av_stu_skip],
        start_dt=datetime.datetime(2030, 5, 13, 9, 0, tzinfo=_IST),
        end_dt=datetime.datetime(2030, 5, 13, 12, 0, tzinfo=_IST),
        duration_minutes=30,
        required_erp_ids=["FAC_EDGE", "220000101"],
        policy=policy,
        allow_tentative=False,
        allow_unknown_calendar=True,
        now=now,
    )
    assert not any(c.start_time == "09:00" for c in res_no_tent["candidates"])
    assert any(c.start_time == "11:00" for c in res_no_tent["candidates"])

    # Invalid arguments / error paths + local timetable & exception branches
    with pytest.raises(ValueError):
        availability_service.find_common_meeting_slots(
            [],
            start_dt=datetime.datetime(2030, 5, 13, 9, 0, tzinfo=_IST),
            end_dt=datetime.datetime(2030, 5, 13, 12, 0, tzinfo=_IST),
            duration_minutes=30,
        )
    with pytest.raises(ValueError):
        availability_service.get_faculty_availability(
            "FAC_EDGE",
            target_date,
            end_date=datetime.date(2030, 5, 10),
        )
    with pytest.raises(ValueError):
        availability_service.get_faculty_availability(
            "FAC_EDGE",
            target_date,
            duration_minutes=999,
        )
    # 403 path on get_faculty_availability (restored cleanly afterward)
    orig_verify = directory_service.verify_relationship_or_availability_access
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a, **_kw: (False, "Denied"))
    with pytest.raises(directory_service.DirectoryError):
        availability_service.get_faculty_availability(
            "FAC_EDGE",
            "2030-05-13",
            end_date="2030-05-13",
            requester_identity={"erp_id": "220000101", "role": "student"},
        )
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", orig_verify)

    # _parse_iso_utc helpers & TimetableError fallback
    assert availability_service._parse_iso_utc("") is None
    assert availability_service._parse_iso_utc("bad-date") is None
    assert availability_service._parse_iso_utc("2030-05-13") is not None
    assert availability_service._now_utc(datetime.datetime(2030, 5, 13, 9, 0)).tzinfo == datetime.timezone.utc

    def raise_tt(_id):
        raise service.TimetableError("No timetable")

    monkeypatch.setattr(service, "get_effective_timetable", raise_tt)
    av_err_tt = availability_service.get_participant_availability(
        {"erp_id": "220000101", "role": "student", "display_name": "Student Err"},
        datetime.datetime(2030, 5, 13, 9, 0, tzinfo=_IST),
        datetime.datetime(2030, 5, 13, 12, 0, tzinfo=_IST),
        include_google_calendar=False,
        holidays=[],
    )
    assert av_err_tt.timetable_available is False

    # Check static catalog fallback & student local timetable relationship fallback
    directory_service._load_faculty_static_catalog.cache_clear()
    _emails, p2i, i2f, i2p = directory_service._load_faculty_static_catalog()
    assert isinstance(p2i, dict) and isinstance(i2p, dict)
    assert directory_service._humanize_email_prefix("ada.lovelace") == "Ada Lovelace"
    assert directory_service._humanize_email_prefix("") == ""

    # Test evening preference scoring & Timetable slots overlap on faculty/student
    booking_store.create_appointment_record(
        booking_type=BookingType.GROUP_MEETING,
        organizer_erp_id="220000101",
        host_erp_id=None,
        title="Existing Active Span",
        start_at_iso="2030-05-13T17:00:00+05:30",
        end_at_iso="2030-05-13T17:30:00+05:30",
        participants=[{"participant_erp_id": "220000101", "participant_role": "organizer"}],
        initial_status=BookingStatus.PENDING_CONFIRMATION,
    )
    monkeypatch.setattr(
        service,
        "get_effective_timetable",
        lambda _id: {
            "timetable": [
                {
                    "day_of_week": 0,
                    "start_time": "17:30",
                    "end_time": "18:30",
                    "faculty_name": "AL",
                }
            ]
        },
    )
    av_stu_tt = availability_service.get_participant_availability(
        {"erp_id": "220000101", "role": "student", "display_name": "Student TT"},
        datetime.datetime(2030, 5, 13, 17, 0, tzinfo=_IST),
        datetime.datetime(2030, 5, 13, 19, 30, tzinfo=_IST),
        include_google_calendar=False,
        holidays=[],
    )
    assert len(av_stu_tt.busy_spans) >= 2
    ev_score, ev_reasons, _ = availability_service.score_group_candidate(
        cand_start_utc=datetime.datetime(2030, 5, 13, 18, 30, tzinfo=_IST).astimezone(datetime.timezone.utc),
        cand_end_utc=datetime.datetime(2030, 5, 13, 19, 0, tzinfo=_IST).astimezone(datetime.timezone.utc),
        participant_states={"220000101": "free", "OPT1": "free"},
        required_erp_ids={"220000101"},
        optional_erp_ids={"OPT1"},
        office_hours_aligned=False,
        working_hours_aligned=True,
        min_breathing_minutes=45.0,
        organizer_preferences=SchedulingPreferences(erp_id="220000101", morning_evening_bias="evening"),
    )
    assert "matches_evening_preference" in ev_reasons

    first_fac = directory_service.search_directory({"erp_id": "FAC_1", "role": "faculty"}, role="faculty", limit=1)[0]
    if first_fac.faculty_initials:
        monkeypatch.setattr(
            service,
            "get_effective_timetable",
            lambda _id: {"timetable": [{"faculty_name": first_fac.faculty_initials}]},
        )
        ok_tt, why_tt = directory_service.verify_relationship_or_availability_access(
            {"erp_id": "220000101", "role": "student"},
            first_fac.faculty_initials,
        )
        assert ok_tt is True
        assert why_tt in ("timetable_course_instructor", "published_office_hours")


def test_directory_matching_scores_relationship_tags_and_fallbacks(isolated_env, monkeypatch):
    import sys
    import types
    import db.connection as db_conn

    # Verify _score_faculty_match across all matching levels
    sample = DirectoryParticipant(
        erp_id="FAC_SCORE",
        role="faculty",
        display_name="Vikram Sarabhai",
        email="vikram.sarabhai@dau.ac.in",
        faculty_initials="VS",
        courses_taught=["PH101"],
    )
    assert directory_service._score_faculty_match(sample, "vikram.sarabhai@dau.ac.in") == 100
    assert directory_service._score_faculty_match(sample, "VS") == 98
    assert directory_service._score_faculty_match(sample, "vikram.sarabhai") == 95
    assert directory_service._score_faculty_match(sample, "Dr. Vikram Sarabhai") == 95
    assert directory_service._score_faculty_match(sample, "Vikram") == 85
    assert directory_service._score_faculty_match(sample, "Sara") == 70
    assert directory_service._score_faculty_match(sample, "Sarabhai Vikram") == 75
    assert directory_service._score_faculty_match(sample, "PH101") == 60
    assert directory_service._score_faculty_match(sample, "Nonexistent") == 0

    # Student relationship tags via ERP + timetable + office hours
    class RichERP:
        available = True

        def get_shared_courses(self, f, s):
            return [{"course_code": "PH101"}]

        def is_advisee(self, f, s):
            return True

        def get_btp_students(self, f):
            return [{"student_roll": s} for s in ("220000401",)]

        def get_exploration_mentees(self, f):
            return [{"student_roll": "220000401"}]

        def get_faculty_courses(self, f):
            return []

        def get_student_profile(self, r):
            return None

    monkeypatch.setitem(sys.modules, "erp_connector", types.SimpleNamespace(ERPConnector=RichERP))
    tags = directory_service._student_faculty_relationship_tags(
        {"erp_id": "220000401", "role": "student"},
        sample.model_copy(update={"has_office_hours": True}),
    )
    assert set(["course_instructor", "faculty_advisor", "btp_guide", "exploration_mentor", "published_office_hours"]).issubset(set(tags))

    # Access helper guard branches: blank / missing target / faculty role
    assert directory_service.verify_relationship_or_availability_access({"erp_id": "", "role": "student"}, "FAC_1")[0] is False
    assert directory_service.verify_relationship_or_availability_access({"erp_id": "220000401", "role": "student"}, "")[0] is False
    assert directory_service.verify_relationship_or_availability_access({"erp_id": "FAC_1", "role": "faculty"}, "FAC_2") == (True, "faculty")

    # DB query exception & PG _published_office_hours_faculty_ids & empty semester fallback
    monkeypatch.setattr(token_vault, "uses_postgres", lambda: True)
    monkeypatch.setattr(service, "CURRENT_SEMESTER_LABEL", "")
    monkeypatch.setattr(db_conn, "query", Mock(side_effect=RuntimeError("PG down")))
    assert directory_service._query_identity_map() == []
    assert directory_service._faculty_courses_from_timetable() == {}
    monkeypatch.setattr(token_vault, "uses_postgres", lambda: False)

    # Catalog file error safety
    monkeypatch.setattr(directory_service, "_FACULTY_EMAILS_PATH", isolated_env / "missing_emails.json")
    monkeypatch.setattr(directory_service, "_FACULTY_INITIALS_PATH", isolated_env / "missing_inits.json")
    monkeypatch.setattr(directory_service, "_FACULTY_ABBREV_PATH", isolated_env / "missing_abbr.txt")
    directory_service._load_faculty_static_catalog.cache_clear()
    em, p2i, i2f, i2p = directory_service._load_faculty_static_catalog()
    assert em == set() and p2i == {} and i2f == {} and i2p == {}

    bad_json = isolated_env / "bad.json"
    bad_json.write_text("{bad-json", encoding="utf-8")
    monkeypatch.setattr(directory_service, "_FACULTY_EMAILS_PATH", bad_json)
    monkeypatch.setattr(directory_service, "_FACULTY_INITIALS_PATH", bad_json)
    directory_service._load_faculty_static_catalog.cache_clear()
    em2, p2i2, _, _ = directory_service._load_faculty_static_catalog()
    assert em2 == set() and p2i2 == {}
    directory_service._load_faculty_static_catalog.cache_clear()

    # Restore real catalog paths (by monkeypatch undo only on those paths) and exercise allow_ambiguous + blank + PG _published_office_hours_faculty_ids
    monkeypatch.undo()
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.delenv("ERP_DB_HOST", raising=False)
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(isolated_env / "p4_avail.db"))
    directory_service._load_faculty_static_catalog.cache_clear()

    with pytest.raises(directory_service.DirectoryError):
        directory_service.resolve_participant("   ", requester_identity={"erp_id": "220000401", "role": "student"})

    all_hits = directory_service.resolve_faculty("a", requester_identity={"erp_id": "FAC_1", "role": "faculty"}, allow_ambiguous=True)
    assert isinstance(all_hits, list) and len(all_hits) >= 2

    # Local timetable tags fallback inside _student_faculty_relationship_tags
    first = directory_service.search_directory({"erp_id": "FAC_1", "role": "faculty"}, role="faculty", limit=5)
    with_init = next(f for f in first if f.faculty_initials)
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"timetable": [{"faculty_name": with_init.faculty_initials}]})
    rel_fac = directory_service.resolve_faculty(with_init.faculty_initials, requester_identity={"erp_id": "220000401", "role": "student"})
    assert "course_instructor" in rel_fac.relationship_tags

    # Duplicate student matching with exact email resolution vs filtering non-match in search_directory
    monkeypatch.setattr(
        directory_service,
        "_build_student_directory",
        lambda: [
            DirectoryParticipant(erp_id="220000501", role="student", display_name="Riya Sen", email="220000501@dau.ac.in"),
            DirectoryParticipant(erp_id="220000502", role="student", display_name="Riya Sen", email="220000502@dau.ac.in"),
        ],
    )
    exact_stu = directory_service.resolve_participant("220000502@dau.ac.in", requester_identity={"erp_id": "FAC_1", "role": "faculty"})
    assert exact_stu.erp_id == "220000502"
    with pytest.raises(directory_service.AmbiguousParticipantError):
        directory_service.resolve_participant("Riya Sen", requester_identity={"erp_id": "FAC_1", "role": "faculty"})
    assert directory_service.search_directory({"erp_id": "FAC_1", "role": "faculty"}, query="Nomatch", role="student") == []



