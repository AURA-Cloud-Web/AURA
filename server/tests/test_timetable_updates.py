"""A new version of a timetable keeps the electives and changes of every student."""
import dataclasses
import os
from pathlib import Path

import pytest

from db import connection
from db.import_timetable import import_csv
from db.seeds import seed_timetable
from db.timetable_rows import StudentChoicesAtRisk
from pipeline.timetable import campus_schedule, service
from pipeline.timetable.xlsx_parser import TimetableRecord
from scripts import import_lab_timetable, import_timetable_xlsx

MIGRATIONS = Path(connection.__file__).parent / "migrations"
WINTER = "Winter 2026-27"
STUDENT = {"erp_id": "S1", "role": "student", "dept": "ICT"}


@pytest.fixture
def tables(postgres_db, monkeypatch):
    for name in ("001_auth*", "004_student*", "005_student*", "007_timetable*", "009_timetable*", "011_timetable*", "034_timetable*", "040_cohort*"):
        for file in MIGRATIONS.glob(f"{name}.sql"):
            connection.execute(file.read_text(encoding="utf-8").replace("%", "%%"), ())
    connection.execute("INSERT INTO user_identity_map (erp_id, email, role, dept) VALUES ('S1', 's1@dau.ac.in', 'student', 'ICT')")
    monkeypatch.setenv("CURRENT_SEMESTER_LABEL", WINTER)
    monkeypatch.setattr(service, "CURRENT_SEMESTER_LABEL", WINTER)
    return postgres_db


def rows():
    return connection.query("SELECT * FROM timetable_master WHERE semester_label = %s", (WINTER,))


def times(code):
    return sorted((slot["day"], slot["start_time"]) for slot in service.get_effective_timetable(STUDENT)["timetable"]
                  if slot["course_code"] == code)


@pytest.fixture
def winter(tables, monkeypatch):
    """The bundled winter timetable. The student takes CS415, removed one core class and moved another for themselves."""
    assert seed_timetable.seed() > 0
    service.update_student_cohort(dict(STUDENT), 3, 6, "A", None, timetable_dept="ICT")
    service.save_elective_selections(STUDENT, ["CS415"])
    book = campus_schedule.winter_rows()
    monkeypatch.setattr(campus_schedule, "winter_rows", lambda: book)
    return book


def test_an_elective_on_another_day_stays_chosen(winter):
    before = times("CS415")
    slot = next(row for row in winter if row["course_code"] == "CS415" and row["day_of_week"] == 4)
    slot["day_of_week"] = 0
    assert seed_timetable.seed() == 1
    assert len(before) == 3 and [day for day, _ in times("CS415")] == ["Monday", "Thursday", "Tuesday"]
    assert seed_timetable.seed() == 0


def test_a_new_slot_of_an_elective_goes_to_those_who_take_it(winter):
    slot = next(row for row in winter if row["course_code"] == "CS415")
    winter.append({**slot, "day_of_week": 0, "start_time": "17:00", "end_time": "17:50"})
    seed_timetable.seed()
    assert len(times("CS415")) == 4
    assert connection.query("SELECT count(*) AS n FROM student_elective_selections")[0]["n"] == 4


def test_a_change_of_ones_own_follows_a_moved_core_class(winter):
    core = next(slot for slot in service.get_effective_timetable(STUDENT)["timetable"] if slot["course_code"] != "CS415")
    connection.execute("INSERT INTO timetable_overrides (erp_id, kind, master_id) VALUES ('S1', 'remove', %s)", (core["master_id"],))
    row = connection.query("SELECT * FROM timetable_master WHERE id = %s", (core["master_id"],))[0]
    moved = next(r for r in winter if all(str(r[f] or "") == str(row[f] or "") for f in (
        "sem", "sec", "program", "branch", "lab_group", "course_code", "session_type", "day_of_week")))
    moved["day_of_week"] = 5
    assert seed_timetable.seed() == 1
    now = service.get_effective_timetable(STUDENT)["timetable"]
    assert not any(slot["day"] == "Saturday" for slot in now)
    assert core["master_id"] not in {slot["master_id"] for slot in now}


def test_a_class_that_is_gone_is_no_longer_shown(winter):
    winter[:] = [row for row in winter if row["course_code"] != "CS415"]
    assert seed_timetable.seed() >= 3
    assert times("CS415") == []


def record(code, day, room="LT-1", **more):
    return TimetableRecord(**{field.name: "" for field in dataclasses.fields(TimetableRecord)} | {
        "program": "BTech", "branch": "ICT", "year": 3, "semester": 6, "section": "", "day": "", "day_of_week": day,
        "start_time": "10:00", "end_time": "10:50", "course_code": code, "course_name": code, "course_type": "Elective",
        "session_type": "lecture", "room": room} | more)


@pytest.fixture
def imported(tables):
    """Two electives from a workbook, and a lab from another file."""
    connection.execute("""INSERT INTO timetable_master (year, sem, sec, day_of_week, start_time, end_time, course_code, course_name,
                              session_type, semester_label, program, branch)
                          VALUES (3, 6, '', 2, '14:00', '16:00', 'IT999', 'Lab', 'lab', %s, 'BTech', 'ICT')""", (WINTER,))
    load(record("IT901", 0), record("IT902", 1))
    chosen = connection.query("SELECT id FROM timetable_master WHERE course_code = 'IT901'")[0]["id"]
    connection.execute("INSERT INTO student_elective_selections (erp_id, master_id) VALUES ('S1', %s)", (chosen,))


def load(*records, **how):
    return import_timetable_xlsx._import_to_db(list(records), WINTER, os.environ["AUTH_DB_URL"], **how)


def chosen():
    return [row["course_code"] for row in connection.query(
        "SELECT m.course_code FROM student_elective_selections s JOIN timetable_master m ON m.id = s.master_id")]


def test_importing_a_workbook_again_keeps_choices_and_labs(imported):
    assert load(record("IT901", 0, room="LT-9"), record("IT902", 3)) == 2
    assert chosen() == ["IT901"]
    assert sorted((row["course_code"], row["day_of_week"], row["room"]) for row in rows()) == [
        ("IT901", 0, "LT-9"), ("IT902", 3, "LT-1"), ("IT999", 2, None)]
    assert load(record("IT901", 0, room="LT-9"), record("IT902", 3)) == 0


def test_a_chosen_class_is_deleted_only_on_request(imported):
    with pytest.raises(StudentChoicesAtRisk, match="1 students"):
        load(record("IT902", 1))
    assert chosen() == ["IT901"] and len(rows()) == 3
    load(record("IT902", 1), force=True)
    assert chosen() == [] and len(rows()) == 2
    # Nobody chose this one.
    load(record("IT903", 1))
    assert "IT902" not in {row["course_code"] for row in rows()}


def test_an_empty_workbook_changes_nothing(imported):
    assert load() == 0 and len(rows()) == 3


def test_replacing_a_cohort_from_a_csv_keeps_choices(imported, tmp_path):
    path = tmp_path / "classes.csv"
    header = "year,sem,sec,day,start_time,end_time,course_code,course_name,program,branch,course_type,session_type\n"
    lab = "3,6,,Wednesday,14:00,16:00,IT999,Lab,BTech,ICT,,lab\n"
    path.write_text(header + lab + "3,6,,Friday,11:00,11:50,IT901,New name,BTech,ICT,Elective,lecture\n")
    import_csv(path, replace_cohort=True)
    assert chosen() == ["IT901"] and len(rows()) == 2
    path.write_text(header + lab)
    with pytest.raises(StudentChoicesAtRisk):
        import_csv(path, replace_cohort=True)
    assert len(rows()) == 2


def run_labs(monkeypatch, *arguments):
    monkeypatch.setattr("sys.argv", ["import_lab_timetable.py", "--semester", WINTER, *arguments])
    import_lab_timetable.main()


def test_labs_are_replaced_as_a_whole(imported, monkeypatch):
    lab = connection.query("SELECT id FROM timetable_master WHERE course_code = 'IT999'")[0]["id"]
    connection.execute("INSERT INTO timetable_overrides (erp_id, kind, master_id) VALUES ('S1', 'remove', %s)", (lab,))
    with pytest.raises(SystemExit):
        run_labs(monkeypatch)
    assert len(rows()) == 3
    run_labs(monkeypatch, "--force")
    codes = {row["course_code"] for row in rows()}
    assert {"IT901", "IT902"} < codes and "IT999" not in codes
    # A failure leaves the labs as they were.
    before = len(rows())
    real = import_lab_timetable.extract_tables_from_md
    monkeypatch.setattr(import_lab_timetable, "extract_tables_from_md",
                        lambda *a: [{**row, "end_time": None} for row in real(*a)][:3])
    with pytest.raises(Exception):
        run_labs(monkeypatch)
    assert len(rows()) == before
