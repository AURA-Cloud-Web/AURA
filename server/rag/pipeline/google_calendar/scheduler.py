"""
scheduler.py — Nightly auto-sync cron for Google Calendar.

Runs at 2 AM every night (configurable via GCAL_AUTO_SYNC_HOUR env var).
For every student who asked for their timetable in Google Calendar, triggers a
background sync to pick up any timetable_master changes made during the day.

Integration:
  Called from server/main.py (or app lifespan) on startup:

    from pipeline.google_calendar.scheduler import start_scheduler
    start_scheduler()

  Also starts the retry worker (idempotent — safe to call multiple times).

Design note:
  Uses a simple threading.Timer-based scheduler rather than APScheduler to
  avoid an extra dependency. If APScheduler is already in requirements,
  uncomment the APScheduler block below and delete the threading.Timer block.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone

logger = logging.getLogger("aura.gcal.scheduler")

_AUTO_SYNC_HOUR = int(os.environ.get("GCAL_AUTO_SYNC_HOUR", "2"))  # default 2 AM UTC


def _seconds_until_next_run(hour: int) -> float:
    """Compute seconds until the next occurrence of `hour:00 UTC`."""
    now = datetime.now(timezone.utc)
    target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= now:
        from datetime import timedelta
        target += timedelta(days=1)
    return (target - now).total_seconds()


def _run_nightly_sync() -> None:
    """
    Called once per night. Iterates all linked students with write scope
    and enqueues a full sync for each. Errors per-student are logged but
    do not stop other students from syncing.
    """
    logger.info("[scheduler] Nightly auto-sync starting.")
    run_key = datetime.now(timezone.utc).date().isoformat()
    try:
        if not _claim_nightly_sync_run(run_key):
            logger.info("[scheduler] Nightly auto-sync for %s already claimed by another worker.", run_key)
            return
        from .token_vault import _connect as _vault_connect, _supports_timetable_sync, SCOPE_EVENTS, SYNC_FULL, SYNC_PART
        from pipeline.timetable.service import StudentBatch, _CohortLookup, get_effective_timetable
        from .sync_job import enqueue_sync
        from .timetable_sync import slots_to_follow

        # Only those who asked for their classes. Others linked their calendar for the chat or for bookings.
        asked = f" AND timetable_sync IN ('{SYNC_FULL}', '{SYNC_PART}')" if _supports_timetable_sync() else ""
        with _vault_connect() as conn:
            rows = conn.execute(
                f"SELECT erp_id FROM gcal_tokens WHERE scope = ?{asked}",
                (SCOPE_EVENTS,),
            ).fetchall()

        synced = 0
        batch = StudentBatch([row["erp_id"] for row in rows])
        for row in rows:
            erp_id = row["erp_id"]
            try:
                # Resolve cohort from DB; infer dynamic year/sem and skip unconfigured sections.
                r = batch.profile(erp_id)
                if not r or r["role"] != "student":
                    logger.debug(
                        "[scheduler] No identity_map row for %s — skipping auto-sync.", erp_id
                    )
                    continue

                yr, sem, sec, dept = r.get("current_year"), r.get("current_sem"), r.get("current_sec"), r.get("dept")
                if yr is None or sem is None or not dept:
                    from api.routes.identity_routes import _infer_role_and_cohort
                    inferred = _infer_role_and_cohort(r.get("email") or f"{erp_id}@dau.ac.in")
                    if inferred.get("role") == "student":
                        yr = yr if yr is not None else inferred.get("current_year")
                        sem = sem if sem is not None else inferred.get("current_sem")
                        dept = dept or inferred.get("dept")
                if yr is None or sem is None or not sec:
                    logger.debug("[scheduler] Cohort incomplete for %s — skipping auto-sync.", erp_id)
                    continue

                cohort = _CohortLookup(
                    role="student",
                    erp_id=erp_id,
                    current_year=yr,
                    current_sem=sem,
                    current_sec=sec,
                    current_lab_group=r.get("current_lab_group"),
                    dept=dept,
                )
                effective = get_effective_timetable(cohort, batch)
                slots = slots_to_follow(erp_id, effective.get("timetable", []))
                if slots:
                    enqueue_sync(erp_id, slots, scope="full", nightly=True)
                    synced += 1
            except ValueError:
                # Already has a running job — skip
                pass
            except Exception as exc:
                logger.error("[scheduler] Auto-sync failed for %s: %s", erp_id, exc)

        logger.info("[scheduler] Nightly auto-sync enqueued %d students.", synced)
    except Exception as exc:
        logger.exception("[scheduler] Nightly sync runner crashed: %s", exc)
    finally:
        # Schedule the next run
        _schedule_next()


def _schedule_next() -> None:
    with _scheduler_lock:
        if not _scheduler_started or _stop_event.is_set():
            return
        global _timer
        delay = _seconds_until_next_run(_AUTO_SYNC_HOUR)
        t = threading.Timer(delay, _run_nightly_sync)
        t.name = "gcal-nightly-sync"
        t.daemon = True
        _timer = t
        t.start()
        logger.info(
            "[scheduler] Next auto-sync scheduled in %.0f seconds (at UTC %02d:00).",
            delay, _AUTO_SYNC_HOUR,
        )


_scheduler_started = False
_scheduler_lock = threading.Lock()
_stop_event = threading.Event()
_timer: threading.Timer | None = None
_NIGHTLY_ADVISORY_LOCK_ID = 791342105


def scheduler_enabled() -> bool:
    return os.getenv("AURA_SCHEDULER_ENABLED", "true").strip().lower() == "true"


def _claim_nightly_sync_run(run_key: str) -> bool:
    """Ensure only one worker process runs nightly auto-sync per UTC date."""
    try:
        from .. import redis_client

        if redis_client.available():
            return redis_client.set_if_not_exists(
                f"aura:gcal_nightly_sync:{run_key}",
                ttl_seconds=20 * 3600,
            )
    except Exception:
        logger.debug("Redis nightly claim check failed; falling back to DB.", exc_info=True)

    from .token_vault import _connect as _vault_connect, uses_postgres

    if not uses_postgres():
        with _vault_connect(immediate=True) as conn:
            row = conn.execute(
                """INSERT INTO gcal_scheduler_claims (claim_key, claimed_at)
                   VALUES (?, ?) ON CONFLICT DO NOTHING RETURNING claim_key""",
                (f"nightly:{run_key}", datetime.now(timezone.utc).isoformat()),
            ).fetchone()
        return row is not None

    import db.connection as db_conn

    claim_detail = f"nightly:{run_key}"
    with db_conn.get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (_NIGHTLY_ADVISORY_LOCK_ID,))
        cur.execute(
            """SELECT 1 FROM gcal_audit_log
               WHERE erp_id = %s AND action = %s AND (detail->>'run') = %s
               LIMIT 1""",
            ("__scheduler__", "nightly_sync", claim_detail),
        )
        if cur.fetchone() is not None:
            return False
        cur.execute(
            """INSERT INTO gcal_audit_log (erp_id, action, status, detail, ts)
               VALUES (%s, %s, %s, %s::jsonb, %s)""",
            (
                "__scheduler__",
                "nightly_sync",
                "claimed",
                json.dumps({"run": claim_detail}),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        return True


def start_scheduler() -> None:
    """
    Start the nightly auto-sync scheduler and the retry worker daemon.
    Idempotent — safe to call multiple times (only the first call takes effect).
    """
    if not scheduler_enabled():
        logger.info("[scheduler] Google Calendar scheduler disabled via AURA_SCHEDULER_ENABLED.")
        return

    global _scheduler_started
    with _scheduler_lock:
        if _scheduler_started:
            return
        _stop_event.clear()
        _scheduler_started = True

    from .retry_queue import start_retry_worker
    start_retry_worker()
    _schedule_next()
    logger.info("[scheduler] Google Calendar scheduler and retry worker started.")


def stop_scheduler() -> None:
    """Cancel scheduled nightly timers and stop the background retry worker."""
    global _scheduler_started, _timer
    with _scheduler_lock:
        _stop_event.set()
        _scheduler_started = False
        if _timer is not None:
            _timer.cancel()
            _timer = None
    from .retry_queue import stop_retry_worker
    stop_retry_worker()
