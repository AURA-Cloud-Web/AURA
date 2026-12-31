import os
import sys
import json
import logging
from pathlib import Path
import numpy as np
import requests
from dotenv import load_dotenv
import hashlib

logging.basicConfig(level=logging.INFO, format="%(levelname)s — %(message)s")
logger = logging.getLogger(__name__)

# Setup directories
INGESTION_DIR = Path(__file__).resolve().parent
if __package__ in (None, ""):
    sys.path.append(str(INGESTION_DIR.parents[1]))  # standalone CLI pipeline imports

from pipeline.ingestion.build_entity_index import build_entity_index
from pipeline.ingestion.build_retrieval_bundle import (
    CANONICAL_SOURCE_ALIASES,
    collect_canonical_sources,
    chunking_fingerprint,
    deduplicate_chunks,
    source_corpus_hash,
    source_file_hash,
    source_roles,
)
from pipeline.ingestion.build_retrieval_bundle import seal as seal_retrieval_bundle
from pipeline.ingestion.chunking.chunk_quality import annotate_duplicate_chunks, compute_content_hash
from pipeline.ingestion.chunking.parser import extract_frontmatter
from pipeline.retrieval.pinecone_client import connect_for_ingestion, embedding_provider
from pipeline.ingestion.embeddings.generate_embeddings import _embedding_text, generate_embeddings

DATA_DIR = INGESTION_DIR.parent.parent.parent.parent / "data"
VECTOR_STORE_DIR = INGESTION_DIR.parent / "vector_store"
METADATA_FILE = VECTOR_STORE_DIR / "metadata.json"
EMBEDDINGS_FILE = VECTOR_STORE_DIR / "embeddings.npy"
ENTITY_INDEX_FILE = VECTOR_STORE_DIR / "entity_index.json"


def process_markdown_file(file_path):
    # Chunking needs the offline ingestion tokenizer, not the lite API image.
    # Defer its import so inspecting an unchanged index needs no local models.
    chunking_dir = str(INGESTION_DIR / "chunking")
    if chunking_dir not in sys.path:
        sys.path.append(chunking_dir)
    from process_corpus import process_markdown_file as process
    return process(file_path)


def _write_metadata_and_refresh_index(metadata, manifest, source_digest, *, content_changed=False):
    METADATA_FILE.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8", newline="\n")
    if manifest is not None:
        manifest["source_corpus_sha256"] = source_digest
        if content_changed:
            # The previous upload proof describes the older snapshot.
            for field in ("chunks_sha256", "verification", "corpus_sha256"):
                manifest.pop(field, None)
        version = None if content_changed else manifest.get("corpus_version")
        seal_retrieval_bundle(METADATA_FILE.parent, manifest, corpus_version=version)
    else:
        build_entity_index(METADATA_FILE, ENTITY_INDEX_FILE)


def repair_duplicate_links(rows):
    """Repair orphaned duplicate IDs in the staged snapshot after removals."""
    ids = {row["chunk_id"] for row in rows}
    broken = [row for row in rows if row.get("duplicate_of_chunk_id")
              and row["duplicate_of_chunk_id"] not in ids]
    if not broken:
        return
    originals = {}
    for row in rows:
        if not row.get("is_duplicate"):
            originals.setdefault(compute_content_hash(row.get("text", "")), row["chunk_id"])
    for row in broken:
        target = originals.setdefault(compute_content_hash(row.get("text", "")), row["chunk_id"])
        row["is_duplicate"] = target != row["chunk_id"]
        if row["is_duplicate"]:
            row["duplicate_of_chunk_id"] = target
        else:
            row.pop("duplicate_of_chunk_id", None)


def main(*, prepare_only=False):
    load_dotenv()

    hosted = embedding_provider() == "pinecone"
    keep_local_embeddings = EMBEDDINGS_FILE.is_file()
    if prepare_only and (not hosted or keep_local_embeddings):
        raise ValueError("Offline preparation requires a hosted bundle without local vectors")
    if not METADATA_FILE.is_file() or (not hosted and not keep_local_embeddings):
        logger.error("Index metadata or the required local embeddings are missing. Install a base retrieval bundle first.")
        sys.exit(1)

    logger.info("Loading existing metadata...")
    metadata_bytes = METADATA_FILE.read_bytes()
    metadata = json.loads(metadata_bytes)
    manifest_path = METADATA_FILE.with_name("manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
    if manifest and hashlib.sha256(metadata_bytes).hexdigest() != manifest["sha256"]["metadata.json"]:
        raise ValueError("Incremental metadata does not match the installed manifest")

    # Helper to convert paths to a canonical format relative to DATA_DIR
    def get_canonical_path(path_str):
        path = Path(path_str)
        if path.is_relative_to(DATA_DIR):
            return path.relative_to(DATA_DIR).as_posix().lower()
        path_str = str(path_str).replace("\\", "/").lower()
        if path_str.startswith("data/"):
            return path_str.removeprefix("data/")
        return path_str.rsplit("/data/", 1)[-1]

    logger.info("Scanning directory: %s", DATA_DIR)
    all_source_files = sorted(DATA_DIR.rglob("*.md"), key=lambda p: ("_v2" in p.stem, str(p)))
    if not all_source_files:
        raise ValueError(f"No Markdown sources found in {DATA_DIR}")
    canonical_records, _aliases, errors = collect_canonical_sources(DATA_DIR)
    if errors:
        raise ValueError(f"Refusing incremental sync with invalid sources: {errors[0]}")
    md_files = [record[0] for record in canonical_records]

    current_file_hashes, legacy_file_hashes, relative_hashes = {}, {}, {}
    for f in all_source_files:
        content = f.read_text(encoding="utf-8")
        canonical_path = get_canonical_path(f)
        file_hash = source_file_hash(content)
        current_file_hashes[canonical_path] = file_hash
        legacy_file_hashes[canonical_path] = hashlib.md5(
            content.encode("utf-8"), usedforsecurity=False,
        ).hexdigest()
        relative_hashes[f.relative_to(DATA_DIR).as_posix()] = file_hash
    source_digest = source_corpus_hash(relative_hashes)
    indexed = manifest or {}
    fingerprint = chunking_fingerprint(DATA_DIR)
    # Old bundles lack proof of which splitter produced them. Rebuild once
    # during offline preparation before comparing the resulting passage IDs.
    rechunk = manifest is not None and manifest.get("chunking_sha256") != fingerprint
    if manifest is not None:
        manifest["chunking_sha256"] = fingerprint
    matches_indexed_corpus = source_digest == (indexed.get("source_corpus_sha256") or indexed.get("corpus_sha256"))

    # Backfill missing fingerprints only when the whole source tree matches
    # the proof for this exact metadata snapshot.
    metadata_updated = False
    existing_file_hashes = {}
    for chunk in metadata:
        path = chunk.get("relative_path") or chunk.get("path")
        if not path:
            continue
        canonical_path = get_canonical_path(path)
        prior_hash = chunk.get("file_hash")
        if matches_indexed_corpus and not prior_hash and canonical_path in current_file_hashes:
            prior_hash = current_file_hashes[canonical_path]
            chunk["file_hash"] = prior_hash
            metadata_updated = True
        existing_file_hashes.setdefault(canonical_path, set()).add(prior_hash)

    logger.info("Found %d chunks representing %d unique files in current index.", len(metadata), len(existing_file_hashes))

    new_files = []
    updated_files = []

    # 4. Check each file for changes
    for f in md_files:
        canonical_path = get_canonical_path(f)
        current_hash = current_file_hashes.get(canonical_path)
        if not current_hash:
            continue

        if canonical_path not in existing_file_hashes:
            # Completely new file
            new_files.append(f)
        elif rechunk or not existing_file_hashes[canonical_path] <= {current_hash, legacy_file_hashes[canonical_path]}:
            if rechunk and hosted and not prepare_only and existing_file_hashes[canonical_path] <= {current_hash, legacy_file_hashes[canonical_path]}:
                raise ValueError("Shared chunking inputs changed. Stage the bundle with scripts/incremental_bundle.py before publishing.")
            # Changed files and files with unproven fingerprints must be rechunked.
            updated_files.append((f, canonical_path))

    # 5. Check for deleted files (exist in index but no longer on disk)
    current_canonical_paths = {get_canonical_path(f) for f in md_files}
    deleted_path_to_doc_id = {}
    for chunk in metadata:
        path = chunk.get("relative_path") or chunk.get("path")
        if path:
            canonical_path = get_canonical_path(path)
            if canonical_path not in current_canonical_paths:
                deleted_path_to_doc_id[canonical_path] = chunk.get("document_id")

    deleted_files = list(deleted_path_to_doc_id.keys())

    # Combine both lists as files that need processing
    files_to_process = new_files + [f for f, _ in updated_files]

    if not files_to_process and not deleted_files:
        if metadata_updated:
            _write_metadata_and_refresh_index(metadata, manifest, source_digest)
        logger.info("No new, modified, or deleted markdown files found. Database is up to date!")
        return

    if new_files:
        logger.info("Found %d new files to process:", len(new_files))
        for f in new_files:
            logger.info("  - [NEW] %s", f.relative_to(DATA_DIR))
            
    if updated_files:
        logger.info("Found %d modified files to update:", len(updated_files))
        for f, _ in updated_files:
            logger.info("  - [MODIFIED] %s", f.relative_to(DATA_DIR))

    if deleted_files:
        logger.info("Found %d deleted files to remove:", len(deleted_files))
        for f in deleted_files:
            logger.info("  - [DELETED] %s", f)

    # 1. Chunk only modified/new files
    new_chunks = []
    for md_file in files_to_process:
        try:
            chunks = process_markdown_file(md_file)
            if not chunks:
                raise ValueError("Source generated no chunks")
            raw = md_file.read_text(encoding="utf-8")
            file_hash = current_file_hashes.get(get_canonical_path(md_file))
            if source_file_hash(raw) != file_hash:
                raise ValueError("Source changed during chunking; run the refresh again")
            frontmatter, _ = extract_frontmatter(raw)
            roles = source_roles(frontmatter)
            for chunk in chunks:
                if source_roles(chunk) != roles:
                    raise ValueError("Chunk authorization differs from source")
                chunk["authorization"] = roles
                chunk["file_hash"] = file_hash
            new_chunks.extend(chunks)
            logger.info("Processed %s -> %d chunks", md_file.name, len(chunks))
        except Exception as exc:
            raise RuntimeError(f"Failed to chunk {md_file}") from exc

    new_chunks, removed = deduplicate_chunks(new_chunks)
    if removed:
        logger.info("Removed %d duplicate chunk IDs before embedding.", removed)

    files_to_remove = {path for _, path in updated_files} | set(deleted_files)
    # 1b. Duplicate detection (Fix #10) — check new/modified chunks against
    # content already in the index, not just against each other. Flags
    # `duplicate_of_chunk_id` for retrieval-time use; does not skip
    # embedding the duplicate (see chunk_quality.py scope note) — the
    # embeddings.npy/metadata.json row-alignment invariant below is too
    # sensitive to change without real test data.
    if new_chunks:
        existing_hashes = {}
        for chunk in metadata:
            # A replacement must not point to a duplicate ID retired by this refresh.
            path = chunk.get("relative_path") or chunk.get("path")
            if path and get_canonical_path(path) in files_to_remove:
                continue
            content_hash = compute_content_hash(chunk.get("text", ""))
            existing_hashes.setdefault(content_hash, chunk.get("chunk_id"))
        new_chunks, duplicate_count = annotate_duplicate_chunks(new_chunks, existing_hashes)
        if duplicate_count:
            logger.info("Flagged %d duplicate chunk(s) in this run.", duplicate_count)

    # 2. Embed only new chunks with the configured provider.
    new_embeddings = None
    if new_chunks:
        embedding_url = os.getenv("EMBEDDING_URL") or os.getenv(
            "EMBEDDING_SERVICE_URL", "http://localhost:8001"
        )
        texts = [_embedding_text(chunk) for chunk in new_chunks]
        if prepare_only:
            embedding_model = "pinecone/" + os.environ["PINECONE_EMBED_MODEL"]
        elif hosted:
            new_embeddings, embedding_model = generate_embeddings(texts, embedding_url)
        else:
            embed_endpoint = f"{embedding_url.rstrip('/')}/embed"
            logger.info(
                "Generating embeddings for %d new chunks via %s...",
                len(texts),
                embed_endpoint,
            )

            # Fix #11: tag every new chunk with the embedding model that
            # produced its vector, same as the full-corpus path in
            # generate_embeddings.py. Best-effort — an incremental sync
            # shouldn't fail outright just because /health is briefly
            # unreachable, but the model name is worth knowing when available.
            embedding_model = "unknown"
            try:
                health_res = requests.get(f"{embedding_url.rstrip('/')}/health", timeout=10)
                health_res.raise_for_status()
                embedding_model = health_res.json().get("embedding_model") or "unknown"
            except Exception as e:
                logger.warning("Could not fetch embedding model name from /health: %s", e)

            all_embeddings = []
            batch_size = 32
            for i in range(0, len(texts), batch_size):
                batch = texts[i : i + batch_size]
                payload = {"texts": batch, "normalize": True}
                res = requests.post(
                    embed_endpoint,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                    timeout=120,
                )
                res.raise_for_status()
                data = res.json()
                batch_vecs = data["embeddings"] if isinstance(data, dict) else data
                all_embeddings.extend(batch_vecs)

            new_embeddings = np.array(all_embeddings, dtype="float32")
            norms = np.linalg.norm(new_embeddings, axis=1, keepdims=True)
            new_embeddings = (new_embeddings / np.maximum(norms, 1e-12)).astype("float32")
        for chunk in new_chunks:
            chunk["embedding_model"] = embedding_model

    # Prepare the next aligned snapshot before changing remote or local state.
    old_embeddings = np.load(EMBEDDINGS_FILE) if keep_local_embeddings else None
    if old_embeddings is not None and len(old_embeddings) != len(metadata):
        raise ValueError("Incremental metadata and embedding counts differ")
    if new_embeddings is not None and len(new_embeddings) != len(new_chunks):
        raise ValueError("Embedding response count does not match new chunks")
    keep_indices, stale_chunk_ids = [], []
    for index, chunk in enumerate(metadata):
        path = chunk.get("relative_path") or chunk.get("path")
        if path and get_canonical_path(path) in files_to_remove:
            if chunk.get("chunk_id"):
                stale_chunk_ids.append(chunk["chunk_id"])
        else:
            keep_indices.append(index)
    next_metadata = [metadata[index] for index in keep_indices]
    next_metadata.extend(new_chunks)
    if not next_metadata or len({chunk["chunk_id"] for chunk in next_metadata}) != len(next_metadata):
        raise ValueError("The refreshed index must contain nonempty, uniquely identified chunks")
    next_embeddings = old_embeddings[keep_indices] if old_embeddings is not None else None
    if next_embeddings is not None and new_embeddings is not None:
        next_embeddings = np.concatenate((next_embeddings, new_embeddings), axis=0)

    # Upload replacements before retiring stale vectors. IDs that survive
    # rechunking must stay present, including on retry after a partial upload.
    new_ids = {chunk["chunk_id"] for chunk in new_chunks}
    stale_chunk_ids = sorted(set(stale_chunk_ids) - new_ids)
    if prepare_only:
        # The staged publisher diffs all rows, including repaired references in retained files.
        repair_duplicate_links(next_metadata)
        # Publication happens only after the generated bundle is reviewed and merged.
        _write_metadata_and_refresh_index(next_metadata, manifest, source_digest, content_changed=True)
        return
    if stale_chunk_ids or new_chunks:
        dimension = int(new_embeddings.shape[1]) if new_embeddings is not None else None
        logger.info("Connecting to Pinecone...")
        index = connect_for_ingestion(dimension=dimension)

        if new_chunks:
            logger.info("Uploading %d new vectors to Pinecone...", len(new_chunks))
            index.upsert_chunks(
                [chunk["chunk_id"] for chunk in new_chunks],
                new_embeddings.tolist(),
                new_chunks,
            )
        if stale_chunk_ids:
            logger.info("Deleting %d stale vectors from Pinecone...", len(stale_chunk_ids))
            index.delete_ids(stale_chunk_ids)
        logger.info("Pinecone sync complete.")

    # Keep the old local snapshot available for retries until remote writes succeed.
    if next_embeddings is not None:
        np.save(EMBEDDINGS_FILE, next_embeddings)
    _write_metadata_and_refresh_index(next_metadata, manifest, source_digest, content_changed=True)

    logger.info("INCREMENTAL SYNC COMPLETED SUCCESSFULLY!")

if __name__ == "__main__":
    main()

