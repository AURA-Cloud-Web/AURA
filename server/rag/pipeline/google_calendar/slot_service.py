# Slot service — derives available booking windows from a faculty's calendar.
# Takes the raw Google Calendar events for a day and returns time windows
# enrolled courses or BTP guide.

import datetime
import logging
from .client import get_events_on_date
from .token_vault import CalendarNotLinked, CalendarVaultError, is_linked

logger = logging.getLogger(__name__)

# Configurable working window (IST context — adjust as needed)
WORK_START = datetime.time(9, 0)
WORK_END   = datetime.time(18, 0)
SLOT_MINS  = 30  # granularity of each slot


# Bug 7 fix: define IST as a proper timezone object instead of hard-coding
# a +5:30 offset arithmetic, so astimezone() works correctly regardless of
# the source offset in the event's dateTime string.
_IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def _parse_datetime(dt_str: str) -> datetime.datetime | None:
    if not dt_str:
        return None
    try:
        # ISO format: 2026-07-04T10:30:00Z or with +HH:MM offset
        dt = datetime.datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
        return dt.astimezone(_IST) if dt.tzinfo else dt.replace(tzinfo=_IST)
    except (ValueError, AttributeError, OverflowError):
        return None


def get_available_slots(
    faculty_erp_id: str,
    date: datetime.date,
) -> dict:
    # Returns available 30-minute slot windows for a faculty member on a date.
    # Used by students to see when they can book a meeting.
    # }
    if not is_linked(faculty_erp_id):
        return {
            "faculty_erp_id":  faculty_erp_id,
            "date":            date.isoformat(),
            "calendar_linked": False,
            "available_slots": [],
            "note": "This faculty member has not connected their Google Calendar to AURA.",
        }

    try:
        events = get_events_on_date(faculty_erp_id, date)
    except CalendarNotLinked:
        return {
            "faculty_erp_id":  faculty_erp_id,
            "date":            date.isoformat(),
            "calendar_linked": False,
            "available_slots": [],
            "note": "Calendar token expired. Faculty needs to reconnect.",
        }
    except CalendarVaultError as e:
        logger.warning("Vault error loading faculty slots for %s: %s", faculty_erp_id, e)
        return {
            "faculty_erp_id":  faculty_erp_id,
            "date":            date.isoformat(),
            "calendar_linked": False,
            "available_slots": [],
            "note": "Calendar credentials could not be read. Faculty needs to reconnect.",
        }
    except Exception as e:
        logger.warning("Could not fetch calendar slots for %s: %s", faculty_erp_id, e)
        return {
            "faculty_erp_id":  faculty_erp_id,
            "date":            date.isoformat(),
            "calendar_linked": True,
            "available_slots": [],
            "note": "Could not fetch calendar availability right now. Please try again later.",
        }

    # Build list of busy windows from events where is_busy=True
    day_start = datetime.datetime.combine(date, datetime.time.min, tzinfo=_IST)
    day_end = day_start + datetime.timedelta(days=1)
    busy: list[tuple[datetime.datetime, datetime.datetime]] = []
    for ev in events:
        if not ev.get("is_busy"):
            continue
        raw_start = ev.get("start") or ""
        raw_end = ev.get("end") or ""
        if len(raw_start) == 10 or len(raw_end) == 10:
            if len(raw_start) != 10 or len(raw_end) != 10:
                continue
            try:
                starts_on, ends_before = datetime.date.fromisoformat(raw_start), datetime.date.fromisoformat(raw_end)
            except ValueError:
                continue
            if starts_on <= date < ends_before:
                busy.append((day_start, day_end))
            continue
        start = _parse_datetime(raw_start)
        end = _parse_datetime(raw_end)
        if start is not None and end is not None:
            start, end = max(start, day_start), min(end, day_end)
        if start is not None and end is not None and start < end:
            busy.append((start, end))

    # Walk the work day in SLOT_MINS increments, exclude busy windows
    available = []
    cursor = datetime.datetime.combine(date, WORK_START, tzinfo=_IST)
    work_end = datetime.datetime.combine(date, WORK_END, tzinfo=_IST)

    while cursor + datetime.timedelta(minutes=SLOT_MINS) <= work_end:
        slot_start = cursor
        slot_end = cursor + datetime.timedelta(minutes=SLOT_MINS)
        if not any(slot_start < end and start < slot_end for start, end in busy):
            available.append({
                "start": slot_start.strftime("%H:%M"),
                "end":   slot_end.strftime("%H:%M"),
            })
        cursor += datetime.timedelta(minutes=SLOT_MINS)

    return {
        "faculty_erp_id":  faculty_erp_id,
        "date":            date.isoformat(),
        "calendar_linked": True,
        "available_slots": available,
        "busy_count":      len(busy),
        "note": "Slots are 30-minute windows with no calendar conflicts.",
    }
