"""Persistent erp_id-scoped task state and idempotent action receipts (Feature F & H).

Uses `token_vault._connect()` for seamless dual PostgreSQL + SQLite persistence:
  - In production (AUTH_DB_URL set), tables are created by migration 023_calendar_agent_tasks.sql
    and atomic claims use `pg_advisory_xact_lock` + `ON CONFLICT DO NOTHING`.
  - In local/unit-test runs (no AUTH_DB_URL), SQLite tables are initialized idempotently inside
    the configured vault SQLite file.

Security invariants:
  - Every lookup, update, confirmation, cancellation, and receipt claim requires `erp_id`
    and restricts SQL clauses with `AND erp_id = ?`. Cross-user access is impossible.
  - Confirmation is bound strictly to `(expected_revision, expected_plan_hash)`. Any edit
    to a plan increments `current_revision` and clears prior confirmation state.
"""

from __future__ import annotations

import datetime
import json
import sqlite3
import threading
from typing import Any, Optional

from ..google_calendar import token_vault
from .planning_schemas import ActionPlan, CalendarIntentType, PlanStatus, TaskRecord

_SQLITE_SCHEMA_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()


class TaskStoreError(Exception):
    pass


class TaskNotFoundError(TaskStoreError):
    pass


class TaskExpiredError(TaskStoreError):
    pass


class TaskRevisionMismatchError(TaskStoreError):
    pass


class TaskStateError(TaskStoreError):
    pass


def _now_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _parse_dt(value: Any) -> datetime.datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)
    try:
        dt = datetime.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def _parse_json_col(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return default
    return default


def _ensure_tables(conn: Any) -> None:
    if token_vault.uses_postgres():
        return
    db_key = str(token_vault.resolve_vault_db_path())
    if db_key in _INITIALIZED_DBS:
        # Still guard in case a fresh tmp_path reused an old string or sqlite dropped it.
        if isinstance(conn, sqlite3.Connection):
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gcal_agent_tasks'"
            ).fetchone()
            if exists:
                return
    with _SQLITE_SCHEMA_LOCK:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_agent_tasks (
                task_id TEXT PRIMARY KEY,
                erp_id TEXT NOT NULL,
                thread_id TEXT,
                intent TEXT NOT NULL,
                objective TEXT NOT NULL,
                status TEXT NOT NULL,
                current_revision INTEGER NOT NULL DEFAULT 1,
                plan_hash TEXT NOT NULL,
                current_plan TEXT NOT NULL,
                previous_plan TEXT,
                confirmation_status TEXT NOT NULL DEFAULT 'NOT_REQUIRED',
                confirmed_revision INTEGER,
                confirmed_plan_hash TEXT,
                confirmed_at TEXT,
                context_fingerprint TEXT,
                execution_results TEXT NOT NULL DEFAULT '[]',
                event_refs TEXT NOT NULL DEFAULT '[]',
                last_verified_at TEXT,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gcal_agent_tasks_thread "
            "ON gcal_agent_tasks(erp_id, thread_id, updated_at DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gcal_agent_tasks_status "
            "ON gcal_agent_tasks(erp_id, status, expires_at)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_agent_action_receipts (
                idempotency_key TEXT PRIMARY KEY,
                task_id TEXT NOT NULL REFERENCES gcal_agent_tasks(task_id) ON DELETE CASCADE,
                erp_id TEXT NOT NULL,
                action_id TEXT NOT NULL,
                action_type TEXT NOT NULL,
                status TEXT NOT NULL,
                calendar_id TEXT,
                google_event_id TEXT,
                etag TEXT,
                verification_status TEXT,
                result_payload TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        _INITIALIZED_DBS.add(db_key)


def _row_to_task(row: Any) -> TaskRecord:
    d = dict(row)
    cur_plan_raw = _parse_json_col(d.get("current_plan"), {})
    prev_plan_raw = _parse_json_col(d.get("previous_plan"), None)
    cur_plan = ActionPlan.model_validate(cur_plan_raw)
    prev_plan = ActionPlan.model_validate(prev_plan_raw) if prev_plan_raw else None
    exec_results = _parse_json_col(d.get("execution_results"), [])
    event_refs = _parse_json_col(d.get("event_refs"), [])

    for ts_field in ("confirmed_at", "last_verified_at", "expires_at", "created_at", "updated_at"):
        val = d.get(ts_field)
        if isinstance(val, datetime.datetime):
            d[ts_field] = val.isoformat()

    event_ids = [str(r["google_event_id"]) for r in event_refs if isinstance(r, dict) and r.get("google_event_id")]
    pending_ids = [
        a.action_id
        for a in cur_plan.planned_actions
        if a.status in (PlanStatus.PENDING, PlanStatus.READY, PlanStatus.WAITING_FOR_CONFIRMATION)
    ]

    return TaskRecord(
        task_id=str(d["task_id"]),
        erp_id=str(d["erp_id"]),
        thread_id=d.get("thread_id"),
        intent=CalendarIntentType(str(d["intent"])),
        objective=str(d["objective"]),
        status=PlanStatus(str(d["status"])),
        current_revision=int(d["current_revision"]),
        plan_hash=str(d["plan_hash"]),
        current_plan=cur_plan,
        previous_plan=prev_plan,
        execution_results=exec_results,
        confirmation_status=d["confirmation_status"],
        confirmed_revision=d.get("confirmed_revision"),
        confirmed_plan_hash=d.get("confirmed_plan_hash"),
        confirmed_at=d.get("confirmed_at"),
        context_fingerprint=str(d.get("context_fingerprint") or ""),
        relevant_event_ids=event_ids,
        event_refs=event_refs,
        pending_actions=pending_ids,
        last_verified_at=d.get("last_verified_at"),
        expires_at=str(d["expires_at"]),
        created_at=str(d["created_at"]),
        updated_at=str(d["updated_at"]),
    )


def create_task(
    plan: ActionPlan,
    *,
    thread_id: Optional[str] = None,
    ttl_hours: int = 24,
) -> TaskRecord:
    """Persist a new task scoped to `plan.erp_id`."""
    if not plan.erp_id:
        raise ValueError("ActionPlan must carry a verified erp_id.")
    now = _now_utc()
    now_iso = now.isoformat()
    expires_iso = (now + datetime.timedelta(hours=max(1, ttl_hours))).isoformat()
    conf_status = "PENDING" if plan.confirmation_required else "NOT_REQUIRED"

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        conn.execute(
            """INSERT INTO gcal_agent_tasks (
                task_id, erp_id, thread_id, intent, objective, status,
                current_revision, plan_hash, current_plan, previous_plan,
                confirmation_status, confirmed_revision, confirmed_plan_hash, confirmed_at,
                context_fingerprint, execution_results, event_refs, last_verified_at,
                expires_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                plan.task_id,
                plan.erp_id,
                thread_id,
                plan.intent.value,
                plan.objective,
                plan.status.value,
                plan.revision,
                plan.plan_hash,
                plan.model_dump_json(),
                None,
                conf_status,
                None,
                None,
                None,
                plan.context_fingerprint,
                "[]",
                "[]",
                None,
                expires_iso,
                now_iso,
                now_iso,
            ),
        )
        row = conn.execute(
            "SELECT * FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (plan.task_id, plan.erp_id),
        ).fetchone()
    return _row_to_task(row)


def get_task(task_id: str, erp_id: str, *, include_expired: bool = False) -> Optional[TaskRecord]:
    """Load a task ONLY if owned by `erp_id`."""
    if not task_id or not erp_id:
        return None
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT * FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (task_id, erp_id),
        ).fetchone()
    if not row:
        return None
    task = _row_to_task(row)
    exp_dt = _parse_dt(task.expires_at)
    if not include_expired and exp_dt is not None and exp_dt <= _now_utc():
        return None
    return task


def _find_thread_task(
    erp_id: str,
    thread_id: str,
    *,
    include_cancelled: bool = False,
) -> Optional[TaskRecord]:
    """Load the most recent non-expired task for `(erp_id, thread_id)`."""
    if not erp_id or not thread_id:
        return None
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        rows = conn.execute(
            """SELECT * FROM gcal_agent_tasks
               WHERE erp_id = ? AND thread_id = ?
               ORDER BY updated_at DESC""",
            (erp_id, thread_id),
        ).fetchall()
    now = _now_utc()
    for row in rows:
        task = _row_to_task(row)
        exp_dt = _parse_dt(task.expires_at)
        if exp_dt is not None and exp_dt <= now:
            continue
        if not include_cancelled and task.status == PlanStatus.CANCELLED:
            continue
        return task
    return None


def get_active_task_for_thread(erp_id: str, thread_id: str) -> Optional[TaskRecord]:
    """Load the most recent non-expired, non-cancelled task for `(erp_id, thread_id)`."""
    return _find_thread_task(erp_id, thread_id, include_cancelled=False)


def get_latest_task_for_thread(erp_id: str, thread_id: str) -> Optional[TaskRecord]:
    """Load the most recent non-expired task (including cancelled) for `(erp_id, thread_id)`."""
    return _find_thread_task(erp_id, thread_id, include_cancelled=True)


def update_plan_revision(task_id: str, erp_id: str, new_plan: ActionPlan) -> TaskRecord:
    """Update a task with a new plan revision, resetting prior confirmation state."""
    if new_plan.erp_id != erp_id or new_plan.task_id != task_id:
        raise TaskStateError("Updated plan identity/task mismatch.")
    now_iso = _now_iso()
    conf_status = "PENDING" if new_plan.confirmation_required else "NOT_REQUIRED"

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"cal_task:{task_id}",))
        existing = conn.execute(
            "SELECT * FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (task_id, erp_id),
        ).fetchone()
        if not existing:
            raise TaskNotFoundError("Task not found for this user.")
        prev_task = _row_to_task(existing)
        exp_dt = _parse_dt(prev_task.expires_at)
        if exp_dt is not None and exp_dt <= _now_utc():
            raise TaskExpiredError("Task has expired.")

        if prev_task.status in {PlanStatus.RUNNING, PlanStatus.COMPLETED, PlanStatus.CANCELLED}:
            raise TaskStateError("This calendar task can no longer be revised.")
        if new_plan.revision != prev_task.current_revision + 1:
            raise TaskRevisionMismatchError("Review the latest revision before updating this plan.")
        cur = conn.execute(
            """UPDATE gcal_agent_tasks
               SET intent = ?, objective = ?, status = ?, current_revision = ?, plan_hash = ?,
                   previous_plan = current_plan, current_plan = ?,
                   confirmation_status = ?, confirmed_revision = NULL,
                   confirmed_plan_hash = NULL, confirmed_at = NULL,
                   context_fingerprint = ?, updated_at = ?
               WHERE task_id = ? AND erp_id = ? AND current_revision = ? AND plan_hash = ?""",
            (
                new_plan.intent.value,
                new_plan.objective,
                new_plan.status.value,
                new_plan.revision,
                new_plan.plan_hash,
                new_plan.model_dump_json(),
                conf_status,
                new_plan.context_fingerprint,
                now_iso,
                task_id,
                erp_id,
                prev_task.current_revision,
                prev_task.plan_hash,
            ),
        )
        if cur.rowcount != 1:
            raise TaskRevisionMismatchError("The task changed before the revision could be saved.")
        updated = conn.execute(
            "SELECT * FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (task_id, erp_id),
        ).fetchone()
    return _row_to_task(updated)


def confirm_task_revision(
    task_id: str,
    erp_id: str,
    *,
    expected_revision: int,
    expected_plan_hash: str,
    expected_thread: Optional[str] = None,
) -> TaskRecord:
    """Bind approval strictly to `(expected_revision, expected_plan_hash)`."""
    now = _now_utc()
    now_iso = now.isoformat()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"cal_task:{task_id}",))
        row = conn.execute(
            "SELECT * FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (task_id, erp_id),
        ).fetchone()
        if not row:
            raise TaskNotFoundError("Task not found for this user.")
        task = _row_to_task(row)
        if expected_thread is not None and task.thread_id != expected_thread:
            raise TaskNotFoundError("Task belongs to another thread.")
        exp_dt = _parse_dt(task.expires_at)
        if exp_dt is not None and exp_dt <= now:
            raise TaskExpiredError("This plan has expired. Please create a fresh plan.")
        if expected_thread is not None and (task.status not in {PlanStatus.PENDING, PlanStatus.READY, PlanStatus.WAITING_FOR_CONFIRMATION}
                or task.confirmation_status != "PENDING"):
            raise TaskStateError("This task is no longer awaiting confirmation.")
        if task.status in (PlanStatus.CANCELLED, PlanStatus.COMPLETED, PlanStatus.RUNNING):
            raise TaskStateError(f"Task cannot be confirmed in status {task.status.value}.")
        if task.current_revision != expected_revision or task.plan_hash != expected_plan_hash:
            raise TaskRevisionMismatchError(
                "The plan changed after this prompt was shown; please review the latest revision before confirming."
            )
        if task.confirmation_status == "CONFIRMED":
            raise TaskStateError("This plan revision has already been confirmed.")

        conn.execute(
            """UPDATE gcal_agent_tasks
               SET confirmation_status = 'CONFIRMED',
                   confirmed_revision = ?,
                   confirmed_plan_hash = ?,
                   confirmed_at = ?,
                   status = ?,
                   updated_at = ?
               WHERE task_id = ? AND erp_id = ? AND current_revision = ? AND plan_hash = ?""",
            (
                expected_revision,
                expected_plan_hash,
                now_iso,
                PlanStatus.READY.value,
                now_iso,
                task_id,
                erp_id,
                expected_revision,
                expected_plan_hash,
            ),
        )
        updated = conn.execute(
            "SELECT * FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (task_id, erp_id),
        ).fetchone()
    return _row_to_task(updated)


def cancel_task(
    task_id: str, erp_id: str, *, expected_revision: Optional[int] = None,
    expected_plan_hash: Optional[str] = None,
) -> TaskRecord:
    """Cancel a task owned by `erp_id`."""
    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"cal_task:{task_id}",))
        row = conn.execute(
            "SELECT * FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (task_id, erp_id),
        ).fetchone()
        if not row:
            raise TaskNotFoundError("Task not found for this user.")
        task = _row_to_task(row)
        if task.status in {PlanStatus.RUNNING, PlanStatus.COMPLETED}:
            raise TaskStateError("This calendar task is already executing or completed.")
        if (expected_revision is not None and task.current_revision != expected_revision
                or expected_plan_hash is not None and task.plan_hash != expected_plan_hash):
            raise TaskRevisionMismatchError("The task changed before it could be cancelled.")
        updated_plan = task.current_plan.model_copy(update={"status": PlanStatus.CANCELLED})
        conn.execute(
            """UPDATE gcal_agent_tasks
               SET status = ?, confirmation_status = 'CANCELLED',
                   current_plan = ?, updated_at = ?
               WHERE task_id = ? AND erp_id = ?""",
            (PlanStatus.CANCELLED.value, updated_plan.model_dump_json(), now_iso, task_id, erp_id),
        )
        out = conn.execute(
            "SELECT * FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (task_id, erp_id),
        ).fetchone()
    return _row_to_task(out)


def claim_is_stale(task: TaskRecord) -> bool:
    claimed = _parse_dt(task.updated_at)
    return bool(task.status == PlanStatus.RUNNING and claimed and
                claimed < datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=15))


def claim_task_execution(
    task_id: str,
    erp_id: str,
    *,
    expected_revision: Optional[int] = None,
    expected_plan_hash: Optional[str] = None,
    require_confirmed: bool = True,
    allow_retry: bool = False,
    expected_thread: Optional[str] = None,
) -> TaskRecord:
    """Atomically claim a persisted task for execution (`-> RUNNING`).

    Prevents concurrent workers/double-clicks from executing the same task
    simultaneously and verifies confirmation, revision, and hash bindings inside
    the transaction lock.
    """
    uid = str(erp_id or "").strip()
    if not uid:
        raise TaskNotFoundError("Verified erp_id is required to claim task execution.")
    now_iso = _now_iso()
    allowed_statuses = (
        (PlanStatus.READY.value, PlanStatus.PARTIAL.value, PlanStatus.FAILED.value)
        if allow_retry
        else (PlanStatus.READY.value,)
    )
    placeholders = ", ".join(["?"] * len(allowed_statuses))

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"cal_task:{task_id}",))
        row = conn.execute(
            "SELECT * FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (task_id, uid),
        ).fetchone()
        if not row:
            raise TaskNotFoundError("Task not found for this user.")
        task = _row_to_task(row)
        if expected_thread is not None and task.thread_id != expected_thread:
            raise TaskNotFoundError("Task belongs to another thread.")
        exp_dt = _parse_dt(task.expires_at)
        if exp_dt is not None and exp_dt <= datetime.datetime.now(datetime.timezone.utc):
            raise TaskExpiredError("This task has expired and cannot be executed.")
        if expected_revision is not None and task.current_revision != expected_revision:
            raise TaskRevisionMismatchError("Plan revision does not match expected revision.")
        if expected_plan_hash is not None and task.plan_hash != expected_plan_hash:
            raise TaskRevisionMismatchError("Plan hash does not match expected confirmation hash.")
        if task.status == PlanStatus.RUNNING:
            if not allow_retry or not claim_is_stale(task):
                raise TaskStateError("Task execution is already running concurrently.")
            # The task lock serializes claimants. Leave all external action
            # receipts intact, including uncertain writes interrupted by a crash.
            allowed_statuses = (PlanStatus.RUNNING.value,)
            placeholders = "?"
        if task.status.value not in allowed_statuses:
            raise TaskStateError(f"Task cannot be executed in status {task.status.value}.")
        if require_confirmed and (
            task.confirmation_status != "CONFIRMED" or task.confirmed_revision != task.current_revision
            or task.confirmed_plan_hash != task.plan_hash
        ):
            raise TaskStateError("Task must be confirmed before executing external changes.")

        sql = (
            f"UPDATE gcal_agent_tasks SET status = ?, updated_at = ? "
            f"WHERE task_id = ? AND erp_id = ? AND status IN ({placeholders}) "
            f"AND current_revision = ? AND plan_hash = ?"
        )
        params: list[Any] = [
            PlanStatus.RUNNING.value,
            now_iso,
            task_id,
            uid,
            *allowed_statuses,
            task.current_revision,
            task.plan_hash,
        ]
        if require_confirmed:
            sql += " AND confirmation_status = 'CONFIRMED'"
        cur = conn.execute(sql, tuple(params))
        if cur.rowcount != 1:
            raise TaskStateError("Task execution could not be claimed safely; please refresh and retry.")
        out = conn.execute(
            "SELECT * FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (task_id, uid),
        ).fetchone()
    return _row_to_task(out)


def save_execution_state(
    task_id: str,
    erp_id: str,
    *,
    status: PlanStatus,
    current_plan: ActionPlan,
    execution_results: list[dict[str, Any]],
    event_refs: list[dict[str, Any]],
    last_verified_at: Optional[str] = None,
) -> TaskRecord:
    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT 1 FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (task_id, erp_id),
        ).fetchone()
        if not row:
            raise TaskNotFoundError("Task not found for this user.")
        conn.execute(
            """UPDATE gcal_agent_tasks
               SET status = ?, current_plan = ?, execution_results = ?,
                   event_refs = ?, last_verified_at = ?, updated_at = ?
               WHERE task_id = ? AND erp_id = ?""",
            (
                status.value,
                current_plan.model_dump_json(),
                json.dumps(execution_results, default=str),
                json.dumps(event_refs, default=str),
                last_verified_at,
                now_iso,
                task_id,
                erp_id,
            ),
        )
        updated = conn.execute(
            "SELECT * FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (task_id, erp_id),
        ).fetchone()
    return _row_to_task(updated)


def claim_action_receipt(
    idempotency_key: str,
    *,
    task_id: str,
    erp_id: str,
    action_id: str,
    action_type: str,
) -> tuple[bool, Optional[dict[str, Any]]]:
    """Atomically claim an idempotent execution slot for `(task_id, revision, action_id)`.

    Returns `(True, None)` if claimed by this caller, or `(False, existing_receipt)`
    if a receipt already exists (preventing duplicate event creation on retries/replays).
    """
    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 1))", (idempotency_key,))
        task_row = conn.execute(
            "SELECT 1 FROM gcal_agent_tasks WHERE task_id = ? AND erp_id = ?",
            (task_id, erp_id),
        ).fetchone()
        if not task_row:
            raise TaskNotFoundError("Task not found for this user.")
        cur = conn.execute(
            """INSERT INTO gcal_agent_action_receipts (
                idempotency_key, task_id, erp_id, action_id, action_type,
                status, result_payload, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'RUNNING', '{}', ?, ?)
            ON CONFLICT (idempotency_key) DO NOTHING""",
            (idempotency_key, task_id, erp_id, action_id, action_type, now_iso, now_iso),
        )
        if cur.rowcount == 1:
            return True, None
        existing = conn.execute(
            "SELECT * FROM gcal_agent_action_receipts WHERE idempotency_key = ? AND erp_id = ?",
            (idempotency_key, erp_id),
        ).fetchone()
        if not existing:
            raise TaskStateError("Idempotency receipt belongs to another user or could not be read.")
        rec = dict(existing)
        rec["result_payload"] = _parse_json_col(rec.get("result_payload"), {})
        return False, rec


def finalize_action_receipt(
    idempotency_key: str,
    *,
    erp_id: str,
    status: str,
    calendar_id: Optional[str] = None,
    google_event_id: Optional[str] = None,
    etag: Optional[str] = None,
    verification_status: Optional[str] = None,
    result_payload: Optional[dict[str, Any]] = None,
) -> None:
    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        conn.execute(
            """UPDATE gcal_agent_action_receipts
               SET status = ?, calendar_id = ?, google_event_id = ?, etag = ?,
                   verification_status = ?, result_payload = ?, updated_at = ?
               WHERE idempotency_key = ? AND erp_id = ?""",
            (
                status,
                calendar_id,
                google_event_id,
                etag,
                verification_status,
                json.dumps(result_payload or {}, default=str),
                now_iso,
                idempotency_key,
                erp_id,
            ),
        )


def cleanup_expired_tasks(erp_id: Optional[str] = None) -> int:
    """Mark expired pending tasks as CANCELLED/EXPIRED."""
    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if erp_id:
            cur = conn.execute(
                """UPDATE gcal_agent_tasks
                   SET status = 'CANCELLED', confirmation_status = 'EXPIRED', updated_at = ?
                   WHERE erp_id = ? AND expires_at <= ? AND status NOT IN ('COMPLETED', 'CANCELLED')""",
                (now_iso, erp_id, now_iso),
            )
        else:
            cur = conn.execute(
                """UPDATE gcal_agent_tasks
                   SET status = 'CANCELLED', confirmation_status = 'EXPIRED', updated_at = ?
                   WHERE expires_at <= ? AND status NOT IN ('COMPLETED', 'CANCELLED')""",
                (now_iso, now_iso),
            )
        return cur.rowcount
