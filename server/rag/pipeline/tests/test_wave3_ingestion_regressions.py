import json
import re
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from pipeline.ingestion import sync_incremental as sync
from pipeline.ingestion.build_retrieval_bundle import seal, source_corpus_hash, source_file_hash
from pipeline.ingestion.embeddings.generate_embeddings import _embedding_text
from pipeline.retrieval.artifacts import require_bundle


@pytest.fixture
def local_tokenizer(monkeypatch):
    chunking = Path(__file__).resolve().parents[1] / "ingestion" / "chunking"
    monkeypatch.syspath_prepend(str(chunking))
    import chunker

    def tokenize(text, **kwargs):
        matches = list(re.finditer(r"\w+|[^\w\s]", text))
        result = {"input_ids": list(range(len(matches)))}
        if kwargs.get("return_offsets_mapping"):
            result["offset_mapping"] = [match.span() for match in matches]
        return result

    monkeypatch.setattr(chunker, "_tokenizer", tokenize)


def test_individual_alumni_files_keep_metadata_and_original_authorization(local_tokenizer):
    data = Path(__file__).resolve().parents[4] / "data"
    paths = [path for path in (data / "alumni").glob("alumni_*.md")
             if 'category: "Alumni Profile"' in path.read_text(encoding="utf-8")]
    assert len(paths) >= 76

    for path in paths:
        rows = sync.process_markdown_file(path)
        assert rows, path.name
        for row in rows:
            assert row["title"] == row["alumni_name"], path.name
            assert f"Document Title: {row['title']}" in row["text"], path.name
            assert 'category: "Alumni Profile"' not in row["text"], path.name
            assert row["authorization"] == ["superadmin"], path.name
            assert row["start_line"] >= 5, path.name


def test_provider_limit_includes_context_headers(local_tokenizer, monkeypatch, tmp_path):
    path = tmp_path / "data" / "academics" / "sample.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        '---\ntitle: "Sample"\nauthorization: [public]\n---\n# Policy\n\n'
        + "https://example.edu/a/b/c " * 100,
        encoding="utf-8",
    )
    monkeypatch.setenv("EMBEDDING_PROVIDER", "")
    local = sync.process_markdown_file(path)
    from process_corpus import _embed_token_len

    assert len(local) > 1
    assert all(_embed_token_len(row["text"]) <= 480 for row in local)
    assert all("Document Title: Sample" in row["text"] for row in local)

    monkeypatch.setenv("EMBEDDING_PROVIDER", "pinecone")
    hosted = sync.process_markdown_file(path)
    assert len(hosted) < len(local)
    assert all(_embed_token_len(row["text"]) <= 2048 for row in hosted)


def test_embedding_text_recognizes_title_after_long_faculty_header():
    text = f"Faculty Name: {'Example Person, ' * 24}\nDocument Title: Test policy\nH2: Requirements\nBody"
    assert _embedding_text({"title": "Test policy", "h2": "Requirements", "text": text}) == text
    assert _embedding_text({"h4": "A subsection", "text": "Body"}) == "Section: A subsection\nBody"


@pytest.mark.parametrize("labeled", [True, False])
def test_file_hash_only_backfill_reseals_utf8_bundle_without_reembedding(monkeypatch, tmp_path, labeled):
    data = tmp_path / "data"
    data.mkdir()
    source = "---\nauthorization: [public]\n---\nAn indexed résumé"
    if not labeled:
        source = "An indexed résumé"
    (data / "sample.md").write_text(source, encoding="utf-8")
    metadata_file = tmp_path / "metadata.json"
    metadata_file.write_text(json.dumps([{
        "chunk_id": "id1",
        "relative_path": "data/sample.md",
        "alumni_name": "Élodie Example",
        "authorization": ["public"],
        "text": "An indexed résumé",
    }], ensure_ascii=False), encoding="utf-8")
    vectors = tmp_path / "embeddings.npy"
    np.save(vectors, np.ones((1, 2)))
    source_digest = source_corpus_hash({"sample.md": source_file_hash(source)})
    seal(tmp_path, {"errors": [], "source_corpus_sha256": source_digest}, corpus_version="existing-release")

    monkeypatch.setattr(sync, "DATA_DIR", data)
    monkeypatch.setattr(sync, "METADATA_FILE", metadata_file)
    monkeypatch.setattr(sync, "EMBEDDINGS_FILE", vectors)
    monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(tmp_path))
    connect = Mock(side_effect=AssertionError("Hash backfill cannot contact Pinecone"))
    monkeypatch.setattr(sync, "connect_for_ingestion", connect)
    monkeypatch.setattr(sync.requests, "post", Mock(side_effect=AssertionError("Hash backfill cannot embed")))

    if not labeled:
        before = metadata_file.read_bytes()
        with pytest.raises(ValueError, match="invalid authorization"):
            sync.main()
        assert metadata_file.read_bytes() == before
        connect.assert_not_called()
        return

    sync.main()

    assert require_bundle()["corpus_version"] == "existing-release"
    assert json.loads(metadata_file.read_text(encoding="utf-8"))[0]["file_hash"]
    assert json.loads((tmp_path / "entity_index.json").read_text(encoding="utf-8"))["alumni_name"] == {
        "Élodie Example": ["id1"],
    }
    connect.assert_not_called()


@pytest.mark.parametrize("upload_fails", [False, True])
def test_hosted_refresh_rechunks_unverified_source_without_local_vectors(monkeypatch, tmp_path, upload_fails):
    data = tmp_path / "data"
    data.mkdir()
    updated_source = "---\nauthorization: [public]\n---\nUpdated policy"
    (data / "sample.md").write_text(updated_source, encoding="utf-8")
    metadata_file = tmp_path / "metadata.json"
    common = {"relative_path": "data/sample.md", "document_id": "doc", "authorization": ["public"]}
    old_rows = [{**common, "chunk_id": "keep", "text": "Heading"}, {**common, "chunk_id": "old", "text": "Old policy"}]
    metadata_file.write_text(json.dumps(old_rows), encoding="utf-8")
    old_digest = source_corpus_hash({"sample.md": source_file_hash("Old policy")})
    seal(tmp_path, {"errors": [], "source_corpus_sha256": old_digest}, corpus_version="old-version")

    monkeypatch.setattr(sync, "DATA_DIR", data)
    monkeypatch.setattr(sync, "METADATA_FILE", metadata_file)
    vectors_file = tmp_path / "embeddings.npy"
    monkeypatch.setattr(sync, "EMBEDDINGS_FILE", vectors_file)
    monkeypatch.setenv("EMBEDDING_PROVIDER", "pinecone")
    monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(tmp_path))
    chunk = Mock(return_value=[
        {**common, "chunk_id": "keep", "text": "Heading"},
        {**common, "chunk_id": "new", "text": "Updated policy"},
    ])
    monkeypatch.setattr(sync, "process_markdown_file", chunk)
    monkeypatch.setattr(sync, "generate_embeddings", Mock(return_value=(np.ones((2, 2)), "pinecone/test")))
    index = Mock()
    if upload_fails:
        index.upsert_chunks.side_effect = RuntimeError("upload failed")
    monkeypatch.setattr(sync, "connect_for_ingestion", Mock(return_value=index))

    if upload_fails:
        with pytest.raises(RuntimeError, match="upload failed"):
            sync.main()
        index.delete_ids.assert_not_called()
        assert json.loads(metadata_file.read_text(encoding="utf-8")) == old_rows
        assert require_bundle()["corpus_version"] == "old-version"
        return

    sync.main()

    chunk.assert_called_once_with(data / "sample.md")
    assert [call[0] for call in index.method_calls] == ["upsert_chunks", "delete_ids"]
    index.delete_ids.assert_called_once_with(["old"])
    stored = json.loads(metadata_file.read_text(encoding="utf-8"))
    assert [c["text"] for c in stored] == ["Heading", "Updated policy"]
    assert {c["file_hash"] for c in stored} == {source_file_hash(updated_source)}
    assert require_bundle()["source_corpus_sha256"] != old_digest
    assert not vectors_file.exists()


def test_nested_course_offerings_reach_chunks(local_tokenizer, tmp_path):
    from pipeline.ingestion.build_retrieval_bundle import collect_canonical_sources
    from process_corpus import process_markdown_file

    data = tmp_path / "data"
    for year, latest in [("2026-27", True), ("2025-26", False), (None, False)]:
        folder = data / "academics" / "course policies" / "winter" / (year or "undated")
        folder.mkdir(parents=True)
        (folder / "DS611.md").write_text(
            f"""---
title: Numerical Optimization
course_code: DS611
category: Academics - Course Policies
semester: Winter
academic_year: {year or 'null'}
is_latest: {str(latest).lower()}
scraped_date: "2027-01-02"
authorization: ["student", "faculty"]
---
# DS611
## Evaluation / Grading Scheme
The final assessment includes a written exam and a practical assignment.
""", encoding="utf-8")
    records, _, errors = collect_canonical_sources(data)
    assert not errors and len(records) == 3
    for path, _, _, meta, _ in records:
        chunks = process_markdown_file(path)
        assert chunks
        for chunk in chunks:
            assert chunk["is_latest"] is meta["is_latest"]
            assert chunk.get("academic_year") == meta["academic_year"]
            assert chunk.get("document_year") != 2027
            assert chunk["subclusters"] == ["course policies", "winter", path.parent.name]
            assert chunk["authorization"] == ["student", "faculty"]
