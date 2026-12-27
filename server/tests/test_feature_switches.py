"""Switching a feature off reaches the people using it, against a real PostgreSQL."""
import datetime
from pathlib import Path
import threading

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.auth import Identity
from api.routes import chat_routes, feature_routes
from api.routes.admin_routes import _require_admin
from db import connection
from pipeline import feature_switches
from pipeline.timetable import booking_service, notifier


@pytest.fixture(autouse=True)
def fresh():
    feature_switches.reset_for_tests()
    yield
    feature_switches.reset_for_tests()


@pytest.fixture
def client(postgres_db):
    migration = Path(connection.__file__).parent / "migrations/033_feature_switches.sql"
    connection.execute(migration.read_text(encoding="utf-8"))
    app = FastAPI()
    app.include_router(feature_routes.router)
    app.dependency_overrides[_require_admin] = lambda: Identity(erp_id="ADM1", role="admin")

    @app.post("/speech", dependencies=[Depends(feature_switches.require("voice"))])
    def speech():
        return {"text": "hello"}

    return TestClient(app)


def switch(client, name, on):
    return client.put(f"/admin/features/{name}", json={"on": on})


def test_a_switch_takes_effect_at_once_and_says_who_changed_it(client):
    assert client.post("/speech").status_code == 200
    (voice,) = [f for f in switch(client, "voice", False).json()["features"] if f["name"] == "voice"]
    assert (voice["is_on"], voice["changed_by"]) == (False, "ADM1")
    refused = client.post("/speech")
    assert (refused.status_code, refused.headers["X-Error-Code"]) == (403, "FEATURE_PAUSED")
    assert refused.json()["detail"] == "Voice input is paused right now. Please type your question."
    switch(client, "voice", True)
    assert client.post("/speech").status_code == 200


def test_unknown_features_are_refused(client):
    assert switch(client, "voise", False).status_code == 404
    with pytest.raises(KeyError):
        feature_switches.is_on("voise")


def test_only_admins_can_switch(client):
    client.app.dependency_overrides.clear()
    assert switch(client, "voice", False).status_code in (401, 403)


def test_guests_new_bookings_and_reminders_stop_where_they_start(client, monkeypatch):
    for name in ("guest_chat", "bookings", "reminders"):
        switch(client, name, False)

    with pytest.raises(HTTPException) as guest:
        chat_routes._resolve_request(None, Identity(erp_id="guest-1", role="guest"), None)
    assert guest.value.headers == {"X-Error-Code": "FEATURE_PAUSED"}

    with pytest.raises(booking_service.booking_store.BookingForbiddenError, match="paused"):
        booking_service.propose_booking(
            Identity(erp_id="S1", role="student"), title="BTP", start_at_iso="2027-01-05T10:00:00",
            end_at_iso="2027-01-05T10:30:00")

    monkeypatch.setattr(notifier, "_send_exam_reminders", lambda now: pytest.fail("sent a reminder"))
    assert notifier.run_scheduler_tick(datetime.datetime(2027, 1, 5, 10, tzinfo=datetime.timezone.utc)) == 0


def test_another_process_follows_within_the_refresh_time(client, monkeypatch):
    assert feature_switches.is_on("voice")
    connection.execute("INSERT INTO feature_switches (name, is_on, changed_by) VALUES ('voice', FALSE, 'ADM2')")
    assert feature_switches.is_on("voice")
    monkeypatch.setattr(feature_switches, "REFRESH_SECONDS", 0)
    feature_switches.is_on("voice")
    for thread in threading.enumerate():
        if thread.name == "feature-switches":
            thread.join(5)
    monkeypatch.setattr(feature_switches, "REFRESH_SECONDS", 3600)
    assert not feature_switches.is_on("voice")


def test_a_database_outage_keeps_the_last_known_answer(client, monkeypatch):
    switch(client, "voice", False)
    monkeypatch.setattr(connection, "query", lambda *_: (_ for _ in ()).throw(OSError("down")))
    feature_switches._reload()
    assert not feature_switches.is_on("voice")
    feature_switches.reset_for_tests()
    assert feature_switches.is_on("voice")
