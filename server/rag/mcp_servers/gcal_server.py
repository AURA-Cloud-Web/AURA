#Google Calendar MCP server for AURA.
import datetime
import sys
from pathlib import Path

# The app splits its import roots across two dirs: `pipeline` /
# `personal_query_classifier` live under server/rag, while `db` / `api` live
# under server. Put BOTH on sys.path so the server runs from whatever CWD the
# MCP host launches it from. (This mirrors what the test conftest does.)
# Deliberately NOT placed in a package named ``mcp`` -- that would shadow the
# installed ``mcp`` SDK.
_RAG_ROOT = Path(__file__).resolve().parents[1]     # .../server/rag
_SERVER_ROOT = Path(__file__).resolve().parents[2]  # .../server
for _root in (_RAG_ROOT, _SERVER_ROOT):
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

from mcp.server import MCPServer  # noqa: E402  (after sys.path bootstrap)
import requests  # noqa: E402

from pipeline.google_calendar import (  # noqa: E402
    CALENDAR_UNAVAILABLE,
    calendar_sync_enabled,
    reader,
    timetable_sync,
    writer,
)
from pipeline.google_calendar.token_vault import (  # noqa: E402
    CalendarNotLinked,
    CalendarVaultError,
    has_write_scope,
    is_linked,
)
from pipeline.google_calendar.writer import (  # noqa: E402
    CalendarConflictError,
    CalendarWriteError,
)
from pipeline.prompt_loader import load_calendar_mcp_system_prompt  # noqa: E402

mcp = MCPServer(
    name="aura-google-calendar",
    instructions=load_calendar_mcp_system_prompt(),
)


def _identity(erp_id: str, role: str | None = None) -> dict:
    """Resolve authoritative identity from `user_identity_map` / directory by `erp_id`."""
    uid = str(erp_id or "").strip()
    if uid:
        try:
            from pipeline.timetable import directory_service
            part = directory_service.resolve_participant(uid)
            resolved = {
                "erp_id": part.erp_id,
                "role": part.role,
                "email": part.email,
                "full_name": part.display_name,
                "dept": part.department,
                "faculty_initials": part.faculty_initials,
            }
            if resolved.get("role"):
                return resolved
        except Exception:
            pass
    return {"role": role or "student", "erp_id": uid}


def _validate_phase4_call(erp_id: str, *, confirm: bool = False, require_confirm: bool = False) -> tuple[dict | None, dict]:
    if not erp_id or not str(erp_id).strip():
        return {"status": "error", "error": "missing_erp_id", "message": "erp_id is required."}, {}
    ident = _identity(erp_id)
    if ident.get("role") not in ("student", "faculty", "admin"):
        return {
            "status": "forbidden",
            "error": "forbidden_role",
            "message": f"Phase 4 scheduling tools are not permitted for role '{ident.get('role')}'.",
        }, ident
    if require_confirm and not confirm:
        return {
            "status": "confirmation_required",
            "message": "This action requires explicit confirmation (confirm=True).",
        }, ident
    return None, ident


def _validate_tool_call(erp_id: str) -> dict | None:
    if not calendar_sync_enabled():
        return {"status": "unavailable", "message": CALENDAR_UNAVAILABLE}
    if not erp_id or not str(erp_id).strip():
        return {"status": "error", "error": "missing_erp_id", "message": "erp_id is required."}
    return None


@mcp.tool()
def calendar_status(erp_id: str) -> dict:
    """Report whether this student has connected Google Calendar with write
    access. Returns {"calendar_linked": bool}."""
    if not calendar_sync_enabled():
        return {"status": "unavailable", "calendar_linked": False, "message": CALENDAR_UNAVAILABLE}
    if not erp_id or not str(erp_id).strip():
        return {"status": "error", "calendar_linked": False, "error": "missing_erp_id", "message": "erp_id is required."}
    return timetable_sync.status(_identity(erp_id))


@mcp.tool()
def preview_timetable_sync(erp_id: str) -> dict:
    """Dry run: show how many class events WOULD be created/updated on the
    student's Google Calendar, without writing anything. Call this first and
    relay the count to the user before syncing."""
    if blocked := _validate_tool_call(erp_id):
        return blocked
    return timetable_sync.preview(_identity(erp_id))


@mcp.tool()
def sync_timetable_to_calendar(erp_id: str) -> dict:
    """Create/update recurring weekly events for every class on the student's
    current AURA timetable -- with popup reminders, running until the end of
    the semester. An explicit sync request authorizes the write, so no separate
    preview confirmation is required. Returns status 'synced' with
    created/updated/removed counts, or 'calendar_not_connected' if the student
    hasn't linked write access."""
    if blocked := _validate_tool_call(erp_id):
        return blocked
    return timetable_sync.apply(_identity(erp_id), async_mode=False)


@mcp.tool()
def unsync_timetable_from_calendar(erp_id: str) -> dict:
    """Remove every timetable event AURA previously created on the student's
    Google Calendar. Returns status 'unsynced' with the count removed."""
    if blocked := _validate_tool_call(erp_id):
        return blocked
    return timetable_sync.unsync(_identity(erp_id))


def _validate_write_access(erp_id: str, confirm: bool) -> dict | None:
    if blocked := _validate_tool_call(erp_id):
        return blocked
    if not confirm:
        return {
            "status": "confirmation_required",
            "message": "Explicit confirmation is required before modifying Google Calendar events.",
        }
    if not is_linked(erp_id):
        return {
            "status": "calendar_not_connected",
            "message": "Google Calendar is not connected. Connect it from Settings > Calendar first.",
        }
    if not has_write_scope(erp_id):
        return {
            "status": "forbidden",
            "error": "insufficient_scope",
            "message": "Google Calendar write permission (calendar.events) is required for event mutations.",
        }
    return None


def _handle_write_exception(exc: Exception) -> dict:
    if isinstance(exc, CalendarNotLinked):
        return {"status": "calendar_not_connected", "message": "Google Calendar is not connected."}
    if isinstance(exc, CalendarVaultError):
        return {
            "status": "error",
            "error": "vault_error",
            "message": "Stored Google Calendar credentials could not be read. Please reconnect your calendar.",
        }
    if isinstance(exc, CalendarConflictError):
        return {
            "status": "error",
            "error": "etag_conflict",
            "status_code": 412,
            "message": str(exc),
        }
    if isinstance(exc, CalendarWriteError):
        return {
            "status": "error",
            "error": "write_failed",
            "status_code": exc.status_code,
            "message": str(exc),
        }
    if isinstance(exc, requests.HTTPError):
        code = exc.response.status_code if exc.response is not None else None
        if code in (400, 401):
            return {
                "status": "error",
                "error": "token_expired",
                "status_code": code,
                "message": "Google Calendar authorization expired. Please reconnect your calendar.",
            }
        return {
            "status": "error",
            "error": "write_failed",
            "status_code": code,
            "message": "Google Calendar rejected the event operation.",
        }
    return {
        "status": "error",
        "error": "write_failed",
        "message": f"Calendar operation failed ({type(exc).__name__}).",
    }


@mcp.tool()
def calendar_list_events(
    erp_id: str,
    start_iso: str,
    end_iso: str,
    calendar_ids: list[str] | None = None,
    include_cancelled: bool = False,
) -> dict:
    """List Google Calendar events for the authenticated user within [start_iso, end_iso)."""
    if blocked := _validate_tool_call(erp_id):
        return blocked
    try:
        start_dt = datetime.datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
        end_dt = datetime.datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return {
            "status": "error",
            "error": "invalid_date_range",
            "message": "start_iso and end_iso must be valid ISO-8601 datetimes.",
        }
    return reader.list_events_in_range(
        erp_id,
        start_dt,
        end_dt,
        calendar_ids=calendar_ids,
        include_cancelled=include_cancelled,
    )


@mcp.tool()
def calendar_create_event(
    erp_id: str,
    summary: str,
    start_iso: str,
    end_iso: str,
    calendar_id: str = "primary",
    timezone_str: str = "Asia/Kolkata",
    description: str | None = None,
    location: str | None = None,
    reminder_minutes: list[int] | None = None,
    aura_task_id: str | None = None,
    aura_action_id: str | None = None,
    aura_kind: str = "study_session",
    confirm: bool = False,
) -> dict:
    """Create a single non-recurring Google Calendar event after confirmation."""
    if blocked := _validate_write_access(erp_id, confirm):
        return blocked
    try:
        return writer.create_single_event(
            erp_id,
            calendar_id=calendar_id,
            summary=summary,
            start_iso=start_iso,
            end_iso=end_iso,
            timezone_str=timezone_str,
            description=description,
            location=location,
            reminder_minutes=reminder_minutes,
            aura_task_id=aura_task_id,
            aura_action_id=aura_action_id,
            aura_kind=aura_kind,
        )
    except Exception as exc:  # noqa: BLE001
        return _handle_write_exception(exc)


@mcp.tool()
def calendar_update_event(
    erp_id: str,
    event_id: str,
    calendar_id: str = "primary",
    summary: str | None = None,
    start_iso: str | None = None,
    end_iso: str | None = None,
    timezone_str: str | None = None,
    description: str | None = None,
    location: str | None = None,
    reminder_minutes: list[int] | None = None,
    expected_etag: str | None = None,
    confirm: bool = False,
) -> dict:
    """Reschedule or edit an existing Google Calendar event after confirmation."""
    if blocked := _validate_write_access(erp_id, confirm):
        return blocked
    try:
        return writer.patch_single_event(
            erp_id,
            calendar_id=calendar_id,
            event_id=event_id,
            summary=summary,
            start_iso=start_iso,
            end_iso=end_iso,
            timezone_str=timezone_str,
            description=description,
            location=location,
            reminder_minutes=reminder_minutes,
            expected_etag=expected_etag,
        )
    except Exception as exc:  # noqa: BLE001
        return _handle_write_exception(exc)


@mcp.tool()
def calendar_delete_event(
    erp_id: str,
    event_id: str,
    calendar_id: str = "primary",
    confirm: bool = False,
) -> dict:
    """Delete/cancel a Google Calendar event after confirmation."""
    if blocked := _validate_write_access(erp_id, confirm):
        return blocked
    try:
        return writer.delete_single_event(
            erp_id,
            calendar_id=calendar_id,
            event_id=event_id,
        )
    except Exception as exc:  # noqa: BLE001
        return _handle_write_exception(exc)


# ── Phase 4 Collaborative Scheduling & Booking MCP Tools ─────────────────────


def _map_booking_error(exc: Exception) -> dict:
    from pipeline.timetable import booking_service, booking_store, directory_service

    if isinstance(exc, booking_service.BookingExecutionError):
        return {
            "status": "error",
            "error": exc.reason,
            "message": str(exc),
            **({"booking": exc.booking.model_dump(mode="json")} if exc.booking else {}),
        }
    if isinstance(exc, booking_store.BookingConflictError):
        return {"status": "error", "error": "booking_conflict", "message": str(exc)}
    if isinstance(exc, booking_store.BookingForbiddenError):
        return {"status": "forbidden", "error": "forbidden", "message": str(exc)}
    if isinstance(exc, booking_store.BookingNotFoundError):
        return {"status": "error", "error": "not_found", "message": str(exc)}
    if isinstance(exc, booking_store.BookingStateError):
        return {"status": "error", "error": "state_or_revision_conflict", "message": str(exc)}
    if isinstance(exc, directory_service.DirectoryError):
        return {"status": "error", "error": "directory_error", "message": str(exc)}
    if isinstance(exc, booking_store.BookingStoreError):
        return {"status": "error", "error": "booking_error", "message": str(exc)}
    return {"status": "error", "error": type(exc).__name__, "message": str(exc)}


@mcp.tool()
def get_faculty_availability(
    erp_id: str,
    faculty_query_or_erp_id: str,
    start_date: str,
    end_date: str | None = None,
    duration_minutes: int | None = None,
    include_google_calendar: bool = True,
) -> dict:
    """Return privacy-safe free/busy slots and office hours for a faculty member."""
    blocked, ident = _validate_phase4_call(erp_id)
    if blocked:
        return blocked
    try:
        from pipeline.timetable import availability_service
        res = availability_service.get_faculty_availability(
            faculty_query_or_erp_id,
            start_date,
            end_date=end_date,
            duration_minutes=duration_minutes,
            requester_identity=ident,
            include_google_calendar=include_google_calendar,
        )
        return {"status": "ok", "slots": list(res.get("available_slots") or []), **res}
    except Exception as exc:  # noqa: BLE001
        return _map_booking_error(exc)


@mcp.tool()
def find_common_meeting_slots(
    erp_id: str,
    participant_queries: list[str],
    start_at: str,
    end_at: str,
    duration_minutes: int = 30,
    optional_queries: list[str] | None = None,
    max_candidates: int = 8,
    include_google_calendar: bool = True,
) -> dict:
    """Find ranked privacy-preserving common free slots across multiple users."""
    blocked, ident = _validate_phase4_call(erp_id)
    if blocked:
        return blocked
    try:
        from zoneinfo import ZoneInfo
        from pipeline.timetable import availability_service, directory_service, slot_engine

        tz = ZoneInfo("Asia/Kolkata")
        s_dt = slot_engine._parse_iso_datetime(start_at, tz)
        e_dt = slot_engine._parse_iso_datetime(end_at, tz)
        if s_dt is None or e_dt is None or s_dt >= e_dt:
            return {"status": "error", "error": "invalid_range", "message": "Valid start_at < end_at ISO range is required."}

        req_parts = directory_service.resolve_participants(ident, participant_queries)
        opt_parts = directory_service.resolve_participants(ident, optional_queries or []) if optional_queries else []
        all_parts = list({p.erp_id: p for p in [*req_parts, *opt_parts]}.values())
        directory_service.require_free_time_access(ident, all_parts)
        avails = [
            availability_service.get_participant_availability(p, s_dt, e_dt, include_google_calendar=include_google_calendar)
            for p in all_parts
        ]
        names = {p.erp_id: p.display_name for p in all_parts}
        res = availability_service.find_common_meeting_slots(
            avails,
            start_dt=s_dt,
            end_dt=e_dt,
            duration_minutes=duration_minutes,
            required_erp_ids=[p.erp_id for p in req_parts],
            optional_erp_ids=[p.erp_id for p in opt_parts],
            display_names=names,
            max_candidates=max_candidates,
        )
        ser_cands = [
            c.model_dump(mode="json") if hasattr(c, "model_dump") else dict(c)
            for c in (res.get("candidates") or [])
        ]
        return {"status": "ok", **res, "candidates": ser_cands}
    except Exception as exc:  # noqa: BLE001
        return _map_booking_error(exc)


@mcp.tool()
def propose_appointment(
    erp_id: str,
    title: str,
    start_at: str,
    end_at: str,
    host_query: str | None = None,
    participants: list[str] | None = None,
    booking_type: str = "faculty_appointment",
    description: str | None = None,
    location: str | None = None,
    create_meet_link: bool = True,
    idempotency_key: str | None = None,
) -> dict:
    """Create a pending/proposed faculty appointment or meeting draft (no confirm bypass)."""
    blocked, ident = _validate_phase4_call(erp_id)
    if blocked:
        return blocked
    try:
        from pipeline.timetable import booking_service
        appt = booking_service.propose_booking(
            ident,
            booking_type=booking_type,
            title=title,
            start_at_iso=start_at,
            end_at_iso=end_at,
            host_query=host_query,
            participants=participants,
            description=description,
            location=location,
            create_meet_link=create_meet_link,
            idempotency_key=idempotency_key,
            proposal_only=True,
            sync_to_google_if_auto_confirmed=False,
        )
        return {"status": appt.status.value, "booking_id": appt.booking_id, "booking": appt.model_dump(mode="json")}
    except Exception as exc:  # noqa: BLE001
        return _map_booking_error(exc)


@mcp.tool()
def get_booking_status(
    erp_id: str,
    booking_id: str | None = None,
    limit: int = 20,
) -> dict:
    """Get a specific booking detail or recent bookings visible to the authenticated user."""
    blocked, ident = _validate_phase4_call(erp_id)
    if blocked:
        return blocked
    try:
        from pipeline.timetable import booking_service
        if booking_id:
            appt = booking_service.get_booking_detail(ident, booking_id)
            return {"status": "ok", "booking_id": appt.booking_id, "booking": appt.model_dump(mode="json")}
        items = booking_service.list_bookings_for_user(ident, limit=limit)
        return {"status": "ok", "bookings": [b.model_dump(mode="json") for b in items]}
    except Exception as exc:  # noqa: BLE001
        return _map_booking_error(exc)


@mcp.tool()
def get_shared_events(
    erp_id: str,
    include_cancelled: bool = False,
    limit: int = 50,
) -> dict:
    """List visible shared university/department/cohort events with personal conflict status."""
    blocked, ident = _validate_phase4_call(erp_id)
    if blocked:
        return blocked
    try:
        from pipeline.timetable import shared_events_service
        evs = shared_events_service.list_shared_events(ident, include_cancelled=include_cancelled, limit=limit)
        return {"status": "ok", "events": [e.model_dump(mode="json") for e in evs]}
    except Exception as exc:  # noqa: BLE001
        return _map_booking_error(exc)


@mcp.tool()
def confirm_appointment(
    erp_id: str,
    booking_id: str,
    expected_revision: int | None = None,
    create_meet_link: bool | None = None,
    location: str | None = None,
    notes: str | None = None,
    sync_to_google: bool | None = None,
    confirm: bool = False,
) -> dict:
    """Confirm a pending booking and create its synced Google Calendar invite."""
    blocked, ident = _validate_phase4_call(erp_id, confirm=confirm, require_confirm=True)
    if blocked:
        return blocked
    try:
        from pipeline.timetable import booking_service, booking_store

        appt_curr = booking_store.get_appointment(booking_id, erp_id)
        do_sync = (
            bool(writer.authorize_booking_write_owner(appt_curr.organizer_erp_id, host_erp_id=appt_curr.host_erp_id).get("authorized"))
            if sync_to_google is None
            else bool(sync_to_google)
        )
        appt = booking_service.confirm_booking(
            ident,
            booking_id,
            expected_revision=expected_revision,
            sync_to_google=do_sync,
            create_meet_link=create_meet_link,
            location=location,
            notes=notes,
        )
        return {"status": appt.status.value.lower(), "booking_id": appt.booking_id, "booking": appt.model_dump(mode="json")}
    except Exception as exc:  # noqa: BLE001
        return _map_booking_error(exc)


@mcp.tool()
def reschedule_appointment(
    erp_id: str,
    booking_id: str,
    new_start_at: str,
    new_end_at: str,
    expected_revision: int | None = None,
    location: str | None = None,
    notes: str | None = None,
    reason: str | None = None,
    sync_to_google: bool | None = None,
    confirm: bool = False,
) -> dict:
    """Reschedule an existing appointment atomically after explicit confirmation."""
    blocked, ident = _validate_phase4_call(erp_id, confirm=confirm, require_confirm=True)
    if blocked:
        return blocked
    try:
        from pipeline.timetable import booking_service, booking_store

        appt_curr = booking_store.get_appointment(booking_id, erp_id)
        do_sync = (
            bool(writer.authorize_booking_write_owner(appt_curr.organizer_erp_id, host_erp_id=appt_curr.host_erp_id).get("authorized"))
            if sync_to_google is None
            else bool(sync_to_google)
        )
        appt = booking_service.reschedule_booking(
            ident,
            booking_id,
            new_start_at_iso=new_start_at,
            new_end_at_iso=new_end_at,
            expected_revision=expected_revision,
            location=location,
            notes=notes,
            reason=reason,
            sync_to_google=do_sync,
        )
        return {"status": appt.status.value.lower(), "booking_id": appt.booking_id, "booking": appt.model_dump(mode="json")}
    except Exception as exc:  # noqa: BLE001
        return _map_booking_error(exc)


@mcp.tool()
def cancel_appointment(
    erp_id: str,
    booking_id: str,
    expected_revision: int | None = None,
    reason: str | None = None,
    sync_to_google: bool | None = None,
    confirm: bool = False,
) -> dict:
    """Cancel an appointment and delete/cancel its calendar invite after confirmation."""
    blocked, ident = _validate_phase4_call(erp_id, confirm=confirm, require_confirm=True)
    if blocked:
        return blocked
    try:
        from pipeline.timetable import booking_service, booking_store

        appt_curr = booking_store.get_appointment(booking_id, erp_id)
        do_sync = (
            bool(writer.authorize_booking_write_owner(appt_curr.organizer_erp_id, host_erp_id=appt_curr.host_erp_id).get("authorized"))
            if sync_to_google is None
            else bool(sync_to_google)
        )
        appt = booking_service.cancel_booking(
            ident,
            booking_id,
            expected_revision=expected_revision,
            reason=reason,
            sync_to_google=do_sync,
        )
        return {"status": appt.status.value.lower(), "booking_id": appt.booking_id, "booking": appt.model_dump(mode="json")}
    except Exception as exc:  # noqa: BLE001
        return _map_booking_error(exc)


@mcp.tool()
def create_group_meeting(
    erp_id: str,
    title: str,
    start_at: str,
    end_at: str,
    participants: list[str],
    description: str | None = None,
    location: str | None = None,
    create_meet_link: bool = True,
    idempotency_key: str | None = None,
    sync_to_google: bool | None = None,
    confirm: bool = False,
) -> dict:
    """Create and confirm a multi-participant group meeting after explicit confirmation."""
    blocked, ident = _validate_phase4_call(erp_id, confirm=confirm, require_confirm=True)
    if blocked:
        return blocked
    try:
        from pipeline.timetable import booking_service
        do_sync = (
            bool(writer.authorize_booking_write_owner(erp_id, host_erp_id=erp_id).get("authorized"))
            if sync_to_google is None
            else bool(sync_to_google)
        )
        appt = booking_service.propose_booking(
            ident,
            booking_type="group_meeting",
            title=title,
            start_at_iso=start_at,
            end_at_iso=end_at,
            host_query=None,
            participants=participants,
            description=description,
            location=location,
            create_meet_link=create_meet_link,
            idempotency_key=idempotency_key,
            proposal_only=False,
            sync_to_google_if_auto_confirmed=do_sync,
        )
        if appt.status.value in ("PROPOSED", "PENDING_CONFIRMATION"):
            appt = booking_service.confirm_booking(
                ident,
                appt.booking_id,
                expected_revision=appt.revision,
                sync_to_google=do_sync,
                create_meet_link=create_meet_link,
            )
        return {"status": appt.status.value.lower(), "booking_id": appt.booking_id, "booking": appt.model_dump(mode="json")}
    except Exception as exc:  # noqa: BLE001
        return _map_booking_error(exc)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
