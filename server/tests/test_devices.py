"""Signed-in devices, against a real PostgreSQL."""
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import devices
from api.routes import device_routes, identity_routes
from db import connection
from helpers import DEFAULT_TEST_JWT_SECRET, make_auth_headers

ME, OTHER = "202401001", "202401002"


@pytest.fixture
def client(postgres_db, monkeypatch):
    monkeypatch.setenv("INTERNAL_JWT_SECRET", DEFAULT_TEST_JWT_SECRET)
    monkeypatch.setattr(identity_routes, "INTERNAL_RESOLVE_SECRET", "resolve")
    monkeypatch.setattr(identity_routes, "_resolve_identity", lambda email, refresh=False: {"erp_id": ME})
    migration = Path(connection.__file__).parent / "migrations/034_signed_in_devices.sql"
    connection.execute(migration.read_text(encoding="utf-8"))
    app = FastAPI()
    app.include_router(device_routes.router)
    app.include_router(identity_routes.router)
    return TestClient(app)


def recheck(client, **params):
    """What Next.js asks about once a minute for an open session."""
    return client.get("/internal/resolve-identity", headers={"X-Internal-Secret": "resolve"},
                      params={"email": "202401001@dau.ac.in", "refresh": "true", **params}).status_code


def sign_out(client, who=ME, **body):
    return client.post("/user/devices/sign-out", json=body,
                       headers=make_auth_headers(erp_id=who, role="student", secret=DEFAULT_TEST_JWT_SECRET))


def listed(client, who=ME, current="laptop"):
    answer = client.get("/user/devices", params={"current": current},
                        headers=make_auth_headers(erp_id=who, role="student", secret=DEFAULT_TEST_JWT_SECRET))
    return [(d["id"], d["device"], d["current"]) for d in answer.json()["devices"]]


def test_a_device_is_listed_once_it_is_used_and_can_be_signed_out(client):
    assert recheck(client, session="laptop", device="Chrome on Windows") == 200
    assert recheck(client, session="phone", device="Safari on iPhone") == 200
    assert recheck(client, session="phone") == 200
    assert listed(client) == [("laptop", "Chrome on Windows", True), ("phone", "Safari on iPhone", False)]

    assert sign_out(client, current="laptop", id="phone").json()["devices"][0]["id"] == "laptop"
    assert recheck(client, session="phone") == 404
    assert recheck(client, session="laptop") == 200
    assert listed(client) == [("laptop", "Chrome on Windows", True)]
    assert sign_out(client, current="laptop", id="phone").status_code == 404


def test_nobody_can_see_or_end_somebody_elses_session(client):
    recheck(client, session="laptop")
    assert listed(client, who=OTHER) == []
    assert sign_out(client, who=OTHER, current="x", id="laptop").status_code == 404
    sign_out(client, who=OTHER, current="x")
    assert recheck(client, session="laptop") == 200


def test_everywhere_else_also_ends_cookies_from_before_sessions_had_a_name(client):
    recheck(client, session="laptop")
    recheck(client, session="phone")
    assert recheck(client, session="") == 200
    assert len(sign_out(client, current="laptop").json()["devices"]) == 1
    assert recheck(client, session="phone") == 404
    assert recheck(client, session="") == 404
    assert recheck(client, session="laptop") == 200
    # A site from before this change says nothing about sessions, and must keep working.
    assert recheck(client) == 200


def test_a_database_problem_signs_nobody_out(client, monkeypatch):
    def broken(*_):
        raise RuntimeError("down")
    monkeypatch.setattr(devices.db_conn, "query", broken)
    assert recheck(client, session="laptop") == 200


def test_rows_go_once_their_cookie_has_expired(client):
    recheck(client, session="old")
    connection.execute("UPDATE user_sessions SET last_seen_at = now() - interval '32 days'")
    assert listed(client) == []
    recheck(client, session="laptop")
    assert connection.query("SELECT session_id FROM user_sessions") == [{"session_id": "laptop"}]
