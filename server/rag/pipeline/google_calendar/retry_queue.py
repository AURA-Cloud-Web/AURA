"""
retry_queue.py — Automatic retry with Dead Letter Queue (DLQ).

When a slot sync fails (network blip, Google 503), we don't want the user to
have to manually re-trigger the whole sync. Instead:

  1. Failed slots go into gcal_retry_queue with next_retry = now + backoff.
  2. A background daemon thread polls every 60 s and processes due rows.
  3. After MAX_ATTEMPTS the row moves to gcal_dlq for manual investigation.
  4. The retry worker itself uses the same with_backoff() on the single API
     call, so each retry attempt also gets its own backoff on transient errors.

DLQ philosophy: DLQ rows stay until an admin deals with them or the student
disconnects the calendar. The admin dashboard lists them (failed_syncs.py) with
the reason (bad slot data, expired token, calendar permission revoked, etc.) and
can hand them back to this queue.
"""

from __future__ import annotations

import json
import logging
import random
import threading
from datetime import date, datetime, timedelta, timezone

import requests

from .client import GOOGLE_HTTP_TIMEOUT, get_valid_access_token, http_transport
from .retry import _is_retryable, google_breaker, with_backoff
from .token_vault import (
    SYNC_OFF,
    CalendarNotLinked,
    CalendarVaultError,
    _connect as _vault_connect,
    forget_synced_event,
    get_preferences,
    get_synced_event_map,
    get_timetable_sync,
    record_synced_event,
    uses_postgres,
)
from .writer import (
    _EVENTS_URL,
    _create_class_event,
    _delete_calendar_event,
    _event_body,
    event_hash,
    _find_managed_event_by_slot_key,
    _make_headers,
    _sanitize_error_reason,
    _stored_event_calendars,
)

logger = logging.getLogger("aura.gcal.retry_queue")

MAX_ATTEMPTS = 4
_RETRY_INTERVALS = [2, 8, 30, 120]


def _next_retry_time(attempt: int, exc: Exception | None = None) -> str:
    minutes = _RETRY_INTERVALS[min(attempt, len(_RETRY_INTERVALS) - 1)]
    delay_seconds = minutes * 60
    if exc is not None:
        inner = getattr(exc, "last_exc", exc)
        if isinstance(inner, requests.HTTPError) and inner.response is not None:
            retry_after = inner.response.headers.get("Retry-After")
            if retry_after:
                try:
                    delay_seconds = max(delay_seconds, int(float(retry_after)))
                except ValueError:
                    pass
    jitter_seconds = random.uniform(0.0, min(30.0, delay_seconds * 0.2))
    return (
        datetime.now(timezone.utc) + timedelta(seconds=delay_seconds + jitter_seconds)
    ).isoformat()


def _is_permanent_failure(exc: Exception) -> bool:
    if isinstance(exc, CalendarVaultError):
        return True
    inner = getattr(exc, "last_exc", exc)
    if isinstance(inner, CalendarVaultError):
        return True
    return not _is_retryable(inner)


def enqueue_failed_slots(
    erp_id: str,
    failed_slots: list[dict],
    *,
    holidays: list[date] | None = None,
    failed_ops: list[dict] | None = None,
) -> None:
    """Persist failed sync operations (create | update | delete | move) with holiday EXDATEs."""
    excluded_dates = [holiday.isoformat() for holiday in (holidays or [])]
    envelopes: list[tuple[str, dict, str]] = []
    seen_keys: set[str] = set()

    for op in failed_ops or []:
        slot = op.get("slot")
        slot_key = str(op.get("slot_key") or (slot.get("id") if isinstance(slot, dict) else "") or "")
        if not slot_key:
            continue
        seen_keys.add(slot_key)
        action = str(op.get("action") or "upsert")
        payload = {
            "action": action,
            "slot_key": slot_key,
            "target_cal": op.get("target_cal"),
            "event_id": op.get("event_id"),
            "old_cal": op.get("old_cal"),
            "old_event_id": op.get("old_event_id"),
            "holidays": excluded_dates,
        }
        if isinstance(slot, dict):
            payload["slot"] = slot
            label = f"{slot.get('course_code', '?')}: {action} failed"
        else:
            label = f"{slot_key}: {action} failed"
        envelopes.append((slot_key, payload, label))

    for slot in failed_slots:
        if not isinstance(slot, dict):
            continue
        slot_key = str(slot.get("id") or "")
        if not slot_key or slot_key in seen_keys:
            continue
        seen_keys.add(slot_key)
        envelopes.append((
            slot_key,
            {"slot": slot, "holidays": excluded_dates},
            f"{slot.get('course_code', '?')}: sync failed",
        ))

    if not envelopes:
        return

    with _vault_connect(immediate=True) as conn:
        for slot_key, payload, label in envelopes:
            conn.execute(
                """INSERT INTO gcal_retry_queue (erp_id, slot_key, payload, attempt, next_retry, last_error)
                   SELECT ?, ?, ?, 0, ?, ? WHERE EXISTS (SELECT 1 FROM gcal_tokens WHERE erp_id = ?)
                   ON CONFLICT (erp_id, slot_key) DO UPDATE SET
                     payload = excluded.payload, attempt = 0, next_retry = excluded.next_retry,
                     last_error = excluded.last_error
                   WHERE CAST(gcal_retry_queue.payload AS TEXT) <> CAST(excluded.payload AS TEXT)""",
                (erp_id, slot_key, json.dumps(payload), _next_retry_time(0), label, erp_id),
            )


def pending_retries(erp_id):
    with _vault_connect() as conn:
        return conn.execute(
            "SELECT id, slot_key, next_retry FROM gcal_retry_queue WHERE erp_id = ?", (erp_id,)
        ).fetchall()


def retire_retries(erp_id, pending, successful_keys, *, full=False):
    """Do not delete concurrent replacements or retries leased during this sync."""
    with _vault_connect(immediate=True) as conn:
        for row in pending:
            if full or row["slot_key"] in successful_keys:
                conn.execute(
                    "DELETE FROM gcal_retry_queue WHERE erp_id = ? AND id = ? AND next_retry = ?",
                    (erp_id, row["id"], row["next_retry"]),
                )


def _claim_due_retry():
    now = datetime.now(timezone.utc)
    lease = (now + timedelta(minutes=10)).isoformat()
    lock = "FOR UPDATE SKIP LOCKED" if uses_postgres() else ""
    with _vault_connect(immediate=True) as conn:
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
    action = str(data.get("action") or "upsert")
    existing = get_synced_event_map(erp_id)
    stored_calendars = _stored_event_calendars(erp_id, existing)

    if action == "delete":
        target_event_id = data.get("event_id") or existing.get(slot_key, (None, None))[0]
        target_cal = data.get("target_cal") or stored_calendars.get(slot_key)
        if not target_cal:
            target_cal = get_preferences(erp_id)["calendar_id"]
        if target_event_id:
            _delete_calendar_event(target_cal, target_event_id, headers)
        forget_synced_event(erp_id, slot_key)
        return

    if action == "move":
        old_cal = data.get("old_cal") or stored_calendars.get(slot_key)
        old_event_id = data.get("old_event_id") or existing.get(slot_key, (None, None))[0]
        if old_cal and old_event_id:
            _delete_calendar_event(old_cal, old_event_id, headers)
            forget_synced_event(erp_id, slot_key)
        existing.pop(slot_key, None)

    slot = data.get("slot", data)
    holidays = [date.fromisoformat(value) for value in data.get("holidays", [])]
    prefs = get_preferences(erp_id)
    exam_calendar = prefs.get("exam_calendar_id")
    calendar_id = (
        exam_calendar
        if exam_calendar and slot.get("session_type") == "exam"
        else prefs["calendar_id"]
    )
    body = _event_body(
        slot,
        tz=prefs["timezone"],
        reminders=prefs["reminders"],
        holidays=holidays,
        cal_id=calendar_id,
        erp_id=erp_id,
    )
    url = _EVENTS_URL.format(cal_id=calendar_id)
    event_id = None if action == "move" else (existing.get(slot_key, (None, None))[0] or data.get("event_id"))
    saved_calendar = stored_calendars.get(slot_key)
    if event_id and saved_calendar and saved_calendar != calendar_id:
        _delete_calendar_event(saved_calendar, event_id, headers)
        forget_synced_event(erp_id, slot_key)
        event_id = None

    came_from_404 = False
    etag: str | None = None
    if event_id and action != "create":
        try:
            patch_resp = with_backoff(
                lambda: http_transport(requests).patch(
                    f"{url}/{event_id}", headers=headers, json=body, timeout=GOOGLE_HTTP_TIMEOUT
                ),
                operation="retry_patch_slot",
            )
            etag = patch_resp.json().get("etag")
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code != 404:
                raise
            event_id = None
            came_from_404 = True

    if not event_id and not came_from_404:
        try:
            remote_existing = _find_managed_event_by_slot_key(calendar_id, slot_key, headers)
        except (requests.RequestException, ValueError):
            remote_existing = None
        if remote_existing and remote_existing.get("id"):
            event_id = remote_existing["id"]
            patch_resp = with_backoff(
                lambda: http_transport(requests).patch(
                    f"{url}/{event_id}", headers=headers, json=body, timeout=GOOGLE_HTTP_TIMEOUT
                ),
                operation="retry_patch_recovered_slot",
            )
            etag = patch_resp.json().get("etag") or remote_existing.get("etag")

    if not event_id:
        resp_json = _create_class_event(calendar_id, erp_id, slot_key, body, headers)
        event_id = resp_json["id"]
        etag = resp_json.get("etag")

    record_synced_event(
        erp_id,
        slot_key,
        event_id,
        event_hash(slot, erp_id),
        calendar_id=calendar_id,
        etag=etag,
    )


def _remove_slot(erp_id: str, slot_key: str) -> None:
    event_id = get_synced_event_map(erp_id).get(slot_key, (None, None))[0]
    if event_id:
        calendar = _stored_event_calendars(erp_id, {slot_key: event_id}).get(slot_key, "primary")
        enqueue_failed_slots(erp_id, [], failed_ops=[
            {"action": "delete", "slot_key": slot_key, "event_id": event_id, "target_cal": calendar}])


def _process_due_retries() -> None:
    """Lease each due row so two API workers cannot send the same retry."""
    for _ in range(50):
        if google_breaker.state == "open":
            return  # rows keep their attempts for when Google answers again
        row, lease = _claim_due_retry()
        if row is None:
            return
        attempt = row["attempt"] + 1
        if attempt > MAX_ATTEMPTS:
            with _vault_connect(immediate=True) as conn:
                _move_to_dlq(conn, row, lease, MAX_ATTEMPTS, row["last_error"] or "")
            continue

        try:
            _replay_slot(row["erp_id"], row["slot_key"], row["payload"])
        except CalendarNotLinked:
            with _vault_connect(immediate=True) as conn:
                _delete_retry(conn, row, lease)
        except Exception as exc:
            sanitized = _sanitize_error_reason(exc)
            permanent = _is_permanent_failure(exc)
            with _vault_connect(immediate=True) as conn:
                if permanent or attempt >= MAX_ATTEMPTS:
                    _move_to_dlq(conn, row, lease, attempt, sanitized)
                else:
                    conn.execute(
                        """UPDATE gcal_retry_queue SET attempt = ?, next_retry = ?, last_error = ?
                           WHERE id = ? AND next_retry = ?""",
                        (attempt, _next_retry_time(attempt, exc=exc), sanitized, row["id"], lease),
                    )
            logger.warning(
                "Calendar slot %s retry %d %s (%s)",
                row["slot_key"],
                attempt,
                "moved directly to DLQ (permanent error)" if permanent else "failed",
                sanitized,
            )
        else:
            with _vault_connect(immediate=True) as conn:
                still_wanted = _delete_retry(conn, row, lease)
            if not still_wanted and get_timetable_sync(row["erp_id"]) == SYNC_OFF:
                # The student removed their classes while this one was being written.
                _remove_slot(row["erp_id"], row["slot_key"])


# ---------------------------------------------------------------------------
# Daemon thread — polls retry queue every 60 seconds
# ---------------------------------------------------------------------------

_retry_worker_started = False
_retry_worker_lock = threading.Lock()
_retry_stop_event = threading.Event()
_retry_worker_thread: threading.Thread | None = None


def start_retry_worker() -> None:
    """
    Start the background retry daemon. Idempotent — safe to call on every
    server startup; only one thread is ever created.
    """
    global _retry_worker_started, _retry_worker_thread
    with _retry_worker_lock:
        if _retry_worker_started and _retry_worker_thread is not None and _retry_worker_thread.is_alive():
            return
        _retry_stop_event.clear()
        _retry_worker_started = True

        def _loop() -> None:
            while not _retry_stop_event.is_set():
                try:
                    _process_due_retries()
                except Exception as exc:
                    logger.error("[retry_queue] Worker loop error: %s", exc)
                if _retry_stop_event.wait(60):
                    break

        t = threading.Thread(target=_loop, name="gcal-retry-worker", daemon=True)
        _retry_worker_thread = t
        t.start()
        logger.info("[retry_queue] Background retry worker started.")


def stop_retry_worker(timeout: float = 2.0) -> None:
    """Signal the background retry worker to stop and wait briefly for exit."""
    global _retry_worker_started, _retry_worker_thread
    with _retry_worker_lock:
        _retry_stop_event.set()
        thread = _retry_worker_thread
        _retry_worker_started = False
        _retry_worker_thread = None
    if thread is not None and thread.is_alive():
        thread.join(timeout=timeout)
