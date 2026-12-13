"""Durable lifecycle for timetable-to-Google-Calendar sync jobs."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

from .audit_log import log_action
from .token_vault import _connect, _supports_heartbeat_column

logger = logging.getLogger("aura.gcal.sync_status")

_STALE_JOB_MINUTES = 10
_ACTIVE = "status IN ('PENDING', 'RUNNING')"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stale_timestamp_expr() -> str:
    if _supports_heartbeat_column():
        return "COALESCE(heartbeat_at, triggered_at)"
    return "triggered_at"


def _record_stale_audit(expired_rows: list) -> None:
    for row in expired_rows:
        try:
            log_action(
                row["erp_id"],
                "sync",
                "failed",
                {"job_id": row["job_id"], "reason": "stale_timeout"},
            )
        except Exception:
            logger.debug("Could not write stale_timeout audit entry for job %s", row["job_id"], exc_info=True)


def recover_stale_jobs(
    erp_id: str | None = None,
    *,
    stale_minutes: int = _STALE_JOB_MINUTES,
) -> int:
    """Mark expired PENDING/RUNNING sync jobs as FAILED and write audit entries."""
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(minutes=stale_minutes)).isoformat()
    ts_expr = _stale_timestamp_expr()
    scope_filter = " AND erp_id = ?" if erp_id is not None else ""
    params: list = [now.isoformat(), json.dumps(["Sync job timed out"]), cutoff]
    if erp_id is not None:
        params.append(erp_id)

    with _connect(immediate=True) as conn:
        expired_rows = conn.execute(
            f"""UPDATE gcal_sync_jobs SET status = 'FAILED', completed_at = ?, errors = ?
                WHERE {_ACTIVE} AND {ts_expr} < ?{scope_filter}
                RETURNING job_id, erp_id""",
            tuple(params),
        ).fetchall()

    _record_stale_audit(expired_rows)
    return len(expired_rows)


def acquire_job(erp_id: str, scope: str = "full", subject_code: str | None = None) -> str | None:
    """Expire stale jobs and reserve the single active job for this student."""
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(minutes=_STALE_JOB_MINUTES)).isoformat()
    job_id = str(uuid.uuid4())
    ts_expr = _stale_timestamp_expr()
    with _connect(immediate=True) as conn:
        expired_rows = conn.execute(
            f"""UPDATE gcal_sync_jobs SET status = 'FAILED', completed_at = ?, errors = ?
                WHERE erp_id = ? AND {_ACTIVE} AND {ts_expr} < ?
                RETURNING job_id, erp_id""",
            (now.isoformat(), json.dumps(["Sync job timed out"]), erp_id, cutoff),
        ).fetchall()
        row = conn.execute(
            """INSERT INTO gcal_sync_jobs (job_id, erp_id, scope, subject_code, triggered_at)
               VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING job_id""",
            (job_id, erp_id, scope, subject_code, now.isoformat()),
        ).fetchone()
    _record_stale_audit(expired_rows)
    return row["job_id"] if row else None


def mark_running(job_id: str) -> bool:
    with _connect() as conn:
        return conn.execute(
            """UPDATE gcal_sync_jobs SET status = 'RUNNING', started_at = ?
               WHERE job_id = ? AND status = 'PENDING'""",
            (_now_iso(), job_id),
        ).rowcount == 1


def touch_job(job_id: str) -> bool:
    """Refresh progress heartbeat for an active RUNNING job."""
    if not _supports_heartbeat_column():
        return False
    now = _now_iso()
    with _connect() as conn:
        return conn.execute(
            """UPDATE gcal_sync_jobs SET heartbeat_at = ?
               WHERE job_id = ? AND status = 'RUNNING'""",
            (now, job_id),
        ).rowcount == 1


def mark_completed(
    job_id: str,
    *,
    created: int = 0,
    updated: int = 0,
    skipped: int = 0,
    removed: int = 0,
    errors: list[str] | None = None,
) -> bool:
    with _connect() as conn:
        return conn.execute(
            f"""UPDATE gcal_sync_jobs SET status = 'COMPLETED', completed_at = ?,
                created = ?, updated = ?, skipped = ?, removed = ?, errors = ?
                WHERE job_id = ? AND {_ACTIVE}""",
            (_now_iso(), created, updated, skipped, removed, json.dumps(errors or []), job_id),
        ).rowcount == 1


def mark_failed(job_id: str, errors: list[str]) -> bool:
    with _connect() as conn:
        return conn.execute(
            f"""UPDATE gcal_sync_jobs SET status = 'FAILED', completed_at = ?, errors = ?
                WHERE job_id = ? AND {_ACTIVE}""",
            (_now_iso(), json.dumps(errors), job_id),
        ).rowcount == 1


def mark_cancelled(job_id: str) -> bool:
    with _connect() as conn:
        return conn.execute(
            f"""UPDATE gcal_sync_jobs SET status = 'CANCELLED', completed_at = ?
                WHERE job_id = ? AND {_ACTIVE}""",
            (_now_iso(), job_id),
        ).rowcount == 1


def _job_dict(row) -> dict | None:
    if row is None:
        return None
    job = dict(row)
    errors = job.get("errors")
    job["errors"] = json.loads(errors) if isinstance(errors, str) else errors or []
    for field in ("triggered_at", "started_at", "heartbeat_at", "completed_at"):
        if isinstance(job.get(field), datetime):
            job[field] = job[field].isoformat()
    return job


def _is_stale_job(job: dict | None, *, stale_minutes: int = _STALE_JOB_MINUTES) -> bool:
    if not job or job.get("status") not in ("PENDING", "RUNNING"):
        return False
    ts = job.get("heartbeat_at") or job.get("triggered_at")
    if not ts:
        return False
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt < datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
    except ValueError:
        return False


def get_job(job_id: str) -> dict | None:
    with _connect() as conn:
        job = _job_dict(conn.execute("SELECT * FROM gcal_sync_jobs WHERE job_id = ?", (job_id,)).fetchone())
    if _is_stale_job(job):
        recover_stale_jobs(erp_id=job["erp_id"])
        with _connect() as conn:
            job = _job_dict(conn.execute("SELECT * FROM gcal_sync_jobs WHERE job_id = ?", (job_id,)).fetchone())
    return job


def get_latest_job(erp_id: str) -> dict | None:
    with _connect() as conn:
        job = _job_dict(conn.execute(
            """SELECT * FROM gcal_sync_jobs WHERE erp_id = ?
               ORDER BY triggered_at DESC, job_id DESC LIMIT 1""",
            (erp_id,),
        ).fetchone())
    if _is_stale_job(job):
        recover_stale_jobs(erp_id=erp_id)
        with _connect() as conn:
            job = _job_dict(conn.execute(
                """SELECT * FROM gcal_sync_jobs WHERE erp_id = ?
                   ORDER BY triggered_at DESC, job_id DESC LIMIT 1""",
                (erp_id,),
            ).fetchone())
    return job
