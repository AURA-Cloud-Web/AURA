"""Tests for user persistent memory (InMemory, Redis, Postgres), memory routes, and tracking flags."""

from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth import Identity
from api.request_context import AcademicScopeResolver
from api.routes.memory_routes import router as memory_router
from pipeline.memory.postgres_memory import PostgresUserMemoryStore
from pipeline.memory.user_memory import (
    DEFAULT_USER_MEMORY_TTL_SECONDS,
    InMemoryUserMemoryStore,
    RedisUserMemoryStore,
    _build_store,
    _delete_memory,
    _identity_key,
    _merge_memory,
    reset_user_memory_store_for_tests,
)
from pipeline.personal_data.tracking_store import get_tracking_flags, update_tracking_flags
from pipeline.tests.helpers_rag import make_identity_headers

STUDENT = {"role": "student", "erp_id": "202401001"}


# ── InMemory & Redis UserMemoryStore ─────────────────────────────────────────


def test_user_memory_merges_thread_summaries_for_signed_in_user():
    store = InMemoryUserMemoryStore()
    identity = {"role": "student", "email": "student@dau.ac.in", "erp_id": "202401001"}

    assert store.get(identity) == ""
    store.merge(identity, "User prefers concise answers.", thread_id="t1")
    store.merge(identity, "User is working on timetable questions.", thread_id="t2")

    memory = store.get(identity)
    assert "User prefers concise answers." in memory
    assert "User is working on timetable questions." in memory
    assert memory.count("## Prior Thread Memory") == 2

    store.merge(identity, "User prefers concise answers, with examples.", thread_id="t1")
    memory = store.get(identity)
    assert memory.count("## Prior Thread Memory") == 2
    assert "with examples." in memory


def test_user_memory_ignores_guest_identity():
    store = InMemoryUserMemoryStore()
    guest = {"role": "guest", "erp_id": "GUEST-123"}
    assert _identity_key(guest) is None
    assert store.merge(guest, "Do not persist this.") == ""
    assert store.get(guest) == ""


def test_identity_key_prefers_stable_erp_id_over_email():
    with_email = {"role": "student", "email": "student@dau.ac.in", "erp_id": "202401001"}
    without_email = {"role": "student", "erp_id": "202401001"}
    assert _identity_key(with_email) == _identity_key(without_email)


def test_merge_replaces_evolving_summary_for_same_thread():
    existing = _merge_memory("", "User is comparing electives.", thread_id="t1")
    merged = _merge_memory(existing, "User is comparing electives and wants a timetable-safe option.", thread_id="t1")
    assert "timetable-safe option" in merged
    assert merged.count("## Prior Thread Memory") == 1
    assert "electives.\n" not in merged


def test_get_excludes_current_thread_and_orders_newest_first():
    store = InMemoryUserMemoryStore()
    store.merge(STUDENT, "Asked about hostel fees.", thread_id="t1")
    store.merge(STUDENT, "Asked about elective clashes.", thread_id="t2")

    injected = store.get(STUDENT, exclude_thread="t2")
    assert "hostel fees" in injected
    assert "elective clashes" not in injected

    full = store.get(STUDENT)
    assert full.index("elective clashes") < full.index("hostel fees")


def test_redis_user_memory_soft_fails_when_redis_is_down():
    import redis

    client = MagicMock()
    client.get.side_effect = redis.RedisError("redis down")
    client.pipeline.side_effect = redis.RedisError("redis down")
    with patch("redis.Redis.from_url", return_value=client):
        store = RedisUserMemoryStore("redis://localhost:6379/0")

    assert store.get(STUDENT) == ""
    assert store.merge(STUDENT, "summary") == ""


def test_redis_user_memory_sets_retention_ttl():
    class FakePipe:
        def __init__(self):
            self.set_calls = []
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def watch(self, _key): return None
        def get(self, _key): return ""
        def multi(self): return None
        def set(self, key, value, ex=None): self.set_calls.append((key, value, ex))
        def execute(self): return [True]

    pipe = FakePipe()
    client = MagicMock()
    client.pipeline.return_value = pipe
    client.get.return_value = ""
    with patch("redis.Redis.from_url", return_value=client):
        store = RedisUserMemoryStore("redis://localhost:6379/0")

    store.merge(STUDENT, "summary")
    assert pipe.set_calls and pipe.set_calls[0][2] == DEFAULT_USER_MEMORY_TTL_SECONDS


def test_delete_removes_one_thread_and_preserves_siblings():
    store = InMemoryUserMemoryStore()
    store.merge(STUDENT, "Asked about hostel fees.", thread_id="t1")
    store.merge(STUDENT, "Asked about elective clashes.", thread_id="t2")

    assert store.delete(STUDENT, "t1") is True
    memory = store.get(STUDENT)
    assert "hostel fees" not in memory and "elective clashes" in memory
    assert memory.count("## Prior Thread Memory") == 1
    assert store.delete(STUDENT, "t1") is False
    assert "elective clashes" in store.get(STUDENT)


def test_delete_all_clears_identity():
    store = InMemoryUserMemoryStore()
    other = {"role": "student", "erp_id": "202401002"}
    store.merge(STUDENT, "Mine.", thread_id="t1")
    store.merge(other, "Theirs.", thread_id="t9")

    assert store.delete_all(STUDENT) is True
    assert store.get(STUDENT) == ""
    assert "Theirs." in store.get(other)
    assert store.delete_all(STUDENT) is False


def test_delete_is_noop_for_guest_and_empty_thread_id():
    store = InMemoryUserMemoryStore()
    guest = {"role": "guest", "erp_id": "GUEST-123"}
    store.merge(STUDENT, "Keep me.", thread_id="t1")
    assert store.delete(guest, "t1") is False
    assert store.delete_all(guest) is False
    assert store.delete(STUDENT, "") is False
    assert "Keep me." in store.get(STUDENT)


def test_delete_memory_helper_filters_by_thread_id():
    existing = _merge_memory("", "Alpha.", thread_id="a")
    existing = _merge_memory(existing, "Beta.", thread_id="b")

    remaining, removed = _delete_memory(existing, "a")
    assert removed is True and "Alpha." not in remaining and "Beta." in remaining and "(tid: b;" in remaining

    remaining2, removed2 = _delete_memory(remaining, "missing")
    assert removed2 is False and remaining2 == remaining


def test_redis_delete_uses_watch_and_preserves_ttl():
    existing = _merge_memory("", "Alpha.", thread_id="a")
    existing = _merge_memory(existing, "Beta.", thread_id="b")

    class FakePipe:
        def __init__(self):
            self.set_calls, self.delete_calls, self.unwatch_calls = [], [], 0
            self._value = existing
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def watch(self, _key): return None
        def get(self, _key): return self._value
        def ttl(self, _key): return 12_345
        def multi(self): return None
        def set(self, key, value, ex=None):
            self.set_calls.append((key, value, ex))
            self._value = value
        def delete(self, key):
            self.delete_calls.append(key)
            self._value = ""
        def unwatch(self): self.unwatch_calls += 1
        def execute(self): return [True]

    pipe = FakePipe()
    client = MagicMock()
    client.pipeline.return_value = pipe
    client.get.side_effect = lambda _key: pipe._value
    client.ttl.return_value = 12_345
    with patch("redis.Redis.from_url", return_value=client):
        store = RedisUserMemoryStore("redis://localhost:6379/0")

    assert store.delete(STUDENT, "a") is True
    assert pipe.set_calls and pipe.set_calls[0][2] == 12_345
    assert "Alpha." not in pipe.set_calls[0][1] and "Beta." in pipe.set_calls[0][1]
    assert not pipe.delete_calls

    pipe.set_calls.clear()
    assert store.delete(STUDENT, "missing") is False
    assert pipe.unwatch_calls == 1 and not pipe.set_calls


def test_redis_delete_retries_on_watch_error():
    import redis

    existing = _merge_memory("", "Alpha.", thread_id="a")
    existing = _merge_memory(existing, "Beta.", thread_id="b")

    class FlakyPipe:
        def __init__(self):
            self.attempts, self.set_calls, self._value, self._pending = 0, [], existing, None
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def watch(self, _key): return None
        def get(self, _key): return self._value
        def ttl(self, _key): return -1
        def multi(self): return None
        def set(self, key, value, ex=None): self._pending = (key, value, ex)
        def delete(self, key): self._pending = ("__del__", key, None)
        def unwatch(self): return None
        def execute(self):
            self.attempts += 1
            if self.attempts == 1:
                self._pending = None
                raise redis.WatchError("concurrent writer")
            if self._pending and self._pending[0] != "__del__":
                self.set_calls.append(self._pending)
                self._value = self._pending[1]
            self._pending = None
            return [True]

    pipe = FlakyPipe()
    client = MagicMock()
    client.pipeline.return_value = pipe
    client.get.side_effect = lambda _key: pipe._value
    client.ttl.return_value = -1
    with patch("redis.Redis.from_url", return_value=client):
        store = RedisUserMemoryStore("redis://localhost:6379/0")

    assert store.delete(STUDENT, "a") is True
    assert pipe.attempts == 2 and len(pipe.set_calls) == 1
    assert "Alpha." not in pipe.set_calls[0][1] and "Beta." in pipe.set_calls[0][1]


def test_redis_delete_all_and_guest_noop():
    client = MagicMock()
    client.delete.return_value = 1
    with patch("redis.Redis.from_url", return_value=client):
        store = RedisUserMemoryStore("redis://localhost:6379/0")

    assert store.delete_all(STUDENT) is True
    assert client.delete.call_count == 1
    assert store.delete({"role": "guest", "erp_id": "GUEST-1"}, "t1") is False
    assert store.delete_all({"role": "guest", "erp_id": "GUEST-1"}) is False
    assert client.delete.call_count == 1


# ── Postgres backend selection & graceful failure ────────────────────────────


def test_postgres_is_default_in_production(monkeypatch):
    monkeypatch.delenv("AURA_MEMORY_BACKEND", raising=False)
    monkeypatch.setenv("AURA_ENV", "production")
    assert isinstance(_build_store(), PostgresUserMemoryStore)
    monkeypatch.setenv("AURA_MEMORY_BACKEND", "langgraph")
    with pytest.raises(ValueError):
        _build_store()


def test_outage_degrades_reads_and_merges_but_reports_deletion_failure(monkeypatch):
    monkeypatch.setattr("pipeline.memory.postgres_memory.get_conn", lambda: (_ for _ in ()).throw(RuntimeError("offline")))
    store = PostgresUserMemoryStore()
    identity = {"role": "student", "erp_id": "account-a"}
    assert store.get(identity) == ""
    assert store.merge(identity, "question", "one") == ""
    with pytest.raises(RuntimeError):
        store.delete_all(identity)


def test_guests_never_access_postgres(monkeypatch):
    monkeypatch.setattr("pipeline.memory.postgres_memory.get_conn", lambda: pytest.fail("guest accessed database"))
    store = PostgresUserMemoryStore()
    guest = {"role": "guest", "erp_id": "g"}
    assert store.get(guest) == ""
    assert store.merge(guest, "question", "one") == ""
    assert store.delete(guest, "one") is False
    assert store.delete_all(guest) is False


def test_invalid_ttl_is_rejected():
    with pytest.raises(ValueError):
        PostgresUserMemoryStore(ttl=0)


# ── HTTP /memory routes ──────────────────────────────────────────────────────


@pytest.fixture
def client_and_store():
    store = InMemoryUserMemoryStore()
    reset_user_memory_store_for_tests(store)
    app = FastAPI()
    app.include_router(memory_router)
    with TestClient(app) as client:
        yield client, store
    reset_user_memory_store_for_tests()


def test_delete_thread_removes_only_that_conversation(client_and_store):
    client, store = client_and_store
    store.merge(STUDENT, "Asked about hostel fees.", thread_id="t1")
    store.merge(STUDENT, "Asked about elective clashes.", thread_id="t2")

    res = client.delete("/memory/thread/t1", headers=make_identity_headers())
    assert res.status_code == 200 and res.json() == {"ok": True, "deleted": True}
    remaining = store.get(STUDENT)
    assert "hostel fees" not in remaining and "elective clashes" in remaining


def test_delete_thread_is_idempotent(client_and_store):
    client, _store = client_and_store
    res = client.delete("/memory/thread/never-existed", headers=make_identity_headers())
    assert res.status_code == 200 and res.json() == {"ok": True, "deleted": False}


def test_delete_all_clears_every_block(client_and_store):
    client, store = client_and_store
    store.merge(STUDENT, "One.", thread_id="t1")
    store.merge(STUDENT, "Two.", thread_id="t2")

    res = client.delete("/memory", headers=make_identity_headers())
    assert res.status_code == 200 and res.json() == {"ok": True, "deleted": True}
    assert store.get(STUDENT) == ""


def test_guest_delete_is_a_successful_noop(client_and_store):
    client, _store = client_and_store
    res = client.delete("/memory/thread/t1", headers=make_identity_headers(role="guest", erp_id="GUEST-1"))
    assert res.status_code == 200 and res.json() == {"ok": True, "deleted": False}


def test_delete_requires_authentication(client_and_store):
    client, store = client_and_store
    store.merge(STUDENT, "Private.", thread_id="t1")
    assert client.delete("/memory/thread/t1").status_code == 401
    other = make_identity_headers(erp_id="202409999")
    assert client.delete("/memory/thread/t1", headers=other).json()["deleted"] is False
    assert "Private." in store.get(STUDENT)


# ── Tracking flags ───────────────────────────────────────────────────────────


def test_get_and_update_tracking_flags(tmp_path):
    file_path = tmp_path / "tracking_flags.json"
    with patch("pipeline.personal_data.tracking_store._STORE_PATH", str(file_path)):
        assert get_tracking_flags("student1") == {}
        assert update_tracking_flags("student1", {"dob": "1999-01-01", "likes": "pizza"}) == {
            "dob": "1999-01-01", "likes": "pizza",
        }
        assert update_tracking_flags("student1", {"likes": "pasta", "city": "NYC"}) == {
            "dob": "1999-01-01", "likes": "pasta", "city": "NYC",
        }
        update_tracking_flags("student2", {"city": "London"})
        assert get_tracking_flags("student1") == {"dob": "1999-01-01", "likes": "pasta", "city": "NYC"}
        assert get_tracking_flags("student2") == {"city": "London"}


@patch("pipeline.personal_data.tracking_store.get_tracking_flags")
def test_academic_scope_resolver_includes_tracking_flags(mock_get_tracking_flags):
    mock_get_tracking_flags.return_value = {"dob": "2000-01-01"}
    resolver = AcademicScopeResolver()
    assert resolver.resolve(Identity(erp_id="fac1", role="faculty"), "faculty").tracking_flags == {"dob": "2000-01-01"}
    with patch("db.connection.query", return_value=[]):
        assert resolver.resolve(Identity(erp_id="stu1", role="student"), "student").tracking_flags == {"dob": "2000-01-01"}


def test_a_new_chat_does_not_keep_the_old_ones_for_longer(monkeypatch):
    from pipeline.memory import user_memory

    monkeypatch.setattr(user_memory, "_today", lambda: "2026-01-01")
    old = _merge_memory("", "Asked about hostels.", thread_id="a")
    assert "day: 2026-01-01" in old
    monkeypatch.undo()
    assert user_memory._display_from_storage(old) == ""
    assert "hostels" not in _merge_memory(old, "Asked about fees.", thread_id="b")
    undated = "## Prior Thread Memory (tid: a)\nAsked about buses."
    assert "buses" in _merge_memory(undated, "Asked about fees.", thread_id="b")
