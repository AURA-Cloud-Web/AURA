"""One-time offline maintenance for installations using the original shared key.

Run with --status first to check schema and key configuration without writing.
Back up the DB and settings, stop writers and let Pulse drafts and quotas expire.
Set AURA_PULSE_LEGACY_KEY to the existing INTERNAL_RESOLVE_SECRET and set
AURA_PULSE_AUTHOR_SECRET to a fresh random secret (at least 32 characters).
From server run PYTHONPATH=.:rag python -m db.migrate_pulse_authors with the
schema owner DSN in AUTH_DB_URL. Repeat with --apply to commit. Both runs lock
all four tables. Restart only updated servers with both Pulse keys retained.
Rotate INTERNAL_RESOLVE_SECRET separately. Restore DB and settings together
if rolling back. Never run this on a site already using a dedicated key.
Fresh sites can set just AURA_PULSE_AUTHOR_SECRET from day one.
"""
import argparse
import os

from psycopg2 import sql
from psycopg2.extensions import TRANSACTION_STATUS_IDLE

from db.migrate import _conn
from pipeline.campus_pulse import wrap_author


AUTHOR_COLUMNS = (
    ("campus_reviews", "author_hash"),
    ("campus_hostel_issues", "author_hash"),
    ("campus_issue_votes", "author_hash"),
    ("campus_reports", "reporter_hash"),
)


def status(conn):
    """Check deployment configuration without inspecting any review or identity."""
    if conn.autocommit or conn.get_transaction_status() != TRANSACTION_STATUS_IDLE:
        raise ValueError("Use a fresh transactional connection")
    try:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SET LOCAL statement_timeout = '5s'")
            cur.execute("""SELECT count(*) FROM pg_attribute
                           WHERE attrelid = 'campus_reviews'::regclass AND NOT attisdropped
                           AND attname IN ('author_programme', 'author_entry_year')""")
            remaining = cur.fetchone()[0]
            for table, field in AUTHOR_COLUMNS:
                cur.execute(sql.SQL("SELECT {} FROM {} LIMIT 0").format(
                    sql.Identifier(field), sql.Identifier(table)))
    finally:
        conn.rollback()
    if remaining == 1:
        raise ValueError("Partial Pulse schema. Check migration history before proceeding.")
    if remaining == 0:
        wrap_author("check")
        return "Legacy columns removed. Both Pulse keys configured. Do not repeat migration."
    if "AURA_PULSE_LEGACY_KEY" in os.environ:
        check_keys()
        return "Legacy columns present. Maintenance keys configured. Verify backup and original key history."
    dedicated = os.getenv("AURA_PULSE_AUTHOR_SECRET")
    if dedicated:
        if dedicated == os.getenv("INTERNAL_RESOLVE_SECRET"):
            raise ValueError("Pulse author key must be independent of the resolve key. Verify key history.")
        return "Dedicated key configured. Do not rewrap existing dedicated-key identifiers."
    if not os.getenv("INTERNAL_RESOLVE_SECRET"):
        raise ValueError("No author key configured")
    return "Shared key configured. Plan offline migration before changing keys."


def check_keys():
    if not os.getenv("INTERNAL_RESOLVE_SECRET") or (
        os.getenv("AURA_PULSE_LEGACY_KEY") != os.environ["INTERNAL_RESOLVE_SECRET"]
    ):
        raise ValueError("Expected the original resolve key")
    wrap_author("check")


def migrate(conn, *, apply=False):
    check_keys()
    if conn.autocommit:
        raise ValueError("Requires a transaction")
    try:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '5s'")
            cur.execute("""LOCK TABLE campus_reviews, campus_hostel_issues,
                           campus_issue_votes, campus_reports IN ACCESS EXCLUSIVE MODE""")
            # No IF EXISTS. A second invocation must fail before rewrapping any IDs.
            cur.execute("""ALTER TABLE campus_reviews DROP COLUMN author_programme,
                           DROP COLUMN author_entry_year""")
            for table, field in AUTHOR_COLUMNS:
                names = sql.Identifier(table), sql.Identifier(field)
                cur.execute(sql.SQL("SELECT DISTINCT {1} FROM {0}").format(*names))
                rows = [(wrap_author(value), value) for value, in cur.fetchall()]
                cur.executemany(sql.SQL("UPDATE {0} SET {1}=%s WHERE {1}=%s").format(*names), rows)
        if apply:
            conn.commit()
    finally:
        conn.rollback()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--status", action="store_true")
    args = parser.parse_args()
    database = _conn(os.environ["AUTH_DB_URL"])
    try:
        if args.status:
            print(status(database))
        else:
            migrate(database, apply=args.apply)
            print("Committed" if args.apply else "Dry run rolled back")
    finally:
        database.close()
