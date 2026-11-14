import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def access(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("normalize_access", ROOT / "scripts/normalize_corpus_authorization.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def policy():
    return json.loads((ROOT / "reports/phase2/access-policy.json").read_text())


@pytest.mark.parametrize("url, roles", [
    ("https://www.daiict.ac.in/about-us", ["public"]),
    ("https://intranet.daiict.ac.in/policy.pdf", ["faculty", "student"]),
    ("https://ecampus.daiict.ac.in/course", ["faculty", "student"]),
    ("https://www.daiict.ac.in/", ["superadmin"]),
    ("file.pdf", ["superadmin"]), (None, ["superadmin"]),
    ("https://docs.google.com/private", ["superadmin"]),
])
def test_policy_keeps_ambiguous_sources_restricted(access, policy, url, roles):
    assert access.decide({"url": url}, policy)[0] == roles
    assert access.decide({"url": url, "authorization": ["faculty"]}, policy) == (["faculty"], "preserve_existing")


@pytest.mark.parametrize("content", [
    "# Body\r\nOriginal words.\r\n",
    '\ufeff---\r\ntitle: "Policy"\r\nauthorisation:\r\n  - guest\r\n---\r\n# Original\r\nText.\r\n',
    '---\ntitle: Policy\nauthorization: guest # note\n---\nBody\n',
    '---\nauthorization:\n  - guest\ntitle: Policy\n---\nBody\n',
])
def test_header_edit_preserves_body_and_is_idempotent(access, content):
    body = access.parse_document(content)[1]
    updated = access.update_header(content, ["public"])
    assert access.parse_document(updated)[1] == body
    assert access.authorization(access.parse_document(updated)[0]) == ["public"]
    assert access.update_header(updated, ["public"]) == updated


def test_normalization_dry_run_and_apply_preserve_restricted_content(access, policy, tmp_path):
    path = tmp_path / "faculty.md"
    original = b'---\nauthorization: [faculty]\nurl: https://www.daiict.ac.in/policy\n---\nPrivate body\n'
    path.write_bytes(original)
    preview = access.normalize(tmp_path, policy)
    assert path.read_bytes() == original
    assert preview["decisions"] == {"preserve_existing": 1}
    access.normalize(tmp_path, policy, apply=True)
    assert access.parse_document(path.read_text())[1] == "Private body\n"
    assert access.normalize(tmp_path, policy)["changed_documents"] == 0


def test_invalid_frontmatter_blocks_authorization_assignment(access, policy, tmp_path):
    good = tmp_path / "a.md"
    original = b"# Original body\n"
    good.write_bytes(original)
    path = tmp_path / "broken.md"
    path.write_text('---\ntitle: "unfinished\n---\nBody')
    with pytest.raises(ValueError, match="Invalid front matter"):
        access.normalize(tmp_path, policy, apply=True)
    assert good.read_bytes() == original
