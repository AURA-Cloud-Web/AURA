"""Phase 4 tests: booking lifecycle, Google execution/rollback, concurrency locks, shared events, and notifications."""

from __future__ import annotations

import datetime
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
import requests
from cryptography.fernet import Fernet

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

_IST = ZoneInfo("Asia/Kolkata")


def _resp(status_code: int, payload=None, *, headers: dict | None = None) -> Mock:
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


def _link(erp_id: str, *, scope: str = token_vault.SCOPE_EVENTS) -> None:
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


# ── Booking store state machine, policies & rules ────────────────────────────


def test_booking_policies_rules_and_invalid_transitions(p4_env):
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


# ── End-to-end propose, confirm, Meet, reschedule, cancel, rollback, retry ───


def test_booking_lifecycle_with_google_calendar_verification_and_reschedule_cancel(p4_env, monkeypatch):
    # Student has SCOPE_EVENTS, faculty host has SCOPE_READONLY -> student acts as write_owner
    _link("220000101", scope=token_vault.SCOPE_EVENTS)
    _link("FAC_1", scope=token_vault.SCOPE_READONLY)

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


def test_google_write_and_verification_failures_rollback_and_retry(p4_env, monkeypatch):
    _link("FAC_1", scope=token_vault.SCOPE_EVENTS)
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


def test_concurrent_booking_race_allows_only_one_winner(p4_env, monkeypatch):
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


# ── Shared events RBAC, visibility, capacity & conflict detection ────────────


def test_shared_events_rbac_visibility_conflicts_and_rsvp(p4_env, monkeypatch):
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
    _link("FAC_1", scope=token_vault.SCOPE_EVENTS)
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
    _link("220000101", scope=token_vault.SCOPE_EVENTS)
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


# ── Unified notification coordinator idempotency & retry backoff ─────────────


def test_notification_coordinator_idempotency_and_verified_retry_backoff(p4_env, monkeypatch):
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


def test_booking_service_auto_confirm_reschedule_rollback_and_local_mode(p4_env, monkeypatch):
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
    _link("FAC_1", scope=token_vault.SCOPE_EVENTS)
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


def test_shared_events_department_cohort_updates_and_errors(p4_env, monkeypatch):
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
    _link("220000101", scope=token_vault.SCOPE_EVENTS)
    monkeypatch.setattr(writer, "create_single_event", Mock(side_effect=RuntimeError("Transient GCal error")))
    rsvp_res = shared_events_service.rsvp_shared_event(_stu_identity("220000101"), dept_ev.event_id, "going")
    assert rsvp_res.rsvp_status == "going"
    assert rsvp_res.google_event_id is None


def test_notification_coordinator_edges_and_push_exceptions(p4_env, monkeypatch):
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
    _link("FAC_1", scope=token_vault.SCOPE_EVENTS)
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
    _link("220000101", scope=token_vault.SCOPE_EVENTS)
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
    _link("FAC_1", scope=token_vault.SCOPE_EVENTS)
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


def test_notification_pg_subscription_query(p4_env, monkeypatch):
    import db.connection as db_conn

    assert notification_coordinator._get_push_subscriptions_for_user("220000101") == []
    monkeypatch.setattr(notification_coordinator.token_vault, "uses_postgres", lambda: True)
    monkeypatch.setattr(db_conn, "query", lambda *_a, **_kw: [{"id": 1, "endpoint": "https://pg.push"}])
    assert len(notification_coordinator._get_push_subscriptions_for_user("220000101")) == 1
    monkeypatch.setattr(db_conn, "query", Mock(side_effect=RuntimeError("PG query failed")))
    assert notification_coordinator._get_push_subscriptions_for_user("220000101") == []


def test_booking_store_and_service_remaining_edge_branches(p4_env, monkeypatch):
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
    _link("FAC_1", scope=token_vault.SCOPE_EVENTS)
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





