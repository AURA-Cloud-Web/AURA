"""Class reminders read the database a fixed number of times, however many students subscribe."""
import datetime
from pathlib import Path

import pytest

from db import connection
from pipeline import feature_switches
from pipeline.timetable import notifier, service

MONDAY_0850 = datetime.datetime(2026, 9, 21, 8, 50, tzinfo=service._IST)
MIGRATIONS = Path(connection.__file__).parent / "migrations"


@pytest.fixture
def campus(postgres_db, monkeypatch):
    """40 students in two sections; one replaced class, one own class, one removed class, one elective."""
    for name in ("001_*", "004_student*", "005_*", "007_*", "009_timetable*", "011_*", "034_*", "040_*"):
        for path in sorted(MIGRATIONS.glob(f"{name}.sql")):
            connection.execute(path.read_text(encoding="utf-8").replace("%", "%%"), ())
    monkeypatch.setattr(service, "CURRENT_SEMESTER_LABEL", "")
    students = [f"2024010{n:02d}" for n in range(40)]
    for n, erp_id in enumerate(students):
        connection.execute(
            """INSERT INTO user_identity_map (erp_id, email, role, dept, current_year, current_sem, current_sec, is_active)
               VALUES (%s, %s, 'student', 'ICT', 3, 5, %s, TRUE)""",
            (erp_id, f"{erp_id}@dau.ac.in", "AB"[n % 2]))

    def add_class(sec, start, code, course_type="Core"):
        connection.execute(
            """INSERT INTO timetable_master (year, sem, sec, day_of_week, start_time, end_time, course_code,
                                             course_name, session_type, room, course_type)
               VALUES (3, 5, %s, 0, %s, '09:50', %s, %s, 'lecture', 'R1', %s)""",
            (sec, start, code, code, course_type))
        return connection.query("SELECT id FROM timetable_master WHERE course_code = %s", (code,))[0]["id"]

    morning = add_class("A", "09:00", "XX901")
    add_class("B", "10:00", "XX902")
    elective = add_class("", "09:00", "XX903", "Elective")

    def override(erp_id, kind, master_id=None, start=None, code=None):
        connection.execute(
            """INSERT INTO timetable_overrides (erp_id, kind, master_id, day_of_week, start_time, end_time,
                                                course_code, course_name, session_type)
               VALUES (%s, %s, %s, 0, %s, '10:50', %s, %s, 'lecture')""",
            (erp_id, kind, master_id, start, code, code))

    override(students[0], "remove", morning)
    override(students[1], "add", None, "09:00", "XX904")
    connection.execute("INSERT INTO student_elective_selections (erp_id, master_id) VALUES (%s, %s)",
                       (students[3], elective))
    monkeypatch.setattr(notifier, "_get_active_subscriptions",
                        lambda: [{"id": n, "erp_id": erp_id} for n, erp_id in enumerate(students)])
    monkeypatch.setattr(notifier.redis_client, "available", lambda: True)
    monkeypatch.setattr(notifier.redis_client, "set_if_not_exists", lambda key, ttl_seconds: True)
    monkeypatch.setattr(notifier, "_record_sent", lambda *a: None)
    return students


@pytest.fixture
def sent(monkeypatch):
    log = []
    monkeypatch.setattr(notifier, "send_push",
                        lambda sub, title, body, **kw: log.append((sub["erp_id"], body)) or True)
    return log


@pytest.fixture
def queries(monkeypatch):
    # Kept in memory and refreshed in the background, so not part of a minute's cost.
    feature_switches._reload()
    log = []
    real = connection.query
    monkeypatch.setattr(connection, "query", lambda sql, params=(): log.append(sql) or real(sql, params))
    return log


def test_each_student_gets_their_own_reminders_from_few_queries(campus, sent, queries):
    notifier.run_scheduler_tick(MONDAY_0850)
    expected = {(erp_id, "XX901") for n, erp_id in enumerate(campus) if n % 2 == 0 and n != 0}
    expected |= {(campus[1], "XX904"), (campus[3], "XX903")}
    assert {(erp_id, body.split(" ")[0]) for erp_id, body in sent} == expected
    # 1 for the minute, 3 for the group, 2 for each of the two cohorts, 1 for the electives,
    # 1 for the names of all the classes that came with only a code.
    assert len(queries) == 10


def test_batch_and_single_lookups_agree(campus):
    batch = service.StudentBatch(campus)
    for erp_id in campus:
        assert (service.find_slots_starting_in(erp_id, 10, MONDAY_0850, batch)
                == service.find_slots_starting_in(erp_id, 10, MONDAY_0850))


def test_a_minute_without_classes_costs_one_query(campus, sent, queries):
    notifier.run_scheduler_tick(MONDAY_0850.replace(minute=51))
    assert sent == []
    assert len(queries) == 1


def test_a_failed_batch_falls_back_to_one_student_at_a_time(campus, sent, monkeypatch):
    monkeypatch.setattr(service, "StudentBatch", lambda ids: (_ for _ in ()).throw(RuntimeError("test")))
    notifier.run_scheduler_tick(MONDAY_0850)
    assert len(sent) == 21
