"""Tests for internal JWT auth middleware, /documents authorization, /internal/resolve-identity, SSRF, and Wave 1 security regressions."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

import access_control
from api import api as production_api
from api import document_access, request_context
from api.auth import (
    INTERNAL_JWT_AUDIENCE,
    INTERNAL_JWT_ISSUER,
    Identity,
    require_identity,
)
from api.routes import bug_report_routes, identity_routes, timetable_routes
from db import connection as db_conn
from pipeline.tests.helpers_rag.fixtures import make_identity_headers, make_internal_jwt
from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.india_time import IST
from pipeline.timetable import notifier
from privacy_filter import ResponsePrivacyFilter

SECRET = "test-internal-secret-for-auth-middleware"
GOOD_HEADERS = {"X-Internal-Secret": "test-resolve-secret"}
BAD_HEADERS = {"X-Internal-Secret": "wrong-secret"}

_auth_app = FastAPI()


@_auth_app.get("/protected")
def _protected(identity: Identity = Depends(require_identity)):
    return {"erp_id": identity.erp_id, "role": identity.role, "dept": identity.dept}


_auth_client = TestClient(_auth_app, raise_server_exceptions=False)

_id_app = FastAPI()
_id_app.include_router(identity_routes.router)
_id_client = TestClient(_id_app)


# ── JWT Auth Middleware (require_identity) ───────────────────────────────────


class TestAuthMiddleware:
    def test_no_token_rejected(self):
        assert _auth_client.get("/protected").status_code in (401, 403)

    @pytest.mark.parametrize("role,erp_id,dept", [
        ("student", "202301234", "ICT"),
        ("faculty", "FAC001", "ICT"),
    ])
    def test_valid_tokens_return_identity(self, monkeypatch, role, erp_id, dept):
        monkeypatch.setenv("INTERNAL_JWT_SECRET", SECRET)
        token = make_internal_jwt(role=role, erp_id=erp_id, extra_claims={"department": dept})
        res = _auth_client.get("/protected", headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 200
        assert res.json() == {"erp_id": erp_id, "role": role, "dept": dept}

    def test_expired_token_returns_401(self, monkeypatch):
        monkeypatch.setenv("INTERNAL_JWT_SECRET", SECRET)
        res = _auth_client.get("/protected", headers=make_identity_headers(erp_id="S1", exp_delta_seconds=-1))
        assert res.status_code == 401
        assert "expired" in res.json()["detail"].lower()

    @pytest.mark.parametrize("kwargs,expected_status", [
        ({"secret": "completely-wrong-secret", "erp_id": "S1"}, 401),
        ({"role": "superuser", "erp_id": "X1"}, 403),
        ({"erp_id": "X" * 65}, 401),
        ({"erp_id": None}, 401),
        ({"erp_id": "S1", "include_exp": False}, 401),
    ])
    def test_invalid_claims_and_signatures_rejected(self, monkeypatch, kwargs, expected_status):
        monkeypatch.setenv("INTERNAL_JWT_SECRET", SECRET)
        token = make_internal_jwt(**kwargs)
        res = _auth_client.get("/protected", headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == expected_status

    def test_camelcase_erp_id_and_exp_required(self, monkeypatch):
        monkeypatch.setenv("INTERNAL_JWT_SECRET", SECRET)
        res = _auth_client.get("/protected", headers=make_identity_headers(erp_id="202399999"))
        assert res.status_code == 200
        assert res.json()["erp_id"] == "202399999"

        # Verify raw PyJWT token without exp is also rejected
        no_exp = jwt.encode(
            {"erpId": "S1", "role": "student", "iss": INTERNAL_JWT_ISSUER, "aud": INTERNAL_JWT_AUDIENCE},
            SECRET,
            algorithm="HS256",
        )
        assert _auth_client.get("/protected", headers={"Authorization": f"Bearer {no_exp}"}).status_code == 401


# ── /documents/{path} Authorization ──────────────────────────────────────────

DOCS = {
    "no_front_matter.md": "# Plain\nbody",
    "explicit_public.md": '---\ntitle: "x"\nauthorization: ["public"]\n---\nbody',
    "guest_label.md": '---\nauthorization: ["guest"]\n---\nbody',
    "student_faculty.md": '---\nauthorization: ["student", "faculty"]\n---\nbody',
    "student_only.md": '---\nauthorization: ["student"]\n---\nbody',
    "faculty_only.md": '---\nauthorization: ["faculty"]\n---\nbody',
    "senate.md": '---\nauthorization: ["dean_academic", "superadmin"]\n---\nbody',
    "block_list.md": "---\nauthorization:\n  - faculty\n---\nbody",
    "british_spelling.md": '---\nauthorisation: ["student"]\n---\nbody',
    "string_value.md": "---\nauthorization: student\n---\nbody",
    "empty_value.md": "---\ntitle: t\nauthorization:\n---\nbody",
    "malformed.md": "---\nauthorization: [unclosed\ntitle: : :\n---\nbody",
    "unterminated.md": '---\nauthorization: ["faculty"]\nbody with no closing marker',
    "sub/nested_faculty.md": '---\nauthorization: ["faculty"]\n---\nbody',
}


@pytest.fixture
def docs_client(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERNAL_JWT_SECRET", SECRET)
    monkeypatch.setattr(
        access_control,
        "_fetch_bindings",
        lambda erp_id, db: {"admin_staff"} if erp_id.startswith("admin-") else set(),
    )
    root = tmp_path.resolve()
    for name, text in DOCS.items():
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    (root / "crlf_bom_faculty.md").write_bytes(
        b'\xef\xbb\xbf---\r\nauthorization: ["faculty"]\r\n---\r\nbody'
    )
    (root / "notes.txt").write_text("x")
    monkeypatch.setattr(production_api, "DATA_ROOT", root)
    return TestClient(production_api.app)


def _doc_get(client, path: str, role: str):
    return client.get(f"/documents/{path}", headers=make_identity_headers(role=role, erp_id=f"{role}-U1"))


class TestDocumentsAuthorization:
    @pytest.mark.parametrize("path", ["faculty_only.md", "senate.md", "block_list.md", "sub/nested_faculty.md", "student_faculty.md"])
    def test_guest_denied_restricted_documents(self, docs_client, path):
        res = _doc_get(docs_client, path, "guest")
        assert res.status_code == 403
        assert "body" not in res.text
        assert res.json()["detail"] == "Document access denied"

    def test_student_denied_faculty_only(self, docs_client):
        assert _doc_get(docs_client, "faculty_only.md", "student").status_code == 403

    @pytest.mark.parametrize("path", ["explicit_public.md", "guest_label.md", "data/explicit_public.md"])
    def test_public_documents_open_to_all_roles(self, docs_client, path):
        for role in ("guest", "student", "faculty", "admin"):
            assert _doc_get(docs_client, path, role).status_code == 200, (path, role)

    def test_role_scoped_visibility_matrix(self, docs_client):
        res = _doc_get(docs_client, "student_faculty.md", "student")
        assert res.status_code == 200 and "body" in res.text
        assert _doc_get(docs_client, "student_faculty.md", "faculty").status_code == 200

        assert _doc_get(docs_client, "student_only.md", "student").status_code == 200
        assert _doc_get(docs_client, "student_only.md", "admin").status_code == 200
        assert _doc_get(docs_client, "student_only.md", "faculty").status_code == 403

        assert _doc_get(docs_client, "faculty_only.md", "faculty").status_code == 200
        assert _doc_get(docs_client, "faculty_only.md", "admin").status_code == 200

    @pytest.mark.parametrize("path,allowed_role", [
        ("british_spelling.md", "student"),
        ("string_value.md", "student"),
        ("block_list.md", "faculty"),
        ("crlf_bom_faculty.md", "faculty"),
    ])
    def test_frontmatter_variants_enforced(self, docs_client, path, allowed_role):
        assert _doc_get(docs_client, path, "guest").status_code == 403
        assert _doc_get(docs_client, path, allowed_role).status_code == 200

    @pytest.mark.parametrize("path", ["unterminated.md", "no_front_matter.md", "empty_value.md", "malformed.md"])
    def test_absent_or_malformed_authorization_fails_closed(self, docs_client, path):
        assert _doc_get(docs_client, path, "guest").status_code == 403
        assert _doc_get(docs_client, path, "student").status_code == 403

    def test_elevated_bindings_and_unknown_effective_role(self, docs_client, monkeypatch):
        assert _doc_get(docs_client, "senate.md", "admin").status_code == 403
        for effective in ("superadmin", "dean_academic"):
            monkeypatch.setattr(document_access, "resolve_effective_role", lambda _id, e=effective: e)
            assert _doc_get(docs_client, "senate.md", "faculty").status_code == 200, effective

        monkeypatch.setattr(document_access, "resolve_effective_role", lambda _id: "something_new")
        assert _doc_get(docs_client, "explicit_public.md", "faculty").status_code == 200
        assert _doc_get(docs_client, "faculty_only.md", "faculty").status_code == 403

    def test_auth_traversal_filetype_and_missing_doc(self, docs_client):
        assert docs_client.get("/documents/no_front_matter.md").status_code == 401
        assert _doc_get(docs_client, "../../etc/passwd.md", "student").status_code in (400, 404)
        assert _doc_get(docs_client, "notes.txt", "student").status_code == 400
        assert _doc_get(docs_client, "nope.md", "student").status_code == 404


# ── /internal/resolve-identity ───────────────────────────────────────────────

STUDENT_ROW = {
    "erp_id": "202401475", "role": "student", "dept": "ICT", "full_name": "A B",
    "current_year": 2, "current_sem": 3, "current_sec": "A",
    "current_lab_group": None, "faculty_initials": None,
}


@pytest.fixture
def academic_date(monkeypatch):
    monkeypatch.setenv("INTERNAL_RESOLVE_SECRET", "test-resolve-secret")
    monkeypatch.setattr("api.routes.identity_routes.now_ist", lambda: datetime(2026, 3, 1))
    monkeypatch.setenv("AURA_AUTUMN_START_MONTH", "7")
    monkeypatch.setenv("AURA_WINTER_START_MONTH", "1")


def _mock_id_db(rows):
    mock = MagicMock()
    mock.query.return_value = rows

    def provision(sql, params=()):
        if "INSERT INTO user_identity_map" in sql and not mock.query.return_value:
            keys = ("email", "erp_id", "role", "dept", "current_year", "current_sem", "current_sec", "faculty_initials")
            mock.query.return_value = [{**dict(zip(keys, params)), "is_active": True}]

    mock.execute.side_effect = provision
    return mock


def _db_with_inactive_row(inactive: bool):
    mock = MagicMock()
    rows = [{"erp_id": "202401475", "role": "student", "is_active": False}] if inactive else []
    mock.query.side_effect = lambda sql, params=None: list(rows)

    def execute(sql, params=None):
        if "INSERT INTO user_identity_map" in sql:
            rows.append(dict(STUDENT_ROW, is_active=True))

    mock.execute.side_effect = execute
    return mock


@pytest.mark.usefixtures("academic_date")
class TestIdentityRoutes:
    def test_secret_and_domain_validation(self):
        assert _id_client.get("/internal/resolve-identity?email=test@dau.ac.in").status_code == 422
        with patch("api.routes.identity_routes.db_conn", _mock_id_db([])):
            assert _id_client.get("/internal/resolve-identity?email=test@dau.ac.in", headers=BAD_HEADERS).status_code == 403
            res = _id_client.get("/internal/resolve-identity?email=test@gmail.com", headers=GOOD_HEADERS)
            assert res.status_code == 400 and "domain" in res.json()["detail"].lower()

        with patch("api.routes.identity_routes.db_conn") as db:
            assert _id_client.get("/internal/resolve-identity?email=user@daiict.ac.in", headers=GOOD_HEADERS).status_code == 400
            db.query.assert_not_called()

    def test_unknown_and_out_of_range_emails_resolve_as_guest(self):
        with patch("api.routes.identity_routes.db_conn", _mock_id_db([])) as db:
            res = _id_client.get("/internal/resolve-identity?email=unknown@dau.ac.in", headers=GOOD_HEADERS)
            assert res.status_code == 200 and res.json()["role"] == "guest" and res.json()["erp_id"] == "GUEST_UNKNOWN"

            res2 = _id_client.get("/internal/resolve-identity?email=202101002@dau.ac.in", headers=GOOD_HEADERS)
            assert res2.status_code == 200 and res2.json()["role"] == "guest" and res2.json()["erp_id"] == "GUEST_202101002"

            res3 = _id_client.get("/internal/resolve-identity?email=notafaculty@dau.ac.in", headers=GOOD_HEADERS)
            assert res3.status_code == 200 and res3.json()["role"] == "guest" and res3.json()["erp_id"] == "GUEST_NOTAFACULTY"
            assert not db.execute.called

    def test_valid_student_email_resolves_and_caches_scope(self):
        with patch("api.routes.identity_routes.db_conn", _mock_id_db([])) as mock_db, \
             patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
            res = _id_client.get("/internal/resolve-identity?email=202401475@dau.ac.in", headers=GOOD_HEADERS)
        assert res.status_code == 200
        data = res.json()
        assert data["role"] == "student" and data["erp_id"] == "202401475" and data["department"] == "ICTCS"
        assert mock_db.execute.called
        upsert.assert_called_once_with(erp_id="202401475", dept="ICTCS")

    @pytest.mark.parametrize("erp_id,expected_dept", [
        ("202401001", "ICT"),
        ("202401401", "ICTCS"),
        ("202403001", "MnC"),
        ("202404001", "EVD"),
        ("202605001", "CSAI"),
        ("202606001", "ECEAI"),
        ("202631001", "BSMSDS"),
        ("202632001", "BSMSIT"),
        ("202411001", "MTech"),
        ("202412001", "MScIT"),
        ("202418001", "MScDS"),
        ("202421001", "PhD"),
    ])
    def test_branch_code_parsing(self, erp_id, expected_dept):
        with patch("api.routes.identity_routes.db_conn", _mock_id_db([])), \
             patch("api.routes.identity_routes.upsert_student_academic_scope"):
            res = _id_client.get(f"/internal/resolve-identity?email={erp_id}@dau.ac.in", headers=GOOD_HEADERS)
        assert res.status_code == 200 and res.json()["department"] == expected_dept

    def test_unknown_programme_has_no_academic_scope(self):
        with patch("api.routes.identity_routes.db_conn", _mock_id_db([])) as db:
            res = _id_client.get("/internal/resolve-identity?email=202499001@dau.ac.in", headers=GOOD_HEADERS)
        assert res.json()["department"] is None
        assert res.json()["programme_unmapped"] is True
        assert res.json()["role"] == "guest"
        db.execute.assert_not_called()

    def test_faculty_resolution_with_and_without_initials(self):
        with patch("api.routes.identity_routes.db_conn", _mock_id_db([])) as mock_db, \
             patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
            res = _id_client.get("/internal/resolve-identity?email=abhishek.gupta@dau.ac.in", headers=GOOD_HEADERS)
        assert res.status_code == 200
        assert res.json()["role"] == "faculty" and res.json()["erp_id"] == "FAC_ABHISHEK.GUPTA"
        assert res.json()["faculty_initials"] == "AG1"
        assert mock_db.execute.called
        upsert.assert_not_called()

        with patch("api.routes.identity_routes.db_conn", _mock_id_db([])), \
             patch("api.routes.identity_routes.upsert_student_academic_scope"), \
             patch("api.routes.identity_routes.FACULTY_EMAILS", {"nomapping.faculty"}), \
             patch("api.routes.identity_routes.FACULTY_INITIALS", {}):
            res2 = _id_client.get("/internal/resolve-identity?email=nomapping.faculty@dau.ac.in", headers=GOOD_HEADERS)
        assert res2.status_code == 200 and res2.json()["role"] == "faculty" and res2.json()["faculty_initials"] is None

    def test_existing_db_rows_student_and_faculty(self):
        for fake_row, email, expect_upsert in [
            ([{"erp_id": "202301234", "role": "student", "dept": "ICT", "full_name": "Parth", "current_year": 3, "current_sem": 5, "current_sec": "A"}], "parth@dau.ac.in", True),
            ([{"erp_id": "FAC001", "role": "faculty", "dept": "ICT"}], "prof@dau.ac.in", False),
        ]:
            with patch("api.routes.identity_routes.db_conn", _mock_id_db(fake_row)), \
                 patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
                res = _id_client.get(f"/internal/resolve-identity?email={email}", headers=GOOD_HEADERS)
            assert res.status_code == 200 and res.json()["role"] == fake_row[0]["role"]
            if expect_upsert:
                upsert.assert_called_once_with(erp_id="202301234", dept="ICT")
            else:
                upsert.assert_not_called()

    @pytest.mark.parametrize("code,duration", [
        ("010", 4), ("014", 4), ("030", 4), ("040", 4), ("050", 4), ("060", 4),
        ("110", 2), ("120", 2), ("180", 2), ("210", 6), ("310", 5), ("320", 5),
    ])
    def test_final_year_and_graduation_boundary(self, monkeypatch, code, duration):
        email = f"2028{code}01@dau.ac.in"
        for month, expected_sem in [(10, duration * 2 - 1), (3, duration * 2), (7, None)]:
            year = 2028 + duration - int(month == 10)
            when = datetime(year, month, 1, 0, 15, tzinfo=IST).astimezone(timezone.utc)
            monkeypatch.setattr(identity_routes, "now_ist", lambda: when.astimezone(IST))
            inferred = identity_routes._infer_role_and_cohort(email)
            assert inferred["current_sem"] == expected_sem
            assert inferred["role"] == ("student" if expected_sem else "guest")
            assert inferred["current_sec"] is None

    def test_deactivated_accounts_refused_and_brand_new_created(self):
        mock_db = _db_with_inactive_row(True)
        with patch("api.routes.identity_routes.db_conn", mock_db), \
             patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
            res = _id_client.get("/internal/resolve-identity?email=202401475@dau.ac.in", headers=GOOD_HEADERS)
        assert res.status_code == 403 and "disabled" in res.json()["detail"].lower()
        mock_db.execute.assert_not_called()
        upsert.assert_not_called()

        prefix = next(iter(identity_routes.FACULTY_EMAILS))
        with patch("api.routes.identity_routes.db_conn", _db_with_inactive_row(True)) as fac_db:
            assert _id_client.get(f"/internal/resolve-identity?email={prefix}@dau.ac.in", headers=GOOD_HEADERS).status_code == 403
            fac_db.execute.assert_not_called()

        with patch("api.routes.identity_routes.db_conn", _db_with_inactive_row(False)) as new_db, \
             patch("api.routes.identity_routes.upsert_student_academic_scope"):
            res_new = _id_client.get("/internal/resolve-identity?email=202401475@dau.ac.in", headers=GOOD_HEADERS)
        assert res_new.status_code == 200 and res_new.json()["role"] == "student" and new_db.execute.called

    def test_active_row_skips_inactive_check_and_inactive_check_normalizes_case(self):
        mock = MagicMock()
        mock.query.return_value = [dict(STUDENT_ROW)]
        with patch("api.routes.identity_routes.db_conn", mock), \
             patch("api.routes.identity_routes.upsert_student_academic_scope"):
            assert _id_client.get("/internal/resolve-identity?email=202401475@dau.ac.in", headers=GOOD_HEADERS).status_code == 200
        assert mock.query.call_count == 1

        seen = {}
        norm_mock = MagicMock()
        norm_mock.query.side_effect = lambda sql, params=None: seen.update(params=params) or [{"is_active": False}]
        with patch("api.routes.identity_routes.db_conn", norm_mock):
            _id_client.get("/internal/resolve-identity?email=202401475%40DAU.AC.IN", headers=GOOD_HEADERS)
        assert seen["params"] == ("202401475@dau.ac.in",)

    def test_refresh_mode_is_read_only_and_enforces_security(self):
        mock = MagicMock()
        mock.query.return_value = [dict(STUDENT_ROW)]
        with patch("api.routes.identity_routes.db_conn", mock), \
             patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert:
            res = _id_client.get("/internal/resolve-identity?email=202401475@dau.ac.in&refresh=true", headers=GOOD_HEADERS)
        assert res.status_code == 200 and res.json()["erp_id"] == "202401475"
        upsert.assert_not_called()
        mock.execute.assert_not_called()

        # Login resolve (refresh=false) still persists scope
        with patch("api.routes.identity_routes.db_conn", mock), \
             patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert2:
            assert _id_client.get("/internal/resolve-identity?email=202401475@dau.ac.in", headers=GOOD_HEADERS).status_code == 200
        upsert2.assert_called_once()

        # Refresh does not backfill faculty initials
        fac_mock = MagicMock()
        fac_mock.query.return_value = [dict(STUDENT_ROW, role="faculty", erp_id="FAC9", faculty_initials=None)]
        inferred = {"faculty_initials": "XY", "current_year": None, "current_sem": None,
                    "current_sec": None, "dept": None, "role": "faculty", "erp_id": "FAC9"}
        with patch("api.routes.identity_routes.db_conn", fac_mock), \
             patch("api.routes.identity_routes._infer_role_and_cohort", return_value=inferred):
            res_fac = _id_client.get("/internal/resolve-identity?email=someone@dau.ac.in&refresh=true", headers=GOOD_HEADERS)
        assert res_fac.status_code == 200 and res_fac.json()["faculty_initials"] == "XY"
        fac_mock.execute.assert_not_called()

        # Missing or deactivated account returns 404 on refresh without creating
        for db_mock in (_mock_id_db([]), _db_with_inactive_row(True)):
            with patch("api.routes.identity_routes.db_conn", db_mock), \
                 patch("api.routes.identity_routes.upsert_student_academic_scope") as upsert3:
                assert _id_client.get("/internal/resolve-identity?email=202401475@dau.ac.in&refresh=true", headers=GOOD_HEADERS).status_code == 404
            db_mock.execute.assert_not_called()
            upsert3.assert_not_called()

        assert _id_client.get("/internal/resolve-identity?email=202401475@dau.ac.in&refresh=true", headers=BAD_HEADERS).status_code == 403
        with patch("api.routes.identity_routes.db_conn", MagicMock()):
            assert _id_client.get("/internal/resolve-identity?email=x@gmail.com&refresh=true", headers=GOOD_HEADERS).status_code == 400


# ── SSRF, Push, Privacy Streaming, Upload Cleanup, DB SSL & Exports ──────────


async def _async_val(val):
    return val


class TestSecurityRegressions:
    @pytest.mark.parametrize("bad_url", [
        "http://127.0.0.1:8000/hook",
        "http://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/push",
        "https://evil.example.com/push",
        "https://fcm.googleapis.com:8443/fcm/send/abc",
        "https://user:pass@fcm.googleapis.com/fcm/send/abc",
    ])
    def test_subscribe_to_push_rejects_ssrf_urls(self, bad_url):
        body = timetable_routes.PushSubscriptionIn(
            endpoint=bad_url,
            keys=timetable_routes.PushSubscriptionKeys(p256dh="k1", auth="k2"),
        )
        with pytest.raises(timetable_routes.HTTPException) as exc:
            timetable_routes.subscribe_to_push(body, Identity("202401001", "student"))
        assert exc.value.status_code == 400

    def test_subscribe_to_push_accepts_allowlisted_host_and_send_push_blocks_unsafe(self, monkeypatch):
        monkeypatch.setattr(timetable_routes.db_conn, "query", lambda *a, **k: [])
        executed = []
        monkeypatch.setattr(timetable_routes.db_conn, "execute", lambda sql, params=None: executed.append(params))
        monkeypatch.setattr(notifier.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("142.250.190.74", 0))])

        body = timetable_routes.PushSubscriptionIn(
            endpoint="  https://fcm.googleapis.com/fcm/send/abc123  ",
            keys=timetable_routes.PushSubscriptionKeys(p256dh="BGsX0fLhLEJH-Lzm5WOkQPJ3A32BLeszoPShOUXYmMKWT-NC4v4af5uO5-tKfA-eFivOM1drMV7Oy7ZAaDe_UfU", auth="AAAAAAAAAAAAAAAAAAAAAA"),
        )
        assert timetable_routes.subscribe_to_push(body, Identity("202401001", "student")) == {"status": "subscribed"}
        assert executed[0][2] == "https://fcm.googleapis.com/fcm/send/abc123"

        monkeypatch.setenv("VAPID_PRIVATE_KEY", "test-key")
        called = []
        monkeypatch.setitem(
            __import__("sys").modules,
            "pywebpush",
            SimpleNamespace(webpush=lambda **kw: called.append(kw), WebPushException=Exception),
        )
        ok = notifier.send_push(
            {"id": "1", "endpoint": "http://169.254.169.254/latest", "p256dh": "a", "auth_key": "b"},
            "Class",
            "Starts soon",
        )
        assert ok is False and called == []

    def test_privacy_filter_preserves_own_id_and_graph_redacts_streaming_and_explicit_requests(self):
        pf = ResponsePrivacyFilter(user_role="student")
        filtered = pf.filter_response_text(
            "Your roll number is 202401001, while your friend's ID is 202401002.",
            own_erp_id="202401001",
        )
        assert "202401001" in filtered and "202401002" not in filtered

        sanitized_ctx = pf.sanitize_retrieved_context(
            "Roll Number: 202401001\nFriend Roll Number: 202401002", own_erp_id="202401001"
        )
        assert "202401001" in sanitized_ctx and "202401002" not in sanitized_ctx

        assert pf.check_explicit_privacy_request("Is the security desk open, and what is Prof Mehta's personal phone number?")[0] is True
        assert pf.check_explicit_privacy_request("What is the emergency student id?")[0] is True
        assert pf.check_explicit_privacy_request("What is the emergency helpline number for security?")[0] is False

        class _ChunkedGen:
            def generate(self, **kwargs):
                chunks = ["Student ", "202401", "002 mobile ", "98765", "43210."]
                for chunk in chunks:
                    kwargs["on_delta"](chunk)
                return "".join(chunks)

        streamed = []
        state = {
            "query": "Show my ID",
            "history": [],
            "query_type": "PERSONAL",
            "is_personal": True,
            "identity": Identity("202401001", "student"),
            "request_context": SimpleNamespace(effective_role="student", tracking_flags={}),
            "rag_context": "",
            "retrieval_result": {"standalone_query": "Show my ID", "plan": {}, "citation_map": {}},
            "sources": [],
            "on_delta": streamed.append,
        }
        out = AuraChatGraph._n_generate(SimpleNamespace(generator=_ChunkedGen()), state)
        combined_stream = "".join(streamed)
        assert "202401002" not in combined_stream and "9876543210" not in combined_stream
        assert "202401002" not in out["result"]["answer"]

        g = AuraChatGraph.__new__(AuraChatGraph)
        blocked_state = {"query": "What is Vedant's student ID?", "identity": Identity("202401001", "student"), "request_context": SimpleNamespace(effective_role="student")}
        assert AuraChatGraph._check_explicit_privacy(g, blocked_state) is True and blocked_state["is_guardrail"] is True
        self_state = {"query": "What is my roll number?", "identity": Identity("202401001", "student"), "request_context": SimpleNamespace(effective_role="student")}
        assert AuraChatGraph._check_explicit_privacy(g, self_state) is False

    def test_bug_report_unlinks_screenshot_on_db_failure(self, tmp_path, monkeypatch):
        monkeypatch.setattr(bug_report_routes, "BUG_REPORT_UPLOAD_DIR", tmp_path)

        class _BadConn:
            def __enter__(self):
                raise RuntimeError("db failure")

            def __exit__(self, *args):
                return False

        monkeypatch.setattr(bug_report_routes, "get_conn", lambda: _BadConn())
        upload = MagicMock()
        upload.filename = "shot.png"
        chunks = [b"\x89PNG\r\n\x1a\nbytes", b""]
        upload.read = MagicMock(side_effect=lambda *_a: _async_val(chunks.pop(0)))

        with pytest.raises(bug_report_routes.HTTPException) as exc:
            asyncio.run(bug_report_routes.submit_bug_report(
                query_text="Broken chart", category="other", image=upload, identity=Identity("GUEST-1", "guest"),
            ))
        assert exc.value.status_code == 500
        assert list(tmp_path.iterdir()) == []

    def test_sync_scope_snapshot_db_sslmode_and_api_exports(self, monkeypatch):
        executed = []
        monkeypatch.setattr("db.connection.execute", lambda sql, params=None: executed.append((sql, params)))
        request_context._sync_scope_snapshot("202401001")
        assert len(executed) == 2
        assert "source_system" in executed[0][0] and "updated_at = NOW()" in executed[0][0]
        assert "UPDATE student_enrollment_snapshot" in executed[1][0] and "is_current = TRUE" in executed[1][0]

        captured = {}

        class FakePool:
            def __init__(self, **kwargs):
                captured.clear()
                captured.update(kwargs)

        monkeypatch.setattr(db_conn.psycopg2.pool, "ThreadedConnectionPool", FakePool)
        monkeypatch.delenv("AUTH_DB_SSLMODE", raising=False)
        monkeypatch.setenv("AUTH_DB_URL", "postgresql://postgres:pw@postgres:5432/aura")
        db_conn._init_pool()
        assert "sslmode" not in captured

        monkeypatch.setenv("AUTH_DB_URL", "postgresql://postgres:pw@db.supabase.co:5432/postgres")
        db_conn._init_pool()
        assert captured.get("sslmode") == "require"

        assert callable(production_api.get_document)
        assert callable(production_api.health_detail)
        assert hasattr(production_api, "DATA_ROOT")
