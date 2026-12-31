"""Stage a hosted retrieval bundle offline, or publish an already merged delta."""

import argparse
from collections import Counter
import hashlib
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

# Embed five batches of 96 passages per step.
STEP = 480
# Pinecone sends fetch IDs in the URL. 96 UUIDs keep the query under 4 KiB.
FETCH_STEP = 96


def by_id(path):
    rows = json.loads(path.read_text(encoding="utf-8"))
    result = {row["chunk_id"]: row for row in rows}
    if not rows or len(rows) != len(result) or not all(result):
        raise ValueError("Expected nonempty metadata with unique chunk IDs")
    return result


def embedding_texts(changed, stale, relabelled=0, within_budget=True):
    texts = [_embedding_text(row) for row in changed]
    tokens = sum((len(text) + 3) // 4 for text in texts)
    print(f"Embed {len(changed)}, relabel {relabelled}, retire {len(stale)}, estimated embedding tokens {tokens}")
    if within_budget and tokens >= TOKEN_BUDGET:
        raise ValueError("Incremental embedding estimate exceeds the ingestion budget")
    return texts


def _fingerprint(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True).encode()).digest()


def earlier_rows(paths):
    """Two maps over the passages of the earlier versions: the fingerprint of the row, and the
    text its vector was made from. None where the versions disagree."""
    known, texts = {}, {}
    for path in paths:
        for key, row in by_id(path).items():
            for seen, value in ((known, _fingerprint(row)), (texts, _embedding_text(row))):
                seen[key] = value if seen.get(key, value) == value else None
    return known, texts


def in_steps(rows, size):
    return (rows[start:start + size] for start in range(0, len(rows), size))


def relabel(index, adapter, rows):
    """Give passages whose text is the same their new labels. Their vectors are read back, not made again."""
    for step in in_steps(rows, FETCH_STEP):
        ids = [row["chunk_id"] for row in step]
        stored = _get(index.fetch(ids=ids, namespace=""), "vectors")
        adapter.upsert_chunks(ids, [_get(stored[key], "values") for key in ids], step)


def embed(adapter, rows, texts):
    """Each step is stored before the next one is embedded, so a stop loses one step at most."""
    for step, step_texts in zip(in_steps(rows, STEP), in_steps(texts, STEP)):
        vectors, model = generate_pinecone_embeddings(step_texts)
        if (model != "pinecone/" + EMBEDDING_MODEL or vectors.shape != (len(step), EMBEDDING_DIMENSION)
                or not np.isfinite(vectors).all() or not vectors.any(axis=1).all()):
            raise ValueError("Unexpected embedding response")
        adapter.upsert_chunks([row["chunk_id"] for row in step], vectors.tolist(), step)


def prepare():
    manifest = require_bundle()
    records, aliases, errors = collect_canonical_sources(sync.DATA_DIR)
    if errors:
        raise ValueError(f"Invalid sources: {errors[0]}")
    previous = by_id(sync.METADATA_FILE)
    sync.main(prepare_only=True)
    current = by_id(sync.METADATA_FILE)
    embedding_texts([row for key, row in current.items() if previous.get(key) != row], previous.keys() - current.keys())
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


def publish(previous_paths, rebuild=False):
    """Bring Pinecone to the merged bundle from any of the earlier versions, also after a failed upload.

    With rebuild, from an empty index, or from what an earlier run of the rebuild stored. That can
    take more than a month's free tokens. When they run out, run it again the next month.
    """
    require_bundle()
    current = by_id(sync.METADATA_FILE)
    known, known_texts = earlier_rows(previous_paths)
    fingerprints = {key: _fingerprint(row) for key, row in current.items()}
    if known == fingerprints and not rebuild:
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
    existing = remote_ids(index)
    expected = {key for key in current if key in known}
    # Any mixture of the earlier versions and this one is a stopped upload, and can be finished.
    # Never delete unknown records or treat an unrelated index as a copy of this bundle.
    unknown = existing - known.keys() - current.keys()
    if unknown or not rebuild and (not existing or 2 * len(expected & existing) < len(expected)):
        raise ValueError("Remote IDs differ from the expected baseline. Reconcile before syncing.")
    # A passage that only this bundle has can be there from an earlier attempt of the same bundle.
    changed = [row for key, row in current.items()
               if key not in existing or known.get(key, fingerprints[key]) != fingerprints[key]]
    relabelled = [row for row in changed if row["chunk_id"] in existing
                  and known_texts.get(row["chunk_id"]) == _embedding_text(row)]
    same = {row["chunk_id"] for row in relabelled}
    changed = [row for row in changed if row["chunk_id"] not in same]
    stale = sorted(existing - current.keys())
    texts = embedding_texts(changed, stale, len(relabelled), within_budget=not rebuild)
    adapter = PineconeIndexAdapter(index)
    relabel(index, adapter, relabelled)
    embed(adapter, changed, texts)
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
    parser.add_argument("--publish-from", type=Path, nargs="+", metavar="METADATA",
                        help="Earlier metadata.json files that Pinecone may hold, oldest first")
    parser.add_argument("--rebuild", action="store_true",
                        help="Fill an empty index with the committed bundle, or go on with a rebuild that stopped")
    args = parser.parse_args()
    os.environ.update(EMBEDDING_PROVIDER="pinecone", PINECONE_EMBED_MODEL=EMBEDDING_MODEL,
                      PINECONE_EMBED_DIMENSION=str(EMBEDDING_DIMENSION), AURA_HIERARCHICAL_CHUNK_IDS="true")
    if args.publish_from or args.rebuild:
        publish(args.publish_from or [], rebuild=args.rebuild)
    else:
        prepare()
