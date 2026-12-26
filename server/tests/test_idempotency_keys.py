"""A repeated create request is answered once, against a real PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading

import pytest
from fastapi import Body, FastAPI, Form, HTTPException
from fastapi.testclient import TestClient

from api.middleware import idempotency
from api.middleware.public_api import create_public_api
from db import connection
from helpers import DEFAULT_TEST_JWT_SECRET, make_auth_headers

KEY = "key-12345678"


@pytest.fixture
def created():
    return []


@pytest.fixture
def client(postgres_db, monkeypatch, created):
    monkeypatch.setenv("INTERNAL_JWT_SECRET", DEFAULT_TEST_JWT_SECRET)
    migration = Path(idempotency.__file__).resolve().parents[2] / "db/migrations/028_idempotency_keys.sql"
    connection.execute(migration.read_text(encoding="utf-8"))
    app: FastAPI = create_public_api()

    @app.post("/calendar/goals", status_code=201)
    def goal(body: dict = Body(...)):
        if body.get("title") == "invalid":
            raise HTTPException(422, "bad title")
        if body.get("title") == "crash":
            created.append("attempt")
            raise RuntimeError("test failure")
        created.append(body)
        return {"goal_id": len(created), "title": body["title"]}

    @app.post("/bug-report")
    async def report(query_text: str = Form(...)):
        created.append(query_text)
        return {"id": len(created)}

    @app.post("/chat")
    def chat():
        created.append("chat")
        return {}

    return TestClient(app, raise_server_exceptions=False)


def headers(erp_id="202401001", key=KEY, role="student"):
    values = make_auth_headers(erp_id=erp_id, role=role, secret=DEFAULT_TEST_JWT_SECRET)
    return {**values, "Idempotency-Key": key} if key else values


def test_repeat_gets_the_first_answer(client, created):
    first = client.post("/calendar/goals", json={"title": "Finish lab"}, headers=headers())
    again = client.post("/calendar/goals", json={"title": "Finish lab"}, headers=headers())
    assert first.status_code == again.status_code == 201
    assert first.json() == again.json()
    assert again.headers["Idempotent-Replayed"] == "true"
    assert len(created) == 1


def test_requests_without_a_key_and_other_routes_are_untouched(client, created):
    for _ in range(2):
        client.post("/calendar/goals", json={"title": "Finish lab"}, headers=headers(key=None))
        client.post("/chat", headers=headers())
    assert len(created) == 4


def test_another_person_with_the_same_key_is_separate(client, created):
    client.post("/calendar/goals", json={"title": "Mine"}, headers=headers("202401001"))
    other = client.post("/calendar/goals", json={"title": "Theirs"}, headers=headers("202401002"))
    assert other.json()["title"] == "Theirs"
    assert len(created) == 2


def test_the_same_key_with_a_different_request_is_refused(client, created):
    client.post("/calendar/goals", json={"title": "One"}, headers=headers())
    assert client.post("/calendar/goals", json={"title": "Two"}, headers=headers()).status_code == 422
    assert client.post("/calendar/goals", json={"title": "One"}, headers=headers(key="no")).status_code == 400
    assert len(created) == 1


@pytest.mark.parametrize("title,status", [("invalid", 422), ("crash", 500)])
def test_a_failed_request_can_be_tried_again(client, title, status):
    for _ in range(2):
        response = client.post("/calendar/goals", json={"title": title}, headers=headers())
        assert response.status_code == status
        assert "Idempotent-Replayed" not in response.headers


def test_multipart_retry_is_recognised_despite_its_new_boundary(client, created):
    answers = [client.post("/bug-report", files={"query_text": (None, "It broke")}, headers=headers()).json()
               for _ in range(2)]
    assert answers[0] == answers[1]
    assert created == ["It broke"]


def test_two_requests_at_once_create_one_record(client, created, monkeypatch):
    claimed, release = threading.Event(), threading.Event()
    finish = idempotency._finish

    def slow_finish(*args):
        claimed.set()
        assert release.wait(10)
        finish(*args)

    monkeypatch.setattr(idempotency, "_finish", slow_finish)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(client.post, "/calendar/goals", json={"title": "Once"}, headers=headers())
        assert claimed.wait(10)
        second = client.post("/calendar/goals", json={"title": "Once"}, headers=headers())
        release.set()
        assert first.result().status_code == 201
    assert second.status_code == 409
    assert second.headers["Retry-After"] == "2"
    assert len(created) == 1


def test_a_key_left_by_a_dead_process_is_released_and_old_keys_are_removed(client, created):
    client.post("/calendar/goals", json={"title": "Lab"}, headers=headers())
    connection.execute("UPDATE idempotency_keys SET status_code = NULL, response = NULL")
    assert client.post("/calendar/goals", json={"title": "Lab"}, headers=headers()).status_code == 409
    connection.execute("UPDATE idempotency_keys SET created_at = now() - interval '3 minutes'")
    assert client.post("/calendar/goals", json={"title": "Lab"}, headers=headers()).status_code == 201
    connection.execute("UPDATE idempotency_keys SET created_at = now() - interval '2 days'")
    assert "Idempotent-Replayed" not in client.post(
        "/calendar/goals", json={"title": "Lab"}, headers=headers()).headers
    assert len(created) == 3


def test_requests_still_work_when_the_key_table_is_missing(client, created):
    connection.execute("DROP TABLE idempotency_keys")
    assert client.post("/calendar/goals", json={"title": "Lab"}, headers=headers()).status_code == 201


def test_unsigned_and_oversized_requests(client, created):
    assert client.post("/calendar/goals", json={"title": "x"}, headers={"Idempotency-Key": KEY}).status_code == 201
    assert connection.query("SELECT count(*) AS n FROM idempotency_keys")[0]["n"] == 0
    assert client.post("/calendar/goals", json={"title": "x" * 300_000}, headers=headers()).status_code == 413
