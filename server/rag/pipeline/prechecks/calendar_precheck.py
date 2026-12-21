"""Deterministic validation of explicit calendar dates and times."""
from __future__ import annotations

import datetime as dt
import re

_MONTHS = {name.casefold(): number for number, name in enumerate(
    ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"), 1
)}
_DATE_WORDS = re.compile(r"\b(today|tomorrow|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I)
_TIME_PRESENT = re.compile(r"\b(?:at\s+)?(?:[01]?\d|2[0-3]):[0-5]\d\b|\b(?:1[0-2]|0?[1-9])(?::[0-5]\d)?\s*(?:am|pm)\b", re.I)
_CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_DATE_MONTH = re.compile(r"\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})\b", re.I)
_DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_SLASH = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_TIME_RANGE = re.compile(r"\bfrom\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s+to\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", re.I)


_STUDY_PLAN_REQUEST = re.compile(
    r"^(?:please\s+)?(?:make|create|build|prepare|generate)\b.{0,75}\bstudy\s+plan\b", re.I
)
_STUDY_PLAN_OPTOUT = re.compile(r"\b(?:don't|do not) add anything to (?:google )?calendar\b", re.I)
_UNSYNC_REQUEST = re.compile(
    r"^(?:please\s+)?unsync\s+(?:my\s+)?(?:timetable|class schedule)\s+(?:from|off)\s+"
    r"(?:my\s+)?(?:google\s+)?calendar[.!?]*$", re.I
)

def study_plan_optout(text):
    return bool(_STUDY_PLAN_REQUEST.search(text.strip()) and _STUDY_PLAN_OPTOUT.search(text))


_PUBLIC_CALENDAR_DOCUMENT = re.compile(
    r"(?:please\s+)?(?:what\s+is|where\s+(?:is|can\s+i\s+find)|explain|"
    r"show(?:\s+me)?|find|give\s+me)\s+(?:the\s+)?"
    r"(?:(?:official\s+|published\s+)?(?:academic\s+calendar|exam(?:ination)?\s+schedule)"
    r"|(?:policy|rules|(?:standard\s+operating\s+)?procedure)\s+(?:for|on)\s+"
    r"(?:campus\s+events?|event\s+organi[sz]ation))"
    r"(?:\s+(?:at|of|for)\s+(?:DAU|DA-?IICT|(?:the\s+)?university|20\d\d(?:[-–]\d{2,4})?))*[.!?]*",
    re.IGNORECASE,
)

_PERSONAL_OR_WRITE_CALENDAR_RE = re.compile(
    r"\b(?:my|mine|our|own)\s+(?:google\s+)?(?:calendar|time\s*table|timetable|schedule|classes?|lectures?|labs?|tutorials?|events?|meetings?|appointments?|bookings?|reminders?|study\s+plan)\b"
    r"|\b(?:add|create|schedule|book|reschedule|move|shift|delete|cancel|unsync|sync|remind|connect|disconnect)\b.{0,40}\b(?:to\s+my\s+calendar|from\s+my\s+calendar|calendar|time\s*table|timetable|events?|meetings?|appointments?|study\s+sessions?|reminders?)\b"
    r"|\b(?:sync|unsync)\s+(?:my\s+)?(?:time\s*table|timetable|schedule|classes?)\b",
    re.IGNORECASE,
)

_PERSONAL_RECORD_TARGET_RE = re.compile(
    r"\b(?:my|mine|our|own|his|her|their|student'?s)\b.{0,40}\b(?:cgpa|gpa|grades?|attendance|transcript|enrollment|student\s+id|records?|profile|results?|phone|mobile)\b"
    r"|\bshow\s+(?:my\s+)?(?:grades?|cgpa|gpa|attendance|profile|time\s*table|timetable|calendar)\b",
    re.IGNORECASE,
)

_PUBLIC_HOLIDAY_OR_CALENDAR_RE = re.compile(
    r"(?:\b(?:holiday\s+list|list\s+of\s+holidays|holidays?\s+observed|observed\s+holidays?|public\s+holidays?|academic\s+holidays?)\b"
    r"|\bcalendar\s+year\b.{0,60}\b(?:holiday|holidays|observed|list|dau|da-?iict|university|રજાઓ?|छुट्टियाँ|छुट्टियों|अवकाश)\b"
    r"|\bholiday(?:s)?\b.{0,40}\bcalendar\b"
    r"|\bcalendar\b.{0,40}\bholiday(?:s)?\b"
    r"|કેલેન્ડર\s*વર્ષ|રજાઓ|રજા(?:ની)?\s*યાદી|छुट्टियाँ|छुट्टियों|अवकाश|कैलेंडर\s*वर्ष)",
    re.IGNORECASE,
)


# A calendar the university publishes, named in any phrasing: "academic
# calendar", "academic calendar 2026-27", "what is in the DAU calendar".
# Personal and write requests are excluded before this is consulted.
_PUBLISHED_CALENDAR_RE = re.compile(
    r"\b(?:academic|university|institute|institutional|college|dau|da-?iict|official|published|"
    r"exam(?:ination)?|semester|autumn|winter|summer)\s+calendars?\b",
    re.IGNORECASE,
)


def is_public_holiday_or_calendar_document(query: str) -> bool:
    """Recognize standalone university calendar/holiday-list document requests."""
    q = (query or "").strip()
    if (
        not q
        or _PERSONAL_OR_WRITE_CALENDAR_RE.search(q)
        or _PERSONAL_RECORD_TARGET_RE.search(q)
    ):
        return False
    return (
        _PUBLIC_CALENDAR_DOCUMENT.fullmatch(q) is not None
        or bool(_PUBLIC_HOLIDAY_OR_CALENDAR_RE.search(q))
        or bool(_PUBLISHED_CALENDAR_RE.search(q))
    )


def is_public_calendar_document(query: str) -> bool:
    """Recognize a standalone university document request without a personal target."""
    return is_public_holiday_or_calendar_document(query)


def _parse_explicit_date(query: str) -> tuple[bool, bool]:
    """Return (date_was_present, date_is_invalid)."""
    for match in _DATE_MONTH.finditer(query):
        day, month, year = int(match.group(1)), _MONTHS[match.group(2).casefold()], int(match.group(3))
        try:
            dt.date(year, month, day)
        except ValueError:
            return True, True
        return True, False
    for pattern, order in ((_DATE_ISO, "ymd"), (_DATE_SLASH, "dmy")):
        match = pattern.search(query)
        if match:
            parts = [int(value) for value in match.groups()]
            year, month, day = parts if order == "ymd" else (parts[2], parts[1], parts[0])
            try:
                dt.date(year, month, day)
            except ValueError:
                return True, True
            return True, False
    return bool(_DATE_WORDS.search(query)), False


def validate_calendar_arguments(query: str, actions: tuple) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return (missing_fields, reason_codes) for calendar write candidates."""
    writes = [a for a in actions if a.polarity == "affirmed" and a.action in {
        "add", "create", "schedule", "book", "move", "shift", "reschedule", "change"
    }]
    if not writes:
        return (), ()
    date_present, invalid_date = _parse_explicit_date(query)
    invalid_time = False
    for hour, minute in _CLOCK.findall(query):
        if int(hour) > 23 or int(minute) > 59:
            invalid_time = True
    reasons: list[str] = []
    if invalid_date:
        reasons.append("INVALID_CALENDAR_DATE")
    if invalid_time:
        reasons.append("INVALID_CALENDAR_TIME")
    interval = _TIME_RANGE.search(query)
    if interval:
        def minutes(hour, minute, meridiem):
            h = int(hour)
            if meridiem:
                h %= 12
                if meridiem.casefold() == "pm":
                    h += 12
            return h * 60 + int(minute or 0)
        start = minutes(interval.group(1), interval.group(2), interval.group(3))
        end = minutes(interval.group(4), interval.group(5), interval.group(6))
        if end <= start:
            reasons.append("INVALID_OR_AMBIGUOUS_TIME_INTERVAL")
    missing: list[str] = []
    if not date_present and not invalid_date:
        missing.append("date")
    if not _TIME_PRESENT.search(query) and not invalid_time:
        missing.append("time")
    return tuple(missing), tuple(reasons)
