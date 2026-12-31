"""The classes AURA writes into Google Calendar: only when asked, one event for each, and gone when removed."""
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from cryptography.fernet import Fernet

from db import connection
from pipeline.google_calendar import retry, retry_queue, scheduler, sync_job, sync_status, timetable_sync, token_vault, writer
from pipeline.timetable import service

MIGRATIONS = Path(connection.__file__).parent / "migrations"
ME = {"erp_id": "S1", "role": "student"}


def slot(number, room="LT-1"):
    return {"id": f"class-{number}", "course_code": f"IT10{number}", "course_name": "Computing", "day_of_week": number,
            "start_time": "10:00", "end_time": "11:00", "session_type": "lecture", "room": room}


class Google:
    """Google Calendar with one calendar. It keeps the ids of removed events, as the real one does."""

    def __init__(self):
        self.events, self.lose_answers, self.delay, self.refuse_delete, self.lock = {}, 0, 0, False, threading.Lock()
        self.before_write = lambda: None

    @property
    def live(self):
        return {key: event for key, event in self.events.items() if event["status"] != "cancelled"}

    def write(self, method, event_id, body):
        with self.lock:
            if method == "POST":
                event_id = body.get("id") or f"g{len(self.events)}"
                if event_id in self.events:
                    return 409, {}
                self.events[event_id] = {**body, "id": event_id, "status": "confirmed", "etag": "1"}
            elif event_id not in self.events or (event_id not in self.live and body.get("status") != "confirmed"):
                return 404, {}
            else:
                self.events[event_id] |= body
            return 200, self.events[event_id]

    def answer(self, status, body=None, **more):
        response = requests.Response()
        response.status_code = status
        response._content = body.encode() if isinstance(body, str) else json.dumps(body or {}).encode()
        response.headers.update(more)
        return response

    def post(self, url, json=None, data=None, **_):
        self.before_write()
        if data is None:
            return self.answer(*self.write("POST", None, json))
        time.sleep(self.delay)
        parts = []
        for part in data.decode().split("--batch_aura_")[1:-1]:
            head, call = part.split("\r\n\r\n", 1)
            line, _, body = call.partition("\r\n\r\n")
            method, url = line.split()[:2]
            status, event = self.write(method, url.rsplit("/", 1)[1], loads(body))
            name = head.split("Content-ID: ")[1].split("\r\n")[0]
            parts.append(f"Content-ID: <response-{name}>\r\n\r\nHTTP/1.1 {status} X\r\n\r\n{dumps(event)}\r\n")
        if self.lose_answers:
            self.lose_answers -= 1
            raise requests.ConnectionError("the answer was lost")
        return self.answer(200, "--reply\r\n" + "--reply\r\n".join(parts) + "--reply--",
                           **{"Content-Type": "multipart/mixed; boundary=reply"})

    def patch(self, url, json=None, **_):
        return self.answer(*self.write("PATCH", url.rsplit("/", 1)[1], json))

    def delete(self, url, **_):
        if self.refuse_delete:
            return self.answer(400)
        event = self.events.get(url.rsplit("/", 1)[1])
        if event is None or event["status"] == "cancelled":
            return self.answer(410)
        event["status"] = "cancelled"
        return self.answer(204)

    def get(self, url, params=None, **_):
        name, value = params["privateExtendedProperty"].split("=")
        return self.answer(200, {"items": [
            event for event in self.live.values() if event["extendedProperties"]["private"].get(name) == value]})


loads, dumps = json.loads, json.dumps


@pytest.fixture(params=["sqlite", "postgres"])
def google(request, tmp_path, monkeypatch):
    if request.param == "postgres":
        request.getfixturevalue("postgres_db")
        for name in ("020_google_calendar_tables", "021_gcal_synced_events_etag", "022_gcal_sync_jobs_heartbeat",
                     "039_timetable_sync_choice"):
            connection.execute((MIGRATIONS / f"{name}.sql").read_text(encoding="utf-8"))
        monkeypatch.setattr(token_vault, "_pg_column_cache", {})
    else:
        monkeypatch.delenv("AUTH_DB_URL", raising=False)
        monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "vault.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("GOOGLE_CALENDAR_SEMESTER_END", "2040-05-01")
    fake = Google()
    for method in ("post", "patch", "delete", "get"):
        monkeypatch.setattr(requests, method, getattr(fake, method))
    monkeypatch.setattr(retry, "time", SimpleNamespace(sleep=lambda _: None, monotonic=time.monotonic, time=time.time))
    monkeypatch.setattr(writer, "with_course_names", lambda timetable: timetable)
    fake.slots = [slot(number) for number in range(5)]
    monkeypatch.setattr(service, "get_effective_timetable", lambda *_: {"timetable": list(fake.slots)})
    token_vault.store_tokens("S1", "access", "refresh", "2040-01-01T00:00:00+00:00", token_vault.SCOPE_EVENTS)
    return fake


@pytest.fixture
def night(monkeypatch):
    """Runs the nightly sync in this thread."""
    cohort = {"role": "student", "current_year": 3, "current_sem": 5, "current_sec": "A", "dept": "ICT"}
    monkeypatch.setattr(service, "StudentBatch", lambda ids: SimpleNamespace(profile=lambda erp_id: cohort))
    monkeypatch.setattr(scheduler, "_schedule_next", lambda: None)
    monkeypatch.setattr(scheduler, "_claim_nightly_sync_run", lambda _: True)
    monkeypatch.setattr(sync_job, "_submit_nightly", lambda erp_id, job_id, *args: sync_job._run_sync_job(job_id, erp_id, *args))
    return scheduler._run_nightly_sync


def press_sync(**how):
    return timetable_sync.apply(ME, async_mode=False, **how)


def test_nothing_is_written_for_someone_who_never_pressed_sync(google, night):
    night()
    assert timetable_sync.resync_if_linked(ME)["status"] == "not_synced"
    assert google.events == {}


def test_stale_automatic_job_cannot_restore_removed_classes(google, monkeypatch):
    press_sync()
    timetable_sync.unsync(ME)
    assert timetable_sync._sync_now(ME, follow=True)["status"] == "not_synced"
    monkeypatch.setattr(sync_job, "_submit_nightly", lambda *_: pytest.fail("queued after unsync"))
    sync_job.enqueue_sync(ME["erp_id"], google.slots, nightly=True)
    assert not google.live


def test_removed_classes_stay_away_until_sync_is_pressed_again(google, night):
    assert press_sync()["created"] == 5
    night()
    assert len(google.live) == 5
    assert timetable_sync.unsync(ME)["removed"] == 5
    night()
    timetable_sync.resync_if_linked(ME)
    assert google.live == {}
    assert press_sync()["created"] == 5
    assert len(google.live) == len(google.events) == 5


def test_changes_are_followed_after_sync(google, night):
    press_sync()
    google.slots[0]["room"] = "LT-9"
    assert timetable_sync.resync_if_linked(ME)["updated"] == 1
    google.slots.pop()
    night()
    assert sorted(event["location"] for event in google.live.values()) == ["LT-1", "LT-1", "LT-1", "LT-9"]


def test_kept_events_are_taken_back_without_a_copy(google, night):
    press_sync()
    timetable_sync.unsync(ME, keep_events=True)
    night()
    assert len(google.live) == 5
    google.slots[0]["room"] = "LT-9"
    result = press_sync()
    assert (result["created"], result["updated"], len(google.live)) == (0, 5, 5)


def test_only_some_classes_stay_only_some(google, night):
    press_sync(scope="subject", subject_code="IT101")
    google.slots[1]["room"] = "LT-9"
    night()
    assert [event["location"] for event in google.live.values()] == ["LT-9"]
    press_sync()
    press_sync(scope="subject", subject_code="IT101")
    google.slots.append(slot(5))
    night()
    assert len(google.live) == 6


def test_a_lost_answer_does_not_make_copies(google):
    google.lose_answers = 1
    result = press_sync()
    assert (result["created"], result["errors"], len(google.live)) == (5, [], 5)
    assert timetable_sync.unsync(ME)["removed"] == 5 and google.live == {}


def test_copies_from_before_are_cleared(google):
    press_sync()
    for number, event in enumerate(list(google.live.values())):
        google.events[f"old{number}"] = {**event, "id": f"old{number}"}
    # A class of an earlier semester stays where it is.
    google.events["past"] = {**google.events["old0"], "id": "past", "recurrence": ["RRULE:FREQ=WEEKLY;UNTIL=20200501T000000Z"]}
    assert timetable_sync.unsync(ME)["removed"] == 10
    assert list(google.live) == ["past"]


def test_two_changes_at_once_make_one_event_for_each_class(google):
    token_vault.request_timetable_sync("S1", full=True)
    google.delay, results = 0.3, []
    threads = [threading.Thread(target=lambda: results.append(timetable_sync.resync_if_linked(ME))) for _ in range(2)]
    threads[0].start()
    time.sleep(0.1)
    google.slots[0] = slot(0, room="LT-9")
    threads[1].start()
    for thread in threads:
        thread.join()
    assert sorted(result["created"] for result in results) == [0, 5]
    assert len(google.live) == 5
    # The later one wrote the last change.
    assert "LT-9" in [event["location"] for event in google.live.values()]


def test_a_sync_that_stays_busy_is_not_joined_by_another(google, monkeypatch):
    sync_status.acquire_job("S1")
    monkeypatch.setattr(sync_job, "reserve_sync", lambda *a, real=sync_job.reserve_sync, **k: real(*a, **k, wait=0))
    assert press_sync()["status"] == "already_running"
    assert timetable_sync.unsync(ME)["status"] == "already_running"
    assert google.events == {}


def test_what_waits_to_be_written_is_dropped_on_removal(google, monkeypatch):
    press_sync()
    retry_queue.enqueue_failed_slots("S1", [slot(6)])
    timetable_sync.unsync(ME)
    monkeypatch.setattr(retry_queue, "_next_retry_time", lambda *a, **k: "2020-01-01T00:00:00+00:00")
    retry_queue._process_due_retries()
    assert google.live == {}


def test_a_class_written_during_the_removal_is_removed_too(google, monkeypatch):
    press_sync()
    monkeypatch.setattr(retry_queue, "_next_retry_time", lambda *a, **k: "2020-01-01T00:00:00+00:00")
    retry_queue.enqueue_failed_slots("S1", [slot(6)])

    def remove():
        google.before_write = lambda: None
        removed.append(timetable_sync.unsync(ME)["removed"])
    removed = []
    google.before_write = remove
    retry_queue._process_due_retries()
    assert removed == [5]
    assert google.live == {}


def test_what_could_not_be_removed_is_tried_again(google, monkeypatch):
    press_sync()
    monkeypatch.setattr(retry_queue, "_next_retry_time", lambda *a, **k: "2020-01-01T00:00:00+00:00")
    google.refuse_delete = True
    assert timetable_sync.unsync(ME)["removed"] == 0
    google.refuse_delete = False
    retry_queue._process_due_retries()
    assert google.live == {} and token_vault.get_synced_event_map("S1") == {}


def test_whoever_had_classes_before_keeps_them_up_to_date(tmp_path, monkeypatch):
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(tmp_path / "vault.db"))
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_KEY", Fernet.generate_key().decode())
    for erp_id in ("S1", "S2"):
        token_vault.store_tokens(erp_id, "access", "refresh", "2040-01-01T00:00:00+00:00", token_vault.SCOPE_EVENTS)
    token_vault.record_synced_event("S1", "class-1", "g1", "hash")
    with token_vault._connect() as conn:
        conn.execute("ALTER TABLE gcal_tokens DROP COLUMN timetable_sync")
    monkeypatch.setattr(token_vault, "_initialized_sqlite_files", set())
    assert (token_vault.get_timetable_sync("S1"), token_vault.get_timetable_sync("S2")) == ("full", None)
