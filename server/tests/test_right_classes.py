"""The timetable of another programme, and the days on which no classes run."""
import datetime
from pathlib import Path

import pytest

from db import connection
from db.seeds import seed_timetable
from pipeline.timetable import academic_calendar, availability_service, context_retriever, service
from pipeline.timetable.booking_schemas import DirectoryParticipant
from pipeline.timetable.campus_schedule import winter_rows

MIGRATIONS = Path(connection.__file__).parent / "migrations"
WINTER = "Winter 2026-27"


@pytest.fixture
def winter(postgres_db, monkeypatch):
    for name in ("001_auth*", "004_student*", "005_student*", "007_timetable*", "009_timetable*", "011_timetable*", "034_timetable*"):
        connection.execute(next(MIGRATIONS.glob(f"{name}.sql")).read_text(encoding="utf-8").replace("%", "%%"), ())
    monkeypatch.setenv("CURRENT_SEMESTER_LABEL", WINTER)
    monkeypatch.setattr(service, "CURRENT_SEMESTER_LABEL", WINTER)
    seed_timetable.seed()


def codes(sem, **asked):
    return {slot["course_code"] for slot in service.get_timetable_for_cohort(sem=sem, **asked)["timetable"]}


def in_book(sem, program, *branches):
    return {row["course_code"] for row in winter_rows()
            if row["sem"] == sem and row["program"] == program and row["branch"] in branches and row["course_type"] == "Core"}


@pytest.mark.parametrize("asked, book", [
    ({"program": "MSc", "branch": "IT"}, (2, "MSc", "IT")),
    ({"program": "MSc IT"}, (2, "MSc", "IT")),
    ({"branch": "MSc (DS)"}, (2, "MSc", "DS")),
    ({"program": "MTech"}, (2, "MTech", "ML", "SS", "VES")),
    ({"program": "M.Tech", "branch": "VES"}, (2, "MTech", "VES")),
    ({"program": "BS-MS", "branch": "IT"}, (2, "BS-MS", "IT")),
    ({"program": "BS-MS", "branch": "DS"}, (2, "BS-MS", "DS-AI")),
    ({"branch": "MnC"}, (4, "BTech", "MnC")),
    ({"program": "BTech", "branch": "EVD"}, (4, "BTech", "EVD", "ICT/ICT-CS/EVD")),
    ({"program": "ICT"}, (4, "BTech", "ICT", "ICT/ICT-CS", "ICT/ICT-CS/EVD")),
    ({"branch": "ICT-CS", "sec": "B"}, (4, "BTech", "ICT-CS", "ICT/ICT-CS", "ICT/ICT-CS/EVD")),
    ({"program": "BTech", "branch": "MnC"}, (2, "BTech", "", "MnC")),
])
def test_only_the_classes_of_the_named_programme_are_shown(winter, asked, book):
    assert codes(book[0], **asked) == in_book(*book) != set()


@pytest.mark.parametrize("sem, asked", [
    (4, {"program": "MSc", "branch": "IT"}), (4, {"branch": "Mechanical"}), (2, {"program": "MSc", "branch": "EVD"}), (4, {"program": "PhD"}),
])
def test_a_programme_without_classes_is_not_found(winter, sem, asked):
    with pytest.raises(service.TimetableError, match="couldn't find"):
        service.get_timetable_for_cohort(sem=sem, **asked)


def test_a_semester_alone_is_the_section_of_btech(winter):
    found = service.get_timetable_for_cohort(sem=4)
    assert {slot["course_code"] for slot in found["timetable"]} == in_book(4, "BTech", "ICT/ICT-CS", "ICT/ICT-CS/EVD")
    assert (found["cohort"]["program"], found["cohort"]["sec"]) == ("BTech", "A")
    assert codes(2) == in_book(2, "BTech", "")


def test_electives_are_left_out_and_that_is_said(winter):
    found = service.get_timetable_for_cohort(sem=6, branch="MnC")
    assert not {slot["course_type"] for slot in found["timetable"]} & {"Elective"}
    assert "Electives" in found["note"]


STUDENT = {"erp_id": "202401010", "role": "student"}
WEEK = [{"id": f"c{day}", "day_of_week": day, "start_time": "10:00", "end_time": "11:00", "course_code": f"C{day}",
         "course_name": "Course", "session_type": "lecture"} for day in range(5)]


@pytest.fixture
def week(monkeypatch):
    monkeypatch.setattr(service, "get_effective_timetable", lambda _: {"timetable": WEEK})


def ask(date, **window):
    return service.check_my_schedule(STUDENT, date=date, now=datetime.datetime(2027, 1, 20, 9, tzinfo=service._IST), **window)


@pytest.mark.parametrize("date, reason", [
    ("2027-01-26", "Holiday"), ("2027-02-04", "First In-Semester Examination"), ("2027-03-24", "In-Semester Break"),
    ("2027-01-01", "Holiday"), ("2026-12-28", "Outside the teaching term"),
])
def test_a_day_without_classes_says_why(week, date, reason):
    answer = ask(date, start_time="10:00", end_time="11:00")
    assert (answer["classes"], answer["free"], answer["no_classes_because"]) == ([], True, reason)
    assert len(answer["classes_in_a_normal_week"]) == 1


def test_a_day_can_run_on_another_weekday(week):
    answer = ask("2027-04-23", start_time="10:00", end_time="11:00")
    assert (answer["day"], answer["runs_on_the_timetable_of"], answer["free"]) == ("Friday", "Wednesday", False)
    assert [slot["course_code"] for slot in answer["classes"]] == ["C2"]


def test_an_ordinary_day_is_as_before(week):
    answer = ask("2027-01-19")
    assert [slot["course_code"] for slot in answer["classes"]] == ["C1"]
    assert not {"no_classes_because", "runs_on_the_timetable_of", "classes_in_a_normal_week"} & set(answer)


def test_planning_and_booking_know_the_same_days(week, monkeypatch):
    monkeypatch.setenv("AURA_ACADEMIC_HOLIDAYS", "2027-02-01")
    holidays = context_retriever.parse_academic_holidays()
    assert {"2027-01-26", "2027-02-01"} <= set(holidays)
    monkeypatch.setattr(availability_service.booking_store, "list_active_bookings_for_participants", lambda *a, **k: {})

    def busy(date):
        start = datetime.datetime.fromisoformat(f"{date}T00:00:00+05:30")
        return len(availability_service.get_participant_availability(
            DirectoryParticipant(erp_id="202401010", role="student", display_name="S"), start, start + datetime.timedelta(days=1),
            include_google_calendar=False).busy_spans)
    assert [busy(day) for day in ("2027-01-26", "2027-02-01", "2027-02-04", "2027-01-19", "2027-04-23")] == [0, 0, 0, 1, 1]
    assert academic_calendar.class_weekday(datetime.date(2027, 2, 1), "202401010") is None
