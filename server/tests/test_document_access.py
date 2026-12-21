from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import api as production_api
from api import document_access
from api.auth import Identity, require_identity


@pytest.fixture
def documents(tmp_path, monkeypatch):
    monkeypatch.setattr(production_api, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(document_access, "resolve_effective_role", lambda identity: identity.role)
    app = FastAPI()
    app.get("/documents/{doc_path:path}")(production_api.get_document)
    return app, TestClient(app), tmp_path


def test_guest_cannot_read_faculty_document(documents):
    app, client, root = documents
    (root / "faculty.md").write_text('---\nauthorization: [faculty]\n---\nRestricted text')
    for role, expected in (("guest", 403), ("student", 403), ("faculty", 200)):
        app.dependency_overrides[require_identity] = lambda role=role: Identity("review", role)
        response = client.get("/documents/faculty.md")
        assert response.status_code == expected
        if expected == 403:
            assert "Restricted text" not in response.text


@pytest.mark.parametrize("content", ["No front matter", "---\nauthorization: []\n---\n", "---\nauthorization: [\n---\n"])
def test_missing_or_invalid_authorization_fails_closed(documents, content):
    app, client, root = documents
    (root / "invalid.md").write_text(content)
    app.dependency_overrides[require_identity] = lambda: Identity("GUEST", "guest")
    assert client.get("/documents/invalid.md").status_code == 403


def test_public_alias_and_path_containment(documents):
    app, client, root = documents
    (root / "public.md").write_text('---\nauthorization: [guest]\n---\nPublic')
    app.dependency_overrides[require_identity] = lambda: Identity("GUEST", "guest")
    assert client.get("/documents/public.md").status_code == 200
    assert client.get("/documents/%2e%2e/outside.md").status_code == 400


def test_student_download_requires_matching_academic_scope(documents, monkeypatch):
    app, client, root = documents
    (root / "programme.md").write_text('---\nauthorization: [student]\napplicability_scope: programme\nprogramme_id: BTech-ICT\n---\nProgramme content')
    app.dependency_overrides[require_identity] = lambda: Identity("S1", "student")
    for scope, expected in ((None, 403), (SimpleNamespace(document_is_eligible=lambda metadata: False), 403), (SimpleNamespace(document_is_eligible=lambda metadata: True), 200)):
        monkeypatch.setattr(document_access.AcademicScopeResolver, "resolve", lambda *args: SimpleNamespace(academic_scope=scope))
        assert client.get("/documents/programme.md").status_code == expected


def test_student_scope_does_not_restrict_documents_open_to_guests(documents, monkeypatch):
    app, client, root = documents
    (root / "open.md").write_text('---\nauthorization: [guest]\napplicability_scope: programme\nprogramme_id: BTech-ICT\n---\nOpen content')
    app.dependency_overrides[require_identity] = lambda: Identity("S1", "student")
    monkeypatch.setattr(document_access.AcademicScopeResolver, "resolve", lambda *args: SimpleNamespace(academic_scope=None))
    assert client.get("/documents/open.md").status_code == 200


@pytest.mark.parametrize("prefix", ["", "data/"])
def test_moved_source_uses_destination_authorization(documents, prefix):
    from pipeline.source_paths import source_moves

    app, client, root = documents
    old, new = next(iter(source_moves().items()))
    target = root / new
    target.parent.mkdir(parents=True)
    target.write_text('---\nauthorization: [faculty]\n---\nRestricted text')
    url = f"/documents/{prefix}{old}"
    app.dependency_overrides[require_identity] = lambda: Identity("guest", "guest")
    assert client.get(url).status_code == 403
    app.dependency_overrides[require_identity] = lambda: Identity("staff", "faculty")
    response = client.get(url)
    assert response.status_code == 200
    assert response.json()["path"] == new
