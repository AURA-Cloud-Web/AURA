"""Check the committed hosted-ingestion artifacts without calling a provider."""

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
VECTOR_STORE = ROOT / "server/rag/pipeline/vector_store"


@pytest.fixture(scope="module")
def artifact():
    metadata = json.loads((VECTOR_STORE / "metadata.json").read_text(encoding="utf-8"))
    proof = json.loads((ROOT / "reports/phase2/ingestion-result.json").read_text(encoding="utf-8"))
    return metadata, proof


def test_metadata_matches_verified_upload_and_launch_version(artifact):
    metadata, proof = artifact
    assert len(metadata) == proof["pinecone_count"] == proof["chunks"] > 0
    assert proof["embedding_calls"] > 0
    assert proof["vector_writes"] == len(metadata)
    assert proof["embedding_model"] == "llama-text-embed-v2"
    assert proof["embedding_dimension"] == 768
    assert proof["corpus_version"] == "1"
    assert proof["errors"] == []
    config = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))
    values = {item["key"]: item["value"] for item in config["services"][0]["envVars"] if "value" in item}
    assert values["AURA_CORPUS_VERSION"] == proof["corpus_version"]
    assert all(chunk["corpus_version"] == "1" and chunk["embedding_model"] == "pinecone/llama-text-embed-v2"
               for chunk in metadata)


def test_uploaded_chunks_match_the_reviewed_dry_run_snapshot(artifact):
    metadata, proof = artifact
    # Hash the original pre-stamp JSON one record at a time to keep this check light.
    digest = hashlib.sha256(b"[")
    for index, chunk in enumerate(metadata):
        if index:
            digest.update(b", ")
        original = {key: value for key, value in chunk.items() if key not in {"embedding_model", "corpus_version"}}
        digest.update(json.dumps(original, ensure_ascii=False).encode())
    digest.update(b"]")
    assert digest.hexdigest() == proof["chunks_sha256"]


def test_source_corpus_has_not_changed_since_ingestion(artifact):
    _, proof = artifact
    digest = hashlib.sha256()
    data = ROOT / "data"
    paths = sorted(data.rglob("*.md"), key=lambda path: path.relative_to(data).parts)
    for path in paths:
        # GitHub checks out LF; Windows checkouts may use CRLF for the same blobs.
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(f"{path.relative_to(data).as_posix()}\0{hashlib.sha256(raw).hexdigest()}\n".encode())
    assert len(paths) == proof["source_documents"]
    assert digest.hexdigest() == proof["corpus_sha256"]


def test_chunk_ids_access_and_document_adjacency_are_complete(artifact):
    metadata, proof = artifact
    ids = {chunk["chunk_id"] for chunk in metadata}
    assert len(ids) == len(metadata)
    documents = defaultdict(list)
    for chunk in metadata:
        assert chunk["authorization"] and all(isinstance(role, str) for role in chunk["authorization"])
        path = chunk["relative_path"]
        assert path.startswith("data/") and (ROOT / path).is_file()
        documents[path].append(chunk)
    assert len(documents) == proof["source_documents"]
    for chunks in documents.values():
        assert [chunk["chunk_index"] for chunk in chunks] == list(range(len(chunks)))
        assert all(chunk["total_chunks"] == len(chunks) for chunk in chunks)
        assert len({chunk["document_id"] for chunk in chunks}) == 1
    entity_index = json.loads((VECTOR_STORE / "entity_index.json").read_text(encoding="utf-8"))
    assert entity_index["faculty_name"]
    for mapping in entity_index.values():
        for references in mapping.values():
            assert references and set(references) <= ids


def test_embeddings_array_is_not_committed():
    tracked = subprocess.check_output(["git", "ls-files", "--", "server/rag/pipeline/vector_store/*.npy"], cwd=ROOT)
    assert not tracked.strip()
