"""Database tests require an explicitly supplied disposable Postgres service."""
import datetime
import os
import sys
import threading
import uuid
from pathlib import Path

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import make_dsn
import pytest

TESTS_DIR = Path(__file__).resolve().parent
SERVER = TESTS_DIR.parent
for _p in (str(SERVER / "rag"), str(SERVER), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from db import connection

@pytest.fixture(autouse=True)
def _ordinary_weeks(request, monkeypatch):
    """Tests that book "next Wednesday" get the same week whatever today is: no holiday, exam or break in it."""
    if not request.path.name.startswith(("test_calendar_", "test_timetable_agent")):
        return
    from pipeline.timetable import academic_calendar

    long_ago = datetime.date(2000, 1, 1)
    for name, value in {"HOLIDAYS": frozenset(), "EXAMS": (), "BREAKS": (), "TREATED_AS": {}, "COVERAGE": (long_ago, long_ago)}.items():
        monkeypatch.setattr(academic_calendar, name, value)


@pytest.fixture(autouse=True)
def _closed_breakers():
    """Breakers are process-wide; one test's outage must not pause the next one's calls."""
    from pipeline.google_calendar.retry import google_breaker
    from pipeline.retrieval.pinecone_client import embedding_breaker, search_breaker

    for breaker in (google_breaker, search_breaker, embedding_breaker):
        breaker.reset()
    yield


@pytest.fixture
def postgres_db(monkeypatch):
    dsn = os.getenv("AURA_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Requires disposable AURA_TEST_POSTGRES_DSN")
    schema = "phase3_" + uuid.uuid4().hex
    admin = psycopg2.connect(dsn)
    migrations = Path(__file__).resolve().parents[1] / "db/migrations"
    with admin, admin.cursor() as cur:
        cur.execute((migrations / "000_create_aura_app.sql").read_text())
        cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        cur.execute((migrations / "016_chat_memory.sql").read_text())
        cur.execute((migrations / "031_row_level_security.sql").read_text())
        cur.execute((migrations / "036_profiles_and_deleted_chats.sql").read_text())
    scoped_dsn = make_dsn(dsn, options=f"-csearch_path={schema}")
    monkeypatch.setenv("AUTH_DB_URL", scoped_dsn)
    monkeypatch.setattr(connection, "_pool", None)
    monkeypatch.setattr(connection, "AUTH_DB_POOL_MIN", 1)
    monkeypatch.setattr(connection, "AUTH_DB_POOL_MAX", 3)
    monkeypatch.setattr(connection, "_checkout_slots", threading.BoundedSemaphore(3))
    try:
        yield scoped_dsn
    finally:
        if connection._pool is not None:
            connection._pool.closeall()
        with admin, admin.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        admin.close()


@pytest.fixture
def isolated_sqlite_vault(tmp_path, monkeypatch):
    """Isolated SQLite Google Calendar vault + OAuth/JWT env fixture."""
    from helpers import setup_isolated_sqlite_vault

    return setup_isolated_sqlite_vault(tmp_path, monkeypatch)


_without_a_service = []


def pytest_runtest_logreport(report):
    if report.skipped and "disposable" in str(report.longrepr):
        _without_a_service.append(report.nodeid)


def pytest_sessionfinish(session):
    """In CI the database and Redis are there, so a test that skips for want of one is a mistake."""
    if _without_a_service and os.getenv("AURA_TEST_SERVICES_EXPECTED") == "true":
        print("\nSkipped without a database or Redis:", *_without_a_service, sep="\n  ")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
