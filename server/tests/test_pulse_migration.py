from types import SimpleNamespace

import psycopg2
from psycopg2 import sql
import pytest

from db.migrate_pulse_authors import migrate, status
from pipeline.campus_pulse import author


def test_pulse_migration_preserves_ownership_once(postgres_db, monkeypatch):
    for name in ("AURA_PULSE_AUTHOR_SECRET", "AURA_PULSE_LEGACY_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("INTERNAL_RESOLVE_SECRET", "old" * 12)
    identity = SimpleNamespace(role="student", email="Test@dau.ac.in")
    previous = author(identity)
    tables = ["campus_reviews", "campus_hostel_issues", "campus_issue_votes", "campus_reports"]
    conn = psycopg2.connect(postgres_db)
    try:
        with conn, conn.cursor() as cur:
            for table in tables:
                column = "reporter_hash" if table == "campus_reports" else "author_hash"
                cur.execute(sql.SQL("CREATE TABLE {} ({} char(64) PRIMARY KEY)").format(sql.Identifier(table), sql.Identifier(column)))
                cur.execute(sql.SQL("INSERT INTO {} VALUES (%s)").format(sql.Identifier(table)), (previous,))
            cur.execute("ALTER TABLE campus_reviews ADD author_programme text, ADD author_entry_year smallint")
        assert status(conn).startswith("Shared key")
        monkeypatch.setenv("AURA_PULSE_AUTHOR_SECRET", "old" * 12)
        with pytest.raises(ValueError, match="independent"):
            status(conn)
        monkeypatch.setenv("AURA_PULSE_AUTHOR_SECRET", "new" * 12)
        assert status(conn).startswith("Dedicated key")
        monkeypatch.delenv("AURA_PULSE_AUTHOR_SECRET")
        monkeypatch.setenv("AURA_PULSE_LEGACY_KEY", "old" * 12)
        assert author(identity) is None
        with pytest.raises(ValueError, match="independent"):
            status(conn)
        monkeypatch.setenv("AURA_PULSE_AUTHOR_SECRET", "new" * 12)
        assert "Maintenance keys" in status(conn)
        migrate(conn)
        with conn, conn.cursor() as cur:
            cur.execute("SELECT author_hash, author_programme FROM campus_reviews")
            assert cur.fetchone() == (previous, None)
        migrate(conn, apply=True)
        with pytest.raises(psycopg2.errors.UndefinedColumn):
            migrate(conn, apply=True)
        monkeypatch.setenv("INTERNAL_RESOLVE_SECRET", "rotated")
        assert status(conn).startswith("Legacy columns removed")
        current = author(identity)
        assert current and current != previous
        with conn, conn.cursor() as cur:
            for table in tables:
                cur.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(table)))
                assert cur.fetchall() == [(current,)]
        monkeypatch.delenv("AURA_PULSE_LEGACY_KEY")
        with pytest.raises(ValueError, match="independent"):
            status(conn)
    finally:
        conn.close()
