"""Bugs found auditing the class-reminder notifier and its helpers. None of
these modules had any test coverage before.

1. Timezone: the backend image is python:3.11-slim with no TZ set (UTC), but
   timetable start_time values are IST wall-clock. The scheduler and
   find_slots_starting_in used a naive datetime.now(), so every reminder
   fired 5.5 hours off.
2. notifier._already_notified promised a durable notification_log fallback
   (in its docstring and the migration's schema comment, which even grants
   SELECT for it) that was never implemented.
3. redis_client cached the FIRST failed connect for the life of the process,
   so a worker that started before Redis was ready never used Redis again.
   Its in-memory fallback also never purged expired keys.
4. tracking_store.update_tracking_flags lost concurrent updates, and treated
   an unreadable file as empty -- then wrote back only one user, erasing
   everyone else's flags.
"""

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
