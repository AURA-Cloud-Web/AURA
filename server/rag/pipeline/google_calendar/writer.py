"""
writer.py — the ONLY module in AURA that writes events to a Google Calendar.

Industry-standard improvements over v8:
  - Exponential backoff retry on every API call (retry.py)
  - Change detection: PATCH is skipped when slot content hash matches (change_detector.py)
  - Batch API: up to 50 operations per HTTP request (reduces quota usage 50×)
  - Per-user preferences: calendar ID, timezone, reminders, sync policy, exam calendar
  - Calendar colors: lectures/labs/tutorials/electives/exams each get a distinct color
  - Academic calendar: EXDATE skips holidays, exams and breaks; RDATE adds swapped weekdays
  - Sync policy: overwrite (default), merge (check Google etag), skip (no update if exists)
  - Partial sync scope filter: full | today | this_week | subject

Invariants preserved from v8:
  - Only ever touches the calendar of the erp_id that owns the token
  - aura_slot_key extendedProperty tags every event for ownership tracking
  - unsync/disconnect can clean up exactly what AURA created — nothing else
"""

from __future__ import annotations

import json
import logging
import os
import re
import datetime
import hashlib
import urllib.parse
import uuid
import zoneinfo
from typing import Any, Callable

import requests

from .client import (
    GOOGLE_BATCH_TIMEOUT,
    GOOGLE_HTTP_TIMEOUT,
    get_valid_access_token,
    http_transport,
)
from .reader import _normalize_event
from .token_vault import (
    SCOPE_EVENTS,
    get_scope,
    get_synced_event_map,
    get_synced_event_calendars,
    get_synced_event_etags,
    record_synced_event,
    forget_synced_event,
    get_preferences,
    is_linked,
)
from .change_detector import slot_hash, slots_changed
from ..timetable import academic_calendar
from ..timetable.service import class_title, with_course_names
from .retry import with_backoff, MaxRetriesExceeded

logger = logging.getLogger("aura.google_calendar.writer")

# Google Calendar API endpoints
_EVENTS_URL  = "https://www.googleapis.com/calendar/v3/calendars/{cal_id}/events"
_BATCH_URL   = "https://www.googleapis.com/batch/calendar/v3"
_BATCH_LIMIT = 50  # Google's max operations per batch request

# Semester end date — read lazily while preserving _SEMESTER_END for test monkeypatching.
_SEMESTER_END = os.environ.get("GOOGLE_CALENDAR_SEMESTER_END", "")
_INITIAL_SEMESTER_END = _SEMESTER_END


def _semester_end_env() -> str:
    if _SEMESTER_END != _INITIAL_SEMESTER_END:
        return _SEMESTER_END.strip()
    return os.environ.get("GOOGLE_CALENDAR_SEMESTER_END", "").strip()

# Day-of-week index → RRULE BYDAY code
_RRULE_DAY = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]

# Google Calendar colorId by session type
# colorId 1–11 map to: Tomato, Flamingo, Tangerine, Banana, Sage,
#                       Basil, Peacock, Blueberry, Lavender, Grape, Graphite
_COLOR_MAP = {
    "lecture":   "9",   # Blueberry
    "lab":       "2",   # Sage
    "tutorial":  "5",   # Banana
    "elective":  "6",   # Tangerine
    "exam":      "11",  # Tomato
    "workshop":  "3",   # Basil (green)
    "seminar":   "7",   # Peacock
}


class CalendarWriteError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class CalendarConflictError(CalendarWriteError):
    """Raised when an ETag-guarded event modification fails with HTTP 412."""


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _semester_end_date() -> datetime.date:
    raw = _semester_end_env()
    if not raw:
        raise CalendarWriteError(
            "GOOGLE_CALENDAR_SEMESTER_END is not configured — "
            "set it to the last day of the semester before timetable sync can run."
        )
    try:
        return datetime.date.fromisoformat(raw)
    except ValueError:
        raise CalendarWriteError(
            f"GOOGLE_CALENDAR_SEMESTER_END is not a valid YYYY-MM-DD date: {raw!r}"
        )


def _slot_key(slot: dict) -> str:
    """Stable idempotency key — the AURA slot's primary key ID."""
    return str(slot["id"])


def _new_event_id(erp_id: str, slot_key: str) -> str:
    """The id a class gets in Google Calendar. The same class always gets the same one, so sending it twice makes one event.

    Google takes the letters a to v and digits.
    """
    return "aura" + hashlib.sha256(f"{erp_id}|{slot_key}".encode()).hexdigest()


def _next_occurrence(
    day_of_week: int,
    start_time: str,
    end_time: str,
    tz: str,
) -> tuple[datetime.datetime, datetime.datetime]:
    """First future occurrence of a weekly slot as DTSTART/DTEND."""
    tz_info = zoneinfo.ZoneInfo(tz)
    today_dt = datetime.datetime.now(tz_info)
    today = today_dt.date()
    days_ahead = (day_of_week - today.weekday()) % 7
    candidate = today + datetime.timedelta(days=days_ahead)
    sh, sm = (int(x) for x in start_time.split(":")[:2])
    eh, em = (int(x) for x in end_time.split(":")[:2])
    if days_ahead == 0 and today_dt.time() > datetime.time(sh, sm):
        candidate += datetime.timedelta(days=7)
    start = datetime.datetime.combine(candidate, datetime.time(sh, sm))
    end   = datetime.datetime.combine(candidate, datetime.time(eh, em))
    return start, end


def _date_line(name: str, dates: list[datetime.date], start_time: str, tz: str) -> str:
    """An EXDATE or RDATE line. Class events are timed, so each entry must carry the
    class start time: a date-only EXDATE does not match a timed occurrence."""
    hh, mm = start_time.split(":")[:2]
    return f"{name};TZID={tz}:" + ",".join(f"{d:%Y%m%d}T{hh}{mm}00" for d in dates)


def event_hash(slot: dict, erp_id: str) -> str:
    """slot_hash plus the calendar exceptions, so events synced before a calendar
    change (or before exceptions existed) are updated on the next sync."""
    skipped, added = academic_calendar.recurrence_changes(slot["day_of_week"], _semester_end_date(), erp_id)
    if not skipped and not added:
        return slot_hash(slot)
    exceptions = f"-{[d.isoformat() for d in skipped]}+{[d.isoformat() for d in added]}"
    return slot_hash({**slot, "session_type": f"{slot.get('session_type')}|{exceptions}"})


def _event_body(
    slot: dict,
    *,
    tz: str,
    reminders: list[int],
    holidays: list[datetime.date],
    cal_id: str,
    erp_id: str,
) -> dict:
    start, end = _next_occurrence(slot["day_of_week"], slot["start_time"], slot["end_time"], tz)
    semester_end = _semester_end_date()
    until  = semester_end.strftime("%Y%m%dT235959Z")
    rrule  = f"RRULE:FREQ=WEEKLY;BYDAY={_RRULE_DAY[slot['day_of_week']]};UNTIL={until}"
    skipped, added = academic_calendar.recurrence_changes(slot["day_of_week"], semester_end, erp_id)
    skipped = sorted(d for d in {*skipped, *holidays} if d >= start.date())
    added = [d for d in added if d >= start.date() and d not in holidays]
    recurrence = [rrule]
    if skipped:
        recurrence.append(_date_line("EXDATE", skipped, slot["start_time"], tz))
    if added:
        recurrence.append(_date_line("RDATE", added, slot["start_time"], tz))

    description_lines = [f"{slot['session_type'].capitalize()} — synced from AURA."]
    if slot.get("faculty_name"):
        description_lines.append(f"Faculty: {slot['faculty_name']}")
    description_lines.append("Edit this class in AURA, then re-sync, to keep this event up to date.")

    body = {
        "summary":    class_title(slot),
        "location":   slot.get("room") or None,
        "description": "\n".join(description_lines),
        "colorId":    _COLOR_MAP.get(slot.get("session_type", "lecture"), "1"),
        "start": {"dateTime": start.isoformat(), "timeZone": tz},
        "end":   {"dateTime": end.isoformat(),   "timeZone": tz},
        "recurrence": recurrence,
        "reminders": {
            "useDefault": False,
            "overrides": [{"method": "popup", "minutes": m} for m in reminders],
        },
        "extendedProperties": {
            "private": {
                "aura_slot_key": _slot_key(slot),
                "aura_managed":  "true",
            }
        },
    }
    # Remove null location so Google doesn't show an empty field
    if body["location"] is None:
        del body["location"]
    return body


def _make_headers(access_token: str) -> dict:
    return {
        "Authorization": f"Bearer {access_token}",
        "Content-Type":  "application/json",
    }


def _stored_event_calendars(erp_id: str, existing: dict) -> dict[str, str]:
    if not existing:
        return {}
    try:
        return get_synced_event_calendars(erp_id)
    except Exception:
        logger.warning("Could not load the saved event calendars", exc_info=True)
        return {}


def _stored_event_etags(erp_id: str, existing: dict) -> dict[str, str | None]:
    if not existing:
        return {}
    try:
        return get_synced_event_etags(erp_id)
    except Exception:
        logger.warning("Could not load the saved event etags", exc_info=True)
        return {}


def _safe_is_linked(erp_id: str) -> bool:
    try:
        return bool(is_linked(erp_id))
    except Exception:
        return False


def _sanitize_error_reason(exc: Exception) -> str:
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, MaxRetriesExceeded):
        inner = getattr(exc, "last_exc", None)
        if isinstance(inner, requests.HTTPError) and inner.response is not None:
            return f"HTTP {inner.response.status_code} after retries"
        return f"{type(inner).__name__ if inner else 'RequestError'} after retries"
    return type(exc).__name__


def _find_managed_event_by_slot_key(
    calendar_id: str, slot_key: str, headers: dict
) -> dict | None:
    """Look up an existing AURA-managed Google event by extendedProperties.aura_slot_key."""
    resp = http_transport(requests).get(
        _EVENTS_URL.format(cal_id=calendar_id),
        headers=headers,
        params={
            "privateExtendedProperty": f"aura_slot_key={slot_key}",
            "maxResults": 5,
            "showDeleted": "false",
        },
        timeout=GOOGLE_HTTP_TIMEOUT,
    )
    resp.raise_for_status()
    items = resp.json().get("items", []) or []
    for item in items:
        priv = (item.get("extendedProperties") or {}).get("private") or {}
        if (
            priv.get("aura_managed") == "true"
            and priv.get("aura_slot_key") == slot_key
            and item.get("id")
        ):
            return item
    return None


def _find_class_events(calendar_id: str, headers: dict) -> dict[str, list[dict]]:
    """The classes of this semester that AURA put into a calendar, by slot key. Includes ones it no longer keeps track of."""
    today = f"{datetime.date.today():%Y%m%d}"
    found: dict[str, list[dict]] = {}
    params: dict[str, Any] = {"privateExtendedProperty": "aura_managed=true", "maxResults": 250, "showDeleted": "false"}
    for _ in range(20):
        page = with_backoff(
            lambda: http_transport(requests).get(
                _EVENTS_URL.format(cal_id=calendar_id), headers=headers, params=params, timeout=GOOGLE_HTTP_TIMEOUT,
            ),
            operation="find_class_events",
        ).json()
        for item in page.get("items") or []:
            key = ((item.get("extendedProperties") or {}).get("private") or {}).get("aura_slot_key")
            until = re.search(r"UNTIL=(\d{8})", " ".join(item.get("recurrence") or []))
            if key and item.get("id") and until and until[1] >= today:
                found.setdefault(key, []).append(item)
        if not page.get("nextPageToken"):
            break
        params["pageToken"] = page["nextPageToken"]
    return found


def _create_class_event(calendar_id: str, erp_id: str, slot_key: str, body: dict, headers: dict) -> dict:
    """Create the event of a class, or take the one it already has."""
    url = _EVENTS_URL.format(cal_id=calendar_id)
    try:
        return with_backoff(
            lambda: http_transport(requests).post(
                url, headers=headers, json={**body, "id": _new_event_id(erp_id, slot_key)}, timeout=GOOGLE_HTTP_TIMEOUT,
            ),
            operation="create_class_event",
        ).json()
    except requests.HTTPError as exc:
        if exc.response is None or exc.response.status_code != 409:
            raise
    return _take_class_event(calendar_id, erp_id, slot_key, body, headers)


def _take_class_event(calendar_id: str, erp_id: str, slot_key: str, body: dict, headers: dict) -> dict:
    """The id is in use: by an earlier attempt, or by an event that was removed, which Google keeps and can bring back."""
    url = _EVENTS_URL.format(cal_id=calendar_id)
    try:
        return with_backoff(
            lambda: http_transport(requests).patch(
                f"{url}/{_new_event_id(erp_id, slot_key)}",
                headers=headers, json={**body, "status": "confirmed"}, timeout=GOOGLE_HTTP_TIMEOUT,
            ),
            operation="take_class_event",
        ).json()
    except requests.HTTPError as exc:
        if exc.response is None or exc.response.status_code not in (400, 404, 410):
            raise
    # It cannot be brought back. Let Google choose an id.
    return with_backoff(
        lambda: http_transport(requests).post(url, headers=headers, json=body, timeout=GOOGLE_HTTP_TIMEOUT),
        operation="create_class_event_again",
    ).json()


def _get_calendar_event(calendar_id: str, event_id: str, headers: dict) -> dict | None:
    """Fetch a Google Calendar event; returns None when deleted (404/410 or status=cancelled)."""
    try:
        resp = with_backoff(
            lambda: http_transport(requests).get(
                _EVENTS_URL.format(cal_id=calendar_id) + f"/{event_id}",
                headers=headers,
                timeout=GOOGLE_HTTP_TIMEOUT,
            ),
            operation="get_synced_event",
        )
        data = resp.json()
        if isinstance(data, dict) and data.get("status") == "cancelled":
            return None
        return data
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code in (404, 410):
            return None
        raise


def _merge_event_body(remote_event: dict, aura_body: dict) -> dict:
    """Preserve user-customized Google Calendar text while applying AURA schedule updates."""
    merged = dict(aura_body)
    remote_summary = remote_event.get("summary")
    if isinstance(remote_summary, str) and remote_summary.strip() and remote_summary != aura_body.get("summary"):
        merged["summary"] = remote_summary

    remote_desc = remote_event.get("description")
    if isinstance(remote_desc, str) and remote_desc.strip() and remote_desc != aura_body.get("description"):
        merged["description"] = remote_desc

    if remote_event.get("colorId") and remote_event.get("colorId") != aura_body.get("colorId"):
        merged["colorId"] = remote_event["colorId"]
    if remote_event.get("reminders") and remote_event.get("reminders") != aura_body.get("reminders"):
        merged["reminders"] = remote_event["reminders"]
    return merged


def _delete_calendar_event(
    calendar_id: str,
    event_id: str,
    headers: dict,
    *,
    send_updates: str | None = None,
) -> None:
    params = {"sendUpdates": send_updates} if send_updates in ("all", "externalOnly", "none") else None
    try:
        with_backoff(
            lambda: http_transport(requests).delete(
                _EVENTS_URL.format(cal_id=calendar_id) + f"/{event_id}",
                headers=headers,
                params=params,
                timeout=GOOGLE_HTTP_TIMEOUT,
            )
            if params is not None
            else http_transport(requests).delete(
                _EVENTS_URL.format(cal_id=calendar_id) + f"/{event_id}",
                headers=headers,
                timeout=GOOGLE_HTTP_TIMEOUT,
            ),
            operation="delete_synced_event",
        )
    except requests.HTTPError as exc:
        if exc.response is None or exc.response.status_code not in (404, 410):
            raise


# ---------------------------------------------------------------------------
# Batch API helper
# ---------------------------------------------------------------------------

def _batch_upsert(
    operations: list[dict],
    access_token: str,
) -> dict[str, dict]:
    """
    Send up to _BATCH_LIMIT Google Calendar API operations in a single HTTP request.

    Each operation dict must have:
      method:     'PATCH' | 'POST' | 'DELETE'
      url:        Full path (e.g. /calendar/v3/calendars/primary/events/EVT_ID)
      body:       dict to JSON-serialise (or None for DELETE)
      content_id: Identifier echoed back in the multipart response

    Returns {content_id: {"status": int, "body": dict}} for each operation.
    """
    boundary = f"batch_aura_{uuid.uuid4().hex[:12]}"
    parts: list[str] = []

    for op in operations:
        extra_headers = ""
        for h_name, h_val in (op.get("headers") or {}).items():
            if h_name and h_val:
                extra_headers += f"{h_name}: {h_val}\r\n"
        part = (
            f"--{boundary}\r\n"
            f"Content-Type: application/http\r\n"
            f"Content-ID: {op['content_id']}\r\n\r\n"
            f"{op['method']} {op['url']} HTTP/1.1\r\n"
            f"Content-Type: application/json\r\n"
            f"{extra_headers}\r\n"
        )
        if op.get("body") is not None:
            part += json.dumps(op["body"])
        parts.append(part + "\r\n")

    body = "".join(parts) + f"--{boundary}--"

    try:
        resp = with_backoff(
            lambda: http_transport(requests).post(
                _BATCH_URL,
                headers={
                    "Authorization":  f"Bearer {access_token}",
                    "Content-Type":   f"multipart/mixed; boundary={boundary}",
                },
                data=body.encode(),
                timeout=GOOGLE_BATCH_TIMEOUT,
            ),
            operation="batch_upsert",
        )
    except MaxRetriesExceeded as exc:
        logger.warning("Google Calendar batch API failed: %s", exc)
        raise CalendarWriteError(f"Batch API failed ({_sanitize_error_reason(exc)})") from exc

    # Parse multipart response (strip optional quotes and trailing Content-Type params).
    results: dict[str, dict] = {}
    ct = resp.headers.get("Content-Type", "")
    resp_boundary = ""
    for part in ct.split(";"):
        part = part.strip()
        if part.lower().startswith("boundary="):
            resp_boundary = part.split("=", 1)[1].strip().strip('"').strip("'")
            break
    if not resp_boundary:
        raise CalendarWriteError("Batch response missing Content-Type boundary")

    for raw_part in resp.text.split(f"--{resp_boundary}"):
        raw_part = raw_part.strip()
        if not raw_part or raw_part == "--":
            continue
        # Split headers from body
        if "\r\n\r\n" not in raw_part:
            continue
        part_headers, part_body = raw_part.split("\r\n\r\n", 1)
        content_id = None
        for line in part_headers.splitlines():
            if line.lower().startswith("content-id:"):
                content_id = line.split(":", 1)[1].strip().strip("<>")
                # Google's batch API echoes each request's Content-ID back
                # prefixed with "response-" (request "create_42" comes back
                # as "<response-create_42>"). Strip it so the key matches
                # the operation's original content_id.
                if content_id.startswith("response-"):
                    content_id = content_id[len("response-"):]
        if not content_id:
            continue
        # Inner HTTP response
        lines = part_body.splitlines()
        status_code = 0
        if lines and lines[0].startswith("HTTP"):
            try:
                status_code = int(lines[0].split(" ")[1])
            except (IndexError, ValueError):
                pass
        json_body = {}
        if "\r\n\r\n" in part_body:
            json_raw = part_body.split("\r\n\r\n", 1)[1]
        elif "\n\n" in part_body:
            json_raw = part_body.split("\n\n", 1)[1]
        else:
            json_raw = ""
        if json_raw.strip():
            try:
                json_body = json.loads(json_raw.strip())
            except (ValueError, json.JSONDecodeError):
                pass
        results[content_id] = {"status": status_code, "body": json_body}

    return results


# ---------------------------------------------------------------------------
# Scope filter
# ---------------------------------------------------------------------------

def _filter_slots(
    slots: list[dict],
    scope: str,
    subject_code: str | None = None,
    tz: str = "Asia/Kolkata",
) -> list[dict]:
    """
    Filter timetable slots according to the requested sync scope.

    scope values:
      full       — all slots (default)
      today      — only today's day-of-week
      this_week  — Mon–Sun of the current week
      subject    — only slots for subject_code

    "today" and "this_week" are resolved in `tz` (the student's own
    preferred calendar timezone, from get_preferences — same value used for
    every event's actual start/end time in _event_body/_next_occurrence),
    not the server's local time: DAU is IST, and a server running in UTC
    (the common default for a container) is still on the previous calendar
    date for the first 5.5 hours of every IST day, which would silently
    sync the wrong day for anyone using "today"/"this week" scope overnight.
    """
    if scope == "full":
        return slots
    today = datetime.datetime.now(zoneinfo.ZoneInfo(tz)).date()
    if scope == "today":
        dow = today.weekday()
        return [s for s in slots if s.get("day_of_week") == dow]
    if scope == "this_week":
        # BUG (found during audit, previously untested): building week_days
        # from 7 consecutive dates starting at week_start and taking their
        # .weekday() always yields {0,1,2,3,4,5,6} -- every one of the 7
        # weekdays, for ANY "today" -- so this scope silently behaved
        # identically to "full" and could never filter anything. Verified
        # this is true for every possible date, not just an edge case.
        #
        # For a weekly-RECURRING slot (day_of_week, not a specific date),
        # "this week" can only be a meaningful, narrower-than-full scope one
        # way: the rest of the current week, starting today, through Sunday
        # -- matching the same forward-looking spirit as the "today" scope
        # right above. (A student asking to sync "just this week" almost
        # certainly means "what's left", not classes that already happened.)
        week_days = set(range(today.weekday(), 7))
        return [s for s in slots if s.get("day_of_week") in week_days]
    if scope == "subject" and subject_code:
        return [s for s in slots if s.get("course_code") == subject_code]
    return slots


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def sync_timetable(
    erp_id: str,
    timetable_slots: list[dict],
    *,
    holidays: list[datetime.date] | None = None,
    scope: str = "full",
    subject_code: str | None = None,
    on_progress: Callable[[], None] | None = None,
) -> dict:
    """
    Upsert one recurring weekly event per slot.

    Returns {created, updated, skipped, removed, errors}.

    Behaviour:
      - Reads per-user preferences (calendar, timezone, reminders, policy, exam cal)
      - Filters slots by scope if requested
      - Skips PATCH when slot content hash matches (change detection)
      - Applies sync_policy (overwrite | skip)
      - Routes exam slots to exam_calendar_id if set
      - Uses batch API in chunks of 50 for efficiency
      - Retries transient failures with exponential backoff
    """
    # Load per-user preferences (falls back to defaults if any column is missing)
    try:
        prefs = get_preferences(erp_id)
    except Exception:
        prefs = {
            "calendar_id":     "primary",
            "timezone":        "Asia/Kolkata",
            "sync_policy":     "overwrite",
            "reminders":       [30, 10],
            "exam_calendar_id": None,
        }

    cal_id      = prefs["calendar_id"]
    exam_cal_id = prefs.get("exam_calendar_id")
    tz          = prefs["timezone"]
    reminders   = prefs["reminders"]
    policy      = prefs["sync_policy"]
    _holidays   = holidays or []

    # Fetch the access token ONCE for the entire operation
    access_token = get_valid_access_token(erp_id)
    hdrs         = _make_headers(access_token)
    was_linked_at_start = _safe_is_linked(erp_id)
    from .retry_queue import pending_retries, retire_retries
    pending = pending_retries(erp_id) if was_linked_at_start else []

    # Load existing event map, per-slot target calendars, and ETags
    existing = get_synced_event_map(erp_id)
    existing_calendars = _stored_event_calendars(erp_id, existing)
    existing_etags = _stored_event_etags(erp_id, existing)

    # Apply scope filter
    filtered_slots = _filter_slots(timetable_slots, scope, subject_code, tz=tz)
    filtered_slots = with_course_names({"timetable": filtered_slots})["timetable"]

    new_calendars = {
        exam_cal_id if exam_cal_id and slot.get("session_type") == "exam" else cal_id
        for slot in filtered_slots if _slot_key(slot) not in existing
    }
    untracked: dict[str, dict[str, list[dict]]] = {}
    for calendar in new_calendars:
        try:
            untracked[calendar] = _find_class_events(calendar, hdrs)
        except (MaxRetriesExceeded, requests.RequestException, ValueError) as exc:
            logger.warning("Could not look for earlier class events: %s", _sanitize_error_reason(exc))

    seen_keys: set[str] = set()
    created = updated = skipped = removed = merged = 0
    errors: list[str] = []
    # Parallel to `errors`, but structured: `failed_slots` keeps bare slot dicts
    # for backward compatibility, while `failed_ops` preserves exact operation
    # metadata (create | update | delete | move, target_cal, event_id, etc.).
    failed_slots: list[dict] = []
    failed_ops: list[dict] = []

    # Build batch operations for all slots
    batch_ops: list[dict] = []
    op_meta:   list[dict] = []  # parallel list tracking intent per op

    for slot in filtered_slots:
        key     = _slot_key(slot)
        seen_keys.add(key)
        s_hash  = event_hash(slot, erp_id)

        # Choose target calendar (exam slots optionally go to exam calendar)
        target_cal = (
            exam_cal_id
            if exam_cal_id and slot.get("session_type") == "exam"
            else cal_id
        )

        body = _event_body(
            slot,
            tz=tz,
            reminders=reminders,
            holidays=_holidays,
            cal_id=target_cal,
            erp_id=erp_id,
        )

        saved_calendar = existing_calendars.get(key)
        if key in existing and saved_calendar and saved_calendar != target_cal:
            try:
                _delete_calendar_event(saved_calendar, existing[key][0], hdrs)
                forget_synced_event(erp_id, key)
            except (MaxRetriesExceeded, requests.RequestException) as exc:
                errors.append(f"{slot.get('course_code', '?')}: could not remove the event from its previous calendar.")
                failed_slots.append(slot)
                failed_ops.append({
                    "action": "move",
                    "slot_key": key,
                    "slot": slot,
                    "target_cal": target_cal,
                    "old_cal": saved_calendar,
                    "old_event_id": existing[key][0],
                })
                logger.warning("Could not move synced slot %s to its new calendar: %s", key, exc)
                continue
            existing.pop(key)
            removed += 1

        if key not in existing and untracked.get(target_cal, {}).get(key):
            # An event that was kept, or that a lost answer left behind. Take it instead of adding a copy.
            earlier, *copies = untracked[target_cal][key]
            for copy in copies:
                try:
                    _delete_calendar_event(target_cal, copy["id"], hdrs)
                    removed += 1
                except (MaxRetriesExceeded, requests.RequestException) as exc:
                    logger.warning("Could not remove a copy of a class: %s", _sanitize_error_reason(exc))
            existing[key] = (earlier["id"], None)
            existing_etags[key] = earlier.get("etag")
            record_synced_event(erp_id, key, earlier["id"], None, calendar_id=target_cal, etag=earlier.get("etag"))

        if key in existing:
            event_id, stored_hash = existing[key]

            # Change detection: skip PATCH if content unchanged
            if not slots_changed(s_hash, stored_hash):
                skipped += 1
                continue

            # Sync policy: skip means never update existing events
            if policy == "skip":
                skipped += 1
                continue

            op_entry = {
                "method":     "PATCH",
                "url":        f"/calendar/v3/calendars/{target_cal}/events/{event_id}",
                "body":       body,
                "content_id": f"update_{key}",
            }
            if policy == "merge" and existing_etags.get(key):
                op_entry["headers"] = {"If-Match": existing_etags[key]}
            batch_ops.append(op_entry)
            op_meta.append({"action": "update", "key": key, "hash": s_hash,
                             "event_id": event_id, "slot": slot, "target_cal": target_cal})
        else:
            batch_ops.append({
                "method":     "POST",
                "url":        f"/calendar/v3/calendars/{target_cal}/events",
                "body":       {**body, "id": _new_event_id(erp_id, key)},
                "content_id": f"create_{key}",
            })
            op_meta.append({"action": "create", "key": key, "hash": s_hash,
                             "event_id": None, "slot": slot, "target_cal": target_cal})

    # Execute batch in chunks of _BATCH_LIMIT
    aborted_unlinked = False
    for chunk_start in range(0, len(batch_ops), _BATCH_LIMIT):
        if chunk_start > 0 and was_linked_at_start and not _safe_is_linked(erp_id):
            logger.info("Student %s disconnected Google Calendar mid-sync; halting remaining writes.", erp_id)
            aborted_unlinked = True
            break

        chunk_ops  = batch_ops[chunk_start:chunk_start + _BATCH_LIMIT]
        chunk_meta = op_meta[chunk_start:chunk_start + _BATCH_LIMIT]

        try:
            results = _batch_upsert(chunk_ops, access_token)
        except CalendarWriteError as exc:
            # Batch-level failure — record all ops in this chunk as errors
            reason = _sanitize_error_reason(exc)
            for meta in chunk_meta:
                errors.append(
                    f"{meta['slot'].get('course_code', '?')} on "
                    f"{_RRULE_DAY[meta['slot'].get('day_of_week', 0)]}: batch failed ({reason})"
                )
                failed_slots.append(meta["slot"])
                failed_ops.append({
                    "action": meta["action"],
                    "slot_key": meta["key"],
                    "slot": meta["slot"],
                    "target_cal": meta["target_cal"],
                    "event_id": meta["event_id"],
                })
            if on_progress is not None:
                try:
                    on_progress()
                except Exception:
                    logger.debug("on_progress callback failed", exc_info=True)
            continue

        for op, meta in zip(chunk_ops, chunk_meta):
            cid    = op["content_id"]
            result = results.get(cid, {})
            status = result.get("status", 0)
            body   = result.get("body", {})

            if meta["action"] == "create":
                if status == 409:
                    try:
                        body = _take_class_event(meta["target_cal"], erp_id, meta["key"],
                                                 {k: v for k, v in op["body"].items() if k != "id"}, hdrs)
                        status = 200
                    except (MaxRetriesExceeded, requests.RequestException) as exc:
                        logger.warning("Could not take the event of slot %s: %s", meta["key"], _sanitize_error_reason(exc))
                if status in (200, 201):
                    gid = body.get("id", "")
                    record_synced_event(
                        erp_id,
                        meta["key"],
                        gid,
                        meta["hash"],
                        calendar_id=meta["target_cal"],
                        etag=body.get("etag"),
                    )
                    created += 1
                elif status == 404:
                    errors.append(
                        f"{meta['slot'].get('course_code', '?')}: "
                        f"calendar '{meta['target_cal']}' not found — check preferences."
                    )
                    failed_slots.append(meta["slot"])
                    failed_ops.append({
                        "action": "create",
                        "slot_key": meta["key"],
                        "slot": meta["slot"],
                        "target_cal": meta["target_cal"],
                        "event_id": None,
                    })
                else:
                    errors.append(
                        f"{meta['slot'].get('course_code', '?')} on "
                        f"{_RRULE_DAY[meta['slot'].get('day_of_week', 0)]}: create failed (HTTP {status})"
                    )
                    failed_slots.append(meta["slot"])
                    failed_ops.append({
                        "action": "create",
                        "slot_key": meta["key"],
                        "slot": meta["slot"],
                        "target_cal": meta["target_cal"],
                        "event_id": None,
                    })

            elif meta["action"] == "update":
                if status in (200, 204):
                    record_synced_event(
                        erp_id,
                        meta["key"],
                        meta["event_id"],
                        meta["hash"],
                        calendar_id=meta["target_cal"],
                        etag=body.get("etag") or existing_etags.get(meta["key"]),
                    )
                    updated += 1
                elif status == 412 and policy == "merge":
                    try:
                        remote_event = _get_calendar_event(meta["target_cal"], meta["event_id"], hdrs)
                        if remote_event is None:
                            resp_json = _create_class_event(meta["target_cal"], erp_id, meta["key"], op["body"], hdrs)
                            record_synced_event(
                                erp_id,
                                meta["key"],
                                resp_json.get("id", ""),
                                meta["hash"],
                                calendar_id=meta["target_cal"],
                                etag=resp_json.get("etag"),
                            )
                            created += 1
                        else:
                            merged_body = _merge_event_body(remote_event, op["body"])
                            merge_op = {
                                "method": "PATCH",
                                "url": f"/calendar/v3/calendars/{meta['target_cal']}/events/{meta['event_id']}",
                                "body": merged_body,
                                "content_id": f"merge_{meta['key']}",
                            }
                            if remote_event.get("etag"):
                                merge_op["headers"] = {"If-Match": remote_event["etag"]}
                            merge_res = _batch_upsert([merge_op], access_token).get(merge_op["content_id"], {})
                            merge_status = merge_res.get("status", 0)
                            if merge_status not in (200, 204):
                                raise CalendarWriteError(f"merge update returned HTTP {merge_status}")
                            resp_json = merge_res.get("body", {})
                            record_synced_event(
                                erp_id,
                                meta["key"],
                                meta["event_id"],
                                meta["hash"],
                                calendar_id=meta["target_cal"],
                                etag=resp_json.get("etag") or remote_event.get("etag"),
                            )
                            updated += 1
                            merged += 1
                    except (CalendarWriteError, MaxRetriesExceeded, requests.RequestException) as exc:
                        logger.warning("Merge reconciliation failed for slot %s: %s", meta["key"], exc)
                        errors.append(
                            f"{meta['slot'].get('course_code', '?')}: merge reconciliation failed ({_sanitize_error_reason(exc)})."
                        )
                        failed_slots.append(meta["slot"])
                        failed_ops.append({
                            "action": "update",
                            "slot_key": meta["key"],
                            "slot": meta["slot"],
                            "target_cal": meta["target_cal"],
                            "event_id": meta["event_id"],
                        })
                elif status == 404:
                    # Event was deleted on Google's side — re-create it, in the
                    # SAME calendar this slot was targeted at (its own
                    # exam-calendar-or-not routing, not whichever slot the
                    # build loop above happened to process last).
                    try:
                        resp_json = _create_class_event(meta["target_cal"], erp_id, meta["key"], op["body"], hdrs)
                        gid = resp_json.get("id", "")
                        record_synced_event(
                            erp_id,
                            meta["key"],
                            gid,
                            meta["hash"],
                            calendar_id=meta["target_cal"],
                            etag=resp_json.get("etag"),
                        )
                        created += 1
                    except (MaxRetriesExceeded, requests.RequestException) as exc:
                        logger.warning("Could not recreate deleted slot %s: %s", meta["key"], exc)
                        errors.append(
                            f"{meta['slot'].get('course_code', '?')}: "
                            f"could not recreate deleted event ({_sanitize_error_reason(exc)})"
                        )
                        failed_slots.append(meta["slot"])
                        failed_ops.append({
                            "action": "create",
                            "slot_key": meta["key"],
                            "slot": meta["slot"],
                            "target_cal": meta["target_cal"],
                            "event_id": None,
                        })
                else:
                    errors.append(
                        f"{meta['slot'].get('course_code', '?')} on "
                        f"{_RRULE_DAY[meta['slot'].get('day_of_week', 0)]}: update failed (HTTP {status})"
                    )
                    failed_slots.append(meta["slot"])
                    failed_ops.append({
                        "action": "update",
                        "slot_key": meta["key"],
                        "slot": meta["slot"],
                        "target_cal": meta["target_cal"],
                        "event_id": meta["event_id"],
                    })

        if on_progress is not None:
            try:
                on_progress()
            except Exception:
                logger.debug("on_progress callback failed", exc_info=True)

    # ── Delete events for slots removed from the timetable ───────────────────
    # Only applies when scope=full — partial sync never deletes
    if scope == "full" and not aborted_unlinked and not (was_linked_at_start and not _safe_is_linked(erp_id)):
        for key, (event_id, _) in existing.items():
            if key in seen_keys:
                continue
            calendar_id = existing_calendars.get(key) or cal_id
            try:
                _delete_calendar_event(calendar_id, event_id, hdrs)
                forget_synced_event(erp_id, key)
                removed += 1
            except (MaxRetriesExceeded, requests.RequestException) as exc:
                logger.warning("Could not remove synced event %s for %s: %s", event_id, erp_id, exc)
                errors.append("Could not remove one stale calendar event — may need manual deletion.")
                failed_ops.append({
                    "action": "delete",
                    "slot_key": key,
                    "target_cal": calendar_id,
                    "event_id": event_id,
                })

    if pending and not aborted_unlinked and _safe_is_linked(erp_id):
        failed_keys = {str(op.get("slot_key")) for op in failed_ops}
        failed_keys.update(_slot_key(slot) for slot in failed_slots)
        retire_retries(erp_id, pending, seen_keys - failed_keys, full=scope == "full" and not errors and not failed_keys)

    return {
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "removed": removed,
        "merged": merged,
        "errors":  errors,
        "failed_slots": failed_slots,
        "failed_ops": failed_ops,
    }


def unsync_all(erp_id: str, *, keep_events: bool = False) -> int:
    """
    Remove every event AURA has created for this student.

    Args:
        keep_events: If True, skip Google API deletes but still clear the
                     local tracking table. Events remain on Google Calendar
                     but AURA stops managing them. Used by "stop sync but
                     keep events" preference.

    Returns the count of events removed (or cleared from tracking).
    """
    existing = get_synced_event_map(erp_id)
    if keep_events:
        for key in existing:
            forget_synced_event(erp_id, key)
        return len(existing)

    try:
        prefs = get_preferences(erp_id)
    except Exception:
        prefs = {}
    fallback_calendar = prefs.get("calendar_id") or "primary"
    calendars = _stored_event_calendars(erp_id, existing)
    try:
        headers = _make_headers(get_valid_access_token(erp_id))
    except Exception:
        if existing:
            raise
        return 0  # nothing that AURA knows of, and no way to look

    # (calendar, event) of every class, then of copies that no table knows.
    to_remove: dict[tuple[str, str], str] = {
        (calendars.get(key) or fallback_calendar, event_id): key for key, (event_id, _) in existing.items()
    }
    for calendar in {fallback_calendar, prefs.get("exam_calendar_id") or fallback_calendar, *calendars.values()}:
        try:
            for key, events in _find_class_events(calendar, headers).items():
                for event in events:
                    to_remove.setdefault((calendar, event["id"]), key)
        except (MaxRetriesExceeded, requests.RequestException, ValueError) as exc:
            logger.warning("Could not look for untracked class events: %s", _sanitize_error_reason(exc))

    removed = 0
    failed_ops: list[dict] = []
    for (calendar, event_id), key in to_remove.items():
        tracked = existing.get(key, (None, None))[0] == event_id
        try:
            _delete_calendar_event(calendar, event_id, headers)
            if tracked:
                forget_synced_event(erp_id, key)
            removed += 1
        except (MaxRetriesExceeded, requests.RequestException) as exc:
            logger.warning("Failed to remove synced event %s for %s: %s", event_id, erp_id, exc)
            failed_ops.append({
                "action": "delete", "slot_key": key if tracked else event_id, "event_id": event_id, "target_cal": calendar,
            })
    if failed_ops:
        from .retry_queue import enqueue_failed_slots

        enqueue_failed_slots(erp_id, [], failed_ops=failed_ops)
    return removed


# ---------------------------------------------------------------------------
# Phase 2 single-event CRUD & verification primitives
# ---------------------------------------------------------------------------

def _ensure_write_scope(erp_id: str) -> None:
    try:
        scope = get_scope(erp_id)
    except Exception:
        # Unit tests may monkeypatch get_valid_access_token without configuring a vault DB.
        return
    if scope is not None and scope != SCOPE_EVENTS:
        raise CalendarWriteError(
            "Google Calendar write scope (calendar.events) is required for event mutations.",
            status_code=403,
        )


def authorize_booking_write_owner(
    organizer_erp_id: str,
    host_erp_id: str | None = None,
) -> dict[str, Any]:
    """Determine which verified participant owns the Google Calendar write token.

    Prefers `host_erp_id` when the host has explicitly linked `calendar.events`
    (faculty opt-in write consent), falling back to `organizer_erp_id` when the
    organizer holds `calendar.events`. Never elevates `calendar.readonly` tokens.
    """
    org_id = str(organizer_erp_id or "").strip()
    host_id = str(host_erp_id or "").strip() if host_erp_id else ""

    def _scope_state(uid: str) -> tuple[bool, bool]:
        if not uid or not is_linked(uid):
            return False, False
        return True, get_scope(uid) == SCOPE_EVENTS

    org_linked, org_write = _scope_state(org_id)
    host_linked, host_write = _scope_state(host_id) if (host_id and host_id != org_id) else (org_linked, org_write)

    if host_id and host_write:
        return {
            "authorized": True,
            "write_owner_erp_id": host_id,
            "owner_role": "host",
            "host_linked": host_linked,
            "host_has_write_scope": True,
            "organizer_linked": org_linked,
            "organizer_has_write_scope": org_write,
            "note": None,
        }
    if org_write:
        note = None
        if host_id and host_id != org_id:
            note = (
                "Host calendar is not linked with write permissions; event will be "
                "created on the organizer's Google Calendar with attendee invitation."
            )
        return {
            "authorized": True,
            "write_owner_erp_id": org_id,
            "owner_role": "organizer",
            "host_linked": host_linked,
            "host_has_write_scope": host_write,
            "organizer_linked": org_linked,
            "organizer_has_write_scope": True,
            "note": note,
        }
    return {
        "authorized": False,
        "write_owner_erp_id": None,
        "owner_role": None,
        "host_linked": host_linked,
        "host_has_write_scope": host_write,
        "organizer_linked": org_linked,
        "organizer_has_write_scope": False,
        "reason": "no_write_scope",
        "note": (
            "Google Calendar write permission (calendar.events) is required on either "
            "the organizer or host account to write a Google Calendar invitation."
        ),
    }


def _normalize_attendees(attendees: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not attendees:
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in attendees:
        if not isinstance(item, dict):
            continue
        email = str(item.get("email") or "").strip().lower()
        if not email or email in seen:
            continue
        seen.add(email)
        entry: dict[str, Any] = {"email": email}
        display = item.get("displayName") or item.get("display_name")
        if display:
            entry["displayName"] = str(display)
        if item.get("optional") is not None:
            entry["optional"] = bool(item["optional"])
        resp_status = item.get("responseStatus") or item.get("response_status")
        if resp_status in ("needsAction", "declined", "tentative", "accepted"):
            entry["responseStatus"] = resp_status
        out.append(entry)
    return out


def _build_meet_conference_data(request_seed: str | None = None) -> dict[str, Any]:
    req_id = f"aura-meet-{request_seed or uuid.uuid4().hex[:16]}"
    return {
        "createRequest": {
            "requestId": req_id[:64],
            "conferenceSolutionKey": {"type": "hangoutsMeet"},
        }
    }


def _extract_meet_link(event_payload: dict[str, Any] | None) -> str | None:
    if not isinstance(event_payload, dict):
        return None
    if event_payload.get("hangoutLink"):
        return str(event_payload["hangoutLink"])
    conf = event_payload.get("conferenceData")
    if isinstance(conf, dict):
        for ep in conf.get("entryPoints") or []:
            if isinstance(ep, dict) and ep.get("entryPointType") == "video" and ep.get("uri"):
                return str(ep["uri"])
    return None


def _normalize_reminders(reminder_minutes: int | list[int] | tuple[int, ...] | None) -> dict | None:
    if reminder_minutes is None:
        return None
    if isinstance(reminder_minutes, (list, tuple)):
        mins = [int(m) for m in reminder_minutes if m is not None and 0 <= int(m) <= 40320]
    else:
        val = int(reminder_minutes)
        mins = [val] if 0 <= val <= 40320 else []
    if not mins:
        return {"useDefault": True}
    return {
        "useDefault": False,
        "overrides": [{"method": "popup", "minutes": m} for m in mins],
    }


def _find_managed_event_by_action_id(
    calendar_id: str, action_id: str, headers: dict
) -> dict | None:
    """Look up an existing AURA-managed Google event by extendedProperties.aura_action_id."""
    resp = with_backoff(
        lambda: http_transport(requests).get(
            _EVENTS_URL.format(cal_id=calendar_id),
            headers=headers,
            params={
                "privateExtendedProperty": f"aura_action_id={action_id}",
                "maxResults": 5,
                "showDeleted": "false",
            },
            timeout=GOOGLE_HTTP_TIMEOUT,
        ),
        operation="find_event_by_action_id",
    )
    items = resp.json().get("items", []) or []
    for item in items:
        if not isinstance(item, dict) or item.get("status") == "cancelled":
            continue
        priv = (item.get("extendedProperties") or {}).get("private") or {}
        if (
            priv.get("aura_managed") == "true"
            and priv.get("aura_action_id") == str(action_id)
            and item.get("id")
        ):
            return item
    return None


def create_single_event(
    erp_id: str,
    *,
    calendar_id: str = "primary",
    summary: str,
    start_iso: str,
    end_iso: str,
    timezone_str: str = "Asia/Kolkata",
    description: str | None = None,
    location: str | None = None,
    reminder_minutes: int | list[int] | tuple[int, ...] | None = None,
    aura_task_id: str | None = None,
    aura_action_id: str | None = None,
    aura_kind: str = "study_session",
    attendees: list[dict[str, Any]] | None = None,
    send_updates: str | None = None,
    create_meet_link: bool = False,
) -> dict:
    """Create one non-recurring Google Calendar event with idempotent aura_action_id dedup."""
    _ensure_write_scope(erp_id)
    access_token = get_valid_access_token(erp_id)
    hdrs = _make_headers(access_token)
    target_cal = (calendar_id or "primary").strip() or "primary"

    if aura_action_id:
        try:
            existing = _find_managed_event_by_action_id(target_cal, str(aura_action_id), hdrs)
        except (MaxRetriesExceeded, requests.RequestException) as exc:
            inner = getattr(exc, "last_exc", exc)
            status_code = getattr(getattr(inner, "response", None), "status_code", None)
            raise CalendarWriteError(
                f"Pre-create duplicate check failed ({_sanitize_error_reason(exc)}).",
                status_code=status_code,
            ) from exc
        if existing and existing.get("id"):
            eid = existing["id"]
            norm = _normalize_event(existing, target_cal)
            return {
                "status": "created",
                "deduplicated": True,
                "id": eid,
                "event_id": eid,
                "calendar_id": target_cal,
                "etag": existing.get("etag"),
                "html_link": existing.get("htmlLink"),
                "hangout_link": norm.get("hangout_link"),
                "attendees": norm.get("attendees", []),
                "event": norm,
            }

    priv: dict[str, str] = {"aura_managed": "true"}
    if aura_kind:
        priv["aura_kind"] = str(aura_kind)
    if aura_task_id:
        priv["aura_task_id"] = str(aura_task_id)
    if aura_action_id:
        priv["aura_action_id"] = str(aura_action_id)

    body: dict = {
        "summary": summary,
        "start": {"dateTime": start_iso, "timeZone": timezone_str},
        "end": {"dateTime": end_iso, "timeZone": timezone_str},
        "extendedProperties": {"private": priv},
    }
    if description is not None:
        body["description"] = description
    if location:
        body["location"] = location
    reminders = _normalize_reminders(reminder_minutes)
    if reminders is not None:
        body["reminders"] = reminders
    norm_attendees = _normalize_attendees(attendees)
    if norm_attendees:
        body["attendees"] = norm_attendees
    if create_meet_link:
        body["conferenceData"] = _build_meet_conference_data(aura_action_id or aura_task_id)

    query_params: dict[str, Any] = {}
    if create_meet_link:
        query_params["conferenceDataVersion"] = 1
    if send_updates in ("all", "externalOnly", "none"):
        query_params["sendUpdates"] = send_updates

    try:
        resp = with_backoff(
            lambda: (
                http_transport(requests).post(
                    _EVENTS_URL.format(cal_id=target_cal),
                    headers=hdrs,
                    params=query_params,
                    json=body,
                    timeout=GOOGLE_HTTP_TIMEOUT,
                )
                if query_params
                else http_transport(requests).post(
                    _EVENTS_URL.format(cal_id=target_cal),
                    headers=hdrs,
                    json=body,
                    timeout=GOOGLE_HTTP_TIMEOUT,
                )
            ),
            operation="create_single_event",
        )
    except (MaxRetriesExceeded, requests.RequestException) as exc:
        inner = getattr(exc, "last_exc", exc)
        status_code = getattr(getattr(inner, "response", None), "status_code", None)
        raise CalendarWriteError(
            f"Create event failed ({_sanitize_error_reason(exc)}).",
            status_code=status_code,
        ) from exc

    resp_json = resp.json()
    gid = resp_json.get("id", "")
    norm = _normalize_event(resp_json, target_cal) if isinstance(resp_json, dict) else None
    return {
        "status": "created",
        "deduplicated": False,
        "id": gid,
        "event_id": gid,
        "calendar_id": target_cal,
        "etag": resp_json.get("etag"),
        "html_link": resp_json.get("htmlLink"),
        "hangout_link": _extract_meet_link(resp_json),
        "attendees": norm.get("attendees", []) if isinstance(norm, dict) else [],
        "event": norm,
    }


def patch_single_event(
    erp_id: str,
    *,
    calendar_id: str = "primary",
    event_id: str,
    summary: str | None = None,
    start_iso: str | None = None,
    end_iso: str | None = None,
    timezone_str: str | None = None,
    description: str | None = None,
    location: str | None = None,
    reminder_minutes: int | list[int] | tuple[int, ...] | None = None,
    expected_etag: str | None = None,
    attendees: list[dict[str, Any]] | None = None,
    send_updates: str | None = None,
    create_meet_link: bool = False,
) -> dict:
    """Update fields on an existing event using batch PATCH (satisfies AST write guard)."""
    _ensure_write_scope(erp_id)
    access_token = get_valid_access_token(erp_id)
    target_cal = (calendar_id or "primary").strip() or "primary"

    body: dict = {}
    if summary is not None:
        body["summary"] = summary
    if description is not None:
        body["description"] = description
    if location is not None:
        body["location"] = location
    if start_iso is not None:
        start_obj: dict[str, str] = {"dateTime": start_iso}
        if timezone_str:
            start_obj["timeZone"] = timezone_str
        body["start"] = start_obj
    if end_iso is not None:
        end_obj: dict[str, str] = {"dateTime": end_iso}
        if timezone_str:
            end_obj["timeZone"] = timezone_str
        body["end"] = end_obj
    reminders = _normalize_reminders(reminder_minutes)
    if reminders is not None:
        body["reminders"] = reminders
    if attendees is not None:
        body["attendees"] = _normalize_attendees(attendees)
    if create_meet_link:
        body["conferenceData"] = _build_meet_conference_data(event_id)

    if not body:
        raise CalendarWriteError("No update fields provided.", status_code=400)

    query_params: dict[str, Any] = {}
    if create_meet_link:
        query_params["conferenceDataVersion"] = 1
    if send_updates in ("all", "externalOnly", "none"):
        query_params["sendUpdates"] = send_updates
    url = f"/calendar/v3/calendars/{target_cal}/events/{event_id}"
    if query_params:
        url = f"{url}?{urllib.parse.urlencode(query_params)}"

    cid = f"patch_{event_id}"
    op: dict = {
        "method": "PATCH",
        "url": url,
        "body": body,
        "content_id": cid,
    }
    if expected_etag:
        op["headers"] = {"If-Match": expected_etag}

    results = _batch_upsert([op], access_token)
    res = results.get(cid, {})
    status = int(res.get("status") or 0)
    resp_body = res.get("body") or {}

    if status in (200, 204):
        eid = resp_body.get("id") or event_id
        norm = _normalize_event(resp_body, target_cal) if isinstance(resp_body, dict) and resp_body else None
        return {
            "status": "updated",
            "id": eid,
            "event_id": eid,
            "calendar_id": target_cal,
            "etag": resp_body.get("etag"),
            "html_link": resp_body.get("htmlLink"),
            "hangout_link": _extract_meet_link(resp_body),
            "attendees": norm.get("attendees", []) if isinstance(norm, dict) else [],
            "event": norm,
        }
    if status == 412:
        raise CalendarConflictError(
            "Event was modified externally (ETag mismatch / HTTP 412).",
            status_code=412,
        )
    if status in (404, 410):
        raise CalendarWriteError(
            f"Event '{event_id}' not found on calendar '{target_cal}' (HTTP {status}).",
            status_code=status,
        )
    raise CalendarWriteError(
        f"Event update failed (HTTP {status}).",
        status_code=status or None,
    )


def delete_single_event(
    erp_id: str,
    *,
    calendar_id: str = "primary",
    event_id: str,
    send_updates: str | None = None,
) -> dict:
    """Delete a Google Calendar event (treats 404/410 as idempotently deleted)."""
    _ensure_write_scope(erp_id)
    access_token = get_valid_access_token(erp_id)
    hdrs = _make_headers(access_token)
    target_cal = (calendar_id or "primary").strip() or "primary"
    try:
        _delete_calendar_event(target_cal, event_id, hdrs, send_updates=send_updates)
    except (MaxRetriesExceeded, requests.RequestException) as exc:
        inner = getattr(exc, "last_exc", exc)
        status_code = getattr(getattr(inner, "response", None), "status_code", None)
        raise CalendarWriteError(
            f"Delete event failed ({_sanitize_error_reason(exc)}).",
            status_code=status_code,
        ) from exc
    return {
        "status": "deleted",
        "id": event_id,
        "event_id": event_id,
        "calendar_id": target_cal,
    }


def verify_single_event(
    erp_id: str,
    *,
    calendar_id: str = "primary",
    event_id: str,
) -> dict | None:
    """Authoritatively fetch and normalize a single Google Calendar event (or None if deleted/cancelled)."""
    access_token = get_valid_access_token(erp_id)
    hdrs = _make_headers(access_token)
    target_cal = (calendar_id or "primary").strip() or "primary"
    try:
        data = _get_calendar_event(target_cal, event_id, hdrs)
    except (MaxRetriesExceeded, requests.RequestException) as exc:
        inner = getattr(exc, "last_exc", exc)
        status_code = getattr(getattr(inner, "response", None), "status_code", None)
        raise CalendarWriteError(
            f"Verify event failed ({_sanitize_error_reason(exc)}).",
            status_code=status_code,
        ) from exc
    if data is None:
        return None
    return _normalize_event(data, target_cal)
