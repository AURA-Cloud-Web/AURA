"""Consolidated timetable elective/cohort scoping, profile endpoints,
class-reminder notifier, Redis fallback reconnect, and tracking_store tests."""

from __future__ import annotations

from contextlib import contextmanager
import datetime
import json
import sys
import threading
import time
import types
import zoneinfo

import pytest

from pipeline import redis_client
from pipeline.personal_data import tracking_store
from pipeline.timetable import notifier, service


def _student(erp_id="S1", year=None, sem=None, sec=None):
    return {"role": "student", "erp_id": erp_id, "current_year": year, "current_sem": sem, "current_sec": sec}


# ── Elective & Cohort Scoping ────────────────────────────────────────────

YEAR2_SEM3_ROW = {
    "id": 101, "year": 2, "sem": 3, "sec": "A", "day_of_week": 1,
    "start_time": "10:00", "end_time": "11:00", "course_code": "SC452",
    "course_name": "Year 2 elective", "session_type": "lecture", "room": "R1",
    "faculty_name": "X", "course_type": "Elective",
}
YEAR4_SEM7_ROW = {
    "id": 999, "year": 4, "sem": 7, "sec": "A", "day_of_week": 2,
    "start_time": "14:00", "end_time": "15:00", "course_code": "SC452",
    "course_name": "Year 4 elective (different course, same code)", "session_type": "lecture", "room": "R9",
    "faculty_name": "Y", "course_type": "Elective",
}
GLOBAL_ROW = {**YEAR2_SEM3_ROW, "id": 1000, "year": 0, "sem": 0, "course_code": "SC999"}
ALL_ROWS = [YEAR2_SEM3_ROW, YEAR4_SEM7_ROW, GLOBAL_ROW]


def _fake_query_factory(cohort_rows):
    """Returns a fake db_conn.query that answers cohort lookup + elective
    queries realistically enough for these tests, filtering ALL_ROWS by
    the year/sem bound into the SQL params — this is what would break if
    the scoping fix were reverted (an unfiltered query ignores the
    params and returns everything)."""
    def _query(sql, params=()):
        if "user_identity_map" in sql:
            return cohort_rows
        if "timetable_master" in sql and "Elective" in sql:
            assert "year = %s AND sem = %s" in sql
            assert "year = 0 AND sem = 0" in sql
            return [row for row in ALL_ROWS if (row["year"], row["sem"]) in {params[:2], (0, 0)}]
        if "student_elective_selections" in sql:
            return []
        return []
    return _query


def test_get_all_elective_rows_is_scoped_to_year_and_sem(monkeypatch):
    monkeypatch.setattr(service.db_conn, "query", _fake_query_factory([]))
    rows = service.get_all_elective_rows(2, 3)
    assert [r["id"] for r in rows] == [101, 1000]

    rows = service.get_all_elective_rows(4, 7)
    assert [r["id"] for r in rows] == [999, 1000]


def test_save_elective_selections_cannot_pick_a_different_cohorts_offering(monkeypatch):
    """A Year 2 Sem 3 student asking for course_code SC452 must resolve to
    THEIR OWN cohort's SC452 (master_id 101) — never the Year 4 Sem 7
    course that happens to share the same code (master_id 999)."""
    monkeypatch.setattr(service.db_conn, "query", _fake_query_factory(
        [{"current_year": 2, "current_sem": 3, "current_sec": "A", "email": None}]
    ))
    executed = []
    
    @contextmanager
    def fake_get_conn():
        class FakeCursor:
            def execute(self, sql, params=()):
                executed.append((sql, params))
            def __enter__(self):
                return self
            def __exit__(self, exc_type, exc_val, exc_tb):
                pass
        class FakeConnection:
            def cursor(self):
                return FakeCursor()
            def commit(self):
                pass
            def rollback(self):
                pass
        yield FakeConnection()

    monkeypatch.setattr(service.db_conn, "get_conn", fake_get_conn)
    monkeypatch.setattr(service.db_conn, "execute", lambda sql, params=(): executed.append((sql, params)))

    result = service.save_elective_selections(_student("S1", 2, 3, "A"), ["SC452", "SC999"])

    assert result["status"] == "saved"
    inserted_master_ids = [p[1] for sql, p in executed if "INSERT" in sql]
    assert inserted_master_ids == [["101", "1000"]]  # one write including the pooled slot, excluding 999


def test_update_student_cohort_raises_instead_of_defaulting_when_unset(monkeypatch):
    """Previously this silently fell back to year=2, sem=3 when a
    student's cohort was completely unset and they only gave a section —
    inventing an academic year/semester out of thin air."""
    with pytest.raises(service.TimetableError):
        service.update_student_cohort(_student("S2", None, None, None), sec="B")


def test_update_student_cohort_still_allows_partial_update_when_known(monkeypatch):
    """Providing just `sec` is fine as long as year/sem are already known
    (either on the identity or already in the DB) — only the "we have
    nothing at all" case should be rejected."""
    def _query(sql, params=()):
        if "LIMIT 1" in sql and "timetable_master" in sql:
            return [{"1": 1}]  # cohort-exists validation check
        return []  # get_master_rows / overrides / electives — empty is fine here

    monkeypatch.setattr(service.db_conn, "query", _query)
    monkeypatch.setattr(service.db_conn, "execute", lambda sql, params=(): None)

    result = service.update_student_cohort(_student("S3", 2, 3, "A"), sec="B")

    assert result["cohort"] == {"year": 2, "sem": 3, "sec": "B"}



# ── Effective Timetable & Profile Endpoints ──────────────────────────────

COHORT_A_ROW = {
    "id": 1, "year": 1, "sem": 1, "sec": "A", "day_of_week": 0,
    "start_time": "09:00", "end_time": "10:00", "course_code": "IT201",
    "course_name": "Database Systems", "session_type": "lecture", "room": "CEP-103",
    "faculty_name": "PD", "course_type": "Core"
}
COHORT_COMMON_ROW = {
    "id": 2, "year": 1, "sem": 1, "sec": None, "day_of_week": 1,
    "start_time": "10:00", "end_time": "11:00", "course_code": "PC1 (ICT)",
    "course_name": "Program Core", "session_type": "lecture", "room": "CEP-106",
    "faculty_name": "RM", "course_type": "Core"
}
COHORT_OTHER_ROW = {
    "id": 3, "year": 3, "sem": 5, "sec": "B", "day_of_week": 2,
    "start_time": "11:00", "end_time": "12:00", "course_code": "IT301",
    "course_name": "Software Engineering", "session_type": "lecture", "room": "CEP-108",
    "faculty_name": "ST", "course_type": "Core"
}

ALL_MASTER_ROWS = [COHORT_A_ROW, COHORT_COMMON_ROW, COHORT_OTHER_ROW]

def _fake_db_query(sql, params=()):
    sql_upper = sql.upper()
    if "USER_IDENTITY_MAP" in sql_upper:
        # Simulate student S1 has no cohort set, S2 has cohort set
        if len(params) > 0 and params[0] == "S2":
            return [{"current_year": 2, "current_sem": 3, "current_sec": "A", "email": "s2@dau.ac.in", "role": "student"}]
        return [{"current_year": None, "current_sem": None, "current_sec": None, "email": "s1@dau.ac.in", "role": "student"}]
    if "TIMETABLE_MASTER" in sql_upper:
        # If filtering by year, sem, sec
        if "SEC = %S" in sql_upper or "SEC IS NULL" in sql_upper:
            # We want to filter ALL_MASTER_ROWS
            year, sem = params[0], params[1]
            if len(params) == 4:
                sec = params[2]
                return [r for r in ALL_MASTER_ROWS if r["year"] == year and r["sem"] == sem and (r["sec"] == sec or r["sec"] is None)]
            else:
                return [r for r in ALL_MASTER_ROWS if r["year"] == year and r["sem"] == sem and r["sec"] is None]
        # Distinct query
        return [
            {"program": "BTech", "year": 2, "sem": 3, "sec": "A"},
            {"program": "BTech", "year": 2, "sem": 3, "sec": "B"},
            {"program": "BTech", "year": 3, "sem": 5, "sec": "B"}
        ]
    if "STUDENT_ELECTIVE_SELECTIONS" in sql_upper:
        return []
    if "TIMETABLE_OVERRIDES" in sql_upper:
        return []
    return []

def test_get_effective_timetable_fallback_to_common(monkeypatch):
    monkeypatch.setattr(service.db_conn, "query", _fake_db_query)
    
    unknown = service.get_effective_timetable(_student())
    assert unknown["needs_configuration"]
    assert unknown["timetable"] == []
    assert unknown["cohort"] == {"year": None, "sem": None, "sec": None}

    common = service.get_effective_timetable(_student(year=1, sem=1))
    assert common["is_common"] and common["cohort"]["sec"] is None
    assert [slot["id"] for slot in common["timetable"]] == ["2"]


def test_get_effective_timetable_configured__student(monkeypatch):
    monkeypatch.setattr(service.db_conn, "query", _fake_db_query)
    
    # S2 has cohort set
    identity_s2 = _student("S2", 2, 3, "A")
    res = service.get_effective_timetable(identity_s2)
    
    assert res["is_common"] is False
    assert res["needs_configuration"] is True  # True because electives are not configured yet



# ── Class-Reminder Notifier, Redis Reconnect & Tracking Store ────────────

IST = zoneinfo.ZoneInfo("Asia/Kolkata")


class _FixedUTC(datetime.datetime):
    """datetime whose now() is a fixed UTC instant, converted to any tz asked
    for -- i.e. what a UTC container's clock looks like."""
    _instant = datetime.datetime(2026, 9, 24, 3, 25, tzinfo=datetime.timezone.utc)  # 08:55 IST, a Thursday

    @classmethod
    def now(cls, tz=None):
        return cls._instant.astimezone(tz) if tz else cls._instant.replace(tzinfo=None)


# ── 1. Timezone ──────────────────────────────────────────────────────────

def test_find_slots_starting_in_uses_ist_by_default(monkeypatch):
    """At 03:25 UTC it is 08:55 IST, so a 5-minute reminder window targets a
    09:00 IST class. A naive UTC clock would look for 03:30 instead and
    never find it."""
    monkeypatch.setattr(service.datetime, "datetime", _FixedUTC)
    monkeypatch.setattr(service.db_conn, "query", lambda sql, params=None: [
        {"current_year": 2, "current_sem": 3, "current_sec": "A", "role": "student"}
    ])
    slot = {"day_of_week": 3, "start_time": "09:00", "course_code": "IT205", "session_type": "lecture"}
    monkeypatch.setattr(service, "get_effective_timetable", lambda identity: {"timetable": [slot]})
    assert service.find_slots_starting_in("S1", 5) == [slot]


def test_find_slots_starting_in_does_not_match_the_utc_clock_time(monkeypatch):
    monkeypatch.setattr(service.datetime, "datetime", _FixedUTC)
    monkeypatch.setattr(service.db_conn, "query", lambda sql, params=None: [
        {"current_year": 2, "current_sem": 3, "current_sec": "A", "role": "student"}
    ])
    utc_slot = {"day_of_week": 3, "start_time": "03:30", "course_code": "X", "session_type": "lecture"}
    monkeypatch.setattr(service, "get_effective_timetable", lambda identity: {"timetable": [utc_slot]})
    assert service.find_slots_starting_in("S1", 5) == []


def test_explicit_now_is_still_honoured(monkeypatch):
    monkeypatch.setattr(service.db_conn, "query", lambda sql, params=None: [
        {"current_year": 2, "current_sem": 3, "current_sec": "A", "role": "student"}
    ])
    slot = {"day_of_week": 0, "start_time": "10:10", "course_code": "X", "session_type": "lecture"}
    monkeypatch.setattr(service, "get_effective_timetable", lambda identity: {"timetable": [slot]})
    monday_10_05 = datetime.datetime(2026, 9, 21, 10, 5)
    assert service.find_slots_starting_in("S1", 5, now=monday_10_05) == [slot]


def test_scheduler_tick_passes_an_ist_now(monkeypatch):
    monkeypatch.setattr(notifier.datetime, "datetime", _FixedUTC)
    seen = {}
    monkeypatch.setattr(notifier, "_get_active_subscriptions", lambda: [{"erp_id": "S1", "id": 1}])

    def fake_find(erp_id, minutes, now=None):
        seen["now"] = now
        return []

    monkeypatch.setattr(notifier.service, "find_slots_starting_in", fake_find)
    monkeypatch.setattr(notifier, "_class_batch", lambda erp_ids, now: (True, None))
    notifier.run_scheduler_tick()
    assert seen["now"].strftime("%H:%M") == "08:55"      # IST wall clock, not 03:25 UTC
    assert seen["now"].utcoffset() == datetime.timedelta(hours=5, minutes=30)


def test_weekend_guard_uses_the_ist_weekday(monkeypatch):
    """Friday 21:00 UTC is already Saturday 02:30 IST: no classes, no ticks."""
    class FridayNightUTC(_FixedUTC):
        _instant = datetime.datetime(2026, 9, 25, 21, 0, tzinfo=datetime.timezone.utc)

    monkeypatch.setattr(notifier.datetime, "datetime", FridayNightUTC)
    monkeypatch.setattr(
        notifier, "_get_active_subscriptions",
        lambda: pytest.fail("must return before touching subscriptions on an IST weekend"),
    )
    assert notifier.run_scheduler_tick() == 0


# ── 2. notification_log durable fallback ─────────────────────────────────

CLASS_DATE = datetime.date(2026, 9, 24)


def test_falls_back_to_notification_log_when_redis_is_down(monkeypatch):
    monkeypatch.setattr(notifier.redis_client, "set_if_not_exists", lambda k, ttl_seconds: True)
    monkeypatch.setattr(notifier.redis_client, "available", lambda: False)
    monkeypatch.setattr(notifier.db_conn, "query", lambda sql, params=None: [{"?column?": 1}])
    assert notifier._already_notified("S1", CLASS_DATE, "09:00", "IT205") is True


def test_not_notified_when_redis_is_down_and_log_has_no_row(monkeypatch):
    monkeypatch.setattr(notifier.redis_client, "set_if_not_exists", lambda k, ttl_seconds: True)
    monkeypatch.setattr(notifier.redis_client, "available", lambda: False)
    monkeypatch.setattr(notifier.db_conn, "query", lambda sql, params=None: [])
    assert notifier._already_notified("S1", CLASS_DATE, "09:00", "IT205") is False


def test_redis_up_never_touches_the_database(monkeypatch):
    monkeypatch.setattr(notifier.redis_client, "set_if_not_exists", lambda k, ttl_seconds: True)
    monkeypatch.setattr(notifier.redis_client, "available", lambda: True)
    monkeypatch.setattr(
        notifier.db_conn, "query",
        lambda *a, **k: pytest.fail("Redis is authoritative when up; no DB round trip needed"),
    )
    assert notifier._already_notified("S1", CLASS_DATE, "09:00", "IT205") is False


def test_already_claimed_key_short_circuits(monkeypatch):
    monkeypatch.setattr(notifier.redis_client, "set_if_not_exists", lambda k, ttl_seconds: False)
    monkeypatch.setattr(
        notifier.db_conn, "query", lambda *a, **k: pytest.fail("no DB lookup needed"),
    )
    assert notifier._already_notified("S1", CLASS_DATE, "09:00", "IT205") is True


def test_dedup_lookup_failure_fails_open_and_still_sends(monkeypatch):
    monkeypatch.setattr(notifier.redis_client, "set_if_not_exists", lambda k, ttl_seconds: True)
    monkeypatch.setattr(notifier.redis_client, "available", lambda: False)

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(notifier.db_conn, "query", boom)
    assert notifier._already_notified("S1", CLASS_DATE, "09:00", "IT205") is False


# ── 3. redis_client ───────────────────────────────────────────────────────

@pytest.fixture
def fresh_redis_state(monkeypatch):
    monkeypatch.setattr(redis_client, "_redis", None)
    monkeypatch.setattr(redis_client, "_redis_checked", False)
    monkeypatch.setattr(redis_client, "_last_failed_at", 0.0, raising=False)
    monkeypatch.setattr(redis_client, "_fallback", redis_client._InMemoryFallback())
    monkeypatch.setenv("REDIS_URL", "redis://redis.test:6379/0")


def _fake_redis_module(monkeypatch, outcomes):
    """outcomes: list of True (connects) / False (raises), consumed in order."""
    calls = {"n": 0}

    class Client:
        def ping(self):
            return True

        def set(self, key, value, nx=None, ex=None):
            return True

    def from_url(url, **kw):
        idx = calls["n"]
        calls["n"] += 1
        if not outcomes[min(idx, len(outcomes) - 1)]:
            raise ConnectionError("redis not ready yet")
        return Client()

    monkeypatch.setitem(sys.modules, "redis", types.SimpleNamespace(from_url=from_url))
    return calls


def test_a_failed_first_connect_is_retried_not_cached_forever(monkeypatch, fresh_redis_state):
    """The docker-compose race: the app starts before Redis is ready."""
    calls = _fake_redis_module(monkeypatch, [False, True])
    monkeypatch.setattr(redis_client, "_RETRY_INTERVAL_S", 0.0)
    assert redis_client._get_redis() is None       # Redis not up yet
    assert redis_client._get_redis() is not None   # ...but it is on the next try
    assert calls["n"] == 2


def test_retries_are_rate_limited_by_the_cooldown(monkeypatch, fresh_redis_state):
    calls = _fake_redis_module(monkeypatch, [False])
    monkeypatch.setattr(redis_client, "_RETRY_INTERVAL_S", 1000.0)
    for _ in range(25):
        redis_client._get_redis()
    assert calls["n"] == 1, "a down Redis must not be re-dialled on every single call"


def test_unconfigured_redis_is_never_dialled(monkeypatch, fresh_redis_state):
    monkeypatch.delenv("REDIS_URL", raising=False)
    calls = _fake_redis_module(monkeypatch, [True])
    assert redis_client._get_redis() is None
    assert redis_client.available() is False
    assert calls["n"] == 0


def test_dedup_recovers_to_redis_once_it_comes_up(monkeypatch, fresh_redis_state):
    _fake_redis_module(monkeypatch, [False, True])
    monkeypatch.setattr(redis_client, "_RETRY_INTERVAL_S", 0.0)
    assert redis_client.available() is False
    assert redis_client.available() is True


def test_working_connection_is_kept_not_redialled(monkeypatch, fresh_redis_state):
    calls = _fake_redis_module(monkeypatch, [True])
    for _ in range(10):
        redis_client._get_redis()
    assert calls["n"] == 1


def test_lost_connection_uses_durable_fallback_then_reconnects(monkeypatch, fresh_redis_state):
    calls = _fake_redis_module(monkeypatch, [True])
    client = redis_client._get_redis()
    monkeypatch.setattr(redis_client, "_RETRY_INTERVAL_S", 1000.0)

    def failed_set(*args, **kwargs):
        raise ConnectionError("connection lost")

    monkeypatch.setattr(client, "set", failed_set)
    monkeypatch.setattr(notifier.db_conn, "query", lambda *args: [{"exists": 1}])
    assert notifier._already_notified("S1", CLASS_DATE, "09:00", "IT205") is True
    assert redis_client.available() is False
    assert calls["n"] == 1
    monkeypatch.setattr(redis_client, "_RETRY_INTERVAL_S", 0.0)
    assert redis_client.available() is True
    assert calls["n"] == 2


def test_fallback_still_dedups_in_a_single_process(fresh_redis_state, monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    assert redis_client.set_if_not_exists("k", 60) is True
    assert redis_client.set_if_not_exists("k", 60) is False


def test_fallback_store_purges_expired_keys_instead_of_growing_forever():
    fb = redis_client._InMemoryFallback()
    fb._MAX_ENTRIES = 50
    expired = time.time() - 10
    fb._store = {f"old{i}": expired for i in range(50)}
    fb._store["live"] = time.time() + 1000
    assert fb.set_if_not_exists("new", 60) is True
    assert len(fb._store) < 50
    assert "live" in fb._store and "new" in fb._store


def test_fallback_purge_never_drops_a_live_claim():
    fb = redis_client._InMemoryFallback()
    fb._MAX_ENTRIES = 5
    for i in range(5):
        assert fb.set_if_not_exists(f"live{i}", 1000) is True
    assert fb.set_if_not_exists("live0", 1000) is False  # still remembered after a purge pass


# ── 4. tracking_store ─────────────────────────────────────────────────────

@pytest.fixture
def store_file(tmp_path, monkeypatch):
    path = tmp_path / "tracking_flags.json"
    monkeypatch.setattr(tracking_store, "_STORE_PATH", str(path))
    return path


def test_concurrent_updates_for_different_users_are_all_kept(store_file, monkeypatch):
    """Without serialization each thread reads the same old file and the last
    writer discards everyone else's change. A small sleep after each read
    widens the race window so the lost updates are deterministic."""
    real_read = tracking_store._read_store

    def slow_read(*a, **k):
        data = real_read(*a, **k)
        time.sleep(0.01)
        return data

    monkeypatch.setattr(tracking_store, "_read_store", slow_read)
    users = [f"user{i}" for i in range(8)]
    threads = [
        threading.Thread(target=tracking_store.update_tracking_flags, args=(u, {"city": u}))
        for u in users
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    monkeypatch.setattr(tracking_store, "_read_store", real_read)
    for u in users:
        assert tracking_store.get_tracking_flags(u) == {"city": u}, f"{u}'s update was lost"


def test_unreadable_store_is_not_overwritten_and_wiped(store_file):
    tracking_store.update_tracking_flags("alice", {"dob": "1999-01-01"})
    tracking_store.update_tracking_flags("bob", {"dob": "2000-02-02"})
    store_file.write_text("{ this is not valid json")            # corruption / transient bad read
    tracking_store.update_tracking_flags("carol", {"dob": "2001-03-03"})
    # The old behaviour treated the file as {} and wrote back ONLY carol,
    # erasing alice and bob. The unreadable file must be left alone.
    assert store_file.read_text() == "{ this is not valid json"


def test_update_on_unreadable_store_reports_nothing_saved(store_file):
    store_file.write_text("not json")
    assert tracking_store.update_tracking_flags("carol", {"x": 1}) == {}


def test_missing_store_file_is_a_normal_empty_start(store_file):
    assert not store_file.exists()
    assert tracking_store.update_tracking_flags("alice", {"dob": "1999-01-01"}) == {"dob": "1999-01-01"}
    assert json.loads(store_file.read_text()) == {"alice": {"dob": "1999-01-01"}}


def test_null_value_still_removes_a_flag(store_file):
    tracking_store.update_tracking_flags("alice", {"a": 1, "b": 2})
    assert tracking_store.update_tracking_flags("alice", {"a": None}) == {"b": 2}


def test_reads_are_still_lenient_on_a_corrupt_file(store_file):
    store_file.write_text("garbage")
    assert tracking_store.get_tracking_flags("alice") == {}


def test_classes_in_the_same_slot_keep_one_order():
    """The database may return classes that share a slot in any order."""
    rows = [{"id": i, "day_of_week": 1, "start_time": "09:00", "end_time": "10:00", "course_code": code,
             "course_name": code, "session_type": "lab", "room": None, "faculty_name": None, "course_type": "core"}
            for i, code in (("b", "IC102"), ("a", "IC102"), ("c", "IC101"))]
    student = {"erp_id": "TEST", "role": "student", "current_year": 1, "current_sem": 1, "current_sec": "A", "dept": "ICT"}

    def timetable(found):
        batch = types.SimpleNamespace(master_rows=lambda *args: found, overrides=lambda erp_id: [], elective_ids=lambda erp_id: set(),
                                      elective_rows=lambda *args: [], lab_groups=lambda *args: [])
        return [slot["id"] for slot in service.get_effective_timetable(student, batch)["timetable"]]

    assert timetable(rows) == timetable(rows[::-1]) == ["c", "a", "b"]
