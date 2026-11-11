"""Raw document access regressions adapted to AURA's fail-closed policy.
Missing/invalid authorization is denied with 403. Elevated access requires live
bindings; the existing academic-scope guard remains in effect.
"""

import datetime

import jwt
import pytest
from fastapi.testclient import TestClient

import api.api as api_mod
import api.document_access as document_access
import access_control
from api.auth import INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER

SECRET = "test-internal-secret-for-auth-middleware"


def _token(role, erp_id=None):
    erp_id = erp_id or f"{role}-U1"
    now = datetime.datetime.now(datetime.timezone.utc)
    return jwt.encode(
        {"erpId": erp_id, "role": role, "iss": INTERNAL_JWT_ISSUER, "aud": INTERNAL_JWT_AUDIENCE,
         "iat": now, "exp": now + datetime.timedelta(seconds=60)},
        SECRET, algorithm="HS256",
    )


def _get(client, path, role):
    return client.get(f"/documents/{path}", headers={"Authorization": f"Bearer {_token(role)}"})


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
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("INTERNAL_JWT_SECRET", SECRET)
    monkeypatch.setattr(access_control, "_fetch_bindings", lambda erp_id, db:
                        {"admin_staff"} if erp_id.startswith("admin-") else set())
    root = tmp_path.resolve()
    for name, text in DOCS.items():
        f = root / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    (root / "crlf_bom_faculty.md").write_bytes(
        b'\xef\xbb\xbf---\r\nauthorization: ["faculty"]\r\n---\r\nbody'
    )
    (root / "notes.txt").write_text("x")
    monkeypatch.setattr(api_mod, "DATA_ROOT", root)
    return TestClient(api_mod.app)


def _status(client, path, role):
    return _get(client, path, role).status_code


# ── The bypass this fixes ──────────────────────────────────────────────────

@pytest.mark.parametrize("path", ["faculty_only.md", "senate.md", "block_list.md", "sub/nested_faculty.md"])
def test_guest_can_no_longer_read_restricted_documents(client, path):
    assert _status(client, path, "guest") == 403


def test_student_cannot_read_faculty_only_documents(client):
    assert _status(client, "faculty_only.md", "student") == 403


def test_restricted_response_does_not_leak_the_content(client):
    res = _get(client, "faculty_only.md", "guest")
    assert res.status_code == 403
    assert "body" not in res.text
    assert res.json()["detail"] == "Document access denied"


def test_document_with_student_faculty_labels_is_hidden_from_guests(client):
    assert _status(client, "student_faculty.md", "guest") == 403


# ── Same rule as retrieval: labels ∩ allowed audiences ─────────────────────

@pytest.mark.parametrize("path", ["explicit_public.md", "guest_label.md"])
def test_public_documents_are_open_to_everyone_including_guests(client, path):
    for role in ["guest", "student", "faculty", "admin"]:
        assert _status(client, path, role) == 200, (path, role)


def test_student_faculty_document_is_open_to_both(client):
    assert _status(client, "student_faculty.md", "student") == 200
    assert _status(client, "student_faculty.md", "faculty") == 200


def test_student_only_visible_to_students_and_admin_staff_not_plain_faculty(client):
    assert _status(client, "student_only.md", "student") == 200
    assert _status(client, "student_only.md", "admin") == 200       # admin_staff audience ⊇ student
    assert _status(client, "student_only.md", "faculty") == 403     # faculty_general audience excludes student


def test_faculty_only_visible_to_faculty_and_admin_staff(client):
    assert _status(client, "faculty_only.md", "faculty") == 200
    assert _status(client, "faculty_only.md", "admin") == 200


def test_authorisation_spelling_and_string_and_block_list_forms_are_honoured(client):
    assert _status(client, "british_spelling.md", "guest") == 403
    assert _status(client, "british_spelling.md", "student") == 200
    assert _status(client, "string_value.md", "guest") == 403
    assert _status(client, "string_value.md", "student") == 200
    assert _status(client, "block_list.md", "faculty") == 200


def test_bom_and_crlf_front_matter_is_parsed_the_way_ingestion_parses_it(client):
    assert _status(client, "crlf_bom_faculty.md", "guest") == 403
    assert _status(client, "crlf_bom_faculty.md", "faculty") == 200


@pytest.mark.parametrize("path", ["unterminated.md", "no_front_matter.md", "empty_value.md"])
def test_absent_or_incomplete_authorization_fails_closed(client, path):
    assert _status(client, path, "guest") == 403


def test_malformed_front_matter_fails_closed(client):
    # Ingestion can't index it either (yaml raises), so no legitimate citation points here.
    assert _status(client, "malformed.md", "guest") == 403
    assert _status(client, "malformed.md", "student") == 403


# ── Elevated bindings (resolve_effective_role) ──────────────────────────────

def test_senate_minutes_need_dean_academic_or_superadmin_not_plain_admin(client, monkeypatch):
    assert _status(client, "senate.md", "admin") == 403             # admin_staff audience lacks both
    for effective in ["superadmin", "dean_academic"]:
        monkeypatch.setattr(document_access, "resolve_effective_role", lambda identity, e=effective: e)
        assert _status(client, "senate.md", "faculty") == 200, effective


def test_an_unknown_effective_role_only_sees_public(client, monkeypatch):
    monkeypatch.setattr(document_access, "resolve_effective_role", lambda identity: "something_new")
    assert _status(client, "explicit_public.md", "faculty") == 200
    assert _status(client, "faculty_only.md", "faculty") == 403


# ── Everything that was already enforced still is ───────────────────────────

def test_requires_authentication(client):
    assert client.get("/documents/no_front_matter.md").status_code == 401


def test_path_traversal_is_still_rejected(client):
    assert _status(client, "../../etc/passwd.md", "student") in (400, 404)


def test_only_markdown_is_served(client):
    assert _status(client, "notes.txt", "student") == 400


def test_missing_document_is_404(client):
    assert _status(client, "nope.md", "student") == 404


def test_response_body_is_unchanged_for_an_authorized_reader(client):
    res = _get(client, "student_faculty.md", "student")
    assert res.status_code == 200
    assert "body" in res.text


def test_data_prefix_form_of_the_path_is_still_accepted(client):
    assert _status(client, "data/explicit_public.md", "guest") == 200
