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
import threading
from datetime import date, datetime, timedelta, timezone

import requests

from .change_detector import slot_hash
from .client import get_valid_access_token
from .retry import with_backoff
from .token_vault import (
    CalendarNotLinked,
    _connect as _vault_connect,
    forget_synced_event,
    get_preferences,
    get_synced_event_map,
    record_synced_event,
    uses_postgres,
)
from .writer import _delete_calendar_event, _event_body, _EVENTS_URL, _make_headers, _stored_event_calendars

logger = logging.getLogger("aura.gcal.retry_queue")

MAX_ATTEMPTS = 4
_RETRY_INTERVALS = [2, 8, 30, 120]


def _next_retry_time(attempt: int) -> str:
    minutes = _RETRY_INTERVALS[min(attempt, len(_RETRY_INTERVALS) - 1)]
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def enqueue_failed_slots(erp_id: str, failed_slots: list[dict], *, holidays: list[date] | None = None) -> None:
    """Keep the writer's exact failed slot and its holiday exclusions."""
    excluded_dates = [holiday.isoformat() for holiday in (holidays or [])]
    with _vault_connect() as conn:
        for slot in failed_slots:
            slot_key = str(slot.get("id") or "")
            if not slot_key:
                continue
            conn.execute(
                """INSERT INTO gcal_retry_queue (erp_id, slot_key, payload, attempt, next_retry, last_error)
                   SELECT ?, ?, ?, 0, ?, ? WHERE EXISTS (SELECT 1 FROM gcal_tokens WHERE erp_id = ?)
                   ON CONFLICT (erp_id, slot_key) DO NOTHING""",
                (
                    erp_id, slot_key, json.dumps({"slot": slot, "holidays": excluded_dates}), _next_retry_time(0),
                    f"{slot.get('course_code', '?')}: sync failed", erp_id,
                ),
            )


def _claim_due_retry():
    now = datetime.now(timezone.utc)
    lease = (now + timedelta(minutes=10)).isoformat()
    lock = "FOR UPDATE SKIP LOCKED" if uses_postgres() else ""
    with _vault_connect() as conn:
        row = conn.execute(
            f"""UPDATE gcal_retry_queue SET next_retry = ? WHERE id = (
                    SELECT id FROM gcal_retry_queue WHERE next_retry <= ?
                    ORDER BY next_retry, id LIMIT 1 {lock}
                ) RETURNING id, erp_id, slot_key, payload, attempt, last_error""",
            (lease, now.isoformat()),
        ).fetchone()
    return row, lease


def _delete_retry(conn, row, lease):
    return conn.execute(
        "DELETE FROM gcal_retry_queue WHERE id = ? AND next_retry = ?", (row["id"], lease),
    ).rowcount == 1


def _move_to_dlq(conn, row, lease, attempts, error):
    if not _delete_retry(conn, row, lease):
        return
    payload = row["payload"]
    conn.execute(
        """INSERT INTO gcal_dlq (erp_id, slot_key, payload, attempts, last_error)
           VALUES (?, ?, ?, ?, ?)""",
        (row["erp_id"], row["slot_key"], payload if isinstance(payload, str) else json.dumps(payload), attempts, error),
    )


def _replay_slot(erp_id: str, slot_key: str, payload) -> None:
    access_token = get_valid_access_token(erp_id)
    headers = _make_headers(access_token)
    # Old SQLite rows contain the slot directly. Both backends may contain the
    # newer envelope, with PostgreSQL returning an already decoded JSONB value.
    data = json.loads(payload) if isinstance(payload, str) else payload
    slot = data.get("slot", data)
    holidays = [date.fromisoformat(value) for value in data.get("holidays", [])]
    prefs = get_preferences(erp_id)
    exam_calendar = prefs.get("exam_calendar_id")
    calendar_id = exam_calendar if exam_calendar and slot.get("session_type") == "exam" else prefs["calendar_id"]
    body = _event_body(slot, tz=prefs["timezone"], reminders=prefs["reminders"], holidays=holidays, cal_id=calendar_id)
    url = _EVENTS_URL.format(cal_id=calendar_id)
    existing = get_synced_event_map(erp_id)
    event_id = existing.get(slot_key, (None, None))[0]
    saved_calendar = _stored_event_calendars(erp_id, existing).get(slot_key)
    if event_id and saved_calendar and saved_calendar != calendar_id:
        _delete_calendar_event(saved_calendar, event_id, headers)
        forget_synced_event(erp_id, slot_key)
        event_id = None

    if event_id:
        try:
            with_backoff(
                lambda: requests.patch(f"{url}/{event_id}", headers=headers, json=body, timeout=10),
                operation="retry_patch_slot",
            )
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code != 404:
                raise
            event_id = None
    if not event_id:
        response = with_backoff(
            lambda: requests.post(url, headers=headers, json=body, timeout=10),
            operation="retry_post_slot",
        )
        event_id = response.json()["id"]
    record_synced_event(erp_id, slot_key, event_id, slot_hash(slot), calendar_id=calendar_id)


def _process_due_retries() -> None:
    """Lease each due row so two API workers cannot send the same retry."""
    for _ in range(50):
        row, lease = _claim_due_retry()
        if row is None:
            return
        attempt = row["attempt"] + 1
        if attempt > MAX_ATTEMPTS:
            with _vault_connect() as conn:
                _move_to_dlq(conn, row, lease, MAX_ATTEMPTS, row["last_error"] or "")
            continue

        try:
            _replay_slot(row["erp_id"], row["slot_key"], row["payload"])
        except CalendarNotLinked:
            with _vault_connect() as conn:
                _delete_retry(conn, row, lease)
        except Exception as exc:
            with _vault_connect() as conn:
                if attempt >= MAX_ATTEMPTS:
                    _move_to_dlq(conn, row, lease, attempt, str(exc))
                else:
                    conn.execute(
                        """UPDATE gcal_retry_queue SET attempt = ?, next_retry = ?, last_error = ?
                           WHERE id = ? AND next_retry = ?""",
                        (attempt, _next_retry_time(attempt), str(exc), row["id"], lease),
                    )
            logger.warning("Calendar slot %s retry %d failed: %s", row["slot_key"], attempt, exc)
        else:
            with _vault_connect() as conn:
                _delete_retry(conn, row, lease)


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
