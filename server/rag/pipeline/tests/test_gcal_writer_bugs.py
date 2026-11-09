"""Three bugs found in an audit of the Google Calendar sync module, none
previously covered by a test:

1. _filter_slots resolved "today"/"this_week" against the server's naive
   local clock instead of the student's timezone -- DAU is IST, so a server
   running in UTC (the common container default) is still on the previous
   calendar date for the first 5.5 hours of every IST day.
2. sync_timetable's 404-recreate path read a bare `target_cal` variable that
   was last set by an unrelated, already-finished loop over ALL slots --
   whichever slot happened to be processed last there, not the slot actually
   being recreated. A deleted exam event could be recreated in the student's
   regular calendar (or vice versa) instead of the one it was meant for.
3. retry_queue.enqueue_failed_slots matched a failed slot back from a
   human-readable error string by course_code substring, into a dict keyed
   only by course_code -- which silently drops all but the last slot sharing
   a code. Any course meeting more than once a week could have the wrong
   occurrence queued for retry while the one that actually failed was
   dropped on the floor.
"""

import datetime
import json
import zoneinfo

import pytest

from pipeline.google_calendar import retry_queue, writer


def _slot(day_of_week, course_code="IT101", session_type="lecture", slot_id=1, **extra):
    row = {
        "id": slot_id, "day_of_week": day_of_week, "day": writer_day_name(day_of_week),
        "start_time": "09:00", "end_time": "10:00", "course_code": course_code,
        "course_name": "X", "session_type": session_type, "room": "R1", "faculty_name": "F1",
    }
    row.update(extra)
    return row


def writer_day_name(day_of_week):
    return ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][day_of_week]


# ── Bug 1: _filter_slots timezone ────────────────────────────────────────

def test_today_uses_ist_not_naive_server_local_time(monkeypatch):
    """1:00 AM IST on a Thursday is still 7:30 PM Wednesday UTC. A server
    running in UTC (the common container default) computing 'today' with
    plain date.today() would pick Wednesday; it must pick Thursday."""

    class FakeDateTime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            base = datetime.datetime(2026, 9, 23, 19, 30, tzinfo=datetime.timezone.utc)  # Wed 19:30 UTC
            return base.astimezone(tz) if tz else base

    monkeypatch.setattr(writer.datetime, "datetime", FakeDateTime)
    slots = [_slot(2, course_code="WED"), _slot(3, course_code="THU")]  # Wed=2, Thu=3
    result = writer._filter_slots(slots, "today", tz="Asia/Kolkata")
    assert [s["course_code"] for s in result] == ["THU"]


def test_today_defaults_to_ist_when_no_tz_given(monkeypatch):
    class FakeDateTime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            base = datetime.datetime(2026, 9, 23, 19, 30, tzinfo=datetime.timezone.utc)
            return base.astimezone(tz) if tz else base

    monkeypatch.setattr(writer.datetime, "datetime", FakeDateTime)
    slots = [_slot(2, course_code="WED"), _slot(3, course_code="THU")]
    result = writer._filter_slots(slots, "today")  # tz defaults to Asia/Kolkata
    assert [s["course_code"] for s in result] == ["THU"]


def test_full_scope_short_circuits_before_touching_the_clock(monkeypatch):
    def boom(cls, tz=None):
        raise AssertionError("full scope must not need the current time at all")

    monkeypatch.setattr(writer.datetime, "datetime", type("D", (datetime.datetime,), {"now": classmethod(boom)}))
    slots = [_slot(0), _slot(6)]
    assert writer._filter_slots(slots, "full") == slots


def test_this_week_respects_the_given_timezone_at_a_boundary(monkeypatch):
    """Sunday 23:00 IST is Sunday 17:30 UTC -- still the same ISO week either
    way here, so use a case where the two zones disagree on which week:
    Monday 03:00 IST (a new week has started) is Sunday 21:30 UTC (the old
    week, by UTC's clock)."""
    class FakeDateTime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            base = datetime.datetime(2026, 9, 27, 21, 30, tzinfo=datetime.timezone.utc)  # Sun 21:30 UTC
            return base.astimezone(tz) if tz else base

    monkeypatch.setattr(writer.datetime, "datetime", FakeDateTime)
    slots = [_slot(0, course_code="MON"), _slot(3, course_code="THU")]
    result = writer._filter_slots(slots, "this_week", tz="Asia/Kolkata")
    # IST says it's already Monday of the NEW week: Monday (today) is in
    # range, Thursday (later this week) is too; nothing from last week would
    # be, but there's nothing from last week in this slot list to check that
    # with -- see the dedicated no-op-bug tests below for that.
    assert {s["course_code"] for s in result} == {"MON", "THU"}


def test_this_week_scope_is_not_a_no_op_excludes_earlier_days_in_the_week(monkeypatch):
    """The bug this reproduces: week_days was computed as {0,1,2,3,4,5,6} for
    literally any date, so 'this_week' filtered out nothing at all and was
    silently identical to 'full' scope for every possible 'today'."""
    class FakeDateTime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            base = datetime.datetime(2026, 9, 24, 12, 0, tzinfo=zoneinfo.ZoneInfo("Asia/Kolkata"))  # a Thursday
            return base.astimezone(tz) if tz else base

    monkeypatch.setattr(writer.datetime, "datetime", FakeDateTime)
    slots = [
        writer_slot_stub(0, "MON"), writer_slot_stub(1, "TUE"), writer_slot_stub(2, "WED"),
        writer_slot_stub(3, "THU"), writer_slot_stub(4, "FRI"), writer_slot_stub(5, "SAT"),
        writer_slot_stub(6, "SUN"),
    ]
    result = writer._filter_slots(slots, "this_week", tz="Asia/Kolkata")
    codes = {s["course_code"] for s in result}
    assert codes == {"THU", "FRI", "SAT", "SUN"}, codes
    assert "MON" not in codes and "TUE" not in codes and "WED" not in codes


@pytest.mark.parametrize("today_weekday", range(7))
def test_this_week_scope_never_returns_every_weekday_regardless_of_today(monkeypatch, today_weekday):
    """Exhaustive version of the no-op-bug check: for EVERY possible value of
    'today', filtering a full week of slots down to 'this_week' must exclude
    at least the days strictly before today (unless today is Monday)."""
    class FakeDateTime(datetime.datetime):
        _dow = today_weekday

        @classmethod
        def now(cls, tz=None):
            # 2026-09-21 is a Monday; add the target weekday offset.
            base = datetime.datetime(2026, 9, 21 + cls._dow, 12, 0, tzinfo=zoneinfo.ZoneInfo("Asia/Kolkata"))
            return base.astimezone(tz) if tz else base

    monkeypatch.setattr(writer.datetime, "datetime", FakeDateTime)
    slots = [writer_slot_stub(d, str(d)) for d in range(7)]
    result = writer._filter_slots(slots, "this_week", tz="Asia/Kolkata")
    got_days = {s["day_of_week"] for s in result}
    expected_days = set(range(today_weekday, 7))
    assert got_days == expected_days


def writer_slot_stub(day_of_week, course_code):
    return _slot(day_of_week, course_code=course_code)


def test_subject_scope_unaffected_by_the_timezone_change():
    slots = [_slot(0, course_code="IT101"), _slot(1, course_code="IT205")]
    result = writer._filter_slots(slots, "subject", subject_code="IT205")
    assert [s["course_code"] for s in result] == ["IT205"]


# ── Bug 2: stale target_cal on 404-recreate ──────────────────────────────

class _FakePrefs:
    calendar_id = "primary"
    exam_calendar_id = "exam-cal-id"


def _run_sync_with_mocks(monkeypatch, slots, batch_results, existing=None):
    """Runs sync_timetable with every I/O dependency mocked, capturing every
    HTTP call writer.py makes so assertions can inspect exactly which
    calendar each request targeted."""
    calls = []

    monkeypatch.setattr(writer, "_SEMESTER_END", "2026-12-15")
    monkeypatch.setattr(writer, "get_preferences", lambda erp_id: {
        "calendar_id": "primary-cal", "timezone": "Asia/Kolkata",
        "sync_policy": "overwrite", "reminders": [10], "exam_calendar_id": "exam-cal",
    })
    monkeypatch.setattr(writer, "get_valid_access_token", lambda erp_id: "tok")
    monkeypatch.setattr(writer, "get_synced_event_map", lambda erp_id: existing or {})
    monkeypatch.setattr(writer, "record_synced_event", lambda *a, **k: None)
    monkeypatch.setattr(writer, "forget_synced_event", lambda *a, **k: None)
    monkeypatch.setattr(writer, "_batch_upsert", lambda ops, token: batch_results)

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append({"url": url, "json": json})
        return _Resp(200, {"id": "recreated-event-id"})

    monkeypatch.setattr(writer.requests, "post", fake_post)
    result = writer.sync_timetable("S1", slots, scope="full")
    return result, calls


class _Resp:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body

    def raise_for_status(self):
        pass


def test_404_recreate_targets_the_failed_slots_own_calendar_not_the_last_built_one(monkeypatch):
    # Build order matters for reproducing the bug: the EXAM slot is built
    # LAST, so the old code's bare `target_cal` would be left on the exam
    # calendar by the time the regular slot's 404 is handled below.
    regular_slot = _slot(0, course_code="IT101", session_type="lecture", slot_id=1)
    exam_slot = _slot(1, course_code="IT999", session_type="exam", slot_id=2)
    existing = {
        writer._slot_key(regular_slot): ("google-event-1", "old-hash"),
        writer._slot_key(exam_slot): ("google-event-2", "old-hash"),
    }
    # Both slots are PATCH (update) targets since they're in `existing`;
    # both come back 404 ("deleted on Google's side"), triggering a recreate.
    batch_results = {
        "update_1": {"status": 404, "body": {}},
        "update_2": {"status": 200, "body": {}},
    }
    result, calls = _run_sync_with_mocks(
        monkeypatch, [regular_slot, exam_slot], batch_results, existing=existing
    )
    assert len(calls) == 1, "only the regular slot 404'd and needed a recreate POST"
    assert "primary-cal" in calls[0]["url"], calls[0]["url"]
    assert "exam-cal" not in calls[0]["url"]
    assert result["created"] == 1
    assert result["errors"] == []


def test_404_recreate_targets_exam_calendar_when_the_exam_slot_is_the_one_that_failed(monkeypatch):
    # Same setup, but reversed: prove the fix isn't just "always use the
    # first slot's calendar" -- it must track EACH slot's own routing.
    regular_slot = _slot(0, course_code="IT101", session_type="lecture", slot_id=1)
    exam_slot = _slot(1, course_code="IT999", session_type="exam", slot_id=2)
    existing = {
        writer._slot_key(regular_slot): ("google-event-1", "old-hash"),
        writer._slot_key(exam_slot): ("google-event-2", "old-hash"),
    }
    batch_results = {
        "update_1": {"status": 200, "body": {}},
        "update_2": {"status": 404, "body": {}},
    }
    result, calls = _run_sync_with_mocks(
        monkeypatch, [regular_slot, exam_slot], batch_results, existing=existing
    )
    assert len(calls) == 1
    assert "exam-cal" in calls[0]["url"]
    assert "primary-cal" not in calls[0]["url"]


def test_create_404_error_message_names_the_slots_own_calendar(monkeypatch):
    regular_slot = _slot(0, course_code="IT101", session_type="lecture", slot_id=1)
    exam_slot = _slot(1, course_code="IT999", session_type="exam", slot_id=2)
    batch_results = {
        "create_1": {"status": 404, "body": {}},
        "create_2": {"status": 200, "body": {"id": "g2"}},
    }
    result, _ = _run_sync_with_mocks(monkeypatch, [regular_slot, exam_slot], batch_results)
    assert len(result["errors"]) == 1
    assert "primary-cal" in result["errors"][0]
    assert "exam-cal" not in result["errors"][0]


# ── Bug 3: enqueue_failed_slots structured matching ──────────────────────

def test_sync_timetable_reports_failed_slots_structurally(monkeypatch):
    """result['failed_slots'] must carry the actual slot dicts, not require
    re-deriving them from the errors strings later."""
    s1 = _slot(0, course_code="IT101", slot_id=1)
    s2 = _slot(2, course_code="IT101", slot_id=2)  # SAME course_code, different day
    batch_results = {
        "create_1": {"status": 500, "body": {}},
        "create_2": {"status": 200, "body": {"id": "g2"}},
    }
    result, _ = _run_sync_with_mocks(monkeypatch, [s1, s2], batch_results)
    assert [s["id"] for s in result["failed_slots"]] == [1]


def test_enqueue_failed_slots_queues_the_exact_failed_slot_not_a_same_code_sibling(monkeypatch, tmp_path):
    """The bug this reproduces: two slots share a course_code (a course
    meeting twice a week is completely normal). Only ONE of them failed.
    The old string-matching code built a dict keyed by course_code alone, so
    it could only ever "remember" the LAST slot with that code -- silently
    queuing (and thus only ever retrying) the wrong occurrence."""
    db_path = tmp_path / "vault.db"
    _init_test_vault_schema(db_path)
    import contextlib

    @contextlib.contextmanager
    def fake_connect():
        import sqlite3
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    monkeypatch.setattr(retry_queue, "_vault_connect", fake_connect)

    monday_slot = _slot(0, course_code="IT101", slot_id=101)   # this one failed
    wednesday_slot = _slot(2, course_code="IT101", slot_id=102)  # this one did NOT

    retry_queue.enqueue_failed_slots("S1", [monday_slot])

    with fake_connect() as conn:
        rows = conn.execute("SELECT slot_key, payload FROM gcal_retry_queue WHERE erp_id = 'S1'").fetchall()
    assert len(rows) == 1
    assert rows[0]["slot_key"] == "101"
    assert json.loads(rows[0]["payload"])["id"] == 101


def test_enqueue_failed_slots_skips_a_slot_with_no_id(monkeypatch, tmp_path):
    db_path = tmp_path / "vault.db"
    _init_test_vault_schema(db_path)
    import contextlib

    @contextlib.contextmanager
    def fake_connect():
        import sqlite3
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    monkeypatch.setattr(retry_queue, "_vault_connect", fake_connect)
    retry_queue.enqueue_failed_slots("S1", [{"course_code": "X"}])  # no "id"
    with fake_connect() as conn:
        rows = conn.execute("SELECT * FROM gcal_retry_queue WHERE erp_id = 'S1'").fetchall()
    assert rows == []


def _init_test_vault_schema(db_path):
    import sqlite3
    conn = sqlite3.connect(str(db_path))
    conn.execute("""
        CREATE TABLE gcal_retry_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            erp_id TEXT NOT NULL,
            slot_key TEXT NOT NULL,
            payload TEXT NOT NULL,
            attempt INTEGER DEFAULT 0,
            next_retry TEXT,
            last_error TEXT,
            UNIQUE(erp_id, slot_key)
        )
    """)
    conn.commit()
    conn.close()
