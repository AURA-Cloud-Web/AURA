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
from pipeline.ingestion.build_retrieval_bundle import seal as seal_retrieval_bundle
from pipeline.ingestion.chunking.chunk_quality import annotate_duplicate_chunks, compute_content_hash
from pipeline.retrieval.pinecone_client import connect_for_ingestion, embedding_provider
from pipeline.ingestion.embeddings.generate_embeddings import generate_embeddings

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


def main():
    load_dotenv()
    
    if not METADATA_FILE.exists() or not EMBEDDINGS_FILE.exists():
        logger.error("Full index metadata or embeddings files not found. Run sync_db.py first to create base files.")
        sys.exit(1)

    logger.info("Loading existing metadata...")
    with open(METADATA_FILE, "r", encoding="utf-8") as f:
        metadata = json.load(f)


    # Helper to convert paths to a canonical format relative to DATA_DIR
    def get_canonical_path(path_str):
        path_str = Path(path_str).as_posix().lower()
        if "data/" in path_str:
            return path_str.split("data/", 1)[1]
        return path_str

    logger.info("Scanning directory: %s", DATA_DIR)
    canonical_aliases = {
        "academics/about_us_v2.md": "academics/about_us.md",
        "academics/accreditation/nirf_v2.md": "academics/accreditation/nirf.md",
    }
    md_files = [
        f for f in DATA_DIR.rglob("*.md")
        if f.name.lower() != "readme.md"
        and not (
            get_canonical_path(f) in canonical_aliases
            and (DATA_DIR / canonical_aliases[get_canonical_path(f)]).exists()
        )
    ]

    # 1. First, pre-calculate hashes of all files on disk
    current_file_hashes = {}
    for f in md_files:
        canonical_path = get_canonical_path(f)
        try:
            with open(f, "r", encoding="utf-8") as file_obj:
                content = file_obj.read()
            current_file_hashes[canonical_path] = hashlib.md5(content.encode("utf-8")).hexdigest()
        except Exception as e:
            logger.error("Failed to read/hash file %s: %s", f, e)

    # 2. Upgrade existing metadata on-the-fly (Backfill missing file_hash keys)
    metadata_updated = False
    for chunk in metadata:
        path = chunk.get("path")
        if path and not chunk.get("file_hash"):
            canonical_path = get_canonical_path(path)
            disk_hash = current_file_hashes.get(canonical_path)
            if disk_hash:
                chunk["file_hash"] = disk_hash
                metadata_updated = True

    if metadata_updated:
        logger.info("Backfilling missing file_hash keys in existing metadata.json...")
        with open(METADATA_FILE, "w", encoding="utf-8") as f_out:
            json.dump(metadata, f_out, ensure_ascii=False)
        logger.info("Local metadata.json migration complete.")

    # 3. Map existing files to their last known hashes
    existing_file_hashes = {}
    for chunk in metadata:
        path = chunk.get("path")
        if path and chunk.get("file_hash"):
            canonical_path = get_canonical_path(path)
            existing_file_hashes[canonical_path] = chunk["file_hash"]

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
        elif existing_file_hashes[canonical_path] != current_hash:
            # Existing file that was modified
            updated_files.append((f, canonical_path))

    # 5. Check for deleted files (exist in index but no longer on disk)
    current_canonical_paths = {get_canonical_path(f) for f in md_files}
    deleted_path_to_doc_id = {}
    for chunk in metadata:
        path = chunk.get("path")
        if path:
            canonical_path = get_canonical_path(path)
            if canonical_path not in current_canonical_paths:
                deleted_path_to_doc_id[canonical_path] = chunk.get("document_id")

    deleted_files = list(deleted_path_to_doc_id.keys())

    # Combine both lists as files that need processing
    files_to_process = new_files + [f for f, _ in updated_files]

    if not files_to_process and not deleted_files:
        logger.info("No new, modified, or deleted markdown files found. Database is up to date!")
        sys.exit(0)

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
            file_hash = current_file_hashes.get(get_canonical_path(md_file))
            if file_hash:
                for chunk in chunks:
                    chunk["file_hash"] = file_hash
            new_chunks.extend(chunks)
            logger.info("Processed %s -> %d chunks", md_file.name, len(chunks))
        except Exception as e:
            logger.error("Failed to chunk %s: %s", md_file, e)

    if not new_chunks and not deleted_files:
        logger.warning("No new chunks generated and no files to delete. Exiting.")
        sys.exit(0)

    # 1b. Duplicate detection (Fix #10) — check new/modified chunks against
    # content already in the index, not just against each other. Flags
    # `duplicate_of_chunk_id` for retrieval-time use; does not skip
    # embedding the duplicate (see chunk_quality.py scope note) — the
    # embeddings.npy/metadata.json row-alignment invariant below is too
    # sensitive to change without real test data.
    if new_chunks:
        existing_hashes = {}
        for chunk in metadata:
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
        texts = [c["text"] for c in new_chunks]
        if embedding_provider() == "pinecone":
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

    # 3. Clean local metadata & embeddings for updated/deleted files first
    stale_chunk_ids: list[str] = []
    if updated_files or deleted_files:
        logger.info("Removing old chunks for %d updated/deleted files from local index...", len(updated_files) + len(deleted_files))
        files_to_remove = {canonical_path for _, canonical_path in updated_files} | set(deleted_files)
        
        keep_indices = []
        for idx, chunk in enumerate(metadata):
            path = chunk.get("path")
            if path and get_canonical_path(path) in files_to_remove:
                # Pinecone vectors are deleted by id below; the local metadata is
                # the only record of which ids belonged to the changed files.
                if chunk.get("chunk_id"):
                    stale_chunk_ids.append(chunk["chunk_id"])
                continue
            keep_indices.append(idx)
            
        metadata = [metadata[idx] for idx in keep_indices]
        
        old_embeddings = np.load(EMBEDDINGS_FILE)
        old_embeddings = old_embeddings[keep_indices]
        np.save(EMBEDDINGS_FILE, old_embeddings)

    # Save updated local embeddings and metadata
    logger.info("Saving updated local embeddings and metadata...")
    if new_embeddings is not None:
        old_embeddings = np.load(EMBEDDINGS_FILE)
        updated_embeddings = np.concatenate((old_embeddings, new_embeddings), axis=0)
        np.save(EMBEDDINGS_FILE, updated_embeddings)
        metadata.extend(new_chunks)
    
    with open(METADATA_FILE, "w", encoding="utf-8") as f:
        json.dump(metadata, f, ensure_ascii=False)

    # 4. Sync Pinecone: delete first, then upsert, so a chunk whose deterministic
    # id is unchanged (same text) ends up present rather than deleted.
    if stale_chunk_ids or new_chunks:
        dimension = int(new_embeddings.shape[1]) if new_embeddings is not None else None
        logger.info("Connecting to Pinecone...")
        index = connect_for_ingestion(dimension=dimension)

        if stale_chunk_ids:
            logger.info("Deleting %d stale vectors from Pinecone...", len(stale_chunk_ids))
            index.delete_ids(stale_chunk_ids)

        if new_chunks:
            logger.info("Uploading %d new vectors to Pinecone...", len(new_chunks))
            index.upsert_chunks(
                [chunk["chunk_id"] for chunk in new_chunks],
                new_embeddings.tolist(),
                new_chunks,
            )
        logger.info("Pinecone sync complete.")

    # 5. Refresh entity index and reseal manifest.json checksums when present
    logger.info("Rebuilding entity index...")
    if (VECTOR_STORE_DIR / "manifest.json").exists():
        seal_retrieval_bundle(VECTOR_STORE_DIR)
    else:
        build_entity_index(METADATA_FILE, ENTITY_INDEX_FILE)

    logger.info("INCREMENTAL SYNC COMPLETED SUCCESSFULLY!")

if __name__ == "__main__":
    main()

