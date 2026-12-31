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
                         "009_timetable_master_lab_group.sql", "011_timetable_semester_label.sql", "034_timetable_preferences.sql", "040_cohort_term.sql"):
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
                         "005_student_elective_selections.sql", "007_timetable_master_course_columns.sql", "009_timetable_master_lab_group.sql",
                         "011_timetable_semester_label.sql", "034_timetable_preferences.sql", "040_cohort_term.sql"):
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


def test_render_seed_restores_empty_term_once_and_separates_programs(postgres_db, monkeypatch):
    from db.seeds.seed_timetable import seed

    migrations = Path(__file__).resolve().parents[1] / "db/migrations"
    with get_conn() as conn, conn.cursor() as cur:
        for name in ("001_auth_schema.sql", "004_student_profile_and_timetable.sql",
                     "005_student_elective_selections.sql", "007_timetable_master_course_columns.sql",
                     "009_timetable_master_lab_group.sql", "011_timetable_semester_label.sql", "034_timetable_preferences.sql", "040_cohort_term.sql"):
            cur.execute((migrations / name).read_text())
    monkeypatch.setenv("CURRENT_SEMESTER_LABEL", "Winter 2027")
    assert seed() == 0
    label = "Autumn 2026-27"
    monkeypatch.setenv("CURRENT_SEMESTER_LABEL", label)
    monkeypatch.setattr(service, "CURRENT_SEMESTER_LABEL", label)
    student = {"erp_id": "TEST", "role": "student", "current_year": 1, "current_sem": 1,
               "current_sec": "A", "dept": "ICT"}
    assert not service.get_effective_timetable(student)["timetable"]
    assert seed() > 0
    slots = service.get_effective_timetable(student)["timetable"]
    assert any(s["course_code"] == "IC101" and s["room"] == "CEP-103" for s in slots)
    assert service.get_faculty_rows("AM")
    for dept in ("MScIT", "MScDS", "BSMSIT", "BSMSDS", "MTech"):
        other = service.get_effective_timetable({**student, "dept": dept})["timetable"]
        assert other and all(s["course_code"] != "IC101" for s in other)
    assert seed() == 0
    assert service.get_effective_timetable(student)["timetable"] == slots
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO timetable_overrides (erp_id, kind, master_id) VALUES (%s, 'remove', %s)",
                    (student["erp_id"], slots[0]["master_id"]))
        conn.commit()
    assert seed() == 0
    assert service.get_effective_timetable(student)["timetable"] == slots[1:]


def test_winter_personal_timetable(postgres_db, monkeypatch):
    from db.seeds.seed_timetable import seed
    from types import SimpleNamespace
    from api.routes import timetable_routes
    from pipeline.timetable import campus_schedule

    migrations = Path(__file__).resolve().parents[1] / "db/migrations"
    with get_conn() as conn, conn.cursor() as cur:
        for pattern in ("001_auth*", "004_student*", "005_student*", "007_timetable*",
                        "009_timetable*", "011_timetable*", "034_timetable*", "040_cohort*"):
            cur.execute(next(migrations.glob(pattern)).read_text())
        cur.execute("""INSERT INTO user_identity_map (erp_id, email, role, dept, is_active)
                       VALUES ('TEST','test@example.org','student','MnC',TRUE)""")
    label = "Winter 2026-27"
    monkeypatch.setenv("CURRENT_SEMESTER_LABEL", label)
    monkeypatch.setattr(service, "CURRENT_SEMESTER_LABEL", label)
    assert seed() > 0
    student = {"erp_id": "TEST", "role": "student", "dept": "MnC"}
    identity = SimpleNamespace(**student)
    options = timetable_routes.get_cohort_options(identity)["options"]
    btech = next(o for o in options if o["program"] == "BTech")
    assert {"ICT", "ICT-CS"} <= set(btech["branches"])
    assert {"G2", "T3"} <= set(btech["years"][0]["groups"][""])
    monkeypatch.setattr(timetable_routes.timetable_sync, "resync_if_linked", lambda _: None)
    timetable_routes.post_cohort_profile(timetable_routes.SaveCohortIn(
        program="BTech", year=1, semester=2, section="A", branch="ICT", lab_group="G2/T3"
    ), identity)
    saved = timetable_routes.get_cohort_profile(identity)
    assert saved["cohort_key"] == btech["branch_keys"]["ICT"] == "ICT"
    assert saved["current_lab_group"] == "G2/T3" and saved["is_configured"]
    slots = service.get_effective_timetable(student)["timetable"]
    assert {"IC108", "IP102", "IC111"} <= {s["course_code"] for s in slots}
    assert not any(s["course_code"] == "MC102" for s in slots)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT DISTINCT lab_group FROM timetable_master WHERE id = ANY(%s::uuid[])",
                    ([s["master_id"] for s in slots],))
        assert {r["lab_group"] for r in cur.fetchall()} == {"", "G1/G2", "T3"}
    service.update_student_cohort(student, 3, 6, "A", None, timetable_dept="ICT")
    assert "IT559" not in {s["course_code"] for s in service.get_effective_timetable(student)["timetable"]}
    choices = service.get_available_electives(student)["electives"]
    assert [c["course_name"] for c in choices if c["course_code"] == "IT559"] == ["Distributed Systems"]
    service.save_elective_selections(student, ["IT559"])

    def selected():
        return [s for s in service.get_effective_timetable(student)["timetable"] if s["course_code"] == "IT559"]

    before = selected()
    assert {s["session_type"] for s in before} == {"lab", "lecture"}
    assert seed() == 0
    rows = campus_schedule.winter_rows()
    for row in rows:
        if row["course_code"] == "IT559":
            row["room"] = "New room"
    monkeypatch.setattr(campus_schedule, "winter_rows", lambda: rows)
    assert seed() > 0
    assert {s["master_id"] for s in selected()} == {s["master_id"] for s in before}
    assert all(s["room"] == "New room" for s in selected())

    # Check that reset runs under the same lock and clears only the saved choices.
    assert service.save_elective_selections(student, [])["status"] == "reset"
    assert not selected()
    service.save_elective_selections(student, ["IT559"])

    # Simulate a rejected insert after the old choices were deleted. Only
    # the disposable test schema is affected. Existing rows stay valid.
    import psycopg2
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE student_elective_selections ADD CONSTRAINT reject_new CHECK (false) NOT VALID")
    with pytest.raises(psycopg2.errors.CheckViolation):
        service.save_elective_selections(student, ["IT567"])
    assert {s["master_id"] for s in selected()} == {s["master_id"] for s in before}
