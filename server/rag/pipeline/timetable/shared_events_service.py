"""University, department, cohort, and group shared-events service (Feature E).

Security & access invariants:
  - Role-gated creation/updates: students can ONLY create peer group/club/project
    events with `visibility_scope` in `('invite_only', 'cohort')` and cannot publish
    university-wide or department-wide academic events or office hours.
  - Visibility filtering: `invite_only` events are visible only to the organizer,
    explicitly invited ERP IDs, or existing RSVPs; `cohort` events filter by matching
    year/semester/section; `department` filters by matching department (or faculty/admin).
  - Conflict checking: deterministically checks each visible event against the caller's
    timetable, active bookings, and optional Google Calendar freeBusy via `availability_service`.
  - RSVP capacity & optional personal calendar sync: enforces `max_participants`
    atomically and syncs to caller's Google Calendar only when linked with `SCOPE_EVENTS`.
"""

from __future__ import annotations

import datetime
import logging
import uuid
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..google_calendar import audit_log, token_vault, writer
from . import availability_service, booking_store, directory_service, notification_coordinator, service
from .booking_schemas import (
    DirectoryParticipant,
    SharedEventRSVP,
    SharedEventRecord,
    SharedEventType,
    SharedEventVisibility,
)

logger = logging.getLogger("aura.timetable.shared_events")

_DEFAULT_TZ = "Asia/Kolkata"
_STUDENT_ALLOWED_TYPES: frozenset[str] = frozenset({"student_group", "project_meeting", "club_meeting"})
_STUDENT_ALLOWED_VISIBILITY: frozenset[str] = frozenset({"invite_only", "cohort"})


def _parse_utc(raw: str, tz_name: str = _DEFAULT_TZ) -> datetime.datetime:
    dt = datetime.datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(tz_name))
    return dt.astimezone(datetime.timezone.utc)


def _caller_context_with_timetable(
    identity: Any,
) -> tuple[str, str, Optional[str], Optional[int], Optional[int], Optional[str], str, Optional[dict[str, Any]]]:
    uid = str(service.field(identity, "erp_id") or "").strip()
    role = str(service.field(identity, "role") or "student").strip().lower()
    if not uid or role == "guest":
        raise booking_store.BookingForbiddenError("Authenticated student, faculty, or admin account required.")

    effective_role = role
    if token_vault.uses_postgres() and role in ("faculty", "admin"):
        try:
            import access_control

            eff = access_control.resolve_effective_role(identity)
            if eff == "guest":
                raise booking_store.BookingForbiddenError("Authenticated account required.")
            if eff != "public":
                effective_role = eff
        except ImportError:
            pass
        except booking_store.BookingForbiddenError:
            raise
        except Exception:
            logger.debug("Falling back to session role for %s.", uid, exc_info=True)

    dept = service.field(identity, "dept") or service.field(identity, "department")
    year = service.field(identity, "year") or service.field(identity, "current_year")
    sem = service.field(identity, "sem") or service.field(identity, "current_sem") or service.field(identity, "semester")
    sec = service.field(identity, "sec") or service.field(identity, "current_sec") or service.field(identity, "section")

    eff_tt: Optional[dict[str, Any]] = None
    if role == "student" and (year is None or sem is None or dept is None):
        try:
            eff = service.get_effective_timetable(identity)
            if isinstance(eff, dict) and ("timetable" in eff or "cohort" in eff):
                eff_tt = eff
            prof = (
                eff.get("cohort")
                if isinstance(eff, dict) and isinstance(eff.get("cohort"), dict)
                else (eff.get("profile") if isinstance(eff, dict) and isinstance(eff.get("profile"), dict) else None)
            )
            if isinstance(prof, dict):
                dept = dept or prof.get("dept") or prof.get("department")
                year = year if year is not None else (prof.get("current_year") or prof.get("year"))
                sem = sem if sem is not None else (prof.get("current_sem") or prof.get("sem"))
                sec = sec or prof.get("current_sec") or prof.get("sec")
            if dept is None:
                dept = service._resolve_dept(identity)
        except Exception:
            pass

    name = str(
        service.field(identity, "full_name")
        or service.field(identity, "name")
        or service.field(identity, "display_name")
        or uid
    )
    return (
        uid,
        effective_role,
        str(dept).strip() if dept else None,
        int(year) if year is not None else None,
        int(sem) if sem is not None else None,
        str(sec).strip().upper() if sec else None,
        name,
        eff_tt,
    )


def _caller_context(identity: Any) -> tuple[str, str, Optional[str], Optional[int], Optional[int], Optional[str], str]:
    uid, eff_role, dept, year, sem, sec, name, _ = _caller_context_with_timetable(identity)
    return uid, eff_role, dept, year, sem, sec, name


def _is_privileged_publisher(effective_role: str) -> bool:
    return effective_role in {
        "faculty",
        "admin",
        "faculty_general",
        "faculty_coord",
        "faculty_convenor_ug",
        "faculty_convenor_pg",
        "dean_students",
        "dean_faculty",
        "dean_academic",
        "registrar",
        "admin_staff",
        "superadmin",
    }


def _can_view_event(
    event: SharedEventRecord,
    *,
    uid: str,
    effective_role: str,
    dept: Optional[str],
    year: Optional[int],
    sem: Optional[int],
    sec: Optional[str],
) -> bool:
    if event.organizer_erp_id == uid or effective_role in ("admin", "superadmin", "dean_academic", "dean_students", "registrar"):
        return True
    if event.my_rsvp is not None:
        return True

    invited = {str(x).strip() for x in (event.metadata or {}).get("invited_erp_ids", []) if str(x).strip()}
    if uid in invited:
        return True

    scope = event.visibility_scope
    if scope == "university":
        return True
    if scope == "department":
        if _is_privileged_publisher(effective_role):
            return True
        return bool(event.department and dept and event.department.strip().lower() == dept.strip().lower())
    if scope == "cohort":
        if _is_privileged_publisher(effective_role):
            return True
        if event.department and (not dept or event.department.strip().lower() != dept.strip().lower()):
            return False
        if event.target_year is not None and year != event.target_year:
            return False
        if event.target_sem is not None and sem != event.target_sem:
            return False
        if event.target_sec is not None and (sec or "").upper() != event.target_sec.strip().upper():
            return False
        return True
    # invite_only
    return False


def create_shared_event(
    creator_identity: Any,
    *,
    title: str,
    start_at_iso: str,
    end_at_iso: str,
    event_type: SharedEventType = "seminar",
    visibility_scope: SharedEventVisibility = "university",
    description: Optional[str] = None,
    department: Optional[str] = None,
    target_year: Optional[int] = None,
    target_sem: Optional[int] = None,
    target_sec: Optional[str] = None,
    location: Optional[str] = None,
    meeting_link: Optional[str] = None,
    timezone_str: str = _DEFAULT_TZ,
    max_participants: Optional[int] = None,
    invited_erp_ids: Optional[list[str]] = None,
    sync_to_organizer_google: bool = False,
    metadata: Optional[dict[str, Any]] = None,
) -> SharedEventRecord:
    """Create a university, department, cohort, or group shared event with RBAC checks."""
    uid, eff_role, caller_dept, _, _, _, caller_name = _caller_context(creator_identity)
    privileged = _is_privileged_publisher(eff_role)

    if not privileged:
        if visibility_scope not in _STUDENT_ALLOWED_VISIBILITY:
            raise booking_store.BookingForbiddenError(
                "Students cannot create university-wide or department-wide shared events."
            )
        if event_type not in _STUDENT_ALLOWED_TYPES:
            raise booking_store.BookingForbiddenError(
                f"Students cannot publish shared events of type '{event_type}'."
            )

    resolved_invited: list[str] = []
    for raw in invited_erp_ids or []:
        cleaned = str(raw or "").strip()
        if not cleaned:
            continue
        dp = directory_service.resolve_participant(cleaned, requester_identity=creator_identity)
        if dp.erp_id not in resolved_invited:
            resolved_invited.append(dp.erp_id)

    start_utc = _parse_utc(start_at_iso, timezone_str)
    end_utc = _parse_utc(end_at_iso, timezone_str)
    if end_utc <= start_utc:
        raise booking_store.BookingStoreError("end_at must be strictly after start_at.")

    clean_meta = dict(metadata or {})
    if resolved_invited:
        clean_meta["invited_erp_ids"] = resolved_invited

    event_id = f"sh_{uuid.uuid4().hex[:16]}"
    google_event_id: Optional[str] = None
    if sync_to_organizer_google and token_vault.is_linked(uid) and token_vault.get_scope(uid) == token_vault.SCOPE_EVENTS:
        try:
            created_gcal = writer.create_single_event(
                uid,
                calendar_id="primary",
                summary=str(title).strip(),
                start_iso=start_utc.isoformat(),
                end_iso=end_utc.isoformat(),
                timezone_str=timezone_str,
                description=description,
                location=location,
                aura_action_id=f"shared_{event_id}",
                aura_kind="shared_event",
            )
            google_event_id = created_gcal.get("id") or created_gcal.get("event_id")
        except Exception as exc:
            logger.warning("Optional Google Calendar publish skipped for shared event %s: %s", event_id, exc)

    record = SharedEventRecord(
        event_id=event_id,
        title=str(title).strip(),
        description=description,
        event_type=event_type,
        visibility_scope=visibility_scope,
        department=department or (caller_dept if visibility_scope == "department" else None),
        target_year=target_year,
        target_sem=target_sem,
        target_sec=target_sec.strip().upper() if target_sec else None,
        organizer_erp_id=uid,
        organizer_name=caller_name,
        location=location,
        meeting_link=meeting_link,
        start_at=start_utc.isoformat(),
        end_at=end_utc.isoformat(),
        timezone=timezone_str,
        max_participants=max_participants,
        status="ACTIVE",
        google_event_id=google_event_id,
        metadata=clean_meta,
    )
    saved = booking_store.create_shared_event_record(record)

    for invitee_id in resolved_invited:
        if invitee_id == uid:
            continue
        notification_coordinator.notify_user(
            invitee_id,
            kind="shared_event_invited",
            severity="info",
            title=f"Event invitation: {saved.title}",
            body=f"{caller_name} invited you to '{saved.title}'.",
            shared_event_id=saved.event_id,
            idempotency_key=f"sh_inv:{saved.event_id}:{invitee_id}",
            payload={"event_id": saved.event_id, "start_at": saved.start_at, "end_at": saved.end_at},
            url="/dashboard?tab=events",
        )
    return saved


def _annotate_viewer_conflicts(
    events: list[SharedEventRecord],
    *,
    uid: str,
    eff_role: str,
    dept: Optional[str],
    name: str,
    include_google_calendar: bool,
    preloaded_student_timetable: Optional[dict[str, Any]] = None,
) -> list[SharedEventRecord]:
    if not events:
        return events
    min_start = min(_parse_utc(e.start_at, e.timezone) for e in events)
    max_end = max(_parse_utc(e.end_at, e.timezone) for e in events)
    viewer_part = DirectoryParticipant(
        erp_id=uid,
        role="faculty" if _is_privileged_publisher(eff_role) else "student",
        display_name=name,
        department=dept,
    )
    avail = availability_service.get_participant_availability(
        viewer_part,
        min_start,
        max_end,
        include_google_calendar=include_google_calendar,
        preloaded_student_timetable=preloaded_student_timetable,
    )
    if not avail.busy_spans:
        return events

    busy_intervals = [(_parse_utc(s.start_utc), _parse_utc(s.end_utc), s.availability_state) for s in avail.busy_spans]
    annotated: list[SharedEventRecord] = []
    for ev in events:
        ev_s = _parse_utc(ev.start_at, ev.timezone)
        ev_e = _parse_utc(ev.end_at, ev.timezone)
        hit = any(bs < ev_e and ev_s < be and st == "busy" for bs, be, st in busy_intervals)
        if hit:
            annotated.append(
                ev.model_copy(
                    update={
                        "conflict_detected": True,
                        "conflict_summary": "Overlaps with your timetable, booking, or busy calendar block.",
                    }
                )
            )
        else:
            annotated.append(ev)
    return annotated


def list_shared_events(viewer_identity: Any, **page: Any) -> list[SharedEventRecord]:
    return page_shared_events(viewer_identity, **page)[0]


def page_shared_events(
    viewer_identity: Any,
    *,
    include_cancelled: bool = False,
    check_conflicts: bool = True,
    include_google_calendar: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[SharedEventRecord], Optional[int]]:
    """Up to `limit` events the viewer may see, upcoming first, and the offset of the next page."""
    uid, eff_role, dept, year, sem, sec, name, preloaded_tt = _caller_context_with_timetable(viewer_identity)
    visible: list[SharedEventRecord] = []
    next_offset: Optional[int] = offset
    # Events of other departments are dropped after the read, so one read can
    # hold fewer than a page. Keep reading until the page is full or none follow.
    while next_offset is not None and len(visible) < limit:
        raw_events = booking_store.list_shared_event_records(
            viewer_erp_id=uid,
            include_cancelled=include_cancelled,
            limit=limit + 1,
            offset=next_offset,
        )
        for position, ev in enumerate(raw_events[:limit]):
            if len(visible) == limit:
                next_offset += position
                break
            if _can_view_event(ev, uid=uid, effective_role=eff_role, dept=dept, year=year, sem=sem, sec=sec):
                visible.append(ev)
        else:
            next_offset = next_offset + limit if len(raw_events) > limit else None
    if check_conflicts and visible:
        visible = _annotate_viewer_conflicts(
            visible,
            uid=uid,
            eff_role=eff_role,
            dept=dept,
            name=name,
            include_google_calendar=include_google_calendar,
            preloaded_student_timetable=preloaded_tt,
        )
    return visible, next_offset


def get_shared_event(
    viewer_identity: Any,
    event_id: str,
    *,
    check_conflicts: bool = True,
    include_google_calendar: bool = False,
) -> SharedEventRecord:
    uid, eff_role, dept, year, sem, sec, name, preloaded_tt = _caller_context_with_timetable(viewer_identity)
    ev = booking_store.get_shared_event_record(event_id, viewer_erp_id=uid)
    if not _can_view_event(ev, uid=uid, effective_role=eff_role, dept=dept, year=year, sem=sem, sec=sec):
        raise booking_store.BookingForbiddenError("You do not have access to view this shared event.")
    if check_conflicts:
        return _annotate_viewer_conflicts(
            [ev],
            uid=uid,
            eff_role=eff_role,
            dept=dept,
            name=name,
            include_google_calendar=include_google_calendar,
            preloaded_student_timetable=preloaded_tt,
        )[0]
    return ev


def update_shared_event(
    actor_identity: Any,
    event_id: str,
    updates: dict[str, Any],
) -> SharedEventRecord:
    uid, eff_role, _, _, _, _, _ = _caller_context(actor_identity)
    existing = booking_store.get_shared_event_record(event_id, viewer_erp_id=uid, for_repair=True)
    if existing.organizer_erp_id != uid and eff_role not in ("admin", "superadmin", "dean_academic"):
        raise booking_store.BookingForbiddenError("Only the event organizer or an admin can modify this event.")

    new_scope = updates.get("visibility_scope")
    new_type = updates.get("event_type")
    if not _is_privileged_publisher(eff_role):
        if new_scope and new_scope not in _STUDENT_ALLOWED_VISIBILITY:
            raise booking_store.BookingForbiddenError("Students cannot widen visibility to department or university.")
        if new_type and new_type not in _STUDENT_ALLOWED_TYPES:
            raise booking_store.BookingForbiddenError("Students cannot change event type to an official university type.")

    patch = dict(updates)
    if "status" in patch and patch["status"] is not None:
        raw_st = str(patch["status"]).strip().lower()
        st_map = {"scheduled": "ACTIVE", "active": "ACTIVE", "updated": "UPDATED", "cancelled": "CANCELLED", "canceled": "CANCELLED"}
        patch["status"] = st_map.get(raw_st, str(patch["status"]).strip().upper())
    else:
        patch["status"] = "UPDATED" if existing.status == "ACTIVE" else existing.status
    return booking_store.update_shared_event_record(event_id, patch)


def cancel_shared_event(
    actor_identity: Any,
    event_id: str,
    *,
    reason: Optional[str] = None,
) -> SharedEventRecord:
    uid, eff_role, _, _, _, _, _ = _caller_context(actor_identity)
    existing = booking_store.get_shared_event_record(event_id, viewer_erp_id=uid, for_repair=True)
    if existing.organizer_erp_id != uid and eff_role not in ("admin", "superadmin", "dean_academic"):
        raise booking_store.BookingForbiddenError("Only the event organizer or an admin can cancel this event.")

    if existing.google_event_id and token_vault.is_linked(existing.organizer_erp_id):
        if token_vault.get_scope(existing.organizer_erp_id) == token_vault.SCOPE_EVENTS:
            try:
                writer.delete_single_event(
                    existing.organizer_erp_id,
                    calendar_id="primary",
                    event_id=existing.google_event_id,
                )
            except Exception as exc:
                logger.warning("Could not delete Google Calendar event for cancelled shared event %s: %s", event_id, exc)

    meta = dict(existing.metadata or {})
    if reason:
        meta["cancellation_reason"] = reason
    cancelled = booking_store.update_shared_event_record(
        event_id,
        {"status": "CANCELLED", "metadata": meta},
    )
    audit_log.log_action(uid, "shared_event_cancelled", "ok", detail={"event_id": event_id, "reason": reason})
    return cancelled


def rsvp_shared_event(
    viewer_identity: Any,
    event_id: str,
    rsvp_status: str,
    *,
    sync_to_google: bool = True,
) -> SharedEventRSVP:
    """Record a validated RSVP (`going`, `interested`, `declined`) with capacity & optional GCal sync."""
    clean_status = str(rsvp_status or "").strip().lower()
    if clean_status not in ("going", "interested", "declined"):
        raise booking_store.BookingStoreError("rsvp_status must be 'going', 'interested', or 'declined'.")

    uid, eff_role, dept, year, sem, sec, name = _caller_context(viewer_identity)
    ev = booking_store.get_shared_event_record(event_id, viewer_erp_id=uid)
    if not _can_view_event(ev, uid=uid, effective_role=eff_role, dept=dept, year=year, sem=sem, sec=sec):
        raise booking_store.BookingForbiddenError("You do not have permission to RSVP to this shared event.")

    synced_gid: Optional[str] = None
    if (
        sync_to_google
        and clean_status == "going"
        and token_vault.is_linked(uid)
        and token_vault.get_scope(uid) == token_vault.SCOPE_EVENTS
    ):
        try:
            created = writer.create_single_event(
                uid,
                calendar_id="primary",
                summary=ev.title,
                start_iso=ev.start_at,
                end_iso=ev.end_at,
                timezone_str=ev.timezone,
                description=ev.description,
                location=ev.location,
                aura_action_id=f"shared_rsvp_{ev.event_id}_{uid}",
                aura_kind="shared_event",
            )
            synced_gid = created.get("id") or created.get("event_id")
        except Exception as exc:
            logger.debug("Personal Google Calendar sync skipped for RSVP %s/%s: %s", event_id, uid, exc)

    rsvp = booking_store.upsert_shared_event_rsvp(
        event_id,
        uid,
        clean_status,
        max_participants=ev.max_participants,
        google_event_id=synced_gid,
    )
    if ev.organizer_erp_id and ev.organizer_erp_id != uid:
        notification_coordinator.notify_user(
            ev.organizer_erp_id,
            kind="shared_event_rsvp",
            severity="info",
            title=f"RSVP update: {ev.title}",
            body=f"{name} marked '{clean_status}' for '{ev.title}'.",
            shared_event_id=ev.event_id,
            idempotency_key=f"sh_rsvp:{ev.event_id}:{uid}:{clean_status}",
            payload={"event_id": ev.event_id, "erp_id": uid, "rsvp_status": clean_status},
            url="/dashboard?tab=events",
        )
    return rsvp
