"""Bundle building must fail closed before processing unlabelled documents."""
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pipeline.ingestion import build_retrieval_bundle as builder


@pytest.fixture
def build_source(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    process = Mock()
    monkeypatch.setitem(sys.modules, "process_corpus", SimpleNamespace(process_markdown_file=process))
    monkeypatch.setattr(builder, "seal", lambda output, manifest: manifest)

    def run(metadata, chunk_roles=None):
        (data / "policy.md").write_text("---\n" + json.dumps(metadata) + "\n---\nPolicy text.", encoding="utf-8")
        process.return_value = [{"chunk_id": "one", "document_id": "policy", "text": "Policy text.",
                                 "relative_path": "data/policy.md", "authorization": chunk_roles}]
        output = tmp_path / "bundle"
        builder.build(data, output)
        return json.loads((output / "metadata.json").read_text(encoding="utf-8"))
    return run, process, tmp_path / "bundle"


@pytest.mark.parametrize("metadata", [{}, {"authorization": None}, {"authorization": []},
    {"authorization": "unknown"}, {"authorization": [123]}, {"authorization": {"public": True}},
    {"authorization": ["public"], "authorisation": ["faculty"]}])
def test_invalid_source_never_becomes_public(build_source, metadata):
    run, process, output = build_source
    with pytest.raises(ValueError, match="ingestion errors"):
        run(metadata, ["superadmin"])
    process.assert_not_called()
    assert not (output / "metadata.json").exists()
    assert not (output / "manifest.json").exists()


@pytest.mark.parametrize("roles", [["faculty"], ["superadmin"], ["student", "faculty"], ["public"]])
def test_reviewed_source_authorization_is_preserved(build_source, roles):
    run, _, _ = build_source
    assert run({"authorization": roles}, roles)[0]["authorization"] == sorted(roles)


def test_chunk_restriction_is_not_overwritten_by_public_source(build_source):
    run, _, output = build_source
    with pytest.raises(ValueError, match="ingestion errors"):
        run({"authorization": ["public"]}, ["faculty"])
    assert not (output / "metadata.json").exists()


@pytest.mark.parametrize("access, classification, text, reject", [
    ("public", "", "Classification: confidential Page 1 of 5", True),
    ("guest", "", "Page footer\nClassification: “confidential”", True),
    ("public, faculty", "classification: Confidential", "Policy", True),
    ("faculty", "", "Classification: confidential", False),
    ("public", "", "Counselling conversations are confidential.", False),
])
def test_classification_checked_before_aliasing(tmp_path, access, classification, text, reject):
    for name, roles in [("policy", "faculty"), ("copy", access)]:
        (tmp_path / (name + ".md")).write_text(
            f"---\nurl: https://example.org/policy\nauthorization: [{roles}]\n{classification}\n---\n{text}\n",
            encoding="utf-8",
        )
    records, aliases, errors = builder.collect_canonical_sources(tmp_path)
    assert bool(errors) == reject
    if reject:
        assert "copy.md: ValueError: Confidential document" in errors[0]
        assert [r[1] for r in records] == ["policy.md"]
        assert "copy.md" not in aliases
