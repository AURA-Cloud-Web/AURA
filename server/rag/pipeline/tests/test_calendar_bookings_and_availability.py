"""Consolidated calendar Phase 4 availability/optimizer and bookings/concurrency tests."""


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
from concurrent.futures import ThreadPoolExecutor
from pipeline.google_calendar import reader, token_vault, writer
from pipeline.timetable import (
    booking_service,
    booking_store,
    directory_service,
    notification_coordinator,
    notifier,
    service,
    shared_events_service,
)
from pipeline.timetable.booking_schemas import (
    AvailabilityRuleUpdate,
    BookingParticipantInput,
    BookingPolicyUpdate,
    BookingStatus,
    BookingType,
    DirectoryParticipant,
)




# ── test_calendar_phase4_availability_optimizer ──

_IST = ZoneInfo("Asia/Kolkata")

_MIGRATION_025 = Path(__file__).resolve().parents[3] / "db" / "migrations" / "025_calendar_phase4_coordination.sql"

def _cale_phas_avai_opti__resp(status_code: int, payload=None, *, text: str = "") -> Mock:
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

def _cale_phas_avai_opti__link(erp_id: str, *, scope: str = token_vault.SCOPE_READONLY, expired: bool = False) -> None:
    delta = datetime.timedelta(minutes=-5) if expired else datetime.timedelta(hours=2)
    expiry = (datetime.datetime.now(datetime.timezone.utc) + delta).isoformat()
    token_vault.store_tokens(
        erp_id=erp_id,
        access_token="access-tok",
        refresh_token="" if expired else "refresh-tok",
        token_expiry=expiry,
        scope=scope,
    )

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

class TestCalendarPhase4AvailabilityOptimizer:
    def test_migration_025_contains_safe_btree_gist_and_grants(self):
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

    def test_booking_schemas_validation_boundaries(self):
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

    def test_freebusy_client_and_reader_opaque_normalization(self, isolated_env, monkeypatch):
        _cale_phas_avai_opti__link("FAC_01")
        captured_posts = []

        def fake_post(url, headers=None, json=None, timeout=10):
            captured_posts.append((url, json))
            return _cale_phas_avai_opti__resp(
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

    def test_freebusy_fallback_and_unlinked_error_states(self, isolated_env, monkeypatch):
        # Unlinked account never reports complete
        start_dt = datetime.datetime(2030, 5, 6, 8, 0, tzinfo=_IST)
        end_dt = datetime.datetime(2030, 5, 6, 18, 0, tzinfo=_IST)
        unlinked = reader.list_free_busy_normalized("UNLINKED_1", start_dt, end_dt)
        assert unlinked["status"] == "not_connected"
        assert unlinked["completeness"] == "calendar_unlinked"
        assert unlinked["busy"] == []

        # Vault error fails safe (link first with valid key, then corrupt key like broken rotation)
        _cale_phas_avai_opti__link("FAC_BAD")
        monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", "not-valid-key")
        vault_bad = reader.list_free_busy_normalized("FAC_BAD", start_dt, end_dt)
        assert vault_bad["status"] == "vault_error"
        assert vault_bad["completeness"] == "calendar_unlinked"

        # Restore valid key and simulate freeBusy 403 -> list_events_in_range fallback
        monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
        _cale_phas_avai_opti__link("FAC_FALLBACK")

        def fail_fb_post(*args, **kwargs):
            return _cale_phas_avai_opti__resp(403, {"error": {"message": "Forbidden"}})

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

    def test_directory_resolution_ambiguity_and_access_control(self, isolated_env, monkeypatch):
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

    def test_faculty_availability_unlinked_and_configured_rules(self, isolated_env, monkeypatch):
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
        _cale_phas_avai_opti__link("FAC_CS1", scope=token_vault.SCOPE_READONLY)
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

    def test_group_common_slot_optimizer_ranking_privacy_and_fingerprint(self, isolated_env, monkeypatch):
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

        _cale_phas_avai_opti__link("FAC_1", scope=token_vault.SCOPE_READONLY)
        _cale_phas_avai_opti__link("STU_1", scope=token_vault.SCOPE_EVENTS)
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

    def test_directory_pg_erp_and_student_branches(self, isolated_env, monkeypatch):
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

    def test_availability_service_rules_edge_cases_and_tentative_scoring(self, isolated_env, monkeypatch):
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
        _cale_phas_avai_opti__link("FAC_EDGE", scope=token_vault.SCOPE_READONLY)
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

    def test_directory_matching_scores_relationship_tags_and_fallbacks(self, isolated_env, monkeypatch):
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


# ── test_calendar_phase4_bookings_concurrency ──

def _cale_phas_book_conc__resp(status_code: int, payload=None, *, headers: dict | None = None) -> Mock:
    resp = Mock(spec=requests.Response)
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.headers = headers or {}
    resp.text = ""
    resp.json = Mock(return_value={} if payload is None else payload)
    if status_code >= 400:
        err = requests.HTTPError(f"HTTP {status_code}", response=resp)
        resp.raise_for_status = Mock(side_effect=err)
    else:
        resp.raise_for_status = Mock()
    return resp

def _cale_phas_book_conc__link(erp_id: str, *, scope: str = token_vault.SCOPE_EVENTS) -> None:
    expiry = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)).isoformat()
    token_vault.store_tokens(
        erp_id=erp_id,
        access_token="access-tok",
        refresh_token="refresh-tok",
        token_expiry=expiry,
        scope=scope,
    )

def _stu_identity(erp_id: str = "220000101") -> dict:
    return {"erp_id": erp_id, "role": "student", "dept": "CSE", "year": 3, "sem": 6, "sec": "A"}

def _fac_identity(erp_id: str = "FAC_1") -> dict:
    return {"erp_id": erp_id, "role": "faculty", "dept": "CSE", "name": "Prof. Alan Turing"}

@pytest.fixture
def p4_env(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.delenv("ERP_DB_HOST", raising=False)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "cid-test")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "csec-test")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "p4_bookings.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2030-12-31")
    booking_store._INITIALIZED_DBS.clear()

    # Deterministic directory resolution for test identities
    catalog = {
        "FAC_1": DirectoryParticipant(
            erp_id="FAC_1",
            role="faculty",
            display_name="Prof. Alan Turing",
            email="alan@dau.ac.in",
            department="CSE",
            faculty_initials="AT",
            has_office_hours=True,
        ),
        "AT": DirectoryParticipant(
            erp_id="FAC_1",
            role="faculty",
            display_name="Prof. Alan Turing",
            email="alan@dau.ac.in",
            department="CSE",
            faculty_initials="AT",
            has_office_hours=True,
        ),
        "220000101": DirectoryParticipant(
            erp_id="220000101",
            role="student",
            display_name="Aarav Shah",
            email="220000101@dau.ac.in",
            department="CSE",
        ),
        "220000102": DirectoryParticipant(
            erp_id="220000102",
            role="student",
            display_name="Diya Patel",
            email="220000102@dau.ac.in",
            department="CSE",
        ),
        "ADMIN_1": DirectoryParticipant(
            erp_id="ADMIN_1",
            role="admin",
            display_name="Academic Dean",
            email="dean@dau.ac.in",
            department="CSE",
        ),
    }

    monkeypatch.setattr(
        directory_service,
        "resolve_faculty",
        lambda q, **_kw: catalog[str(q).strip()],
    )
    monkeypatch.setattr(
        directory_service,
        "resolve_participant",
        lambda q, **_kw: catalog[str(q).strip()],
    )
    monkeypatch.setattr(service, "get_faculty_timetable", lambda _id: {"slots": []})
    monkeypatch.setattr(service, "get_effective_timetable", lambda _id: {"slots": []})
    monkeypatch.setattr(
        reader,
        "list_free_busy_normalized",
        lambda *_a, **_kw: {"status": "ok", "completeness": "complete", "busy": [], "warnings": []},
    )
    yield tmp_path
    booking_store._INITIALIZED_DBS.clear()

class TestCalendarPhase4BookingsConcurrency:
    def test_booking_policies_rules_and_invalid_transitions(self, p4_env):
        default_pol = booking_store.get_effective_policy(faculty_erp_id="FAC_1", department="CSE")
        assert default_pol.auto_confirm_office_hours is False
        assert default_pol.require_faculty_approval is True

        booking_store.upsert_booking_policy(
            scope_type="department",
            scope_id="CSE",
            patch=BookingPolicyUpdate(min_notice_minutes=30, buffer_minutes=5),
            updated_by_erp_id="ADMIN_1",
        )
        dept_pol = booking_store.get_effective_policy(faculty_erp_id="FAC_1", department="CSE")
        assert dept_pol.policy_scope == "department:CSE"
        assert dept_pol.min_notice_minutes == 30

        booking_store.upsert_booking_policy(
            scope_type="faculty",
            scope_id="FAC_1",
            patch=BookingPolicyUpdate(max_duration_minutes=90, auto_confirm_office_hours=False),
            updated_by_erp_id="FAC_1",
        )
        fac_pol = booking_store.get_effective_policy(faculty_erp_id="FAC_1", department="CSE")
        assert fac_pol.policy_scope == "faculty:FAC_1"
        assert fac_pol.max_duration_minutes == 90

        # Replace & delete rules
        rules = booking_store.replace_faculty_rules(
            "FAC_1",
            [
                AvailabilityRuleUpdate(
                    rule_id="rule_mon",
                    rule_kind="recurring_office_hours",
                    day_of_week=0,
                    start_time="14:00",
                    end_time="16:00",
                    min_notice_minutes=15,
                )
            ],
        )
        assert len(rules) == 1
        with pytest.raises(booking_store.BookingForbiddenError):
            booking_store.delete_faculty_rule("OTHER_FAC", "rule_mon")
        assert booking_store.delete_faculty_rule("FAC_1", "rule_mon") is True

        # Invalid transitions must raise BookingStateError
        booking_store.validate_booking_transition(BookingStatus.PROPOSED, BookingStatus.PENDING_CONFIRMATION)
        with pytest.raises(booking_store.BookingStateError):
            booking_store.validate_booking_transition(BookingStatus.CANCELLED, BookingStatus.CONFIRMED)
        with pytest.raises(booking_store.BookingStateError):
            booking_store.validate_booking_transition(BookingStatus.COMPLETED, BookingStatus.RESCHEDULED)

    def test_booking_lifecycle_with_google_calendar_verification_and_reschedule_cancel(self, p4_env, monkeypatch):
        # Student has SCOPE_EVENTS, faculty host has SCOPE_READONLY -> student acts as write_owner
        _cale_phas_book_conc__link("220000101", scope=token_vault.SCOPE_EVENTS)
        _cale_phas_book_conc__link("FAC_1", scope=token_vault.SCOPE_READONLY)

        booking_store.upsert_faculty_rule(
            "FAC_1",
            AvailabilityRuleUpdate(
                rule_kind="recurring_office_hours",
                day_of_week=0,
                start_time="14:00",
                end_time="17:00",
                auto_confirm_office_hours=False,
            ),
        )

        now = datetime.datetime(2030, 5, 5, 10, 0, tzinfo=_IST)
        start_iso = "2030-05-06T14:00:00+05:30"
        end_iso = "2030-05-06T14:30:00+05:30"

        # Unrelated student access blocked unless relationship/office-hours exists (tested here when relationship returns False)
        monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a, **_kw: (False, "Denied"))
        with pytest.raises(booking_store.BookingForbiddenError):
            booking_service.propose_booking(
                _stu_identity(),
                booking_type=BookingType.OFFICE_HOURS,
                title="Denied Advising",
                start_at_iso=start_iso,
                end_at_iso=end_iso,
                host_query="FAC_1",
                now=now,
            )

        monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a, **_kw: (True, "ok"))

        # Policy violations: too short notice, too far horizon, invalid duration
        with pytest.raises(booking_store.BookingStoreError):
            booking_service.propose_booking(
                _stu_identity(),
                booking_type=BookingType.FACULTY_APPOINTMENT,
                title="Too Soon",
                start_at_iso="2030-05-05T10:15:00+05:30",
                end_at_iso="2030-05-05T10:45:00+05:30",
                host_query="FAC_1",
                now=now,
            )
        with pytest.raises(booking_store.BookingStoreError):
            booking_service.propose_booking(
                _stu_identity(),
                booking_type=BookingType.FACULTY_APPOINTMENT,
                title="Too Far",
                start_at_iso="2030-10-01T14:00:00+05:30",
                end_at_iso="2030-10-01T14:30:00+05:30",
                host_query="FAC_1",
                now=now,
            )

        # Valid propose defaults to PENDING_CONFIRMATION (never auto-confirmed silently!)
        booking = booking_service.propose_booking(
            _stu_identity(),
            booking_type=BookingType.OFFICE_HOURS,
            title="BTP Architecture Discussion",
            start_at_iso=start_iso,
            end_at_iso=end_iso,
            host_query="FAC_1",
            location="Online",
            create_meet_link=True,
            idempotency_key="idem-btp-1",
            now=now,
        )
        assert booking.status == BookingStatus.PENDING_CONFIRMATION
        assert booking.revision == 1
        assert any(p.participant_erp_id == "FAC_1" for p in booking.participants)

        # Idempotency dedup returns same booking
        dup = booking_service.propose_booking(
            _stu_identity(),
            booking_type=BookingType.OFFICE_HOURS,
            title="BTP Architecture Discussion",
            start_at_iso=start_iso,
            end_at_iso=end_iso,
            host_query="FAC_1",
            idempotency_key="idem-btp-1",
            now=now,
        )
        assert dup.booking_id == booking.booking_id

        # Cross-user IDOR denied
        with pytest.raises(booking_store.BookingForbiddenError):
            booking_service.get_booking_detail(_stu_identity("220000102"), booking.booking_id)

        # Student cannot self-confirm faculty appointment when require_faculty_approval=True
        with pytest.raises(booking_store.BookingForbiddenError):
            booking_service.confirm_booking(_stu_identity(), booking.booking_id, now=now)

        # Mock Google Calendar write & verification
        writer_calls = []

        def fake_create(erp_id, **kwargs):
            writer_calls.append(("create", erp_id, kwargs))
            return {
                "status": "created",
                "id": "gcal_ev_100",
                "event_id": "gcal_ev_100",
                "calendar_id": "primary",
                "etag": '"etag-v1"',
                "hangout_link": "https://meet.google.com/abc-defg-hij",
            }

        def fake_verify(erp_id, **kwargs):
            writer_calls.append(("verify", erp_id, kwargs))
            return {
                "id": "gcal_ev_100",
                "etag": '"etag-v1"',
                "start": "2030-05-06T14:00:00+05:30",
                "end": "2030-05-06T14:30:00+05:30",
                "hangout_link": "https://meet.google.com/abc-defg-hij",
            }

        monkeypatch.setattr(writer, "create_single_event", fake_create)
        monkeypatch.setattr(writer, "verify_single_event", fake_verify)

        confirmed = booking_service.confirm_booking(_fac_identity(), booking.booking_id, expected_revision=1, now=now)
        assert confirmed.status == BookingStatus.CONFIRMED
        assert confirmed.revision == 2
        assert confirmed.verification_status == "verified"
        assert confirmed.google_event_id == "gcal_ev_100"
        assert confirmed.calendar_write_owner_erp_id == "220000101"
        assert confirmed.meeting_link == "https://meet.google.com/abc-defg-hij"
        assert writer_calls[0][1] == "220000101"
        assert writer_calls[0][2]["send_updates"] == "all"
        assert writer_calls[0][2]["create_meet_link"] is True
        assert len(writer_calls[0][2]["attendees"]) == 2

        # Stale revision rejected
        with pytest.raises(booking_store.BookingStateError):
            booking_service.reschedule_booking(
                _fac_identity(),
                confirmed.booking_id,
                new_start_at_iso="2030-05-06T15:00:00+05:30",
                new_end_at_iso="2030-05-06T15:30:00+05:30",
                expected_revision=1,
                now=now,
            )

        # Reschedule with Google Calendar patch & verify
        monkeypatch.setattr(
            writer,
            "patch_single_event",
            lambda erp_id, **kw: {"status": "updated", "id": kw["event_id"], "etag": '"etag-v2"'},
        )
        monkeypatch.setattr(
            writer,
            "verify_single_event",
            lambda erp_id, **kw: {
                "id": "gcal_ev_100",
                "etag": '"etag-v2"',
                "start": "2030-05-06T15:00:00+05:30",
                "end": "2030-05-06T15:30:00+05:30",
            },
        )
        rescheduled = booking_service.reschedule_booking(
            _fac_identity(),
            confirmed.booking_id,
            new_start_at_iso="2030-05-06T15:00:00+05:30",
            new_end_at_iso="2030-05-06T15:30:00+05:30",
            expected_revision=2,
            reason="Moved 1h later",
            now=now,
        )
        assert rescheduled.status == BookingStatus.RESCHEDULED
        assert rescheduled.revision == 3
        assert rescheduled.google_etag == '"etag-v2"'

        # Cancellation cutoff enforcement within 60 minutes of start
        near_start = datetime.datetime(2030, 5, 6, 14, 30, tzinfo=_IST)
        with pytest.raises(booking_store.BookingStateError):
            booking_service.cancel_booking(_stu_identity(), rescheduled.booking_id, reason="Too late", now=near_start)

        # Faculty/host override or advance notice cancels & frees slot
        deleted_calls = []
        monkeypatch.setattr(
            writer,
            "delete_single_event",
            lambda erp_id, **kw: deleted_calls.append((erp_id, kw)) or {"status": "deleted"},
        )
        cancelled = booking_service.cancel_booking(
            _fac_identity(),
            rescheduled.booking_id,
            reason="Department emergency",
            allow_cutoff_override=True,
            now=near_start,
        )
        assert cancelled.status == BookingStatus.CANCELLED
        assert len(deleted_calls) == 1

        # Audit log captures entire sequence
        logs = booking_store.list_booking_audit_log(cancelled.booking_id, "FAC_1")
        assert len(logs) >= 6
        assert logs[0]["action"] == "propose"
        assert logs[-1]["to_status"] == "CANCELLED"

        # Notifications persisted for participants
        stu_notifs = notification_coordinator.list_notifications("220000101")
        assert any(n.booking_id == cancelled.booking_id for n in stu_notifs)

    def test_google_write_and_verification_failures_rollback_and_retry(self, p4_env, monkeypatch):
        _cale_phas_book_conc__link("FAC_1", scope=token_vault.SCOPE_EVENTS)
        monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a, **_kw: (True, "ok"))

        now = datetime.datetime(2030, 5, 5, 10, 0, tzinfo=_IST)
        booking = booking_service.propose_booking(
            _fac_identity(),
            booking_type=BookingType.GROUP_MEETING,
            title="Lab Sync",
            start_at_iso="2030-05-06T11:00:00+05:30",
            end_at_iso="2030-05-06T11:30:00+05:30",
            participants=[BookingParticipantInput(participant_erp_id="220000101", is_required=True)],
            now=now,
        )

        # Case 1: Google write throws -> rolls back to FAILED, releasing lock
        monkeypatch.setattr(
            writer,
            "create_single_event",
            Mock(side_effect=writer.CalendarWriteError("Upstream 503", status_code=503)),
        )
        with pytest.raises(booking_service.BookingExecutionError) as err1:
            booking_service.confirm_booking(_fac_identity(), booking.booking_id, now=now)
        assert err1.value.booking is not None
        assert err1.value.booking.status == BookingStatus.FAILED
        assert err1.value.reason == "google_write_failed"

        # Case 2: Event created remotely BUT verify_single_event detects mismatch -> FAILED + verification_status="mismatch"
        monkeypatch.setattr(
            writer,
            "create_single_event",
            lambda *_a, **_kw: {"status": "created", "id": "g_partial_1", "calendar_id": "primary", "etag": '"e1"'},
        )
        monkeypatch.setattr(writer, "verify_single_event", lambda *_a, **_kw: None)
        with pytest.raises(booking_service.BookingExecutionError) as err2:
            booking_service.confirm_booking(_fac_identity(), booking.booking_id, now=now)
        assert err2.value.booking is not None
        assert err2.value.booking.status == BookingStatus.FAILED
        assert err2.value.booking.google_event_id == "g_partial_1"
        assert err2.value.booking.verification_status == "mismatch"

        # Case 3: Retry after failure succeeds via existing google_event_id verification
        monkeypatch.setattr(
            writer,
            "verify_single_event",
            lambda *_a, **_kw: {
                "id": "g_partial_1",
                "etag": '"e1"',
                "start": "2030-05-06T11:00:00+05:30",
                "end": "2030-05-06T11:30:00+05:30",
            },
        )
        retried = booking_service.confirm_booking(_fac_identity(), booking.booking_id, now=now)
        assert retried.status == BookingStatus.CONFIRMED
        assert retried.verification_status == "verified"
        assert retried.google_event_id == "g_partial_1"

    def test_concurrent_booking_race_allows_only_one_winner(self, p4_env, monkeypatch):
        monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a, **_kw: (True, "ok"))
        now = datetime.datetime(2030, 5, 5, 10, 0, tzinfo=_IST)
        start_iso = "2030-05-08T10:00:00+05:30"
        end_iso = "2030-05-08T10:30:00+05:30"

        def attempt(idx: int) -> str:
            try:
                rec = booking_service.propose_booking(
                    _fac_identity(),
                    booking_type=BookingType.ADVISING,
                    title=f"Race Slot {idx}",
                    start_at_iso=start_iso,
                    end_at_iso=end_iso,
                    host_query="FAC_1",
                    participants=[BookingParticipantInput(participant_erp_id="220000101")],
                    idempotency_key=f"race-key-{idx}",
                    check_google_conflicts=False,
                    now=now,
                )
                return f"ok:{rec.booking_id}"
            except booking_store.BookingConflictError:
                return "conflict"

        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(attempt, range(6)))

        winners = [o for o in outcomes if o.startswith("ok:")]
        conflicts = [o for o in outcomes if o == "conflict"]
        assert len(winners) == 1
        assert len(conflicts) == 5

    def test_shared_events_rbac_visibility_conflicts_and_rsvp(self, p4_env, monkeypatch):
        # Students forbidden from creating university/department official events
        with pytest.raises(booking_store.BookingForbiddenError):
            shared_events_service.create_shared_event(
                _stu_identity(),
                title="Unauthorized Uni Event",
                start_at_iso="2030-05-09T10:00:00+05:30",
                end_at_iso="2030-05-09T11:00:00+05:30",
                event_type="academic_event",
                visibility_scope="university",
            )

        # Student can create invite_only project meeting
        stu_ev = shared_events_service.create_shared_event(
            _stu_identity("220000101"),
            title="Capstone Team Sync",
            start_at_iso="2030-05-09T10:00:00+05:30",
            end_at_iso="2030-05-09T11:00:00+05:30",
            event_type="project_meeting",
            visibility_scope="invite_only",
            max_participants=1,
        )
        assert stu_ev.visibility_scope == "invite_only"

        # Uninvited peer cannot view or RSVP to invite_only event
        with pytest.raises(booking_store.BookingForbiddenError):
            shared_events_service.get_shared_event(_stu_identity("220000102"), stu_ev.event_id)
        with pytest.raises(booking_store.BookingForbiddenError):
            shared_events_service.rsvp_shared_event(_stu_identity("220000102"), stu_ev.event_id, "going")

        # Faculty creates university seminar with Google sync + personal booking conflict for 220000101
        _cale_phas_book_conc__link("FAC_1", scope=token_vault.SCOPE_EVENTS)
        monkeypatch.setattr(
            writer,
            "create_single_event",
            lambda *_a, **_kw: {"status": "created", "id": "gcal_sh_1"},
        )
        uni_ev = shared_events_service.create_shared_event(
            _fac_identity(),
            title="AI Systems Colloquium",
            start_at_iso="2030-05-10T11:00:00+05:30",
            end_at_iso="2030-05-10T12:00:00+05:30",
            event_type="seminar",
            visibility_scope="university",
            max_participants=1,
            sync_to_organizer_google=True,
        )
        assert uni_ev.google_event_id == "gcal_sh_1"

        # Student has an overlapping active booking during 11:00-12:00
        booking_store.create_appointment_record(
            booking_type=BookingType.GROUP_MEETING,
            organizer_erp_id="220000101",
            host_erp_id=None,
            title="Group Review",
            start_at_iso="2030-05-10T11:15:00+05:30",
            end_at_iso="2030-05-10T11:45:00+05:30",
            participants=[{"participant_erp_id": "220000101", "participant_role": "organizer"}],
            initial_status=BookingStatus.CONFIRMED,
        )

        visible_for_s1 = shared_events_service.list_shared_events(_stu_identity("220000101"))
        uni_viewed = next(e for e in visible_for_s1 if e.event_id == uni_ev.event_id)
        assert uni_viewed.conflict_detected is True

        # Student 1 takes last seat -> syncs to Google Calendar if linked
        _cale_phas_book_conc__link("220000101", scope=token_vault.SCOPE_EVENTS)
        rsvp1 = shared_events_service.rsvp_shared_event(_stu_identity("220000101"), uni_ev.event_id, "going")
        assert rsvp1.google_event_id == "gcal_sh_1"

        # Student 2 rejected due to max_participants=1 capacity
        with pytest.raises(booking_store.BookingConflictError):
            shared_events_service.rsvp_shared_event(_stu_identity("220000102"), uni_ev.event_id, "going")

        # Organizer cancels event -> future RSVPs blocked
        monkeypatch.setattr(writer, "delete_single_event", lambda *_a, **_kw: {"status": "deleted"})
        cancelled_ev = shared_events_service.cancel_shared_event(_fac_identity(), uni_ev.event_id, reason="Room maintenance")
        assert cancelled_ev.status == "CANCELLED"
        with pytest.raises(booking_store.BookingStateError):
            shared_events_service.rsvp_shared_event(_stu_identity("220000101"), uni_ev.event_id, "interested")

    def test_notification_coordinator_idempotency_and_verified_retry_backoff(self, p4_env, monkeypatch):
        t0 = datetime.datetime(2030, 5, 5, 10, 0, tzinfo=datetime.timezone.utc)

        # 1. User with NO push subscriptions -> IN_APP_ONLY, verified_at is None (never faked!)
        monkeypatch.setattr(notification_coordinator, "_get_push_subscriptions_for_user", lambda _erp: [])
        created1, rec1 = notification_coordinator.notify_user(
            "220000101",
            kind="booking_requested",
            title="New Booking Request",
            body="Request created",
            idempotency_key="ntf-dedup-1",
            now=t0,
        )
        assert created1 is True
        assert rec1.delivery_status == "IN_APP_ONLY"
        assert rec1.verified_at is None

        # Idempotency deduplication
        created_dup, rec_dup = notification_coordinator.notify_user(
            "220000101",
            kind="booking_requested",
            title="New Booking Request",
            body="Request created",
            idempotency_key="ntf-dedup-1",
            now=t0,
        )
        assert created_dup is False
        assert rec_dup.notification_id == rec1.notification_id

        # Cross-user isolation on read / mark_read
        assert notification_coordinator.mark_read(rec1.notification_id, "220000102") is None
        read_rec = notification_coordinator.mark_read(rec1.notification_id, "220000101", now=t0)
        assert read_rec is not None and read_rec.read_at is not None

        # 2. User WITH push subscription: transient failure -> RETRYING (+60s -> +240s) -> FAILED after MAX_ATTEMPTS=3
        monkeypatch.setattr(
            notification_coordinator,
            "_get_push_subscriptions_for_user",
            lambda _erp: [{"endpoint": "https://push.example/1", "p256dh": "k", "auth_key": "a"}],
        )
        monkeypatch.setattr(notifier, "send_push", lambda *_a, **_kw: False)

        _, fail_rec = notification_coordinator.notify_user(
            "FAC_1",
            kind="booking_confirmed",
            title="Push Attempt",
            body="Should schedule retries",
            idempotency_key="ntf-retry-exhaust",
            now=t0,
        )
        assert fail_rec.delivery_status == "RETRYING"
        assert fail_rec.attempt == 1
        assert fail_rec.verified_at is None
        assert fail_rec.next_retry_at == (t0 + datetime.timedelta(seconds=60)).isoformat()

        # Too early (+30s) -> nothing due
        early_summary = notification_coordinator.process_due_notification_retries(now=t0 + datetime.timedelta(seconds=30))
        assert early_summary["checked"] == 0

        # At +65s -> attempt 2 fails -> RETRYING with +240s backoff
        t2 = t0 + datetime.timedelta(seconds=65)
        s2 = notification_coordinator.process_due_notification_retries(now=t2)
        assert s2["retrying"] == 1
        row2 = notification_coordinator.get_notification(fail_rec.notification_id, "FAC_1")
        assert row2 is not None and row2.attempt == 2
        assert row2.next_retry_at == (t2 + datetime.timedelta(seconds=240)).isoformat()

        # At +310s -> attempt 3 fails -> FAILED permanently (MAX_ATTEMPTS = 3)
        t3 = t2 + datetime.timedelta(seconds=245)
        s3 = notification_coordinator.process_due_notification_retries(now=t3)
        assert s3["failed"] == 1
        row3 = notification_coordinator.get_notification(fail_rec.notification_id, "FAC_1")
        assert row3 is not None and row3.delivery_status == "FAILED" and row3.attempt == 3

        # 3. Retry recovery succeeds -> DELIVERED & verified_at populated
        _, rec_ok = notification_coordinator.notify_user(
            "FAC_1",
            kind="booking_rescheduled",
            title="Push Recover",
            body="Should recover on retry",
            idempotency_key="ntf-retry-ok",
            now=t0,
        )
        assert rec_ok.delivery_status == "RETRYING"
        monkeypatch.setattr(notifier, "send_push", lambda *_a, **_kw: True)
        s_recov = notification_coordinator.process_due_notification_retries(now=t0 + datetime.timedelta(seconds=65))
        assert s_recov["delivered"] == 1
        recovered = notification_coordinator.get_notification(rec_ok.notification_id, "FAC_1")
        assert recovered is not None
        assert recovered.delivery_status == "DELIVERED"
        assert recovered.verified_at is not None

    def test_booking_service_auto_confirm_reschedule_rollback_and_local_mode(self, p4_env, monkeypatch):
        monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a, **_kw: (True, "ok"))
        now = datetime.datetime(2030, 5, 5, 10, 0, tzinfo=_IST)

        # 1. proposal_only=True creates PROPOSED, supports local reschedule while unconfirmed
        prop = booking_service.propose_booking(
            _stu_identity(),
            booking_type=BookingType.FACULTY_APPOINTMENT,
            title="Proposal Draft",
            start_at_iso="2030-05-06T09:30:00+05:30",
            end_at_iso="2030-05-06T10:00:00+05:30",
            host_query="FAC_1",
            proposal_only=True,
            check_google_conflicts=False,
            now=now,
        )
        assert prop.status == BookingStatus.PROPOSED

        moved_prop = booking_service.reschedule_booking(
            _stu_identity(),
            prop.booking_id,
            new_start_at_iso="2030-05-06T10:00:00+05:30",
            new_end_at_iso="2030-05-06T10:30:00+05:30",
            sync_to_google=False,
            check_google_conflicts=False,
            now=now,
        )
        assert moved_prop.status == BookingStatus.PENDING_CONFIRMATION

        # 2. confirm with sync_to_google=False sets local_only
        local_conf = booking_service.confirm_booking(
            _fac_identity(),
            moved_prop.booking_id,
            sync_to_google=False,
            check_google_conflicts=False,
            now=now,
        )
        assert local_conf.status == BookingStatus.CONFIRMED
        assert local_conf.verification_status == "local_only"

        # 3. Auto-confirm office hours when explicitly enabled on rule + Google write owner available
        _cale_phas_book_conc__link("FAC_1", scope=token_vault.SCOPE_EVENTS)
        booking_store.upsert_faculty_rule(
            "FAC_1",
            AvailabilityRuleUpdate(
                rule_id="auto_oh_rule",
                rule_kind="recurring_office_hours",
                day_of_week=0,
                start_time="14:00",
                end_time="16:00",
                auto_confirm_office_hours=True,
            ),
        )
        monkeypatch.setattr(
            writer,
            "create_single_event",
            lambda *_a, **_kw: {"status": "created", "id": "g_auto_1", "calendar_id": "primary", "etag": '"ea1"'},
        )
        monkeypatch.setattr(
            writer,
            "verify_single_event",
            lambda *_a, **_kw: {
                "id": "g_auto_1",
                "etag": '"ea1"',
                "start": "2030-05-06T14:00:00+05:30",
                "end": "2030-05-06T14:30:00+05:30",
            },
        )
        auto_conf = booking_service.propose_booking(
            _stu_identity(),
            booking_type=BookingType.OFFICE_HOURS,
            title="Auto Office Hours",
            start_at_iso="2030-05-06T14:00:00+05:30",
            end_at_iso="2030-05-06T14:30:00+05:30",
            host_query="FAC_1",
            participants=[{"participant_erp_id": "220000102", "participant_role": "optional"}],
            now=now,
        )
        assert auto_conf.status == BookingStatus.CONFIRMED
        assert auto_conf.verification_status == "verified"

        # 4. Reschedule failure rolls back to CONFIRMED with original times intact
        monkeypatch.setattr(writer, "patch_single_event", Mock(side_effect=writer.CalendarWriteError("Patch failed")))
        with pytest.raises(booking_service.BookingExecutionError) as err_patch:
            booking_service.reschedule_booking(
                _fac_identity(),
                auto_conf.booking_id,
                new_start_at_iso="2030-05-06T14:30:00+05:30",
                new_end_at_iso="2030-05-06T15:00:00+05:30",
                now=now,
            )
        assert err_patch.value.booking is not None
        assert err_patch.value.booking.status == BookingStatus.CONFIRMED
        assert "2030-05-06T08:30:00" in err_patch.value.booking.start_at

        # 5. list_bookings_for_user & no_write_scope failure
        fac_list = booking_service.list_bookings_for_user(_fac_identity(), status=BookingStatus.CONFIRMED)
        assert len(fac_list) == 2

        # Unlinked user cannot confirm synced booking
        booking_no_scope = booking_service.propose_booking(
            _stu_identity("220000102"),
            booking_type=BookingType.GROUP_MEETING,
            title="No Scope Confirm",
            start_at_iso="2030-05-07T11:00:00+05:30",
            end_at_iso="2030-05-07T11:30:00+05:30",
            participants=["220000101"],
            check_google_conflicts=False,
            now=now,
        )
        with pytest.raises(booking_service.BookingExecutionError) as no_scope_err:
            booking_service.confirm_booking(_stu_identity("220000102"), booking_no_scope.booking_id, now=now)
        assert no_scope_err.value.reason == "no_write_scope"
        assert no_scope_err.value.booking is not None and no_scope_err.value.booking.status == BookingStatus.FAILED

        # 6. Expired proposal auto-expires on confirm attempt
        _, exp_rec = booking_store.create_appointment_record(
            booking_type=BookingType.GROUP_MEETING,
            organizer_erp_id="220000101",
            host_erp_id=None,
            title="Expired Slot",
            start_at_iso="2030-05-08T15:00:00+05:30",
            end_at_iso="2030-05-08T15:30:00+05:30",
            participants=[{"participant_erp_id": "220000101", "participant_role": "organizer"}],
            initial_status=BookingStatus.PENDING_CONFIRMATION,
            expires_at_iso="2020-01-01T00:00:00+00:00",
        )
        with pytest.raises(booking_store.BookingStateError):
            booking_service.confirm_booking(_stu_identity(), exp_rec.booking_id, check_google_conflicts=False, now=now)
        assert booking_store.get_appointment(exp_rec.booking_id, "220000101").status == BookingStatus.EXPIRED

    def test_shared_events_department_cohort_updates_and_errors(self, p4_env, monkeypatch):
        # Student allowed to create cohort peer club meeting
        club_ev = shared_events_service.create_shared_event(
            _stu_identity("220000101"),
            title="Robotics Club Coding Sprint",
            start_at_iso="2030-05-12T16:00:00+05:30",
            end_at_iso="2030-05-12T17:30:00+05:30",
            event_type="club_meeting",
            visibility_scope="cohort",
            department="CSE",
            target_year=3,
            target_sem=6,
            target_sec="A",
            invited_erp_ids=["220000102"],
        )
        assert club_ev.visibility_scope == "cohort"

        # Matching cohort peer can see it; different section/year cannot
        assert any(e.event_id == club_ev.event_id for e in shared_events_service.list_shared_events(_stu_identity("220000102")))
        other_cohort = {"erp_id": "220000999", "role": "student", "dept": "CSE", "year": 2, "sem": 4, "sec": "B"}
        assert not any(e.event_id == club_ev.event_id for e in shared_events_service.list_shared_events(other_cohort))

        # Student cannot widen visibility on update; non-organizer cannot update or cancel
        with pytest.raises(booking_store.BookingForbiddenError):
            shared_events_service.update_shared_event(_stu_identity("220000101"), club_ev.event_id, {"visibility_scope": "university"})
        with pytest.raises(booking_store.BookingForbiddenError):
            shared_events_service.update_shared_event(_stu_identity("220000102"), club_ev.event_id, {"title": "Hijack"})
        with pytest.raises(booking_store.BookingForbiddenError):
            shared_events_service.cancel_shared_event(_stu_identity("220000102"), club_ev.event_id)

        updated_ev = shared_events_service.update_shared_event(
            _stu_identity("220000101"),
            club_ev.event_id,
            {"title": "Robotics Club Sprint v2", "location": "Lab 101"},
        )
        assert updated_ev.status == "UPDATED"
        assert updated_ev.location == "Lab 101"

        # Department event filtering
        dept_ev = shared_events_service.create_shared_event(
            _fac_identity(),
            title="CSE Department Townhall",
            start_at_iso="2030-05-13T14:00:00+05:30",
            end_at_iso="2030-05-13T15:00:00+05:30",
            event_type="academic_event",
            visibility_scope="department",
            department="CSE",
        )
        ict_stu = {"erp_id": "220000888", "role": "student", "dept": "ICT"}
        assert not any(e.event_id == dept_ev.event_id for e in shared_events_service.list_shared_events(ict_stu))
        got = shared_events_service.get_shared_event(_stu_identity("220000101"), dept_ev.event_id, check_conflicts=False)
        assert got.event_id == dept_ev.event_id

        # Invalid RSVP status rejected; GCal write error during RSVP degrades gracefully
        with pytest.raises(booking_store.BookingStoreError):
            shared_events_service.rsvp_shared_event(_stu_identity("220000101"), dept_ev.event_id, "maybe")
        _cale_phas_book_conc__link("220000101", scope=token_vault.SCOPE_EVENTS)
        monkeypatch.setattr(writer, "create_single_event", Mock(side_effect=RuntimeError("Transient GCal error")))
        rsvp_res = shared_events_service.rsvp_shared_event(_stu_identity("220000101"), dept_ev.event_id, "going")
        assert rsvp_res.rsvp_status == "going"
        assert rsvp_res.google_event_id is None

    def test_notification_coordinator_edges_and_push_exceptions(self, p4_env, monkeypatch):
        with pytest.raises(ValueError):
            notification_coordinator.notify_user("", kind="k", title="t", body="b")

        _, no_push = notification_coordinator.notify_user(
            "220000101",
            kind="info_only",
            title="Silent Note",
            body="No push requested",
            idempotency_key="ntf-silent-1",
            send_push=False,
        )
        assert no_push.delivery_status == "IN_APP_ONLY"

        monkeypatch.setattr(
            notification_coordinator,
            "_get_push_subscriptions_for_user",
            lambda _erp: [{"endpoint": "https://push.example/err"}],
        )
        monkeypatch.setattr(notifier, "send_push", Mock(side_effect=RuntimeError("Socket timeout")))
        _, exc_rec = notification_coordinator.notify_user(
            "220000101",
            kind="push_err",
            title="Err Push",
            body="Should schedule retry on exception",
            idempotency_key="ntf-exc-1",
        )
        assert exc_rec.delivery_status == "RETRYING"
        assert "Socket timeout" in (exc_rec.last_error or "")

        unread = notification_coordinator.list_notifications("220000101", unread_only=True)
        assert len(unread) >= 2
        marked = notification_coordinator.mark_all_read("220000101")
        assert marked >= 2
        assert notification_coordinator.list_notifications("220000101", unread_only=True) == []

        # Empty erp_id safe returns & PG push subscription query coverage
        assert notification_coordinator.list_notifications("") == []
        assert notification_coordinator.get_notification("ntf_x", "") is None
        assert notification_coordinator.mark_read("ntf_x", "") is None
        assert notification_coordinator.mark_all_read("") == 0

        # Empty erp_id safe returns
        assert notification_coordinator.list_notifications("") == []
        assert notification_coordinator.get_notification("ntf_x", "") is None
        assert notification_coordinator.mark_read("ntf_x", "") is None
        assert notification_coordinator.mark_all_read("") == 0

        # Extra branch coverage for shared_events_service PG access_control & profile fallback
        import access_control

        monkeypatch.setattr(shared_events_service.token_vault, "uses_postgres", lambda: True)
        monkeypatch.setattr(access_control, "resolve_effective_role", lambda _id: "faculty_coord")
        uid, eff_role, dept, yr, sem, sec, _ = shared_events_service._caller_context({"erp_id": "FAC_PG", "role": "faculty"})
        assert eff_role == "faculty_coord"
        monkeypatch.setattr(access_control, "resolve_effective_role", lambda _id: "guest")
        with pytest.raises(booking_store.BookingForbiddenError):
            shared_events_service._caller_context({"erp_id": "FAC_PG", "role": "faculty"})
        monkeypatch.setattr(shared_events_service.token_vault, "uses_postgres", lambda: False)

        monkeypatch.setattr(
            service,
            "get_effective_timetable",
            lambda _id: {"profile": {"dept": "ECE", "current_year": 2, "current_sem": 4, "current_sec": "B"}, "timetable": []},
        )
        _, s_role, s_dept, s_yr, s_sem, s_sec, _ = shared_events_service._caller_context({"erp_id": "220000777", "role": "student"})
        assert (s_dept, s_yr, s_sem, s_sec) == ("ECE", 2, 4, "B")

        with pytest.raises(booking_store.BookingForbiddenError):
            shared_events_service._caller_context({"erp_id": "G1", "role": "guest"})

        # Student event_type rejection even with invite_only; organizer sync fail; student update academic_event rejected
        with pytest.raises(booking_store.BookingForbiddenError):
            shared_events_service.create_shared_event(
                _stu_identity("220000101"),
                title="Illegal Official Event",
                start_at_iso="2030-05-14T10:00:00+05:30",
                end_at_iso="2030-05-14T11:00:00+05:30",
                event_type="academic_event",
                visibility_scope="invite_only",
            )
        with pytest.raises(booking_store.BookingStoreError):
            shared_events_service.create_shared_event(
                _fac_identity(),
                title="Inverted Time",
                start_at_iso="2030-05-14T12:00:00+05:30",
                end_at_iso="2030-05-14T11:00:00+05:30",
                event_type="seminar",
            )
        _cale_phas_book_conc__link("FAC_1", scope=token_vault.SCOPE_EVENTS)
        monkeypatch.setattr(writer, "create_single_event", Mock(side_effect=RuntimeError("Organizer sync failed")))
        ev_sync_fail = shared_events_service.create_shared_event(
            _fac_identity(),
            title="Cohort Check Event",
            start_at_iso="2030-05-14T10:00:00+05:30",
            end_at_iso="2030-05-14T11:00:00+05:30",
            event_type="seminar",
            visibility_scope="cohort",
            department="CSE",
            target_year=3,
            target_sem=6,
            target_sec="A",
            invited_erp_ids=["", "FAC_1"],
            sync_to_organizer_google=True,
        )
        assert ev_sync_fail.google_event_id is None
        # Cohort mismatches (wrong dept / year / sem / sec) + matching student
        assert not any(e.event_id == ev_sync_fail.event_id for e in shared_events_service.list_shared_events({"erp_id": "S_W1", "role": "student", "dept": "ECE", "year": 3, "sem": 6, "sec": "A"}))
        assert not any(e.event_id == ev_sync_fail.event_id for e in shared_events_service.list_shared_events({"erp_id": "S_W2", "role": "student", "dept": "CSE", "year": 3, "sem": 5, "sec": "A"}))
        assert not any(e.event_id == ev_sync_fail.event_id for e in shared_events_service.list_shared_events({"erp_id": "S_W3", "role": "student", "dept": "CSE", "year": 3, "sem": 6, "sec": "Z"}))
        assert any(e.event_id == ev_sync_fail.event_id for e in shared_events_service.list_shared_events({"erp_id": "220000101", "role": "student", "dept": "CSE", "year": 3, "sem": 6, "sec": "A"}))
        assert shared_events_service._annotate_viewer_conflicts([], uid="220000101", eff_role="student", dept="CSE", name="S", include_google_calendar=False) == []

        peer_ev = shared_events_service.create_shared_event(
            _stu_identity("220000101"),
            title="Peer Meetup",
            start_at_iso="2030-05-14T15:00:00",
            end_at_iso="2030-05-14T16:00:00",
            event_type="student_group",
            visibility_scope="invite_only",
        )
        with pytest.raises(booking_store.BookingForbiddenError):
            shared_events_service.update_shared_event(_stu_identity("220000101"), peer_ev.event_id, {"event_type": "academic_event"})
        booking_store.update_shared_event_record(peer_ev.event_id, {"google_event_id": "g_peer_1"})
        monkeypatch.setattr(writer, "delete_single_event", Mock(side_effect=RuntimeError("Delete transient error")))
        _cale_phas_book_conc__link("220000101", scope=token_vault.SCOPE_EVENTS)
        assert shared_events_service.cancel_shared_event(_stu_identity("220000101"), peer_ev.event_id).status == "CANCELLED"
        assert shared_events_service.rsvp_shared_event(_stu_identity("220000101"), ev_sync_fail.event_id, "declined").rsvp_status == "declined"

        # Booking store edge coverage: validation, bad ids/revs, missing rows, CONFIRMING guard, 23P01 detection
        assert booking_store._parse_dt(None) is None
        assert booking_store._parse_dt("bad") is None
        assert booking_store._parse_dt("2030-05-01T10:00:00").tzinfo == datetime.timezone.utc
        assert booking_store._to_utc_iso("2030-05-01T10:00:00").endswith("+00:00")
        assert booking_store._to_utc_iso(datetime.datetime(2030, 5, 1, 10, 0)).endswith("+00:00")
        assert booking_store._to_iso_str(None) is None
        assert booking_store._to_iso_str(datetime.date(2030, 5, 1)) == "2030-05-01"
        assert booking_store._parse_json_col(None, {}) == {}
        assert booking_store._parse_json_col('{"a": 1}', {}) == {"a": 1}
        assert booking_store._parse_json_col("not-json", {"d": 1}) == {"d": 1}
        assert booking_store.get_booking_policy("nonexistent:scope") is None
        assert booking_store.list_faculty_rules("") == []
        assert booking_store.list_faculty_rules("FAC_1", active_only=False) == []
        booking_store.upsert_faculty_rule(
            "FAC_1",
            AvailabilityRuleUpdate(
                rule_id="auto_oh_rule",
                rule_kind="recurring_office_hours",
                day_of_week=0,
                start_time="14:00",
                end_time="15:00",
            ),
        )
        assert len(booking_store.list_faculty_rules("FAC_1", active_only=False)) == 1
        with pytest.raises(booking_store.BookingForbiddenError):
            booking_store.upsert_faculty_rule("FAC_OTHER", AvailabilityRuleUpdate(rule_id="auto_oh_rule", rule_kind="one_time_available", specific_date="2030-05-01", start_time="10:00", end_time="11:00"))
        with pytest.raises(booking_store.BookingStoreError):
            booking_store.replace_faculty_rules("", [])
        with pytest.raises(booking_store.BookingStoreError):
            booking_store.upsert_faculty_rule("", AvailabilityRuleUpdate(rule_kind="one_time_available", specific_date="2030-05-01", start_time="10:00", end_time="11:00"))
        with pytest.raises(booking_store.BookingNotFoundError):
            booking_store.delete_faculty_rule("FAC_1", "missing_rule")
        assert booking_store.delete_faculty_rule("", "x") is False
        assert booking_store.list_appointments_for_user("") == []
        assert booking_store.list_active_bookings_for_participants([], "2030-05-01T00:00:00Z", "2030-05-02T00:00:00Z") == {}
        assert booking_store.get_appointment_by_idempotency_key("", "220000101") is None
        assert booking_store.get_appointment_by_idempotency_key("missing-key", "220000101") is None
        with pytest.raises(booking_store.BookingNotFoundError):
            booking_store.get_appointment("bkg_missing", "220000101")
        with pytest.raises(booking_store.BookingStoreError):
            booking_store.create_appointment_record(
                booking_type=BookingType.GROUP_MEETING,
                organizer_erp_id="220000101",
                host_erp_id=None,
                title="Inverted",
                start_at_iso="2030-05-01T12:00:00Z",
                end_at_iso="2030-05-01T11:00:00Z",
                participants=[{"participant_erp_id": "220000101"}],
            )
        with pytest.raises(booking_store.BookingNotFoundError):
            booking_store.get_shared_event_record("missing_event")
        with pytest.raises(booking_store.BookingNotFoundError):
            booking_store.update_shared_event_record("missing_event", {"title": "X"})

        _, test_lock_bkg = booking_store.create_appointment_record(
            booking_type=BookingType.GROUP_MEETING,
            organizer_erp_id="220000101",
            host_erp_id=None,
            title="Lock State Coverage",
            start_at_iso="2030-05-20T10:00:00Z",
            end_at_iso="2030-05-20T10:30:00Z",
            participants=[{"participant_erp_id": "220000101", "participant_role": "organizer"}],
            initial_status=BookingStatus.PENDING_CONFIRMATION,
        )
        with pytest.raises(booking_store.BookingStoreError):
            booking_store.begin_booking_transition(
                test_lock_bkg.booking_id,
                "220000101",
                new_start_at_iso="2030-05-20T12:00:00Z",
                new_end_at_iso="2030-05-20T11:00:00Z",
            )
        booking_store.begin_booking_transition(test_lock_bkg.booking_id, "220000101", target_status=BookingStatus.CONFIRMING)
        with pytest.raises(booking_store.BookingStateError):
            booking_store.begin_booking_transition(test_lock_bkg.booking_id, "220000101", target_status=BookingStatus.CONFIRMING)
        with pytest.raises(booking_store.BookingStateError):
            booking_store.finalize_booking_state(
                test_lock_bkg.booking_id,
                "220000101",
                action="bad_rev",
                new_status=BookingStatus.FAILED,
                expected_revision=999,
            )
        with pytest.raises(booking_store.BookingStoreError):
            booking_store.finalize_booking_state(
                test_lock_bkg.booking_id,
                "220000101",
                action="bad_end",
                new_status=BookingStatus.CONFIRMED,
                start_at_iso="2030-05-20T12:00:00Z",
                end_at_iso="2030-05-20T11:00:00Z",
            )
        booking_store.finalize_booking_state(
            test_lock_bkg.booking_id,
            "220000101",
            action="cleanup",
            new_status=BookingStatus.CANCELLED,
        )

        class _FakePgExc(Exception):
            pgcode = "23P01"

        assert booking_store._is_pg_exclusion_violation(_FakePgExc("excl")) is True
        assert booking_store._is_pg_exclusion_violation(ValueError("x")) is False

        # Booking service additional branches: naive/bad timestamps, guest denial, cancel edge cases, reschedule mismatch
        assert booking_service._now_utc(datetime.datetime(2030, 5, 1, 10, 0)).tzinfo == datetime.timezone.utc
        with pytest.raises(booking_store.BookingStoreError):
            booking_service._parse_utc("")
        with pytest.raises(booking_store.BookingStoreError):
            booking_service._parse_utc("not-a-timestamp")
        with pytest.raises(booking_store.BookingForbiddenError):
            booking_service._actor_erp_and_role({"erp_id": "G", "role": "guest"})

        monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a, **_kw: (True, "ok"))
        booking_store.upsert_faculty_rule(
            "FAC_1",
            AvailabilityRuleUpdate(
                rule_id="one_time_rule_cfg",
                rule_kind="one_time_available",
                specific_date="2030-05-15",
                start_time="10:00",
                end_time="12:00",
                min_notice_minutes=10,
                max_horizon_days=45,
                buffer_minutes=0,
                effective_from="2030-05-01",
                effective_until="2030-05-30",
            ),
        )
        now_cfg = datetime.datetime(2030, 5, 14, 10, 0, tzinfo=_IST)
        _cale_phas_book_conc__link("FAC_1", scope=token_vault.SCOPE_EVENTS)
        monkeypatch.setattr(writer, "create_single_event", lambda *_a, **_kw: {"status": "created", "id": "g_cfg_1", "calendar_id": "primary", "etag": '"ec1"'})
        monkeypatch.setattr(writer, "verify_single_event", lambda *_a, **_kw: {"id": "g_cfg_1", "etag": '"ec1"', "start": "2030-05-15T10:00:00+05:30", "end": "2030-05-15T10:30:00+05:30"})
        cfg_bkg = booking_service.propose_booking(
            _fac_identity(),
            booking_type=BookingType.ADVISING,
            title="Configured Window Slot",
            start_at_iso="2030-05-15T10:00:00+05:30",
            end_at_iso="2030-05-15T10:30:00+05:30",
            participants=["220000101"],
            check_google_conflicts=False,
            now=now_cfg,
        )
        cfg_conf = booking_service.confirm_booking(_fac_identity(), cfg_bkg.booking_id, check_google_conflicts=False, now=now_cfg)

        # Reschedule verification mismatch transitions to FAILED
        monkeypatch.setattr(writer, "patch_single_event", lambda *_a, **_kw: {"status": "updated", "id": "g_cfg_1", "etag": '"ec2"'})
        monkeypatch.setattr(writer, "verify_single_event", lambda *_a, **_kw: None)
        with pytest.raises(booking_service.BookingExecutionError) as mm_err:
            booking_service.reschedule_booking(
                _fac_identity(),
                cfg_conf.booking_id,
                new_start_at_iso="2030-05-15T11:00:00+05:30",
                new_end_at_iso="2030-05-15T11:30:00+05:30",
                check_google_conflicts=False,
                now=now_cfg,
            )
        assert mm_err.value.reason == "verification_mismatch"

        # Retry confirm after reschedule mismatch then cancel even when Google delete throws (warns gracefully!)
        monkeypatch.setattr(writer, "verify_single_event", lambda *_a, **_kw: {"id": "g_cfg_1", "etag": '"ec2"', "start": "2030-05-15T11:00:00+05:30", "end": "2030-05-15T11:30:00+05:30"})
        reconf = booking_service.confirm_booking(_fac_identity(), cfg_conf.booking_id, check_google_conflicts=False, now=now_cfg)
        monkeypatch.setattr(writer, "delete_single_event", Mock(side_effect=RuntimeError("GCal 500 on delete")))
        cancelled_warn = booking_service.cancel_booking(_fac_identity(), reconf.booking_id, reason="Warn cleanup", now=now_cfg)
        assert cancelled_warn.status == BookingStatus.CANCELLED
        assert cancelled_warn.warnings
        with pytest.raises(booking_store.BookingStateError):
            booking_service.cancel_booking(_fac_identity(), reconf.booking_id, now=now_cfg)
        with pytest.raises(booking_store.BookingStateError):
            booking_service.reschedule_booking(_fac_identity(), reconf.booking_id, new_start_at_iso="2030-05-15T11:30:00+05:30", new_end_at_iso="2030-05-15T12:00:00+05:30", now=now_cfg)

        # Extra policy & validation paths on booking_service
        with pytest.raises(booking_store.BookingStoreError):
            booking_service.propose_booking(
                _stu_identity(),
                booking_type=BookingType.FACULTY_APPOINTMENT,
                title="   ",
                start_at_iso="2030-05-15T10:00:00+05:30",
                end_at_iso="2030-05-15T10:30:00+05:30",
                host_query="FAC_1",
            )
        with pytest.raises(booking_store.BookingStoreError):
            booking_service.propose_booking(
                _stu_identity(),
                booking_type=BookingType.FACULTY_APPOINTMENT,
                title="Missing Host",
                start_at_iso="2030-05-15T10:00:00+05:30",
                end_at_iso="2030-05-15T10:30:00+05:30",
            )
        with pytest.raises(booking_store.BookingStoreError):
            booking_service.propose_booking(
                _fac_identity(),
                booking_type=BookingType.ADVISING,
                title="Short Duration",
                start_at_iso="2030-05-15T10:00:00+05:30",
                end_at_iso="2030-05-15T10:05:00+05:30",
                now=now_cfg,
            )
        booking_store.upsert_booking_policy(
            scope_type="university",
            scope_id="default",
            patch=BookingPolicyUpdate(allowed_booking_types=[BookingType.FACULTY_APPOINTMENT, BookingType.OFFICE_HOURS, BookingType.ADVISING]),
            updated_by_erp_id="ADMIN_1",
        )
        with pytest.raises(booking_store.BookingForbiddenError):
            booking_service.propose_booking(
                _stu_identity(),
                booking_type=BookingType.GROUP_MEETING,
                title="Disabled Type",
                start_at_iso="2030-05-15T10:00:00+05:30",
                end_at_iso="2030-05-15T10:30:00+05:30",
                now=now_cfg,
            )

    def test_notification_pg_subscription_query(self, p4_env, monkeypatch):
        import db.connection as db_conn

        assert notification_coordinator._get_push_subscriptions_for_user("220000101") == []
        monkeypatch.setattr(notification_coordinator.token_vault, "uses_postgres", lambda: True)
        monkeypatch.setattr(db_conn, "query", lambda *_a, **_kw: [{"id": 1, "endpoint": "https://pg.push"}])
        assert len(notification_coordinator._get_push_subscriptions_for_user("220000101")) == 1
        monkeypatch.setattr(db_conn, "query", Mock(side_effect=RuntimeError("PG query failed")))
        assert notification_coordinator._get_push_subscriptions_for_user("220000101") == []

    def test_booking_store_and_service_remaining_edge_branches(self, p4_env, monkeypatch):
        from pipeline.timetable import availability_service
        from pipeline.timetable.booking_schemas import OpaqueBusySpan, ParticipantAvailability

        # Access & transition edge errors on booking_store
        created1, appt1 = booking_store.create_appointment_record(
            booking_type=BookingType.GROUP_MEETING,
            organizer_erp_id="220000101",
            host_erp_id=None,
            title="Idem Direct Test",
            start_at_iso="2030-06-01T10:00:00Z",
            end_at_iso="2030-06-01T10:30:00Z",
            participants=[{"participant_erp_id": "220000101", "participant_role": "organizer"}],
            idempotency_key="direct-idem-key",
        )
        assert created1 is True
        created2, appt2 = booking_store.create_appointment_record(
            booking_type=BookingType.GROUP_MEETING,
            organizer_erp_id="220000101",
            host_erp_id=None,
            title="Idem Direct Test",
            start_at_iso="2030-06-01T10:00:00Z",
            end_at_iso="2030-06-01T10:30:00Z",
            participants=[{"participant_erp_id": "220000101", "participant_role": "organizer"}],
            idempotency_key="direct-idem-key",
        )
        assert created2 is False and appt2.booking_id == appt1.booking_id

        with pytest.raises(booking_store.BookingForbiddenError):
            booking_store._assert_actor_access(appt1, "")
        with pytest.raises(booking_store.BookingForbiddenError):
            booking_store._assert_actor_access(appt1, "220000102", require_manager=True)

        # list_shared_event_records(include_cancelled=True), RSVP update, update_shared_event_record datetimes
        ev_up = shared_events_service.create_shared_event(
            _fac_identity(),
            title="Update Date Event",
            start_at_iso="2030-06-02T10:00:00+05:30",
            end_at_iso="2030-06-02T11:00:00+05:30",
            event_type="seminar",
        )
        booking_store.upsert_shared_event_rsvp(ev_up.event_id, "220000101", "going")
        booking_store.upsert_shared_event_rsvp(ev_up.event_id, "220000102", "interested")
        updated_s = booking_store.update_shared_event_record(
            ev_up.event_id,
            {
                "start_at": "2030-06-02T11:00:00+05:30",
                "end_at": "2030-06-02T12:00:00+05:30",
                "status": "CANCELLED",
            },
        )
        assert updated_s.status == "CANCELLED"
        all_evs = booking_store.list_shared_event_records(viewer_erp_id="220000101", include_cancelled=True)
        hit = next(e for e in all_evs if e.event_id == ev_up.event_id)
        assert hit.going_count == 1 and hit.interested_count == 1 and hit.my_rsvp == "going"

        # booking_service: _resolve_effective_policy date/unavailable skips, tentative & email backfill, no_write_scope on reschedule
        monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda *_a, **_kw: (True, "ok"))
        booking_store.replace_faculty_rules(
            "FAC_1",
            [
                AvailabilityRuleUpdate(rule_kind="unavailable_block", specific_date="2030-06-03", start_time="09:00", end_time="10:00"),
                AvailabilityRuleUpdate(rule_kind="recurring_office_hours", day_of_week=0, start_time="10:00", end_time="11:00", effective_from="2030-07-01"),
                AvailabilityRuleUpdate(rule_kind="recurring_office_hours", day_of_week=0, start_time="10:00", end_time="11:00", effective_until="2020-01-01"),
                AvailabilityRuleUpdate(rule_kind="one_time_available", specific_date="2030-06-10", start_time="10:00", end_time="11:00"),
                AvailabilityRuleUpdate(rule_kind="recurring_office_hours", day_of_week=2, start_time="10:00", end_time="11:00"),
                AvailabilityRuleUpdate(rule_kind="recurring_office_hours", day_of_week=0, start_time="15:00", end_time="16:00"),
            ],
        )
        eff_p = booking_service._resolve_effective_policy(
            BookingType.OFFICE_HOURS,
            host_erp_id="FAC_1",
            host_department="CSE",
            start_utc=booking_service._parse_utc("2030-06-03T10:00:00+05:30"),
        )
        assert eff_p.timezone == "Asia/Kolkata"

        # Tentative conflict & warning dedup on _check_slot_conflicts
        monkeypatch.setattr(
            availability_service,
            "get_participant_availability",
            lambda part, *_a, **_kw: ParticipantAvailability(
                erp_id=part.erp_id,
                role=part.role,
                calendar_source_status="not_connected",
                completeness="calendar_unlinked",
                busy_spans=[
                    OpaqueBusySpan(
                        start_utc="2030-06-03T04:30:00+00:00",
                        end_utc="2030-06-03T05:00:00+00:00",
                        availability_state="tentative",
                    )
                ],
                warnings=["Partial availability check"],
            ),
        )
        w_ok, _ = booking_service._check_slot_conflicts(
            [DirectoryParticipant(erp_id="FAC_1", role="faculty", display_name="F")],
            start_utc=booking_service._parse_utc("2030-06-03T04:30:00+00:00"),
            end_utc=booking_service._parse_utc("2030-06-03T05:00:00+00:00"),
            buffer_minutes=0,
            include_google_calendar=False,
            allow_tentative=True,
        )
        assert w_ok == ["Partial availability check"]
        with pytest.raises(booking_store.BookingConflictError):
            booking_service._check_slot_conflicts(
                [DirectoryParticipant(erp_id="FAC_1", role="faculty", display_name="F")],
                start_utc=booking_service._parse_utc("2030-06-03T04:30:00+00:00"),
                end_utc=booking_service._parse_utc("2030-06-03T05:00:00+00:00"),
                buffer_minutes=0,
                include_google_calendar=False,
                allow_tentative=False,
            )

        # Retry confirm where google_event_id already present and existing event check fails -> falls back to create_single_event!
        _cale_phas_book_conc__link("FAC_1", scope=token_vault.SCOPE_EVENTS)
        monkeypatch.setattr(writer, "create_single_event", lambda *_a, **_kw: {"status": "created", "id": "g_recreate", "calendar_id": "primary", "etag": '"r1"'})
        monkeypatch.setattr(writer, "verify_single_event", lambda *_a, **_kw: None)
        _, pre_failed = booking_store.create_appointment_record(
            booking_type=BookingType.GROUP_MEETING,
            organizer_erp_id="FAC_1",
            host_erp_id="FAC_1",
            title="Existing GID Retry",
            start_at_iso="2030-06-04T10:00:00+05:30",
            end_at_iso="2030-06-04T10:30:00+05:30",
            participants=[{"participant_erp_id": "FAC_1", "participant_role": "organizer", "participant_email": "alan@dau.ac.in"}],
            initial_status=BookingStatus.PENDING_CONFIRMATION,
        )
        booking_store.finalize_booking_state(
            pre_failed.booking_id,
            "FAC_1",
            action="mark_failed_gid",
            new_status=BookingStatus.FAILED,
            google_event_id="g_stale_gid",
            google_calendar_id="primary",
        )
        # First verify_single_event -> None (old stale GID gone), then second verify_single_event (after create_single_event) succeeds!
        seq = iter([None, {"id": "g_recreate", "etag": '"r1"', "start": "2030-06-04T10:00:00+05:30", "end": "2030-06-04T10:30:00+05:30"}])
        monkeypatch.setattr(writer, "verify_single_event", lambda *_a, **_kw: next(seq))
        monkeypatch.setattr(
            availability_service,
            "get_participant_availability",
            lambda part, *_a, **_kw: ParticipantAvailability(erp_id=part.erp_id, role=part.role),
        )
        re_ok = booking_service.confirm_booking(_fac_identity(), pre_failed.booking_id, now=datetime.datetime(2030, 6, 3, 10, 0, tzinfo=_IST))
        assert re_ok.status == BookingStatus.CONFIRMED and re_ok.google_event_id == "g_recreate"

        # Reschedule when no calendar_write_owner exists and authorize returns False -> no_write_scope rollback
        booking_store.finalize_booking_state(
            re_ok.booking_id,
            "FAC_1",
            action="clear_owner",
            new_status=BookingStatus.CONFIRMED,
            write_owner_erp_id="",
        )
        with booking_store.token_vault._connect(immediate=True) as conn:
            conn.execute("UPDATE gcal_appointments SET calendar_write_owner_erp_id = NULL WHERE booking_id = ?", (re_ok.booking_id,))
        monkeypatch.setattr(writer, "authorize_booking_write_owner", lambda *_a, **_kw: {"authorized": False, "write_owner_erp_id": None})
        with pytest.raises(booking_service.BookingExecutionError) as r_err:
            booking_service.reschedule_booking(
                _fac_identity(),
                re_ok.booking_id,
                new_start_at_iso="2030-06-04T11:00:00+05:30",
                new_end_at_iso="2030-06-04T11:30:00+05:30",
                now=datetime.datetime(2030, 6, 3, 10, 0, tzinfo=_IST),
            )
        assert r_err.value.reason == "no_write_scope"
