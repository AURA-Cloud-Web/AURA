"""Old log rows are deleted from a real PostgreSQL, and nothing else is."""
from pathlib import Path

import pytest

from db import connection
from pipeline import log_retention


@pytest.fixture
def logs(postgres_db):
    migrations = Path(connection.__file__).parent / "migrations"
    for name in ("003_latency_logs.sql", "013_query_trace_logs.sql"):
        connection.execute((migrations / name).read_text(encoding="utf-8"))
    connection.execute(
        """INSERT INTO latency_logs (guardrail_time, retrieval_time, generation_time, total_time, created_at)
           SELECT 0, 0, 0, 0, now() - n * interval '1 day' FROM generate_series(1, 200) n"""
    )
    connection.execute(
        """INSERT INTO query_trace_logs (user_role, query_text, status, created_at)
           SELECT 'guest', 'q', 'passed', now() - n * interval '1 day' FROM generate_series(1, 100) n"""
    )
    log_retention._stop.clear()


def _count(table):
    return connection.query(f"SELECT count(*) AS n FROM {table}")[0]["n"]


def test_deletes_only_rows_past_the_limit_in_small_steps(logs, monkeypatch):
    monkeypatch.setattr(log_retention, "BATCH", 7)
    # Day 90 itself is a moment too old by the time the query runs.
    assert log_retention.delete_old_rows(90) == 111 + 11
    assert (_count("latency_logs"), _count("query_trace_logs")) == (89, 89)
    assert log_retention.delete_old_rows(90) == 0


def test_stops_between_steps_when_the_server_stops(logs):
    log_retention.stop()
    assert log_retention.delete_old_rows(90) == 0
    assert _count("latency_logs") == 200


@pytest.mark.parametrize("raw, days", [("", 90), ("30", 30), ("0", 0), ("-5", 0), ("ninety", 0)])
def test_a_wrong_setting_never_deletes(monkeypatch, raw, days):
    monkeypatch.setenv("AURA_LOG_RETENTION_DAYS", raw)
    assert log_retention.retention_days() == days


def test_zero_days_starts_nothing(monkeypatch):
    monkeypatch.setenv("AUTH_DB_URL", "postgresql://unused")
    monkeypatch.setenv("AURA_LOG_RETENTION_DAYS", "0")
    monkeypatch.setattr(log_retention, "_thread", None)
    log_retention.start()
    assert log_retention._thread is None
