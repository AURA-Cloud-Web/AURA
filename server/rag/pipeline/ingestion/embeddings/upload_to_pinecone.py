"""
upload_to_pinecone.py - Ingestion pipeline vector uploader to Pinecone.

Reads embeddings.npy and metadata.json, creates the serverless index if it does
not exist yet (cosine, dimension taken from the embeddings), sanitises each chunk
record into Pinecone-compatible metadata, and upserts in parallel batches.

Needs PINECONE_API_KEY and PINECONE_INDEX (see server/rag/.env.example).
Exits non-zero if any batch fails, so sync_db.py stops instead of reporting a
half-uploaded index as synced.
"""

import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
from dotenv import load_dotenv
from tqdm import tqdm

load_dotenv()

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR.parents[2]))  # server/rag, so `pipeline.*` imports resolve

from pipeline.retrieval.pinecone_client import UPSERT_BATCH, connect_for_ingestion  # noqa: E402

EMBEDDINGS_FILE = SCRIPT_DIR / "../../vector_store/embeddings.npy"
METADATA_FILE = SCRIPT_DIR / "../../vector_store/metadata.json"
MAX_WORKERS = 8


def main():
    print("Loading embeddings...")
    embeddings = np.load(EMBEDDINGS_FILE)

    print("Loading metadata...")
    with open(METADATA_FILE, "r", encoding="utf-8") as f:
        metadata = json.load(f)

    assert len(embeddings) == len(metadata), (
        f"Mismatch: {len(embeddings)} embeddings vs {len(metadata)} metadata items"
    )

    vector_size = int(embeddings.shape[1]) if len(embeddings.shape) > 1 else 768
    index = connect_for_ingestion(dimension=vector_size)

    ids = [chunk["chunk_id"] for chunk in metadata]
    vectors = embeddings.tolist()

    spans = [(i, min(i + UPSERT_BATCH, len(ids))) for i in range(0, len(ids), UPSERT_BATCH)]
    print(f"Uploading {len(ids)} vectors in {len(spans)} batches of up to {UPSERT_BATCH}...")

    def upload(span):
        start, end = span
        return index.upsert_chunks(ids[start:end], vectors[start:end], metadata[start:end], batch_size=UPSERT_BATCH)

    failed = 0
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(upload, span): span for span in spans}
        for future in tqdm(as_completed(futures), total=len(futures), desc="Uploading to Pinecone"):
            try:
                future.result()
            except Exception as e:
                failed += 1
                print(f"\n[ERROR] Batch {futures[future]} failed to upload: {e}")

    if failed:
        print(f"\n{failed} of {len(spans)} batches failed. Re-run to retry (upserts are idempotent).")
        sys.exit(1)

    print(f"\nUpload to Pinecone complete: {len(ids)} vectors.")


if __name__ == "__main__":
    main()
