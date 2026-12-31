"""A section is saved for one term. The next term starts from the student number and asks for the section again."""
import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from api.routes import identity_routes, timetable_routes
from db import connection
from pipeline.timetable import goal_monitor, notifier, service

MIGRATIONS = Path(connection.__file__).parent / "migrations"
AUTUMN, WINTER, NEXT_AUTUMN = "Autumn 2026-27", "Winter 2026-27", "Autumn 2027-28"
MONDAY = datetime.datetime(2027, 1, 11, 8, 50, tzinfo=service._IST)


@pytest.fixture
def term(monkeypatch):
    def begin(label):
        monkeypatch.setenv("CURRENT_SEMESTER_LABEL", label)
        monkeypatch.setattr(service, "CURRENT_SEMESTER_LABEL", label)
    begin(AUTUMN)
    return begin


@pytest.fixture
def student(postgres_db, term, monkeypatch):
    """A 2024 student, and one core class, one shared class and one elective in each term."""
    for name in ("001_auth*", "004_student*", "005_student*", "007_timetable*", "009_timetable*", "010_*", "011_timetable*",
                 "034_timetable*", "040_*"):
        connection.execute(next(MIGRATIONS.glob(f"{name}.sql")).read_text(encoding="utf-8").replace("%", "%%"), ())
    connection.execute("""INSERT INTO user_identity_map (erp_id, email, role, dept)
                          VALUES ('202401010', '202401010@dau.ac.in', 'student', 'ICT')""")
    for label, year, sem in ((AUTUMN, 3, 5), (WINTER, 3, 6), (NEXT_AUTUMN, 4, 7)):
        for sec, code, kind in (("A", "CORE", "Core"), ("", "SHARED", "Core"), ("", "ELECT", "Elective")):
            connection.execute(
                """INSERT INTO timetable_master (year, sem, sec, day_of_week, start_time, end_time, course_code, course_name,
                                                 session_type, course_type, semester_label)
                   VALUES (%s, %s, %s, 0, '09:00', '09:50', %s, 'Course', 'lecture', %s, %s)""",
                (year, sem, sec, f"{code}{sem}", kind, label))
    monkeypatch.setattr(timetable_routes.timetable_sync, "resync_if_linked", lambda _: None)
    return SimpleNamespace(erp_id="202401010", role="student", dept="ICT", email="202401010@dau.ac.in")


def save(student, year, sem, **more):
    timetable_routes.post_cohort_profile(
        timetable_routes.SaveCohortIn(program="BTech", branch="ICT", year=year, semester=sem, section="A", **more), student)


def shown(who):
    plan = service.get_effective_timetable(who)
    return sorted(slot["course_code"] for slot in plan["timetable"]), plan["is_common"], plan["electives_configured"]


def test_a_new_term_starts_from_the_student_number(student, term):
    save(student, 3, 5, lab_group="G1")
    service.save_elective_selections(student, ["ELECT5"])
    assert shown(student) == (["CORE5", "ELECT5", "SHARED5"], False, True)
    signed_in = SimpleNamespace(**vars(student))  # still carries the section of the autumn

    term(WINTER)
    assert shown(signed_in) == (["SHARED6"], True, False)
    profile = timetable_routes.get_cohort_profile(signed_in)
    assert (profile["is_configured"], profile["current_sec"], profile["current_lab_group"]) == (False, None, None)
    background = goal_monitor._resolve_background_identity("202401010")
    assert background["dept"] == "ICT" and "current_sec" not in background

    save(signed_in, 3, 6)
    assert shown(signed_in) == (["CORE6", "SHARED6"], False, False)
    assert timetable_routes.get_cohort_profile(signed_in)["current_lab_group"] is None


def test_a_year_later_the_year_is_not_the_old_one(student, term):
    save(student, 3, 5)
    term(NEXT_AUTUMN)
    assert shown({"erp_id": "202401010", "role": "student"}) == (["SHARED7"], True, False)


def test_going_back_to_the_term_brings_the_section_back(student, term):
    save(student, 3, 5)
    term(WINTER)
    term(AUTUMN)
    assert shown({"erp_id": "202401010", "role": "student"})[0] == ["CORE5", "SHARED5"]


def test_reminders_follow_the_new_term(student, term):
    save(student, 3, 5)
    term(WINTER)
    batch = service.StudentBatch(["202401010"])
    assert batch.profile("202401010")["current_sec"] is None
    assert service.find_slots_starting_in("202401010", 10, now=MONDAY) == []
    save(student, 3, 6)
    codes = {slot["course_code"] for slot in service.find_slots_starting_in("202401010", 10, now=MONDAY)}
    assert codes == {"CORE6", "SHARED6"}
    assert notifier.REMINDER_MINUTES_BEFORE == 10


def test_sign_in_does_not_hand_out_the_old_section(student, term, monkeypatch):
    save(student, 3, 5)
    real = connection.query
    monkeypatch.setattr(identity_routes, "_persist_student_scope", lambda *_: None)
    monkeypatch.setattr(identity_routes.db_conn, "query", lambda sql, params: real(
        "SELECT *, '{}'::text[] AS live_bindings FROM user_identity_map WHERE email = %s", params))
    term(WINTER)
    person = identity_routes._resolve_identity("202401010@dau.ac.in")
    assert (person["current_year"], person["current_sem"], person["current_sec"]) == (3, 6, None)


@pytest.mark.parametrize("label, today, expected", [
    (WINTER, datetime.date(2026, 12, 31), (3, 6)),   # the winter timetable is up before New Year
    (WINTER, datetime.date(2027, 7, 2), (3, 6)),     # and stays until the next one is
    (NEXT_AUTUMN, datetime.date(2027, 6, 28), (4, 7)),
    ("", datetime.date(2026, 12, 31), (3, 5)),
    ("Spring Test", datetime.date(2026, 12, 31), (3, 5)),
])
def test_the_semester_is_the_one_whose_classes_are_shown(term, monkeypatch, label, today, expected):
    term(label)
    monkeypatch.setattr(identity_routes, "now_ist", lambda: datetime.datetime.combine(today, datetime.time(12)))
    person = identity_routes._infer_role_and_cohort("202401010@dau.ac.in")
    assert (person["current_year"], person["current_sem"]) == expected


def test_new_students_are_known_before_the_next_timetable_is_up(term, monkeypatch):
    term(WINTER)
    monkeypatch.setattr(identity_routes, "now_ist", lambda: datetime.datetime(2027, 7, 20, 12))
    person = identity_routes._infer_role_and_cohort("202701010@dau.ac.in")
    assert (person["role"], person["current_year"], person["current_sem"]) == ("student", 1, 1)


def test_sections_saved_before_get_their_term(postgres_db):
    connection.execute((MIGRATIONS / "001_auth_schema.sql").read_text(encoding="utf-8"))
    connection.execute((MIGRATIONS / "004_student_profile_and_timetable.sql").read_text(encoding="utf-8").replace("%", "%%"), ())
    for number, sem, created in ((1, 5, "2026-09-01"), (2, 6, "2026-12-30"), (3, 4, "2026-03-01"), (4, None, "2026-09-01")):
        connection.execute("""INSERT INTO user_identity_map (erp_id, email, role, current_sem, created_at)
                              VALUES (%s, %s, 'student', %s, %s)""", (f"S{number}", f"s{number}@dau.ac.in", sem, created))
    connection.execute((MIGRATIONS / "040_cohort_term.sql").read_text(encoding="utf-8").replace("%", "%%"), ())
    rows = connection.query("SELECT cohort_term FROM user_identity_map ORDER BY erp_id")
    assert [row["cohort_term"] for row in rows] == [AUTUMN, WINTER, "Before 2026-27", None]
