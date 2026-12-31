"""Dual PostgreSQL + SQLite persistence for Phase 4 bookings, availability rules, policies, shared events, and audit logs.

Security & concurrency invariants:
  - Uses `token_vault._connect()` for seamless PostgreSQL (migration 025) + SQLite support.
  - Sorts participant ERP IDs before acquiring `pg_advisory_xact_lock` to eliminate deadlocks.
  - Enforces active-slot overlap rejection across required participants in SQLite and PostgreSQL
    (backed by `btree_gist` `EXCLUDE USING gist` in migration 025).
  - Never holds a database connection across external Google Calendar HTTP requests.
  - Validates all booking status transitions via `_ALLOWED_BOOKING_TRANSITIONS`.
"""

from __future__ import annotations

import datetime
import json
import logging
import sqlite3
import threading
import uuid
from typing import Any, NamedTuple, Optional

from pydantic import ValidationError

from ..google_calendar import token_vault
from .booking_schemas import (
    AvailabilityRuleUpdate,
    BookingParticipantRecord,
    BookingPolicy,
    BookingPolicyUpdate,
    BookingStatus,
    BookingType,
    FacultyAvailabilityRule,
    ParticipantRSVP,
    ParticipantRole,
    SharedEventRSVP,
    SharedEventRecord,
    AppointmentRecord,
)

logger = logging.getLogger("aura.timetable.bookings")

_SQLITE_SCHEMA_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()

_LOCKING_STATUSES: tuple[str, ...] = (
    BookingStatus.PENDING_CONFIRMATION.value,
    BookingStatus.CONFIRMING.value,
    BookingStatus.CONFIRMED.value,
    BookingStatus.RESCHEDULED.value,
)

_TERMINAL_BOOKING_STATUSES: frozenset[BookingStatus] = frozenset({
    BookingStatus.CANCELLED,
    BookingStatus.COMPLETED,
    BookingStatus.EXPIRED,
})

_ALLOWED_BOOKING_TRANSITIONS: dict[BookingStatus, frozenset[BookingStatus]] = {
    BookingStatus.PROPOSED: frozenset({
        BookingStatus.PENDING_CONFIRMATION,
        BookingStatus.CONFIRMING,
        BookingStatus.CONFIRMED,
        BookingStatus.CANCELLED,
        BookingStatus.FAILED,
        BookingStatus.EXPIRED,
    }),
    BookingStatus.PENDING_CONFIRMATION: frozenset({
        BookingStatus.CONFIRMING,
        BookingStatus.CONFIRMED,
        BookingStatus.RESCHEDULED,
        BookingStatus.CANCELLED,
        BookingStatus.FAILED,
        BookingStatus.EXPIRED,
    }),
    BookingStatus.CONFIRMING: frozenset({
        BookingStatus.CONFIRMED,
        BookingStatus.RESCHEDULED,
        BookingStatus.PENDING_CONFIRMATION,
        BookingStatus.PROPOSED,
        BookingStatus.CANCELLED,
        BookingStatus.FAILED,
    }),
    BookingStatus.CONFIRMED: frozenset({
        BookingStatus.CONFIRMING,
        BookingStatus.RESCHEDULED,
        BookingStatus.CANCELLED,
        BookingStatus.COMPLETED,
        BookingStatus.FAILED,
    }),
    BookingStatus.RESCHEDULED: frozenset({
        BookingStatus.CONFIRMING,
        BookingStatus.CONFIRMED,
        BookingStatus.RESCHEDULED,
        BookingStatus.CANCELLED,
        BookingStatus.COMPLETED,
        BookingStatus.FAILED,
    }),
    BookingStatus.FAILED: frozenset({
        BookingStatus.PENDING_CONFIRMATION,
        BookingStatus.CONFIRMING,
        BookingStatus.CANCELLED,
    }),
    BookingStatus.CANCELLED: frozenset(),
    BookingStatus.COMPLETED: frozenset(),
    BookingStatus.EXPIRED: frozenset(),
}


class BookingStoreError(Exception):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class BookingNotFoundError(BookingStoreError):
    def __init__(self, message: str = "Booking not found.") -> None:
        super().__init__(message, status_code=404)


class BookingConflictError(BookingStoreError):
    def __init__(self, message: str = "Requested time conflicts with an existing booking.") -> None:
        super().__init__(message, status_code=409)


class BookingStateError(BookingStoreError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=409)


class BookingForbiddenError(BookingStoreError):
    def __init__(self, message: str = "You are not authorized to access or modify this booking.") -> None:
        super().__init__(message, status_code=403)


def _now_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _to_utc_iso(value: Any) -> str:
    if isinstance(value, datetime.datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc).isoformat()
    raw = str(value or "").strip()
    dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc).isoformat()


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
    if isinstance(value, datetime.datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc).isoformat()
    if isinstance(value, datetime.date):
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


def validate_booking_transition(from_status: BookingStatus, to_status: BookingStatus) -> None:
    if from_status == to_status:
        return
    allowed = _ALLOWED_BOOKING_TRANSITIONS.get(from_status, frozenset())
    if to_status not in allowed:
        raise BookingStateError(
            f"Invalid booking transition from {from_status.value} to {to_status.value}."
        )


def _ensure_tables(conn: Any) -> None:
    if token_vault.uses_postgres():
        return
    db_key = str(token_vault.resolve_vault_db_path())
    if db_key in _INITIALIZED_DBS and isinstance(conn, sqlite3.Connection):
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gcal_appointments'"
        ).fetchone()
        if exists:
            return
    with _SQLITE_SCHEMA_LOCK:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_booking_policies (
                policy_scope TEXT PRIMARY KEY,
                scope_type TEXT NOT NULL,
                scope_id TEXT NOT NULL,
                working_days TEXT NOT NULL DEFAULT '["mon","tue","wed","thu","fri"]',
                work_start_hhmm TEXT NOT NULL DEFAULT '09:00',
                work_end_hhmm TEXT NOT NULL DEFAULT '18:00',
                timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
                min_duration_minutes INTEGER NOT NULL DEFAULT 15,
                max_duration_minutes INTEGER NOT NULL DEFAULT 120,
                default_duration_minutes INTEGER NOT NULL DEFAULT 30,
                slot_step_minutes INTEGER NOT NULL DEFAULT 15,
                min_notice_minutes INTEGER NOT NULL DEFAULT 60,
                max_horizon_days INTEGER NOT NULL DEFAULT 30,
                buffer_minutes INTEGER NOT NULL DEFAULT 10,
                cancellation_cutoff_minutes INTEGER NOT NULL DEFAULT 60,
                require_faculty_approval INTEGER NOT NULL DEFAULT 1,
                auto_confirm_office_hours INTEGER NOT NULL DEFAULT 0,
                allowed_booking_types TEXT NOT NULL DEFAULT '["faculty_appointment","office_hours","group_meeting","advising"]',
                allowed_departments TEXT NOT NULL DEFAULT '[]',
                updated_by_erp_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                set_fields TEXT
            )"""
        )
        token_vault._add_column_if_missing(conn, "gcal_booking_policies", "set_fields", "TEXT")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_faculty_availability_rules (
                rule_id TEXT PRIMARY KEY,
                faculty_erp_id TEXT NOT NULL,
                rule_kind TEXT NOT NULL,
                day_of_week INTEGER,
                specific_date TEXT,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
                location TEXT,
                meeting_mode TEXT NOT NULL DEFAULT 'either',
                slot_duration_minutes INTEGER NOT NULL DEFAULT 30,
                min_notice_minutes INTEGER,
                max_horizon_days INTEGER,
                buffer_minutes INTEGER,
                auto_confirm_office_hours INTEGER NOT NULL DEFAULT 0,
                effective_from TEXT,
                effective_until TEXT,
                note TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gcal_fac_avail_rules_erp "
            "ON gcal_faculty_availability_rules (faculty_erp_id, is_active, rule_kind)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_appointments (
                booking_id TEXT PRIMARY KEY,
                booking_type TEXT NOT NULL,
                organizer_erp_id TEXT NOT NULL,
                host_erp_id TEXT,
                title TEXT NOT NULL,
                description TEXT,
                location TEXT,
                meeting_link TEXT,
                create_meet_link INTEGER NOT NULL DEFAULT 0,
                start_at TEXT NOT NULL,
                end_at TEXT NOT NULL,
                timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
                status TEXT NOT NULL DEFAULT 'PROPOSED',
                revision INTEGER NOT NULL DEFAULT 1,
                idempotency_key TEXT UNIQUE,
                task_id TEXT,
                google_calendar_id TEXT,
                google_event_id TEXT,
                google_etag TEXT,
                calendar_write_owner_erp_id TEXT,
                verification_status TEXT NOT NULL DEFAULT 'unverified',
                last_verified_at TEXT,
                expires_at TEXT,
                cancelled_at TEXT,
                cancellation_reason TEXT,
                metadata TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_appointment_participants (
                booking_id TEXT NOT NULL REFERENCES gcal_appointments(booking_id) ON DELETE CASCADE,
                participant_erp_id TEXT NOT NULL,
                participant_email TEXT,
                display_name TEXT,
                participant_role TEXT NOT NULL,
                is_required INTEGER NOT NULL DEFAULT 1,
                rsvp_status TEXT NOT NULL DEFAULT 'pending',
                start_at TEXT NOT NULL,
                end_at TEXT NOT NULL,
                active_status TEXT NOT NULL DEFAULT 'PROPOSED',
                responded_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (booking_id, participant_erp_id)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_gcal_appt_participants_window "
            "ON gcal_appointment_participants (participant_erp_id, start_at, end_at)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_shared_events (
                event_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT,
                event_type TEXT NOT NULL DEFAULT 'seminar',
                visibility_scope TEXT NOT NULL DEFAULT 'university',
                department TEXT,
                target_year INTEGER,
                target_sem INTEGER,
                target_sec TEXT,
                organizer_erp_id TEXT NOT NULL,
                organizer_name TEXT,
                location TEXT,
                meeting_link TEXT,
                start_at TEXT NOT NULL,
                end_at TEXT NOT NULL,
                timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
                max_participants INTEGER,
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                google_event_id TEXT,
                metadata TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_shared_event_rsvps (
                event_id TEXT NOT NULL REFERENCES gcal_shared_events(event_id) ON DELETE CASCADE,
                erp_id TEXT NOT NULL,
                rsvp_status TEXT NOT NULL DEFAULT 'going',
                google_event_id TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (event_id, erp_id)
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_appointment_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                booking_id TEXT NOT NULL,
                actor_erp_id TEXT NOT NULL,
                action TEXT NOT NULL,
                from_status TEXT,
                to_status TEXT,
                revision INTEGER,
                reason TEXT,
                detail TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_notifications (
                notification_id TEXT PRIMARY KEY,
                erp_id TEXT NOT NULL,
                booking_id TEXT,
                goal_id TEXT,
                shared_event_id TEXT,
                kind TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'info',
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                payload TEXT NOT NULL DEFAULT '{}',
                idempotency_key TEXT NOT NULL UNIQUE,
                delivery_status TEXT NOT NULL DEFAULT 'PENDING',
                attempt INTEGER NOT NULL DEFAULT 0,
                next_retry_at TEXT,
                last_error TEXT,
                read_at TEXT,
                pushed_at TEXT,
                verified_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        _INITIALIZED_DBS.add(db_key)


def _acquire_participant_locks(conn: Any, participant_ids: list[str]) -> None:
    if not token_vault.uses_postgres():
        return
    for pid in sorted({str(p).strip() for p in participant_ids if str(p).strip()}):
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"booking_part:{pid}",))


def _check_participant_overlaps(
    conn: Any,
    participant_ids: list[str],
    start_utc_iso: str,
    end_utc_iso: str,
    *,
    exclude_booking_id: Optional[str] = None,
) -> None:
    pids = sorted({str(p).strip() for p in participant_ids if str(p).strip()})
    if not pids:
        return
    ph_pids = ", ".join(["?"] * len(pids))
    ph_stat = ", ".join(["?"] * len(_LOCKING_STATUSES))
    params: list[Any] = [*pids, *_LOCKING_STATUSES, end_utc_iso, start_utc_iso, end_utc_iso, start_utc_iso]
    excl_sql = ""
    if exclude_booking_id:
        excl_sql = " AND p.booking_id <> ?"
        params.append(exclude_booking_id)

    # While a booking is being moved, its people hold the new time and the booking still
    # holds the old one. Both count, so that the move can finish or be undone.
    rows = conn.execute(
        f"""SELECT p.booking_id, p.participant_erp_id
            FROM gcal_appointment_participants p
            JOIN gcal_appointments a ON a.booking_id = p.booking_id
            WHERE p.participant_erp_id IN ({ph_pids})
              AND p.active_status IN ({ph_stat})
              AND ((p.start_at < ? AND p.end_at > ?)
                   OR (p.active_status = 'CONFIRMING' AND a.start_at < ? AND a.end_at > ?))
              {excl_sql}
            LIMIT 1""",
        tuple(params),
    ).fetchall()
    if rows:
        hit = dict(rows[0])
        raise BookingConflictError(
            f"Participant {hit['participant_erp_id']} already has an active booking "
            f"overlapping {start_utc_iso}–{end_utc_iso}."
        )


def _is_pg_exclusion_violation(exc: Exception) -> bool:
    return getattr(exc, "pgcode", None) == "23P01"


def _row_to_policy(row: Any) -> BookingPolicy:
    d = dict(row)
    return BookingPolicy(
        policy_scope=str(d["policy_scope"]),
        scope_type=d["scope_type"],
        scope_id=str(d["scope_id"]),
        working_days=_parse_json_col(d.get("working_days"), ["mon", "tue", "wed", "thu", "fri"]),
        work_start_hhmm=str(d["work_start_hhmm"]),
        work_end_hhmm=str(d["work_end_hhmm"]),
        timezone=str(d.get("timezone") or "Asia/Kolkata"),
        min_duration_minutes=int(d["min_duration_minutes"]),
        max_duration_minutes=int(d["max_duration_minutes"]),
        default_duration_minutes=int(d["default_duration_minutes"]),
        slot_step_minutes=int(d["slot_step_minutes"]),
        min_notice_minutes=int(d["min_notice_minutes"]),
        max_horizon_days=int(d["max_horizon_days"]),
        buffer_minutes=int(d["buffer_minutes"]),
        cancellation_cutoff_minutes=int(d["cancellation_cutoff_minutes"]),
        require_faculty_approval=bool(d["require_faculty_approval"]),
        auto_confirm_office_hours=bool(d["auto_confirm_office_hours"]),
        allowed_booking_types=_parse_json_col(
            d.get("allowed_booking_types"),
            ["faculty_appointment", "office_hours", "group_meeting", "advising"],
        ),
        allowed_departments=_parse_json_col(d.get("allowed_departments"), []),
        updated_by_erp_id=d.get("updated_by_erp_id"),
        created_at=_to_iso_str(d.get("created_at")),
        updated_at=_to_iso_str(d.get("updated_at")),
    )


def get_booking_policy(policy_scope: str = "university:default") -> Optional[BookingPolicy]:
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT * FROM gcal_booking_policies WHERE policy_scope = ?",
            (policy_scope,),
        ).fetchone()
    return _row_to_policy(row) if row else None


def _policy_scopes(faculty_erp_id: Optional[str] = None, department: Optional[str] = None) -> list[str]:
    """The layers that apply, widest first."""
    scopes = ["university:default"]
    if department and str(department).strip():
        scopes.append(f"department:{str(department).strip().upper()}")
    if faculty_erp_id and str(faculty_erp_id).strip():
        scopes.append(f"faculty:{str(faculty_erp_id).strip()}")
    return scopes


def _policy_choices(row: Any) -> dict[str, Any]:
    """The settings this layer chose itself. It takes the others from the wider layers."""
    values = _row_to_policy(row).model_dump(mode="json", include=set(BookingPolicyUpdate.model_fields))
    chosen = _parse_json_col(dict(row).get("set_fields"), None)
    if chosen is None:
        # Saved before layers remembered their choices: what differs from the built-in value was chosen.
        built_in = BookingPolicy().model_dump(mode="json")
        chosen = [field for field, value in values.items() if value != built_in[field]]
    return {field: values[field] for field in chosen if field in values}


def _merge_policy_layers(conn: Any, scopes: list[str]) -> BookingPolicy:
    placeholders = ", ".join(["?"] * len(scopes))
    rows = conn.execute(
        f"SELECT * FROM gcal_booking_policies WHERE policy_scope IN ({placeholders})", tuple(scopes),
    ).fetchall()
    by_scope = {str(r["policy_scope"]): r for r in rows}
    merged = BookingPolicy()
    for scope in scopes:
        if scope not in by_scope:
            continue
        row = by_scope[scope]
        about = _row_to_policy(row).model_dump(mode="json", exclude=set(BookingPolicyUpdate.model_fields))
        merged = merged.model_copy(update=about)
        choices = _policy_choices(row)
        try:
            merged = _with_choices(merged, choices)
        except ValidationError:
            # A wider layer has changed since. Keep the choices that still fit.
            logger.warning("Some booking rules of %s no longer fit the wider ones.", scope.split(":")[0])
            for field, value in choices.items():
                try:
                    merged = _with_choices(merged, {field: value})
                except ValidationError:
                    continue
    return merged


def _with_choices(policy: BookingPolicy, choices: dict[str, Any]) -> BookingPolicy:
    return BookingPolicy.model_validate({**policy.model_dump(mode="json"), **choices})


def get_effective_policy(
    *,
    faculty_erp_id: Optional[str] = None,
    department: Optional[str] = None,
) -> BookingPolicy:
    """Resolve layered scheduling policy: defaults -> university -> department -> faculty."""
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        return _merge_policy_layers(conn, _policy_scopes(faculty_erp_id, department))


def upsert_booking_policy(
    *,
    scope_type: str = "university",
    scope_id: str = "default",
    patch: BookingPolicyUpdate | dict[str, Any],
    updated_by_erp_id: str,
    department: Optional[str] = None,
) -> BookingPolicy:
    """Save the settings in `patch` for one layer and return what now applies there.

    A setting that equals the one of the wider layers is not a choice of this layer,
    so it follows them when they change. `department` is the one a professor belongs to.
    """
    policy_scope = f"{scope_type}:{scope_id}" if scope_type != "department" else f"department:{scope_id.upper()}"
    if scope_type == "university" and scope_id == "default":
        policy_scope = "university:default"
    patch_model = patch if isinstance(patch, BookingPolicyUpdate) else BookingPolicyUpdate.model_validate(patch)
    patch_data = patch_model.model_dump(exclude_none=True, mode="json")
    now_iso = _now_iso()

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT * FROM gcal_booking_policies WHERE policy_scope = ?",
            (policy_scope,),
        ).fetchone()
        wider = [] if scope_type == "university" else _policy_scopes(
            department=department if scope_type == "faculty" else None)
        inherited = _merge_policy_layers(conn, wider) if wider else BookingPolicy()
        choices = {**(_policy_choices(row) if row else {}), **patch_data}
        validated = _with_choices(inherited, {
            **choices,
            "policy_scope": policy_scope,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "updated_by_erp_id": updated_by_erp_id,
            "created_at": _to_iso_str(row["created_at"]) if row else None,
        })
        inherited_values = inherited.model_dump(mode="json")
        checked = validated.model_dump(mode="json")
        set_fields = [field for field in choices if checked[field] != inherited_values[field]]
        dumped = validated.model_dump(mode="json")
        created_at = validated.created_at or now_iso

        conn.execute(
            """INSERT INTO gcal_booking_policies (
                policy_scope, scope_type, scope_id, working_days, work_start_hhmm,
                work_end_hhmm, timezone, min_duration_minutes, max_duration_minutes,
                default_duration_minutes, slot_step_minutes, min_notice_minutes,
                max_horizon_days, buffer_minutes, cancellation_cutoff_minutes,
                require_faculty_approval, auto_confirm_office_hours,
                allowed_booking_types, allowed_departments, updated_by_erp_id,
                created_at, updated_at, set_fields
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (policy_scope) DO UPDATE SET
                set_fields = EXCLUDED.set_fields,
                working_days = EXCLUDED.working_days,
                work_start_hhmm = EXCLUDED.work_start_hhmm,
                work_end_hhmm = EXCLUDED.work_end_hhmm,
                timezone = EXCLUDED.timezone,
                min_duration_minutes = EXCLUDED.min_duration_minutes,
                max_duration_minutes = EXCLUDED.max_duration_minutes,
                default_duration_minutes = EXCLUDED.default_duration_minutes,
                slot_step_minutes = EXCLUDED.slot_step_minutes,
                min_notice_minutes = EXCLUDED.min_notice_minutes,
                max_horizon_days = EXCLUDED.max_horizon_days,
                buffer_minutes = EXCLUDED.buffer_minutes,
                cancellation_cutoff_minutes = EXCLUDED.cancellation_cutoff_minutes,
                require_faculty_approval = EXCLUDED.require_faculty_approval,
                auto_confirm_office_hours = EXCLUDED.auto_confirm_office_hours,
                allowed_booking_types = EXCLUDED.allowed_booking_types,
                allowed_departments = EXCLUDED.allowed_departments,
                updated_by_erp_id = EXCLUDED.updated_by_erp_id,
                updated_at = EXCLUDED.updated_at""",
            (
                policy_scope,
                scope_type,
                scope_id,
                json.dumps(dumped["working_days"]),
                dumped["work_start_hhmm"],
                dumped["work_end_hhmm"],
                dumped["timezone"],
                dumped["min_duration_minutes"],
                dumped["max_duration_minutes"],
                dumped["default_duration_minutes"],
                dumped["slot_step_minutes"],
                dumped["min_notice_minutes"],
                dumped["max_horizon_days"],
                dumped["buffer_minutes"],
                dumped["cancellation_cutoff_minutes"],
                bool(dumped["require_faculty_approval"]),
                bool(dumped["auto_confirm_office_hours"]),
                json.dumps(dumped["allowed_booking_types"]),
                json.dumps(dumped["allowed_departments"]),
                updated_by_erp_id,
                created_at,
                now_iso,
                json.dumps(set_fields),
            ),
        )
        saved = conn.execute(
            "SELECT * FROM gcal_booking_policies WHERE policy_scope = ?",
            (policy_scope,),
        ).fetchone()
    return _row_to_policy(saved)


def _row_to_rule(row: Any) -> FacultyAvailabilityRule:
    d = dict(row)
    return FacultyAvailabilityRule(
        rule_id=str(d["rule_id"]),
        faculty_erp_id=str(d["faculty_erp_id"]),
        rule_kind=d["rule_kind"],
        day_of_week=int(d["day_of_week"]) if d.get("day_of_week") is not None else None,
        specific_date=_to_iso_str(d.get("specific_date")),
        start_time=str(d["start_time"]),
        end_time=str(d["end_time"]),
        timezone=str(d.get("timezone") or "Asia/Kolkata"),
        location=d.get("location"),
        meeting_mode=d.get("meeting_mode") or "either",
        slot_duration_minutes=int(d.get("slot_duration_minutes") or 30),
        min_notice_minutes=int(d["min_notice_minutes"]) if d.get("min_notice_minutes") is not None else None,
        max_horizon_days=int(d["max_horizon_days"]) if d.get("max_horizon_days") is not None else None,
        buffer_minutes=int(d["buffer_minutes"]) if d.get("buffer_minutes") is not None else None,
        auto_confirm_office_hours=bool(d.get("auto_confirm_office_hours", False)),
        effective_from=_to_iso_str(d.get("effective_from")),
        effective_until=_to_iso_str(d.get("effective_until")),
        note=d.get("note"),
        is_active=bool(d.get("is_active", True)),
        created_at=_to_iso_str(d.get("created_at")),
        updated_at=_to_iso_str(d.get("updated_at")),
    )


def list_faculty_rules(faculty_erp_id: str, *, active_only: bool = True) -> list[FacultyAvailabilityRule]:
    fid = str(faculty_erp_id or "").strip()
    if not fid:
        return []
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        if active_only:
            rows = conn.execute(
                """SELECT * FROM gcal_faculty_availability_rules
                   WHERE faculty_erp_id = ? AND is_active = ?
                   ORDER BY rule_kind, day_of_week, specific_date, start_time""",
                (fid, True if token_vault.uses_postgres() else 1),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM gcal_faculty_availability_rules
                   WHERE faculty_erp_id = ?
                   ORDER BY rule_kind, day_of_week, specific_date, start_time""",
                (fid,),
            ).fetchall()
    return [_row_to_rule(r) for r in rows]


def replace_faculty_rules(
    faculty_erp_id: str,
    rules: list[AvailabilityRuleUpdate | dict[str, Any]],
) -> list[FacultyAvailabilityRule]:
    """Atomically replace active availability rules owned by `faculty_erp_id`."""
    fid = str(faculty_erp_id or "").strip()
    if not fid:
        raise BookingStoreError("faculty_erp_id is required.")
    validated: list[FacultyAvailabilityRule] = []
    for item in rules:
        upd = item if isinstance(item, AvailabilityRuleUpdate) else AvailabilityRuleUpdate.model_validate(item)
        rid = (upd.rule_id or f"frule_{uuid.uuid4().hex[:14]}").strip()
        validated.append(
            FacultyAvailabilityRule(
                rule_id=rid,
                faculty_erp_id=fid,
                **upd.model_dump(exclude={"rule_id"}),
            )
        )

    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"fac_rules:{fid}",))
        conn.execute("DELETE FROM gcal_faculty_availability_rules WHERE faculty_erp_id = ?", (fid,))
        for rule in validated:
            conn.execute(
                """INSERT INTO gcal_faculty_availability_rules (
                    rule_id, faculty_erp_id, rule_kind, day_of_week, specific_date,
                    start_time, end_time, timezone, location, meeting_mode,
                    slot_duration_minutes, min_notice_minutes, max_horizon_days,
                    buffer_minutes, auto_confirm_office_hours, effective_from,
                    effective_until, note, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    rule.rule_id,
                    fid,
                    rule.rule_kind,
                    rule.day_of_week,
                    rule.specific_date,
                    rule.start_time,
                    rule.end_time,
                    rule.timezone,
                    rule.location,
                    rule.meeting_mode,
                    rule.slot_duration_minutes,
                    rule.min_notice_minutes,
                    rule.max_horizon_days,
                    rule.buffer_minutes,
                    bool(rule.auto_confirm_office_hours),
                    rule.effective_from,
                    rule.effective_until,
                    rule.note,
                    bool(rule.is_active),
                    now_iso,
                    now_iso,
                ),
            )
    return list_faculty_rules(fid, active_only=False)


def upsert_faculty_rule(
    faculty_erp_id: str,
    rule_data: AvailabilityRuleUpdate | dict[str, Any],
) -> FacultyAvailabilityRule:
    fid = str(faculty_erp_id or "").strip()
    if not fid:
        raise BookingStoreError("faculty_erp_id is required.")
    upd = rule_data if isinstance(rule_data, AvailabilityRuleUpdate) else AvailabilityRuleUpdate.model_validate(rule_data)
    rid = (upd.rule_id or f"frule_{uuid.uuid4().hex[:14]}").strip()
    rule = FacultyAvailabilityRule(rule_id=rid, faculty_erp_id=fid, **upd.model_dump(exclude={"rule_id"}))
    now_iso = _now_iso()

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        existing = conn.execute(
            "SELECT faculty_erp_id, created_at FROM gcal_faculty_availability_rules WHERE rule_id = ?",
            (rid,),
        ).fetchone()
        if existing and str(existing["faculty_erp_id"]) != fid:
            raise BookingForbiddenError("Cannot modify another faculty member's availability rule.")
        created_at = _to_iso_str(existing["created_at"]) if existing else now_iso
        conn.execute(
            """INSERT INTO gcal_faculty_availability_rules (
                rule_id, faculty_erp_id, rule_kind, day_of_week, specific_date,
                start_time, end_time, timezone, location, meeting_mode,
                slot_duration_minutes, min_notice_minutes, max_horizon_days,
                buffer_minutes, auto_confirm_office_hours, effective_from,
                effective_until, note, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (rule_id) DO UPDATE SET
                rule_kind = EXCLUDED.rule_kind,
                day_of_week = EXCLUDED.day_of_week,
                specific_date = EXCLUDED.specific_date,
                start_time = EXCLUDED.start_time,
                end_time = EXCLUDED.end_time,
                timezone = EXCLUDED.timezone,
                location = EXCLUDED.location,
                meeting_mode = EXCLUDED.meeting_mode,
                slot_duration_minutes = EXCLUDED.slot_duration_minutes,
                min_notice_minutes = EXCLUDED.min_notice_minutes,
                max_horizon_days = EXCLUDED.max_horizon_days,
                buffer_minutes = EXCLUDED.buffer_minutes,
                auto_confirm_office_hours = EXCLUDED.auto_confirm_office_hours,
                effective_from = EXCLUDED.effective_from,
                effective_until = EXCLUDED.effective_until,
                note = EXCLUDED.note,
                is_active = EXCLUDED.is_active,
                updated_at = EXCLUDED.updated_at""",
            (
                rid,
                fid,
                rule.rule_kind,
                rule.day_of_week,
                rule.specific_date,
                rule.start_time,
                rule.end_time,
                rule.timezone,
                rule.location,
                rule.meeting_mode,
                rule.slot_duration_minutes,
                rule.min_notice_minutes,
                rule.max_horizon_days,
                rule.buffer_minutes,
                bool(rule.auto_confirm_office_hours),
                rule.effective_from,
                rule.effective_until,
                rule.note,
                bool(rule.is_active),
                created_at,
                now_iso,
            ),
        )
        row = conn.execute(
            "SELECT * FROM gcal_faculty_availability_rules WHERE rule_id = ?",
            (rid,),
        ).fetchone()
    return _row_to_rule(row)


def delete_faculty_rule(faculty_erp_id: str, rule_id: str) -> bool:
    fid = str(faculty_erp_id or "").strip()
    rid = str(rule_id or "").strip()
    if not fid or not rid:
        return False
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        existing = conn.execute(
            "SELECT faculty_erp_id FROM gcal_faculty_availability_rules WHERE rule_id = ?",
            (rid,),
        ).fetchone()
        if not existing:
            raise BookingNotFoundError("Availability rule not found.")
        if str(existing["faculty_erp_id"]) != fid:
            raise BookingForbiddenError("You can only delete your own availability rules.")
        cur = conn.execute(
            "DELETE FROM gcal_faculty_availability_rules WHERE rule_id = ? AND faculty_erp_id = ?",
            (rid, fid),
        )
        return cur.rowcount == 1


def _row_to_participant(row: Any) -> BookingParticipantRecord:
    d = dict(row)
    return BookingParticipantRecord(
        booking_id=str(d["booking_id"]),
        participant_erp_id=str(d["participant_erp_id"]),
        participant_email=d.get("participant_email"),
        display_name=d.get("display_name"),
        participant_role=ParticipantRole(str(d["participant_role"])),
        is_required=bool(d.get("is_required", True)),
        rsvp_status=ParticipantRSVP(str(d.get("rsvp_status") or "pending")),
        start_at=_to_utc_iso(d["start_at"]),
        end_at=_to_utc_iso(d["end_at"]),
        active_status=BookingStatus(str(d["active_status"])),
        responded_at=_to_iso_str(d.get("responded_at")),
    )


def _row_to_appointment(row: Any, participants: list[BookingParticipantRecord]) -> AppointmentRecord:
    d = dict(row)
    return AppointmentRecord(
        booking_id=str(d["booking_id"]),
        booking_type=BookingType(str(d["booking_type"])),
        organizer_erp_id=str(d["organizer_erp_id"]),
        host_erp_id=d.get("host_erp_id"),
        title=str(d["title"]),
        description=d.get("description"),
        location=d.get("location"),
        meeting_link=d.get("meeting_link"),
        create_meet_link=bool(d.get("create_meet_link", False)),
        start_at=_to_utc_iso(d["start_at"]),
        end_at=_to_utc_iso(d["end_at"]),
        timezone=str(d.get("timezone") or "Asia/Kolkata"),
        status=BookingStatus(str(d["status"])),
        revision=int(d.get("revision") or 1),
        idempotency_key=d.get("idempotency_key"),
        task_id=d.get("task_id"),
        google_calendar_id=d.get("google_calendar_id"),
        google_event_id=d.get("google_event_id"),
        google_etag=d.get("google_etag"),
        calendar_write_owner_erp_id=d.get("calendar_write_owner_erp_id"),
        verification_status=str(d.get("verification_status") or "unverified"),  # type: ignore[arg-type]
        last_verified_at=_to_iso_str(d.get("last_verified_at")),
        expires_at=_to_iso_str(d.get("expires_at")),
        cancelled_at=_to_iso_str(d.get("cancelled_at")),
        cancellation_reason=d.get("cancellation_reason"),
        metadata=_parse_json_col(d.get("metadata"), {}),
        participants=participants,
        created_at=_to_iso_str(d.get("created_at")),
        updated_at=_to_iso_str(d.get("updated_at")),
    )


def _append_audit_in_conn(
    conn: Any,
    *,
    booking_id: str,
    actor_erp_id: str,
    action: str,
    from_status: Optional[str],
    to_status: Optional[str],
    revision: Optional[int],
    reason: Optional[str] = None,
    detail: Optional[dict[str, Any]] = None,
    now_iso: Optional[str] = None,
) -> None:
    conn.execute(
        """INSERT INTO gcal_appointment_audit_log (
            booking_id, actor_erp_id, action, from_status, to_status,
            revision, reason, detail, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            booking_id,
            actor_erp_id,
            action,
            from_status,
            to_status,
            revision,
            reason,
            json.dumps(detail or {}, default=str),
            now_iso or _now_iso(),
        ),
    )


def _load_appointment_in_conn(conn: Any, booking_id: str) -> AppointmentRecord:
    row = conn.execute(
        "SELECT * FROM gcal_appointments WHERE booking_id = ?",
        (booking_id,),
    ).fetchone()
    if not row:
        raise BookingNotFoundError(f"Booking '{booking_id}' not found.")
    p_rows = conn.execute(
        """SELECT * FROM gcal_appointment_participants
           WHERE booking_id = ?
           ORDER BY participant_role, participant_erp_id""",
        (booking_id,),
    ).fetchall()
    return _row_to_appointment(row, [_row_to_participant(r) for r in p_rows])


def _assert_actor_access(appt: AppointmentRecord, actor_erp_id: str, *, require_manager: bool = False) -> None:
    uid = str(actor_erp_id or "").strip()
    if not uid:
        raise BookingForbiddenError("Authenticated user identity required.")
    if require_manager:
        allowed = {appt.organizer_erp_id}
        if appt.host_erp_id:
            allowed.add(appt.host_erp_id)
        if uid not in allowed:
            raise BookingForbiddenError("Only the booking organizer or faculty host can perform this action.")
        return
    participant_ids = {p.participant_erp_id for p in appt.participants}
    if uid != appt.organizer_erp_id and uid != appt.host_erp_id and uid not in participant_ids:
        raise BookingForbiddenError("You do not have access to this booking.")


def create_appointment_record(
    *,
    booking_type: BookingType,
    organizer_erp_id: str,
    host_erp_id: Optional[str],
    title: str,
    start_at_iso: str,
    end_at_iso: str,
    timezone_str: str = "Asia/Kolkata",
    participants: list[dict[str, Any]],
    initial_status: BookingStatus = BookingStatus.PENDING_CONFIRMATION,
    description: Optional[str] = None,
    location: Optional[str] = None,
    create_meet_link: bool = False,
    idempotency_key: Optional[str] = None,
    task_id: Optional[str] = None,
    expires_at_iso: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> tuple[bool, AppointmentRecord]:
    """Atomically create a booking + participant rows with overlap & idempotency protection."""
    start_utc = _to_utc_iso(start_at_iso)
    end_utc = _to_utc_iso(end_at_iso)
    if start_utc >= end_utc:
        raise BookingStoreError("end_at must be strictly after start_at.")

    required_ids = [
        str(p["participant_erp_id"]).strip()
        for p in participants
        if bool(p.get("is_required", True))
    ]
    all_part_ids = [str(p["participant_erp_id"]).strip() for p in participants]
    now_iso = _now_iso()
    booking_id = f"bkg_{uuid.uuid4().hex[:16]}"
    exp_utc = _to_utc_iso(expires_at_iso) if expires_at_iso else (
        (_now_utc() + datetime.timedelta(hours=48)).isoformat()
    )

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        _acquire_participant_locks(conn, all_part_ids)
        _expire_due_in_conn(conn, now_iso)
        # Re-check idempotency *after* acquiring participant locks so two concurrent
        # requests with the same idempotency_key replay cleanly instead of racing
        # into _check_participant_overlaps -> 409 Conflict.
        if idempotency_key:
            existing = conn.execute(
                "SELECT booking_id FROM gcal_appointments WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing:
                rec = _load_appointment_in_conn(conn, str(existing["booking_id"]))
                _assert_actor_access(rec, organizer_erp_id)
                return False, rec

        if initial_status.value in _LOCKING_STATUSES:
            _check_participant_overlaps(conn, required_ids or all_part_ids, start_utc, end_utc)

        try:
            conn.execute(
                """INSERT INTO gcal_appointments (
                    booking_id, booking_type, organizer_erp_id, host_erp_id, title,
                    description, location, meeting_link, create_meet_link, start_at,
                    end_at, timezone, status, revision, idempotency_key, task_id,
                    verification_status, expires_at, metadata, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, 1, ?, ?, 'unverified', ?, ?, ?, ?)""",
                (
                    booking_id,
                    booking_type.value,
                    organizer_erp_id,
                    host_erp_id,
                    title.strip(),
                    description,
                    location,
                    bool(create_meet_link),
                    start_utc,
                    end_utc,
                    timezone_str,
                    initial_status.value,
                    idempotency_key,
                    task_id,
                    exp_utc,
                    json.dumps(metadata or {}, default=str),
                    now_iso,
                    now_iso,
                ),
            )
            for p in participants:
                pid = str(p["participant_erp_id"]).strip()
                prole = str(p.get("participant_role") or "required")
                rsvp = str(p.get("rsvp_status") or ("accepted" if pid == organizer_erp_id else "pending"))
                is_req = bool(p.get("is_required", prole != "optional"))
                conn.execute(
                    """INSERT INTO gcal_appointment_participants (
                        booking_id, participant_erp_id, participant_email, display_name,
                        participant_role, is_required, rsvp_status, start_at, end_at,
                        active_status, responded_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        booking_id,
                        pid,
                        p.get("participant_email"),
                        p.get("display_name"),
                        prole,
                        is_req,
                        rsvp,
                        start_utc,
                        end_utc,
                        initial_status.value,
                        now_iso if rsvp == "accepted" else None,
                        now_iso,
                        now_iso,
                    ),
                )
        except Exception as exc:
            if _is_pg_exclusion_violation(exc):
                raise BookingConflictError("Requested time conflicts with another active booking.") from exc
            if idempotency_key and ("unique" in str(exc).lower() or getattr(exc, "pgcode", None) == "23505"):
                existing = conn.execute(
                    "SELECT booking_id FROM gcal_appointments WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing:
                    rec = _load_appointment_in_conn(conn, str(existing["booking_id"]))
                    _assert_actor_access(rec, organizer_erp_id)
                    return False, rec
            raise

        _append_audit_in_conn(
            conn,
            booking_id=booking_id,
            actor_erp_id=organizer_erp_id,
            action="propose",
            from_status=None,
            to_status=initial_status.value,
            revision=1,
            detail={"booking_type": booking_type.value, "participants": all_part_ids},
            now_iso=now_iso,
        )
        created = _load_appointment_in_conn(conn, booking_id)
    return True, created


def _expire_due_in_conn(conn: Any, now_iso: str) -> int:
    """Close the requests nobody answered in time, which frees the time they held."""
    rows = conn.execute(
        """SELECT booking_id, status, revision FROM gcal_appointments
           WHERE status IN ('PROPOSED', 'PENDING_CONFIRMATION') AND expires_at IS NOT NULL AND expires_at <= ?""",
        (now_iso,),
    ).fetchall()
    for row in rows:
        cur = conn.execute(
            """UPDATE gcal_appointments SET status = 'EXPIRED', updated_at = ?
               WHERE booking_id = ? AND status IN ('PROPOSED', 'PENDING_CONFIRMATION')""",
            (now_iso, row["booking_id"]),
        )
        if cur.rowcount != 1:
            continue
        conn.execute(
            "UPDATE gcal_appointment_participants SET active_status = 'EXPIRED', updated_at = ? WHERE booking_id = ?",
            (now_iso, row["booking_id"]),
        )
        _append_audit_in_conn(
            conn,
            booking_id=str(row["booking_id"]),
            actor_erp_id="system",
            action="expire",
            from_status=str(row["status"]),
            to_status=BookingStatus.EXPIRED.value,
            revision=int(row["revision"]),
            now_iso=now_iso,
        )
    return len(rows)


def expire_due_bookings(now: Optional[datetime.datetime] = None) -> int:
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        return _expire_due_in_conn(conn, (now or _now_utc()).isoformat())


class StuckBooking(NamedTuple):
    """A booking whose change was started and never finished."""
    booking: AppointmentRecord
    intent: Optional[str]
    previous_status: BookingStatus
    wanted_start_at: str
    wanted_end_at: str
    since: datetime.datetime


def find_stuck_bookings(before: datetime.datetime, *, booking_id: Optional[str] = None) -> list[StuckBooking]:
    """Bookings that have been in CONFIRMING since `before`. A request takes seconds."""
    where, params = "status = 'CONFIRMING' AND updated_at <= ?", [before.isoformat()]
    if booking_id:
        where, params = where + " AND booking_id = ?", [*params, booking_id]
    found: list[StuckBooking] = []
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        rows = conn.execute(f"SELECT booking_id, updated_at FROM gcal_appointments WHERE {where} LIMIT 50", tuple(params)).fetchall()
        for row in rows:
            appt = _load_appointment_in_conn(conn, str(row["booking_id"]))
            begun = conn.execute(
                """SELECT from_status, detail FROM gcal_appointment_audit_log
                   WHERE booking_id = ? AND action = 'begin_confirming' ORDER BY id DESC LIMIT 1""",
                (appt.booking_id,),
            ).fetchone()
            held = next((p for p in appt.participants if p.active_status == BookingStatus.CONFIRMING), None)
            detail = _parse_json_col(begun["detail"], {}) if begun else {}
            found.append(StuckBooking(
                booking=appt,
                intent=detail.get("intent"),
                previous_status=BookingStatus(str(begun["from_status"])) if begun else BookingStatus.PENDING_CONFIRMATION,
                wanted_start_at=held.start_at if held else appt.start_at,
                wanted_end_at=held.end_at if held else appt.end_at,
                since=_parse_dt(row["updated_at"]) or before,
            ))
    return found


def record_response(
    booking_id: str, actor_erp_id: str, response: ParticipantRSVP, *, reason: Optional[str] = None,
) -> AppointmentRecord:
    """Store one participant's answer. Declining frees the time the booking held for them."""
    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        appt = _load_appointment_in_conn(conn, booking_id)
        if actor_erp_id not in {p.participant_erp_id for p in appt.participants}:
            raise BookingForbiddenError("You do not have access to this booking.")
        if appt.status not in (
            BookingStatus.PROPOSED, BookingStatus.PENDING_CONFIRMATION, BookingStatus.CONFIRMED, BookingStatus.RESCHEDULED,
        ):
            raise BookingStateError(f"You cannot answer a booking in status {appt.status.value}.")
        declined = response == ParticipantRSVP.DECLINED
        conn.execute(
            """UPDATE gcal_appointment_participants
               SET rsvp_status = ?, active_status = ?, responded_at = ?, updated_at = ?
               WHERE booking_id = ? AND participant_erp_id = ?""",
            (response.value, "CANCELLED" if declined else appt.status.value, now_iso, now_iso, booking_id, actor_erp_id),
        )
        _append_audit_in_conn(
            conn,
            booking_id=booking_id,
            actor_erp_id=actor_erp_id,
            action=response.value,
            from_status=appt.status.value,
            to_status=appt.status.value,
            revision=appt.revision,
            reason=reason,
            now_iso=now_iso,
        )
        return _load_appointment_in_conn(conn, booking_id)


def _attending(appt: AppointmentRecord, *, required: bool) -> list[str]:
    """The people whose time the booking holds. Someone who declined is not among them."""
    return [p.participant_erp_id for p in appt.participants
            if p.rsvp_status != ParticipantRSVP.DECLINED and (p.is_required or not required)]


def begin_booking_transition(
    booking_id: str,
    actor_erp_id: str,
    *,
    target_status: BookingStatus = BookingStatus.CONFIRMING,
    expected_revision: Optional[int] = None,
    new_start_at_iso: Optional[str] = None,
    new_end_at_iso: Optional[str] = None,
    require_manager: bool = True,
    intent: Optional[str] = None,
) -> AppointmentRecord:
    """Short atomic transaction claiming a booking slot before external Google Calendar HTTP calls."""
    now = _now_utc()
    now_iso = now.isoformat()
    expired_hit = False
    reserved: Optional[AppointmentRecord] = None
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        appt = _load_appointment_in_conn(conn, booking_id)
        _assert_actor_access(appt, actor_erp_id, require_manager=require_manager)

        exp_dt = _parse_dt(appt.expires_at)
        if exp_dt is not None and exp_dt <= now and appt.status in (BookingStatus.PROPOSED, BookingStatus.PENDING_CONFIRMATION):
            conn.execute(
                "UPDATE gcal_appointments SET status = 'EXPIRED', updated_at = ? WHERE booking_id = ?",
                (now_iso, booking_id),
            )
            conn.execute(
                "UPDATE gcal_appointment_participants SET active_status = 'EXPIRED', updated_at = ? WHERE booking_id = ?",
                (now_iso, booking_id),
            )
            _append_audit_in_conn(
                conn,
                booking_id=booking_id,
                actor_erp_id=actor_erp_id,
                action="expire",
                from_status=appt.status.value,
                to_status=BookingStatus.EXPIRED.value,
                revision=appt.revision,
                now_iso=now_iso,
            )
            expired_hit = True
        else:
            if expected_revision is not None and int(expected_revision) != appt.revision:
                raise BookingStateError(
                    f"Expected booking revision {expected_revision}, but current revision is {appt.revision}."
                )
            if appt.status == BookingStatus.CONFIRMING:
                raise BookingStateError("This booking is currently being confirmed by another request.")
            validate_booking_transition(appt.status, target_status)

            check_start = _to_utc_iso(new_start_at_iso) if new_start_at_iso else appt.start_at
            check_end = _to_utc_iso(new_end_at_iso) if new_end_at_iso else appt.end_at
            if check_start >= check_end:
                raise BookingStoreError("end_at must be strictly after start_at.")

            req_ids, all_ids = _attending(appt, required=True), _attending(appt, required=False)
            _acquire_participant_locks(conn, [p.participant_erp_id for p in appt.participants])
            _expire_due_in_conn(conn, now_iso)
            _check_participant_overlaps(
                conn,
                req_ids or all_ids,
                check_start,
                check_end,
                exclude_booking_id=booking_id,
            )

            cur = conn.execute(
                """UPDATE gcal_appointments
                   SET status = ?, updated_at = ?
                   WHERE booking_id = ? AND revision = ? AND status = ?""",
                (target_status.value, now_iso, booking_id, appt.revision, appt.status.value),
            )
            if cur.rowcount != 1:
                raise BookingStateError("Booking state changed concurrently.")
            try:
                conn.execute(
                    """UPDATE gcal_appointment_participants
                       SET active_status = ?, start_at = ?, end_at = ?, updated_at = ?
                       WHERE booking_id = ? AND rsvp_status <> 'declined'""",
                    (target_status.value, check_start, check_end, now_iso, booking_id),
                )
            except Exception as exc:
                if _is_pg_exclusion_violation(exc):
                    raise BookingConflictError("Time slot was claimed concurrently by another booking.") from exc
                raise

            _append_audit_in_conn(
                conn,
                booking_id=booking_id,
                actor_erp_id=actor_erp_id,
                action="begin_" + target_status.value.lower(),
                from_status=appt.status.value,
                to_status=target_status.value,
                revision=appt.revision,
                detail={"intent": intent} if intent else None,
                now_iso=now_iso,
            )
            reserved = _load_appointment_in_conn(conn, booking_id)

    if expired_hit or reserved is None:
        raise BookingStateError("This booking proposal has expired. Please request a fresh slot.")
    return reserved


def finalize_booking_state(
    booking_id: str,
    actor_erp_id: str,
    *,
    action: str,
    new_status: BookingStatus,
    expected_revision: Optional[int] = None,
    bump_revision: bool = True,
    start_at_iso: Optional[str] = None,
    end_at_iso: Optional[str] = None,
    location: Optional[str] = None,
    description: Optional[str] = None,
    title: Optional[str] = None,
    meeting_link: Optional[str] = None,
    google_calendar_id: Optional[str] = None,
    google_event_id: Optional[str] = None,
    google_etag: Optional[str] = None,
    write_owner_erp_id: Optional[str] = None,
    verification_status: Optional[str] = None,
    cancellation_reason: Optional[str] = None,
    actor_rsvp: Optional[ParticipantRSVP] = None,
    ask_again: bool = False,
    audit_detail: Optional[dict[str, Any]] = None,
) -> AppointmentRecord:
    """Finalize booking state, timestamps, Google refs, and participant locks after external execution."""
    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        appt = _load_appointment_in_conn(conn, booking_id)
        if expected_revision is not None and int(expected_revision) != appt.revision:
            raise BookingStateError(
                f"Expected booking revision {expected_revision}, current is {appt.revision}."
            )
        validate_booking_transition(appt.status, new_status)

        eff_start = _to_utc_iso(start_at_iso) if start_at_iso else appt.start_at
        eff_end = _to_utc_iso(end_at_iso) if end_at_iso else appt.end_at
        if eff_start >= eff_end:
            raise BookingStoreError("end_at must be strictly after start_at.")

        req_ids, all_ids = _attending(appt, required=True), _attending(appt, required=False)
        _acquire_participant_locks(conn, [p.participant_erp_id for p in appt.participants])
        if new_status.value in _LOCKING_STATUSES:
            _check_participant_overlaps(
                conn,
                req_ids or all_ids,
                eff_start,
                eff_end,
                exclude_booking_id=booking_id,
            )

        new_rev = appt.revision + 1 if bump_revision else appt.revision
        cancelled_at = now_iso if new_status == BookingStatus.CANCELLED else appt.cancelled_at
        eff_reason = cancellation_reason if cancellation_reason is not None else appt.cancellation_reason
        eff_verif = verification_status or appt.verification_status
        last_verified = now_iso if eff_verif == "verified" else appt.last_verified_at

        conn.execute(
            """UPDATE gcal_appointments
               SET status = ?,
                   revision = ?,
                   start_at = ?,
                   end_at = ?,
                   title = ?,
                   description = ?,
                   location = ?,
                   meeting_link = ?,
                   google_calendar_id = ?,
                   google_event_id = ?,
                   google_etag = ?,
                   calendar_write_owner_erp_id = ?,
                   verification_status = ?,
                   last_verified_at = ?,
                   cancelled_at = ?,
                   cancellation_reason = ?,
                   updated_at = ?
               WHERE booking_id = ?""",
            (
                new_status.value,
                new_rev,
                eff_start,
                eff_end,
                title if title is not None else appt.title,
                description if description is not None else appt.description,
                location if location is not None else appt.location,
                meeting_link if meeting_link is not None else appt.meeting_link,
                google_calendar_id if google_calendar_id is not None else appt.google_calendar_id,
                google_event_id if google_event_id is not None else appt.google_event_id,
                google_etag if google_etag is not None else appt.google_etag,
                write_owner_erp_id if write_owner_erp_id is not None else appt.calendar_write_owner_erp_id,
                eff_verif,
                last_verified,
                cancelled_at,
                eff_reason,
                now_iso,
                booking_id,
            ),
        )
        try:
            conn.execute(
                """UPDATE gcal_appointment_participants
                   SET start_at = ?, end_at = ?, active_status = ?, updated_at = ?
                   WHERE booking_id = ? AND rsvp_status <> 'declined'""",
                (eff_start, eff_end, new_status.value, now_iso, booking_id),
            )
        except Exception as exc:
            if _is_pg_exclusion_violation(exc):
                raise BookingConflictError("Requested time overlaps another active booking.") from exc
            raise

        if ask_again:
            conn.execute(
                """UPDATE gcal_appointment_participants
                   SET rsvp_status = 'pending', responded_at = NULL, updated_at = ?
                   WHERE booking_id = ? AND rsvp_status = 'accepted' AND participant_erp_id NOT IN (?, ?)""",
                (now_iso, booking_id, appt.organizer_erp_id, actor_erp_id),
            )
        if new_status == BookingStatus.CANCELLED:
            conn.execute(
                """UPDATE gcal_appointment_participants
                   SET rsvp_status = 'cancelled', updated_at = ?
                   WHERE booking_id = ?""",
                (now_iso, booking_id),
            )
        elif actor_rsvp is not None:
            conn.execute(
                """UPDATE gcal_appointment_participants
                   SET rsvp_status = ?, responded_at = ?, updated_at = ?
                   WHERE booking_id = ? AND participant_erp_id = ?""",
                (actor_rsvp.value, now_iso, now_iso, booking_id, actor_erp_id),
            )

        _append_audit_in_conn(
            conn,
            booking_id=booking_id,
            actor_erp_id=actor_erp_id,
            action=action,
            from_status=appt.status.value,
            to_status=new_status.value,
            revision=new_rev,
            reason=cancellation_reason,
            detail=audit_detail,
            now_iso=now_iso,
        )
        return _load_appointment_in_conn(conn, booking_id)


def get_appointment(booking_id: str, actor_erp_id: str) -> AppointmentRecord:
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        appt = _load_appointment_in_conn(conn, booking_id)
    _assert_actor_access(appt, actor_erp_id)
    return appt


def get_appointment_by_idempotency_key(idempotency_key: str, actor_erp_id: str) -> Optional[AppointmentRecord]:
    clean_key = str(idempotency_key or "").strip()
    if not clean_key:
        return None
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT booking_id FROM gcal_appointments WHERE idempotency_key = ?",
            (clean_key,),
        ).fetchone()
        if not row:
            return None
        appt = _load_appointment_in_conn(conn, str(row["booking_id"]))
    _assert_actor_access(appt, actor_erp_id)
    return appt


# What is still to come, soonest first, then what is over, latest first. A list
# cut at LIMIT in plain date order kept the oldest rows and hid the next ones.
_UPCOMING_FIRST = """CASE WHEN {t}end_at >= ? THEN 0 ELSE 1 END,
                CASE WHEN {t}end_at >= ? THEN {t}start_at END,
                {t}start_at DESC, {t}{id}"""
# One more than any page, so a caller can ask for limit + 1 to learn if more follow.
_MAX_ROWS = 201


def list_appointments_for_user(
    erp_id: str,
    *,
    status: Optional[BookingStatus] = None,
    booking_type: Optional[str] = None,
    starts_from: Optional[datetime.datetime] = None,
    starts_before: Optional[datetime.datetime] = None,
    limit: int = 50,
    offset: int = 0,
) -> list[AppointmentRecord]:
    uid = str(erp_id or "").strip()
    if not uid:
        return []
    safe_limit = max(1, min(int(limit), _MAX_ROWS))
    clauses = [
        """(a.organizer_erp_id = ? OR a.host_erp_id = ? OR EXISTS (
               SELECT 1 FROM gcal_appointment_participants p
               WHERE p.booking_id = a.booking_id AND p.participant_erp_id = ?
           ))"""
    ]
    params: list[Any] = [uid, uid, uid]
    if status is not None:
        clauses.append("a.status = ?")
        params.append(status.value)
    if booking_type:
        clauses.append("a.booking_type = ?")
        params.append(booking_type)
    if starts_from is not None:
        clauses.append("a.start_at >= ?")
        params.append(_to_utc_iso(starts_from))
    if starts_before is not None:
        clauses.append("a.start_at < ?")
        params.append(_to_utc_iso(starts_before))
    now_iso = _now_iso()
    params.extend((now_iso, now_iso, safe_limit, max(0, int(offset))))

    with token_vault._connect() as conn:
        _ensure_tables(conn)
        rows = conn.execute(
            f"""SELECT a.* FROM gcal_appointments a
                WHERE {' AND '.join(clauses)}
                ORDER BY {_UPCOMING_FIRST.format(t="a.", id="booking_id")}
                LIMIT ? OFFSET ?""",
            tuple(params),
        ).fetchall()
        if not rows:
            return []
        bids = [str(r["booking_id"]) for r in rows]
        ph = ", ".join(["?"] * len(bids))
        p_rows = conn.execute(
            f"""SELECT * FROM gcal_appointment_participants
                WHERE booking_id IN ({ph})
                ORDER BY participant_role, participant_erp_id""",
            tuple(bids),
        ).fetchall()

    by_bid: dict[str, list[BookingParticipantRecord]] = {}
    for pr in p_rows:
        rec = _row_to_participant(pr)
        by_bid.setdefault(rec.booking_id, []).append(rec)
    return [_row_to_appointment(r, by_bid.get(str(r["booking_id"]), [])) for r in rows]


def list_active_bookings_for_participants(
    participant_erp_ids: list[str],
    start_utc_iso: str,
    end_utc_iso: str,
    *,
    exclude_booking_id: Optional[str] = None,
) -> dict[str, list[dict[str, str]]]:
    """Return opaque active booking spans keyed by participant_erp_id (zero titles/descriptions)."""
    pids = sorted({str(p).strip() for p in participant_erp_ids if str(p).strip()})
    out: dict[str, list[dict[str, str]]] = {pid: [] for pid in pids}
    if not pids:
        return out

    start_utc = _to_utc_iso(start_utc_iso)
    end_utc = _to_utc_iso(end_utc_iso)
    ph_pids = ", ".join(["?"] * len(pids))
    ph_stat = ", ".join(["?"] * len(_LOCKING_STATUSES))
    now_iso = _now_iso()
    params: list[Any] = [*pids, *_LOCKING_STATUSES, end_utc, start_utc, now_iso]
    excl_sql = ""
    if exclude_booking_id:
        excl_sql = " AND p.booking_id <> ?"
        params.append(exclude_booking_id)

    with token_vault._connect() as conn:
        _ensure_tables(conn)
        # A request that ran out holds no time, also before it is closed.
        rows = conn.execute(
            f"""SELECT p.participant_erp_id, p.start_at, p.end_at, p.active_status
                FROM gcal_appointment_participants p
                JOIN gcal_appointments a ON a.booking_id = p.booking_id
                WHERE p.participant_erp_id IN ({ph_pids})
                  AND p.active_status IN ({ph_stat})
                  AND p.start_at < ?
                  AND p.end_at > ?
                  AND (a.status <> 'PENDING_CONFIRMATION' OR a.expires_at IS NULL OR a.expires_at > ?)
                  {excl_sql}
                ORDER BY p.start_at ASC""",
            tuple(params),
        ).fetchall()

    for r in rows:
        pid = str(r["participant_erp_id"])
        st_val = str(r["active_status"])
        state = "tentative" if st_val == BookingStatus.PENDING_CONFIRMATION.value else "busy"
        out.setdefault(pid, []).append({
            "start_utc": _to_utc_iso(r["start_at"]),
            "end_utc": _to_utc_iso(r["end_at"]),
            "availability_state": state,
        })
    return out


def list_booking_audit_log(booking_id: str, actor_erp_id: str) -> list[dict[str, Any]]:
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        appt = _load_appointment_in_conn(conn, booking_id)
        _assert_actor_access(appt, actor_erp_id)
        rows = conn.execute(
            """SELECT id, booking_id, actor_erp_id, action, from_status, to_status,
                      revision, reason, detail, created_at
               FROM gcal_appointment_audit_log
               WHERE booking_id = ?
               ORDER BY id ASC""",
            (booking_id,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["audit_id"] = str(d.get("id")) if d.get("id") is not None else None
        d["detail"] = _parse_json_col(d.get("detail"), {})
        d["created_at"] = _to_iso_str(d.get("created_at"))
        out.append(d)
    return out


def record_detail_sync(booking: AppointmentRecord, etag: Optional[str]) -> AppointmentRecord:
    """An older Google response cannot certify a newer revision."""
    with token_vault._connect(immediate=True) as conn:
        result = conn.execute(
            """UPDATE gcal_appointments SET google_etag = COALESCE(?, google_etag),
               verification_status = ?, last_verified_at = ?
               WHERE booking_id = ? AND revision = ? AND google_event_id = ?""",
            (etag, "verified" if etag else "failed", _now_iso() if etag else None,
             booking.booking_id, booking.revision, booking.google_event_id),
        )
        if result.rowcount != 1:
            raise BookingStateError("Booking changed during calendar sync. Refresh the booking.")
        return _load_appointment_in_conn(conn, booking.booking_id)


def update_appointment_details(
    booking_id: str,
    actor_erp_id: str,
    *,
    expected_revision: Optional[int] = None,
    title: Optional[str] = None,
    description: Optional[str] = None,
    location: Optional[str] = None,
    add_participants: Optional[list[dict[str, Any]]] = None,
    remove_participants: Optional[list[str]] = None,
) -> AppointmentRecord:
    """Update booking title/description/location/participants atomically with revision check."""
    now_iso = _now_iso()
    uid = str(actor_erp_id or "").strip()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT booking_id FROM gcal_appointments WHERE booking_id = ? FOR UPDATE", (booking_id,))
        appt = _load_appointment_in_conn(conn, booking_id)
        if appt.status == BookingStatus.CONFIRMING:
            raise BookingStateError("A booking change is already in progress.")
        _assert_actor_access(appt, uid)
        if uid not in (appt.organizer_erp_id, appt.host_erp_id):
            raise BookingForbiddenError("Only the organizer or host can modify booking details.")
        if appt.status in (BookingStatus.CANCELLED, BookingStatus.COMPLETED, BookingStatus.EXPIRED):
            raise BookingStateError(f"Cannot modify a booking in status {appt.status.value}.")
        if expected_revision is not None and int(expected_revision) != appt.revision:
            raise BookingStateError(f"Expected booking revision {expected_revision}, current is {appt.revision}.")

        add_list = [p for p in (add_participants or []) if isinstance(p, dict) and str(p.get("erp_id") or "").strip()]
        rm_ids = {str(x).strip() for x in (remove_participants or []) if str(x).strip()}
        rm_ids.discard(appt.organizer_erp_id)
        if appt.host_erp_id:
            rm_ids.discard(appt.host_erp_id)

        lock_ids = sorted({
            *[p.participant_erp_id for p in appt.participants],
            *[str(p["erp_id"]).strip() for p in add_list],
        })
        _acquire_participant_locks(conn, lock_ids)

        existing_ids = {p.participant_erp_id for p in appt.participants}
        # Their time is not taken without their word, and the meeting is already agreed.
        new_faculty = [str(p["erp_id"]).strip() for p in add_list
                       if p.get("needs_acceptance") and str(p["erp_id"]).strip() not in existing_ids]
        if new_faculty and appt.status not in (BookingStatus.PROPOSED, BookingStatus.PENDING_CONFIRMATION):
            raise BookingStateError(
                "A faculty member can only be added before a meeting is confirmed. Please send a new request."
            )
        new_required_ids = [
            str(p["erp_id"]).strip()
            for p in add_list
            if str(p["erp_id"]).strip() not in existing_ids and bool(p.get("required", True))
        ]
        if new_required_ids and appt.status.value in _LOCKING_STATUSES:
            _check_participant_overlaps(conn, new_required_ids, appt.start_at, appt.end_at, exclude_booking_id=booking_id)

        new_rev = appt.revision + 1
        conn.execute(
            """UPDATE gcal_appointments
               SET title = ?, description = ?, location = ?, metadata = ?, revision = ?, updated_at = ?,
                   verification_status = CASE WHEN google_event_id IS NULL THEN verification_status ELSE 'unverified' END
               WHERE booking_id = ?""",
            (
                title if title is not None else appt.title,
                description if description is not None else appt.description,
                location if location is not None else appt.location,
                json.dumps({**appt.metadata, "acceptance_needed": [
                    *appt.metadata.get("acceptance_needed", []), *new_faculty]} if new_faculty else appt.metadata, default=str),
                new_rev,
                now_iso,
                booking_id,
            ),
        )
        for rid in rm_ids:
            conn.execute(
                "DELETE FROM gcal_appointment_participants WHERE booking_id = ? AND participant_erp_id = ?",
                (booking_id, rid),
            )
        for p in add_list:
            pid = str(p["erp_id"]).strip()
            if pid in existing_ids:
                continue
            existing_ids.add(pid)
            req_flag = bool(p.get("required", True))
            p_role = "required" if req_flag else "optional"
            try:
                conn.execute(
                    """INSERT INTO gcal_appointment_participants (
                        booking_id, participant_erp_id, participant_email, display_name,
                        participant_role, is_required, rsvp_status, start_at, end_at,
                        active_status, responded_at, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, NULL, ?, ?)""",
                    (
                        booking_id,
                        pid,
                        p.get("email"),
                        p.get("display_name") or p.get("full_name") or pid,
                        p_role,
                        bool(req_flag),
                        appt.start_at,
                        appt.end_at,
                        appt.status.value,
                        now_iso,
                        now_iso,
                    ),
                )
            except Exception as exc:
                if _is_pg_exclusion_violation(exc):
                    raise BookingConflictError(f"Added participant {pid} has a conflicting booking.") from exc
                raise

        _append_audit_in_conn(
            conn,
            booking_id=booking_id,
            actor_erp_id=uid,
            action="details_updated",
            from_status=appt.status.value,
            to_status=appt.status.value,
            revision=new_rev,
            detail={
                "updated_fields": [k for k, v in (("title", title), ("description", description), ("location", location)) if v is not None],
                "added": [str(p["erp_id"]) for p in add_list],
                "removed": sorted(rm_ids),
            },
            now_iso=now_iso,
        )
        return _load_appointment_in_conn(conn, booking_id)


# ── Shared University Events CRUD ────────────────────────────────────────────


def _shared_event_fields(row: Any) -> dict[str, Any]:
    d = dict(row)
    return {
        "event_id": str(d["event_id"]),
        "title": str(d["title"]),
        "description": d.get("description"),
        "event_type": d["event_type"],
        "visibility_scope": d["visibility_scope"],
        "department": d.get("department"),
        "target_year": int(d["target_year"]) if d.get("target_year") is not None else None,
        "target_sem": int(d["target_sem"]) if d.get("target_sem") is not None else None,
        "target_sec": d.get("target_sec"),
        "organizer_erp_id": str(d["organizer_erp_id"]),
        "organizer_name": d.get("organizer_name"),
        "location": d.get("location"),
        "meeting_link": d.get("meeting_link"),
        "start_at": _to_utc_iso(d["start_at"]),
        "end_at": _to_utc_iso(d["end_at"]),
        "timezone": str(d.get("timezone") or "Asia/Kolkata"),
        "max_participants": int(d["max_participants"]) if d.get("max_participants") is not None else None,
        "status": d["status"],
        "google_event_id": d.get("google_event_id"),
        "metadata": _parse_json_col(d.get("metadata"), {}),
        "created_at": _to_iso_str(d.get("created_at")),
        "updated_at": _to_iso_str(d.get("updated_at")),
    }


def _row_to_shared_event(
    row: Any,
    *,
    going_count: int = 0,
    interested_count: int = 0,
    my_rsvp: Optional[str] = None,
    for_repair: bool = False,
) -> SharedEventRecord:
    """`for_repair` takes a row as it is, so that its organizer can correct or cancel it."""
    build = SharedEventRecord.model_construct if for_repair else SharedEventRecord
    return build(
        **_shared_event_fields(row),
        going_count=going_count,
        interested_count=interested_count,
        my_rsvp=my_rsvp,  # type: ignore[arg-type]
    )


def create_shared_event_record(event: SharedEventRecord) -> SharedEventRecord:
    now_iso = _now_iso()
    start_utc = _to_utc_iso(event.start_at)
    end_utc = _to_utc_iso(event.end_at)
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        conn.execute(
            """INSERT INTO gcal_shared_events (
                event_id, title, description, event_type, visibility_scope,
                department, target_year, target_sem, target_sec,
                organizer_erp_id, organizer_name, location, meeting_link,
                start_at, end_at, timezone, max_participants, status,
                google_event_id, metadata, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                event.event_id,
                event.title,
                event.description,
                event.event_type,
                event.visibility_scope,
                event.department,
                event.target_year,
                event.target_sem,
                event.target_sec,
                event.organizer_erp_id,
                event.organizer_name,
                event.location,
                event.meeting_link,
                start_utc,
                end_utc,
                event.timezone,
                event.max_participants,
                event.status,
                event.google_event_id,
                json.dumps(event.metadata or {}, default=str),
                now_iso,
                now_iso,
            ),
        )
        row = conn.execute(
            "SELECT * FROM gcal_shared_events WHERE event_id = ?",
            (event.event_id,),
        ).fetchone()
    return _row_to_shared_event(row)


def get_shared_event_record(
    event_id: str, *, viewer_erp_id: Optional[str] = None, for_repair: bool = False,
) -> SharedEventRecord:
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT * FROM gcal_shared_events WHERE event_id = ?",
            (event_id,),
        ).fetchone()
        if not row:
            raise BookingNotFoundError(f"Shared event '{event_id}' not found.")
        rsvps = conn.execute(
            "SELECT erp_id, rsvp_status FROM gcal_shared_event_rsvps WHERE event_id = ?",
            (event_id,),
        ).fetchall()
    going = sum(1 for r in rsvps if r["rsvp_status"] == "going")
    interested = sum(1 for r in rsvps if r["rsvp_status"] == "interested")
    my_rsvp = next((str(r["rsvp_status"]) for r in rsvps if viewer_erp_id and str(r["erp_id"]) == viewer_erp_id), None)
    return _row_to_shared_event(
        row, going_count=going, interested_count=interested, my_rsvp=my_rsvp, for_repair=for_repair,
    )


def list_shared_event_records(
    *,
    viewer_erp_id: Optional[str] = None,
    include_cancelled: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> list[SharedEventRecord]:
    safe_limit = max(1, min(int(limit), _MAX_ROWS))
    now_iso = _now_iso()
    where = "" if include_cancelled else "WHERE status <> 'CANCELLED'"
    with token_vault._connect() as conn:
        _ensure_tables(conn)
        rows = conn.execute(
            f"""SELECT * FROM gcal_shared_events {where}
                ORDER BY {_UPCOMING_FIRST.format(t="", id="event_id")}
                LIMIT ? OFFSET ?""",
            (now_iso, now_iso, safe_limit, max(0, int(offset))),
        ).fetchall()
        if not rows:
            return []
        eids = [str(r["event_id"]) for r in rows]
        ph = ", ".join(["?"] * len(eids))
        rsvp_rows = conn.execute(
            f"SELECT event_id, erp_id, rsvp_status FROM gcal_shared_event_rsvps WHERE event_id IN ({ph})",
            tuple(eids),
        ).fetchall()

    counts: dict[str, dict[str, Any]] = {eid: {"going": 0, "interested": 0, "mine": None} for eid in eids}
    for rr in rsvp_rows:
        eid = str(rr["event_id"])
        st = str(rr["rsvp_status"])
        if st == "going":
            counts[eid]["going"] += 1
        elif st == "interested":
            counts[eid]["interested"] += 1
        if viewer_erp_id and str(rr["erp_id"]) == viewer_erp_id:
            counts[eid]["mine"] = st

    events = []
    for r in rows:
        eid = str(r["event_id"])
        try:
            events.append(
                _row_to_shared_event(
                    r,
                    going_count=counts[eid]["going"],
                    interested_count=counts[eid]["interested"],
                    my_rsvp=counts[eid]["mine"],
                )
            )
        except ValueError as exc:
            # One event that cannot be read must not take the others with it.
            logger.warning("Left out shared event %s, which cannot be read: %s", eid, type(exc).__name__)
    return events


def update_shared_event_record(event_id: str, updates: dict[str, Any]) -> SharedEventRecord:
    now_iso = _now_iso()
    allowed = {
        "title",
        "description",
        "event_type",
        "visibility_scope",
        "department",
        "target_year",
        "target_sem",
        "target_sec",
        "location",
        "meeting_link",
        "start_at",
        "end_at",
        "timezone",
        "max_participants",
        "status",
        "google_event_id",
        "metadata",
    }
    clean = {k: v for k, v in updates.items() if k in allowed}
    if "start_at" in clean and clean["start_at"] is not None:
        clean["start_at"] = _to_utc_iso(clean["start_at"])
    if "end_at" in clean and clean["end_at"] is not None:
        clean["end_at"] = _to_utc_iso(clean["end_at"])

    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        existing = conn.execute("SELECT * FROM gcal_shared_events WHERE event_id = ?", (event_id,)).fetchone()
        if not existing:
            raise BookingNotFoundError(f"Shared event '{event_id}' not found.")
        clean = _checked_shared_event_changes(_shared_event_fields(existing), clean)
        if clean:
            set_sql = ", ".join(f"{col} = ?" for col in clean)
            vals = [*clean.values(), now_iso, event_id]
            conn.execute(
                f"UPDATE gcal_shared_events SET {set_sql}, updated_at = ? WHERE event_id = ?",
                tuple(vals),
            )
    return get_shared_event_record(event_id, for_repair=True)


def _checked_shared_event_changes(existing: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """The changes in the form the table takes. Raises before anything is written if the event would not be valid."""
    try:
        checked = SharedEventRecord.model_validate({**existing, **changes}).model_dump(mode="json")
        clean = {field: checked[field] for field in changes}
    except ValidationError as exc:
        # An older mistake in another field does not stop this change, such as cancelling the event.
        if any(not error["loc"] or error["loc"][0] in changes for error in exc.errors()):
            raise
        clean = dict(changes)
    if "metadata" in clean:
        clean["metadata"] = json.dumps(clean["metadata"], default=str)
    return clean


def upsert_shared_event_rsvp(
    event_id: str,
    erp_id: str,
    rsvp_status: str,
    *,
    max_participants: Optional[int] = None,
    google_event_id: Optional[str] = None,
) -> SharedEventRSVP:
    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_tables(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"shared_rsvp:{event_id}",))
        ev_row = conn.execute(
            "SELECT status, max_participants FROM gcal_shared_events WHERE event_id = ?",
            (event_id,),
        ).fetchone()
        if not ev_row:
            raise BookingNotFoundError(f"Shared event '{event_id}' not found.")
        if ev_row["status"] == "CANCELLED":
            raise BookingStateError("Cannot RSVP to a cancelled event.")

        cap = max_participants if max_participants is not None else ev_row["max_participants"]
        if rsvp_status == "going" and cap is not None:
            going_rows = conn.execute(
                "SELECT erp_id FROM gcal_shared_event_rsvps WHERE event_id = ? AND rsvp_status = 'going'",
                (event_id,),
            ).fetchall()
            going_ids = {str(r["erp_id"]) for r in going_rows}
            if erp_id not in going_ids and len(going_ids) >= int(cap):
                raise BookingConflictError("This event has reached its maximum participant capacity.")

        conn.execute(
            """INSERT INTO gcal_shared_event_rsvps (event_id, erp_id, rsvp_status, google_event_id, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT (event_id, erp_id) DO UPDATE SET
                   rsvp_status = EXCLUDED.rsvp_status,
                   google_event_id = COALESCE(EXCLUDED.google_event_id, gcal_shared_event_rsvps.google_event_id),
                   updated_at = EXCLUDED.updated_at""",
            (event_id, erp_id, rsvp_status, google_event_id, now_iso),
        )
        row = conn.execute(
            "SELECT * FROM gcal_shared_event_rsvps WHERE event_id = ? AND erp_id = ?",
            (event_id, erp_id),
        ).fetchone()
    d = dict(row)
    return SharedEventRSVP(
        event_id=str(d["event_id"]),
        erp_id=str(d["erp_id"]),
        rsvp_status=d["rsvp_status"],
        google_event_id=d.get("google_event_id"),
        updated_at=_to_iso_str(d.get("updated_at")),
    )
