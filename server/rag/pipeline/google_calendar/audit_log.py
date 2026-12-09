"""
audit_log.py — Append-only sync history log.

Every calendar-related action (sync, unsync, connect, disconnect, preview,
revoke) appends a row here. This table is NEVER deleted from — even after
a student disconnects, their history remains for support and debugging.

Fields:
  erp_id  — the student/faculty who performed the action
  action  — one of: connect | disconnect | sync | unsync | preview | revoke
  status  — success | failed | skipped | partial
  detail  — JSON payload (job_id, event counts, error messages, etc.)
  ts      — UTC ISO timestamp

Usage:
    from pipeline.google_calendar.audit_log import log_action
    log_action(erp_id, "sync", "success", {"job_id": "...", "created": 5})
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any
from .token_vault import _connect

logger = logging.getLogger("aura.gcal.audit")

def log_action(
    erp_id: str,
    action: str,
    status: str,
    detail: dict[str, Any] | None = None,
) -> None:
    """
    Append a log entry. Never raises — audit failures must not block the
    user-facing operation (connection, sync, etc.).
    """
    try:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO gcal_audit_log (erp_id, action, status, detail, ts) VALUES (?,?,?,?,?)",
                (
                    erp_id,
                    action,
                    status,
                    json.dumps(detail) if detail else None,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
    except Exception as exc:
        # Log to application logger but swallow — audit log failure must
        # never cause the primary operation to fail or return an error.
        logger.error("[audit] Failed to write audit entry for %s/%s: %s", erp_id, action, exc)


def get_history(erp_id: str, limit: int = 50) -> list[dict]:
    """
    Return the most recent audit entries for a student (newest first).
    Used by GET /calendar/audit endpoint.
    """
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT id, erp_id, action, status, detail, ts
            FROM gcal_audit_log
            WHERE erp_id = ?
            ORDER BY ts DESC
            LIMIT ?
            """,
            (erp_id, limit),
        ).fetchall()
    result = []
    for row in rows:
        d = dict(row)
        if isinstance(d.get("detail"), str):
            try:
                d["detail"] = json.loads(d["detail"])
            except (ValueError, TypeError):
                pass
        if isinstance(d.get("ts"), datetime):
            d["ts"] = d["ts"].isoformat()
        result.append(d)
    return result
