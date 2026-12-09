import json
import re
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from pipeline.ingestion import sync_incremental as sync
from pipeline.ingestion.build_retrieval_bundle import seal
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


def test_file_hash_only_backfill_reseals_utf8_bundle_without_reembedding(monkeypatch, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "sample.md").write_text("An indexed résumé", encoding="utf-8")
    metadata_file = tmp_path / "metadata.json"
    metadata_file.write_text(json.dumps([{
        "chunk_id": "id1",
        "relative_path": "data/sample.md",
        "alumni_name": "Élodie Example",
        "text": "An indexed résumé",
    }], ensure_ascii=False), encoding="utf-8")
    vectors = tmp_path / "embeddings.npy"
    np.save(vectors, np.ones((1, 2)))
    seal(tmp_path, {"errors": []}, corpus_version="existing-release")

    monkeypatch.setattr(sync, "DATA_DIR", data)
    monkeypatch.setattr(sync, "METADATA_FILE", metadata_file)
    monkeypatch.setattr(sync, "EMBEDDINGS_FILE", vectors)
    monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(tmp_path))
    connect = Mock(side_effect=AssertionError("Hash backfill cannot contact Pinecone"))
    monkeypatch.setattr(sync, "connect_for_ingestion", connect)
    monkeypatch.setattr(sync.requests, "post", Mock(side_effect=AssertionError("Hash backfill cannot embed")))

    sync.main()

    assert require_bundle()["corpus_version"] == "existing-release"
    assert json.loads(metadata_file.read_text(encoding="utf-8"))[0]["file_hash"]
    assert json.loads((tmp_path / "entity_index.json").read_text(encoding="utf-8"))["alumni_name"] == {
        "Élodie Example": ["id1"],
    }
    connect.assert_not_called()
