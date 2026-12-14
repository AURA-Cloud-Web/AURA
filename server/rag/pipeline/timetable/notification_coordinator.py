"""Unified notification & push retry coordinator for Phase 4 calendar coordination (Feature G).

Capabilities:
  - Persists notifications in `gcal_notifications` (PostgreSQL migration 025 + SQLite test mirror)
    for bookings, shared events, scheduling goals, and coordination alerts.
  - Enforces strict `idempotency_key` deduplication so retries never create duplicate notifications.
  - Releases database connections before executing Web Push HTTP requests via `notifier.send_push`.
  - Records `verified_at` ONLY when `notifier.send_push` returns `True`; never silently marks
    push delivery as verified.
  - Schedules bounded retries (`_RETRY_BACKOFF_SECONDS = (60, 240, 900)`, `MAX_ATTEMPTS = 3`)
    on transient push failures before transitioning to `FAILED`.
"""

from __future__ import annotations

import datetime
import json
import logging
import uuid
from typing import Any, Literal, Optional

import db.connection as db_conn

from ..google_calendar import token_vault
from . import booking_store, notifier
from .booking_schemas import AppointmentRecord, UnifiedNotificationRecord

logger = logging.getLogger("aura.timetable.notification_coordinator")

_RETRY_BACKOFF_SECONDS: tuple[int, ...] = (60, 240, 900)
MAX_ATTEMPTS: int = 3
NotificationSeverity = Literal["info", "warning", "critical", "success"]


def _now_utc(now: Optional[datetime.datetime] = None) -> datetime.datetime:
    if now is None:
        return datetime.datetime.now(datetime.timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=datetime.timezone.utc)
    return now.astimezone(datetime.timezone.utc)


def _row_to_notification(row: Any) -> UnifiedNotificationRecord:
    d = dict(row)
    return UnifiedNotificationRecord(
        notification_id=str(d["notification_id"]),
        erp_id=str(d["erp_id"]),
        booking_id=d.get("booking_id"),
        goal_id=d.get("goal_id"),
        shared_event_id=d.get("shared_event_id"),
        kind=str(d["kind"]),
        severity=d.get("severity") or "info",
        title=str(d["title"]),
        body=str(d["body"]),
        payload=booking_store._parse_json_col(d.get("payload"), {}),
        idempotency_key=str(d["idempotency_key"]),
        delivery_status=d.get("delivery_status") or "PENDING",
        attempt=int(d.get("attempt") or 0),
        next_retry_at=booking_store._to_iso_str(d.get("next_retry_at")),
        last_error=d.get("last_error"),
        read_at=booking_store._to_iso_str(d.get("read_at")),
        pushed_at=booking_store._to_iso_str(d.get("pushed_at")),
        verified_at=booking_store._to_iso_str(d.get("verified_at")),
        created_at=booking_store._to_iso_str(d.get("created_at")),
        updated_at=booking_store._to_iso_str(d.get("updated_at")),
    )


def _get_push_subscriptions_for_user(erp_id: str) -> list[dict[str, Any]]:
    """Load active Web Push subscriptions for `erp_id` when running against PostgreSQL."""
    if not token_vault.uses_postgres():
        return []
    try:
        return db_conn.query(
            """SELECT id, erp_id, endpoint, p256dh, auth_key
               FROM push_subscriptions
               WHERE erp_id = %s AND is_active = TRUE""",
            (erp_id,),
        )
    except Exception:
        logger.debug("Could not query push_subscriptions for %s.", erp_id, exc_info=True)
        return []


def _attempt_push_delivery(
    erp_id: str,
    title: str,
    body: str,
    *,
    url: str,
    subs: list[dict[str, Any]],
    now_utc: datetime.datetime,
    prev_attempt: int,
) -> tuple[str, int, Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Execute Web Push delivery outside DB transactions.

    Returns `(delivery_status, new_attempt, next_retry_at_iso, last_error, pushed_at_iso, verified_at_iso)`.
    """
    if not subs:
        return ("IN_APP_ONLY", prev_attempt, None, None, None, None)

    delivered = False
    errors: list[str] = []
    for sub in subs:
        try:
            if bool(notifier.send_push(sub, title, body, url=url)):
                delivered = True
        except Exception as exc:
            errors.append(str(exc)[:240] or exc.__class__.__name__)

    now_iso = now_utc.isoformat()
    next_attempt = prev_attempt + 1
    if delivered:
        return ("DELIVERED", next_attempt, None, None, now_iso, now_iso)

    err_msg = "; ".join(errors)[:300] if errors else "Push endpoint did not confirm delivery."
    if next_attempt < MAX_ATTEMPTS:
        delay_idx = min(next_attempt - 1, len(_RETRY_BACKOFF_SECONDS) - 1)
        delay_s = _RETRY_BACKOFF_SECONDS[delay_idx]
        retry_iso = (now_utc + datetime.timedelta(seconds=delay_s)).isoformat()
        return ("RETRYING", next_attempt, retry_iso, err_msg, None, None)

    return ("FAILED", next_attempt, None, err_msg, None, None)


def _create_or_fetch_notification_stub(
    *,
    erp_id: str,
    booking_id: Optional[str],
    goal_id: Optional[str],
    shared_event_id: Optional[str],
    kind: str,
    severity: NotificationSeverity,
    title: str,
    body: str,
    payload: dict[str, Any],
    idempotency_key: str,
    initial_status: str,
    now_iso: str,
) -> tuple[bool, UnifiedNotificationRecord]:
    nid = f"ntf_{uuid.uuid4().hex[:16]}"
    with token_vault._connect(immediate=True) as conn:
        booking_store._ensure_tables(conn)
        existing = conn.execute(
            "SELECT * FROM gcal_notifications WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing:
            return False, _row_to_notification(existing)

        try:
            conn.execute(
                """INSERT INTO gcal_notifications (
                    notification_id, erp_id, booking_id, goal_id, shared_event_id,
                    kind, severity, title, body, payload, idempotency_key,
                    delivery_status, attempt, next_retry_at, last_error,
                    read_at, pushed_at, verified_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, NULL, NULL, NULL, NULL, ?, ?)""",
                (
                    nid,
                    erp_id,
                    booking_id,
                    goal_id,
                    shared_event_id,
                    kind,
                    severity,
                    title[:250],
                    body[:2000],
                    json.dumps(payload or {}, default=str),
                    idempotency_key,
                    initial_status,
                    now_iso,
                    now_iso,
                ),
            )
        except Exception as exc:
            msg = str(exc).lower()
            if "unique" in msg or getattr(exc, "pgcode", None) == "23505":
                dup = conn.execute(
                    "SELECT * FROM gcal_notifications WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if dup:
                    return False, _row_to_notification(dup)
            raise

        row = conn.execute(
            "SELECT * FROM gcal_notifications WHERE notification_id = ?",
            (nid,),
        ).fetchone()
    return True, _row_to_notification(row)


def _update_delivery_state(
    notification_id: str,
    *,
    delivery_status: str,
    attempt: int,
    next_retry_at: Optional[str],
    last_error: Optional[str],
    pushed_at: Optional[str],
    verified_at: Optional[str],
    now_iso: str,
) -> UnifiedNotificationRecord:
    with token_vault._connect(immediate=True) as conn:
        booking_store._ensure_tables(conn)
        conn.execute(
            """UPDATE gcal_notifications
               SET delivery_status = ?,
                   attempt = ?,
                   next_retry_at = ?,
                   last_error = ?,
                   pushed_at = COALESCE(?, pushed_at),
                   verified_at = COALESCE(?, verified_at),
                   updated_at = ?
               WHERE notification_id = ?""",
            (
                delivery_status,
                int(attempt),
                next_retry_at,
                last_error,
                pushed_at,
                verified_at,
                now_iso,
                notification_id,
            ),
        )
        row = conn.execute(
            "SELECT * FROM gcal_notifications WHERE notification_id = ?",
            (notification_id,),
        ).fetchone()
    return _row_to_notification(row)


def resolve_notification_url(rec: UnifiedNotificationRecord) -> str:
    """Resolve an in-app dashboard URL for a notification record."""
    raw = str((rec.payload or {}).get("url") or "").strip()
    if raw and raw != "/calendar" and not raw.startswith("/calendar?") and not raw.startswith("/calendar/"):
        return raw
    if rec.booking_id:
        return "/dashboard?tab=appointments"
    if rec.shared_event_id:
        return "/dashboard?tab=events"
    if rec.goal_id:
        return "/dashboard?tab=goals"
    kind = str(rec.kind or "").lower()
    if "booking" in kind or "appointment" in kind:
        return "/dashboard?tab=appointments"
    if "event" in kind or "rsvp" in kind:
        return "/dashboard?tab=events"
    if "goal" in kind or "replan" in kind:
        return "/dashboard?tab=goals"
    return "/dashboard"


def notify_user(
    erp_id: str,
    *,
    kind: str,
    title: str,
    body: str,
    severity: NotificationSeverity = "info",
    booking_id: Optional[str] = None,
    goal_id: Optional[str] = None,
    shared_event_id: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    payload: Optional[dict[str, Any]] = None,
    send_push: bool = True,
    url: str = "/dashboard",
    now: Optional[datetime.datetime] = None,
) -> tuple[bool, UnifiedNotificationRecord]:
    """Persist an idempotent user notification and attempt verified Web Push if enabled."""
    now_utc = _now_utc(now)
    now_iso = now_utc.isoformat()
    uid = str(erp_id or "").strip()
    if not uid:
        raise ValueError("erp_id is required for notifications.")

    idem = (idempotency_key or "").strip() or f"ntf:{uid}:{kind}:{uuid.uuid4().hex[:12]}"
    clean_payload = dict(payload or {})
    if url and "url" not in clean_payload:
        clean_payload["url"] = url

    initial_status = "PENDING" if send_push else "IN_APP_ONLY"
    created, record = _create_or_fetch_notification_stub(
        erp_id=uid,
        booking_id=booking_id,
        goal_id=goal_id,
        shared_event_id=shared_event_id,
        kind=kind,
        severity=severity,
        title=title,
        body=body,
        payload=clean_payload,
        idempotency_key=idem,
        initial_status=initial_status,
        now_iso=now_iso,
    )
    if not created or not send_push:
        return created, record

    subs = _get_push_subscriptions_for_user(uid)
    status, attempt, next_retry, err, pushed_at, verified_at = _attempt_push_delivery(
        uid,
        record.title,
        record.body,
        url=str(clean_payload.get("url") or url),
        subs=subs,
        now_utc=now_utc,
        prev_attempt=record.attempt,
    )
    updated = _update_delivery_state(
        record.notification_id,
        delivery_status=status,
        attempt=attempt,
        next_retry_at=next_retry,
        last_error=err,
        pushed_at=pushed_at,
        verified_at=verified_at,
        now_iso=now_iso,
    )
    return True, updated


def notify_booking_participants(
    booking: AppointmentRecord,
    *,
    actor_erp_id: str,
    event_kind: str,
    title: str,
    body: str,
    severity: NotificationSeverity = "info",
    idempotency_prefix: Optional[str] = None,
    extra_payload: Optional[dict[str, Any]] = None,
    exclude_actor: bool = True,
    send_push: bool = True,
    now: Optional[datetime.datetime] = None,
) -> list[UnifiedNotificationRecord]:
    """Notify booking organizer, host, and participants using deterministic per-recipient idempotency keys."""
    recipient_ids: list[str] = []
    seen: set[str] = set()
    raw_candidates = [booking.organizer_erp_id]
    if booking.host_erp_id:
        raw_candidates.append(booking.host_erp_id)
    for part in booking.participants:
        raw_candidates.append(part.participant_erp_id)

    for pid in raw_candidates:
        cleaned = str(pid or "").strip()
        if not cleaned or cleaned in seen:
            continue
        if exclude_actor and cleaned == actor_erp_id:
            continue
        seen.add(cleaned)
        recipient_ids.append(cleaned)

    if not recipient_ids and actor_erp_id:
        recipient_ids = [actor_erp_id]

    prefix = (idempotency_prefix or f"bkgnotif:{booking.booking_id}:rev{booking.revision}:{event_kind}").strip()
    base_payload = {
        "booking_id": booking.booking_id,
        "booking_type": booking.booking_type.value,
        "status": booking.status.value,
        "revision": booking.revision,
        "start_at": booking.start_at,
        "end_at": booking.end_at,
        "actor_erp_id": actor_erp_id,
        **(extra_payload or {}),
    }

    records: list[UnifiedNotificationRecord] = []
    for pid in recipient_ids:
        _, rec = notify_user(
            pid,
            kind=event_kind,
            severity=severity,
            title=title,
            body=body,
            booking_id=booking.booking_id,
            idempotency_key=f"{prefix}:{pid}",
            payload=base_payload,
            send_push=send_push,
            url="/dashboard?tab=appointments",
            now=now,
        )
        records.append(rec)
    return records


def list_notifications(
    erp_id: str,
    *,
    unread_only: bool = False,
    limit: int = 50,
) -> list[UnifiedNotificationRecord]:
    uid = str(erp_id or "").strip()
    if not uid:
        return []
    safe_limit = max(1, min(int(limit), 200))
    where_read = " AND read_at IS NULL" if unread_only else ""
    with token_vault._connect() as conn:
        booking_store._ensure_tables(conn)
        rows = conn.execute(
            f"""SELECT * FROM gcal_notifications
                WHERE erp_id = ?{where_read}
                ORDER BY created_at DESC, notification_id DESC
                LIMIT ?""",
            (uid, safe_limit),
        ).fetchall()
    return [_row_to_notification(r) for r in rows]


def get_notification(notification_id: str, erp_id: str) -> Optional[UnifiedNotificationRecord]:
    uid = str(erp_id or "").strip()
    nid = str(notification_id or "").strip()
    if not uid or not nid:
        return None
    with token_vault._connect() as conn:
        booking_store._ensure_tables(conn)
        row = conn.execute(
            "SELECT * FROM gcal_notifications WHERE notification_id = ? AND erp_id = ?",
            (nid, uid),
        ).fetchone()
    return _row_to_notification(row) if row else None


def mark_read(
    notification_id: str,
    erp_id: str,
    *,
    now: Optional[datetime.datetime] = None,
) -> Optional[UnifiedNotificationRecord]:
    uid = str(erp_id or "").strip()
    nid = str(notification_id or "").strip()
    if not uid or not nid:
        return None
    now_iso = _now_utc(now).isoformat()
    with token_vault._connect(immediate=True) as conn:
        booking_store._ensure_tables(conn)
        conn.execute(
            """UPDATE gcal_notifications
               SET read_at = COALESCE(read_at, ?), updated_at = ?
               WHERE notification_id = ? AND erp_id = ?""",
            (now_iso, now_iso, nid, uid),
        )
        row = conn.execute(
            "SELECT * FROM gcal_notifications WHERE notification_id = ? AND erp_id = ?",
            (nid, uid),
        ).fetchone()
    return _row_to_notification(row) if row else None


def mark_all_read(erp_id: str, *, now: Optional[datetime.datetime] = None) -> int:
    uid = str(erp_id or "").strip()
    if not uid:
        return 0
    now_iso = _now_utc(now).isoformat()
    with token_vault._connect(immediate=True) as conn:
        booking_store._ensure_tables(conn)
        cur = conn.execute(
            """UPDATE gcal_notifications
               SET read_at = ?, updated_at = ?
               WHERE erp_id = ? AND read_at IS NULL""",
            (now_iso, now_iso, uid),
        )
        return int(cur.rowcount or 0)


def process_due_notification_retries(
    *,
    limit: int = 25,
    now: Optional[datetime.datetime] = None,
) -> dict[str, Any]:
    """Retry due PENDING / RETRYING Web Push notifications with exponential backoff."""
    now_utc = _now_utc(now)
    now_iso = now_utc.isoformat()
    safe_limit = max(1, min(int(limit), 100))

    with token_vault._connect() as conn:
        booking_store._ensure_tables(conn)
        rows = conn.execute(
            """SELECT * FROM gcal_notifications
               WHERE delivery_status IN ('PENDING', 'RETRYING')
               ORDER BY COALESCE(next_retry_at, created_at) ASC
               LIMIT ?""",
            (safe_limit * 3,),
        ).fetchall()

    due_records: list[UnifiedNotificationRecord] = []
    for row in rows:
        rec = _row_to_notification(row)
        nr_dt = booking_store._parse_dt(rec.next_retry_at)
        if rec.delivery_status == "PENDING" or (nr_dt is not None and nr_dt <= now_utc):
            due_records.append(rec)
            if len(due_records) >= safe_limit:
                break

    summary: dict[str, Any] = {
        "checked": len(due_records),
        "delivered": 0,
        "retrying": 0,
        "failed": 0,
        "in_app_only": 0,
    }

    for rec in due_records:
        subs = _get_push_subscriptions_for_user(rec.erp_id)
        target_url = resolve_notification_url(rec)
        status, attempt, next_retry, err, pushed_at, verified_at = _attempt_push_delivery(
            rec.erp_id,
            rec.title,
            rec.body,
            url=target_url,
            subs=subs,
            now_utc=now_utc,
            prev_attempt=rec.attempt,
        )
        _update_delivery_state(
            rec.notification_id,
            delivery_status=status,
            attempt=attempt,
            next_retry_at=next_retry,
            last_error=err,
            pushed_at=pushed_at,
            verified_at=verified_at,
            now_iso=now_iso,
        )
        if status == "DELIVERED":
            summary["delivered"] += 1
        elif status == "RETRYING":
            summary["retrying"] += 1
        elif status == "FAILED":
            summary["failed"] += 1
        else:
            summary["in_app_only"] += 1

    return summary
