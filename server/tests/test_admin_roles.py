"""Who may give and take away roles, against a real PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import admin_routes
from db import connection
from helpers import DEFAULT_TEST_JWT_SECRET, make_auth_headers

MIGRATIONS = Path(connection.__file__).parent / "migrations"
PEOPLE = {"STAFF1": "admin_staff", "STAFF2": "admin_staff", "SUPER1": "superadmin", "FAC1": None}


def migrate(*names):
    for name in names:
        connection.execute((MIGRATIONS / f"{name}.sql").read_text(encoding="utf-8"))


def give(erp_id, binding, expires="NULL"):
    connection.execute(f"INSERT INTO role_bindings (erp_id, binding, expires_at) VALUES (%s, %s, {expires})",
                       (erp_id, binding))


def live(erp_id):
    rows = connection.query("SELECT binding FROM role_bindings WHERE erp_id = %s AND NOT revoked ORDER BY binding", (erp_id,))
    return [row["binding"] for row in rows]


@pytest.fixture
def dashboard(postgres_db, monkeypatch):
    monkeypatch.setenv("INTERNAL_JWT_SECRET", DEFAULT_TEST_JWT_SECRET)
    migrate("001_auth_schema", "035_admin_changes", "037_one_live_binding")
    for erp_id, binding in PEOPLE.items():
        connection.execute("INSERT INTO user_identity_map (email, erp_id, role) VALUES (%s, %s, %s)",
                           (f"{erp_id.lower()}@dau.ac.in", erp_id, "admin" if binding else "faculty"))
        if binding:
            give(erp_id, binding)
    app = FastAPI()
    app.include_router(admin_routes.router)
    client = TestClient(app)

    def call(who, method, path, **body):
        headers = make_auth_headers(erp_id=who, role="admin", secret=DEFAULT_TEST_JWT_SECRET)
        return client.request(method, path, headers=headers, json=body or None)
    return call


@pytest.mark.parametrize("binding", ["superadmin", "admin_full"])
def test_only_a_superadmin_gives_that_role(dashboard, binding):
    for target in ("STAFF1", "STAFF2", "FAC1"):
        assert dashboard("STAFF1", "POST", f"/admin/users/{target}/bindings", binding=binding).status_code == 403
    assert live("FAC1") == [] and live("STAFF1") == ["admin_staff"]
    assert dashboard("SUPER1", "POST", "/admin/users/FAC1/bindings", binding=binding).status_code == 200
    assert live("FAC1") == [binding]


def test_only_a_superadmin_takes_that_role_away(dashboard):
    give("FAC1", "superadmin")
    (row,) = connection.query("SELECT id FROM role_bindings WHERE erp_id = 'FAC1'")
    assert dashboard("STAFF1", "DELETE", f"/admin/bindings/{row['id']}").status_code == 403
    assert dashboard("STAFF1", "DELETE", "/admin/users/access", email="fac1@dau.ac.in").status_code == 403
    assert live("FAC1") == ["superadmin"]
    assert dashboard("SUPER1", "DELETE", f"/admin/bindings/{row['id']}").status_code == 200
    assert live("FAC1") == []


@pytest.mark.parametrize("who", ["STAFF1", "SUPER1"])
def test_nobody_changes_their_own_roles(dashboard, who):
    assert dashboard(who, "POST", f"/admin/users/{who}/bindings", binding="registrar").status_code == 403
    (row,) = connection.query("SELECT id FROM role_bindings WHERE erp_id = %s", (who,))
    assert dashboard(who, "DELETE", f"/admin/bindings/{row['id']}").status_code == 403
    assert live(who) == [PEOPLE[who]]


def test_an_office_does_not_close_the_dashboard(dashboard):
    assert dashboard("STAFF1", "POST", "/admin/users/STAFF2/bindings", binding="registrar").status_code == 200
    assert dashboard("STAFF2", "GET", "/admin/users/access").status_code == 200


def test_a_role_given_twice_is_gone_after_one_removal(dashboard):
    for expires_at in (None, "2099-01-01T00:00:00Z"):
        body = {"binding": "dean_academic", **({"expires_at": expires_at} if expires_at else {})}
        assert dashboard("STAFF1", "POST", "/admin/users/FAC1/bindings", **body).status_code == 200
    (row,) = connection.query("SELECT id, expires_at FROM role_bindings WHERE erp_id = 'FAC1' AND NOT revoked")
    assert row["expires_at"].year == 2099
    assert dashboard("STAFF1", "DELETE", f"/admin/bindings/{row['id']}").status_code == 200
    assert live("FAC1") == []


def test_a_role_that_ran_out_can_be_given_again(dashboard):
    give("FAC1", "dean_academic", "now() - interval '1 day'")
    assert dashboard("STAFF1", "POST", "/admin/users/FAC1/bindings", binding="dean_academic").status_code == 200
    give("STAFF2", "class_advisor:ICT:2024")
    connection.execute("UPDATE role_bindings SET expires_at = now() - interval '1 day' WHERE erp_id = 'STAFF2'")
    assert dashboard("STAFF1", "POST", "/admin/users/access", email="staff2@dau.ac.in", erp_id="STAFF2").json()[
        "admin_staff_binding_added"] is True


def test_two_admins_giving_the_same_role_at_once(dashboard):
    def add(who):
        return dashboard(who, "POST", "/admin/users/FAC1/bindings", binding="registrar").status_code
    with ThreadPoolExecutor(2) as pool:
        for _ in range(5):
            assert set(pool.map(add, ["STAFF1", "STAFF2"])) <= {200, 409}
    assert live("FAC1") == ["registrar"]


def test_taking_away_the_dashboard_leaves_a_disabled_account_disabled(dashboard):
    connection.execute("UPDATE user_identity_map SET is_active = FALSE WHERE erp_id = 'STAFF2'")
    assert dashboard("STAFF1", "DELETE", "/admin/users/access", email="staff2@dau.ac.in").status_code == 200
    (row,) = connection.query("SELECT is_active, role FROM user_identity_map WHERE erp_id = 'STAFF2'")
    assert (row["is_active"], row["role"]) == (False, "faculty")


def test_the_migration_keeps_the_longest_of_several_copies(postgres_db):
    migrate("001_auth_schema")
    give("FAC1", "registrar", "now() + interval '1 day'")
    give("FAC1", "registrar")
    give("FAC1", "registrar")
    give("FAC1", "dean_academic", "now() + interval '1 day'")
    give("FAC1", "dean_academic", "now() + interval '9 days'")
    migrate("037_one_live_binding", "037_one_live_binding")
    assert live("FAC1") == ["dean_academic", "registrar"]
    rows = connection.query("SELECT binding, expires_at FROM role_bindings WHERE NOT revoked ORDER BY binding")
    assert rows[1]["expires_at"] is None
    assert connection.query("SELECT expires_at > now() + interval '5 days' AS late FROM role_bindings "
                            "WHERE NOT revoked AND binding = 'dean_academic'")[0]["late"]
