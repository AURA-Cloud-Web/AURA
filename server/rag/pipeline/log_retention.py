"""Deletes old rows of the logs that every question adds to, and chat memory that has expired.

query_trace_logs keeps what people asked, for looking into failures, and latency_logs how
long it took. Nothing ever removed either, so they grew until the database was full and
kept questions for good. Now they go after AURA_LOG_RETENTION_DAYS (90; 0 keeps them).

user_memories has an expiry of its own on every row. Reading skipped an expired row, but
it stayed in the table.

The first run is a few minutes after start-up, because a free instance rarely runs a whole
day, and then once a day. Several servers may do it at once: each deletes what is left.
"""
from __future__ import annotations

import logging
import os
import threading

import db.connection as db_conn

logger = logging.getLogger(__name__)

TABLES = ("query_trace_logs", "latency_logs")
DEFAULT_DAYS = 90
FIRST_RUN_SECONDS = 5 * 60
EVERY_SECONDS = 24 * 60 * 60
# Small steps, so none reaches the statement time limit or holds a connection for long.
BATCH = 5_000

_stop = threading.Event()
_thread: threading.Thread | None = None


def retention_days() -> int:
    raw = os.getenv("AURA_LOG_RETENTION_DAYS", "").strip()
    try:
        return max(0, int(raw)) if raw else DEFAULT_DAYS
    except ValueError:
        # Deleting is final, so a typing mistake must not start it.
        logger.warning("AURA_LOG_RETENTION_DAYS is not a number. Old log rows are kept.")
        return 0


def delete_old_rows(days: int) -> int:
    total = 0
    for table in TABLES:
        while not _stop.is_set():
            with db_conn.get_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    f"""DELETE FROM {table} WHERE id IN (
                            SELECT id FROM {table} WHERE created_at < now() - make_interval(days => %s)
                            ORDER BY created_at LIMIT %s)""",
                    (days, BATCH),
                )
                deleted = cur.rowcount
            total += deleted
            if deleted < BATCH:
                break
    return total


def delete_expired_memories() -> int:
    with db_conn.get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM user_memories WHERE expires_at < now()")
        return cur.rowcount


def _loop(days: int) -> None:
    wait = FIRST_RUN_SECONDS
    while not _stop.wait(wait):
        wait = EVERY_SECONDS
        try:
            expired = delete_expired_memories()
            if expired:
                logger.info("Deleted the expired chat memory of %d accounts.", expired)
        except Exception as exc:
            logger.warning("Could not delete expired chat memory: %s", type(exc).__name__)
        if not days:
            continue
        try:
            deleted = delete_old_rows(days)
            if deleted:
                logger.info("Deleted %d log rows older than %d days.", deleted, days)
        except Exception as exc:
            logger.warning("Could not delete old log rows: %s", type(exc).__name__)


def start() -> None:
    global _thread
    days = retention_days()
    if not os.getenv("AUTH_DB_URL", "").strip() or (_thread and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(days,), name="log-retention", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
