"""
notifier.py — "your class starts in 10 minutes" push notifications.

Two pieces:
  1. send_push() — wraps pywebpush + VAPID signing to deliver one
     notification to one subscribed browser/device.
  2. run_scheduler_tick() — the per-minute job: for every student with an
     active push subscription, check whether they have a lecture or lab
     starting in REMINDER_MINUTES_BEFORE minutes, and if so, notify them
     exactly once (deduplicated via redis_client.set_if_not_exists, with a
     notification_log DB row as a durable backstop). No class reminders go
     out on holidays, exam days or breaks (academic_calendar decides); the
     evening before an exam period starts, students get one exam reminder.

Wired into the FastAPI app lifespan in api/api.py — see start_scheduler()/
stop_scheduler(). Uses a plain asyncio background task rather than pulling
in APScheduler, since one job on one fixed interval doesn't need a full
scheduling library.
"""

from __future__ import annotations

import asyncio
import datetime
import inspect
import ipaddress
import json
import logging
import os
import socket
from urllib.parse import urlparse

import db.connection as db_conn
from .. import feature_switches, redis_client
from . import academic_calendar, service

logger = logging.getLogger("aura.timetable.notifier")

REMINDER_MINUTES_BEFORE = int(os.environ.get("TIMETABLE_REMINDER_MINUTES", "10"))
SCHEDULER_INTERVAL_SECONDS = int(os.environ.get("TIMETABLE_SCHEDULER_INTERVAL_SECONDS", "60"))
# Exam reminders go out from 6 PM IST the evening before. A window rather than
# one minute, so a backend that was asleep at 6 PM still sends them.
EXAM_REMINDER_HOURS = range(18, 22)
MAX_CATCH_UP_MINUTES = 5

def _vapid_private_key() -> str:
    return os.environ.get("VAPID_PRIVATE_KEY", "").strip()


def _vapid_contact_email() -> str:
    return os.environ.get("VAPID_CONTACT_EMAIL", "mailto:aura-admin@dau.ac.in").strip()


def _get_active_subscriptions() -> list[dict]:
    return db_conn.query(
        """SELECT id, erp_id, endpoint, p256dh, auth_key
           FROM push_subscriptions WHERE is_active = TRUE""",
    )


ALLOWED_PUSH_HOSTS = (
    "fcm.googleapis.com",
    "android.googleapis.com",
    "updates.push.services.mozilla.com",
    "push.services.mozilla.com",
    "web.push.apple.com",
    "push.apple.com",
    "notify.windows.com",
)


def validate_push_endpoint(endpoint: str) -> str:
    """Validate and normalize a Web Push endpoint URL, raising ValueError if unsafe."""
    cleaned = (endpoint or "").strip()
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
    ):
        raise ValueError("Push endpoint must be a valid HTTPS URL.")
    try:
        ipaddress.ip_address(host)
        raise ValueError("IP-literal push endpoints are not permitted.")
    except ValueError as exc:
        if "IP-literal" in str(exc):
            raise
    if not any(host == allowed or host.endswith("." + allowed) for allowed in ALLOWED_PUSH_HOSTS):
        raise ValueError("Unsupported Web Push service domain.")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        infos = []
    for info in infos:
        ip_raw = info[4][0].split("%", 1)[0]
        addr = ipaddress.ip_address(ip_raw)
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_reserved
            or addr.is_multicast
            or addr.is_unspecified
        ):
            raise ValueError("Push endpoint resolves to a non-public IP address.")
    return cleaned


def _no_redirect_session():
    try:
        import requests
    except ImportError:
        return None

    class _NoRedirectSession(requests.Session):
        def resolve_redirects(self, *args, **kwargs):
            raise requests.TooManyRedirects("Redirects are not permitted for Web Push endpoints.")

    sess = _NoRedirectSession()
    sess.max_redirects = 0
    return sess


def send_push(subscription: dict, title: str, body: str, url: str = "/dashboard") -> bool:
    """Sends one Web Push message. Returns False (and deactivates the
    subscription) if the push service reports it's gone (410/404)."""
    vapid_private_key = _vapid_private_key()
    if not vapid_private_key:
        logger.warning("VAPID_PRIVATE_KEY not configured — skipping push send (dev/demo mode).")
        return False
    try:
        endpoint = validate_push_endpoint(str(subscription.get("endpoint") or ""))
    except ValueError as exc:
        logger.warning("Blocked unsafe push endpoint for subscription %s: %s", subscription.get("id"), exc)
        return False
    try:
        from pywebpush import webpush, WebPushException
    except ImportError:
        logger.warning("pywebpush not installed — run `pip install pywebpush` to enable push notifications.")
        return False

    payload = json.dumps({"title": title, "body": body, "url": url})
    kwargs = {}
    try:
        if "requests_session" in inspect.signature(webpush).parameters:
            session = _no_redirect_session()
            if session is not None:
                kwargs["requests_session"] = session
    except (TypeError, ValueError):
        pass
    try:
        webpush(
            subscription_info={
                "endpoint": endpoint,
                "keys": {"p256dh": subscription["p256dh"], "auth": subscription["auth_key"]},
            },
            data=payload,
            vapid_private_key=vapid_private_key,
            vapid_claims={"sub": _vapid_contact_email()},
            **kwargs,
        )
        return True
    except WebPushException as e:
        status = getattr(e.response, "status_code", None)
        if status in (404, 410):
            db_conn.execute(
                "UPDATE push_subscriptions SET is_active = FALSE WHERE id = %s",
                (subscription["id"],),
            )
        else:
            logger.warning("Push send failed for subscription %s: %s", subscription["id"], e)
        return False


def _already_notified(erp_id: str, class_date: datetime.date, start_time: str, course_code: str) -> bool:
    """Fast path: Redis SETNX. Falls back to the durable notification_log
    table if Redis isn't available. This is best-effort replay prevention:
    concurrent workers can both see an empty log before either sends.

    The docstring (and the schema comment on notification_log, which even
    grants SELECT on it for this purpose) always promised that fallback, but
    it was never implemented: with Redis down, set_if_not_exists silently
    degrades to a per-process in-memory store that can't see other gunicorn
    workers' claims and is empty after every restart, and nothing ever read
    notification_log -- so every worker sent its own copy of each reminder.
    """
    key = f"aura:timetable_notif:{erp_id}:{class_date.isoformat()}:{start_time}:{course_code}"
    if not redis_client.set_if_not_exists(key, ttl_seconds=6 * 3600):
        return True  # already claimed
    if redis_client.available():
        return False  # Redis is the shared source of truth and we're first
    try:
        rows = db_conn.query(
            """SELECT 1 FROM notification_log
               WHERE erp_id = %s AND class_date = %s
                 AND start_time = %s AND course_code = %s
               LIMIT 1""",
            (erp_id, class_date, start_time, course_code),
        )
        if rows:
            return True
    except Exception:
        # Fail open (send) rather than silently drop a reminder because the
        # dedup lookup failed -- same choice _record_sent makes on its side.
        logger.warning("notification_log dedup lookup failed; sending anyway.", exc_info=True)
    return False  # we're first — go ahead and send


def _record_sent(erp_id: str, class_date: datetime.date, start_time: str, course_code: str) -> None:
    try:
        db_conn.execute(
            """INSERT INTO notification_log (erp_id, class_date, start_time, course_code)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (erp_id, class_date, start_time, course_code) DO NOTHING""",
            (erp_id, class_date, start_time, course_code),
        )
    except Exception:
        logger.exception("Failed to write notification_log row (non-fatal — Redis dedup still applies).")


def scheduler_enabled() -> bool:
    return os.getenv("AURA_SCHEDULER_ENABLED", "true").strip().lower() == "true"


def _claim_notification_slot(
    erp_id: str, class_date: datetime.date, start_time: str, course_code: str
) -> bool:
    """Atomically claim this notification in Postgres when Redis is unavailable."""
    if redis_client.available():
        return True
    if not os.environ.get("AUTH_DB_URL", "").strip():
        return True
    try:
        with db_conn.get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO notification_log (erp_id, class_date, start_time, course_code)
                   VALUES (%s, %s, %s, %s)
                   ON CONFLICT (erp_id, class_date, start_time, course_code) DO NOTHING
                   RETURNING 1""",
                (erp_id, class_date, start_time, course_code),
            )
            return cur.fetchone() is not None
    except Exception:
        logger.warning("Atomic notification_log claim failed; falling back open.", exc_info=True)
        return True


def _release_notification_claim(
    erp_id: str, class_date: datetime.date, start_time: str, course_code: str
) -> None:
    if redis_client.available() or not os.environ.get("AUTH_DB_URL", "").strip():
        return
    try:
        db_conn.execute(
            """DELETE FROM notification_log
               WHERE erp_id = %s AND class_date = %s AND start_time = %s AND course_code = %s""",
            (erp_id, class_date, start_time, course_code),
        )
    except Exception:
        logger.debug("Could not release notification_log claim after failed push.", exc_info=True)


def _notify_once(
    erp_id: str, subs: list[dict], date: datetime.date, start_time: str, code: str, title: str, body: str,
) -> int:
    """Send one deduplicated notification to all of a student's devices."""
    if _already_notified(erp_id, date, start_time, code):
        return 0
    if not _claim_notification_slot(erp_id, date, start_time, code):
        return 0
    sent = sum(1 for sub in subs if send_push(sub, title, body))
    if sent:
        _record_sent(erp_id, date, start_time, code)
    else:
        _release_notification_claim(erp_id, date, start_time, code)
    return sent


def _subscriptions_by_erp() -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for sub in _get_active_subscriptions():
        grouped.setdefault(sub["erp_id"], []).append(sub)
    return grouped


def _send_exam_reminders(now: datetime.datetime) -> int:
    """Tell students whose exam period starts tomorrow. Only the period is
    published, so this cannot name individual papers or times."""
    tomorrow = now.date() + datetime.timedelta(days=1)
    if now.hour not in EXAM_REMINDER_HOURS or not any(p.start == tomorrow for p in academic_calendar.EXAMS):
        return 0
    sent = 0
    for erp_id, subs in _subscriptions_by_erp().items():
        if str(erp_id).startswith("FAC_"):
            continue
        exam = academic_calendar.exam_starting_on(tomorrow, erp_id)
        if exam:
            sent += _notify_once(
                erp_id, subs, now.date(), f"{EXAM_REMINDER_HOURS.start}:00", "EXAM",
                f"{exam.title} starts tomorrow",
                f"{exam.start:%d %b} to {exam.end:%d %b}. Check the exam timetable for your papers. "
                "Class reminders are paused during exams.",
            )
    return sent


def _class_batch(erp_ids, now: datetime.datetime) -> tuple[bool, service.StudentBatch | None]:
    """(is any class due, the students' timetable reads).

    Most minutes no class starts anywhere, and one query settles that for
    everyone. Otherwise all students are read together. If that fails, each
    student is looked up alone, so one bad read cannot silence every reminder.
    """
    starts_at = (now + datetime.timedelta(minutes=REMINDER_MINUTES_BEFORE)).strftime("%H:%M")
    try:
        if not service.any_class_starts_at(starts_at):
            return False, None
        return True, service.StudentBatch(erp_ids)
    except Exception:
        logger.warning("Batched timetable read failed; looking students up one by one.", exc_info=True)
        return True, None


def run_scheduler_tick(now: datetime.datetime | None = None) -> int:
    """One tick: find every student with an active subscription who has a
    lecture/lab starting in REMINDER_MINUTES_BEFORE minutes, and notify
    them. Returns the number of notifications sent (for logging/tests)."""
    if not feature_switches.is_on("reminders"):
        return 0
    # IST, not the server's local clock: timetable times are IST wall-clock
    # and the container runs in UTC (see service.find_slots_starting_in).
    now = now or datetime.datetime.now(service._IST)
    sent_count = _send_exam_reminders(now)  # before the weekend guard: exams can start on a Monday

    # BUG-04 fix: the scheduler runs every minute with no day-of-week guard.
    # The academic calendar only has classes Mon–Fri; if a bad timetable
    # import ever produces a day_of_week=5/6 row (Sat/Sun), this tick would
    # otherwise notify every subscribed student every weekend for a class
    # that was never supposed to exist on that day.
    if now.weekday() >= 5:  # Saturday or Sunday
        return sent_count

    subscriptions = _subscriptions_by_erp()
    due, batch = _class_batch(subscriptions, now) if subscriptions else (False, None)
    if not due:
        return sent_count
    shared = {"batch": batch} if batch else {}

    starting: list[tuple[str, list[dict], dict]] = []
    for erp_id, subs in subscriptions.items():
        try:
            slots = service.find_slots_starting_in(erp_id, REMINDER_MINUTES_BEFORE, now=now, **shared)
        except Exception:
            logger.exception("Failed to resolve timetable for %s during scheduler tick.", erp_id)
            continue
        starting += [(erp_id, subs, slot) for slot in slots if slot["session_type"] in ("lecture", "lab")]

    # Everyone's missing names come from one lookup.
    named = service.with_course_names({"timetable": [slot for _, _, slot in starting]})["timetable"]
    for (erp_id, subs, _), slot in zip(starting, named):
        title = f"{slot['session_type'].capitalize()} in {REMINDER_MINUTES_BEFORE} minutes"
        room = f" · {slot['room']}" if slot.get("room") else ""
        body = f"{service.class_title(slot)} at {slot['start_time']}{room}"
        sent_count += _notify_once(
            erp_id, subs, now.date(), slot["start_time"], slot["course_code"], title, body,
        )

    return sent_count


_scheduler_task: asyncio.Task | None = None


def _minutes_due(last: datetime.datetime | None, now: datetime.datetime) -> list[datetime.datetime]:
    """Minutes to process on this wake-up, oldest first.

    A class only matches in the exact minute REMINDER_MINUTES_BEFORE it. Each
    loop takes the interval plus the tick's own running time, so the clock
    drifts and regularly steps over a minute; its reminders were then lost.
    """
    now = now.replace(second=0, microsecond=0)
    if last is None:
        return [now]
    missed = min(int((now - last).total_seconds() // 60), MAX_CATCH_UP_MINUTES)
    return [now - datetime.timedelta(minutes=back) for back in range(missed - 1, -1, -1)]


async def _scheduler_loop():
    last: datetime.datetime | None = None
    while True:
        try:
            for minute in _minutes_due(last, datetime.datetime.now(service._IST)):
                last = minute
                should_run = True
                if redis_client.available():
                    # Outlives the catch-up window, so two workers never redo a minute.
                    should_run = redis_client.set_if_not_exists(
                        f"aura:timetable_scheduler_tick:{minute:%Y-%m-%dT%H:%M}",
                        ttl_seconds=(MAX_CATCH_UP_MINUTES + 1) * 60,
                    )
                if should_run:
                    await asyncio.to_thread(run_scheduler_tick, minute)
        except Exception:
            logger.exception("Timetable notification scheduler tick failed.")
        await asyncio.sleep(SCHEDULER_INTERVAL_SECONDS)


def start_scheduler() -> None:
    if not scheduler_enabled():
        logger.info("Timetable notification scheduler disabled via AURA_SCHEDULER_ENABLED.")
        return
    if datetime.datetime.now(service._IST).date() > academic_calendar.COVERAGE[1]:
        logger.warning("academic_calendar.py ends on %s: exams and breaks after that no longer pause "
                       "class reminders. Add the new academic calendar.", academic_calendar.COVERAGE[1])
    global _scheduler_task
    if _scheduler_task is None or _scheduler_task.done():
        _scheduler_task = asyncio.create_task(_scheduler_loop())
        logger.info(
            "Timetable notification scheduler started (every %ss, reminder %s min before class).",
            SCHEDULER_INTERVAL_SECONDS, REMINDER_MINUTES_BEFORE,
        )


def stop_scheduler() -> None:
    global _scheduler_task
    if _scheduler_task is not None:
        _scheduler_task.cancel()
        _scheduler_task = None
