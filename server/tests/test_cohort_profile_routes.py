"""The setup form must find the branch it saved, for every programme."""

from types import SimpleNamespace

import pytest

from api.routes import timetable_routes as routes

STUDENT = SimpleNamespace(erp_id="TEST", role="student")


@pytest.mark.parametrize("program, branch, key", [
    ("BTech", "ICT-CS", "ICTCS"),
    ("BS-MS", "DS + AI", "BSMSDSAI"),
    ("MSc", "DS", "MSCDS"),
    ("MTech", "Core", None),
    ("MTech", None, None),
])
def test_saved_branch_matches_the_offered_branch(monkeypatch, program, branch, key):
    saved = {}

    def save(_identity, **fields):
        saved.update(fields)
        return {}

    monkeypatch.setattr(routes.service, "update_student_cohort", save)
    monkeypatch.setattr(routes.timetable_sync, "resync_if_linked", lambda _: None)
    routes.post_cohort_profile(
        routes.SaveCohortIn(program=program, branch=branch, year=1, semester=2, section="A"), STUDENT)
    assert saved["timetable_dept"] == key

    rows = [{"program": program, "branch": branch, "year": 1, "sem": 2, "sec": "A", "lab_group": "", "course_type": "Core"}]
    monkeypatch.setattr(routes.db_conn, "query", lambda *_: rows)
    if branch:
        assert routes.get_cohort_options(STUDENT)["options"][0]["branch_keys"] == {branch: key}

    monkeypatch.setattr(routes.db_conn, "query", lambda *_: [
        {"current_year": 1, "current_sem": 2, "current_sec": "A", "current_lab_group": None, "dept": key}])
    assert routes.get_cohort_profile(STUDENT)["cohort_key"] == key


@pytest.mark.parametrize("year, sem, branch, expected", [
    (0, 0, "", [""]),
    (0, 0, "EVD", []),
    (3, 6, "", []),
])
def test_only_shared_electives_enable_other_years(monkeypatch, year, sem, branch, expected):
    core = dict(program="BTech", branch="ICT", year=1, sem=2, sec="A", lab_group="", course_type="Core")
    elective = dict(core, program="Elective", branch=branch, year=year, sem=sem, course_type="Elective")
    monkeypatch.setattr(routes.db_conn, "query", lambda *_: [core, elective])
    options = routes.get_cohort_options(STUDENT)["options"]
    btech = next(item for item in options if item["program"] == "BTech")
    assert btech["years"][0]["elective_branches"] == expected
    assert all(row["year"] > 0 for option in options for row in option["years"])
