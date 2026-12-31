"""The record of admin changes, against a real PostgreSQL."""
from pathlib import Path

import psycopg2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import admin_log
from api.auth import Identity
from api.routes import admin_log_routes, admin_routes, feature_routes
from db import connection
from helpers import DEFAULT_TEST_JWT_SECRET, make_auth_headers
from pipeline import feature_switches

MIGRATIONS = Path(connection.__file__).parent / "migrations"


@pytest.fixture
def client(postgres_db, monkeypatch):
    monkeypatch.setenv("INTERNAL_JWT_SECRET", DEFAULT_TEST_JWT_SECRET)
    feature_switches.reset_for_tests()
    for name in ("001_auth_schema", "030_user_two_factor", "033_feature_switches", "035_admin_changes"):
        connection.execute((MIGRATIONS / f"{name}.sql").read_text(encoding="utf-8"))
    connection.execute("INSERT INTO user_identity_map (email, erp_id, role) VALUES ('x@dau.ac.in', 'FAC1', 'faculty')")
    app = FastAPI()
    for router in (admin_routes.router, feature_routes.router, admin_log_routes.router):
        app.include_router(router)
    app.dependency_overrides[admin_routes._require_admin] = lambda: Identity(erp_id="ADM1", role="admin")
    yield TestClient(app)
    feature_switches.reset_for_tests()


def tamper(statement):
    """What someone with the owner's database password could do: the triggers don't stop them."""
    connection.execute("ALTER TABLE admin_changes DISABLE TRIGGER USER; " + statement)


def test_changes_are_recorded_in_order_and_check_out(client):
    client.post("/admin/users/FAC1/bindings", json={"binding": "registrar"})
    (binding,) = client.get("/admin/users/FAC1/bindings").json()["bindings"]
    client.delete(f"/admin/bindings/{binding['id']}")
    client.post("/admin/users/access", json={"email": "202401001@dau.ac.in"})
    client.put("/admin/features/voice", json={"on": False})

    answer = client.get("/admin/changes").json()
    assert [(c["id"], c["actor"], c["action"], c["target"], c["detail"]) for c in answer["changes"]] == [
        (4, "ADM1", "switched off", "Voice input", ""),
        (3, "ADM1", "gave dashboard access", "202401001@dau.ac.in", "role student"),
        (2, "ADM1", "took away role", "FAC1", "registrar"),
        (1, "ADM1", "gave role", "FAC1", "registrar"),
    ]
    assert answer["check"] == {"intact": True, "broken_at": None, "total": 4, "unchecked": 0}
    assert [c["id"] for c in client.get("/admin/changes?before=3&limit=1").json()["changes"]] == [2]


@pytest.mark.parametrize("statement", [
    "UPDATE admin_changes SET actor = 'x'", "DELETE FROM admin_changes", "TRUNCATE admin_changes"])
def test_the_table_refuses_edits(client, statement):
    admin_log.record("ADM1", "gave role", "FAC1")
    with pytest.raises(psycopg2.errors.RaiseException):
        connection.execute(statement)


@pytest.mark.parametrize("statement, broken_at", [
    ("UPDATE admin_changes SET key_name = 'other', actor = 'ADM2' WHERE id = 2", 2),
    ("UPDATE admin_changes SET actor = 'ADM2' WHERE id = 2", 2),
    ("UPDATE admin_changes SET at = at - interval '1 day' WHERE id = 3", 3),
    ("DELETE FROM admin_changes WHERE id = 2", 2),
    ("DELETE FROM admin_changes WHERE id = 1", 1),
    ("DELETE FROM admin_changes WHERE id = 2; UPDATE admin_changes SET id = id - 1 WHERE id > 2", 2),
])
def test_edits_past_the_triggers_are_found(client, statement, broken_at):
    for target in ("A", "B", "C", "D"):
        admin_log.record("ADM1", "gave role", target)
    tamper(statement)
    assert (admin_log.check()["intact"], admin_log.check()["broken_at"]) == (False, broken_at)


def test_a_new_server_secret_is_not_taken_for_tampering(client, monkeypatch):
    admin_log.record("ADM1", "gave role", "A")
    monkeypatch.setenv("AURA_ADMIN_LOG_PREVIOUS_SECRET", DEFAULT_TEST_JWT_SECRET)
    monkeypatch.setenv("INTERNAL_JWT_SECRET", "another-secret-that-is-long-enough-to-use")
    admin_log.record("ADM1", "gave role", "B")
    assert admin_log.check() == {"intact": True, "broken_at": None, "total": 2, "unchecked": 0}


def test_a_failed_record_does_not_fail_the_change(client, monkeypatch, caplog):
    monkeypatch.delenv("INTERNAL_JWT_SECRET")
    assert client.put("/admin/features/voice", json={"on": False}).status_code == 200
    assert "NOT RECORDED: ADM1 switched off Voice input" in caplog.text


def test_admins_can_be_asked_for_two_factor_login(client, monkeypatch):
    app = FastAPI()
    app.include_router(admin_log_routes.router)
    asking = TestClient(app)
    connection.execute("INSERT INTO user_identity_map (email, erp_id, role) VALUES ('a@dau.ac.in', 'ADM1', 'admin')")
    connection.execute("INSERT INTO role_bindings (erp_id, binding) VALUES ('ADM1', 'admin_staff')")
    headers = make_auth_headers(erp_id="ADM1", role="admin", secret=DEFAULT_TEST_JWT_SECRET)
    assert asking.get("/admin/changes", headers=headers).status_code == 200
    monkeypatch.setenv("AURA_ADMIN_TWO_FACTOR", "true")
    refused = asking.get("/admin/changes", headers=headers)
    assert refused.status_code == 403 and "Settings > Security" in refused.json()["detail"]
    connection.execute("INSERT INTO user_two_factor (erp_id, vault_cipher, enabled_at) VALUES ('ADM1', '', now())")
    assert asking.get("/admin/changes", headers=headers).status_code == 200
