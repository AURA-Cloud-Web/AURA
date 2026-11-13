"""Describe the verified, unchanged Phase 2 artifacts; never re-embed or upload."""
import argparse
import hashlib
import json
from pathlib import Path


def prepare(directory, proof_path):
    proof = json.loads(proof_path.read_text(encoding="utf-8"))
    chunks = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    count = len(chunks)
    if (not count or proof.get("errors") or proof.get("chunks") != count
            or proof.get("pinecone_count") != count or proof.get("vector_writes") != count
            or proof.get("embedding_model") != "llama-text-embed-v2"
            or proof.get("embedding_dimension") != 768 or proof.get("corpus_version") != "1"):
        raise ValueError("Artifacts require the verified Phase 2 ingestion proof")
    digest = hashlib.sha256(b"[")
    ids = set()
    for index, chunk in enumerate(chunks):
        if (chunk.get("embedding_model") != "pinecone/llama-text-embed-v2"
                or chunk.get("corpus_version") != "1" or not chunk.get("authorization")
                or not chunk.get("chunk_id") or chunk["chunk_id"] in ids):
            raise ValueError("Chunk identity, access or embedding contract mismatch")
        ids.add(chunk["chunk_id"])
        if index:
            digest.update(b", ")
        original = {key: value for key, value in chunk.items() if key not in {"embedding_model", "corpus_version"}}
        digest.update(json.dumps(original, ensure_ascii=False).encode())
    digest.update(b"]")
    if digest.hexdigest() != proof.get("chunks_sha256"):
        raise ValueError("Chunks differ from the uploaded snapshot")
    entities = json.loads((directory / "entity_index.json").read_text(encoding="utf-8"))
    if any(not refs or not set(refs) <= ids for mapping in entities.values() for refs in mapping.values()):
        raise ValueError("Entity index references unknown chunks")
    hashes = {}
    for name in ("metadata.json", "entity_index.json"):
        with (directory / name).open("rb") as handle:
            hashes[name] = hashlib.file_digest(handle, "sha256").hexdigest()
    manifest = {"sha256": hashes, "chunk_count": count, "corpus_version": "1",
                "embedding_model": proof["embedding_model"], "embedding_dimension": 768,
                "source_corpus_sha256": proof["corpus_sha256"], "chunks_sha256": proof["chunks_sha256"],
                "verification": "Matches saved ingestion proof; no new remote-index query"}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("proof", type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.directory, args.proof)))
