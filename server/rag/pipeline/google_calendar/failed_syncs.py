"""
failed_syncs.py - What an admin sees and does with gcal_dlq.

A class lands in gcal_dlq when the retry queue has given up on it. Until now
the only way to find such a row was to query the database. The rows are listed
here without the class details or calendar ids they hold, and can be handed
back to the retry queue once the cause is fixed.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from .token_vault import _connect, uses_postgres

LIST_LIMIT = 100


def _open_rows() -> str:
    """Only the newest failure of a class, and none that a later sync has made good."""
    later = (
        "done.updated_at > f.failed_at" if uses_postgres()
        else "datetime(done.updated_at) > datetime(f.failed_at)"
    )
    return f"""FROM gcal_dlq f
        WHERE NOT EXISTS (SELECT 1 FROM gcal_dlq newer
                          WHERE newer.erp_id = f.erp_id AND newer.slot_key = f.slot_key AND newer.id > f.id)
          AND NOT EXISTS (SELECT 1 FROM gcal_synced_events done
                          WHERE done.erp_id = f.erp_id AND done.slot_key = f.slot_key AND {later})"""


def list_failed() -> dict:
    with _connect() as conn:
        total = conn.execute(f"SELECT COUNT(*) AS total {_open_rows()}").fetchone()["total"]
        rows = conn.execute(
            f"""SELECT f.id, f.erp_id, f.payload, f.attempts, f.last_error, f.failed_at {_open_rows()}
                ORDER BY f.id DESC LIMIT ?""",
            (LIST_LIMIT,),
        ).fetchall()
    failures = []
    for row in rows:
        payload = row["payload"]
        data = json.loads(payload) if isinstance(payload, str) else (payload or {})
        slot = data.get("slot", data)
        failed_at = row["failed_at"]
        if isinstance(failed_at, str):  # SQLite writes UTC without saying so
            failed_at = datetime.fromisoformat(failed_at).replace(tzinfo=timezone.utc)
        failures.append({
            "id": row["id"],
            "erp_id": row["erp_id"],
            "course": slot.get("course_code") if isinstance(slot, dict) else None,
            "removing": data.get("action") == "delete",
            "attempts": row["attempts"],
            "error": row["last_error"] or "",
            "failed_at": failed_at.isoformat(),
        })
    return {"total": total, "failures": failures}


def _take(conn, failure_id: int):
    """Removes a failure, with older ones of the same class, and returns it."""
    row = conn.execute(
        "SELECT erp_id, slot_key, payload, last_error FROM gcal_dlq WHERE id = ?", (failure_id,),
    ).fetchone()
    if row is None:
        return None
    conn.execute(
        "DELETE FROM gcal_dlq WHERE erp_id = ? AND slot_key = ? AND id <= ?",
        (row["erp_id"], row["slot_key"], failure_id),
    )
    return row


def retry_failed(failure_id: int) -> bool:
    """Hands a failure back to the retry queue, which picks it up within a minute."""
    with _connect(immediate=True) as conn:
        row = _take(conn, failure_id)
        if row is None:
            return False
        payload = row["payload"]
        # A newer failure of the same class may be waiting already. It knows better.
        conn.execute(
            """INSERT INTO gcal_retry_queue (erp_id, slot_key, payload, attempt, next_retry, last_error)
               VALUES (?, ?, ?, 0, ?, ?) ON CONFLICT (erp_id, slot_key) DO NOTHING""",
            (row["erp_id"], row["slot_key"], payload if isinstance(payload, str) else json.dumps(payload),
             datetime.now(timezone.utc).isoformat(), row["last_error"]),
        )
        return True


def dismiss_failed(failure_id: int) -> bool:
    with _connect(immediate=True) as conn:
        return _take(conn, failure_id) is not None
