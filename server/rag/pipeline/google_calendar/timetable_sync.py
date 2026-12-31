"""
timetable_sync.py — glue between a student's AURA timetable and their
Google Calendar. Shared by:
  - api/routes/calendar_routes.py  (POST/DELETE /calendar/timetable/sync — the
    manual Settings > Calendar flow)
  - mcp_servers/gcal_server.py (the Google Calendar MCP server, reached by the
    agent orchestrator via pipeline/timetable/calendar_mcp_client.py, so a
    student can trigger this conversationally)

All logic for "is this student allowed / what happens if not connected"
lives here. Callers just call preview() / apply() / unsync().
"""

from __future__ import annotations

from .token_vault import (
    SYNC_FULL,
    SYNC_PART,
    CalendarNotLinked,
    CalendarVaultError,
    end_timetable_sync,
    get_synced_event_map,
    get_timetable_sync,
    has_write_scope,
    is_linked,
    request_timetable_sync,
)
from ..timetable import service as timetable_service
from ..timetable.service import DAY_NAMES as _DAY_NAMES


def _dow_name(slot: dict) -> str:
    """Converts day_of_week int (0=Mon) to a readable name for preview output."""
    dow = slot.get("day_of_week")
    if dow is None:
        return slot.get("day", "?")
    try:
        return _DAY_NAMES[int(dow)]
    except (IndexError, TypeError, ValueError):
        return str(dow)


def _erp_id(identity) -> str:
    return timetable_service.field(identity, "erp_id")


def status(identity) -> dict:
    erp_id = _erp_id(identity)
    linked = is_linked(erp_id) and has_write_scope(erp_id)
    return {"calendar_linked": linked}


def preview(identity, scope: str = "full", subject_code: str | None = None) -> dict:
    """
    Preview what a sync would do — returns slot list without writing anything.
    Used for the confirm-before-write step in the agent tool.
    """
    erp_id = _erp_id(identity)
    if not is_linked(erp_id) or not has_write_scope(erp_id):
        return {
            "status": "calendar_not_connected",
            "message": (
                "Your Google Calendar isn't connected for writing yet. "
                "Connect it from Settings first, then ask me to sync again."
            ),
        }
    try:
        effective = timetable_service.get_effective_timetable(identity)
    except timetable_service.TimetableError as e:
        return {"status": "error", "message": str(e)}

    from .writer import _filter_slots
    slots = _filter_slots(effective["timetable"], scope, subject_code)

    return {
        "status": "confirmation_required",
        "class_count": len(slots),
        "scope": scope,
        "preview": [
            {
                "day":          _dow_name(s),
                "start":        s["start_time"],
                "course_code":  s["course_code"],
                "session_type": s.get("session_type", "lecture"),
            }
            for s in slots
        ],
        "message": (
            f"This will create or update {len(slots)} recurring weekly events on your "
            "Google Calendar — one per class — with popup reminders, running until the "
            "end of the semester. Confirm to proceed."
        ),
    }


def apply(
    identity,
    *,
    scope: str = "full",
    subject_code: str | None = None,
    async_mode: bool = True,
) -> dict:
    """
    Perform the sync that a student asked for, and remember that they did. In
    async_mode (default), enqueues a background job and returns immediately with
    {status: queued, job_id}. In sync_mode (for the agent tool which needs the
    result inline), blocks until done.
    """
    erp_id = _erp_id(identity)
    if not is_linked(erp_id) or not has_write_scope(erp_id):
        return {
            "status": "calendar_not_connected",
            "message": "Google Calendar is not connected for writing.",
        }
    if not async_mode:
        request_timetable_sync(erp_id, full=scope == "full")
        return _sync_now(identity, scope=scope, subject_code=subject_code)

    try:
        effective = timetable_service.get_effective_timetable(identity)
    except timetable_service.TimetableError as e:
        return {"status": "error", "message": str(e)}

    slots = effective["timetable"]
    request_timetable_sync(erp_id, full=scope == "full")

    from .sync_job import enqueue_sync
    try:
        job_id = enqueue_sync(erp_id, slots, scope=scope, subject_code=subject_code)
    except ValueError as e:
        return {"status": "already_running", "message": str(e)}
    return {
        "status": "queued",
        "job_id": job_id,
        "message": (
            f"Sync started in the background for {len(slots)} slots. "
            "Check status at GET /calendar/timetable/sync/status."
        ),
    }


def slots_to_follow(erp_id: str, slots: list[dict]) -> list[dict]:
    """The classes that a sync nobody pressed for keeps up to date."""
    if get_timetable_sync(erp_id) != SYNC_PART:
        return slots
    synced = get_synced_event_map(erp_id)
    return [slot for slot in slots if str(slot.get("id")) in synced]


def _sync_now(identity, *, scope: str = "full", subject_code: str | None = None, follow: bool = False) -> dict:
    """Sync and wait for the result. One at a time for each student."""
    import logging as _logging
    from .retry_queue import enqueue_failed_slots
    from .sync_job import reserve_sync
    from .sync_status import mark_completed, mark_failed, touch_job
    from .writer import sync_timetable, CalendarWriteError

    _log = _logging.getLogger("aura.gcal.timetable_sync")
    erp_id = _erp_id(identity)
    job_id = reserve_sync(erp_id, scope=scope, subject_code=subject_code)
    if job_id is None:
        return {"status": "already_running", "message": "Another sync is still running. Please try again in a minute."}

    def failed(status: str, message: str) -> dict:
        mark_failed(job_id, errors=[message])
        return {"status": status, "message": message}

    try:
        try:
            slots = timetable_service.get_effective_timetable(identity)["timetable"]
        except timetable_service.TimetableError as e:
            return failed("error", str(e))
        if follow and get_timetable_sync(erp_id) not in (SYNC_FULL, SYNC_PART):
            # An unsync may have completed while we waited for the job lease.
            mark_completed(job_id)
            return {"status": "not_synced"}
        if follow:
            slots = slots_to_follow(erp_id, slots)
        try:
            result = sync_timetable(
                erp_id, slots, scope=scope, subject_code=subject_code, on_progress=lambda: touch_job(job_id))
        except CalendarWriteError as e:
            _log.warning("Inline timetable sync failed for %s: %s", erp_id, e)
            return failed("error", "Google Calendar rejected or failed to process the sync request.")
        except CalendarNotLinked:
            return failed("calendar_not_connected", "Google Calendar is not connected.")
        except CalendarVaultError:
            return failed("error", "Stored Google Calendar credentials could not be read. Please reconnect.")
        if result.get("failed_slots") or result.get("failed_ops"):
            try:
                enqueue_failed_slots(
                    erp_id,
                    result.get("failed_slots") or [],
                    failed_ops=result.get("failed_ops"),
                )
            except Exception:
                _log.warning("Could not enqueue failed slots from inline sync for %s", erp_id, exc_info=True)
        mark_completed(job_id, **{k: result.get(k, 0) for k in ("created", "updated", "skipped", "removed")},
                       errors=result.get("errors"))
        return {"status": "synced", **result}
    except Exception:
        mark_failed(job_id, errors=["Unexpected error while syncing Google Calendar."])
        raise


def unsync(identity, *, keep_events: bool = False) -> dict:
    """Take the classes out of Google Calendar, or stop managing them, until the student presses Sync again."""
    erp_id = _erp_id(identity)
    if not is_linked(erp_id):
        return {"status": "calendar_not_connected"}
    from .sync_job import reserve_sync
    from .sync_status import mark_completed, mark_failed
    from .writer import unsync_all
    job_id = reserve_sync(erp_id, scope="unsync")
    if job_id is None:
        return {"status": "already_running", "message": "A sync is still running. Please try again in a minute."}
    try:
        end_timetable_sync(erp_id)
        removed = unsync_all(erp_id, keep_events=keep_events)
    except CalendarNotLinked:
        mark_failed(job_id, errors=["Google Calendar is not connected."])
        return {"status": "calendar_not_connected"}
    except Exception:
        mark_failed(job_id, errors=["Could not remove the classes from Google Calendar."])
        raise
    mark_completed(job_id, removed=removed)
    return {
        "status":       "unsynced",
        "removed":      removed,
        "events_kept":  keep_events,
    }


def resync_if_linked(identity) -> dict:
    """Best-effort Google Calendar refresh, called right after any
    timetable-changing action -- whether that action came from the
    dashboard's edit form or the chat agent's update_my_timetable /
    undo_timetable_change tools. Both callers funnel through here so there
    is exactly one place deciding "is this student's calendar linked with
    write access, and should we push the new timetable to it" -- same
    reasoning as preview()/apply() above.

    Does nothing for a student who never pressed Sync, or who removed their
    classes since.

    Deliberately does NOT prompt for a fresh confirm/OAuth step: if the
    student hasn't already granted calendar write access, this is a no-op
    rather than an error, since a small timetable edit shouldn't force a
    Google consent screen on someone who never asked to sync in the first
    place. And a failure here must never bubble up as a failure of the
    edit itself -- the timetable change already succeeded by the time this
    runs, so at worst the calendar is left stale until the next sync.
    """
    erp_id = _erp_id(identity)
    if not erp_id or not is_linked(erp_id) or not has_write_scope(erp_id):
        return {"status": "not_connected"}
    try:
        if get_timetable_sync(erp_id) not in (SYNC_FULL, SYNC_PART):
            return {"status": "not_synced"}
        return _sync_now(identity, follow=True)
    except Exception as e:  # noqa: BLE001 -- deliberately broad, see docstring
        import logging as _logging
        _logging.getLogger("aura.gcal.timetable_sync").warning(
            "Automatic calendar resync failed for %s: %s", erp_id, e
        )
        return {"status": "error", "message": "Could not sync timetable changes to Google Calendar right now."}
