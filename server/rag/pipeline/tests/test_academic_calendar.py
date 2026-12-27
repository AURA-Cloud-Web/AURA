"""Class days from the published calendar, and the reminders and Google events built on them."""

import datetime
from pathlib import Path
import re

import pytest

from pipeline.google_calendar import writer
from pipeline.timetable import academic_calendar as cal
from pipeline.timetable import notifier, service

D = datetime.date
SENIOR = "202401010"
FRESHER = "202601010"
FRESH_PG = "202611010"
CALENDARS = Path(__file__).resolve().parents[4] / "data/student_services/calendars"


def _at(year, month, day, hour, minute=0):
    return datetime.datetime(year, month, day, hour, minute, tzinfo=service._IST)


# ── The dates match the published documents ──────────────────────────────

def _calendar_rows():
    """{(event, start, end)} from the detailed academic calendar."""
    text = (CALENDARS / "academic_calendar_2026_27_detailed.md").read_text(encoding="utf-8")
    rows = set()
    for event, dates in re.findall(r"^\| \d+ \| (.+?) \| ([\d-]+(?: to [\d-]+)?) \|", text, re.M):
        days = [datetime.datetime.strptime(d, "%d-%m-%Y").date() for d in dates.split(" to ")]
        rows.add((event, days[0], days[-1]))
    return rows


def test_exams_and_breaks_match_the_published_calendar():
    rows = _calendar_rows()
    published = {(s, e) for title, s, e in rows
                 if re.search(r"(Semester Examination|In-Semester Break|Non-Instructional Day)", title)}
    assert {(p.start, p.end) for p in cal.EXAMS + cal.BREAKS} == published


def test_terms_and_swapped_days_match_the_published_calendar():
    rows = _calendar_rows()
    starts = {s for title, s, _ in rows if title.startswith("Commencement of Classes")}
    ends = {s for title, s, _ in rows if title.startswith("Last date of Class")}
    assert {t.start for t in cal.TERMS} == starts
    assert {t.end for t in cal.TERMS} - {D(2027, 7, 9)} == ends
    swaps = {s: service.DAY_NAMES.index(title.rsplit(" ", 1)[1])
             for title, s, _ in rows if title.startswith("To be treated as")}
    assert cal.TREATED_AS == swaps


@pytest.mark.parametrize("year", [2026, 2027])
def test_holidays_match_the_published_list(year):
    text = (CALENDARS / f"holiday_list_{year}.md").read_text(encoding="utf-8")
    text = text.split("### Public Holidays Falling on Saturday/Sunday")[0]
    listed = {datetime.datetime.strptime(d, "%d %B %Y").date()
              for d in re.findall(rf"\| (\d\d \w+ {year}) \|", text)}
    assert {d for d in cal.HOLIDAYS if d.year == year} == listed


# ── Which days have classes ──────────────────────────────────────────────

@pytest.mark.parametrize("day, erp_id, weekday", [
    (D(2026, 9, 21), SENIOR, 0),        # ordinary Monday
    (D(2026, 10, 20), SENIOR, None),    # Dussehra
    (D(2026, 9, 1), SENIOR, None),      # first in-sem exam
    (D(2026, 9, 1), FRESH_PG, None),    # new PG students sit it too
    (D(2026, 9, 1), FRESHER, 1),        # the BTech 2026 batch still has classes
    (D(2026, 11, 9), FRESHER, None),    # in-semester break
    (D(2026, 11, 23), SENIOR, None),
    (D(2026, 11, 23), FRESHER, 0),      # freshers' last week of classes
    (D(2026, 12, 15), SENIOR, None),    # between terms
    (D(2026, 9, 28), SENIOR, 4),        # Monday run as a Friday
    (D(2028, 2, 1), SENIOR, 1),         # beyond the published calendar: trust the timetable
])
def test_class_weekday(day, erp_id, weekday):
    assert cal.class_weekday(day, erp_id) == weekday


def test_one_off_closure_from_the_environment(monkeypatch):
    monkeypatch.setenv("AURA_ACADEMIC_HOLIDAYS", "2026-09-21")
    assert cal.class_weekday(D(2026, 9, 21), SENIOR) is None


# ── Reminders ────────────────────────────────────────────────────────────

@pytest.fixture
def push(monkeypatch):
    """Drive the real tick with a timetable holding one 09:00 lecture every weekday."""
    sent, seen = [], set()
    slots = [{"day_of_week": d, "start_time": "09:00", "course_code": f"C{d}", "course_name": "Course",
              "session_type": "lecture", "room": "R1"} for d in range(5)]
    monkeypatch.setattr(service.db_conn, "query", lambda sql, params=(): [
        {"current_year": 2, "current_sem": 3, "current_sec": "A", "role": "student", "dept": "ICT"}])
    monkeypatch.setattr(service, "get_effective_timetable", lambda identity: {"timetable": slots})
    monkeypatch.setattr(notifier, "_get_active_subscriptions", lambda: [
        {"id": 1, "erp_id": SENIOR}, {"id": 2, "erp_id": FRESHER}, {"id": 3, "erp_id": "FAC_X"}])
    monkeypatch.setattr(notifier, "send_push",
                        lambda sub, title, body, **kw: sent.append((sub["erp_id"], title, body)) or True)
    monkeypatch.setattr(notifier.redis_client, "available", lambda: True)
    monkeypatch.setattr(notifier.redis_client, "set_if_not_exists",
                        lambda key, ttl_seconds: key not in seen and not seen.add(key))
    monkeypatch.setattr(notifier, "_record_sent", lambda *a: None)
    return sent


def _students(sent):
    return {erp for erp, *_ in sent if not erp.startswith("FAC_")}


def test_reminder_is_sent_on_a_class_day(push):
    notifier.run_scheduler_tick(_at(2026, 9, 21, 8, 50))
    assert _students(push) == {SENIOR, FRESHER}


def test_no_reminder_on_a_holiday(push):
    assert notifier.run_scheduler_tick(_at(2026, 10, 20, 8, 50)) == 0


def test_exam_pauses_only_the_students_sitting_it(push):
    notifier.run_scheduler_tick(_at(2026, 9, 1, 8, 50))
    assert _students(push) == {FRESHER}


def test_swapped_day_reminds_for_the_substituted_timetable(push):
    notifier.run_scheduler_tick(_at(2026, 9, 28, 8, 50))
    assert push and all("(C4)" in body for *_, body in push)


def test_exam_reminder_goes_out_once_the_evening_before(push):
    # 30 August is a Sunday, which the weekend guard would otherwise skip.
    for minute in (0, 1, 30):
        notifier.run_scheduler_tick(_at(2026, 8, 30, 18, minute))
    assert [(erp, title) for erp, title, _ in push] == [
        (SENIOR, "First In-Semester Examination starts tomorrow")]
    assert "31 Aug to 05 Sep" in push[0][2]


def test_no_exam_reminder_outside_the_evening_window(push):
    notifier.run_scheduler_tick(_at(2026, 8, 30, 17, 59))
    notifier.run_scheduler_tick(_at(2026, 8, 30, 22, 0))
    notifier.run_scheduler_tick(_at(2026, 8, 31, 18, 0))
    assert push == []


def test_a_late_wake_up_processes_the_minute_it_stepped_over():
    last = _at(2026, 9, 21, 8, 49)
    late = _at(2026, 9, 21, 8, 51).replace(second=2)
    assert notifier._minutes_due(last, late) == [_at(2026, 9, 21, 8, 50), _at(2026, 9, 21, 8, 51)]
    assert notifier._minutes_due(late.replace(second=0), late) == []
    assert notifier._minutes_due(None, late) == [_at(2026, 9, 21, 8, 51)]
    assert len(notifier._minutes_due(last, _at(2026, 9, 21, 12))) == notifier.MAX_CATCH_UP_MINUTES


# ── Google Calendar events ───────────────────────────────────────────────

SLOT = {"id": "s1", "day_of_week": 4, "start_time": "09:00", "end_time": "09:50", "course_code": "IT205",
        "course_name": "DS", "session_type": "lecture", "room": "R1"}


@pytest.fixture
def autumn(monkeypatch):
    monkeypatch.setattr(writer, "_SEMESTER_END", "2026-11-20")
    monkeypatch.setattr(writer, "_next_occurrence", lambda *a: (
        datetime.datetime(2026, 9, 11, 9), datetime.datetime(2026, 9, 11, 9, 50)))


def _body(erp_id, holidays=()):
    return writer._event_body(SLOT, tz="Asia/Kolkata", reminders=[10], holidays=list(holidays),
                              cal_id="primary", erp_id=erp_id)


def test_synced_class_skips_closed_days_and_adds_swapped_ones(autumn):
    rrule, exdate, rdate = _body(SENIOR)["recurrence"]
    assert rrule.startswith("RRULE:FREQ=WEEKLY;BYDAY=FR")
    # Gandhi Jayanti, the exam Friday and the break Friday, each at the class time.
    assert exdate == "EXDATE;TZID=Asia/Kolkata:20261002T090000,20261009T090000,20261113T090000"
    assert rdate == "RDATE;TZID=Asia/Kolkata:20260928T090000"


def test_explicit_holidays_are_merged(autumn):
    assert "20260918T090000" in _body(SENIOR, [D(2026, 9, 18)])["recurrence"][1]


def test_calendar_exceptions_change_the_stored_hash(autumn, monkeypatch):
    """Events synced before this existed carry the plain hash and must be patched once."""
    before = writer.event_hash(SLOT, SENIOR)
    assert before != writer.slot_hash(SLOT)
    assert before == writer.event_hash(SLOT, SENIOR)
    monkeypatch.setenv("AURA_ACADEMIC_HOLIDAYS", "2026-09-18")
    assert writer.event_hash(SLOT, SENIOR) != before
