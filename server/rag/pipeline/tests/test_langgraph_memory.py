import sqlite3
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import get_context

import pytest

from pipeline.memory.langgraph_memory import LangGraphUserMemoryStore, default_memory_path

IDENTITY = {"role": "student", "erp_id": "account-a"}


def _write_process(path, number):
    store = LangGraphUserMemoryStore(path)
    return bool(store.merge(IDENTITY, f"process-{number}", f"thread-{number}"))


def test_durable_memory_isolates_accounts_threads_and_guests(tmp_path):
    path = tmp_path / "memory.db"
    store = LangGraphUserMemoryStore(path)
    store.merge(IDENTITY, "hostel question", "one")
    store.merge(IDENTITY, "course question", "two")
    restarted = LangGraphUserMemoryStore(path)
    assert "hostel question" in restarted.get(IDENTITY)
    assert "hostel question" not in restarted.get(IDENTITY, exclude_thread="one")
    assert restarted.get({"role": "student", "erp_id": "account-b"}) == ""
    guest = {"role": "guest", "erp_id": "account-a"}
    assert restarted.merge(guest, "never store", "one") == ""
    assert restarted.get(guest) == ""
    assert path.stat().st_mode & 0o777 == 0o600


def test_concurrent_memory_updates_do_not_lose_threads(tmp_path):
    path = tmp_path / "memory.db"
    def write(n):
        return LangGraphUserMemoryStore(path).merge(IDENTITY, f"question-{n}", str(n))
    with ThreadPoolExecutor(max_workers=8) as executor:
        assert all(executor.map(write, range(16)))
    memory = LangGraphUserMemoryStore(path).get(IDENTITY)
    assert memory.count("## Prior Thread Memory") == 16


def test_memory_is_shared_across_processes(tmp_path):
    path = str(tmp_path / "memory.db")
    with get_context("spawn").Pool(3) as pool:
        assert all(pool.starmap(_write_process, [(path, n) for n in range(6)]))
    assert LangGraphUserMemoryStore(path).get(IDENTITY).count("## Prior Thread Memory") == 6


def test_deletion_removes_persisted_content_and_is_idempotent(tmp_path):
    path = tmp_path / "memory.db"
    store = LangGraphUserMemoryStore(path)
    store.merge(IDENTITY, "unique-private-marker", "one")
    store.merge(IDENTITY, "retain this", "two")
    assert store.delete(IDENTITY, "one") is True
    assert store.delete(IDENTITY, "one") is False
    assert "unique-private-marker" not in store.get(IDENTITY)
    assert b"unique-private-marker" not in path.read_bytes()
    assert "retain this" in store.get(IDENTITY)
    assert store.delete_all(IDENTITY) is True
    assert store.get(IDENTITY) == ""


def test_expiry_is_enforced_without_resurrecting_old_memory(tmp_path):
    path = tmp_path / "memory.db"
    store = LangGraphUserMemoryStore(path)
    store.merge(IDENTITY, "expired question", "one")
    with sqlite3.connect(path) as db:
        db.execute("UPDATE memories SET expires=0")
    assert store.get(IDENTITY) == ""
    store.merge(IDENTITY, "fresh question", "two")
    assert "expired" not in store.get(IDENTITY)


def test_read_is_not_blocked_by_a_writer_holding_the_lock(tmp_path):
    path = tmp_path / "memory.db"
    store = LangGraphUserMemoryStore(path)
    store.merge(IDENTITY, "hostel question", "one")
    writer = sqlite3.connect(path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    try:
        assert "hostel question" in store.get(IDENTITY)
    finally:
        writer.execute("ROLLBACK")
        writer.close()


def test_failed_transaction_rolls_back_and_deletion_reports_failure(tmp_path):
    path = tmp_path / "memory.db"
    store = LangGraphUserMemoryStore(path)
    store.merge(IDENTITY, "old", "one")
    with sqlite3.connect(path) as db:
        db.execute("CREATE TRIGGER fail_update BEFORE UPDATE ON memories "
                   "BEGIN SELECT RAISE(ABORT, 'write unavailable'); END")
    assert store.merge(IDENTITY, "new", "one") == ""
    assert "old" in store.get(IDENTITY)
    unavailable = LangGraphUserMemoryStore(tmp_path / "directory")
    unavailable.path.mkdir()
    assert unavailable.get(IDENTITY) == ""
    with pytest.raises(OSError):
        unavailable.delete_all(IDENTITY)


def test_memory_backend_and_production_path(monkeypatch, tmp_path):
    from pipeline.memory.user_memory import _build_store
    monkeypatch.delenv("AURA_MEMORY_BACKEND", raising=False)
    monkeypatch.delenv("AURA_LANGGRAPH_MEMORY_DB", raising=False)
    monkeypatch.setenv("AURA_ENV", "production")
    assert str(default_memory_path()) == "/var/lib/aura/langgraph_memory.db"
    assert isinstance(_build_store(), LangGraphUserMemoryStore)
    monkeypatch.setenv("AURA_LANGGRAPH_MEMORY_DB", str(tmp_path / "override.db"))
    assert default_memory_path() == tmp_path / "override.db"
