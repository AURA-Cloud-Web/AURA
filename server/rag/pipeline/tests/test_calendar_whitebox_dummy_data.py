"""White-box testing suite for AURA calendar & timetable subsystems using dummy campus data.

Covers internal invariants, state transitions, interval math, RBAC/privacy isolation,
verification rollbacks, and FastAPI REST routes against an isolated SQLite vault DB
plus a stateful dummy campus dataset (students, faculty, master timetable, electives,
office-hour rules, bookings, goals, shared events, and simulated Google Calendar).
"""

from __future__ import annotations

import datetime
import uuid
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import jwt
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import ALGORITHM, INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER
from pipeline.google_calendar import client as gcal_client, reader as gcal_reader, token_vault, writer as gcal_writer
from pipeline.timetable import (
    availability_service,
    booking_service,
    booking_store,
    directory_service,
    goal_engine,
    goal_monitor,
    goal_store,
    preference_service,
    service as timetable_service,
    shared_events_service,
    slot_engine,
)
from pipeline.timetable.booking_schemas import (
    BookingStatus,
    BookingType,
    DirectoryParticipant,
    ParticipantRSVP,
)
from pipeline.timetable.goal_schemas import AutomationLevel, GoalStatus, MonitorJobRecord
from pipeline.timetable.planning_schemas import ConflictItem, ContextBundle, SlotSearchRequest

IST = ZoneInfo("Asia/Kolkata")
_JWT_SECRET = "whitebox-calendar-test-secret-key-at-least-32b"


def _future_weekday(target_weekday: int, *, weeks_ahead: int = 1) -> datetime.date:
    today = datetime.datetime.now(IST).date()
    delta = (target_weekday - today.weekday()) % 7
    if delta == 0:
        delta = 7
    return today + datetime.timedelta(days=delta + 7 * max(0, weeks_ahead - 1))


def _iso_ist(d: datetime.date, hhmm: str) -> str:
    hh, mm = (int(x) for x in hhmm.split(":"))
    return datetime.datetime.combine(d, datetime.time(hh, mm), tzinfo=IST).isoformat()


def _jwt_headers(
    erp_id: str,
    *,
    role: str,
    department: str = "ICT",
    year: int | None = None,
    sem: int | None = None,
    sec: str | None = None,
    lab: str | None = None,
) -> dict[str, str]:
    now = datetime.datetime.now(datetime.timezone.utc)
    payload: dict = {
        "erpId": erp_id,
        "role": role,
        "department": department,
        "email": f"{erp_id.lower()}@dau.ac.in",
        "fullName": f"Dummy {erp_id}",
        "iss": INTERNAL_JWT_ISSUER,
        "aud": INTERNAL_JWT_AUDIENCE,
        "iat": int(now.timestamp()),
        "exp": int((now + datetime.timedelta(minutes=20)).timestamp()),
    }
    if year is not None:
        payload["currentYear"] = year
    if sem is not None:
        payload["currentSem"] = sem
    if sec is not None:
        payload["currentSec"] = sec
    if lab is not None:
        payload["currentLabGroup"] = lab
    tok = jwt.encode(payload, _JWT_SECRET, algorithm=ALGORITHM)
    return {"Authorization": f"Bearer {tok}"}


class _DummyGoogleCalendarBackend:
    """Stateful in-memory Google Calendar store with fault-injection toggles."""

    def __init__(self, events_by_user: dict[str, list[dict]] | None = None):
        self.events_by_user: dict[str, list[dict]] = {
            k: [dict(e) for e in v] for k, v in (events_by_user or {}).items()
        }
        self.verify_should_fail: bool = False
        self.verify_time_skew_minutes: int = 0
        self.delete_calls: list[tuple[str, str]] = []
        self.patch_calls: list[tuple[str, str]] = []

    @staticmethod
    def _is_linked(erp_id: str) -> bool:
        try:
            return token_vault.get_tokens(erp_id) is not None
        except token_vault.CalendarNotLinked:
            return False

    def list_events(self, erp_id: str, start_dt, end_dt, *, calendar_ids=None):
        if not self._is_linked(erp_id):
            return {
                "status": "not_connected",
                "events": [],
                "calendars_checked": [],
                "warnings": ["Google Calendar is not connected."],
            }
        return {
            "status": "ok",
            "events": [dict(e) for e in self.events_by_user.get(erp_id, []) if e.get("status") != "cancelled"],
            "calendars_checked": ["primary"],
            "warnings": [],
        }

    def list_free_busy_normalized(self, erp_id: str, start_dt, end_dt, *, calendar_ids=None):
        if not self._is_linked(erp_id):
            return {
                "status": "not_connected",
                "busy": [],
                "completeness": "calendar_unlinked",
                "calendars_checked": [],
                "warnings": ["Google Calendar is not connected."],
            }
        tz = IST
        busy = []
        for ev in self.events_by_user.get(erp_id, []):
            if ev.get("status") == "cancelled" or ev.get("transparency") == "transparent":
                continue
            span = slot_engine._parse_event_span(ev, tz, start_dt.astimezone(tz), end_dt.astimezone(tz))
            if span is None:
                continue
            busy.append({"start": span[0].isoformat(), "end": span[1].isoformat(), "availability_state": "busy"})
        return {
            "status": "ok",
            "busy": busy,
            "completeness": "complete",
            "calendars_checked": ["primary"],
            "warnings": [],
        }

    def create_single_event(self, erp_id: str, **kw):
        ev_id = f"gcal_{uuid.uuid4().hex[:10]}"
        ev = {
            "id": ev_id,
            "summary": kw.get("summary", "Event"),
            "start": kw["start_iso"],
            "end": kw["end_iso"],
            "status": "confirmed",
            "calendar_id": kw.get("calendar_id", "primary"),
            "aura_kind": kw.get("aura_kind"),
        }
        self.events_by_user.setdefault(erp_id, []).append(ev)
        return dict(ev)

    def patch_single_event(self, erp_id: str, *, calendar_id="primary", event_id: str, start_iso=None, end_iso=None, summary=None, **_kw):
        self.patch_calls.append((erp_id, event_id))
        for ev in self.events_by_user.get(erp_id, []):
            if ev["id"] == event_id:
                if start_iso:
                    ev["start"] = start_iso
                if end_iso:
                    ev["end"] = end_iso
                if summary:
                    ev["summary"] = summary
                return dict(ev)
        raise RuntimeError(f"Event {event_id} missing")

    def delete_single_event(self, erp_id: str, *, calendar_id="primary", event_id: str, **_kw):
        self.delete_calls.append((erp_id, event_id))
        before = len(self.events_by_user.get(erp_id, []))
        self.events_by_user[erp_id] = [e for e in self.events_by_user.get(erp_id, []) if e["id"] != event_id]
        return {"deleted": len(self.events_by_user[erp_id]) < before}

    def verify_single_event(self, erp_id: str, *, calendar_id="primary", event_id: str):
        if self.verify_should_fail:
            return None
        for ev in self.events_by_user.get(erp_id, []):
            if ev["id"] == event_id:
                out = dict(ev)
                if self.verify_time_skew_minutes:
                    st = datetime.datetime.fromisoformat(out["start"]) + datetime.timedelta(
                        minutes=self.verify_time_skew_minutes
                    )
                    out["start"] = st.isoformat()
                return out
        return None


@pytest.fixture()
def dummy_campus(monkeypatch, tmp_path):
    """Build an isolated dummy campus dataset across timetable, vault, GCal, and REST routes."""
    vault_db = tmp_path / "whitebox_calendar.db"
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("INTERNAL_JWT_SECRET", _JWT_SECRET)
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "true")
    monkeypatch.setenv("AURA_SCHEDULER_ENABLED", "false")
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(vault_db))
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "wb-client-id")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "wb-client-sec")
    monkeypatch.setenv("GOOGLE_CALENDAR_REDIRECT_URI", "http://localhost:8000/calendar/callback")

    # Campus participants
    stu_a = DirectoryParticipant(
        erp_id="202401101", role="student", display_name="Aarav Patel", email="202401101@dau.ac.in", department="ICT", current_year=2, current_sem=4, current_sec="A"
    )
    stu_b = DirectoryParticipant(
        erp_id="202401102", role="student", display_name="Diya Shah", email="202401102@dau.ac.in", department="ICT", current_year=2, current_sem=4, current_sec="A"
    )
    stu_c = DirectoryParticipant(
        erp_id="202401201", role="student", display_name="Rohan Desai", email="202401201@dau.ac.in", department="MnC", current_year=3, current_sem=6, current_sec="B"
    )
    fac_mehta = DirectoryParticipant(
        erp_id="FAC101", role="faculty", display_name="Prof. Raj Mehta", email="fac101@dau.ac.in", department="ICT", faculty_initials="RM", courses_taught=["IT301", "IT314"]
    )
    fac_shah = DirectoryParticipant(
        erp_id="FAC202", role="faculty", display_name="Prof. Kavita Shah", email="fac202@dau.ac.in", department="ICT", faculty_initials="KS", courses_taught=["CS201"]
    )
    admin = DirectoryParticipant(
        erp_id="ADMIN01", role="admin", display_name="Campus Registrar", email="registrar@dau.ac.in", department="ADMIN"
    )
    directory = {p.erp_id: p for p in (stu_a, stu_b, stu_c, fac_mehta, fac_shah, admin)}

    # Link Google Calendar for STU_A, STU_B, FAC_MEHTA (keep STU_C & FAC_SHAH unlinked)
    for uid in ("202401101", "202401102", "FAC101"):
        token_vault.store_tokens(uid, f"acc_{uid}", f"ref_{uid}", "2030-01-01T00:00:00+00:00", token_vault.SCOPE_EVENTS)

    # Next Wednesday & Friday in the near horizon (>= 7 days out so min_notice always passes)
    wed = _future_weekday(2, weeks_ahead=2)
    thu = wed + datetime.timedelta(days=1)
    fri = wed + datetime.timedelta(days=2)

    # Dummy Google Calendar events
    gcal = _DummyGoogleCalendarBackend({
        "202401101": [
            {
                "id": "ev_all_day_holiday",
                "summary": "Cultural Fest Break",
                "start": {"date": thu.isoformat()},
                "end": {"date": (thu + datetime.timedelta(days=1)).isoformat()},  # exclusive end.date!
                "all_day": True,
                "status": "confirmed",
            },
            {
                "id": "ev_transparent_fyi",
                "summary": "Optional FYI Reminder",
                "start": _iso_ist(wed, "14:00"),
                "end": _iso_ist(wed, "15:00"),
                "transparency": "transparent",
                "status": "confirmed",
            },
            {
                "id": "ev_cancelled_sync",
                "summary": "Cancelled Lab",
                "start": _iso_ist(wed, "15:00"),
                "end": _iso_ist(wed, "16:00"),
                "status": "cancelled",
            },
            {
                "id": "ev_tt_dedup",
                "summary": "IT301 Operating Systems",
                "start": _iso_ist(wed, "09:00"),
                "end": _iso_ist(wed, "10:00"),
                "aura_slot_key": "slot_wed_it301",
                "status": "confirmed",
            },
            {
                "id": "ev_personal_dentist",
                "summary": "Private Dentist Appointment",
                "start": _iso_ist(fri, "11:00"),
                "end": _iso_ist(fri, "12:00"),
                "status": "confirmed",
            },
        ],
        "FAC101": [
            {
                "id": "fac_dept_review",
                "summary": "Confidential Tenure Panel",
                "start": _iso_ist(wed, "15:00"),
                "end": _iso_ist(wed, "15:30"),
                "status": "confirmed",
            }
        ],
    })

    monkeypatch.setattr(gcal_reader, "list_events_in_range", gcal.list_events)
    monkeypatch.setattr(gcal_reader, "list_free_busy_normalized", gcal.list_free_busy_normalized)
    monkeypatch.setattr(gcal_writer, "create_single_event", gcal.create_single_event)
    monkeypatch.setattr(gcal_writer, "patch_single_event", gcal.patch_single_event)
    monkeypatch.setattr(gcal_writer, "delete_single_event", gcal.delete_single_event)
    monkeypatch.setattr(gcal_writer, "verify_single_event", gcal.verify_single_event)

    # Dummy timetable slots per user (Wednesday lecture + lab group G1 vs G2 + elective IT314 vs CS399)
    master_slots = [
        {
            "id": "slot_wed_it301",
            "day": "Wednesday",
            "day_of_week": 2,
            "start_time": "09:00",
            "end_time": "10:00",
            "course_code": "IT301",
            "course_name": "Operating Systems",
            "session_type": "lecture",
            "room": "LT-1",
            "faculty_name": "RM",
        },
        {
            "id": "slot_wed_lab_g1",
            "day": "Wednesday",
            "day_of_week": 2,
            "start_time": "10:00",
            "end_time": "12:00",
            "course_code": "IT301",
            "course_name": "Operating Systems Lab",
            "session_type": "lab",
            "lab_group": "G1",
            "room": "LAB-2",
            "faculty_name": "RM",
        },
        {
            "id": "slot_wed_lab_g2",
            "day": "Wednesday",
            "day_of_week": 2,
            "start_time": "12:00",
            "end_time": "14:00",
            "course_code": "IT301",
            "course_name": "Operating Systems Lab",
            "session_type": "lab",
            "lab_group": "G2",
            "room": "LAB-2",
            "faculty_name": "RM",
        },
        {
            "id": "slot_fri_it314",
            "day": "Friday",
            "day_of_week": 4,
            "start_time": "09:00",
            "end_time": "10:00",
            "course_code": "IT314",
            "course_name": "Software Engineering",
            "session_type": "lecture",
            "is_elective": True,
            "room": "CEP-102",
            "faculty_name": "RM",
        },
    ]

    def _effective_tt(identity):
        erp = timetable_service.field(identity, "erp_id")
        role = timetable_service.field(identity, "role")
        if role == "faculty" and erp == "FAC101":
            return {"faculty": "RM", "timetable": [s for s in master_slots if s.get("faculty_name") == "RM"]}
        if role == "faculty":
            return {"faculty": "KS", "timetable": []}
        if erp == "202401201":
            return {
                "cohort": {"dept": "MnC", "current_year": 3, "current_sem": 6, "current_sec": "B"},
                "timetable": [],
                "electives_configured": True,
            }
        lab = "G1" if erp == "202401101" else "G2"
        filtered = [s for s in master_slots if s.get("lab_group") in (None, lab)]
        return {
            "cohort": {"dept": "ICT", "current_year": 2, "current_sem": 4, "current_sec": "A", "current_lab_group": lab},
            "timetable": filtered,
            "electives_configured": True,
        }

    monkeypatch.setattr(timetable_service, "get_effective_timetable", _effective_tt)
    monkeypatch.setattr(timetable_service, "get_faculty_timetable", _effective_tt)

    # Wire directory service cleanly to dummy users
    monkeypatch.setattr(
        directory_service,
        "search_directory",
        lambda _req, q="", role="all", limit=15: [
            p for p in directory.values()
            if (role == "all" or p.role == role)
            and (not q or q.lower() in p.display_name.lower() or q.lower() in p.erp_id.lower())
        ][:limit],
    )
    def _resolve(q, **_kw):
        key = str(q or "").strip()
        if key in directory:
            return directory[key]
        for p in directory.values():
            if key.lower() in p.display_name.lower() or key.lower() == (p.email or "").lower():
                return p
        raise directory_service.ParticipantNotFoundError(f"Unknown participant: {q}")

    monkeypatch.setattr(directory_service, "resolve_participant", _resolve)
    monkeypatch.setattr(directory_service, "resolve_participants", lambda _req, qs: [_resolve(q) for q in qs])
    monkeypatch.setattr(directory_service, "resolve_faculty", _resolve)
    monkeypatch.setattr(
        directory_service,
        "verify_relationship_or_availability_access",
        lambda req, target_id: (str(timetable_service.field(req, "role")) != "guest", "ok"),
    )

    # Configure FAC101 availability rules & booking policy via booking_store
    booking_store.replace_faculty_rules(
        "FAC101",
        [
            {
                "rule_id": "rule_wed_oh",
                "day_of_week": 2,  # Wednesday
                "start_time": "14:00",
                "end_time": "16:00",
                "slot_duration_minutes": 30,
                "buffer_minutes": 10,
                "location": "Faculty Block 304",
            },
            {
                "rule_id": "rule_fri_oh",
                "day_of_week": 4,  # Friday
                "start_time": "10:00",
                "end_time": "11:30",
                "slot_duration_minutes": 30,
                "buffer_minutes": 10,
                "location": "Faculty Block 304",
            },
        ],
    )
    booking_store.upsert_booking_policy(
        scope_type="faculty",
        scope_id="FAC101",
        patch={
            "allowed_booking_types": ["office_hours", "faculty_appointment", "group_meeting"],
            "min_duration_minutes": 15,
            "max_duration_minutes": 60,
            "default_duration_minutes": 30,
            "buffer_minutes": 10,
            "min_notice_minutes": 60,
            "max_horizon_days": 21,
            "cancellation_cutoff_minutes": 120,
            "auto_confirm_office_hours": False,
        },
        updated_by_erp_id="FAC101",
    )

    return SimpleNamespace(
        wed=wed,
        thu=thu,
        fri=fri,
        gcal=gcal,
        directory=directory,
        stu_a=stu_a,
        stu_b=stu_b,
        stu_c=stu_c,
        fac_mehta=fac_mehta,
        fac_shah=fac_shah,
        admin=admin,
        master_slots=master_slots,
    )


# ── Pillar 1: SlotEngine Interval Math & Boundary White-Box Tests ────────────

def test_whitebox_slot_engine_all_day_transparent_and_aura_slot_dedup(dummy_campus):
    wed = dummy_campus.wed
    thu = dummy_campus.thu
    fri = dummy_campus.fri

    stu_events = dummy_campus.gcal.events_by_user["202401101"]
    stu_tt = [s for s in dummy_campus.master_slots if s.get("lab_group") in (None, "G1")]

    range_start = datetime.datetime.fromisoformat(_iso_ist(wed, "08:00"))
    range_end = datetime.datetime.fromisoformat(_iso_ist(fri, "18:00"))
    context = ContextBundle(
        erp_id="202401101",
        role="student",
        timezone="Asia/Kolkata",
        range_start_iso=range_start.isoformat(),
        range_end_iso=range_end.isoformat(),
        timetable_slots=stu_tt,
        calendar_events=stu_events,
    )
    busy, warnings = slot_engine.build_busy_intervals(context, range_start, range_end)
    assert warnings == []

    # 1. All-day exclusive end.date (Thursday only) must block Thursday 10:00-11:00, NOT Friday 08:00-09:00
    assert slot_engine.detect_conflicts(
        datetime.datetime.fromisoformat(_iso_ist(thu, "10:00")),
        datetime.datetime.fromisoformat(_iso_ist(thu, "11:00")),
        busy,
    )
    assert not slot_engine.detect_conflicts(
        datetime.datetime.fromisoformat(_iso_ist(fri, "08:00")),
        datetime.datetime.fromisoformat(_iso_ist(fri, "09:00")),
        busy,
    )

    # 2. Transparent & cancelled events on Wednesday 14:00-16:00 must NOT block free slots
    assert not slot_engine.detect_conflicts(
        datetime.datetime.fromisoformat(_iso_ist(wed, "14:00")),
        datetime.datetime.fromisoformat(_iso_ist(wed, "16:00")),
        busy,
    )

    # 3. Synced timetable slot ev_tt_dedup (09:00-10:00) must appear once (via timetable, not duplicated as GCal busy)
    sources_at_9 = {
        c.source
        for c in slot_engine.detect_conflicts(
            datetime.datetime.fromisoformat(_iso_ist(wed, "09:15")),
            datetime.datetime.fromisoformat(_iso_ist(wed, "09:45")),
            busy,
        )
    }
    assert sources_at_9 == {"timetable"}

    # 4. Different buffers: 10-min lecture buffer blocks 12:00-12:05 right after G1 lab (10:00-12:00),
    # whereas 0-min buffer allows immediate start.
    lab_end_slot_start = datetime.datetime.fromisoformat(_iso_ist(wed, "12:05"))
    lab_end_slot_end = datetime.datetime.fromisoformat(_iso_ist(wed, "12:35"))
    assert slot_engine.detect_conflicts(lab_end_slot_start, lab_end_slot_end, busy, lecture_buffer_minutes=10)
    assert not slot_engine.detect_conflicts(lab_end_slot_start, lab_end_slot_end, busy, lecture_buffer_minutes=0)


# ── Pillar 2: Multi-User Availability, Unconfigured Fallback & Privacy ───────

def test_whitebox_availability_faculty_rules_fallback_and_privacy_isolation(dummy_campus):
    wed = dummy_campus.wed

    # Configured faculty FAC101: Wed office hours 14:00-16:00 minus Confidential Tenure Panel (15:00-15:30)
    fac_avail = availability_service.get_faculty_availability(
        "FAC101", wed, wed, duration_minutes=30, requester_identity={"erp_id": "202401101", "role": "student"}
    )
    assert fac_avail["office_hours_configured"] is True
    slots = fac_avail["available_slots"]
    starts = [datetime.datetime.fromisoformat(s["start_iso"]).astimezone(IST).strftime("%H:%M") for s in slots]
    assert "14:00" in starts
    assert "15:00" not in starts  # busy confidential panel blocks 15:00-15:30 (+ buffer)
    # Confidential event title must NEVER leak into faculty availability payload
    assert "Confidential Tenure Panel" not in str(fac_avail)

    # Unconfigured faculty FAC202 must NEVER fabricate guaranteed office hours
    unconfigured = availability_service.get_faculty_availability(
        "FAC202", wed, wed, duration_minutes=30, requester_identity={"erp_id": "202401101", "role": "student"}
    )
    assert unconfigured["office_hours_configured"] is False

    # Common slots across STU_A (linked), STU_B (linked), STU_C (unlinked) must flag incomplete calendar coverage
    p_a = availability_service.get_participant_availability(
        dummy_campus.stu_a,
        datetime.datetime.fromisoformat(_iso_ist(wed, "08:00")),
        datetime.datetime.fromisoformat(_iso_ist(wed, "18:00")),
    )
    p_c = availability_service.get_participant_availability(
        dummy_campus.stu_c,
        datetime.datetime.fromisoformat(_iso_ist(wed, "08:00")),
        datetime.datetime.fromisoformat(_iso_ist(wed, "18:00")),
    )
    common = availability_service.find_common_meeting_slots(
        [p_a, p_c],
        start_dt=datetime.datetime.fromisoformat(_iso_ist(wed, "08:00")),
        end_dt=datetime.datetime.fromisoformat(_iso_ist(wed, "18:00")),
        duration_minutes=30,
        required_erp_ids=["202401101", "202401201"],
        allow_unknown_calendar=True,
    )
    assert common["completeness"] != "complete"
    assert "Private Dentist Appointment" not in str(common)


# ── Pillar 3: Booking State Machine, Double-Booking Lock & Rollback ──────────

def test_whitebox_booking_idempotency_conflict_rollback_and_cutoff(dummy_campus):
    wed = dummy_campus.wed
    stu_a = {"erp_id": "202401101", "role": "student"}
    stu_b = {"erp_id": "202401102", "role": "student"}
    fac = {"erp_id": "FAC101", "role": "faculty"}
    start_iso = _iso_ist(wed, "14:00")
    end_iso = _iso_ist(wed, "14:30")

    # 1. Guest blocked
    with pytest.raises(booking_store.BookingForbiddenError):
        booking_service.propose_booking(
            {"erp_id": "GUEST-1", "role": "guest"},
            title="Advice",
            start_at_iso=start_iso,
            end_at_iso=end_iso,
            host_query="FAC101",
        )

    # 2. Idempotent proposal creates one PENDING_CONFIRMATION booking
    b1 = booking_service.propose_booking(
        stu_a,
        title="OS Project Check-in",
        start_at_iso=start_iso,
        end_at_iso=end_iso,
        host_query="FAC101",
        booking_type=BookingType.OFFICE_HOURS,
        idempotency_key="idem-os-1",
    )
    b1_dup = booking_service.propose_booking(
        stu_a,
        title="OS Project Check-in",
        start_at_iso=start_iso,
        end_at_iso=end_iso,
        host_query="FAC101",
        booking_type=BookingType.OFFICE_HOURS,
        idempotency_key="idem-os-1",
    )
    assert b1.booking_id == b1_dup.booking_id
    assert b1.status == BookingStatus.PENDING_CONFIRMATION

    # 3. Verification mismatch on confirm_booking must roll back to FAILED & free CONFIRMING lock
    dummy_campus.gcal.verify_should_fail = True
    with pytest.raises(booking_service.BookingExecutionError):
        booking_service.confirm_booking(fac, b1.booking_id)
    failed_rec = booking_store.get_appointment(b1.booking_id, "FAC101")
    assert failed_rec is not None and failed_rec.status == BookingStatus.FAILED

    # 4. Retry confirm with healthy verification succeeds -> CONFIRMED + audit + notifications
    dummy_campus.gcal.verify_should_fail = False
    confirmed = booking_service.confirm_booking(fac, b1.booking_id)
    assert confirmed.status == BookingStatus.CONFIRMED
    assert confirmed.google_event_id is not None

    # 5. Double-booking conflict: STU_B cannot confirm/propose overlapping slot with FAC101
    with pytest.raises(booking_store.BookingConflictError):
        booking_service.propose_booking(
            stu_b,
            title="Competing Slot",
            start_at_iso=start_iso,
            end_at_iso=end_iso,
            host_query="FAC101",
            booking_type=BookingType.OFFICE_HOURS,
        )

    # 6. Overlapping reschedule (14:00-14:30 -> 14:15-14:45) must not self-conflict on its own google_event_id,
    # while moving onto FAC101's Confidential Tenure Panel (15:00-15:30) MUST fail with BookingConflictError.
    with pytest.raises(booking_store.BookingConflictError):
        booking_service.reschedule_booking(
            fac,
            b1.booking_id,
            new_start_at_iso=_iso_ist(wed, "15:00"),
            new_end_at_iso=_iso_ist(wed, "15:30"),
            expected_revision=confirmed.revision,
        )
    new_start = _iso_ist(wed, "14:15")
    new_end = _iso_ist(wed, "14:45")
    rescheduled = booking_service.reschedule_booking(
        fac,
        b1.booking_id,
        new_start_at_iso=new_start,
        new_end_at_iso=new_end,
        expected_revision=confirmed.revision,
    )
    assert rescheduled.revision == confirmed.revision + 1
    assert dummy_campus.gcal.patch_calls

    # 7. Cancellation cutoff (120m): student blocked 30m before meeting, faculty allowed & frees slot!
    near_meeting_now = datetime.datetime.fromisoformat(new_start) - datetime.timedelta(minutes=30)
    with pytest.raises(booking_store.BookingStoreError):
        booking_service.cancel_booking(stu_a, b1.booking_id, now=near_meeting_now)

    cancelled = booking_service.cancel_booking(fac, b1.booking_id, allow_cutoff_override=True, now=near_meeting_now)
    assert cancelled.status == BookingStatus.CANCELLED
    assert dummy_campus.gcal.delete_calls

    # Audit log contains confirm/reschedule/cancel transitions
    audits = booking_store.list_booking_audit_log(b1.booking_id, "FAC101")
    assert len(audits) >= 3


# ── Pillar 4: Shared Events RBAC, Cohort Scoping & Capacity ──────────────────

def test_whitebox_shared_events_rbac_cohort_visibility_and_capacity(dummy_campus):
    wed = dummy_campus.wed
    stu_a = {"erp_id": "202401101", "role": "student", "department": "ICT", "current_year": 2, "current_sem": 4, "current_sec": "A"}
    stu_b = {"erp_id": "202401102", "role": "student", "department": "ICT", "current_year": 2, "current_sem": 4, "current_sec": "A"}
    stu_c = {"erp_id": "202401201", "role": "student", "department": "MnC", "current_year": 3, "current_sem": 6, "current_sec": "B"}
    fac = {"erp_id": "FAC101", "role": "faculty", "department": "ICT"}

    # 1. Student RBAC denies university/department wide announcements
    with pytest.raises(booking_store.BookingForbiddenError):
        shared_events_service.create_shared_event(
            stu_a,
            title="All Hands",
            start_at_iso=_iso_ist(wed, "16:00"),
            end_at_iso=_iso_ist(wed, "17:00"),
            visibility_scope="university",
            event_type="official_announcement",
        )

    # 2. Student creates invite_only project meeting with max_participants=2
    # Wait: organizer counts as 1 participant? Let's verify exact capacity boundary!
    ev = shared_events_service.create_shared_event(
        stu_a,
        title="OS Mini-Project Sync",
        start_at_iso=_iso_ist(wed, "11:00"),  # Overlaps STU_A G1 lab (10:00-12:00), free for STU_B!
        end_at_iso=_iso_ist(wed, "11:30"),
        event_type="project_meeting",
        visibility_scope="invite_only",
        invited_erp_ids=["202401102"],
        max_participants=1,
    )

    # STU_C (different cohort, uninvited) cannot see invite_only event
    visible_c = shared_events_service.list_shared_events(stu_c)
    assert all(item.event_id != ev.event_id for item in visible_c)

    # STU_B sees it with zero conflict while STU_A has timetable conflict annotated
    visible_b = shared_events_service.list_shared_events(stu_b)
    assert any(item.event_id == ev.event_id for item in visible_b)
    visible_a = shared_events_service.list_shared_events(stu_a)
    match_a = next(item for item in visible_a if item.event_id == ev.event_id)
    assert match_a.conflict_detected is True

    # 3. RSVP capacity boundary: STU_B takes slot 1/1 -> faculty invited/admin attempt at 2/1 hits capacity limit
    rsvp_b = shared_events_service.rsvp_shared_event(stu_b, ev.event_id, "going")
    assert rsvp_b.rsvp_status == "going"

    ev_cohort = shared_events_service.create_shared_event(
        fac,
        title="ICT Sem 4 Seminar",
        start_at_iso=_iso_ist(wed, "16:00"),
        end_at_iso=_iso_ist(wed, "17:00"),
        event_type="seminar",
        visibility_scope="cohort",
        department="ICT",
        target_year=2,
        target_sem=4,
        target_sec="A",
        max_participants=1,
    )
    shared_events_service.rsvp_shared_event(stu_a, ev_cohort.event_id, "going")
    with pytest.raises(booking_store.BookingStoreError):
        shared_events_service.rsvp_shared_event(stu_b, ev_cohort.event_id, "going")

    # Declining frees the capacity for STU_B!
    shared_events_service.rsvp_shared_event(stu_a, ev_cohort.event_id, "declined")
    rsvp_b2 = shared_events_service.rsvp_shared_event(stu_b, ev_cohort.event_id, "going")
    assert rsvp_b2.rsvp_status == "going"


# ── Pillar 5: Goal Drift, Cooldown, Expiry & Non-Retryable OAuth Block ───────

def test_whitebox_goal_drift_cooldown_expiry_and_oauth_blocked_recovery(dummy_campus, monkeypatch):
    wed = dummy_campus.wed
    fri = dummy_campus.fri
    stu_a = {"erp_id": "202401101", "role": "student"}
    now_ist = datetime.datetime.combine(wed - datetime.timedelta(days=2), datetime.time(9, 0), tzinfo=IST)

    # 1. Level 3 automation must reject unless explicitly enabled
    with pytest.raises(goal_engine.AutomationPolicyError):
        goal_engine.validate_and_create_goal(
            stu_a,
            {
                "title": "Restricted L3 Goal",
                "target_minutes": 120,
                "deadline_at": _iso_ist(fri, "20:00"),
                "automation_level": 3,
            },
            now_ist=now_ist,
        )

    # 2. Valid Level 2 goal + simulate one synced study slot that now overlaps a newly added GCal event
    goal, _rev, _plan = goal_engine.validate_and_create_goal(
        stu_a,
        {
            "title": "OS Exam Prep",
            "target_minutes": 120,
            "deadline_at": _iso_ist(fri + datetime.timedelta(days=5), "20:00"),
            "automation_level": AutomationLevel.LIMITED_APPROVED_AUTOMATION.value,
        },
        now_ist=now_ist,
    )
    dummy_campus.gcal.events_by_user["202401101"].append(
        {
            "id": "study_conflict_1",
            "summary": "OS Exam Prep Session 1",
            "start": _iso_ist(fri, "11:00"),
            "end": _iso_ist(fri, "12:00"),
            "aura_managed": True,
            "aura_kind": "goal_session",
            "status": "confirmed",
        }
    )
    goal_store.update_goal(
        goal.goal_id,
        "202401101",
        {
            "event_refs": [
                {
                    "google_event_id": "study_conflict_1",
                    "summary": "OS Exam Prep Session 1",
                    "start_iso": _iso_ist(fri, "11:00"),  # overlaps ev_personal_dentist!
                    "end_iso": _iso_ist(fri, "12:00"),
                }
            ]
        },
    )
    _g2, _sum, diag = goal_engine.evaluate_goal_progress(goal.goal_id, stu_a, now_ist=now_ist)
    assert diag["needs_replan"] is True
    assert diag["conflicted_events"]

    # First replan executes cleanly; immediate second replan hits cooldown
    replan1 = goal_engine.replan_goal(goal.goal_id, stu_a, now_ist=now_ist)
    assert replan1.status == "replanned"
    replan2 = goal_engine.replan_goal(goal.goal_id, stu_a, now_ist=now_ist + datetime.timedelta(minutes=3))
    assert replan2.status == "cooldown_blocked"

    # 3. Past deadline expires active goal deterministically
    past_now = datetime.datetime.fromisoformat(_iso_ist(fri + datetime.timedelta(days=6), "10:00"))
    expired_goal, _esum, ediag = goal_engine.evaluate_goal_progress(goal.goal_id, stu_a, now_ist=past_now)
    assert expired_goal.status == GoalStatus.EXPIRED
    assert ediag["explanation"]["reason_codes"] == ["goal_expired"]

    # 4. OAuth 401 failure in goal_monitor transitions active goal to BLOCKED instead of retrying endlessly
    goal_b, _r, _p = goal_engine.validate_and_create_goal(
        stu_a,
        {
            "title": "DBMS Practice",
            "target_minutes": 90,
            "deadline_at": _iso_ist(fri + datetime.timedelta(days=7), "20:00"),
            "automation_level": AutomationLevel.LIMITED_APPROVED_AUTOMATION.value,
        },
        now_ist=now_ist,
    )
    monkeypatch.setattr(
        gcal_reader,
        "list_events_in_range",
        lambda *_a, **_kw: {
            "status": "token_expired",
            "events": [],
            "calendars_checked": [],
            "warnings": ["Token revoked"],
        },
    )
    now_utc = now_ist.astimezone(datetime.timezone.utc)
    created, enq_job = goal_store.enqueue_monitoring_job(
        goal_b.goal_id,
        "202401101",
        trigger_type="scheduled",
        idempotency_key=f"wb_job_{uuid.uuid4().hex[:8]}",
        next_run_at=now_utc.isoformat(),
    )
    assert created is True
    claimed = goal_store.claim_due_monitoring_jobs(limit=5, now=now_utc)
    job = next(j for j in claimed if j.job_id == enq_job.job_id)
    outcome = goal_monitor._process_monitoring_job(
        job,
        now_utc=now_utc,
        lease_seconds=120,
    )
    assert outcome == "blocked_auth"
    assert goal_store.get_goal(goal_b.goal_id, "202401101").status == GoalStatus.BLOCKED


# ── Pillar 6: Full FastAPI REST White-Box Walkthrough With Dummy Data ────────

def test_whitebox_fastapi_end_to_end_with_dummy_campus_dataset(dummy_campus):
    app = create_app()
    wed = dummy_campus.wed
    h_stu_a = _jwt_headers("202401101", role="student", year=2, sem=4, sec="A", lab="G1")
    h_stu_b = _jwt_headers("202401102", role="student", year=2, sem=4, sec="A", lab="G2")
    h_fac = _jwt_headers("FAC101", role="faculty")
    h_guest = _jwt_headers("GUEST-99", role="guest")

    with TestClient(app) as client:
        # 1. Lab group isolation via /timetable/me
        tt_a = client.get("/timetable/me", headers=h_stu_a)
        tt_b = client.get("/timetable/me", headers=h_stu_b)
        assert tt_a.status_code == 200 and tt_b.status_code == 200
        assert any(s.get("lab_group") == "G1" for s in tt_a.json()["timetable"])
        assert all(s.get("lab_group") != "G2" for s in tt_a.json()["timetable"])
        assert any(s.get("lab_group") == "G2" for s in tt_b.json()["timetable"])

        # 2. Guest denied from personal timetable & calendar bookings
        assert client.get("/timetable/me", headers=h_guest).status_code == 403
        assert client.get("/calendar/bookings", headers=h_guest).status_code == 403

        # 3. Faculty availability & common slots endpoints
        avail_res = client.get(
            f"/calendar/availability/faculty/FAC101?start_date={wed.isoformat()}&duration_minutes=30",
            headers=h_stu_a,
        )
        assert avail_res.status_code == 200
        assert avail_res.json()["office_hours_configured"] is True

        # 4. Booking REST flow: propose -> non-participant STU_B IDOR denied -> faculty confirms -> notifications visible
        book_res = client.post(
            "/calendar/bookings",
            headers=h_stu_a,
            json={
                "booking_type": "office_hours",
                "title": "Project Architecture Review",
                "host_query": "FAC101",
                "start_at": _iso_ist(wed, "14:00"),
                "end_at": _iso_ist(wed, "14:30"),
            },
        )
        assert book_res.status_code == 201
        bid = book_res.json()["booking"]["booking_id"]

        assert client.get(f"/calendar/bookings/{bid}", headers=h_stu_b).status_code in (403, 404)
        conf_res = client.post(f"/calendar/bookings/{bid}/confirm", headers=h_fac, json={})
        assert conf_res.status_code == 200
        assert conf_res.json()["booking"]["status"] == "confirmed"

        notifs = client.get("/calendar/notifications", headers=h_stu_a)
        assert notifs.status_code == 200
        assert len(notifs.json().get("notifications", [])) >= 1

        # 5. Common slots REST endpoint across mixed linked/unlinked students + privacy isolation
        common_res = client.post(
            "/calendar/availability/common-slots",
            headers=h_stu_a,
            json={
                "participant_erp_ids": ["202401101", "202401102", "202401201"],
                "start_date": wed.isoformat(),
                "end_date": wed.isoformat(),
                "duration_minutes": 30,
            },
        )
        assert common_res.status_code == 200
        assert common_res.json()["completeness"] == "partial"
        assert "Private Dentist Appointment" not in common_res.text

        # 6. Scheduling preferences + goals REST lifecycle
        pref_put = client.put(
            "/calendar/scheduling-preferences",
            headers=h_stu_a,
            json={"preferred_session_minutes": 45, "avoid_late_night": True},
        )
        assert pref_put.status_code == 200
        assert pref_put.json()["preferred_session_minutes"] == 45

        goal_post = client.post(
            "/calendar/goals",
            headers=h_stu_a,
            json={
                "title": "DBMS Lab Sheet Practice",
                "target_minutes": 90,
                "deadline_at": _iso_ist(dummy_campus.fri + datetime.timedelta(days=7), "20:00"),
                "automation_level": 1,
            },
        )
        assert goal_post.status_code == 201
        gid = goal_post.json()["goal"]["goal_id"]
        prog_res = client.get(f"/calendar/goals/{gid}/progress", headers=h_stu_a)
        assert prog_res.status_code == 200
        assert prog_res.json()["goal_id"] == gid

        # 7. Shared events REST: student denied (403), faculty publishes cohort event, student RSVPs
        se_denied = client.post(
            "/calendar/shared-events",
            headers=h_stu_a,
            json={
                "title": "Student Unauthorized Notice",
                "start_at": _iso_ist(wed, "16:30"),
                "end_at": _iso_ist(wed, "17:30"),
                "visibility_scope": "university",
            },
        )
        assert se_denied.status_code == 403

        se_ok = client.post(
            "/calendar/shared-events",
            headers=h_fac,
            json={
                "title": "ICT Systems Talk",
                "start_at": _iso_ist(wed, "16:30"),
                "end_at": _iso_ist(wed, "17:30"),
                "event_type": "seminar",
                "visibility_scope": "cohort",
                "department": "ICT",
                "target_year": 2,
                "target_sem": 4,
                "target_sec": "A",
            },
        )
        assert se_ok.status_code == 201
        eid = se_ok.json()["event"]["event_id"]
        rsvp_res = client.post(
            f"/calendar/shared-events/{eid}/rsvp",
            headers=h_stu_a,
            json={"rsvp_status": "going"},
        )
        assert rsvp_res.status_code == 200
        assert rsvp_res.json()["rsvp"]["rsvp_status"] == "going"
