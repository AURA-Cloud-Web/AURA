"""Integration checks against an explicitly configured, empty CI Postgres DB."""

import os
from pathlib import Path
import subprocess
import sys

import psycopg2
from psycopg2 import sql
import pytest


def test_empty_database_migrates_twice(tmp_path):
    db_url = os.environ.get("AURA_TEST_POSTGRES_DSN")
    if not db_url:
        pytest.skip("Requires a disposable Postgres service (AURA_TEST_POSTGRES_DSN)")

    server = Path(__file__).resolve().parents[1]
    migrations = server / "db/migrations"
    api_roles = [role for role in os.environ.get("AURA_TEST_API_ROLES", "").split(",") if role]
    assert set(api_roles) <= {"anon", "authenticated"}
    conn = psycopg2.connect(db_url)
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            assert cur.fetchall() == [], "Test requires an empty disposable database"
            for role in api_roles:
                cur.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
                # Model Supabase default grants, so the revoke is tested against
                # real privileges on every table, including the tracking table.
                cur.execute(sql.SQL(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO {}"
                ).format(sql.Identifier(role)))
            if len(api_roles) == 2:
                cur.execute("CREATE ROLE aura_app NOLOGIN")

        env = os.environ.copy()
        env["AUTH_DB_URL"] = db_url
        env["PYTHON_DOTENV_DISABLED"] = "1"
        # Keep the other CI matrix entries on the clean install path.
        if len(api_roles) == 2:
            import shutil
            prior = tmp_path / "migrations"
            prior.mkdir()
            for source in migrations.glob("*.sql"):
                if source.name < "040_":
                    shutil.copyfile(source, prior / source.name)
            subprocess.run(
                [sys.executable, "-c", "from db import migrate; import sys, os; "
                 "migrate.MIGRATIONS_DIR = migrate.Path(sys.argv[1]); migrate.run(os.environ['AUTH_DB_URL'])",
                 str(prior)], cwd=server, env=env, check=True, timeout=60,
            )
            with conn, conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO user_identity_map (erp_id, email, role, current_sem, created_at)
                    VALUES ('test-upgrade', 'upgrade@example.invalid', 'student', 6, '2026-09-01')
                """)
        snapshots = []
        for _ in range(2):
            result = subprocess.run(
                [sys.executable, "db/migrate.py"], cwd=server, env=env,
                capture_output=True, text=True, timeout=60,
            )
            assert result.returncode == 0, result.stdout + result.stderr
            with conn, conn.cursor() as cur:
                cur.execute("SELECT filename, applied_at FROM _migrations ORDER BY filename")
                snapshots.append(cur.fetchall())

        assert snapshots[0] == snapshots[1]
        assert [row[0] for row in snapshots[0]] == sorted(p.name for p in migrations.glob("*.sql"))
        with conn, conn.cursor() as cur:
            cur.execute("SELECT rolcanlogin FROM pg_roles WHERE rolname = 'aura_app'")
            assert cur.fetchone() == (False,)
            if len(api_roles) == 2:
                cur.execute("SELECT email, current_sem, cohort_term FROM user_identity_map WHERE erp_id = 'test-upgrade'")
                assert cur.fetchone() == ("upgrade@example.invalid", 6, "Winter 2026-27")
            # Direct replay proves the bootstrap also tolerates an existing role.
            cur.execute((migrations / "000_create_aura_app.sql").read_text(encoding="utf-8"))
            cur.execute("SELECT has_table_privilege('aura_app', 'user_llm_keys', 'SELECT,INSERT,UPDATE,DELETE')")
            assert cur.fetchone() == (True,)
            # Deleting a row reads every table that points at it, so each foreign key
            # must lead an index.
            cur.execute("""
                SELECT conrelid::regclass::text, conname FROM pg_constraint c
                WHERE contype = 'f' AND connamespace = 'public'::regnamespace
                  AND NOT EXISTS (
                      SELECT FROM pg_index i WHERE i.indrelid = c.conrelid
                        AND (i.indkey::int2[])[0:cardinality(c.conkey) - 1] @> c.conkey)
            """)
            assert cur.fetchall() == [], "Foreign keys without an index"
            for role in api_roles:
                cur.execute("""
                    SELECT tablename FROM pg_tables
                    WHERE schemaname = 'public'
                      AND has_table_privilege(%s, format('%%I.%%I', schemaname, tablename),
                          'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                """, (role,))
                assert cur.fetchall() == [], f"Data API role {role} retained table privileges"

            # Row level security, on every table that any migration creates. A new table
            # needs it in its own migration, because 031 runs once.
            cur.execute("""
                SELECT relname FROM pg_class c
                WHERE relkind IN ('r', 'p') AND relnamespace = 'public'::regnamespace
                  AND NOT (relrowsecurity AND EXISTS (SELECT FROM pg_policy WHERE polrelid = c.oid))
            """)
            assert cur.fetchall() == [], "Tables without row level security"
            cur.execute("SELECT * FROM pg_policies WHERE 'aura_app' <> ALL (roles)")
            assert cur.fetchall() == [], "Only the backend's role may have a policy"

        # A grant made by mistake still shows the Data API nothing.
        for role in api_roles:
            with conn.cursor() as cur:
                cur.execute("INSERT INTO chat_history VALUES ('someone@example.test', '[]', 1)")
                cur.execute(sql.SQL("GRANT SELECT ON chat_history TO {role}; SET LOCAL ROLE {role}").format(
                    role=sql.Identifier(role)))
                cur.execute("SELECT count(*) FROM chat_history")
                assert cur.fetchone() == (0,)
            conn.rollback()
    finally:
        conn.close()
