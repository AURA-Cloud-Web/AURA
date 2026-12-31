"""Editing a shared event, and whose free times someone may compare."""
import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import calendar_routes
from helpers import make_auth_headers
from pipeline.google_calendar import reader, token_vault
from pipeline.timetable import booking_store, directory_service, service
from pipeline.timetable.booking_schemas import DirectoryParticipant

PEOPLE = {person.erp_id: person for person in (
    DirectoryParticipant(erp_id="PROF1", role="faculty", display_name="Prof. One", email="one@dau.ac.in"),
    DirectoryParticipant(erp_id="S1", role="student", display_name="Student One"),
    DirectoryParticipant(erp_id="S2", role="student", display_name="Student Two"),
    DirectoryParticipant(erp_id="S3", role="student", display_name="Student Three"),
)}
COURSES = {"S1": ["CT303", "IT314"], "S2": ["IT314"], "S3": ["SC224"]}
EVENT = {"title": "Open talk", "category": "seminar", "visibility": "university", "start_at": "2030-05-08T14:00:00+05:30",
         "end_at": "2030-05-08T15:00:00+05:30", "location": "LT-1"}


def headers(erp_id):
    return make_auth_headers(erp_id, "faculty" if erp_id == "PROF1" else "student")


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "events.db"))
    booking_store._INITIALIZED_DBS.clear()
    monkeypatch.setattr(directory_service, "resolve_participant", lambda q, **_: PEOPLE[str(q)])
    monkeypatch.setattr(directory_service, "resolve_participants", lambda _who, ids: [PEOPLE[str(i)] for i in ids])
    monkeypatch.setattr(directory_service, "verify_relationship_or_availability_access", lambda who, _prof: (
        (service.field(who, "erp_id") == "S1"), "Not your teacher."))
    monkeypatch.setattr(service, "get_faculty_rows", lambda _initials: [])
    monkeypatch.setattr(service, "get_effective_timetable", lambda who: {"timetable": [
        {"course_code": code} for code in COURSES[service.field(who, "erp_id")]]})
    monkeypatch.setattr(reader, "list_free_busy_normalized",
                        lambda *a, **k: {"status": "ok", "completeness": "complete", "busy": [], "warnings": []})
    app = FastAPI()
    app.include_router(calendar_routes.router)
    with TestClient(app) as opened:
        yield opened
    booking_store._INITIALIZED_DBS.clear()


@pytest.fixture
def event(client):
    created = client.post("/calendar/shared-events", json=EVENT, headers=headers("PROF1"))
    assert created.status_code in (200, 201), created.text
    return created.json()["event_id"]


def row(event_id):
    with token_vault._connect() as conn:
        return dict(conn.execute("SELECT * FROM gcal_shared_events WHERE event_id = ?", (event_id,)).fetchone())


def titles(client):
    answer = client.get("/calendar/shared-events", headers=headers("S1"))
    assert answer.status_code == 200
    return [item["title"] for item in answer.json()["events"]]


@pytest.mark.parametrize("change", [
    {"timezone": "IST"}, {"title": ""}, {"title": None}, {"target_year": 40}, {"max_participants": 0},
    {"end_at": "2030-05-08T13:00:00+05:30"}, {"start_at": "tomorrow"}, {"status": "maybe"},
])
def test_an_edit_that_is_not_valid_changes_nothing(client, event, change):
    before = row(event)
    answer = client.patch(f"/calendar/shared-events/{event}", json={"location": "LT-2", **change}, headers=headers("PROF1"))
    assert answer.status_code == 422
    assert row(event) == before
    assert titles(client) == ["Open talk"]


def test_a_valid_edit_is_kept(client, event):
    answer = client.patch(f"/calendar/shared-events/{event}", headers=headers("PROF1"),
                          json={"title": "Open lecture", "start_at": "2030-05-08T14:30:00+05:30", "max_participants": 40})
    assert answer.status_code == 200
    assert (answer.json()["title"], answer.json()["start_time"], answer.json()["max_participants"]) == ("Open lecture", "14:30", 40)


def spoil(event_id):
    with token_vault._connect(immediate=True) as conn:
        conn.execute("UPDATE gcal_shared_events SET timezone = 'IST' WHERE event_id = ?", (event_id,))


def test_an_event_that_cannot_be_read_leaves_the_others_and_can_be_corrected(client, event):
    client.post("/calendar/shared-events", json={**EVENT, "title": "Second talk"}, headers=headers("PROF1"))
    spoil(event)
    assert titles(client) == ["Second talk"]
    assert client.patch(f"/calendar/shared-events/{event}", json={"timezone": "Asia/Kolkata"},
                        headers=headers("PROF1")).status_code == 200
    assert sorted(titles(client)) == ["Open talk", "Second talk"]


def test_an_event_that_cannot_be_read_can_be_cancelled(client, event):
    spoil(event)
    assert client.delete(f"/calendar/shared-events/{event}", headers=headers("PROF1")).status_code == 200
    assert row(event)["status"] == "CANCELLED"


TODAY = datetime.date.today()
MONDAY = TODAY + datetime.timedelta(days=7 - TODAY.weekday())


def compare(client, who, *others, optional=()):
    return client.post("/calendar/availability/common-slots", headers=headers(who), json={
        "participant_erp_ids": list(others), "optional_erp_ids": list(optional), "duration_minutes": 30,
        "start_at": f"{MONDAY}T10:00:00+05:30", "end_at": f"{MONDAY}T12:00:00+05:30"})


def test_free_times_need_a_tie_to_the_other_person(client):
    assert compare(client, "S1", "PROF1").status_code == 200
    assert compare(client, "S1", "S2").status_code == 200
    assert compare(client, "PROF1", "S3").status_code == 200
    for answer in (compare(client, "S2", "PROF1"), compare(client, "S1", "S3"), compare(client, "S1", "S1", optional=["S3"])):
        assert answer.status_code == 403
        assert "Three" not in answer.text and "One" not in answer.text


def test_a_student_does_not_see_what_kind_of_plan_someone_has(client, monkeypatch):
    def busy(erp_id, *a, **k):
        start = datetime.datetime.combine(MONDAY, datetime.time(4, 30), datetime.timezone.utc)
        spans = [{"start": start.isoformat(), "end": (start + datetime.timedelta(hours=2)).isoformat(), "availability_state": "tentative"}]
        return {"status": "ok", "completeness": "complete", "busy": spans if erp_id == "S2" else [], "warnings": []}
    monkeypatch.setattr(reader, "list_free_busy_normalized", busy)

    def states(who, *others):
        answer = compare(client, who, optional=others).json()
        return {p["state"] for slot in answer["candidates"] for p in slot["participant_availability"] if p["erp_id"] == "S2"}
    assert states("S1", "S2") == {"busy"}
    assert states("PROF1", "S2") == {"tentative"}


def test_the_calendar_tools_follow_the_same_rule(client, monkeypatch):
    from mcp_servers import gcal_server
    monkeypatch.setattr(gcal_server, "_validate_phase4_call", lambda erp_id: (None, {"erp_id": erp_id, "role": "student"}))
    window = (f"{MONDAY}T10:00:00+05:30", f"{MONDAY}T12:00:00+05:30")
    assert gcal_server.find_common_meeting_slots("S1", ["S2"], *window)["status"] == "ok"
    refused = gcal_server.find_common_meeting_slots("S1", ["S3"], *window)
    assert refused["error"] == "directory_error" and "candidates" not in refused
