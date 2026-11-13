"""Reusing existing embeddings requires the exact saved chunk snapshot."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("prepare_manifest", ROOT / "scripts/prepare_retrieval_manifest.py")
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


@pytest.fixture
def artifacts(tmp_path):
    original = [{"chunk_id": "one", "text": "A public fact", "authorization": ["public"]}]
    digest = hashlib.sha256(json.dumps(original, ensure_ascii=False).encode()).hexdigest()
    chunks = [{**row, "embedding_model": "pinecone/llama-text-embed-v2", "corpus_version": "1"} for row in original]
    (tmp_path / "metadata.json").write_text(json.dumps(chunks), encoding="utf-8")
    (tmp_path / "entity_index.json").write_text(json.dumps({"faculty_name": {"Example": ["one"]}}))
    proof = {"chunks": 1, "pinecone_count": 1, "vector_writes": 1, "errors": [], "corpus_version": "1",
             "embedding_model": "llama-text-embed-v2", "embedding_dimension": 768,
             "corpus_sha256": "source-proof", "chunks_sha256": digest}
    proof_path = tmp_path / "ingestion.json"
    proof_path.write_text(json.dumps(proof))
    return tmp_path, proof_path


def test_manifest_does_not_rewrite_artifacts_and_uses_streaming_hashes(artifacts, monkeypatch):
    from pipeline.retrieval.artifacts import require_bundle
    root, proof = artifacts
    before = {name: (root / name).read_bytes() for name in ("metadata.json", "entity_index.json")}
    manifest = script.prepare(root, proof)
    assert all((root / name).read_bytes() == value for name, value in before.items())
    monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(root))
    monkeypatch.setattr(Path, "read_bytes", lambda *a: pytest.fail("Do not allocate a whole artifact byte buffer"))
    assert require_bundle() == manifest


@pytest.mark.parametrize("change", ["text", "model", "count", "entity"])
def test_mismatched_artifacts_cannot_be_sealed(artifacts, change):
    root, proof = artifacts
    if change == "count":
        data = json.loads(proof.read_text())
        data["pinecone_count"] = 2
        proof.write_text(json.dumps(data))
    elif change == "entity":
        (root / "entity_index.json").write_text(json.dumps({"faculty_name": {"Example": ["missing"]}}))
    else:
        path = root / "metadata.json"
        data = json.loads(path.read_text())
        data[0]["text" if change == "text" else "embedding_model"] = "changed"
        path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        script.prepare(root, proof)
    assert not (root / "manifest.json").exists()
