"""
sync_job.py — Async background sync worker.

The /calendar/timetable/sync endpoint now returns immediately with a job_id
(HTTP 202 Accepted) instead of blocking until all Google API calls finish.
This module runs the actual sync in a background thread.

Architecture:
  ThreadPoolExecutor (max 4 workers) — one worker per erp_id syncing.
  sync_status.py    — job lifecycle DB (PENDING→RUNNING→COMPLETED/FAILED)
  retry_queue.py    — failed individual slots queued for automatic retry
  audit_log.py      — append-only log of every sync result

Why ThreadPoolExecutor rather than asyncio or Celery?
  - AURA's FastAPI server already runs in a single asyncio event loop.
  - Calendar API calls are blocking (requests library), so they'd block the
    event loop if run as coroutines. Offloading to threads is the correct
    pattern for this codebase without adding a full task queue system.
  - Celery or RQ would add operational complexity (Redis/RabbitMQ dependency)
    not justified for the current scale. If the user base grows to >10k
    students syncing simultaneously, move to Celery + Redis.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from .writer import sync_timetable, CalendarWriteError
from .sync_status import (
    acquire_job,
    mark_running,
    mark_completed,
    mark_failed,
    touch_job,
)
from .audit_log import log_action
from .retry_queue import enqueue_failed_slots
from .token_vault import CalendarNotLinked, CalendarVaultError

logger = logging.getLogger("aura.gcal.sync_job")

_executor_lock = threading.Lock()
_executor: ThreadPoolExecutor | None = ThreadPoolExecutor(
    max_workers=4,
    thread_name_prefix="gcal-sync",
)


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None or getattr(_executor, "_shutdown", False):
            _executor = ThreadPoolExecutor(
                max_workers=4,
                thread_name_prefix="gcal-sync",
            )
        return _executor


def shutdown_executor(wait: bool = True) -> None:
    """Gracefully shut down the background sync thread pool."""
    global _executor
    with _executor_lock:
        executor = _executor
        _executor = None
    if executor is not None:
        executor.shutdown(wait=wait)


def enqueue_sync(
    erp_id: str,
    timetable_slots: list[dict],
    *,
    scope: str = "full",
    subject_code: str | None = None,
    holidays: list | None = None,
) -> str:
    """
    Schedule a sync job in the background. Returns the job_id immediately.

    Raises ValueError if a sync is already running for this student
    (prevents double-submit on slow connections).
    """
    job_id = acquire_job(erp_id, scope=scope, subject_code=subject_code)
    if job_id is None:
        raise ValueError(
            f"A sync job is already running for {erp_id}. "
            "Wait for it to complete before starting another."
        )

    try:
        _get_executor().submit(_run_sync_job, job_id, erp_id, timetable_slots, scope, subject_code, holidays or [])
    except RuntimeError:
        mark_failed(job_id, errors=["Could not schedule the sync worker."])
        raise
    logger.info(
        "[sync_job] Enqueued job %s for %s (scope=%s)", job_id, erp_id, scope
    )
    return job_id


def _run_sync_job(
    job_id: str,
    erp_id: str,
    timetable_slots: list[dict],
    scope: str,
    subject_code: str | None,
    holidays: list,
) -> None:
    """Background worker — runs in a ThreadPoolExecutor thread."""
    if not mark_running(job_id):
        return
    logger.info("[sync_job:%s] Starting sync for %s", job_id, erp_id)

    try:
        result = sync_timetable(
            erp_id,
            timetable_slots,
            holidays=holidays,
            scope=scope,
            subject_code=subject_code,
            on_progress=lambda: touch_job(job_id),
        )
    except CalendarNotLinked:
        msg = "Google Calendar is disconnected. Please link your calendar again."
        mark_failed(job_id, errors=[msg])
        log_action(erp_id, "sync", "failed", {"job_id": job_id, "reason": "not_linked"})
        return
    except CalendarVaultError:
        msg = "Stored Google Calendar credentials are unavailable. Please reconnect Google Calendar."
        mark_failed(job_id, errors=[msg])
        log_action(erp_id, "sync", "failed", {"job_id": job_id, "reason": "vault_error"})
        return
    except CalendarWriteError as exc:
        msg = "Google Calendar rejected or failed to process the sync request."
        mark_failed(job_id, errors=[msg])
        log_action(erp_id, "sync", "failed", {"job_id": job_id, "reason": type(exc).__name__})
        logger.error("[sync_job:%s] CalendarWriteError for %s: %s", job_id, erp_id, exc)
        return
    except Exception:
        msg = "Unexpected error while syncing Google Calendar. Please try again later."
        mark_failed(job_id, errors=[msg])
        log_action(erp_id, "sync", "failed", {"job_id": job_id, "reason": "unexpected_error"})
        logger.exception("[sync_job:%s] Unexpected error for %s", job_id, erp_id)
        return

    # Queue individual slot/delete errors for retry
    errors = list(result.get("errors") or [])
    if result.get("failed_slots") or result.get("failed_ops"):
        try:
            enqueue_failed_slots(
                erp_id,
                result.get("failed_slots") or [],
                holidays=holidays,
                failed_ops=result.get("failed_ops"),
            )
        except Exception:
            errors.append("Automatic retry could not be scheduled.")
            logger.exception("[sync_job:%s] Failed to enqueue retries", job_id)

    status = "partial" if errors else "success"
    completed = mark_completed(
        job_id,
        created=result.get("created", 0),
        updated=result.get("updated", 0),
        skipped=result.get("skipped", 0),
        removed=result.get("removed", 0),
        errors=errors,
    )
    if not completed:
        return
    log_action(
        erp_id,
        "sync",
        status,
        {
            "job_id": job_id,
            "created": result.get("created", 0),
            "updated": result.get("updated", 0),
            "skipped": result.get("skipped", 0),
            "removed": result.get("removed", 0),
            "merged": result.get("merged", 0),
            "errors": errors,
        },
    )
    logger.info(
        "[sync_job:%s] Completed for %s — created=%d updated=%d skipped=%d removed=%d errors=%d",
        job_id, erp_id,
        result.get("created", 0), result.get("updated", 0),
        result.get("skipped", 0), result.get("removed", 0),
        len(errors),
    )
