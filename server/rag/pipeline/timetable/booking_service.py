"""Multi-user booking orchestration & verified Google Calendar execution (Features A, B, C, H, J).

Implements:
  - `propose_booking`: resolves participant identities, enforces booking policies
    (allowed types, duration bounds, notice window, horizon, access control), runs
    pre-proposal conflict detection, and stores an idempotent `PROPOSED` or
    `PENDING_CONFIRMATION` (default — `auto_confirm_office_hours=False`) booking.
  - `confirm_booking`: enforces faculty approval where required, re-checks conflicts,
    claims a short DB `CONFIRMING` slot reservation (never holding DB connections across
    external HTTP calls), executes Google Calendar creation + `verify_single_event`,
    rolls back cleanly to `FAILED` on Google write/verification mismatch so the booking
    remains retryable without double-booking, writes audit logs, and dispatches verified
    participant notifications.
  - `reschedule_booking`: validates revision + notice/horizon policy + conflicts on the
    new slot, acquires short DB lock, patches/verifies on Google Calendar, updates
    participant lock intervals on success or restores previous state on failure.
  - `cancel_booking`: enforces `cancellation_cutoff_minutes` policy unless overridden by
    faculty/host/admin, deletes Google Calendar event (best-effort/tracked), frees
    participant slot locks (`CANCELLED`), and notifies participants.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any, Optional
from zoneinfo import ZoneInfo

from .. import feature_switches
from ..google_calendar import audit_log, writer
from . import (
    availability_service,
    booking_store,
    context_retriever,
    directory_service,
    notification_coordinator,
    service,
    slot_engine,
)
from .booking_schemas import (
    AppointmentRecord,
    BookingParticipantInput,
    BookingParticipantRecord,
    BookingPolicy,
    BookingStatus,
    BookingType,
    DirectoryParticipant,
    ParticipantRSVP,
    ParticipantRole,
)

logger = logging.getLogger("aura.timetable.booking_service")

_DEFAULT_TZ = "Asia/Kolkata"


class BookingExecutionError(booking_store.BookingStoreError):
    """Raised when Google Calendar execution or post-write verification fails."""

    def __init__(
        self,
        message: str,
        *,
        booking: Optional[AppointmentRecord] = None,
        reason: str = "calendar_execution_failed",
        status_code: int = 502,
    ) -> None:
        super().__init__(message, status_code=status_code)
        self.booking = booking
        self.reason = reason


def _now_utc(now: Optional[datetime.datetime] = None) -> datetime.datetime:
    if now is None:
        return datetime.datetime.now(datetime.timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=datetime.timezone.utc)
    return now.astimezone(datetime.timezone.utc)


def _parse_utc(raw: str, fallback_tz: str = _DEFAULT_TZ) -> datetime.datetime:
    cleaned = str(raw or "").strip()
    if not cleaned:
        raise booking_store.BookingStoreError("Timestamp is required.")
    try:
        dt = datetime.datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise booking_store.BookingStoreError(f"Invalid ISO datetime '{raw}'.") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(fallback_tz))
    return dt.astimezone(datetime.timezone.utc)


def _actor_erp_and_role(identity: Any) -> tuple[str, str]:
    uid = str(service.field(identity, "erp_id") or "").strip()
    role = str(service.field(identity, "role") or "student").strip().lower()
    if not uid or role == "guest":
        raise booking_store.BookingForbiddenError("Authenticated student, faculty, or admin account required.")
    return uid, role


def _to_directory_participant(identity: Any, uid: str, role: str) -> DirectoryParticipant:
    email = service.field(identity, "email")
    name = (
        service.field(identity, "full_name")
        or service.field(identity, "name")
        or service.field(identity, "display_name")
        or uid
    )
    dept = service.field(identity, "dept") or service.field(identity, "department")
    return DirectoryParticipant(
        erp_id=uid,
        role=role if role in ("student", "faculty", "admin") else "student",
        display_name=str(name),
        email=str(email).strip().lower() if email else None,
        department=str(dept).strip() if dept else None,
    )


def _matches_explicit_faculty_rule(
    host_erp_id: Optional[str],
    start_utc: datetime.datetime,
    tz_name: str,
) -> bool:
    """True when `start_utc` falls inside an active explicit faculty availability rule."""
    if not host_erp_id:
        return False
    rules = booking_store.list_faculty_rules(host_erp_id, active_only=True)
    if not rules:
        return False
    tz = ZoneInfo(tz_name or _DEFAULT_TZ)
    local_start = start_utc.astimezone(tz)
    local_date = local_start.date().isoformat()
    local_dow = local_start.weekday()
    local_hhmm = local_start.strftime("%H:%M")
    for rule in rules:
        if rule.rule_kind == "unavailable_block":
            continue
        if rule.effective_from and local_date < rule.effective_from:
            continue
        if rule.effective_until and local_date > rule.effective_until:
            continue
        if rule.rule_kind == "one_time_available":
            if rule.specific_date != local_date:
                continue
        elif rule.rule_kind == "recurring_office_hours":
            if rule.day_of_week != local_dow:
                continue
        else:
            continue
        if rule.start_time <= local_hhmm < rule.end_time:
            return True
    return False


def _resolve_effective_policy(
    booking_type: BookingType,
    *,
    host_erp_id: Optional[str],
    host_department: Optional[str],
    start_utc: datetime.datetime,
) -> BookingPolicy:
    policy = booking_store.get_effective_policy(
        faculty_erp_id=host_erp_id,
        department=host_department,
    )
    if not host_erp_id:
        return policy

    rules = booking_store.list_faculty_rules(host_erp_id, active_only=True)
    if not rules:
        return policy

    tz = ZoneInfo(policy.timezone or _DEFAULT_TZ)
    local_start = start_utc.astimezone(tz)
    local_date = local_start.date().isoformat()
    local_dow = local_start.weekday()
    local_hhmm = local_start.strftime("%H:%M")

    # Apply faculty rule overrides if the slot starts inside an active availability rule.
    updates: dict[str, Any] = {}
    for rule in rules:
        if rule.rule_kind == "unavailable_block":
            continue
        if rule.effective_from and local_date < rule.effective_from:
            continue
        if rule.effective_until and local_date > rule.effective_until:
            continue
        if rule.rule_kind == "one_time_available":
            if rule.specific_date != local_date:
                continue
        elif rule.rule_kind == "recurring_office_hours":
            if rule.day_of_week != local_dow:
                continue
        else:
            continue
        if not (rule.start_time <= local_hhmm < rule.end_time):
            continue

        if rule.min_notice_minutes is not None:
            updates["min_notice_minutes"] = int(rule.min_notice_minutes)
        if rule.max_horizon_days is not None:
            updates["max_horizon_days"] = int(rule.max_horizon_days)
        if rule.buffer_minutes is not None:
            updates["buffer_minutes"] = int(rule.buffer_minutes)
        if booking_type == BookingType.OFFICE_HOURS and rule.auto_confirm_office_hours:
            updates["auto_confirm_office_hours"] = True
        break

    if updates:
        return policy.model_copy(update=updates)
    return policy


def _validate_policy_window(
    policy: BookingPolicy,
    booking_type: BookingType,
    start_utc: datetime.datetime,
    end_utc: datetime.datetime,
    now_utc: datetime.datetime,
    *,
    matched_explicit_rule: bool = False,
) -> None:
    if end_utc <= start_utc:
        raise booking_store.BookingStoreError("end_at must be strictly after start_at.")

    if booking_type not in policy.allowed_booking_types:
        raise booking_store.BookingForbiddenError(
            f"Booking type '{booking_type.value}' is not enabled by the active booking policy."
        )

    duration_min = int((end_utc - start_utc).total_seconds() // 60)
    if duration_min < policy.min_duration_minutes or duration_min > policy.max_duration_minutes:
        raise booking_store.BookingStoreError(
            f"Requested duration ({duration_min} min) must be between "
            f"{policy.min_duration_minutes} and {policy.max_duration_minutes} minutes."
        )

    earliest = now_utc + datetime.timedelta(minutes=policy.min_notice_minutes)
    if start_utc < earliest:
        raise booking_store.BookingStoreError(
            f"Bookings require at least {policy.min_notice_minutes} minutes advance notice."
        )

    latest = now_utc + datetime.timedelta(days=policy.max_horizon_days)
    if start_utc > latest:
        raise booking_store.BookingStoreError(
            f"Bookings cannot be scheduled more than {policy.max_horizon_days} days in advance."
        )

    if not matched_explicit_rule:
        tz_name = policy.timezone or _DEFAULT_TZ
        if not availability_service._within_working_hours(start_utc, end_utc, tz_name, policy):
            days_str = ", ".join(d.upper() for d in policy.working_days)
            raise booking_store.BookingStoreError(
                f"Requested slot falls outside configured booking policy working days ({days_str}) "
                f"and hours ({policy.work_start_hhmm}–{policy.work_end_hhmm} {tz_name})."
            )


def _has_non_self_google_conflict(
    part: DirectoryParticipant,
    *,
    win_start: datetime.datetime,
    win_end: datetime.datetime,
    holidays: list[str],
    exclude_booking_id: Optional[str],
    allow_tentative: bool,
    exclude_google_event_id: str,
) -> bool:
    """Verify whether a participant conflict remains after excluding this booking's own Google event."""
    local_avail = availability_service.get_participant_availability(
        part,
        win_start,
        win_end,
        include_google_calendar=False,
        holidays=holidays,
        exclude_booking_id=exclude_booking_id,
    )
    for span in local_avail.busy_spans:
        sp_start = _parse_utc(span.start_utc)
        sp_end = _parse_utc(span.end_utc)
        if sp_start < win_end and win_start < sp_end:
            if span.availability_state == "tentative" and allow_tentative:
                continue
            return True

    res = availability_service.reader.list_events_in_range(part.erp_id, win_start, win_end)
    if str(res.get("status") or "").lower() != "ok":
        return True  # Fail closed when full event listing is unavailable.

    tz = ZoneInfo(_DEFAULT_TZ)
    for ev in res.get("events") or []:
        if str(ev.get("id") or "") == exclude_google_event_id:
            continue
        if str(ev.get("status") or "").lower() == "cancelled":
            continue
        if str(ev.get("transparency") or "").lower() == "transparent":
            continue
        ev_span = slot_engine._parse_event_span(ev, tz, win_start.astimezone(tz), win_end.astimezone(tz))
        if ev_span is None:
            continue
        ev_s_utc = ev_span[0].astimezone(datetime.timezone.utc)
        ev_e_utc = ev_span[1].astimezone(datetime.timezone.utc)
        if ev_s_utc < win_end and win_start < ev_e_utc:
            return True
    return False


def _check_slot_conflicts(
    participants: list[DirectoryParticipant],
    *,
    start_utc: datetime.datetime,
    end_utc: datetime.datetime,
    buffer_minutes: int,
    include_google_calendar: bool,
    exclude_booking_id: Optional[str] = None,
    allow_tentative: bool = False,
    exclude_google_event_id: Optional[str] = None,
    exclude_google_owner_erp_id: Optional[str] = None,
) -> tuple[list[str], list[str]]:
    """Verify timetable, active booking, and Google Calendar freeBusy availability.

    Returns `(warnings, conflicting_erp_ids)`. Raises `BookingConflictError` on hard conflict.
    """
    buf = datetime.timedelta(minutes=max(0, int(buffer_minutes)))
    win_start = start_utc - buf
    win_end = end_utc + buf
    holidays = context_retriever.parse_academic_holidays()

    warnings: list[str] = []
    conflicts: list[str] = []

    for part in participants:
        avail = availability_service.get_participant_availability(
            part,
            win_start,
            win_end,
            include_google_calendar=include_google_calendar,
            holidays=holidays,
            exclude_booking_id=exclude_booking_id,
        )
        for w in avail.warnings:
            if w not in warnings:
                warnings.append(w)

        has_conflict = False
        for span in avail.busy_spans:
            sp_start = _parse_utc(span.start_utc)
            sp_end = _parse_utc(span.end_utc)
            if sp_start < win_end and win_start < sp_end:
                if span.availability_state == "tentative" and allow_tentative:
                    continue
                has_conflict = True
                break

        if (
            has_conflict
            and include_google_calendar
            and exclude_google_event_id
            and (not exclude_google_owner_erp_id or part.erp_id == exclude_google_owner_erp_id)
        ):
            has_conflict = _has_non_self_google_conflict(
                part,
                win_start=win_start,
                win_end=win_end,
                holidays=holidays,
                exclude_booking_id=exclude_booking_id,
                allow_tentative=allow_tentative,
                exclude_google_event_id=exclude_google_event_id,
            )

        if has_conflict:
            conflicts.append(part.erp_id)

    if conflicts:
        joined = ", ".join(sorted(set(conflicts)))
        raise booking_store.BookingConflictError(
            f"Requested window conflicts with existing schedule/busy time for: {joined}."
        )
    return warnings, []


def _format_google_attendees(booking: AppointmentRecord) -> list[dict[str, Any]]:
    attendees: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in booking.participants:
        email = (p.participant_email or "").strip().lower()
        if not email or email in seen or p.rsvp_status == ParticipantRSVP.DECLINED:
            continue
        seen.add(email)
        attendees.append(
            {
                "email": email,
                "displayName": p.display_name or p.participant_erp_id,
                "optional": not p.is_required,
            }
        )
    return attendees


def _verify_google_event_match(
    write_owner_erp_id: str,
    *,
    calendar_id: str,
    google_event_id: str,
    expected_start_utc: datetime.datetime,
    expected_end_utc: datetime.datetime,
) -> tuple[bool, Optional[dict[str, Any]], str]:
    verified = writer.verify_single_event(
        write_owner_erp_id,
        calendar_id=calendar_id or "primary",
        event_id=google_event_id,
    )
    if not isinstance(verified, dict):
        return False, None, "Google Calendar verification returned no matching active event."

    v_start_raw = str(verified.get("start") or "").strip()
    v_end_raw = str(verified.get("end") or "").strip()
    if not v_start_raw or not v_end_raw:
        return True, verified, ""

    try:
        v_start = _parse_utc(v_start_raw)
        v_end = _parse_utc(v_end_raw)
    except booking_store.BookingStoreError:
        return False, verified, "Verified Google Calendar event returned unparseable timestamps."

    if abs((v_start - expected_start_utc).total_seconds()) > 60 or abs((v_end - expected_end_utc).total_seconds()) > 60:
        return (
            False,
            verified,
            f"Verified Google Calendar event times ({v_start_raw}..{v_end_raw}) do not match booking.",
        )
    return True, verified, ""


def _resolve_participant_entries(
    requester_identity: Any,
    *,
    organizer_part: DirectoryParticipant,
    host_part: Optional[DirectoryParticipant],
    participant_queries: list[str] | list[BookingParticipantInput] | None,
) -> tuple[list[DirectoryParticipant], list[dict[str, Any]]]:
    """Resolve and deduplicate participants into DirectoryParticipants and DB row dicts."""
    resolved_map: dict[str, DirectoryParticipant] = {organizer_part.erp_id: organizer_part}
    meta_map: dict[str, dict[str, Any]] = {
        organizer_part.erp_id: {
            "participant_role": ParticipantRole.ORGANIZER.value,
            "is_required": True,
            "rsvp_status": ParticipantRSVP.ACCEPTED.value,
        }
    }

    if host_part and host_part.erp_id != organizer_part.erp_id:
        resolved_map[host_part.erp_id] = host_part
        meta_map[host_part.erp_id] = {
            "participant_role": ParticipantRole.HOST.value,
            "is_required": True,
            "rsvp_status": ParticipantRSVP.PENDING.value,
        }

    for item in participant_queries or []:
        if isinstance(item, BookingParticipantInput):
            query = item.participant_erp_id
            prole = item.participant_role
            is_req = bool(item.is_required and prole != ParticipantRole.OPTIONAL)
        elif isinstance(item, dict):
            query = str(item.get("participant_erp_id") or item.get("query") or "").strip()
            raw_role = str(item.get("participant_role") or "required").lower()
            prole = ParticipantRole(raw_role) if raw_role in {r.value for r in ParticipantRole} else ParticipantRole.REQUIRED
            is_req = bool(item.get("is_required", prole != ParticipantRole.OPTIONAL))
        else:
            query = str(item).strip()
            prole = ParticipantRole.REQUIRED
            is_req = True

        if not query or item is None:
            raise ValueError("Each participant needs an identifier.")
        dp = directory_service.resolve_participant(query, requester_identity=requester_identity)
        if dp.erp_id not in resolved_map:
            resolved_map[dp.erp_id] = dp
            meta_map[dp.erp_id] = {
                "participant_role": prole.value,
                "is_required": is_req,
                "rsvp_status": ParticipantRSVP.PENDING.value,
            }

    # Backfill missing emails for organizer/participants from directory when possible
    all_parts: list[DirectoryParticipant] = []
    db_rows: list[dict[str, Any]] = []
    for pid, dp in resolved_map.items():
        enriched = dp
        if not enriched.email:
            try:
                looked = directory_service.resolve_participant(pid, requester_identity=requester_identity)
                if looked.email:
                    enriched = looked
            except directory_service.DirectoryError:
                pass
        all_parts.append(enriched)
        meta = meta_map[pid]
        db_rows.append(
            {
                "participant_erp_id": enriched.erp_id,
                "participant_email": enriched.email,
                "display_name": enriched.display_name,
                "participant_role": meta["participant_role"],
                "is_required": meta["is_required"],
                "rsvp_status": meta["rsvp_status"],
            }
        )

    return all_parts, db_rows


def propose_booking(
    requester_identity: Any,
    *,
    booking_type: BookingType | str = BookingType.FACULTY_APPOINTMENT,
    title: str,
    start_at_iso: str,
    end_at_iso: str,
    host_query: Optional[str] = None,
    participants: Optional[list[Any]] = None,
    timezone_str: str = _DEFAULT_TZ,
    description: Optional[str] = None,
    location: Optional[str] = None,
    create_meet_link: bool = False,
    idempotency_key: Optional[str] = None,
    task_id: Optional[str] = None,
    proposal_only: bool = False,
    check_google_conflicts: bool = True,
    sync_to_google_if_auto_confirmed: bool = True,
    allow_tentative: bool = False,
    metadata: Optional[dict[str, Any]] = None,
    now: Optional[datetime.datetime] = None,
) -> AppointmentRecord:
    """Validate, conflict-check, and persist a new booking proposal or pending request."""
    uid, role = _actor_erp_and_role(requester_identity)
    from .booking_schemas import _validate_tz
    timezone_str = _validate_tz(timezone_str)
    btype = booking_type if isinstance(booking_type, BookingType) else BookingType(str(booking_type).lower())

    if idempotency_key:
        existing_idem = booking_store.get_appointment_by_idempotency_key(idempotency_key, uid)
        if existing_idem is not None:
            return existing_idem

    if not feature_switches.is_on("bookings"):
        raise booking_store.BookingForbiddenError(feature_switches.FEATURES["bookings"].paused)

    now_utc = _now_utc(now)
    start_utc = _parse_utc(start_at_iso, timezone_str)
    end_utc = _parse_utc(end_at_iso, timezone_str)
    clean_title = str(title or "").strip()
    if not clean_title:
        raise booking_store.BookingStoreError("Booking title is required.")

    organizer_part = _to_directory_participant(requester_identity, uid, role)
    try:
        organizer_dir = directory_service.resolve_participant(uid, requester_identity=requester_identity)
        if organizer_dir.email and not organizer_part.email:
            organizer_part = organizer_dir
    except directory_service.DirectoryError:
        pass

    host_part: Optional[DirectoryParticipant] = None
    if host_query:
        resolved_host = directory_service.resolve_faculty(
            host_query,
            requester_identity=requester_identity,
            allow_ambiguous=False,
        )
        assert isinstance(resolved_host, DirectoryParticipant)
        host_part = resolved_host

    if btype in (BookingType.FACULTY_APPOINTMENT, BookingType.OFFICE_HOURS, BookingType.ADVISING):
        if host_part is None:
            if role in ("faculty", "admin"):
                host_part = organizer_part
            else:
                raise booking_store.BookingStoreError(
                    f"host_query (faculty ERP ID, initials, or name) is required for {btype.value}."
                )
        if host_part.erp_id != uid and role == "student":
            ok, msg = directory_service.verify_relationship_or_availability_access(
                requester_identity, host_part.erp_id
            )
            if not ok:
                raise booking_store.BookingForbiddenError(msg)

    policy = _resolve_effective_policy(
        btype,
        host_erp_id=host_part.erp_id if host_part else None,
        host_department=host_part.department if host_part else organizer_part.department,
        start_utc=start_utc,
    )
    matched_rule = _matches_explicit_faculty_rule(
        host_part.erp_id if host_part else None, start_utc, policy.timezone or _DEFAULT_TZ
    )
    _validate_policy_window(
        policy, btype, start_utc, end_utc, now_utc, matched_explicit_rule=matched_rule
    )

    resolved_parts, db_participants = _resolve_participant_entries(
        requester_identity,
        organizer_part=organizer_part,
        host_part=host_part,
        participant_queries=participants,
    )
    req_parts = [
        p
        for p in resolved_parts
        if any(row["participant_erp_id"] == p.erp_id and row["is_required"] for row in db_participants)
    ]

    # A student cannot take a professor's time by inviting them as a participant.
    acceptance_needed: list[str] = []
    if role == "student":
        for part in resolved_parts:
            if part.role != "faculty" or part.erp_id == uid or (host_part and part.erp_id == host_part.erp_id):
                continue
            ok, msg = directory_service.verify_relationship_or_availability_access(requester_identity, part.erp_id)
            if not ok:
                raise booking_store.BookingForbiddenError(msg)
            acceptance_needed.append(part.erp_id)

    try:
        conflict_warnings, _ = _check_slot_conflicts(
            req_parts or resolved_parts,
            start_utc=start_utc,
            end_utc=end_utc,
            buffer_minutes=policy.buffer_minutes,
            include_google_calendar=check_google_conflicts,
            allow_tentative=allow_tentative,
        )
    except booking_store.BookingConflictError:
        if idempotency_key:
            existing_idem = booking_store.get_appointment_by_idempotency_key(idempotency_key, uid)
            if existing_idem is not None:
                return existing_idem
        raise

    # Default auto_confirm_office_hours is False; only auto-confirm if explicitly enabled
    # AND caller did not request proposal_only.
    auto_confirm = (
        not proposal_only
        and btype == BookingType.OFFICE_HOURS
        and bool(policy.auto_confirm_office_hours)
        and not acceptance_needed
    )
    initial_status = BookingStatus.PROPOSED if proposal_only else BookingStatus.PENDING_CONFIRMATION

    merged_meta = dict(metadata or {})
    merged_meta["policy_scope"] = policy.policy_scope
    merged_meta["buffer_minutes"] = policy.buffer_minutes
    if conflict_warnings:
        merged_meta["warnings"] = conflict_warnings
    merged_meta["acceptance_needed"] = acceptance_needed

    created, record = booking_store.create_appointment_record(
        booking_type=btype,
        organizer_erp_id=uid,
        host_erp_id=host_part.erp_id if host_part else None,
        title=clean_title,
        start_at_iso=start_utc.isoformat(),
        end_at_iso=end_utc.isoformat(),
        timezone_str=timezone_str or policy.timezone,
        participants=db_participants,
        initial_status=initial_status,
        description=description,
        location=location,
        create_meet_link=create_meet_link,
        idempotency_key=idempotency_key,
        task_id=task_id,
        metadata=merged_meta,
    )
    if conflict_warnings and not record.warnings:
        record = record.model_copy(update={"warnings": conflict_warnings})

    if created:
        audit_log.log_action(
            uid,
            "booking_proposed",
            "ok",
            detail={
                "booking_id": record.booking_id,
                "booking_type": btype.value,
                "status": record.status.value,
                "host_erp_id": record.host_erp_id,
            },
        )
        notification_coordinator.notify_booking_participants(
            record,
            actor_erp_id=uid,
            event_kind="booking_requested" if initial_status == BookingStatus.PENDING_CONFIRMATION else "booking_proposed",
            title=f"Meeting request: {record.title}",
            body=(
                f"{organizer_part.display_name} requested '{record.title}' "
                f"({start_utc.astimezone(ZoneInfo(record.timezone)).strftime('%a %d %b, %H:%M')})."
            ),
            severity="info",
            now=now_utc,
        )

    if created and auto_confirm:
        confirm_actor_identity = requester_identity
        if host_part and host_part.erp_id != uid:
            confirm_actor_identity = {
                "erp_id": host_part.erp_id,
                "role": host_part.role,
                "email": host_part.email,
                "name": host_part.display_name,
            }
        return confirm_booking(
            confirm_actor_identity,
            record.booking_id,
            expected_revision=record.revision,
            sync_to_google=sync_to_google_if_auto_confirmed,
            check_google_conflicts=False,
            now=now_utc,
        )

    return record


def waiting_for(booking: AppointmentRecord) -> list[BookingParticipantRecord]:
    """The faculty members who still have to agree to give this booking their time."""
    needed = set(booking.metadata.get("acceptance_needed") or [])
    if booking.host_erp_id and booking.host_erp_id != booking.organizer_erp_id:
        if booking_store.get_effective_policy(faculty_erp_id=booking.host_erp_id).require_faculty_approval:
            needed.add(booking.host_erp_id)
    return [p for p in booking.participants
            if p.participant_erp_id in needed and p.rsvp_status != ParticipantRSVP.ACCEPTED]


def _agreed_with(booking: AppointmentRecord, uid: str) -> list[BookingParticipantRecord]:
    """The faculty members, other than `uid`, whose agreement this booking rests on."""
    ids = {booking.host_erp_id, *(booking.metadata.get("acceptance_needed") or [])} - {uid, booking.organizer_erp_id}
    return [p for p in booking.participants
            if p.participant_erp_id in ids and p.rsvp_status != ParticipantRSVP.DECLINED]


def _names(people: list[BookingParticipantRecord]) -> str:
    return ", ".join(p.display_name or p.participant_erp_id for p in people)


def actions_for(booking: AppointmentRecord, uid: str) -> list[str]:
    """What this person can do with the booking, for the buttons on its card."""
    if booking.status not in (
        BookingStatus.PROPOSED, BookingStatus.PENDING_CONFIRMATION, BookingStatus.CONFIRMED, BookingStatus.RESCHEDULED,
    ):
        return []
    pending = booking.status in (BookingStatus.PROPOSED, BookingStatus.PENDING_CONFIRMATION)
    manages = uid in (booking.organizer_erp_id, booking.host_erp_id)
    mine = next((p for p in booking.participants if p.participant_erp_id == uid), None)
    actions = []
    if pending:
        open_ids = {p.participant_erp_id for p in waiting_for(booking)}
        if uid in open_ids or (manages and not open_ids):
            actions.append("confirm")
    if manages:
        actions += ["reschedule", "cancel"]
    elif mine and mine.rsvp_status != ParticipantRSVP.DECLINED:
        actions.append("decline")
    return actions


def _load_for_change(booking_id: str, uid: str, now_utc: datetime.datetime) -> AppointmentRecord:
    current = booking_store.get_appointment(booking_id, uid)
    if current.status == BookingStatus.CONFIRMING and recover_stuck_bookings(now=now_utc, booking_id=booking_id):
        current = booking_store.get_appointment(booking_id, uid)
    return current


_STUCK_AFTER = datetime.timedelta(minutes=10)
_GIVE_UP_AFTER = datetime.timedelta(days=1)


def recover_stuck_bookings(*, now: Optional[datetime.datetime] = None, booking_id: Optional[str] = None) -> int:
    """Finish or undo the changes that stopped halfway, for example when the server restarted."""
    now_utc = _now_utc(now)
    settled = 0
    for stuck in booking_store.find_stuck_bookings(now_utc - _STUCK_AFTER, booking_id=booking_id):
        try:
            settled += _settle(stuck, now_utc)
        except Exception:
            logger.warning("Could not settle booking %s", stuck.booking.booking_id, exc_info=True)
    return settled


def _settle(stuck: booking_store.StuckBooking, now_utc: datetime.datetime) -> bool:
    booking = stuck.booking
    owner, event_id = booking.calendar_write_owner_erp_id, booking.google_event_id
    calendar_id = booking.google_calendar_id or "primary"
    result: dict[str, Any] = {"new_status": stuck.previous_status, "bump_revision": False}
    if stuck.intent == "cancel":
        if owner and event_id:
            try:
                writer.delete_single_event(owner, calendar_id=calendar_id, event_id=event_id, send_updates="all")
            except Exception:
                if now_utc - stuck.since < _GIVE_UP_AFTER:
                    return False
        result = {"new_status": BookingStatus.CANCELLED}
    elif stuck.intent == "reschedule" and owner and event_id:
        # The calendar shows whether the new time got there.
        try:
            moved, _, _ = _verify_google_event_match(
                owner, calendar_id=calendar_id, google_event_id=event_id,
                expected_start_utc=_parse_utc(stuck.wanted_start_at), expected_end_utc=_parse_utc(stuck.wanted_end_at),
            )
        except Exception:
            if now_utc - stuck.since < _GIVE_UP_AFTER:
                return False
            moved = False
        if moved:
            result = {"new_status": BookingStatus.RESCHEDULED, "start_at_iso": stuck.wanted_start_at,
                      "end_at_iso": stuck.wanted_end_at, "verification_status": "verified"}
    booking_store.finalize_booking_state(
        booking.booking_id, "system", action="recovered", expected_revision=booking.revision,
        audit_detail={"intent": stuck.intent}, **result,
    )
    return True


def decline_booking(
    actor_identity: Any,
    booking_id: str,
    *,
    reason: Optional[str] = None,
    now: Optional[datetime.datetime] = None,
) -> AppointmentRecord:
    """Leave a meeting someone else set up. The person's time is free again."""
    uid, _ = _actor_erp_and_role(actor_identity)
    now_utc = _now_utc(now)
    current = _load_for_change(booking_id, uid, now_utc)
    if uid in (current.organizer_erp_id, current.host_erp_id):
        raise booking_store.BookingStateError("This is your meeting. Please cancel it instead.")
    name = next((p.display_name or uid for p in current.participants if p.participant_erp_id == uid), uid)
    was_needed = uid in {p.participant_erp_id for p in waiting_for(current)}
    declined = booking_store.record_response(booking_id, uid, ParticipantRSVP.DECLINED, reason=reason)

    warnings: list[str] = []
    if was_needed and declined.status in (BookingStatus.PROPOSED, BookingStatus.PENDING_CONFIRMATION):
        # The request was for this person's time, so nobody else's is held for it any longer.
        declined = booking_store.finalize_booking_state(
            booking_id, uid, action="cancel", new_status=BookingStatus.CANCELLED,
            cancellation_reason=reason or f"{name} declined.",
        )
    elif declined.google_event_id and declined.calendar_write_owner_erp_id:
        try:
            writer.patch_single_event(
                declined.calendar_write_owner_erp_id,
                calendar_id=declined.google_calendar_id or "primary",
                event_id=declined.google_event_id,
                attendees=_format_google_attendees(declined),
                send_updates="all",
            )
        except Exception as exc:
            logger.warning("Google Calendar attendees not updated for %s: %s", booking_id, str(exc)[:200])
            warnings.append("You are no longer in this meeting, but Google Calendar may still show it.")
    audit_log.log_action(uid, "booking_declined", "ok", detail={"booking_id": booking_id})
    notification_coordinator.notify_booking_participants(
        declined,
        actor_erp_id=uid,
        event_kind=f"booking_declined_{uid}",
        title=f"Declined: {declined.title}",
        body=f"{name} declined '{declined.title}'." + (f" Reason: {reason}" if reason else ""),
        severity="warning",
        now=now_utc,
    )
    return declined.model_copy(update={"warnings": warnings}) if warnings else declined


def confirm_booking(
    actor_identity: Any,
    booking_id: str,
    *,
    expected_revision: Optional[int] = None,
    sync_to_google: bool = True,
    check_google_conflicts: bool = True,
    create_meet_link: Optional[bool] = None,
    location: Optional[str] = None,
    notes: Optional[str] = None,
    allow_tentative: bool = False,
    now: Optional[datetime.datetime] = None,
) -> AppointmentRecord:
    """Approve & confirm a booking with short DB locking and verified Google Calendar write."""
    uid, role = _actor_erp_and_role(actor_identity)
    now_utc = _now_utc(now)
    current = _load_for_change(booking_id, uid, now_utc)
    policy = booking_store.get_effective_policy(faculty_erp_id=current.host_erp_id)

    unanswered = waiting_for(current)
    still_open = [p for p in unanswered if p.participant_erp_id != uid]
    is_approver = len(still_open) < len(unanswered)
    if still_open and is_approver:
        # One of several professors agreed. The meeting is confirmed when the last one does.
        accepted = booking_store.record_response(booking_id, uid, ParticipantRSVP.ACCEPTED)
        return accepted.model_copy(update={"warnings": [f"Still waiting for {_names(still_open)}."]})
    if still_open and role != "admin":
        if current.host_erp_id in {p.participant_erp_id for p in still_open}:
            raise booking_store.BookingForbiddenError(
                "Faculty host approval is required to confirm this appointment."
            )
        raise booking_store.BookingForbiddenError(f"{_names(still_open)} has to accept this meeting first.")

    start_utc = _parse_utc(current.start_at, current.timezone)
    end_utc = _parse_utc(current.end_at, current.timezone)

    # Fresh pre-confirm availability check before locking
    req_parts = [
        DirectoryParticipant(
            erp_id=p.participant_erp_id,
            role="faculty" if p.participant_erp_id == current.host_erp_id else "student",
            display_name=p.display_name or p.participant_erp_id,
            email=p.participant_email,
        )
        for p in current.participants
        if p.is_required and p.rsvp_status != ParticipantRSVP.DECLINED
    ]
    pre_warnings, _ = _check_slot_conflicts(
        req_parts,
        start_utc=start_utc,
        end_utc=end_utc,
        buffer_minutes=policy.buffer_minutes,
        include_google_calendar=check_google_conflicts,
        exclude_booking_id=current.booking_id,
        allow_tentative=allow_tentative,
        exclude_google_event_id=current.google_event_id,
        exclude_google_owner_erp_id=current.calendar_write_owner_erp_id or current.host_erp_id or current.organizer_erp_id,
    )

    reserved = booking_store.begin_booking_transition(
        current.booking_id,
        uid,
        target_status=BookingStatus.CONFIRMING,
        expected_revision=expected_revision,
        require_manager=(role != "admin" and not is_approver),
        intent="confirm",
    )

    want_meet = current.create_meet_link if create_meet_link is None else bool(create_meet_link)
    eff_location = location if location is not None else current.location
    eff_description = notes if notes is not None else current.description
    actor_rsvp = ParticipantRSVP.ACCEPTED if uid in {p.participant_erp_id for p in reserved.participants} else None

    if not sync_to_google:
        finalized = booking_store.finalize_booking_state(
            reserved.booking_id,
            uid,
            action="confirm_local",
            new_status=BookingStatus.CONFIRMED,
            location=eff_location,
            description=eff_description,
            verification_status="local_only",
            actor_rsvp=actor_rsvp,
            audit_detail={"sync_to_google": False},
        )
        if pre_warnings:
            finalized = finalized.model_copy(update={"warnings": pre_warnings})
        audit_log.log_action(uid, "booking_confirmed_local", "ok", detail={"booking_id": finalized.booking_id})
        notification_coordinator.notify_booking_participants(
            finalized,
            actor_erp_id=uid,
            event_kind="booking_confirmed",
            title=f"Confirmed: {finalized.title}",
            body=f"Your booking '{finalized.title}' is confirmed.",
            severity="success",
            now=now_utc,
        )
        return finalized

    auth = writer.authorize_booking_write_owner(reserved.organizer_erp_id, host_erp_id=reserved.host_erp_id)
    if not auth.get("authorized") or not auth.get("write_owner_erp_id"):
        failed = booking_store.finalize_booking_state(
            reserved.booking_id,
            uid,
            action="confirm_failed_no_scope",
            new_status=BookingStatus.FAILED,
            bump_revision=False,
            verification_status="failed",
            audit_detail={"reason": auth.get("reason") or "no_write_scope"},
        )
        raise BookingExecutionError(
            str(auth.get("note") or "Google Calendar write scope (calendar.events) is required to confirm."),
            booking=failed,
            reason="no_write_scope",
            status_code=409,
        )

    write_owner = str(auth["write_owner_erp_id"])
    attendees = _format_google_attendees(reserved)
    aura_action_id = f"booking_{reserved.booking_id}_rev{reserved.revision}"
    created_gid: Optional[str] = reserved.google_event_id
    created_cal: str = reserved.google_calendar_id or "primary"
    created_etag: Optional[str] = reserved.google_etag
    meet_link: Optional[str] = reserved.meeting_link

    try:
        if created_gid:
            # Retry after previous creation where verification failed or timed out
            ok, verified_ev, verify_err = _verify_google_event_match(
                write_owner,
                calendar_id=created_cal,
                google_event_id=created_gid,
                expected_start_utc=start_utc,
                expected_end_utc=end_utc,
            )
            if ok and verified_ev is not None:
                created_etag = verified_ev.get("etag") or created_etag
                meet_link = verified_ev.get("hangout_link") or meet_link
            else:
                res = writer.create_single_event(
                    write_owner,
                    calendar_id=created_cal,
                    summary=reserved.title,
                    start_iso=start_utc.isoformat(),
                    end_iso=end_utc.isoformat(),
                    timezone_str=reserved.timezone,
                    description=eff_description,
                    location=eff_location,
                    aura_task_id=reserved.task_id,
                    aura_action_id=aura_action_id,
                    aura_kind=reserved.booking_type.value,
                    attendees=attendees,
                    send_updates="all" if attendees else None,
                    create_meet_link=want_meet,
                )
                created_gid = res.get("id") or res.get("event_id")
                created_cal = res.get("calendar_id") or created_cal
                created_etag = res.get("etag")
                meet_link = res.get("hangout_link") or meet_link
                ok, _, verify_err = _verify_google_event_match(
                    write_owner,
                    calendar_id=created_cal,
                    google_event_id=str(created_gid or ""),
                    expected_start_utc=start_utc,
                    expected_end_utc=end_utc,
                )
        else:
            res = writer.create_single_event(
                write_owner,
                calendar_id="primary",
                summary=reserved.title,
                start_iso=start_utc.isoformat(),
                end_iso=end_utc.isoformat(),
                timezone_str=reserved.timezone,
                description=eff_description,
                location=eff_location,
                aura_task_id=reserved.task_id,
                aura_action_id=aura_action_id,
                aura_kind=reserved.booking_type.value,
                attendees=attendees,
                send_updates="all" if attendees else None,
                create_meet_link=want_meet,
            )
            created_gid = res.get("id") or res.get("event_id")
            created_cal = res.get("calendar_id") or "primary"
            created_etag = res.get("etag")
            meet_link = res.get("hangout_link") or meet_link
            if not created_gid:
                raise writer.CalendarWriteError("Google Calendar did not return an event ID.")
            ok, verified_ev, verify_err = _verify_google_event_match(
                write_owner,
                calendar_id=created_cal,
                google_event_id=str(created_gid),
                expected_start_utc=start_utc,
                expected_end_utc=end_utc,
            )
            if ok and isinstance(verified_ev, dict):
                meet_link = verified_ev.get("hangout_link") or meet_link
                created_etag = verified_ev.get("etag") or created_etag

        if not ok:
            failed = booking_store.finalize_booking_state(
                reserved.booking_id,
                uid,
                action="confirm_verification_mismatch",
                new_status=BookingStatus.FAILED,
                bump_revision=False,
                google_calendar_id=created_cal,
                google_event_id=created_gid,
                google_etag=created_etag,
                meeting_link=meet_link,
                write_owner_erp_id=write_owner,
                verification_status="mismatch",
                audit_detail={"error": verify_err},
            )
            audit_log.log_action(
                uid,
                "booking_confirm_verify_failed",
                "error",
                detail={"booking_id": failed.booking_id, "error": verify_err},
            )
            raise BookingExecutionError(
                verify_err or "Google Calendar post-write verification failed.",
                booking=failed,
                reason="verification_mismatch",
            )

    except BookingExecutionError:
        raise
    except Exception as exc:
        err_msg = str(exc)[:300] or exc.__class__.__name__
        failed = booking_store.finalize_booking_state(
            reserved.booking_id,
            uid,
            action="confirm_google_failed",
            new_status=BookingStatus.FAILED,
            bump_revision=False,
            google_calendar_id=created_cal if created_gid else None,
            google_event_id=created_gid,
            google_etag=created_etag,
            meeting_link=meet_link,
            write_owner_erp_id=write_owner,
            verification_status="failed",
            audit_detail={"error": err_msg},
        )
        audit_log.log_action(
            uid,
            "booking_confirm_failed",
            "error",
            detail={"booking_id": failed.booking_id, "error": err_msg},
        )
        notification_coordinator.notify_user(
            uid,
            kind="booking_confirm_failed",
            severity="warning",
            title=f"Booking confirmation failed: {reserved.title}",
            body=f"Could not finalize '{reserved.title}' on Google Calendar: {err_msg}",
            booking_id=failed.booking_id,
            idempotency_key=f"bkgfail:{failed.booking_id}:rev{failed.revision}",
            now=now_utc,
        )
        raise BookingExecutionError(
            f"Google Calendar write failed: {err_msg}",
            booking=failed,
            reason="google_write_failed",
        ) from exc

    finalized = booking_store.finalize_booking_state(
        reserved.booking_id,
        uid,
        action="confirm_verified",
        new_status=BookingStatus.CONFIRMED,
        location=eff_location,
        description=eff_description,
        meeting_link=meet_link,
        google_calendar_id=created_cal,
        google_event_id=created_gid,
        google_etag=created_etag,
        write_owner_erp_id=write_owner,
        verification_status="verified",
        actor_rsvp=actor_rsvp,
        audit_detail={
            "write_owner_erp_id": write_owner,
            "google_event_id": created_gid,
            "meet_link_created": bool(meet_link),
        },
    )
    if auth.get("note"):
        pre_warnings = [*pre_warnings, str(auth["note"])]
    if pre_warnings:
        finalized = finalized.model_copy(update={"warnings": pre_warnings})

    audit_log.log_action(
        uid,
        "booking_confirmed",
        "ok",
        detail={"booking_id": finalized.booking_id, "google_event_id": created_gid},
    )
    notification_coordinator.notify_booking_participants(
        finalized,
        actor_erp_id=uid,
        event_kind="booking_confirmed",
        title=f"Confirmed: {finalized.title}",
        body=(
            f"'{finalized.title}' is confirmed for "
            f"{start_utc.astimezone(ZoneInfo(finalized.timezone)).strftime('%a %d %b, %H:%M')}."
        ),
        severity="success",
        extra_payload={"meeting_link": meet_link} if meet_link else None,
        now=now_utc,
    )
    return finalized


def edit_booking(booking_id: str, uid: str, *, expected_revision=None, **changes) -> AppointmentRecord:
    """Propagate edits to the existing event and notify the affected people."""
    before = booking_store.get_appointment(booking_id, uid)
    booking = booking_store.update_appointment_details(
        booking_id, uid, expected_revision=before.revision if expected_revision is None else expected_revision,
        **changes,
    )
    sync_error = None
    if booking.google_event_id:
        owner = booking.calendar_write_owner_erp_id
        try:
            if not owner:
                raise booking_store.BookingStateError("Missing calendar owner.")
            event = writer.patch_single_event(
                owner, calendar_id=booking.google_calendar_id or "primary",
                event_id=booking.google_event_id, expected_etag=booking.google_etag,
                summary=booking.title, description=booking.description or "", location=booking.location or "",
                attendees=_format_google_attendees(booking) if changes.get("add_participants") or changes.get("remove_participants") else None,
                send_updates="all",
            )
            if event.get("id") != booking.google_event_id or not event.get("etag"):
                raise ValueError("Calendar did not acknowledge the booking edit.")
        except Exception as exc:
            booking = booking_store.record_detail_sync(booking, None)
            sync_error = exc
        else:
            booking = booking_store.record_detail_sync(booking, event["etag"])

    notification_coordinator.notify_booking_participants(
        booking, actor_erp_id=uid, event_kind="booking_updated",
        title="Booking updated", body=f"Details changed for {booking.title}. Check the booking for updates.",
    )
    removed = {p.participant_erp_id for p in before.participants} - {p.participant_erp_id for p in booking.participants}
    for recipient in removed - {uid}:
        notification_coordinator.notify_user(
            recipient, kind="booking_removed", title="Booking participation changed",
            body="You were removed from a meeting. Please check your schedule.",
            idempotency_key=f"removed:{booking_id}:{booking.revision}:{recipient}",
        )
    if sync_error:
        raise BookingExecutionError(
            "Booking saved in AURA, but Google Calendar did not confirm the change. Check the event before retrying.",
            booking=booking, reason="edit_sync_failed",
        ) from sync_error
    return booking


def reschedule_booking(
    actor_identity: Any,
    booking_id: str,
    *,
    new_start_at_iso: str,
    new_end_at_iso: str,
    expected_revision: Optional[int] = None,
    location: Optional[str] = None,
    notes: Optional[str] = None,
    reason: Optional[str] = None,
    sync_to_google: bool = True,
    check_google_conflicts: bool = True,
    allow_tentative: bool = False,
    now: Optional[datetime.datetime] = None,
) -> AppointmentRecord:
    """Reschedule an active booking with fresh conflict check, short lock, and Google Calendar patch."""
    uid, role = _actor_erp_and_role(actor_identity)
    now_utc = _now_utc(now)
    current = _load_for_change(booking_id, uid, now_utc)
    if role == "student" and current.status in (BookingStatus.CONFIRMED, BookingStatus.RESCHEDULED) and _agreed_with(current, uid):
        raise booking_store.BookingForbiddenError(
            f"{_names(_agreed_with(current, uid))} agreed to this time. Please send a new request for the other time, "
            "and cancel this meeting once the new one is approved."
        )

    if current.status not in (
        BookingStatus.PROPOSED,
        BookingStatus.PENDING_CONFIRMATION,
        BookingStatus.CONFIRMED,
        BookingStatus.RESCHEDULED,
    ):
        raise booking_store.BookingStateError(
            f"Bookings in status {current.status.value} cannot be rescheduled."
        )

    new_start_utc = _parse_utc(new_start_at_iso, current.timezone)
    new_end_utc = _parse_utc(new_end_at_iso, current.timezone)
    policy = _resolve_effective_policy(
        current.booking_type,
        host_erp_id=current.host_erp_id,
        host_department=None,
        start_utc=new_start_utc,
    )
    _validate_policy_window(policy, current.booking_type, new_start_utc, new_end_utc, now_utc)

    req_parts = [
        DirectoryParticipant(
            erp_id=p.participant_erp_id,
            role="faculty" if p.participant_erp_id == current.host_erp_id else "student",
            display_name=p.display_name or p.participant_erp_id,
            email=p.participant_email,
        )
        for p in current.participants
        if p.is_required and p.rsvp_status != ParticipantRSVP.DECLINED
    ]
    _check_slot_conflicts(
        req_parts,
        start_utc=new_start_utc,
        end_utc=new_end_utc,
        buffer_minutes=policy.buffer_minutes,
        include_google_calendar=check_google_conflicts,
        exclude_booking_id=current.booking_id,
        allow_tentative=allow_tentative,
        exclude_google_event_id=current.google_event_id,
        exclude_google_owner_erp_id=current.calendar_write_owner_erp_id or current.host_erp_id or current.organizer_erp_id,
    )

    was_pending_unconfirmed = current.status in (BookingStatus.PROPOSED, BookingStatus.PENDING_CONFIRMATION)
    reserved = booking_store.begin_booking_transition(
        current.booking_id,
        uid,
        target_status=BookingStatus.CONFIRMING,
        expected_revision=expected_revision,
        new_start_at_iso=new_start_utc.isoformat(),
        new_end_at_iso=new_end_utc.isoformat(),
        require_manager=(role != "admin"),
        intent="reschedule",
    )

    eff_location = location if location is not None else reserved.location
    eff_description = notes if notes is not None else reserved.description

    if was_pending_unconfirmed or not sync_to_google or not reserved.google_event_id:
        next_status = BookingStatus.PENDING_CONFIRMATION if was_pending_unconfirmed else BookingStatus.RESCHEDULED
        verif = "unverified" if was_pending_unconfirmed else ("local_only" if not sync_to_google else reserved.verification_status)
        finalized = booking_store.finalize_booking_state(
            reserved.booking_id,
            uid,
            action="reschedule_local",
            new_status=next_status,
            start_at_iso=new_start_utc.isoformat(),
            end_at_iso=new_end_utc.isoformat(),
            location=eff_location,
            description=eff_description,
            verification_status=verif,
            ask_again=was_pending_unconfirmed,  # Whoever agreed did so for the old time.
            audit_detail={"reason": reason, "sync_to_google": sync_to_google},
        )
        audit_log.log_action(uid, "booking_rescheduled", "ok", detail={"booking_id": finalized.booking_id})
        notification_coordinator.notify_booking_participants(
            finalized,
            actor_erp_id=uid,
            event_kind="booking_rescheduled",
            title=f"Rescheduled: {finalized.title}",
            body=(
                f"'{finalized.title}' moved to "
                f"{new_start_utc.astimezone(ZoneInfo(finalized.timezone)).strftime('%a %d %b, %H:%M')}."
            ),
            severity="info",
            now=now_utc,
        )
        return finalized

    write_owner = reserved.calendar_write_owner_erp_id
    if not write_owner:
        auth = writer.authorize_booking_write_owner(reserved.organizer_erp_id, host_erp_id=reserved.host_erp_id)
        write_owner = auth.get("write_owner_erp_id")

    if not write_owner:
        restored = booking_store.finalize_booking_state(
            reserved.booking_id,
            uid,
            action="reschedule_failed_no_scope",
            new_status=current.status,
            bump_revision=False,
            audit_detail={"error": "No authorized Google Calendar write owner."},
        )
        raise BookingExecutionError(
            "Google Calendar write scope is required to reschedule the synced calendar event.",
            booking=restored,
            reason="no_write_scope",
            status_code=409,
        )

    attendees = _format_google_attendees(reserved)
    target_cal = reserved.google_calendar_id or "primary"
    try:
        patched = writer.patch_single_event(
            write_owner,
            calendar_id=target_cal,
            event_id=reserved.google_event_id,
            start_iso=new_start_utc.isoformat(),
            end_iso=new_end_utc.isoformat(),
            timezone_str=reserved.timezone,
            description=eff_description,
            location=eff_location,
            expected_etag=reserved.google_etag,
            attendees=attendees,
            send_updates="all" if attendees else None,
        )
        new_etag = patched.get("etag") or reserved.google_etag
        ok, verified_ev, verify_err = _verify_google_event_match(
            write_owner,
            calendar_id=target_cal,
            google_event_id=reserved.google_event_id,
            expected_start_utc=new_start_utc,
            expected_end_utc=new_end_utc,
        )
        if not ok:
            failed = booking_store.finalize_booking_state(
                reserved.booking_id,
                uid,
                action="reschedule_verification_mismatch",
                new_status=BookingStatus.FAILED,
                bump_revision=False,
                start_at_iso=new_start_utc.isoformat(),
                end_at_iso=new_end_utc.isoformat(),
                google_etag=new_etag,
                verification_status="mismatch",
                audit_detail={"error": verify_err},
            )
            raise BookingExecutionError(
                verify_err or "Google Calendar reschedule verification failed.",
                booking=failed,
                reason="verification_mismatch",
            )
        if isinstance(verified_ev, dict) and verified_ev.get("etag"):
            new_etag = verified_ev["etag"]
    except BookingExecutionError:
        raise
    except Exception as exc:
        err_msg = str(exc)[:300] or exc.__class__.__name__
        restored = booking_store.finalize_booking_state(
            reserved.booking_id,
            uid,
            action="reschedule_rollback",
            new_status=current.status,
            bump_revision=False,
            audit_detail={"error": err_msg, "attempted_start": new_start_utc.isoformat()},
        )
        audit_log.log_action(
            uid,
            "booking_reschedule_failed",
            "error",
            detail={"booking_id": restored.booking_id, "error": err_msg},
        )
        raise BookingExecutionError(
            f"Google Calendar reschedule failed: {err_msg}",
            booking=restored,
            reason="google_patch_failed",
        ) from exc

    finalized = booking_store.finalize_booking_state(
        reserved.booking_id,
        uid,
        action="reschedule_verified",
        new_status=BookingStatus.RESCHEDULED,
        start_at_iso=new_start_utc.isoformat(),
        end_at_iso=new_end_utc.isoformat(),
        location=eff_location,
        description=eff_description,
        google_calendar_id=target_cal,
        google_event_id=reserved.google_event_id,
        google_etag=new_etag,
        write_owner_erp_id=write_owner,
        verification_status="verified",
        audit_detail={"reason": reason, "google_event_id": reserved.google_event_id},
    )
    audit_log.log_action(
        uid,
        "booking_rescheduled",
        "ok",
        detail={"booking_id": finalized.booking_id, "google_event_id": reserved.google_event_id},
    )
    notification_coordinator.notify_booking_participants(
        finalized,
        actor_erp_id=uid,
        event_kind="booking_rescheduled",
        title=f"Rescheduled: {finalized.title}",
        body=(
            f"'{finalized.title}' moved to "
            f"{new_start_utc.astimezone(ZoneInfo(finalized.timezone)).strftime('%a %d %b, %H:%M')}."
        ),
        severity="info",
        extra_payload={"reason": reason} if reason else None,
        now=now_utc,
    )
    return finalized


def cancel_booking(
    actor_identity: Any,
    booking_id: str,
    *,
    expected_revision: Optional[int] = None,
    reason: Optional[str] = None,
    sync_to_google: bool = True,
    allow_cutoff_override: bool = False,
    now: Optional[datetime.datetime] = None,
) -> AppointmentRecord:
    """Cancel a booking, enforcing cancellation cutoff policy and removing synced Google events."""
    uid, role = _actor_erp_and_role(actor_identity)
    now_utc = _now_utc(now)
    current = _load_for_change(booking_id, uid, now_utc)

    if current.status in (BookingStatus.CANCELLED, BookingStatus.COMPLETED, BookingStatus.EXPIRED):
        raise booking_store.BookingStateError(f"Booking is already {current.status.value}.")

    if current.status in (BookingStatus.CONFIRMED, BookingStatus.RESCHEDULED):
        policy = booking_store.get_effective_policy(faculty_erp_id=current.host_erp_id)
        start_utc = _parse_utc(current.start_at, current.timezone)
        if not allow_cutoff_override and policy.cancellation_cutoff_minutes > 0:
            cutoff_time = start_utc - datetime.timedelta(minutes=policy.cancellation_cutoff_minutes)
            if now_utc > cutoff_time:
                raise booking_store.BookingStateError(
                    f"Confirmed bookings cannot be cancelled within {policy.cancellation_cutoff_minutes} minutes of start time."
                )

    reserved = booking_store.begin_booking_transition(
        current.booking_id,
        uid,
        target_status=BookingStatus.CONFIRMING,
        expected_revision=expected_revision,
        require_manager=(role != "admin"),
        intent="cancel",
    )

    warnings: list[str] = []
    if sync_to_google and reserved.google_event_id and reserved.calendar_write_owner_erp_id:
        try:
            attendees = _format_google_attendees(reserved)
            writer.delete_single_event(
                reserved.calendar_write_owner_erp_id,
                calendar_id=reserved.google_calendar_id or "primary",
                event_id=reserved.google_event_id,
                send_updates="all" if attendees else None,
            )
        except Exception as exc:
            err_msg = str(exc)[:240]
            logger.warning("Google Calendar delete failed during cancel of %s: %s", booking_id, err_msg)
            warnings.append(f"Booking cancelled locally, but Google Calendar event removal failed: {err_msg}")

    actor_rsvp = ParticipantRSVP.CANCELLED if uid in {p.participant_erp_id for p in reserved.participants} else None
    finalized = booking_store.finalize_booking_state(
        reserved.booking_id,
        uid,
        action="cancel",
        new_status=BookingStatus.CANCELLED,
        cancellation_reason=reason,
        actor_rsvp=actor_rsvp,
        audit_detail={"reason": reason, "warnings": warnings},
    )
    if warnings:
        finalized = finalized.model_copy(update={"warnings": warnings})

    audit_log.log_action(
        uid,
        "booking_cancelled",
        "ok",
        detail={"booking_id": finalized.booking_id, "reason": reason},
    )
    notification_coordinator.notify_booking_participants(
        finalized,
        actor_erp_id=uid,
        event_kind="booking_cancelled",
        title=f"Cancelled: {finalized.title}",
        body=f"'{finalized.title}' was cancelled." + (f" Reason: {reason}" if reason else ""),
        severity="warning",
        extra_payload={"reason": reason} if reason else None,
        now=now_utc,
    )
    return finalized


def list_bookings_for_user(
    actor_identity: Any,
    *,
    status: Optional[BookingStatus] = None,
    limit: int = 50,
    **page: Any,
) -> list[AppointmentRecord]:
    """The person's bookings, upcoming first. `page` takes the store's other filters and offset."""
    uid, _ = _actor_erp_and_role(actor_identity)
    return booking_store.list_appointments_for_user(uid, status=status, limit=limit, **page)


def get_booking_detail(actor_identity: Any, booking_id: str) -> AppointmentRecord:
    uid, _ = _actor_erp_and_role(actor_identity)
    return booking_store.get_appointment(booking_id, uid)
