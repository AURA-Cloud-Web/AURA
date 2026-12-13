"""Stage a hosted retrieval bundle offline, or publish an already merged delta."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import time

import numpy as np

from ingestion_report import EMBEDDING_DIMENSION, EMBEDDING_MODEL, TOKEN_BUDGET
from pipeline.ingestion import sync_incremental as sync
from pipeline.ingestion.build_retrieval_bundle import collect_canonical_sources
from pipeline.ingestion.embeddings.generate_embeddings import _embedding_text, generate_pinecone_embeddings
from pipeline.retrieval.artifacts import require_bundle
from pipeline.retrieval.pinecone_client import PineconeIndexAdapter, _get


def by_id(path):
    rows = json.loads(path.read_text(encoding="utf-8"))
    result = {row["chunk_id"]: row for row in rows}
    if not rows or len(rows) != len(result) or not all(result):
        raise ValueError("Expected nonempty metadata with unique chunk IDs")
    return result


def delta(previous, current):
    changed = [row for key, row in current.items() if previous.get(key) != row]
    stale = sorted(previous.keys() - current.keys())
    texts = [_embedding_text(row) for row in changed]
    tokens = sum((len(text) + 3) // 4 for text in texts)
    print(f"Upsert {len(changed)}, retire {len(stale)}, estimated embedding tokens {tokens}")
    if tokens >= TOKEN_BUDGET:
        raise ValueError("Incremental embedding estimate exceeds the ingestion budget")
    return changed, stale, texts


def prepare():
    manifest = require_bundle()
    records, aliases, errors = collect_canonical_sources(sync.DATA_DIR)
    if errors:
        raise ValueError(f"Invalid sources: {errors[0]}")
    previous = by_id(sync.METADATA_FILE)
    sync.main(prepare_only=True)
    current = by_id(sync.METADATA_FILE)
    delta(previous, current)
    coverage = Counter(row["relative_path"].removeprefix("data/") for row in current.values())
    if set(coverage) != {record[1] for record in records}:
        raise ValueError("Generated metadata does not cover the canonical sources")
    path = sync.METADATA_FILE.with_name("manifest.json")
    updated = json.loads(path.read_text(encoding="utf-8"))
    if current == previous and aliases == manifest.get("aliases", {}):
        return
    updated.update(coverage=coverage, aliases=aliases)
    path.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")
    blueprint = Path("render.yaml")
    text = blueprint.read_text(encoding="utf-8")
    pattern = r'(key: AURA_CORPUS_VERSION\s+value: ")' + re.escape(manifest["corpus_version"]) + '"'
    text, count = re.subn(pattern, lambda m: m[1] + updated["corpus_version"] + '"', text)
    if count != 1:
        raise ValueError("Render version differs from the original bundle")
    blueprint.write_text(text, encoding="utf-8")


def remote_ids(index):
    return {_get(item, "id") for page in index.list(namespace="")
            for item in _get(page, "vectors")}


def publish(previous_path):
    require_bundle()
    current = by_id(sync.METADATA_FILE)
    previous = by_id(previous_path)
    changed, stale, texts = delta(previous, current)
    if not changed and not stale:
        return
    from pinecone import Pinecone

    pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
    description = pc.describe_index("aura")
    host = os.environ["PINECONE_INDEX_HOST"].removeprefix("https://").rstrip("/")
    expected_host = str(_get(description, "host") or "").removeprefix("https://").rstrip("/")
    if (not host or host != expected_host
            or _get(description, "dimension") != EMBEDDING_DIMENSION
            or _get(description, "metric") != "cosine"):
        raise ValueError("Expected the configured aura index with 768-dimensional cosine vectors")
    index = pc.index(host=host)
    # Permit partial retries, but never delete unknown records or treat an
    # unrelated index as an incrementally updatable copy of this bundle.
    existing = remote_ids(index)
    retained = current.keys() - {row["chunk_id"] for row in changed}
    if not existing or not retained <= existing or existing - previous.keys() - current.keys():
        raise ValueError("Remote IDs differ from the expected baseline. Reconcile before syncing.")
    adapter = PineconeIndexAdapter(index)
    if changed:
        vectors, model = generate_pinecone_embeddings(texts)
        if (model != "pinecone/" + EMBEDDING_MODEL or vectors.shape != (len(changed), EMBEDDING_DIMENSION)
                or not np.isfinite(vectors).all() or not vectors.any(axis=1).all()):
            raise ValueError("Unexpected embedding response")
        adapter.upsert_chunks([row["chunk_id"] for row in changed], vectors.tolist(), changed)
    if stale:
        adapter.delete_ids(stale)
    for _ in range(12):
        if (_get(index.describe_index_stats(), "total_vector_count") == len(current)
                and remote_ids(index) == current.keys()):
            return
        time.sleep(5)
    raise RuntimeError("Pinecone record set differs from the merged bundle")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish-from", type=Path, help="Previous metadata.json from the main push")
    args = parser.parse_args()
    os.environ.update(EMBEDDING_PROVIDER="pinecone", PINECONE_EMBED_MODEL=EMBEDDING_MODEL,
                      PINECONE_EMBED_DIMENSION=str(EMBEDDING_DIMENSION), AURA_HIERARCHICAL_CHUNK_IDS="true")
    if args.publish_from:
        publish(args.publish_from)
    else:
        prepare()
