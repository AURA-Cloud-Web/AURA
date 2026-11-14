"""Database tests require an explicitly supplied disposable Postgres service."""
import os
import sys
import threading
import uuid
from pathlib import Path

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import make_dsn
import pytest

SERVER = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SERVER), str(SERVER / "rag")]
from db import connection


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
