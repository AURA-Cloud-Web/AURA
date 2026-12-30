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


@pytest.mark.parametrize("field", ["role", "erp_id", "is_admin", "permissions"])
def test_personal_writes_reject_identity_fields(field):
    from pydantic import ValidationError

    for model, payload in (
        (routes.SaveCohortIn, dict(program="BTech", year=1, semester=2, section="A")),
        (routes.ElectiveSelectionsIn, dict(course_codes=[])),
        (routes.TimetableChangeIn, dict(kind="add")),
    ):
        with pytest.raises(ValidationError) as caught:
            model(**payload, **{field: "admin"})
        assert caught.value.errors()[0]["type"] == "extra_forbidden"
