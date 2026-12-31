"""Persistent erp_id-scoped scheduling goals, revisions, monitoring jobs, and notifications.

Uses `token_vault._connect()` for seamless dual PostgreSQL + SQLite persistence:
  - In production (AUTH_DB_URL set), tables are created by migration 024_calendar_phase3_goals.sql
    and atomic operations use `pg_advisory_xact_lock`, `ON CONFLICT DO NOTHING`, and
    `FOR UPDATE SKIP LOCKED`.
  - In local/unit-test runs (no AUTH_DB_URL), SQLite tables are initialized idempotently inside
    the configured vault SQLite file.

Security invariants:
  - Every user-facing goal, revision, monitoring job, and notification query/mutation scopes by
    `AND erp_id = ?`. Cross-user access is rejected with GoalNotFoundError / GoalStateError.
  - Revision approvals and rejections are bound strictly to `expected_revision == current_revision`.
  - Database connections are kept short and never held across external network calls.
"""

from __future__ import annotations

import datetime
import json
import sqlite3
import threading
import uuid
from typing import Any, Literal, Optional

from ..google_calendar import token_vault
from . import task_store
from .goal_schemas import (
    AutomationLevel,
    CreateGoalRequest,
    GoalNotificationRecord,
    GoalRevisionRecord,
    GoalStatus,
    MonitorJobRecord,
    SchedulingGoal,
    UpdateGoalRequest,
    stored_constraints,
)

MAX_ACTIVE_GOALS_PER_USER = 5

_SQLITE_SCHEMA_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()

_TERMINAL_GOAL_STATUSES: frozenset[GoalStatus] = frozenset({
    GoalStatus.COMPLETED,
    GoalStatus.EXPIRED,
    GoalStatus.CANCELLED,
})

_ALLOWED_STATUS_TRANSITIONS: dict[GoalStatus, frozenset[GoalStatus]] = {
    GoalStatus.ACTIVE: frozenset({
        GoalStatus.PAUSED,
        GoalStatus.COMPLETED,
        GoalStatus.EXPIRED,
        GoalStatus.CANCELLED,
        GoalStatus.BLOCKED,
    }),
    GoalStatus.PAUSED: frozenset({
        GoalStatus.ACTIVE,
        GoalStatus.EXPIRED,
        GoalStatus.CANCELLED,
    }),
    GoalStatus.BLOCKED: frozenset({
        GoalStatus.ACTIVE,
        GoalStatus.PAUSED,
        GoalStatus.EXPIRED,
        GoalStatus.CANCELLED,
    }),
    GoalStatus.COMPLETED: frozenset(),
    GoalStatus.EXPIRED: frozenset(),
    GoalStatus.CANCELLED: frozenset(),
}


class GoalStoreError(Exception):
    pass


class GoalNotFoundError(GoalStoreError):
    pass


class GoalLimitExceededError(GoalStoreError):
    pass


class GoalStateError(GoalStoreError):
    pass


class GoalRevisionMismatchError(GoalStoreError):
    pass


class GoalExpiredError(GoalStoreError):
    pass


def _now_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _require_erp_id(erp_id: str) -> str:
    cleaned = str(erp_id or "").strip()
    if not cleaned:
        raise ValueError("erp_id must not be empty.")
    return cleaned


def _parse_dt(value: Any) -> Optional[datetime.datetime]:
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)
    try:
        dt = datetime.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def _to_iso_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    return str(value)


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
    task_store._ensure_tables(conn)
    db_key = str(token_vault.resolve_vault_db_path())
    if db_key in _INITIALIZED_DBS and isinstance(conn, sqlite3.Connection):
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gcal_scheduling_goals'"
        ).fetchone()
        if exists:
            return
    with _SQLITE_SCHEMA_LOCK:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_scheduling_goals (
                goal_id TEXT PRIMARY KEY,
                erp_id TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT,
                goal_type TEXT NOT NULL DEFAULT 'study',
                subject TEXT,
                start_date TEXT,
                deadline_at TEXT,
                target_minutes INTEGER NOT NULL,
                target_sessions INTEGER,
                completed_minutes INTEGER NOT NULL DEFAULT 0,
                scheduled_minutes INTEGER NOT NULL DEFAULT 0,
                priority INTEGER NOT NULL DEFAULT 3,
                constraints_json TEXT NOT NULL DEFAULT '{}',
                automation_level INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                active_task_id TEXT REFERENCES gcal_agent_tasks(task_id) ON DELETE SET NULL,
                current_revision INTEGER NOT NULL DEFAULT 1,
                context_fingerprint TEXT,
                event_refs TEXT NOT NULL DEFAULT '[]',
                decision_metadata TEXT NOT NULL DEFAULT '{}',
                last_evaluated_at TEXT,
                next_evaluation_at TEXT,
                last_replan_at TEXT,
                cooldown_until TEXT,
                replan_count INTEGER NOT NULL DEFAULT 0,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gcal_scheduling_goals_erp_status "
            "ON gcal_scheduling_goals(erp_id, status)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gcal_scheduling_goals_next_eval "
            "ON gcal_scheduling_goals(next_evaluation_at) WHERE status = 'ACTIVE'"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_goal_revisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                goal_id TEXT NOT NULL REFERENCES gcal_scheduling_goals(goal_id) ON DELETE CASCADE,
                erp_id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                trigger_type TEXT NOT NULL,
                status TEXT NOT NULL,
                reason_summary TEXT,
                decision_metadata TEXT NOT NULL DEFAULT '{}',
                plan_snapshot TEXT NOT NULL DEFAULT '{}',
                approval_status TEXT NOT NULL DEFAULT 'NOT_REQUIRED',
                approved_at TEXT,
                created_at TEXT NOT NULL,
                UNIQUE (goal_id, revision)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gcal_goal_revisions_erp_goal "
            "ON gcal_goal_revisions(erp_id, goal_id, revision DESC)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_monitoring_jobs (
                job_id TEXT PRIMARY KEY,
                goal_id TEXT NOT NULL REFERENCES gcal_scheduling_goals(goal_id) ON DELETE CASCADE,
                erp_id TEXT NOT NULL,
                trigger_type TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING',
                idempotency_key TEXT NOT NULL UNIQUE,
                attempt INTEGER NOT NULL DEFAULT 0,
                next_run_at TEXT NOT NULL,
                locked_until TEXT,
                heartbeat_at TEXT,
                last_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gcal_monitoring_jobs_due "
            "ON gcal_monitoring_jobs(status, next_run_at, locked_until)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_goal_notifications (
                notification_id TEXT PRIMARY KEY,
                erp_id TEXT NOT NULL,
                goal_id TEXT REFERENCES gcal_scheduling_goals(goal_id) ON DELETE CASCADE,
                kind TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'info',
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                payload TEXT NOT NULL DEFAULT '{}',
                idempotency_key TEXT NOT NULL UNIQUE,
                read_at TEXT,
                pushed_at TEXT,
                created_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gcal_goal_notifications_erp_created "
            "ON gcal_goal_notifications(erp_id, created_at DESC)"
        )
        _INITIALIZED_DBS.add(db_key)


def _row_to_goal(row: Any) -> SchedulingGoal:
    d = dict(row)
    return SchedulingGoal(
        goal_id=str(d["goal_id"]),
        erp_id=str(d["erp_id"]),
        title=str(d["title"]),
        description=d.get("description"),
        goal_type=str(d.get("goal_type") or "study"),
        subject=d.get("subject"),
        start_date=_to_iso_str(d.get("start_date")),
        deadline_at=_to_iso_str(d.get("deadline_at")),
        target_minutes=int(d["target_minutes"]),
        target_sessions=int(d["target_sessions"]) if d.get("target_sessions") is not None else None,
        completed_minutes=int(d.get("completed_minutes") or 0),
        scheduled_minutes=int(d.get("scheduled_minutes") or 0),
        priority=int(d.get("priority") or 3),
        constraints=stored_constraints(_parse_json_col(d.get("constraints_json"), {})),
        automation_level=AutomationLevel(int(d.get("automation_level") or 0)),
        status=GoalStatus(str(d["status"])),
        active_task_id=d.get("active_task_id"),
        current_revision=int(d.get("current_revision") or 1),
        context_fingerprint=d.get("context_fingerprint"),
        event_refs=_parse_json_col(d.get("event_refs"), []),
        decision_metadata=_parse_json_col(d.get("decision_metadata"), {}),
        last_evaluated_at=_to_iso_str(d.get("last_evaluated_at")),
        next_evaluation_at=_to_iso_str(d.get("next_evaluation_at")),
        last_replan_at=_to_iso_str(d.get("last_replan_at")),
        cooldown_until=_to_iso_str(d.get("cooldown_until")),
        replan_count=int(d.get("replan_count") or 0),
        expires_at=str(_to_iso_str(d["expires_at"])),
        created_at=str(_to_iso_str(d["created_at"])),
        updated_at=str(_to_iso_str(d["updated_at"])),
    )


def _row_to_revision(row: Any) -> GoalRevisionRecord:
    d = dict(row)
    return GoalRevisionRecord(
        id=int(d["id"]) if d.get("id") is not None else None,
        goal_id=str(d["goal_id"]),
        erp_id=str(d["erp_id"]),
        revision=int(d["revision"]),
        trigger_type=str(d["trigger_type"]),
        status=str(d["status"]),
        reason_summary=d.get("reason_summary"),
        decision_metadata=_parse_json_col(d.get("decision_metadata"), {}),
        plan_snapshot=_parse_json_col(d.get("plan_snapshot"), {}),
        approval_status=d.get("approval_status") or "NOT_REQUIRED",
        approved_at=_to_iso_str(d.get("approved_at")),
        created_at=str(_to_iso_str(d["created_at"])),
    )


def _row_to_job(row: Any) -> MonitorJobRecord:
    d = dict(row)
    return MonitorJobRecord(
        job_id=str(d["job_id"]),
        goal_id=str(d["goal_id"]),
        erp_id=str(d["erp_id"]),
        trigger_type=str(d["trigger_type"]),
        status=d["status"],
        idempotency_key=str(d["idempotency_key"]),
        attempt=int(d.get("attempt") or 0),
        next_run_at=str(_to_iso_str(d["next_run_at"])),
        locked_until=_to_iso_str(d.get("locked_until")),
        heartbeat_at=_to_iso_str(d.get("heartbeat_at")),
        last_error=d.get("last_error"),
        created_at=str(_to_iso_str(d["created_at"])),
        updated_at=str(_to_iso_str(d["updated_at"])),
    )


def _row_to_notification(row: Any) -> GoalNotificationRecord:
    d = dict(row)
    return GoalNotificationRecord(
        notification_id=str(d["notification_id"]),
        erp_id=str(d["erp_id"]),
        goal_id=d.get("goal_id"),
        kind=str(d["kind"]),
        severity=d.get("severity") or "info",
        title=str(d["title"]),
        body=str(d["body"]),
        payload=_parse_json_col(d.get("payload"), {}),
        idempotency_key=str(d["idempotency_key"]),
        read_at=_to_iso_str(d.get("read_at")),
        pushed_at=_to_iso_str(d.get("pushed_at")),
        created_at=str(_to_iso_str(d["created_at"])),
    )


def _finished_minutes(event_refs: Any, now_iso: str) -> int:
    """Minutes of the planned sessions that are over."""
    now = _parse_dt(now_iso)
    total = 0
    for ref in _parse_json_col(event_refs, []):
        if not isinstance(ref, dict):
            continue
        start, end = _parse_dt(ref.get("start_iso")), _parse_dt(ref.get("end_iso"))
        if start and end and now and start < end <= now:
            total += int((end - start).total_seconds() // 60)
    return total


def _count_last_sessions(conn: Any, rows: list[Any], now_iso: str) -> None:
    """Credit the sessions that ended since the goal was last looked at, and complete a
    goal that reached its target with them, before the rest of the overdue goals expire."""
    for row in rows:
        goal = dict(row)
        finished = _finished_minutes(goal.get("event_refs"), now_iso)
        if finished <= int(goal.get("completed_minutes") or 0):
            continue
        reached = goal.get("status") == "ACTIVE" and finished >= int(goal["target_minutes"])
        conn.execute(
            """UPDATE gcal_scheduling_goals SET completed_minutes = ?, status = ?, updated_at = ?
               WHERE goal_id = ?""",
            (finished, "COMPLETED" if reached else goal["status"], now_iso, goal["goal_id"]),
        )


_OVERDUE_COLUMNS = "goal_id, status, target_minutes, completed_minutes, event_refs"


def _expire_overdue_in_conn(conn: Any, *, erp_id: Optional[str], now_iso: str) -> int:
    if erp_id is not None:
        due_rows = conn.execute(
            f"""SELECT {_OVERDUE_COLUMNS} FROM gcal_scheduling_goals
               WHERE erp_id = ? AND status IN ('ACTIVE', 'PAUSED', 'BLOCKED') AND expires_at <= ?""",
            (erp_id, now_iso),
        ).fetchall()
    else:
        due_rows = conn.execute(
            f"""SELECT {_OVERDUE_COLUMNS} FROM gcal_scheduling_goals
               WHERE status IN ('ACTIVE', 'PAUSED', 'BLOCKED') AND expires_at <= ?""",
            (now_iso,),
        ).fetchall()

    if not due_rows:
        return 0

    _count_last_sessions(conn, due_rows, now_iso)
    # Recheck the deadline after crediting final sessions and concurrent edits.
    candidates = [row["goal_id"] for row in due_rows]
    ids = ", ".join(["?"] * len(candidates))
    expired = conn.execute(
        f"""UPDATE gcal_scheduling_goals
            SET status = 'EXPIRED', updated_at = ?
            WHERE status IN ('ACTIVE', 'PAUSED', 'BLOCKED') AND expires_at <= ?
              AND goal_id IN ({ids})
            RETURNING goal_id, erp_id, title""",
        (now_iso, now_iso, *candidates),
    ).fetchall()
    if not expired:
        return 0
    goal_ids = [str(row["goal_id"]) for row in expired]
    placeholders = ", ".join(["?"] * len(goal_ids))
    for row in expired:
        goal_id = row["goal_id"]
        conn.execute(
            """INSERT INTO gcal_goal_notifications (
                notification_id, erp_id, goal_id, kind, severity, title, body,
                payload, idempotency_key, created_at
            ) VALUES (?, ?, ?, 'goal_expired', 'warning', ?, ?, ?, ?, ?)
            ON CONFLICT (idempotency_key) DO NOTHING""",
            (f"notif_{uuid.uuid4().hex[:16]}", row["erp_id"], goal_id,
             f"Goal expired: {row['title']}", "The deadline passed before this goal was complete.",
             json.dumps({"url": "/dashboard?tab=goals", "goal_id": goal_id}),
             f"notif:expired:{goal_id}", now_iso),
        )
    conn.execute(
        f"""UPDATE gcal_goal_revisions
            SET approval_status = 'EXPIRED'
            WHERE goal_id IN ({placeholders}) AND approval_status = 'PENDING'""",
        tuple(goal_ids),
    )
    return len(goal_ids)


def _expires_at(req: CreateGoalRequest, now: datetime.datetime, default_ttl_days: int = 30) -> str:
    return (
        req.expires_at
        or req.deadline_at
        or (now + datetime.timedelta(days=max(1, default_ttl_days))).isoformat()
    )


def draft_goal(erp_id: str, req: CreateGoalRequest) -> SchedulingGoal:
    """The goal as `create_goal` would save it, for planning before anything is stored."""
    now = _now_utc()
    return SchedulingGoal(
        goal_id=f"goal_{uuid.uuid4().hex[:16]}",
        erp_id=_require_erp_id(erp_id),
        expires_at=_expires_at(req, now),
        created_at=now.isoformat(),
        updated_at=now.isoformat(),
        automation_level=AutomationLevel(int(req.automation_level)),
        **req.model_dump(exclude={"expires_at", "automation_level"}, warnings=False),
    )


def create_goal(
    erp_id: str,
    request: CreateGoalRequest | dict[str, Any],
    *,
    goal_id: Optional[str] = None,
    default_ttl_days: int = 30,
) -> SchedulingGoal:
    """Create a new scheduling goal for `erp_id`, enforcing MAX_ACTIVE_GOALS_PER_USER."""
    uid = _require_erp_id(erp_id)
    req = request if isinstance(request, CreateGoalRequest) else CreateGoalRequest.model_validate(request)
    gid = (goal_id or f"goal_{uuid.uuid4().hex[:16]}").strip()
    now = _now_utc()
    now_iso = now.isoformat()
    expires_at = _expires_at(req, now, default_ttl_days)

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"goal_user:{uid}",))

        _expire_overdue_in_conn(conn, erp_id=uid, now_iso=now_iso)
        count_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM gcal_scheduling_goals WHERE erp_id = ? AND status = 'ACTIVE'",
            (uid,),
        ).fetchone()
        active_count = int(count_row["cnt"]) if count_row else 0
        if active_count >= MAX_ACTIVE_GOALS_PER_USER:
            raise GoalLimitExceededError(
                f"Maximum active goals limit ({MAX_ACTIVE_GOALS_PER_USER}) reached."
            )

        conn.execute(
            """INSERT INTO gcal_scheduling_goals (
                goal_id, erp_id, title, description, goal_type, subject,
                start_date, deadline_at, target_minutes, target_sessions,
                completed_minutes, scheduled_minutes, priority, constraints_json,
                automation_level, status, active_task_id, current_revision,
                context_fingerprint, event_refs, decision_metadata,
                last_evaluated_at, next_evaluation_at, last_replan_at,
                cooldown_until, replan_count, expires_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, 'ACTIVE', NULL, 1, NULL, '[]', '{}', NULL, ?, NULL, NULL, 0, ?, ?, ?)""",
            (
                gid,
                uid,
                req.title,
                req.description,
                req.goal_type,
                req.subject,
                req.start_date,
                req.deadline_at,
                req.target_minutes,
                req.target_sessions,
                req.priority,
                json.dumps(req.constraints, default=str),
                int(req.automation_level),
                now_iso,
                expires_at,
                now_iso,
                now_iso,
            ),
        )
        row = conn.execute(
            "SELECT * FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?",
            (gid, uid),
        ).fetchone()
    return _row_to_goal(row)


def get_goal(goal_id: str, erp_id: str) -> Optional[SchedulingGoal]:
    """Fetch a single goal owned by `erp_id`."""
    uid = _require_erp_id(erp_id)
    if not goal_id:
        return None
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT * FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?",
            (goal_id, uid),
        ).fetchone()
    return _row_to_goal(row) if row else None


def list_goals(
    erp_id: str,
    *,
    status: Optional[GoalStatus | str] = None,
    limit: int = 50,
) -> list[SchedulingGoal]:
    """List goals owned by `erp_id`, optionally filtered by status."""
    uid = _require_erp_id(erp_id)
    safe_limit = max(1, min(int(limit), 200))
    status_val = GoalStatus(status).value if status is not None else None

    with token_vault._connect() as conn:
        _ensure_tables(conn)
        if status_val is not None:
            rows = conn.execute(
                """SELECT * FROM gcal_scheduling_goals
                   WHERE erp_id = ? AND status = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (uid, status_val, safe_limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM gcal_scheduling_goals
                   WHERE erp_id = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (uid, safe_limit),
            ).fetchall()
    return [_row_to_goal(r) for r in rows]


def update_goal(
    goal_id: str,
    erp_id: str,
    patch: UpdateGoalRequest | dict[str, Any],
) -> SchedulingGoal:
    """Update editable fields on a non-terminal goal owned by `erp_id`."""
    uid = _require_erp_id(erp_id)
    upd = patch if isinstance(patch, UpdateGoalRequest) else UpdateGoalRequest.model_validate(patch)
    data = upd.model_dump(exclude_none=True, mode="json")
    if "deadline_at" in upd.model_fields_set and upd.deadline_at is None:
        data["deadline_at"] = None
    now_iso = _now_iso()

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT * FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?",
            (goal_id, uid),
        ).fetchone()
        if not row:
            raise GoalNotFoundError("Goal not found for this user.")
        current = _row_to_goal(row)
        if current.status in _TERMINAL_GOAL_STATUSES:
            raise GoalStateError(f"Cannot update goal in terminal status {current.status.value}.")

        if not data:
            return current
        if "deadline_at" in data and "expires_at" not in data:
            # A goal expires at its deadline, so the two move together.
            data["expires_at"] = data["deadline_at"] or (_now_utc() + datetime.timedelta(days=30)).isoformat()

        col_map = {
            "constraints": ("constraints_json", lambda v: json.dumps(v, default=str)),
            "event_refs": ("event_refs", lambda v: json.dumps(v, default=str)),
            "decision_metadata": ("decision_metadata", lambda v: json.dumps(v, default=str)),
            "automation_level": ("automation_level", lambda v: int(v)),
        }
        assignments: list[str] = []
        params: list[Any] = []
        for field_name, val in data.items():
            if field_name in col_map:
                col_name, serializer = col_map[field_name]
                assignments.append(f"{col_name} = ?")
                params.append(serializer(val))
            else:
                assignments.append(f"{field_name} = ?")
                params.append(val)

        assignments.append("updated_at = ?")
        params.append(now_iso)
        params.extend([goal_id, uid])

        conn.execute(
            f"UPDATE gcal_scheduling_goals SET {', '.join(assignments)} WHERE goal_id = ? AND erp_id = ?",
            tuple(params),
        )
        updated = conn.execute(
            "SELECT * FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?",
            (goal_id, uid),
        ).fetchone()
    return _row_to_goal(updated)


def transition_goal_status(
    goal_id: str,
    erp_id: str,
    new_status: GoalStatus | str,
    *,
    reason: Optional[str] = None,
) -> SchedulingGoal:
    """Validate and apply a goal lifecycle status transition."""
    uid = _require_erp_id(erp_id)
    target = GoalStatus(new_status)
    now = _now_utc()
    now_iso = now.isoformat()

    expired_now = False
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"goal_user:{uid}",))

        row = conn.execute(
            "SELECT * FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?",
            (goal_id, uid),
        ).fetchone()
        if not row:
            raise GoalNotFoundError("Goal not found for this user.")

        current = _row_to_goal(row)
        if target == current.status:
            return current

        allowed = _ALLOWED_STATUS_TRANSITIONS.get(current.status, frozenset())
        if target not in allowed:
            raise GoalStateError(
                f"Invalid status transition from {current.status.value} to {target.value}."
            )

        if target == GoalStatus.ACTIVE:
            exp_dt = _parse_dt(current.expires_at)
            if exp_dt is not None and exp_dt <= now:
                _expire_overdue_in_conn(conn, erp_id=uid, now_iso=now_iso)
                expired_now = True
            else:
                count_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM gcal_scheduling_goals WHERE erp_id = ? AND status = 'ACTIVE'",
                    (uid,),
                ).fetchone()
                if count_row and int(count_row["cnt"]) >= MAX_ACTIVE_GOALS_PER_USER:
                    raise GoalLimitExceededError(
                        f"Maximum active goals limit ({MAX_ACTIVE_GOALS_PER_USER}) reached."
                    )

        if not expired_now:
            meta = dict(current.decision_metadata or {})
            if reason:
                meta["last_status_reason"] = reason

            conn.execute(
                """UPDATE gcal_scheduling_goals
                   SET status = ?, decision_metadata = ?, updated_at = ?
                   WHERE goal_id = ? AND erp_id = ?""",
                (target.value, json.dumps(meta, default=str), now_iso, goal_id, uid),
            )
            if target in _TERMINAL_GOAL_STATUSES:
                rev_approval = "EXPIRED" if target == GoalStatus.EXPIRED else "REJECTED"
                conn.execute(
                    """UPDATE gcal_goal_revisions
                       SET approval_status = ?
                       WHERE goal_id = ? AND erp_id = ? AND approval_status = 'PENDING'""",
                    (rev_approval, goal_id, uid),
                )
            updated = conn.execute(
                "SELECT * FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?",
                (goal_id, uid),
            ).fetchone()
    if expired_now:
        raise GoalExpiredError("Cannot activate an expired goal.")
    return _row_to_goal(updated)


def update_goal_progress(
    goal_id: str,
    erp_id: str,
    *,
    completed_minutes: Optional[int] = None,
    scheduled_minutes: Optional[int] = None,
    increment_completed_minutes: int = 0,
    auto_complete: bool = True,
) -> SchedulingGoal:
    """Update completed/scheduled minutes for a goal and auto-complete when target is met."""
    uid = _require_erp_id(erp_id)
    now_iso = _now_iso()

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT * FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?",
            (goal_id, uid),
        ).fetchone()
        if not row:
            raise GoalNotFoundError("Goal not found for this user.")
        current = _row_to_goal(row)

        new_completed = (
            max(0, int(completed_minutes))
            if completed_minutes is not None
            else max(0, current.completed_minutes + int(increment_completed_minutes))
        )
        new_scheduled = (
            max(0, int(scheduled_minutes))
            if scheduled_minutes is not None
            else current.scheduled_minutes
        )

        new_status = current.status
        if auto_complete and current.status == GoalStatus.ACTIVE and new_completed >= current.target_minutes:
            new_status = GoalStatus.COMPLETED

        conn.execute(
            """UPDATE gcal_scheduling_goals
               SET completed_minutes = ?, scheduled_minutes = ?, status = ?, updated_at = ?
               WHERE goal_id = ? AND erp_id = ?""",
            (new_completed, new_scheduled, new_status.value, now_iso, goal_id, uid),
        )
        updated = conn.execute(
            "SELECT * FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?",
            (goal_id, uid),
        ).fetchone()
    return _row_to_goal(updated)


def save_goal_revision(
    goal_id: str,
    erp_id: str,
    *,
    trigger_type: str,
    status: str,
    reason_summary: Optional[str] = None,
    decision_metadata: Optional[dict[str, Any]] = None,
    plan_snapshot: Optional[dict[str, Any]] = None,
    approval_status: Literal["NOT_REQUIRED", "PENDING", "APPROVED", "REJECTED", "EXPIRED"] = "NOT_REQUIRED",
    increment_replan_count: bool = False,
) -> GoalRevisionRecord:
    """Persist a new immutable revision snapshot for `goal_id` and advance `current_revision`."""
    uid = _require_erp_id(erp_id)
    now_iso = _now_iso()

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"goal_rev:{uid}:{goal_id}",))

        goal_row = conn.execute(
            "SELECT * FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?",
            (goal_id, uid),
        ).fetchone()
        if not goal_row:
            raise GoalNotFoundError("Goal not found for this user.")
        goal = _row_to_goal(goal_row)
        if goal.status in _TERMINAL_GOAL_STATUSES:
            raise GoalStateError(f"Cannot create revision for terminal goal ({goal.status.value}).")

        max_row = conn.execute(
            "SELECT COALESCE(MAX(revision), 0) AS max_rev FROM gcal_goal_revisions WHERE goal_id = ? AND erp_id = ?",
            (goal_id, uid),
        ).fetchone()
        max_rev = int(max_row["max_rev"]) if max_row else 0
        next_rev = goal.current_revision if max_rev == 0 else max(goal.current_revision, max_rev) + 1

        conn.execute(
            """INSERT INTO gcal_goal_revisions (
                goal_id, erp_id, revision, trigger_type, status, reason_summary,
                decision_metadata, plan_snapshot, approval_status, approved_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)""",
            (
                goal_id,
                uid,
                next_rev,
                trigger_type,
                status,
                reason_summary,
                json.dumps(decision_metadata or {}, default=str),
                json.dumps(plan_snapshot or {}, default=str),
                approval_status,
                now_iso,
            ),
        )
        new_replan_count = goal.replan_count + (1 if increment_replan_count else 0)
        last_replan_at = now_iso if increment_replan_count else goal.last_replan_at
        conn.execute(
            """UPDATE gcal_scheduling_goals
               SET current_revision = ?,
                   decision_metadata = ?,
                   replan_count = ?,
                   last_replan_at = ?,
                   updated_at = ?
               WHERE goal_id = ? AND erp_id = ?""",
            (
                next_rev,
                json.dumps(decision_metadata if decision_metadata is not None else goal.decision_metadata, default=str),
                new_replan_count,
                last_replan_at,
                now_iso,
                goal_id,
                uid,
            ),
        )
        rev_row = conn.execute(
            "SELECT * FROM gcal_goal_revisions WHERE goal_id = ? AND erp_id = ? AND revision = ?",
            (goal_id, uid, next_rev),
        ).fetchone()
    return _row_to_revision(rev_row)


def list_goal_revisions(
    goal_id: str,
    erp_id: str,
    *,
    limit: int = 20,
) -> list[GoalRevisionRecord]:
    """List saved revisions for a goal owned by `erp_id`, newest first."""
    uid = _require_erp_id(erp_id)
    safe_limit = max(1, min(int(limit), 100))
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        rows = conn.execute(
            """SELECT * FROM gcal_goal_revisions
               WHERE goal_id = ? AND erp_id = ?
               ORDER BY revision DESC LIMIT ?""",
            (goal_id, uid, safe_limit),
        ).fetchall()
    return [_row_to_revision(r) for r in rows]


def list_revisions_for_user(
    erp_id: str,
    *,
    limit_per_goal: int = 10,
) -> dict[str, list[GoalRevisionRecord]]:
    """Fetch revisions across all of `erp_id`'s goals in a single query, newest first."""
    uid = _require_erp_id(erp_id)
    safe_per_goal = max(1, min(int(limit_per_goal), 100))
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        rows = conn.execute(
            """SELECT * FROM gcal_goal_revisions
               WHERE erp_id = ?
               ORDER BY revision DESC LIMIT 500""",
            (uid,),
        ).fetchall()
    grouped: dict[str, list[GoalRevisionRecord]] = {}
    for row in rows:
        rec = _row_to_revision(row)
        bucket = grouped.setdefault(rec.goal_id, [])
        if len(bucket) < safe_per_goal:
            bucket.append(rec)
    return grouped


def _decide_goal_revision(
    goal_id: str,
    erp_id: str,
    *,
    expected_revision: int,
    approve: bool,
    reason: Optional[str] = None,
) -> GoalRevisionRecord:
    uid = _require_erp_id(erp_id)
    now = _now_utc()
    now_iso = now.isoformat()

    expired_now = False
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"goal_rev:{uid}:{goal_id}",))

        goal_row = conn.execute(
            "SELECT * FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?",
            (goal_id, uid),
        ).fetchone()
        if not goal_row:
            raise GoalNotFoundError("Goal not found for this user.")
        goal = _row_to_goal(goal_row)

        exp_dt = _parse_dt(goal.expires_at)
        if goal.status == GoalStatus.EXPIRED or (exp_dt is not None and exp_dt <= now):
            _expire_overdue_in_conn(conn, erp_id=uid, now_iso=now_iso)
            expired_now = True
        else:
            if goal.status in (GoalStatus.CANCELLED, GoalStatus.COMPLETED):
                raise GoalStateError(f"Cannot decide revision when goal status is {goal.status.value}.")
            if goal.current_revision != int(expected_revision):
                raise GoalRevisionMismatchError(
                    f"Expected revision {expected_revision}, but current revision is {goal.current_revision}."
                )

            rev_row = conn.execute(
                "SELECT * FROM gcal_goal_revisions WHERE goal_id = ? AND erp_id = ? AND revision = ?",
                (goal_id, uid, expected_revision),
            ).fetchone()
            if not rev_row:
                raise GoalNotFoundError(f"Revision {expected_revision} not found for this goal.")
            rev = _row_to_revision(rev_row)
            if rev.approval_status in ("APPROVED", "REJECTED", "EXPIRED"):
                raise GoalStateError(f"Revision {expected_revision} is already {rev.approval_status}.")

            new_approval = "APPROVED" if approve else "REJECTED"
            approved_at = now_iso if approve else None
            meta = dict(rev.decision_metadata or {})
            if reason:
                meta["rejection_reason" if not approve else "approval_note"] = reason

            cur = conn.execute(
                """UPDATE gcal_goal_revisions
                   SET approval_status = ?, approved_at = ?, decision_metadata = ?
                   WHERE goal_id = ? AND erp_id = ? AND revision = ?
                     AND approval_status IN ('PENDING', 'NOT_REQUIRED')""",
                (new_approval, approved_at, json.dumps(meta, default=str), goal_id, uid, expected_revision),
            )
            if cur.rowcount != 1:
                raise GoalStateError("Revision approval state changed concurrently.")

            updated = conn.execute(
                "SELECT * FROM gcal_goal_revisions WHERE goal_id = ? AND erp_id = ? AND revision = ?",
                (goal_id, uid, expected_revision),
            ).fetchone()
    if expired_now:
        raise GoalExpiredError("Goal has expired; create or replan a fresh goal.")
    return _row_to_revision(updated)


def approve_goal_revision(
    goal_id: str,
    erp_id: str,
    *,
    expected_revision: int,
) -> GoalRevisionRecord:
    """Bind approval strictly to `expected_revision == goal.current_revision`."""
    return _decide_goal_revision(goal_id, erp_id, expected_revision=expected_revision, approve=True)


def reject_goal_revision(
    goal_id: str,
    erp_id: str,
    *,
    expected_revision: int,
    reason: Optional[str] = None,
) -> GoalRevisionRecord:
    """Bind rejection strictly to `expected_revision == goal.current_revision`."""
    return _decide_goal_revision(
        goal_id, erp_id, expected_revision=expected_revision, approve=False, reason=reason
    )


def credit_finished_sessions(goal_id: str, erp_id: str, *, now: datetime.datetime) -> SchedulingGoal:
    """Count the sessions of one goal that are over, which may complete it."""
    uid = _require_erp_id(erp_id)
    find = "SELECT * FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?"
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        row = conn.execute(find, (goal_id, uid)).fetchone()
        if not row:
            raise GoalNotFoundError("Goal not found for this user.")
        _count_last_sessions(conn, [row], now.isoformat())
        return _row_to_goal(conn.execute(find, (goal_id, uid)).fetchone())


def expire_overdue_goals(
    erp_id: Optional[str] = None,
    *,
    now: Optional[datetime.datetime] = None,
) -> int:
    """Mark all overdue ACTIVE/PAUSED/BLOCKED goals as EXPIRED."""
    now_iso = (now or _now_utc()).isoformat()
    uid = _require_erp_id(erp_id) if erp_id is not None else None
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        return _expire_overdue_in_conn(conn, erp_id=uid, now_iso=now_iso)


def enqueue_monitoring_job(
    goal_id: str,
    erp_id: str,
    *,
    trigger_type: str,
    idempotency_key: str,
    next_run_at: Optional[str] = None,
    job_id: Optional[str] = None,
) -> tuple[bool, MonitorJobRecord]:
    """Idempotently enqueue a background monitoring job for `goal_id`."""
    uid = _require_erp_id(erp_id)
    if not idempotency_key:
        raise ValueError("idempotency_key must not be empty.")
    jid = (job_id or f"mjob_{uuid.uuid4().hex[:16]}").strip()
    now_iso = _now_iso()
    run_at = next_run_at or now_iso

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 1))", (idempotency_key,))

        goal_row = conn.execute(
            "SELECT 1 FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?",
            (goal_id, uid),
        ).fetchone()
        if not goal_row:
            raise GoalNotFoundError("Goal not found for this user.")

        cur = conn.execute(
            """INSERT INTO gcal_monitoring_jobs (
                job_id, goal_id, erp_id, trigger_type, status, idempotency_key,
                attempt, next_run_at, locked_until, heartbeat_at, last_error,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, 'PENDING', ?, 0, ?, NULL, NULL, NULL, ?, ?)
            ON CONFLICT (idempotency_key) DO NOTHING""",
            (jid, goal_id, uid, trigger_type, idempotency_key, run_at, now_iso, now_iso),
        )
        if cur.rowcount == 1:
            row = conn.execute(
                "SELECT * FROM gcal_monitoring_jobs WHERE job_id = ? AND erp_id = ?",
                (jid, uid),
            ).fetchone()
            return True, _row_to_job(row)

        existing = conn.execute(
            "SELECT * FROM gcal_monitoring_jobs WHERE idempotency_key = ? AND erp_id = ?",
            (idempotency_key, uid),
        ).fetchone()
        if not existing:
            raise GoalStateError("Monitoring job idempotency_key belongs to another user.")
        return False, _row_to_job(existing)


def claim_due_monitoring_jobs(
    limit: int = 10,
    *,
    lease_seconds: int = 300,
    now: Optional[datetime.datetime] = None,
) -> list[MonitorJobRecord]:
    """Atomically claim due PENDING monitoring jobs using FOR UPDATE SKIP LOCKED (PG) or immediate tx (SQLite)."""
    safe_limit = max(1, min(int(limit), 100))
    now_dt = now or _now_utc()
    now_iso = now_dt.isoformat()
    locked_until_iso = (now_dt + datetime.timedelta(seconds=max(10, lease_seconds))).isoformat()

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            rows = conn.execute(
                """WITH due AS (
                       SELECT job_id
                       FROM gcal_monitoring_jobs
                       WHERE status = 'PENDING'
                         AND next_run_at <= ?
                         AND (locked_until IS NULL OR locked_until <= ?)
                       ORDER BY next_run_at ASC, created_at ASC
                       LIMIT ?
                       FOR UPDATE SKIP LOCKED
                   )
                   UPDATE gcal_monitoring_jobs AS j
                   SET status = 'RUNNING',
                       attempt = j.attempt + 1,
                       locked_until = ?,
                       heartbeat_at = ?,
                       updated_at = ?
                   FROM due
                   WHERE j.job_id = due.job_id
                   RETURNING j.*""",
                (now_iso, now_iso, safe_limit, locked_until_iso, now_iso, now_iso),
            ).fetchall()
            return [_row_to_job(r) for r in rows]

        due_rows = conn.execute(
            """SELECT job_id FROM gcal_monitoring_jobs
               WHERE status = 'PENDING'
                 AND next_run_at <= ?
                 AND (locked_until IS NULL OR locked_until <= ?)
               ORDER BY next_run_at ASC, created_at ASC
               LIMIT ?""",
            (now_iso, now_iso, safe_limit),
        ).fetchall()
        if not due_rows:
            return []

        claimed_ids: list[str] = []
        for r in due_rows:
            jid = str(r["job_id"])
            cur = conn.execute(
                """UPDATE gcal_monitoring_jobs
                   SET status = 'RUNNING',
                       attempt = attempt + 1,
                       locked_until = ?,
                       heartbeat_at = ?,
                       updated_at = ?
                   WHERE job_id = ? AND status = 'PENDING'""",
                (locked_until_iso, now_iso, now_iso, jid),
            )
            if cur.rowcount == 1:
                claimed_ids.append(jid)
        if not claimed_ids:
            return []
        placeholders = ", ".join(["?"] * len(claimed_ids))
        rows = conn.execute(
            f"SELECT * FROM gcal_monitoring_jobs WHERE job_id IN ({placeholders}) ORDER BY next_run_at ASC",
            tuple(claimed_ids),
        ).fetchall()
        return [_row_to_job(r) for r in rows]


def touch_monitoring_heartbeat(
    job_id: str,
    *,
    lease_seconds: int = 300,
    now: Optional[datetime.datetime] = None,
) -> bool:
    """Extend lease and heartbeat for an active RUNNING monitoring job."""
    now_dt = now or _now_utc()
    now_iso = now_dt.isoformat()
    locked_until_iso = (now_dt + datetime.timedelta(seconds=max(10, lease_seconds))).isoformat()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        cur = conn.execute(
            """UPDATE gcal_monitoring_jobs
               SET heartbeat_at = ?, locked_until = ?, updated_at = ?
               WHERE job_id = ? AND status = 'RUNNING'""",
            (now_iso, locked_until_iso, now_iso, job_id),
        )
        return cur.rowcount == 1


def complete_monitoring_job(
    job_id: str,
    *,
    status: Literal["COMPLETED", "FAILED", "PENDING"] = "COMPLETED",
    last_error: Optional[str] = None,
    next_run_at: Optional[str] = None,
) -> MonitorJobRecord:
    """Finish or reschedule a claimed monitoring job and release its lease."""
    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        existing = conn.execute(
            "SELECT * FROM gcal_monitoring_jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone()
        if not existing:
            raise GoalNotFoundError("Monitoring job not found.")
        eff_next_run = next_run_at or _to_iso_str(existing["next_run_at"]) or now_iso
        conn.execute(
            """UPDATE gcal_monitoring_jobs
               SET status = ?, locked_until = NULL, last_error = ?, next_run_at = ?, updated_at = ?
               WHERE job_id = ?""",
            (status, last_error, eff_next_run, now_iso, job_id),
        )
        row = conn.execute(
            "SELECT * FROM gcal_monitoring_jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone()
    return _row_to_job(row)


def recover_stale_monitoring_jobs(
    *,
    max_attempts: int = 3,
    now: Optional[datetime.datetime] = None,
) -> list[MonitorJobRecord]:
    """Requeue or fail RUNNING monitoring jobs whose lease has expired."""
    now_dt = now or _now_utc()
    now_iso = now_dt.isoformat()
    recovered: list[MonitorJobRecord] = []

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        stale_rows = conn.execute(
            """SELECT * FROM gcal_monitoring_jobs
               WHERE status = 'RUNNING'
                 AND (
                     (locked_until IS NOT NULL AND locked_until <= ?)
                     OR (locked_until IS NULL AND heartbeat_at IS NOT NULL AND heartbeat_at <= ?)
                 )""",
            (now_iso, now_iso),
        ).fetchall()

        for row in stale_rows:
            job = _row_to_job(row)
            if job.attempt < max_attempts:
                conn.execute(
                    """UPDATE gcal_monitoring_jobs
                       SET status = 'PENDING',
                           locked_until = NULL,
                           next_run_at = ?,
                           last_error = ?,
                           updated_at = ?
                       WHERE job_id = ? AND status = 'RUNNING'""",
                    (now_iso, "Recovered from stale monitoring lease", now_iso, job.job_id),
                )
            else:
                conn.execute(
                    """UPDATE gcal_monitoring_jobs
                       SET status = 'FAILED',
                           locked_until = NULL,
                           last_error = ?,
                           updated_at = ?
                       WHERE job_id = ? AND status = 'RUNNING'""",
                    ("Exceeded max_attempts after stale monitoring lease", now_iso, job.job_id),
                )
            updated = conn.execute(
                "SELECT * FROM gcal_monitoring_jobs WHERE job_id = ?",
                (job.job_id,),
            ).fetchone()
            if updated:
                recovered.append(_row_to_job(updated))
    return recovered


def record_notification(
    erp_id: str,
    *,
    goal_id: Optional[str] = None,
    kind: str,
    severity: Literal["info", "warning", "critical", "success"] = "info",
    title: str,
    body: str,
    payload: Optional[dict[str, Any]] = None,
    idempotency_key: str,
    pushed_at: Optional[str] = None,
    notification_id: Optional[str] = None,
) -> tuple[bool, GoalNotificationRecord]:
    """Idempotently persist an in-app/push goal notification scoped to `erp_id`."""
    uid = _require_erp_id(erp_id)
    if not idempotency_key:
        raise ValueError("idempotency_key must not be empty.")
    nid = (notification_id or f"notif_{uuid.uuid4().hex[:16]}").strip()
    now_iso = _now_iso()

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 2))", (idempotency_key,))

        if goal_id is not None:
            goal_row = conn.execute(
                "SELECT 1 FROM gcal_scheduling_goals WHERE goal_id = ? AND erp_id = ?",
                (goal_id, uid),
            ).fetchone()
            if not goal_row:
                raise GoalNotFoundError("Goal not found for this user.")

        cur = conn.execute(
            """INSERT INTO gcal_goal_notifications (
                notification_id, erp_id, goal_id, kind, severity, title, body,
                payload, idempotency_key, read_at, pushed_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
            ON CONFLICT (idempotency_key) DO NOTHING""",
            (
                nid,
                uid,
                goal_id,
                kind,
                severity,
                title,
                body,
                json.dumps(payload or {}, default=str),
                idempotency_key,
                pushed_at,
                now_iso,
            ),
        )
        if cur.rowcount == 1:
            row = conn.execute(
                "SELECT * FROM gcal_goal_notifications WHERE notification_id = ? AND erp_id = ?",
                (nid, uid),
            ).fetchone()
            return True, _row_to_notification(row)

        existing = conn.execute(
            "SELECT * FROM gcal_goal_notifications WHERE idempotency_key = ? AND erp_id = ?",
            (idempotency_key, uid),
        ).fetchone()
        if not existing:
            raise GoalStateError("Notification idempotency_key belongs to another user.")
        return False, _row_to_notification(existing)


def list_notifications(
    erp_id: str,
    *,
    unread_only: bool = False,
    goal_id: Optional[str] = None,
    limit: int = 50,
) -> list[GoalNotificationRecord]:
    """List notifications owned by `erp_id`, newest first."""
    uid = _require_erp_id(erp_id)
    safe_limit = max(1, min(int(limit), 200))
    clauses = ["erp_id = ?"]
    params: list[Any] = [uid]
    if unread_only:
        clauses.append("read_at IS NULL")
    if goal_id is not None:
        clauses.append("goal_id = ?")
        params.append(goal_id)
    params.append(safe_limit)

    with token_vault._connect() as conn:
        _ensure_tables(conn)
        rows = conn.execute(
            f"""SELECT * FROM gcal_goal_notifications
                WHERE {' AND '.join(clauses)}
                ORDER BY created_at DESC LIMIT ?""",
            tuple(params),
        ).fetchall()
    return [_row_to_notification(r) for r in rows]


def mark_notification_read(notification_id: str, erp_id: str) -> GoalNotificationRecord:
    """Mark a notification owned by `erp_id` as read (idempotent)."""
    uid = _require_erp_id(erp_id)
    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        cur = conn.execute(
            """UPDATE gcal_goal_notifications
               SET read_at = COALESCE(read_at, ?)
               WHERE notification_id = ? AND erp_id = ?""",
            (now_iso, notification_id, uid),
        )
        if cur.rowcount == 0:
            raise GoalNotFoundError("Notification not found for this user.")
        row = conn.execute(
            "SELECT * FROM gcal_goal_notifications WHERE notification_id = ? AND erp_id = ?",
            (notification_id, uid),
        ).fetchone()
    return _row_to_notification(row)
