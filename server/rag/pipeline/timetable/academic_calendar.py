"""
academic_calendar.py — which days classes actually run.

timetable_master only knows weekly slots, so on its own it says "Tuesday has a
09:00 lecture" on Dussehra and during exams too. This module adds the published
DAU calendar on top: holidays, exams, breaks, term dates and the days the
institute runs on another weekday's timetable ("to be treated as Friday").

The dates are copied from the corpus documents below;
test_academic_calendar.py re-reads those documents and fails if they disagree.
    data/student_services/calendars/academic_calendar_2026_27_detailed.md
    data/student_services/calendars/holiday_list_2026.md
    data/student_services/calendars/holiday_list_2027.md

One-off closures can be added without a deploy through AURA_ACADEMIC_HOLIDAYS
(comma-separated YYYY-MM-DD), the variable the calendar planner already uses.
"""

from __future__ import annotations

import datetime
import re
from typing import NamedTuple, Optional

_D = datetime.date


class Period(NamedTuple):
    title: str
    start: datetime.date
    end: datetime.date
    audience: str = "all"  # "all", "fresh_ug" (BTech and BS-MS 2026 batch) or "others"


# Dates inside this range that fall in no teaching term have no classes. Dates
# outside it are unknown, so the weekly timetable is trusted as it stands.
COVERAGE = (_D(2026, 7, 1), _D(2027, 7, 18))

# First to last day of classes. The calendar gives no last class day for the
# summer term, so it ends the day before that term's exams.
TERMS = (
    Period("Autumn 2026-27", _D(2026, 7, 22), _D(2026, 11, 20), "others"),
    Period("Autumn 2026-27", _D(2026, 8, 10), _D(2026, 11, 27), "fresh_ug"),
    Period("Winter 2026-27", _D(2027, 1, 4), _D(2027, 4, 30)),
    Period("Summer 2026-27", _D(2027, 5, 24), _D(2027, 7, 9)),
)

EXAMS = (
    Period("First In-Semester Examination", _D(2026, 8, 31), _D(2026, 9, 5), "others"),
    Period("Second In-Semester Examination", _D(2026, 10, 6), _D(2026, 10, 10), "others"),
    Period("Mid-Semester Examination", _D(2026, 10, 6), _D(2026, 10, 10), "fresh_ug"),
    Period("End-Semester Examination", _D(2026, 11, 23), _D(2026, 12, 2), "others"),
    Period("End-Semester Examination", _D(2026, 11, 30), _D(2026, 12, 5), "fresh_ug"),
    Period("First In-Semester Examination", _D(2027, 2, 3), _D(2027, 2, 6)),
    Period("Second In-Semester Examination", _D(2027, 3, 13), _D(2027, 3, 17)),
    Period("End-Semester Examination", _D(2027, 5, 3), _D(2027, 5, 11)),
    Period("End-Semester Examination", _D(2027, 7, 10), _D(2027, 7, 14)),
)

BREAKS = (
    Period("In-Semester Break", _D(2026, 11, 9), _D(2026, 11, 13)),
    Period("Non-Instructional Day (Synapse)", _D(2027, 2, 26), _D(2027, 2, 26)),
    Period("In-Semester Break", _D(2027, 3, 22), _D(2027, 3, 26)),
)

# Date -> weekday whose timetable runs that day (Monday = 0).
TREATED_AS = {
    _D(2026, 8, 7): 1,
    _D(2026, 8, 27): 4,
    _D(2026, 9, 28): 4,
    _D(2027, 4, 23): 2,
}

HOLIDAYS = frozenset({
    _D(2026, 1, 1), _D(2026, 1, 14), _D(2026, 1, 26), _D(2026, 3, 4), _D(2026, 3, 26),
    _D(2026, 3, 31), _D(2026, 4, 3), _D(2026, 4, 14), _D(2026, 5, 1), _D(2026, 5, 27),
    _D(2026, 6, 26), _D(2026, 8, 28), _D(2026, 9, 4), _D(2026, 10, 2), _D(2026, 10, 20),
    _D(2026, 11, 10), _D(2026, 11, 11), _D(2026, 11, 24), _D(2026, 12, 25),
    _D(2027, 1, 1), _D(2027, 1, 14), _D(2027, 1, 26), _D(2027, 3, 10), _D(2027, 3, 23),
    _D(2027, 3, 26), _D(2027, 4, 7), _D(2027, 4, 14), _D(2027, 4, 15), _D(2027, 4, 19),
    _D(2027, 5, 17), _D(2027, 5, 20), _D(2027, 6, 16), _D(2027, 7, 16), _D(2027, 8, 17),
    _D(2027, 8, 25), _D(2027, 10, 28), _D(2027, 10, 29),
})

# Programme codes as in identity_routes._infer_role_and_cohort: BTech 01-06, BS-MS 31-32.
_FRESH_UG_ID = re.compile(r"2026(?:01|03|04|05|06|31|32)\d{3}")


def _applies(period: Period, erp_id: str) -> bool:
    if period.audience == "all":
        return True
    fresh_ug = bool(_FRESH_UG_ID.fullmatch(str(erp_id)))
    return fresh_ug == (period.audience == "fresh_ug")


def _find(periods: tuple[Period, ...], day: datetime.date, erp_id: str) -> Optional[Period]:
    return next((p for p in periods if p.start <= day <= p.end and _applies(p, erp_id)), None)


def _extra_holidays() -> set[str]:
    # Imported late: context_retriever imports service, which imports this module.
    from .context_retriever import parse_academic_holidays

    return set(parse_academic_holidays())


def class_weekday(day: datetime.date, erp_id: str) -> Optional[int]:
    """The weekday (Monday = 0) whose timetable runs on `day` for this student,
    or None when there are no classes."""
    if why_no_classes(day, erp_id):
        return None
    return TREATED_AS.get(day, day.weekday())


def why_no_classes(day: datetime.date, erp_id: str) -> Optional[str]:
    """What keeps classes from running on `day` for this student, or None when they run."""
    if day in HOLIDAYS or day.isoformat() in _extra_holidays():
        return "Holiday"
    if period := _find(EXAMS, day, erp_id) or _find(BREAKS, day, erp_id):
        return period.title
    if COVERAGE[0] <= day <= COVERAGE[1] and not _find(TERMS, day, erp_id):
        return "Outside the teaching term"
    return None


def exam_starting_on(day: datetime.date, erp_id: str) -> Optional[Period]:
    return next((p for p in EXAMS if p.start == day and _applies(p, erp_id)), None)


def recurrence_changes(
    day_of_week: int, until: datetime.date, erp_id: str,
) -> tuple[list[datetime.date], list[datetime.date]]:
    """(skipped, added) dates for a class that repeats weekly on `day_of_week`.

    Covers the whole published calendar up to `until`, not just future dates,
    so the result does not change from one day to the next.
    """
    skipped, added = [], []
    day = COVERAGE[0]
    while day <= min(until, COVERAGE[1]):
        runs = class_weekday(day, erp_id) == day_of_week
        normal = day.weekday() == day_of_week
        if normal and not runs:
            skipped.append(day)
        elif runs and not normal:
            added.append(day)
        day += datetime.timedelta(days=1)
    return skipped, added
