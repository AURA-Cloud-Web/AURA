"""The database itself keeps one person's private rows from another."""
import os

import psycopg2
import psycopg2.extras
import pytest

from db import chat_history, connection
from db.connection import as_person, execute, query

pytestmark = pytest.mark.usefixtures("postgres_db")
ANN, BEN = "ann@example.test", "ben@example.test"


@pytest.fixture(autouse=True)
def two_people():
    for subject in (ANN, BEN):
        assert chat_history.save(subject, [{"id": "t", "title": subject, "messages": []}], 1)


def subjects():
    # No WHERE clause, on purpose: the mistake that row security is there for.
    return sorted(row["subject"] for row in query("SELECT subject FROM chat_history"))


def test_a_query_without_a_where_clause_sees_one_person():
    with as_person(ANN):
        assert subjects() == [ANN]
    assert subjects() == [ANN, BEN]


def test_nobody_can_change_or_add_rows_of_another_person():
    with as_person(ANN):
        execute("DELETE FROM chat_history")
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            execute("INSERT INTO chat_history VALUES ('new@example.test', '[]', 1)")
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            execute("INSERT INTO chat_history VALUES (%s, '[]', 1) "
                    "ON CONFLICT (subject) DO UPDATE SET threads = '[]'", (BEN,))
    assert subjects() == [BEN]


def test_the_limit_ends_with_the_transaction():
    with as_person(ANN), connection.get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT current_user AS name")
        assert cur.fetchone()["name"] == "aura_app"
    with connection.get_conn() as conn, conn.cursor() as cur:  # the same pooled connection
        cur.execute("SELECT current_user AS name, current_setting('aura.person', true) AS person")
        row = cur.fetchone()
    assert row["name"] != "aura_app" and not row["person"]


def test_a_failed_query_does_not_leave_the_limit_behind():
    with as_person(ANN), pytest.raises(psycopg2.errors.UndefinedTable):
        query("SELECT * FROM missing_table")
    assert subjects() == [ANN, BEN]


def test_setting_turns_it_off(monkeypatch):
    monkeypatch.setenv("AURA_ROW_SECURITY", "false")
    monkeypatch.setattr(connection, "_row_security", None)
    with as_person(ANN):
        assert subjects() == [ANN, BEN]
    assert chat_history.load(ANN)[0]["title"] == ANN


def test_a_host_that_refuses_the_role_keeps_working(postgres_db, monkeypatch, caplog):
    """A managed host can refuse the GRANT in the migration. Chats must still load."""
    lonely = psycopg2.connect(postgres_db, cursor_factory=psycopg2.extras.RealDictCursor)
    try:
        with lonely.cursor() as cur:
            cur.execute("DROP ROLE IF EXISTS aura_lonely_test")
            cur.execute("CREATE ROLE aura_lonely_test")
            cur.execute("SET SESSION AUTHORIZATION aura_lonely_test")
        lonely.commit()
        assert connection._row_security_allowed(lonely) is False
        assert "row security is off" in caplog.text
        with lonely.cursor() as cur:  # the connection is still usable
            cur.execute("SELECT current_user AS name")
            assert cur.fetchone()["name"] == "aura_lonely_test"
            cur.execute("RESET SESSION AUTHORIZATION")
            cur.execute("DROP ROLE aura_lonely_test")
        lonely.commit()
    finally:
        lonely.close()


def test_saved_api_keys_belong_to_one_person(monkeypatch):
    """Runs on the tables of the migrated database, which CI sets up first."""
    from cryptography.fernet import Fernet
    from pipeline import user_llm_keys as vault

    connection._pool.closeall()
    monkeypatch.setattr(connection, "_pool", None)
    monkeypatch.setenv("AUTH_DB_URL", os.environ["AURA_TEST_POSTGRES_DSN"])
    monkeypatch.setenv("LLM_KEY_VAULT_KEY", Fernet.generate_key().decode())
    if not query("SELECT to_regclass('public.user_llm_key_entries') AS found")[0]["found"]:
        pytest.skip("Requires a migrated public schema")
    people = ("rls-ann", "rls-ben")
    try:
        for person in people:
            vault.save_key(person, "groq", f"gsk_{person}_0123456789")
        assert vault.load_keys("rls-ann").groq == "gsk_rls-ann_0123456789"
        with as_person("rls-ann"):
            for table in ("user_llm_keys", "user_llm_key_entries"):
                assert {row["erp_id"] for row in query(f"SELECT erp_id FROM {table}")} == {"rls-ann"}
        entry = vault.list_key_entries("rls-ben")[0]
        vault.record_key_usage(entry["id"], 10, 5, 15)
        assert vault.list_key_entries("rls-ben")[0]["totalTokens"] == 15
        vault.delete_key("rls-ann", "groq")
        assert vault.load_keys("rls-ann") is None and vault.load_keys("rls-ben").groq
    finally:
        for person in people:
            vault.delete_key(person, "groq")
