"""Read-only corpus audit does not confuse provenance with access permission."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("audit_corpus", ROOT / "scripts/audit_corpus.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def test_parser_reports_malformed_yaml_and_preserves_body():
    metadata, body, error = audit.parse_document('---\ntitle: "broken\n---\nPrivate policy')
    assert metadata == {} and error == "malformed_yaml" and body == "Private policy"
    assert audit.parse_document("# No metadata")[2] == "missing_frontmatter"


def test_authorization_aliases_and_conflicts():
    assert audit.authorization({"authorisation": ["guest"]}) == ["public"]
    assert audit.authorization({"authorization": ["faculty", "admin"]}) == ["admin_staff", "faculty"]
    for metadata in ({"authorization": []}, {"authorization": 1}, {"authorization": ["unknown"]},
                     {"authorization": ["public"], "authorisation": ["faculty"]}):
        with pytest.raises(ValueError):
            audit.authorization(metadata)


def test_source_groups_preserve_distinct_fragments_and_versions():
    assert audit.source_key("https://www.daiict.ac.in/index.ph%70/nirf/") == audit.source_key("http://daiict.ac.in/index.php/nirf")
    assert audit.source_key("https://daiict.ac.in/") is None
    assert audit.source_key("https://daiict.ac.in/p#one") != audit.source_key("https://daiict.ac.in/p#two")
    assert audit.source_key("https://daiict.ac.in/p?year=2024") != audit.source_key("https://daiict.ac.in/p?year=2025")


def test_audit_finds_unlabelled_copy_of_restricted_document_without_modifying_files(tmp_path):
    one = tmp_path / "restricted.md"
    two = tmp_path / "unlabelled.md"
    one.write_text('---\nauthorization: [faculty]\nurl: https://daiict.ac.in/policy\n---\nSame body')
    two.write_text('---\nurl: https://daiict.ac.in/policy\n---\nSame  body')
    before = {p.name: p.read_bytes() for p in (one, two)}
    report = audit.audit(tmp_path)
    assert report["summary"]["documents"] == 2
    assert report["summary"]["duplicate_body_groups"] == 1
    assert report["summary"]["issues"] == {"missing_authorization": 1}
    assert report["issues"][0]["path"] == "unlabelled.md"
    assert {p.name: p.read_bytes() for p in (one, two)} == before
    assert report == audit.audit(tmp_path)
