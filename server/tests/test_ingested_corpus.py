"""Check the committed canonical retrieval bundle and manifest without calling a provider."""

import hashlib
import json
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
VECTOR_STORE = ROOT / "server/rag/pipeline/vector_store"


def _source_file_hash(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _has_balanced_ocr_masks(text: str) -> bool:
    depth = 0
    blocks = 0
    for line in text.splitlines():
        marker = line.strip()
        if marker == "<!-- aura:unreadable-ocr -->":
            if depth != 0:
                return False
            depth = 1
        elif marker == "<!-- /aura:unreadable-ocr -->":
            if depth != 1:
                return False
            depth = 0
            blocks += 1
    return depth == 0 and blocks > 0


@pytest.fixture(scope="module")
def artifact():
    metadata = json.loads((VECTOR_STORE / "metadata.json").read_text(encoding="utf-8"))
    manifest = json.loads((VECTOR_STORE / "manifest.json").read_text(encoding="utf-8"))
    return metadata, manifest


def test_metadata_matches_sealed_manifest_and_render_version(artifact):
    metadata, manifest = artifact
    assert manifest["errors"] == []
    assert len(metadata) == manifest["chunk_count"] > 0
    fingerprint = json.dumps(manifest["sha256"], sort_keys=True).encode()
    assert manifest["corpus_version"] == hashlib.sha256(fingerprint).hexdigest()[:16]
    for name, expected_sha in manifest["sha256"].items():
        actual_sha = hashlib.sha256((VECTOR_STORE / name).read_bytes()).hexdigest()
        assert actual_sha == expected_sha, f"Checksum mismatch for {name}"
    config = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))
    values = {item["key"]: item["value"] for item in config["services"][0]["envVars"] if "value" in item}
    assert values["AURA_CORPUS_VERSION"] == manifest["corpus_version"]
    assert values["PINECONE_EMBED_MODEL"] == "llama-text-embed-v2"
    assert values["PINECONE_EMBED_DIMENSION"] == "768"


def test_manifest_coverage_and_file_hashes_match_canonical_sources(artifact):
    metadata, manifest = artifact
    coverage = manifest["coverage"]
    assert coverage
    assert sum(coverage.values()) == len(metadata)
    counts = Counter(chunk["relative_path"].removeprefix("data/") for chunk in metadata)
    assert dict(counts) == coverage
    source_texts = {}
    source_hashes = {}
    for rel_path in coverage:
        path = ROOT / "data" / rel_path
        assert path.is_file(), f"Missing canonical source: {rel_path}"
        text = path.read_text(encoding="utf-8")
        source_texts[f"data/{rel_path}"] = text
        source_hashes[f"data/{rel_path}"] = _source_file_hash(text)
    pending_files = (manifest.get("pending_incremental_sync") or {}).get("files") or {}
    for rel_path, record in pending_files.items():
        assert rel_path in source_hashes, f"Pending sync path missing from coverage: {rel_path}"
        assert record["indexed_file_hash"] != record["canonical_file_hash"]
        assert record["canonical_file_hash"] == source_hashes[rel_path]
        assert record.get("transform") == "ocr_mask_v1"
        assert _has_balanced_ocr_masks(source_texts[rel_path])
    for chunk in metadata:
        rel_path = chunk["relative_path"]
        if rel_path in pending_files:
            assert chunk["file_hash"] == pending_files[rel_path]["indexed_file_hash"]
        else:
            assert chunk["file_hash"] == source_hashes[rel_path]
    for alias_rel, canonical_rel in (manifest.get("aliases") or {}).items():
        assert canonical_rel in coverage, f"Alias target missing from coverage: {alias_rel} -> {canonical_rel}"
        assert (ROOT / "data" / alias_rel).is_file()


def test_chunk_ids_access_and_document_adjacency_are_complete(artifact):
    metadata, manifest = artifact
    ids = {chunk["chunk_id"] for chunk in metadata}
    assert len(ids) == len(metadata)
    documents = defaultdict(list)
    for chunk in metadata:
        assert chunk["authorization"] and all(isinstance(role, str) for role in chunk["authorization"])
        path = chunk["relative_path"]
        assert path.startswith("data/") and (ROOT / path).is_file()
        documents[path].append(chunk)
    assert len(documents) == len(manifest["coverage"])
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
