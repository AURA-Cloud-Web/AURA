from __future__ import annotations

import json
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import admin_routes
from helpers import DEFAULT_TEST_JWT_SECRET, make_auth_headers

app = FastAPI()
app.include_router(admin_routes.router)
client = TestClient(app, raise_server_exceptions=False)


def auth_headers(erp_id: str = "ADMIN001") -> dict[str, str]:
    return make_auth_headers(erp_id=erp_id, role="admin", secret=DEFAULT_TEST_JWT_SECRET)


@pytest.fixture(autouse=True)
def mock_db(monkeypatch):
    monkeypatch.setenv("INTERNAL_JWT_SECRET", DEFAULT_TEST_JWT_SECRET)
    store = {
        "users": {},
        "bindings": [],
    }

    def query(sql, params=()):
        sql_norm = " ".join(sql.split())
        if "FROM user_identity_map uim" in sql_norm and "role = 'admin'" in sql_norm:
            admins = [
                u for u in store["users"].values()
                if u["is_active"] and (u["role"] == "admin" or any(
                    b["erp_id"] == u["erp_id"] and b["binding"] in params[1] and not b["revoked"]
                    for b in store["bindings"]
                ))
            ]
            return [
                {
                    "email": u["email"],
                    "erp_id": u["erp_id"],
                    "role": u["role"],
                    "dept": u.get("dept"),
                    "created_at": u.get("created_at"),
                    "has_admin_staff_binding": any(
                        b["erp_id"] == u["erp_id"]
                        and b["binding"] == "admin_staff"
                        and not b["revoked"]
                        for b in store["bindings"]
                    ),
                }
                for u in admins
            ]

        if "FROM user_identity_map WHERE email = %s OR erp_id = %s" in sql_norm:
            email, erp_id = params
            for u in store["users"].values():
                if u["email"] == email or u["erp_id"] == erp_id:
                    return [{"erp_id": u["erp_id"], "email": u["email"]}]
            return []

        if "FROM user_identity_map WHERE email = %s" in sql_norm and "OR erp_id" not in sql_norm:
            email = params[0]
            u = store["users"].get(email)
            return [u] if u else []

        if "FROM role_bindings" in sql_norm and "SELECT id" in sql_norm:
            erp_id = params[0]
            wanted = params[1] if isinstance(params[1], list) else [params[1]]
            return [
                b for b in store["bindings"]
                if b["erp_id"] == erp_id and b["binding"] in wanted and not b["revoked"]
            ]

        raise AssertionError(f"Unexpected query: {sql_norm} params={params}")

    def execute(sql, params=()):
        sql_norm = " ".join(sql.split())
        if sql_norm.startswith("INSERT INTO user_identity_map"):
            email, erp_id, role, dept, *_rest = params[:4]
            store["users"][email] = {
                "email": email,
                "erp_id": erp_id,
                "role": role,
                "dept": dept,
                "is_active": True,
                "created_at": "2026-01-01T00:00:00Z",
            }
            return

        if sql_norm.startswith("INSERT INTO role_bindings"):
            erp_id, binding, granted_by = params[:3]
            expires_at = params[3] if len(params) > 3 else None
            store["bindings"].append(
                {
                    "id": f"binding-{len(store['bindings']) + 1}",
                    "erp_id": erp_id,
                    "binding": binding,
                    "granted_by": granted_by,
                    "expires_at": expires_at,
                    "revoked": False,
                }
            )
            return

        if "UPDATE user_identity_map SET is_active = FALSE" in sql_norm:
            email = params[0]
            if email in store["users"]:
                store["users"][email]["is_active"] = False
            return

        if "UPDATE user_identity_map" in sql_norm and "SET role =" in sql_norm:
            role, email = params
            assert "is_active" not in sql_norm
            if email in store["users"]:
                store["users"][email]["role"] = role
            return

        if "UPDATE role_bindings SET revoked = TRUE" in sql_norm:
            erp_id, wanted = params
            wanted = wanted if isinstance(wanted, list) else [wanted]
            for b in store["bindings"]:
                if b["erp_id"] == erp_id and b["binding"] in wanted and not b["revoked"]:
                    b["revoked"] = True
            return

        raise AssertionError(f"Unexpected execute: {sql_norm} params={params}")

    monkeypatch.setattr(admin_routes.db_conn, "query", query)
    monkeypatch.setattr(admin_routes.db_conn, "execute", execute)

    @contextmanager
    def get_conn():
        cursor = SimpleNamespace(execute=execute)
        yield SimpleNamespace(cursor=lambda: nullcontext(cursor))

    monkeypatch.setattr(admin_routes.db_conn, "get_conn", get_conn)
    monkeypatch.setattr(
        admin_routes,
        "resolve_admin_role",
        lambda identity: {"ADMIN001": "admin_staff", "SUPER001": "superadmin"}.get(identity.erp_id),
    )
    return store


def test_grant_dashboard_access_infers_student_erp_id(mock_db):
    res = client.post(
        "/admin/users/access",
        headers=auth_headers(),
        json={"email": "202401401@dau.ac.in"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "granted"
    assert data["erp_id"] == "202401401"
    assert data["admin_staff_binding_added"] is True
    # A student keeps the student role; admin access is the binding on top.
    assert data["role"] == "student"
    assert mock_db["users"]["202401401@dau.ac.in"]["role"] == "student"
    assert [b["binding"] for b in mock_db["bindings"]] == ["admin_staff"]


def test_granting_an_admin_only_student_gives_the_student_role_back(mock_db):
    email = "202401402@dau.ac.in"
    mock_db["users"][email] = {
        "email": email, "erp_id": "202401402", "role": "admin", "dept": "ICT", "is_active": True,
    }
    mock_db["bindings"].append({"id": "b", "erp_id": "202401402", "binding": "admin_staff", "revoked": False})
    res = client.post("/admin/users/access", headers=auth_headers(), json={"email": email})
    assert res.status_code == 200
    assert res.json()["admin_staff_binding_added"] is False
    assert mock_db["users"][email]["role"] == "student"


def test_grant_dashboard_access_requires_erp_id_for_faculty_email(mock_db):
    res = client.post(
        "/admin/users/access",
        headers=auth_headers(),
        json={"email": "prof.sharma@dau.ac.in"},
    )
    assert res.status_code == 400
    assert "erp_id is required" in res.json()["detail"]


def test_grant_dashboard_access_with_explicit_erp_id(mock_db):
    res = client.post(
        "/admin/users/access",
        headers=auth_headers(),
        json={"email": "prof.sharma@dau.ac.in", "erp_id": "FAC001"},
    )
    assert res.status_code == 200
    assert res.json()["erp_id"] == "FAC001"
    assert mock_db["users"]["prof.sharma@dau.ac.in"]["role"] == "admin"


def test_grant_rejects_non_dau_domain(mock_db):
    res = client.post(
        "/admin/users/access",
        headers=auth_headers(),
        json={"email": "user@gmail.com"},
    )
    assert res.status_code == 400


def test_list_dashboard_access(mock_db):
    client.post(
        "/admin/users/access",
        headers=auth_headers(),
        json={"email": "202401475@dau.ac.in"},
    )
    res = client.get("/admin/users/access", headers=auth_headers())
    assert res.status_code == 200
    admins = res.json()["admins"]
    assert len(admins) == 1
    assert admins[0]["email"] == "202401475@dau.ac.in"
    assert admins[0]["role"] == "student"


def test_revoke_dashboard_access(mock_db):
    client.post(
        "/admin/users/access",
        headers=auth_headers(),
        json={"email": "202401475@dau.ac.in"},
    )
    res = client.request(
        "DELETE",
        "/admin/users/access",
        headers={
            **auth_headers("ADMIN001"),
            "Content-Type": "application/json",
        },
        content=json.dumps({"email": "202401475@dau.ac.in"}),
    )
    assert res.status_code == 200
    assert res.json()["status"] == "revoked"
    assert res.json()["restored_role"] == "student"
    user = mock_db["users"]["202401475@dau.ac.in"]
    # Revoke must demote, not deactivate — is_active=FALSE bans SSO login.
    assert user["is_active"] is True
    assert user["role"] == "student"
    assert all(
        b["revoked"]
        for b in mock_db["bindings"]
        if b["erp_id"] == "202401475" and b["binding"] == "admin_staff"
    )


def test_revoke_removes_every_admin_level_binding(mock_db):
    email = "202401476@dau.ac.in"
    client.post("/admin/users/access", headers=auth_headers(), json={"email": email})
    mock_db["bindings"] += [
        {"id": "s", "erp_id": "202401476", "binding": "superadmin", "revoked": False},
        {"id": "c", "erp_id": "202401476", "binding": "class_advisor:ICT:2024", "revoked": False},
    ]
    refused = client.request("DELETE", "/admin/users/access", headers=auth_headers(), json={"email": email})
    assert refused.status_code == 403
    assert sum(not b["revoked"] for b in mock_db["bindings"]) == 3
    res = client.request("DELETE", "/admin/users/access", headers=auth_headers("SUPER001"), json={"email": email})
    assert res.status_code == 200
    assert res.json()["bindings_revoked"] == 2
    assert [b["binding"] for b in mock_db["bindings"] if not b["revoked"]] == ["class_advisor:ICT:2024"]


def test_revoke_plain_student_is_refused(mock_db):
    email = "202401477@dau.ac.in"
    mock_db["users"][email] = {
        "email": email, "erp_id": "202401477", "role": "student", "dept": None, "is_active": True,
    }
    res = client.request("DELETE", "/admin/users/access", headers=auth_headers(), json={"email": email})
    assert res.status_code == 400
    assert mock_db["users"][email]["role"] == "student"


def test_revoke_faculty_admin_restores_faculty_role(mock_db):
    client.post(
        "/admin/users/access",
        headers=auth_headers(),
        json={"email": "prof.sharma@dau.ac.in", "erp_id": "FAC001"},
    )
    res = client.request(
        "DELETE",
        "/admin/users/access",
        headers={
            **auth_headers("ADMIN001"),
            "Content-Type": "application/json",
        },
        content=json.dumps({"email": "prof.sharma@dau.ac.in"}),
    )
    assert res.status_code == 200
    assert res.json()["restored_role"] == "faculty"
    user = mock_db["users"]["prof.sharma@dau.ac.in"]
    assert user["is_active"] is True
    assert user["role"] == "faculty"


def test_revoke_blocks_self(mock_db):
    client.post(
        "/admin/users/access",
        headers=auth_headers("ADMIN001"),
        json={"email": "admin@dau.ac.in", "erp_id": "ADMIN001"},
    )
    res = client.request(
        "DELETE",
        "/admin/users/access",
        headers={
            **auth_headers("ADMIN001"),
            "Content-Type": "application/json",
        },
        content=json.dumps({"email": "admin@dau.ac.in"}),
    )
    assert res.status_code == 400
    assert "your own" in res.json()["detail"].lower()
