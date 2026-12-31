import datetime

import pytest
from pydantic import ValidationError

from api.routes.calendar_routes import PreferenceUpdate
from pipeline.timetable.intent_extractor import _resolve_date_mentions
from pipeline.timetable import availability_service


@pytest.mark.parametrize("options", [
    {"reminder_minutes": "invalid"}, {"reminder_minutes": "30,-1"},
    {"reminder_minutes": "1,2,3,4,5,6"}, {"reminder_minutes": "40321"},
    {"timezone": "invalid/timezone"},
])
def test_invalid_calendar_preferences(options):
    with pytest.raises(ValidationError):
        PreferenceUpdate(**options)


def test_calendar_preferences_accept_boundary_values():
    assert PreferenceUpdate(reminder_minutes="0, 40320").reminder_minutes == "0,40320"


@pytest.mark.parametrize(("query", "date"), [
    ("day after tomorrow", "2027-01-02"), ("tomorrow", "2027-01-01"),
    ("schedule 30 minutes on 12th Jan", "2027-01-12"),
    ("meet on 29 February 2028", "2028-02-29"),
])
def test_written_dates(query, date):
    assert _resolve_date_mentions(query, datetime.date(2026, 12, 31)) == (date, date, date)


def test_availability_range_before_expansion():
    with pytest.raises(ValueError, match="31 days"):
        availability_service.get_faculty_availability("test", "2027-01-01", end_date="2027-02-01")
