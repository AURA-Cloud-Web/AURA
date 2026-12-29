"""Classes the retry queue gave up on: an admin sees them, and can hand them back."""
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth import Identity, require_identity
from api.routes import calendar_failure_routes
from api.routes.admin_routes import _require_admin
from db import connection
from pipeline.google_calendar import token_vault

MIGRATION = Path(connection.__file__).parent / "migrations/020_google_calendar_tables.sql"
SLOT = {"id": "c1", "course_code": "CT303", "course_name": "Data Communication", "room": "LT-2"}


@pytest.fixture(params=["postgres", "sqlite"], autouse=True)
def store(request, monkeypatch, tmp_path):
    if request.param == "postgres":
        request.getfixturevalue("postgres_db")
        connection.execute(MIGRATION.read_text(encoding="utf-8"))
    else:
        monkeypatch.delenv("AUTH_DB_URL", raising=False)
        monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "vault.db"))


def client(role="admin"):
    app = FastAPI()
    app.include_router(calendar_failure_routes.router)
    checked = _require_admin if role == "admin" else require_identity
    app.dependency_overrides[checked] = lambda: Identity(erp_id="ADM1", role=role)
    return TestClient(app)


def fail(erp_id="S1", slot_key="c1", action="create", failed_at="2026-12-27 02:00:00"):
    payload = json.dumps({"action": action, "slot": SLOT, "old_event_id": "secret-event"})
    with token_vault._connect() as conn:
        conn.execute(
            """INSERT INTO gcal_dlq (erp_id, slot_key, payload, attempts, last_error, failed_at)
               VALUES (?, ?, ?, 4, 'HTTP 403', ?)""",
            (erp_id, slot_key, payload, failed_at),
        )


def rows(table):
    with token_vault._connect() as conn:
        return conn.execute(f"SELECT * FROM {table}").fetchall()


def test_the_newest_failure_of_a_class_is_listed_without_its_calendar_details():
    fail()
    fail(failed_at="2026-12-28 02:00:00")
    fail(slot_key="c2", action="delete")
    answer = client().get("/admin/calendar-failures")
    body = answer.json()
    assert body["total"] == 2
    removing, adding = body["failures"]
    assert removing["removing"] is True
    assert (adding["erp_id"], adding["course"], adding["attempts"], adding["error"]) == ("S1", "CT303", 4, "HTTP 403")
    assert adding["failed_at"].startswith("2026-12-28T02:00:00")
    assert "secret-event" not in answer.text and "LT-2" not in answer.text


def test_a_class_that_a_later_sync_put_in_the_calendar_is_not_listed():
    fail(failed_at="2020-01-01 02:00:00")
    with token_vault._connect() as conn:
        conn.execute(
            """INSERT INTO gcal_synced_events (erp_id, slot_key, google_event_id, updated_at)
               VALUES ('S1', 'c1', 'event-1', CURRENT_TIMESTAMP)""")
    assert client().get("/admin/calendar-failures").json() == {"total": 0, "failures": []}


def test_try_again_moves_it_to_the_queue_once():
    fail()
    fail()
    newest = client().get("/admin/calendar-failures").json()["failures"][0]["id"]
    assert client().post(f"/admin/calendar-failures/{newest}/retry").json() == {"queued": True}
    assert len(rows("gcal_dlq")) == 0
    (queued,) = rows("gcal_retry_queue")
    payload = queued["payload"]
    assert (json.loads(payload) if isinstance(payload, str) else payload)["slot"] == SLOT
    assert queued["attempt"] == 0
    assert client().post(f"/admin/calendar-failures/{newest}/retry").status_code == 404


def test_dismiss_takes_it_off_and_queues_nothing():
    fail()
    (failure,) = client().get("/admin/calendar-failures").json()["failures"]
    assert client().post(f"/admin/calendar-failures/{failure['id']}/dismiss").status_code == 200
    assert len(rows("gcal_dlq")) == len(rows("gcal_retry_queue")) == 0


def test_disconnecting_the_calendar_removes_its_failures():
    fail()
    fail(erp_id="S2")
    token_vault.unlink_calendar("S1")
    assert [row["erp_id"] for row in rows("gcal_dlq")] == ["S2"]


@pytest.mark.parametrize("role", ["student", "faculty"])
def test_only_an_admin_gets_in(role):
    other = client(role)
    assert other.get("/admin/calendar-failures").status_code == 403
    assert other.post("/admin/calendar-failures/1/retry").status_code == 403
    assert other.post("/admin/calendar-failures/1/dismiss").status_code == 403
