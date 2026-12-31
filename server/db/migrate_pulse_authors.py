"""One-time offline maintenance for installations using the original shared key.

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

from db.migrate import _conn
from pipeline.campus_pulse import wrap_author


def migrate(conn, *, apply=False):
    if not os.getenv("INTERNAL_RESOLVE_SECRET") or (
        os.getenv("AURA_PULSE_LEGACY_KEY") != os.environ["INTERNAL_RESOLVE_SECRET"]
    ):
        raise ValueError("Expected the original resolve key")
    wrap_author("check")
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
            for table, field in (("campus_reviews", "author_hash"),
                                 ("campus_hostel_issues", "author_hash"),
                                 ("campus_issue_votes", "author_hash"),
                                 ("campus_reports", "reporter_hash")):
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
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    database = _conn(os.environ["AUTH_DB_URL"])
    try:
        migrate(database, apply=args.apply)
        print("Committed" if args.apply else "Dry run rolled back")
    finally:
        database.close()
