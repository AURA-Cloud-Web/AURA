"""Errors are grouped, kept without personal data, and written to a real PostgreSQL."""
import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import error_tracking
from api.auth import Identity
from api.routes import error_routes, identity_routes
from api.routes.admin_routes import _require_admin
from db import connection

SECRET = {"X-Internal-Secret": "resolve"}


@pytest.fixture
def tracker(postgres_db, monkeypatch):
    migration = Path(connection.__file__).parent / "migrations/032_error_reports.sql"
    connection.execute(migration.read_text(encoding="utf-8"))
    tracker = error_tracking.ErrorTracker(flush_seconds=3600)
    monkeypatch.setattr(error_tracking, "tracker", tracker)
    monkeypatch.setenv("AURA_ERROR_TRACKING", "true")
    error_tracking.install(production=False)
    yield tracker
    logging.getLogger().removeHandler(tracker)
    if tracker._timer:
        tracker._timer.cancel()


@pytest.fixture
def client(tracker, monkeypatch):
    monkeypatch.setattr(identity_routes, "INTERNAL_RESOLVE_SECRET", "resolve")
    app = FastAPI()
    app.include_router(error_routes.router)
    app.dependency_overrides[_require_admin] = lambda: Identity(erp_id="ADM1", role="admin")
    return TestClient(app)


def saved(client, tracker, **params):
    tracker.write()
    return client.get("/admin/errors", params=params).json()["errors"]


def fail(question):
    raise ValueError(f"cannot answer {question}")


def test_the_same_error_is_one_row_without_what_was_asked(client, tracker):
    for question in ("my grade in IT302", "fees of 202401001"):
        try:
            fail(question)
        except ValueError:
            logging.getLogger("aura.chat").exception("[chat] failed for %s", question)
    (row,) = saved(client, tracker)
    assert (row["source"], row["kind"], row["message"], row["occurrences"]) == (
        "server", "ValueError", "[chat] failed for %s", 2)
    assert row["location"] == "tests/test_error_tracking.py in fail"
    assert "in fail" in row["stack"]
    assert "IT302" not in str(row) and "202401001" not in str(row)


def test_warnings_and_its_own_trouble_are_left_out(client, tracker):
    logging.getLogger("aura.chat").warning("slow")
    error_tracking.logger.error("not saved")
    assert saved(client, tracker) == []


def test_a_browser_error_is_cleaned_and_a_new_build_does_not_split_it(client, tracker):
    for build in ("a1b2", "c3d4"):
        answer = client.post("/internal/errors", headers=SECRET, json={
            "source": "browser", "kind": "TypeError",
            "message": "No user parth@dau.ac.in at https://aura.app/x?q=secret for 202401001",
            "location": "/dashboard", "stack": f"at t (https://aura.app/_next/{build}.js?v=1:10:5)",
        })
        assert answer.json() == {"accepted": True}
    (row,) = saved(client, tracker)
    assert row["message"] == "No user <email> at <url> for <n>"
    assert row["occurrences"] == 2 and "aura.app" not in row["stack"]


def test_a_resolved_error_comes_back_when_it_happens_again(client, tracker):
    logging.getLogger("aura").error("broken")
    (row,) = saved(client, tracker)
    client.post(f"/admin/errors/{row['fingerprint']}/resolve")
    assert saved(client, tracker) == []
    assert saved(client, tracker, include_resolved=True)[0]["resolved_by"] == "ADM1"
    logging.getLogger("aura").error("broken")
    assert saved(client, tracker)[0]["occurrences"] == 2


def test_the_table_stays_small(client, tracker, monkeypatch):
    monkeypatch.setattr(error_tracking, "MAX_ROWS", 3)
    connection.execute(
        """INSERT INTO error_reports (fingerprint, source, kind, message, location, stack, last_seen)
           VALUES ('old', 'site', 'Error', '', '', '', now() - interval '31 days')""")
    for n in range(5):
        tracker.add("site", f"Error {n}", "", "", "", None)
    assert len(saved(client, tracker)) == 3


def test_a_flood_is_cut_off_and_strangers_are_refused(client, tracker, monkeypatch):
    monkeypatch.setattr(error_tracking, "MAX_POSTS_A_MINUTE", 2)
    body = {"source": "browser", "kind": "Error"}
    assert client.post("/internal/errors", json=body, headers={"X-Internal-Secret": "guess"}).status_code == 403
    monkeypatch.setattr(error_tracking.time, "monotonic", lambda: 600.0)
    answers = [client.post("/internal/errors", json=body, headers=SECRET).json()["accepted"] for _ in range(3)]
    assert answers == [True, True, False]


def test_a_database_outage_is_survived(tracker, monkeypatch, caplog):
    monkeypatch.setattr(connection, "get_conn", lambda: (_ for _ in ()).throw(OSError("down")))
    logging.getLogger("aura").error("broken")
    tracker.write()
    assert "1 kinds of error were not saved: OSError" in caplog.text


def test_browser_rows_cannot_evict_server_errors(client, tracker, monkeypatch):
    monkeypatch.setattr(error_tracking, "MAX_ROWS", 2)
    tracker.add("server", "BackendError", "", "", "", None)
    for n in range(6):
        tracker.add("browser", f"Error {n}", "", "", "", None)
    sources = [row["source"] for row in saved(client, tracker)]
    assert sources.count("server") == 1 and sources.count("browser") == 2
