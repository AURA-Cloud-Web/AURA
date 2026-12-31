"""One person can be a student and an admin: role stays "student", admin comes from bindings."""

from __future__ import annotations

import pytest

from access_control import bindings_grant_admin, resolve_admin_role, resolve_effective_role
from api.auth import Identity
from api.routes import identity_routes


class _Bindings:
    def __init__(self, *names):
        self.names = names

    def query(self, sql, params=()):
        return [{"binding": name} for name in self.names]


@pytest.mark.parametrize("bindings,expected", [
    (["admin_staff"], True),
    (["superadmin"], True),
    (["admin_full"], True),
    (["class_advisor:ICT:2024"], False),
    ([], False),
    (None, False),
])
def test_bindings_grant_admin(bindings, expected):
    assert bindings_grant_admin(bindings) is expected


@pytest.mark.parametrize("bindings", [
    ["admin_staff"], ["superadmin"], ["admin_full"], ["registrar"],
    ["dean_academic", "admin_staff"], ["registrar", "admin_full"], ["faculty_convenor_ug"], [],
])
def test_flag_agrees_with_what_the_admin_routes_accept(bindings):
    """The session flag must never promise an admin page the API then refuses."""
    admin_role = resolve_admin_role(Identity(erp_id="X", role="admin"), db_module=_Bindings(*bindings))
    assert bindings_grant_admin(bindings) is (admin_role is not None)


@pytest.mark.parametrize("office", [
    "dean_academic", "dean_students", "dean_faculty", "registrar", "exam_committee",
])
def test_an_office_leaves_admin_access_alone(office):
    both = _Bindings("admin_staff", office)
    identity = Identity(erp_id="X", role="admin")
    assert resolve_admin_role(identity, db_module=both) == "admin_staff"
    assert resolve_effective_role(identity, db_module=both) != "admin_staff"  # The office decides on documents.


@pytest.mark.parametrize("role", ["student", "guest"])
def test_a_student_or_guest_token_never_opens_the_admin_routes(role):
    assert resolve_admin_role(Identity(erp_id="X", role=role), db_module=_Bindings("superadmin")) is None


def test_student_session_stays_a_student_for_documents():
    identity = Identity(erp_id="202401401", role="student")
    assert resolve_effective_role(identity, db_module=_Bindings("admin_staff")) == "student"


def _resolve(monkeypatch, live_bindings):
    row = {
        "erp_id": "202401401", "role": "student", "dept": "ICT", "full_name": "S",
        "current_year": 3, "current_sem": 5, "current_sec": "A", "current_lab_group": None,
        "faculty_initials": None, "is_active": True, "live_bindings": live_bindings,
    }
    monkeypatch.setattr(identity_routes.db_conn, "query", lambda sql, params=(): [row])
    return identity_routes._resolve_identity("202401401@dau.ac.in", refresh=True)


def test_resolve_identity_reports_student_and_admin(monkeypatch):
    data = _resolve(monkeypatch, ["admin_staff"])
    assert (data["role"], data["is_admin"], data["current_sem"]) == ("student", True, 5)


def test_resolve_identity_plain_student_is_not_admin(monkeypatch):
    data = _resolve(monkeypatch, [])
    assert (data["role"], data["is_admin"]) == ("student", False)
