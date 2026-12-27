"""db.connection.pool() lazy-init race fix: a burst of concurrent first
callers must build exactly one ThreadedConnectionPool, not one per racing
thread, and the pool size must be env-tunable."""

import threading
import time
from types import SimpleNamespace

import pytest

from db import connection as db_conn


@pytest.fixture(autouse=True)
def _isolate_pool(monkeypatch):
    monkeypatch.setattr(db_conn, "_pool", None)
    monkeypatch.setenv("AUTH_DB_URL", "postgresql://user:pass@localhost:5432/testdb")
    yield
    monkeypatch.setattr(db_conn, "_pool", None)


def test_pool_built_exactly_once_under_concurrent_first_callers(monkeypatch):
    build_calls = []

    class FakePool:
        def __init__(self, **kwargs):
            build_calls.append(kwargs)
            time.sleep(0.05)  # widen the race window the lock must close

    monkeypatch.setattr(db_conn.psycopg2.pool, "ThreadedConnectionPool", FakePool)

    results = []
    threads = [
        threading.Thread(target=lambda: results.append(db_conn.pool()))
        for _ in range(10)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(build_calls) == 1, "the pool must be built exactly once, not once per racing thread"
    assert len({id(r) for r in results}) == 1, "every caller must get the same pool object"


def test_pool_defaults_fit_the_free_host(monkeypatch):
    monkeypatch.delenv("AUTH_DB_POOL_MIN", raising=False)
    monkeypatch.delenv("AUTH_DB_POOL_MAX", raising=False)
    monkeypatch.setattr(db_conn, "AUTH_DB_POOL_MIN", 1)
    monkeypatch.setattr(db_conn, "AUTH_DB_POOL_MAX", 8)
    captured = {}

    class FakePool:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(db_conn.psycopg2.pool, "ThreadedConnectionPool", FakePool)

    db_conn.pool()
    assert captured["minconn"] == 1 and captured["maxconn"] == 8


def test_pool_size_env_override(monkeypatch):
    monkeypatch.setenv("AUTH_DB_POOL_MIN", "5")
    monkeypatch.setenv("AUTH_DB_POOL_MAX", "40")
    monkeypatch.setattr(db_conn, "AUTH_DB_POOL_MIN", 5)
    monkeypatch.setattr(db_conn, "AUTH_DB_POOL_MAX", 40)
    captured = {}

    class FakePool:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(db_conn.psycopg2.pool, "ThreadedConnectionPool", FakePool)

    db_conn.pool()
    assert captured["minconn"] == 5 and captured["maxconn"] == 40


def test_already_built_pool_never_touches_the_lock(monkeypatch):
    sentinel = object()
    monkeypatch.setattr(db_conn, "_pool", sentinel)
    monkeypatch.setattr(db_conn, "_pool_lock", SimpleNamespace(
        __enter__=lambda *a: pytest.fail("lock must not be entered on the fast path"),
        __exit__=lambda *a: None,
    ))
    assert db_conn.pool() is sentinel


def test_exhaustion_retries_keep_one_pool_and_respect_capacity(monkeypatch):
    from unittest.mock import MagicMock
    import psycopg2.pool
    existing = MagicMock()
    existing.getconn.side_effect = psycopg2.pool.PoolError("connection pool exhausted")
    monkeypatch.setattr(db_conn, "_pool", existing)
    initialize = MagicMock()
    monkeypatch.setattr(db_conn, "_init_pool", initialize)
    monkeypatch.setattr(db_conn.time, "sleep", lambda seconds: None)
    with pytest.raises(psycopg2.pool.PoolError):
        db_conn.query("SELECT 1")
    assert existing.getconn.call_count == 3
    assert db_conn.pool() is existing
    initialize.assert_not_called()


def test_broken_connection_is_discarded_without_replacing_pool(monkeypatch):
    from unittest.mock import MagicMock
    import psycopg2
    existing = MagicMock()
    connection = existing.getconn.return_value
    monkeypatch.setattr(db_conn, "_pool", existing)
    with pytest.raises(psycopg2.InterfaceError):
        with db_conn.get_conn():
            raise psycopg2.InterfaceError("connection lost")
    existing.putconn.assert_called_once_with(connection, close=True)
    assert db_conn.pool() is existing


# ── Time limits ─────────────────────────────────────────────────────────────

def test_pool_bounds_the_wait_for_a_silent_database(monkeypatch):
    captured = {}
    monkeypatch.setattr(db_conn.psycopg2.pool, "ThreadedConnectionPool", lambda **kwargs: captured.update(kwargs))
    monkeypatch.setenv("AUTH_DB_CONNECT_TIMEOUT_S", "7")
    db_conn.pool()
    assert captured["connect_timeout"] == 7
    assert captured["keepalives"] == 1
    assert captured["connection_factory"] is db_conn._BoundedConnection


def test_a_cancelled_statement_is_not_run_again():
    calls = []

    def slow():
        calls.append(1)
        raise db_conn.psycopg2.errors.QueryCanceled()

    with pytest.raises(db_conn.psycopg2.errors.QueryCanceled):
        db_conn._with_retries(slow)
    assert calls == [1]


def test_the_server_cancels_a_slow_statement_and_the_connection_survives(postgres_db, monkeypatch):
    monkeypatch.setenv("AUTH_DB_STATEMENT_TIMEOUT_S", "1")
    monkeypatch.setattr(db_conn, "_pool", None)
    backend = db_conn.query("SELECT pg_backend_pid() AS pid")[0]["pid"]
    started = time.monotonic()
    with pytest.raises(db_conn.psycopg2.errors.QueryCanceled):
        db_conn.query("SELECT pg_sleep(5)")
    assert time.monotonic() - started < 3
    assert db_conn.query("SELECT pg_backend_pid() AS pid")[0]["pid"] == backend
