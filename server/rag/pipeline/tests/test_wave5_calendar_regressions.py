from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
import os
import sqlite3
import uuid
from unittest.mock import Mock

from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest
import requests

from api.auth import Identity
from api.routes import calendar_routes
from pipeline.google_calendar import audit_log, client, retry_queue, scheduler, slot_service, sync_job, sync_status, token_vault, writer
from pipeline.timetable import service


@pytest.fixture(params=["sqlite", "postgres"])
def linked_student(request, monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "vault.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2030-01-01")
    if request.param == "postgres":
        dsn = os.environ.get("AURA_TEST_POSTGRES_DSN")
        if not dsn:
            pytest.skip("Requires an initialized disposable Postgres database")
        monkeypatch.setenv("AUTH_DB_URL", dsn)
    else:
        monkeypatch.delenv("AUTH_DB_URL", raising=False)
    erp_id = "calendar-test-" + uuid.uuid4().hex
    token_vault.store_tokens(erp_id, "test-access", "test-refresh", "2030-01-01T00:00:00+00:00", token_vault.SCOPE_EVENTS)
    yield erp_id
    token_vault.unlink_calendar(erp_id)


def _slot(session_type="lecture"):
    return {
        "id": "class-1", "course_code": "IT101", "course_name": "Computing",
        "day_of_week": 1, "start_time": "10:00", "end_time": "11:00", "session_type": session_type,
    }


def _response(status, data=None):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(data or {}).encode()
    return response


def test_only_one_active_job_and_stale_worker_cannot_finish(linked_student):
    with ThreadPoolExecutor(max_workers=4) as pool:
        observed = list(pool.map(sync_status.acquire_job, [linked_student] * 4))
    active = [job for job in observed if job is not None]
    assert len(active) == 1
    old_job = active[0]
    assert sync_status.mark_running(old_job)
    with token_vault._connect() as conn:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=11)
        conn.execute("UPDATE gcal_sync_jobs SET triggered_at = ? WHERE job_id = ?", (cutoff.isoformat(), old_job))
    new_job = sync_status.acquire_job(linked_student, scope="today")
    assert new_job is not None and new_job != old_job
    assert sync_status.get_job(old_job)["errors"] == ["Sync job timed out"]
    assert not sync_status.mark_completed(old_job, created=5)
    token_vault.unlink_calendar(linked_student)
    assert sync_status.get_job(new_job)["status"] == "CANCELLED"
    assert not sync_status.mark_running(new_job)
    assert not sync_status.mark_failed(new_job, ["late failure"])


def test_vault_preferences_audit_and_unlink_round_trip(linked_student):
    assert token_vault.get_tokens(linked_student)["access_token"] == "test-access"
    token_vault.update_preferences(linked_student, calendar_id="classes", exam_calendar_id="exams")
    assert token_vault.get_preferences(linked_student)["exam_calendar_id"] == "exams"
    token_vault.record_synced_event(linked_student, "class-1", "event-1", "hash", calendar_id="classes")
    assert token_vault.get_synced_event_map(linked_student) == {"class-1": ("event-1", "hash")}
    audit_log.log_action(linked_student, "sync", "success", {"counts": [1, 2]})
    retry_queue.enqueue_failed_slots(linked_student, [_slot()])
    retry_queue.enqueue_failed_slots(linked_student, [_slot()])
    with token_vault._connect() as conn:
        queued = conn.execute("SELECT count(*) AS total FROM gcal_retry_queue WHERE erp_id = ?", (linked_student,)).fetchone()
        assert queued["total"] == 1
    token_vault.unlink_calendar(linked_student)
    assert token_vault.get_synced_event_map(linked_student) == {}
    assert not token_vault.is_linked(linked_student)
    assert audit_log.get_history(linked_student)[0]["detail"] == {"counts": [1, 2]}
    with token_vault._connect() as conn:
        assert conn.execute("SELECT 1 FROM gcal_retry_queue WHERE erp_id = ?", (linked_student,)).fetchone() is None


def test_old_sqlite_retry_rows_are_deduplicated(monkeypatch, tmp_path):
    path = tmp_path / "legacy.db"
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(path))
    conn = sqlite3.connect(path)
    with conn:
        conn.execute("""CREATE TABLE gcal_retry_queue (
            id INTEGER PRIMARY KEY, erp_id TEXT, slot_key TEXT, payload TEXT, attempt INTEGER, next_retry TEXT, last_error TEXT
        )""")
        conn.executemany(
            "INSERT INTO gcal_retry_queue VALUES (?, 'S1', 'slot', '{}', ?, CURRENT_TIMESTAMP, NULL)",
            [(1, 0), (2, 1)],
        )
    conn.close()
    with token_vault._connect() as current:
        assert [row["id"] for row in current.execute("SELECT id FROM gcal_retry_queue")] == [2]
        with pytest.raises(sqlite3.IntegrityError):
            current.execute("INSERT INTO gcal_retry_queue VALUES (3, 'S1', 'slot', '{}', 0, CURRENT_TIMESTAMP, NULL)")


def _make_due(erp_id):
    with token_vault._connect() as conn:
        conn.execute("UPDATE gcal_retry_queue SET next_retry = ? WHERE erp_id = ?", ("2000-01-01T00:00:00+00:00", erp_id))


def test_retry_recreates_missing_event_and_keeps_holidays(linked_student, monkeypatch):
    token_vault.record_synced_event(linked_student, "class-1", "old", "hash")
    holiday = date(2028, 12, 26)
    retry_queue.enqueue_failed_slots(linked_student, [_slot()], holidays=[holiday])
    _make_due(linked_student)
    build = Mock(return_value={"recurrence": ["example"]})
    patch = Mock(return_value=_response(404))
    post = Mock(return_value=_response(200, {"id": "replacement"}))
    monkeypatch.setattr(retry_queue, "_event_body", build)
    monkeypatch.setattr(retry_queue.requests, "patch", patch)
    monkeypatch.setattr(retry_queue.requests, "post", post)
    retry_queue._process_due_retries()
    patch.assert_called_once()
    post.assert_called_once()
    assert build.call_args.kwargs["holidays"] == [holiday]
    assert token_vault.get_synced_event_map(linked_student)["class-1"][0] == "replacement"


def test_retry_drops_a_disconnected_calendar(linked_student, monkeypatch):
    retry_queue.enqueue_failed_slots(linked_student, [_slot()])
    _make_due(linked_student)
    monkeypatch.setattr(retry_queue, "get_valid_access_token", Mock(side_effect=token_vault.CalendarNotLinked))
    retry_queue._process_due_retries()
    with token_vault._connect() as conn:
        for table in ("gcal_retry_queue", "gcal_dlq"):
            assert conn.execute(f"SELECT 1 FROM {table} WHERE erp_id = ?", (linked_student,)).fetchone() is None


def test_writer_moves_unchanged_events_when_exam_calendar_changes(linked_student, monkeypatch):
    slot = _slot("exam")
    token_vault.record_synced_event(linked_student, "class-1", "old-exam", writer.slot_hash(slot), calendar_id="previous")
    token_vault.update_preferences(linked_student, exam_calendar_id="replacement")
    delete = Mock(return_value=_response(204))
    batch = Mock(return_value={"create_class-1": {"status": 201, "body": {"id": "new-exam"}}})
    monkeypatch.setattr(writer.requests, "delete", delete)
    monkeypatch.setattr(writer, "_batch_upsert", batch)
    result = writer.sync_timetable(linked_student, [slot])
    assert (result["created"], result["removed"], result["errors"]) == (1, 1, [])
    assert delete.call_args.args[0].endswith("/calendars/previous/events/old-exam")
    assert batch.call_args.args[0][0]["url"].endswith("/calendars/replacement/events")
    assert token_vault.get_synced_event_calendars(linked_student) == {"class-1": "replacement"}


def test_unsync_with_no_events_never_requests_a_token(monkeypatch):
    monkeypatch.setattr(writer, "get_synced_event_map", Mock(return_value={}))
    monkeypatch.setattr(writer, "get_valid_access_token", Mock(side_effect=AssertionError))
    assert writer.unsync_all("S1") == 0


@pytest.mark.parametrize("status", [404, 410])
def test_unsync_forgets_events_that_google_already_removed(status, monkeypatch):
    monkeypatch.setattr(writer, "get_synced_event_map", Mock(return_value={"slot": ("event", "hash")}))
    monkeypatch.setattr(writer, "get_synced_event_calendars", Mock(return_value={"slot": "old-exam-calendar"}))
    monkeypatch.setattr(writer, "get_preferences", Mock(return_value={"calendar_id": "primary"}))
    monkeypatch.setattr(writer, "get_valid_access_token", Mock(return_value="test-access"))
    delete = Mock(return_value=_response(status))
    forget = Mock()
    monkeypatch.setattr(writer.requests, "delete", delete)
    monkeypatch.setattr(writer, "forget_synced_event", forget)
    assert writer.unsync_all("S1") == 1
    forget.assert_called_once_with("S1", "slot")
    assert delete.call_args.args[0].endswith("/calendars/old-exam-calendar/events/event")


def test_batch_response_accepts_quoted_boundary_before_charset(monkeypatch):
    response = _response(200)
    response.headers["Content-Type"] = 'multipart/mixed; boundary="reply"; charset=utf-8'
    response._content = (
        b"--reply\r\nContent-Type: application/http\r\nContent-ID: <response-create_1>\r\n\r\n"
        b"HTTP/1.1 201 Created\r\nContent-Type: application/json\r\n\r\n{\"id\": \"event\"}\r\n--reply--\r\n"
    )
    monkeypatch.setattr(writer.requests, "post", Mock(return_value=response))
    operations = [{"method": "POST", "url": "/calendar/v3/calendars/primary/events", "body": {}, "content_id": "create_1"}]
    assert writer._batch_upsert(operations, "test-access") == {"create_1": {"status": 201, "body": {"id": "event"}}}


def test_faculty_slots_clamp_overnight_events_and_treat_all_day_end_as_exclusive(monkeypatch):
    monkeypatch.setattr(slot_service, "is_linked", Mock(return_value=True))
    monkeypatch.setattr(slot_service, "get_events_on_date", Mock(return_value=[
        {"start": "2026-12-08T19:00:00Z", "end": "2026-12-09T04:00:00Z", "is_busy": True},
        {"start": "2026-12-09T17:00:00+05:30", "end": "2026-12-11T08:00:00+05:30", "is_busy": True},
        {"start": "2026-12-08", "end": "2026-12-09", "is_busy": True},
        {"start": "2026-99-09", "end": "2026-12-11", "is_busy": True},
    ]))
    result = slot_service.get_available_slots("FAC", date(2026, 12, 9))
    assert result["busy_count"] == 2
    assert result["available_slots"][0]["start"] == "09:30"
    assert result["available_slots"][-1]["end"] == "17:00"


def test_refresh_preserves_scope_and_cannot_restore_an_unlinked_calendar(linked_student, monkeypatch):
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_ID", "test-id")
    monkeypatch.setenv("GOOGLE_CALENDAR_CLIENT_SECRET", "test-secret")
    token_vault.store_tokens(linked_student, "expired", "test-refresh", "2000-01-01T00:00:00", token_vault.SCOPE_EVENTS)
    monkeypatch.setattr(client.requests, "post", Mock(return_value=_response(200, {"access_token": "fresh"})))
    assert client.get_valid_access_token(linked_student) == "fresh"
    assert token_vault.has_write_scope(linked_student)
    token_vault.unlink_calendar(linked_student)
    with pytest.raises(token_vault.CalendarNotLinked):
        client._refresh_access_token(linked_student, "test-refresh", token_vault.SCOPE_EVENTS)


def test_scheduler_only_enqueues_students_and_preserves_lab_group(linked_student, monkeypatch):
    import db.connection as db_conn

    monkeypatch.setattr(scheduler, "_schedule_next", Mock())
    timetable = Mock(return_value={"timetable": [_slot()]})
    enqueue = Mock()
    monkeypatch.setattr(service, "get_effective_timetable", timetable)
    monkeypatch.setattr(sync_job, "enqueue_sync", enqueue)
    facilities = "calendar-faculty-" + uuid.uuid4().hex
    token_vault.store_tokens(facilities, "test", "test", "2030-01-01T00:00:00+00:00", token_vault.SCOPE_EVENTS)

    def lookup(sql, params):
        assert "role = 'student'" in sql
        if params[0] == linked_student:
            return [{"current_year": 3, "current_sem": 6, "current_sec": "B", "current_lab_group": "G2", "dept": "ICT"}]
        return []

    monkeypatch.setattr(db_conn, "query", lookup)
    try:
        scheduler._run_nightly_sync()
        enqueue.assert_called_once_with(linked_student, [_slot()], scope="full")
        assert timetable.call_args.args[0].current_lab_group == "G2"
    finally:
        token_vault.unlink_calendar(facilities)


def test_sync_status_route_protects_other_students_jobs(linked_student):
    job_id = sync_status.acquire_job(linked_student)
    student = Identity(linked_student, "student")
    assert calendar_routes.get_sync_status(student, job_id)["status"] == "PENDING"
    with pytest.raises(HTTPException) as error:
        calendar_routes.get_sync_status(Identity("different-student", "student"), job_id)
    assert error.value.status_code == 403


def test_disabled_calendar_routes_skip_the_vault(monkeypatch):
    monkeypatch.setattr(calendar_routes, "calendar_sync_enabled", Mock(return_value=False))
    monkeypatch.setattr(calendar_routes, "is_linked", Mock(side_effect=AssertionError))
    app = FastAPI()
    app.include_router(calendar_routes.router)
    app.dependency_overrides[calendar_routes.require_identity] = lambda: Identity("S1", "student")
    with TestClient(app) as test:
        for suffix in ("meetings", "slots/FAC"):
            assert test.get(f"/calendar/{suffix}", params={"date": "2026-12-09"}).status_code == 503


def test_disconnect_unlinks_when_google_token_is_already_invalid(monkeypatch):
    cleanup = Mock(side_effect=requests.HTTPError("invalid_grant", response=_response(400)))
    revoke = Mock(side_effect=requests.HTTPError("invalid_grant", response=_response(400)))
    unlink = Mock()
    monkeypatch.setattr(calendar_routes, "unsync_all", cleanup)
    monkeypatch.setattr(calendar_routes, "revoke_oauth_token", revoke)
    monkeypatch.setattr(calendar_routes, "unlink_calendar", unlink)
    monkeypatch.setattr(calendar_routes, "log_action", Mock())
    assert calendar_routes.disconnect_calendar(Identity("S1", "student")) == {"status": "disconnected"}
    unlink.assert_called_once_with("S1")
