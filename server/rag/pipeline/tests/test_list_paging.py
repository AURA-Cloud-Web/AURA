"""Calendar lists reach every row, starting with what is still to come."""
import datetime

import pytest

from pipeline.timetable import booking_store, shared_events_service
from pipeline.timetable.booking_schemas import BookingStatus, BookingType

NOW = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


@pytest.fixture(autouse=True)
def vault(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "vault.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())


def add_booking(day: int, booking_type=BookingType.GROUP_MEETING):
    start = NOW + datetime.timedelta(days=day)
    return booking_store.create_appointment_record(
        organizer_erp_id="S1", host_erp_id=None, title=f"day {day}", booking_type=booking_type,
        start_at_iso=start.isoformat(), end_at_iso=(start + datetime.timedelta(minutes=30)).isoformat(),
        participants=[{"participant_erp_id": "S1"}], initial_status=BookingStatus.CONFIRMED,
    )


def titles(rows):
    return [row.title for row in rows]


def test_bookings_page_from_the_next_one_to_the_oldest():
    for day in (-3, -2, -1, 1, 2, 3):
        add_booking(day)
    expected = ["day 1", "day 2", "day 3", "day -1", "day -2", "day -3"]
    pages = [titles(booking_store.list_appointments_for_user("S1", limit=2, offset=n)) for n in (0, 2, 4, 6)]
    assert sum(pages, []) == expected
    # Before, a short list held only the oldest ones.
    assert titles(booking_store.list_appointments_for_user("S1", limit=1)) == ["day 1"]


def test_booking_filters_apply_before_the_page_is_cut():
    for day in (1, 2, 3):
        add_booking(day)
    add_booking(4, BookingType.ADVISING)
    rows = booking_store.list_appointments_for_user("S1", booking_type="advising", limit=1)
    assert titles(rows) == ["day 4"]
    rows = booking_store.list_appointments_for_user(
        "S1", starts_from=NOW + datetime.timedelta(days=2), starts_before=NOW + datetime.timedelta(days=3))
    assert titles(rows) == ["day 2"]


def test_event_pages_are_full_although_some_events_are_hidden(monkeypatch):
    rows = [f"ev{n}" for n in range(9)]
    monkeypatch.setattr(booking_store, "list_shared_event_records",
                        lambda *, limit, offset, **_: rows[offset:offset + limit])
    monkeypatch.setattr(shared_events_service, "_caller_context_with_timetable", lambda _i: ("S1", "student", *[None] * 6))
    monkeypatch.setattr(shared_events_service, "_can_view_event", lambda ev, **_: int(ev[2:]) % 3 == 0)
    first, following = shared_events_service.page_shared_events({}, limit=2, check_conflicts=False)
    assert first == ["ev0", "ev3"]
    second, end = shared_events_service.page_shared_events({}, limit=2, offset=following, check_conflicts=False)
    assert (second, end) == (["ev6"], None)
