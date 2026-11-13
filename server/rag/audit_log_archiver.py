# Audit log archiver — run as a cron job (e.g. weekly via crontab or a
# systemd timer) to prevent unbounded audit_log table growth.
# Set AURA_ADMIN_DB_URL accordingly.

import os
import sys
import json
import gzip
import argparse
import datetime
from pathlib import Path

# Allow running standalone
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import psycopg2
import psycopg2.extras

ARCHIVE_AGE_DAYS = int(os.environ.get("AUDIT_ARCHIVE_AGE_DAYS", "90"))
ARCHIVE_DIR      = Path(os.environ.get("AUDIT_ARCHIVE_DIR", "/var/lib/aura/audit_archive"))
# Needs DELETE grant — use a separate admin connection string, not aura_app
ADMIN_DB_URL     = os.environ.get("AURA_ADMIN_DB_URL") or os.environ.get("AUTH_DB_URL", "")


def _admin_conn():
    if not ADMIN_DB_URL:
        raise RuntimeError("AURA_ADMIN_DB_URL (or AUTH_DB_URL) not set")
    return psycopg2.connect(ADMIN_DB_URL, cursor_factory=psycopg2.extras.RealDictCursor)


def _utcnow() -> datetime.datetime:
    """Naive UTC "now" -- the same value datetime.utcnow() returns (that call
    is deprecated as of Python 3.12). Its own function so tests can pin it."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _fetch_old_rows(conn, cutoff: datetime.datetime) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM audit_log WHERE ts < %s ORDER BY ts ASC",
            (cutoff,),
        )
        return [dict(r) for r in cur.fetchall()]


def _write_archive_file(rows: list[dict], cutoff: datetime.datetime) -> Path:
    """Write rows to a NEW archive file and return its path. Never overwrites.

    The name is keyed on the cutoff DATE, and this used to open it with "wt"
    (truncate). Two runs on the same day -- a cron retry, a manual re-run --
    have cutoffs a few hours apart but the same date, so the second run wrote
    to the same filename and truncated the first, which held the entire
    history whose rows the first run had already deleted from the database:
    the audit trail was destroyed with no copy anywhere. Exclusive create
    ("xt") makes that impossible; a taken name gets a numeric suffix. The
    first file of a day keeps the original name, so nothing that already
    globs for it changes.
    """
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    stem = f"audit_log_{cutoff.strftime('%Y%m%d')}"
    n = 1
    while True:
        fname = ARCHIVE_DIR / (f"{stem}.jsonl.gz" if n == 1 else f"{stem}_{n}.jsonl.gz")
        try:
            with gzip.open(fname, "xt", encoding="utf-8") as f:
                for row in rows:
                    # Make all values JSON-serialisable
                    serializable = {
                        k: (v.isoformat() if isinstance(v, datetime.datetime) else v)
                        for k, v in row.items()
                    }
                    f.write(json.dumps(serializable) + "\n")
            return fname
        except FileExistsError:
            n += 1
        except BaseException:
            # A half-written archive (disk full, serialisation error) must not
            # be left looking like a complete one.
            fname.unlink(missing_ok=True)
            raise


def _delete_old_rows(conn, cutoff: datetime.datetime) -> int:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM audit_log WHERE ts < %s", (cutoff,))
        return cur.rowcount


def run(dry_run: bool = False, age_days: int = ARCHIVE_AGE_DAYS) -> None:
    cutoff = _utcnow() - datetime.timedelta(days=age_days)
    print(f"[archiver] Archiving audit_log rows older than {cutoff.date()} (>{age_days} days)")

    conn = _admin_conn()
    try:
        rows = _fetch_old_rows(conn, cutoff)
        if not rows:
            print("[archiver] Nothing to archive.")
            return

        print(f"[archiver] Found {len(rows)} rows to archive.")

        if dry_run:
            print("[archiver] DRY RUN — no files written, no rows deleted.")
            return

        archive_path = _write_archive_file(rows, cutoff)
        print(f"[archiver] Written: {archive_path}  ({archive_path.stat().st_size:,} bytes compressed)")

        try:
            deleted = _delete_old_rows(conn, cutoff)
        except Exception:
            # The DELETE itself failed (e.g. permission denied: migration 001
            # REVOKEs DELETE from aura_app, and this falls back to AUTH_DB_URL
            # when AURA_ADMIN_DB_URL is unset), so every row is still in the
            # table and this file is just a duplicate of them. Remove it;
            # otherwise each failing run would pile up another full copy now
            # that archives are never overwritten.
            archive_path.unlink(missing_ok=True)
            raise
        # Deliberately NOT inside that try: if commit() itself errors we can't
        # know whether the delete took effect, and the archive is then the
        # only copy that might exist. Keep it.
        conn.commit()
        print(f"[archiver] Deleted {deleted} rows from audit_log.")

    except Exception as e:
        conn.rollback()
        print(f"[archiver] ERROR: {e}")
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Archive and prune old audit_log rows")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--days", type=int, default=ARCHIVE_AGE_DAYS,
                        help="Archive rows older than this many days (default: 90)")
    args = parser.parse_args()
    run(dry_run=args.dry_run, age_days=args.days)
