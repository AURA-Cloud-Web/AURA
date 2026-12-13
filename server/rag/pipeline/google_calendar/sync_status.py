"""Durable lifecycle for timetable-to-Google-Calendar sync jobs."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from .token_vault import _connect

_STALE_JOB_MINUTES = 10
_ACTIVE = "status IN ('PENDING', 'RUNNING')"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def acquire_job(erp_id: str, scope: str = "full", subject_code: str | None = None) -> str | None:
    """Expire stale jobs and reserve the single active job for this student."""
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(minutes=_STALE_JOB_MINUTES)).isoformat()
    job_id = str(uuid.uuid4())
    with _connect(immediate=True) as conn:
        conn.execute(
            f"""UPDATE gcal_sync_jobs SET status = 'FAILED', completed_at = ?, errors = ?
                WHERE erp_id = ? AND {_ACTIVE} AND triggered_at < ?""",
            (now.isoformat(), json.dumps(["Sync job timed out"]), erp_id, cutoff),
        )
        row = conn.execute(
            """INSERT INTO gcal_sync_jobs (job_id, erp_id, scope, subject_code, triggered_at)
               VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING job_id""",
            (job_id, erp_id, scope, subject_code, now.isoformat()),
        ).fetchone()
    return row["job_id"] if row else None


def mark_running(job_id: str) -> bool:
    with _connect() as conn:
        return conn.execute(
            """UPDATE gcal_sync_jobs SET status = 'RUNNING', started_at = ?
               WHERE job_id = ? AND status = 'PENDING'""",
            (_now_iso(), job_id),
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
    for field in ("triggered_at", "started_at", "completed_at"):
        if isinstance(job.get(field), datetime):
            job[field] = job[field].isoformat()
    return job


def get_job(job_id: str) -> dict | None:
    with _connect() as conn:
        return _job_dict(conn.execute("SELECT * FROM gcal_sync_jobs WHERE job_id = ?", (job_id,)).fetchone())


def get_latest_job(erp_id: str) -> dict | None:
    with _connect() as conn:
        return _job_dict(conn.execute(
            """SELECT * FROM gcal_sync_jobs WHERE erp_id = ?
               ORDER BY triggered_at DESC, job_id DESC LIMIT 1""",
            (erp_id,),
        ).fetchone())
