"""
retry_queue.py — Automatic retry with Dead Letter Queue (DLQ).

When a slot sync fails (network blip, Google 503), we don't want the user to
have to manually re-trigger the whole sync. Instead:

  1. Failed slots go into gcal_retry_queue with next_retry = now + backoff.
  2. A background daemon thread polls every 60 s and processes due rows.
  3. After MAX_ATTEMPTS the row moves to gcal_dlq for manual investigation.
  4. The retry worker itself uses the same with_backoff() on the single API
     call, so each retry attempt also gets its own backoff on transient errors.

DLQ philosophy: DLQ rows are never automatically deleted. They're there for
the ops team to diagnose persistent failures (bad slot data, expired token,
calendar permission revoked, etc.) and replay manually if needed.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
from typing import Any

import requests

from .client import get_valid_access_token
from .token_vault import _connect as _vault_connect
from .writer import _event_body, _EVENTS_URL, _make_headers
from .retry import with_backoff, MaxRetriesExceeded

logger = logging.getLogger("aura.gcal.retry_queue")

MAX_ATTEMPTS = 4
_RETRY_INTERVALS = [2, 8, 30, 120]  # minutes between retries


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _next_retry_time(attempt: int) -> str:
    minutes = _RETRY_INTERVALS[min(attempt, len(_RETRY_INTERVALS) - 1)]
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def enqueue_failed_slots(
    erp_id: str,
    failed_slots: list[dict],
) -> None:
    """
    Queue failed slot payloads for retry. Called by sync_job.py with the
    exact slots sync_timetable recorded as failed (writer.py's
    `result["failed_slots"]`) -- not re-derived from the human-readable
    `errors` strings. A student's own effective timetable routinely has the
    same course_code on more than one day, or more than one session type
    (lecture and lab) on the same day, so matching "which slot failed" back
    from a display string like "IT301 on FR: create failed" was ambiguous
    at best: a dict keyed only by course_code silently keeps just the LAST
    slot with that code, so the retry queue could end up holding (and
    retrying) an entirely different slot than the one that actually failed,
    while the real failure was never retried at all.
    """
    with _vault_connect() as conn:
        for slot in failed_slots:
            slot_key = str(slot.get("id", ""))
            if not slot_key:
                continue
            conn.execute(
                """
                INSERT INTO gcal_retry_queue
                  (erp_id, slot_key, payload, attempt, next_retry, last_error)
                VALUES (?, ?, ?, 0, ?, ?)
                ON CONFLICT DO NOTHING
                """,
                (
                    erp_id, slot_key, json.dumps(slot), _next_retry_time(0),
                    f"{slot.get('course_code', '?')} on "
                    f"{slot.get('day', slot.get('day_of_week', '?'))}: sync failed",
                ),
            )


def _move_to_dlq(
    conn: sqlite3.Connection,
    row_id: int,
    erp_id: str,
    slot_key: str,
    payload: str,
    attempts: int,
    last_error: str,
) -> None:
    conn.execute(
        """
        INSERT INTO gcal_dlq (erp_id, slot_key, payload, attempts, last_error)
        VALUES (?, ?, ?, ?, ?)
        """,
        (erp_id, slot_key, payload, attempts, last_error),
    )
    conn.execute("DELETE FROM gcal_retry_queue WHERE id = ?", (row_id,))


def _process_due_retries() -> None:
    """Process all retry queue rows whose next_retry timestamp has passed."""
    now = _now_iso()
    with _vault_connect() as conn:
        due = conn.execute(
            """
            SELECT id, erp_id, slot_key, payload, attempt, last_error
            FROM gcal_retry_queue
            WHERE next_retry <= ?
            ORDER BY next_retry ASC
            LIMIT 50
            """,
            (now,),
        ).fetchall()

    for row in due:
        row_id, erp_id, slot_key, payload_str, attempt, last_error = (
            row["id"], row["erp_id"], row["slot_key"],
            row["payload"], row["attempt"], row["last_error"]
        )
        new_attempt = attempt + 1
        slot = json.loads(payload_str)

        if new_attempt > MAX_ATTEMPTS:
            with _vault_connect() as conn:
                _move_to_dlq(conn, row_id, erp_id, slot_key, payload_str, new_attempt, last_error or "")
            logger.error(
                "[retry_queue] Slot %s for %s exhausted %d attempts — moved to DLQ",
                slot_key, erp_id, MAX_ATTEMPTS,
            )
            continue

        try:
            access_token = get_valid_access_token(erp_id)
            hdrs = _make_headers(access_token)
            from .token_vault import get_preferences, get_synced_event_map, record_synced_event
            from .change_detector import slot_hash
            prefs = get_preferences(erp_id)
            exam_cal = prefs.get("exam_calendar_id")
            cal_id = exam_cal if exam_cal and slot.get("session_type") == "exam" else prefs.get("calendar_id", "primary")
            body = _event_body(slot, tz=prefs.get("timezone", "Asia/Kolkata"),
                               reminders=prefs.get("reminders", [30, 10]),
                               holidays=[], cal_id=cal_id)
            existing = get_synced_event_map(erp_id)
            if slot_key in existing:
                event_id, _ = existing[slot_key]
                resp = with_backoff(
                    lambda: requests.patch(
                        _EVENTS_URL.format(cal_id=cal_id) + f"/{event_id}",
                        headers=hdrs, json=body, timeout=10,
                    ),
                    operation=f"retry_patch_slot_{slot_key}",
                )
                gid = resp.json().get("id") or event_id
            else:
                resp = with_backoff(
                    lambda: requests.post(
                        _EVENTS_URL.format(cal_id=cal_id),
                        headers=hdrs, json=body, timeout=10,
                    ),
                    operation=f"retry_post_slot_{slot_key}",
                )
                gid = resp.json().get("id", "")
            record_synced_event(erp_id, slot_key, gid, slot_hash(slot), calendar_id=cal_id)
            # Success — remove from retry queue
            with _vault_connect() as conn:
                conn.execute("DELETE FROM gcal_retry_queue WHERE id = ?", (row_id,))
            logger.info("[retry_queue] Slot %s for %s succeeded on attempt %d", slot_key, erp_id, new_attempt)

        except (MaxRetriesExceeded, requests.RequestException, Exception) as exc:
            err_str = str(exc)
            if new_attempt >= MAX_ATTEMPTS:
                with _vault_connect() as conn:
                    _move_to_dlq(conn, row_id, erp_id, slot_key, payload_str, new_attempt, err_str)
                logger.error(
                    "[retry_queue] Slot %s for %s → DLQ after %d attempts: %s",
                    slot_key, erp_id, new_attempt, err_str,
                )
            else:
                with _vault_connect() as conn:
                    conn.execute(
                        """
                        UPDATE gcal_retry_queue
                        SET attempt=?, next_retry=?, last_error=?
                        WHERE id=?
                        """,
                        (new_attempt, _next_retry_time(new_attempt), err_str, row_id),
                    )
                logger.warning(
                    "[retry_queue] Slot %s for %s failed (attempt %d/%d): %s. Next retry in %d min.",
                    slot_key, erp_id, new_attempt, MAX_ATTEMPTS, err_str,
                    _RETRY_INTERVALS[min(new_attempt, len(_RETRY_INTERVALS) - 1)],
                )


# ---------------------------------------------------------------------------
# Daemon thread — polls retry queue every 60 seconds
# ---------------------------------------------------------------------------

_retry_worker_started = False
_retry_worker_lock = threading.Lock()


def start_retry_worker() -> None:
    """
    Start the background retry daemon. Idempotent — safe to call on every
    server startup; only one thread is ever created.
    """
    global _retry_worker_started
    with _retry_worker_lock:
        if _retry_worker_started:
            return
        _retry_worker_started = True

    def _loop() -> None:
        import time
        while True:
            try:
                _process_due_retries()
            except Exception as exc:
                logger.error("[retry_queue] Worker loop error: %s", exc)
            time.sleep(60)

    t = threading.Thread(target=_loop, name="gcal-retry-worker", daemon=True)
    t.start()
    logger.info("[retry_queue] Background retry worker started.")
