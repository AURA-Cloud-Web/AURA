"""Real Postgres transactions for durable memory and bounded concurrency."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
import subprocess
import sys

import psycopg2
import pytest

from db import connection
from pipeline.memory.postgres_memory import PostgresUserMemoryStore
from pipeline.memory.user_memory import _identity_key

pytestmark = pytest.mark.usefixtures("postgres_db")
IDENTITY = {"role": "student", "erp_id": "account-a"}


def test_account_thread_isolation_and_restart():
    store = PostgresUserMemoryStore()
    store.merge(IDENTITY, "hostel question", "one")
    store.merge(IDENTITY, "course question", "two")
    assert "hostel" not in store.get(IDENTITY, exclude_thread="one")
    assert store.get({"role": "student", "erp_id": "account-b"}) == ""
    assert store.get({"role": "faculty", "erp_id": "account-a"}) == ""
    server = Path(__file__).resolve().parents[1]
    script = """import sys
sys.path[:0] = sys.argv[1:3]
from pipeline.memory.postgres_memory import PostgresUserMemoryStore
text = PostgresUserMemoryStore().get({'role': 'student', 'erp_id': 'account-a'})
assert 'hostel question' in text and 'course question' in text
"""
    subprocess.run([sys.executable, "-c", script, str(server), str(server / "rag")], check=True, timeout=15)


def test_twenty_simultaneous_chats_preserve_every_thread():
    barrier = Barrier(20)
    def write(index):
        barrier.wait(timeout=10)
        store = PostgresUserMemoryStore()
        assert store.merge(IDENTITY, f"question-{index}", str(index))
        assert store.get(IDENTITY)
        return True
    with ThreadPoolExecutor(max_workers=20) as executor:
        assert all(executor.map(write, range(20)))
    assert PostgresUserMemoryStore().get(IDENTITY).count("## Prior Thread Memory") == 20
    assert connection.pool().maxconn == 3


def test_delete_is_durable_idempotent_and_preserves_other_threads():
    store = PostgresUserMemoryStore()
    store.merge(IDENTITY, "remove me", "one")
    store.merge(IDENTITY, "retain me", "two")
    assert store.delete(IDENTITY, "one")
    assert not store.delete(IDENTITY, "one")
    restarted = PostgresUserMemoryStore()
    assert "remove me" not in restarted.get(IDENTITY)
    assert "retain me" in restarted.get(IDENTITY)
    assert restarted.delete_all(IDENTITY)
    assert not restarted.delete_all(IDENTITY)
    assert restarted.get(IDENTITY) == ""


def test_expiry_is_enforced_and_merge_does_not_resurrect_old_content():
    store = PostgresUserMemoryStore()
    store.merge(IDENTITY, "expired question", "one")
    with connection.get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE user_memories SET expires_at = now() - interval '1 second'")
    assert store.get(IDENTITY) == ""
    store.merge(IDENTITY, "fresh question", "two")
    assert "expired" not in store.get(IDENTITY)
    assert "fresh" in store.get(IDENTITY)


def test_reads_are_not_blocked_by_account_writer_lock():
    store = PostgresUserMemoryStore()
    store.merge(IDENTITY, "existing question", "one")
    with connection.get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    ("aura:user-memory:" + _identity_key(IDENTITY),))
        assert "existing" in store.get(IDENTITY)


def test_failed_write_rolls_back_and_delete_reports_failure():
    store = PostgresUserMemoryStore()
    store.merge(IDENTITY, "old", "one")
    with connection.get_conn() as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE user_memories ADD CHECK (content NOT LIKE '%%new%%')")
    assert store.merge(IDENTITY, "new", "one") == ""
    assert "old" in store.get(IDENTITY)
    with connection.get_conn() as conn, conn.cursor() as cur:
        cur.execute("DROP TABLE user_memories")
    with pytest.raises(psycopg2.Error):
        store.delete_all(IDENTITY)


def test_concurrent_delete_and_merge_do_not_lose_unrelated_threads():
    store = PostgresUserMemoryStore()
    store.merge(IDENTITY, "to remove", "remove")
    store.merge(IDENTITY, "to keep", "keep")
    with ThreadPoolExecutor(max_workers=2) as executor:
        deleted = executor.submit(store.delete, IDENTITY, "remove")
        merged = executor.submit(store.merge, IDENTITY, "new thread", "new")
        assert deleted.result() and merged.result()
    text = store.get(IDENTITY)
    assert "to remove" not in text
    assert "to keep" in text and "new thread" in text
