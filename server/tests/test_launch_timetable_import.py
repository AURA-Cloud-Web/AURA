from pathlib import Path

import pytest

from db.connection import get_conn
from db.import_timetable import import_csv
from pipeline.timetable import service


def test_semester_import_visible_to_student_and_safe_to_repeat(postgres_db, monkeypatch, tmp_path):
    migrations = Path(__file__).resolve().parents[1] / "db/migrations"
    with get_conn() as conn, conn.cursor() as cur:
        for filename in ("001_auth_schema.sql", "004_student_profile_and_timetable.sql",
                         "005_student_elective_selections.sql", "007_timetable_master_course_columns.sql",
                         "009_timetable_master_lab_group.sql", "011_timetable_semester_label.sql"):
            cur.execute((migrations / filename).read_text())
    path = tmp_path / "schedule.csv"
    header = "year,sem,sec,day,start_time,end_time,course_code,course_name\n"
    row = "2,3,B,Tuesday,09:00,10:00,TEST1,Sample lab\n"
    path.write_text(header + row)
    monkeypatch.setenv("CURRENT_SEMESTER_LABEL", "Autumn Test")
    monkeypatch.setattr(service, "CURRENT_SEMESTER_LABEL", "Autumn Test")
    assert import_csv(path, semester="Prior Term") == 1
    assert import_csv(path) == 1
    assert import_csv(path) == 0
    identity = {"erp_id": "TEST", "role": "student", "current_year": 2, "current_sem": 3, "current_sec": "B"}
    slots = service.get_effective_timetable(identity)["timetable"]
    assert [slot["course_code"] for slot in slots] == ["TEST1"]

    # A malformed replacement must leave the previous schedule intact.
    path.write_text(header + row + row.replace("Tuesday", "InvalidDay"))
    with pytest.raises(ValueError, match="row 3"):
        import_csv(path, replace_cohort=True)
    assert service.get_effective_timetable(identity)["timetable"] == slots

    path.write_text(header + row.replace("TEST1", "TEST2"))
    assert import_csv(path, replace_cohort=True) == 1
    assert [s["course_code"] for s in service.get_effective_timetable(identity)["timetable"]] == ["TEST2"]
    monkeypatch.setattr(service, "CURRENT_SEMESTER_LABEL", "Prior Term")
    assert [s["course_code"] for s in service.get_effective_timetable(identity)["timetable"]] == ["TEST1"]


@pytest.mark.parametrize("program,branch", [("BTech", "MnC"), ("MSc", "ICT"), ("", "")])
def test_replacement_preserves_other_programmes(postgres_db, tmp_path, program, branch):
    migrations = Path(__file__).resolve().parents[1] / "db/migrations"
    with get_conn() as conn, conn.cursor() as cur:
        for filename in ("001_auth_schema.sql", "004_student_profile_and_timetable.sql",
                         "007_timetable_master_course_columns.sql", "009_timetable_master_lab_group.sql",
                         "011_timetable_semester_label.sql"):
            cur.execute((migrations / filename).read_text())
    path = tmp_path / "schedule.csv"
    header = "year,sem,sec,day,start_time,end_time,course_code,course_name,program,branch\n"
    row = "2,3,B,Tuesday,09:00,10:00,OLD,Original class,BTech,ICT\n"
    other = f"2,3,B,Wednesday,09:00,10:00,OTHER,Other class,{program},{branch}\n"
    path.write_text(header + row + other)
    assert import_csv(path, semester="Autumn Test") == 2
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM timetable_master WHERE course_code='OTHER'")
        other_id = cur.fetchone()["id"]

    path.write_text(header + row.replace("OLD", "NEW"))
    assert import_csv(path, replace_cohort=True, semester="Autumn Test") == 1
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id,course_code FROM timetable_master ORDER BY course_code")
        rows = cur.fetchall()
    assert [row["course_code"] for row in rows] == ["NEW", "OTHER"]
    assert rows[1]["id"] == other_id
