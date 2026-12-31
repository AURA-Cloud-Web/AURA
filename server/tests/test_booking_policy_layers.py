"""Booking rules of the university, a department and a professor, one on top of the other."""
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import calendar_routes
from db import connection
from helpers import make_auth_headers
from pipeline.google_calendar import token_vault
from pipeline.timetable import booking_store

MIGRATIONS = Path(connection.__file__).parent / "migrations"


@pytest.fixture(params=["sqlite", "postgres"], autouse=True)
def store(request, tmp_path, monkeypatch):
    if request.param == "postgres":
        request.getfixturevalue("postgres_db")
        for name in ("020_google_calendar_tables", "023_calendar_agent_tasks", "024_calendar_phase3_goals",
                     "025_calendar_phase4_coordination", "038_booking_policy_choices"):
            connection.execute((MIGRATIONS / f"{name}.sql").read_text(encoding="utf-8"))
    else:
        monkeypatch.delenv("AUTH_DB_URL", raising=False)
        monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "rules.db"))
    booking_store._INITIALIZED_DBS.clear()
    yield
    booking_store._INITIALIZED_DBS.clear()


def save(scope_type, scope_id="default", department=None, **patch):
    return booking_store.upsert_booking_policy(
        scope_type=scope_type, scope_id=scope_id, patch=patch, updated_by_erp_id="ADM1", department=department)


def rules(**who):
    policy = booking_store.get_effective_policy(**{"faculty_erp_id": "PROF1", "department": "ICT", **who})
    return policy.min_notice_minutes, policy.cancellation_cutoff_minutes, policy.buffer_minutes


def test_one_own_rule_leaves_the_others_as_they_are():
    save("university", min_notice_minutes=720, cancellation_cutoff_minutes=600)
    saved = save("faculty", "PROF1", buffer_minutes=20)
    assert (saved.min_notice_minutes, saved.buffer_minutes) == (720, 20)
    assert rules() == (720, 600, 20)
    save("department", "ict", min_notice_minutes=240)
    assert rules() == (240, 600, 20)
    # A later change of a wider rule arrives too.
    save("university", cancellation_cutoff_minutes=300)
    assert rules() == (240, 300, 20)


def test_an_own_choice_stays_and_can_be_given_up():
    save("university", min_notice_minutes=720)
    save("faculty", "PROF1", min_notice_minutes=60)
    assert rules()[0] == 60
    save("faculty", "PROF1", min_notice_minutes=720)
    save("university", min_notice_minutes=480)
    assert rules()[0] == 480


def test_the_settings_page_saves_every_field_without_choosing_them():
    app = FastAPI()
    app.include_router(calendar_routes.router)
    save("university", min_notice_minutes=720)
    save("department", "ICT", cancellation_cutoff_minutes=600)
    headers = make_auth_headers("PROF1", "faculty", dept="ICT")
    with TestClient(app) as client:
        shown = client.get("/calendar/policies", headers=headers).json()
        assert (shown["min_notice_minutes"], shown["cancellation_cutoff_minutes"]) == (720, 600)
        saved = client.put("/calendar/policies", json={**shown, "buffer_minutes": 25}, headers=headers)
        assert saved.status_code == 200 and saved.json()["min_notice_minutes"] == 720
    save("university", min_notice_minutes=240)
    assert rules() == (240, 600, 25)


def test_rules_saved_before_keep_only_what_differs_from_the_built_in_value():
    save("university", min_notice_minutes=720)
    save("faculty", "PROF1", buffer_minutes=20)
    with token_vault._connect(immediate=True) as conn:
        conn.execute("UPDATE gcal_booking_policies SET set_fields = NULL, min_notice_minutes = 60 WHERE policy_scope = ?",
                     ("faculty:PROF1",))
    assert rules() == (720, 60, 20)


def test_a_choice_that_no_longer_fits_does_not_stop_booking():
    save("faculty", "PROF1", default_duration_minutes=90, buffer_minutes=20)
    save("university", max_duration_minutes=60)
    policy = booking_store.get_effective_policy(faculty_erp_id="PROF1")
    assert (policy.max_duration_minutes, policy.default_duration_minutes, policy.buffer_minutes) == (60, 30, 20)


def test_a_choice_that_does_not_fit_is_refused():
    save("university", max_duration_minutes=60)
    with pytest.raises(ValueError):
        save("faculty", "PROF1", default_duration_minutes=90)


def test_an_older_local_database_gets_the_column():
    if token_vault.uses_postgres():
        pytest.skip("PostgreSQL has a migration for it")
    save("university")
    with token_vault._connect(immediate=True) as conn:
        conn.execute("ALTER TABLE gcal_booking_policies DROP COLUMN set_fields")
    booking_store._INITIALIZED_DBS.clear()
    save("faculty", "PROF1", buffer_minutes=20)
    assert rules()[2] == 20
