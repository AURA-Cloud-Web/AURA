from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from access_control import resolve_effective_role
from api.auth import Identity
from api.routes import admin_routes, identity_routes


def test_old_admin_claim_does_not_survive_binding_revocation(monkeypatch):
    database = MagicMock()
    database.query.return_value = [{"binding": "admin_staff"}]
    identity = Identity("ADMIN", "admin")
    monkeypatch.setattr(admin_routes, "resolve_effective_role", lambda who: resolve_effective_role(who, database))
    assert admin_routes._require_admin(identity) is identity
    database.query.return_value = []
    with pytest.raises(HTTPException) as exc:
        admin_routes._require_admin(identity)
    assert exc.value.status_code == 403
    sql = database.query.call_args.args[0]
    assert "uim.is_active = TRUE" in sql


@pytest.mark.parametrize("email,role", [("202301001@dau.ac.in", "student"), ("faculty@dau.ac.in", "faculty")])
def test_disabled_identity_cannot_be_reactivated(monkeypatch, email, role):
    database = MagicMock()
    database.query.return_value = [{"is_active": False, "role": role}]
    monkeypatch.setattr(identity_routes, "db_conn", database)
    with pytest.raises(HTTPException) as exc:
        identity_routes.resolve_identity(email, None)
    assert exc.value.status_code == 403
    database.execute.assert_not_called()


def test_disable_racing_with_first_login_is_not_overwritten(monkeypatch):
    database = MagicMock()
    database.query.side_effect = [[], [{"is_active": False}]]
    monkeypatch.setattr(identity_routes, "db_conn", database)
    with pytest.raises(HTTPException) as exc:
        identity_routes.resolve_identity("202301001@dau.ac.in", None)
    assert exc.value.status_code == 403
    assert "DO NOTHING" in database.execute.call_args.args[0]


def test_failed_registration_does_not_authenticate_an_inferred_identity(monkeypatch):
    database = MagicMock()
    database.query.return_value = []
    database.execute.side_effect = OSError("database unavailable")
    monkeypatch.setattr(identity_routes, "db_conn", database)
    with pytest.raises(HTTPException) as exc:
        identity_routes.resolve_identity("202301001@dau.ac.in", None)
    assert exc.value.status_code == 503
