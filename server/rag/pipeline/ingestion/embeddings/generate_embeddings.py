import json
import os
import re
import sys
import time
from pathlib import Path
import numpy as np
import requests
from dotenv import load_dotenv

load_dotenv()

# Setup paths relative to script location
SCRIPT_DIR = Path(__file__).resolve().parent
if __package__ in (None, ""):
    # Direct CLI execution needs pipeline imports; package imports must preserve
    # server before server/rag so spawned workers can still import rag.pipeline.
    sys.path.append(str(SCRIPT_DIR.parents[2]))

from pipeline.retrieval.pinecone_client import (  # noqa: E402
    PINECONE_EMBED_BATCH,
    embed_texts,
    embedding_provider,
    pinecone_embed_model,
)

CHUNKS_FILE = SCRIPT_DIR / "../../../processed_chunks/chunks.json"
VECTOR_STORE_DIR = SCRIPT_DIR / "../../vector_store"
EMBEDDINGS_FILE = VECTOR_STORE_DIR / "embeddings.npy"
METADATA_FILE = VECTOR_STORE_DIR / "metadata.json"

# embedding-reranker service (services/embedding-reranker), port 8001
EMBEDDING_URL = os.getenv("EMBEDDING_URL") or os.getenv(
    "EMBEDDING_SERVICE_URL", "http://localhost:8001"
)
BATCH_SIZE = 32
MAX_RETRIES = 8
RETRY_BASE_SECONDS = 2


def load_chunks(filepath):
    with open(filepath, "r", encoding="utf-8") as f:
        return json.load(f)


def ensure_service_ready(embedding_url: str) -> str:
    health_url = f"{embedding_url.rstrip('/')}/health"
    try:
        resp = requests.get(health_url, timeout=10)
        resp.raise_for_status()
        health = resp.json()
    except Exception as exc:
        raise RuntimeError(
            f"Embedding service unreachable at {health_url}. "
            f"Check that the embedding-reranker container is running and EMBEDDING_SERVICE_URL is correct. ({exc})"
        ) from exc

    if not health.get("embedding_loaded"):
        raise RuntimeError(
            f"Embedding model not loaded on {health_url}: {health}. "
            "Restart the embedding-reranker service and wait until /health shows embedding_loaded=true."
        )
    model_name = health.get("embedding_model") or "unknown"
    print(f"Embedding service healthy: model={model_name} device={health.get('device')}")
    # Fix #11: return the model identifier so callers can stamp it onto
    # every chunk's metadata (embedding_model field below). Previously this
    # was printed and discarded — there was no way to tell, after the fact,
    # which model produced a given vector in Qdrant, which matters the
    # moment the embedding model is ever upgraded (old and new vectors are
    # not comparable, and a mixed index degrades retrieval silently).
    return model_name


def post_embed(endpoint: str, batch_texts: list[str]) -> list:
    payload = {"texts": batch_texts, "normalize": True}
    last_error: Exception | None = None

    for attempt in range(1, MAX_RETRIES + 1):
        response = requests.post(
            endpoint,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=300,
        )
        if response.status_code == 200:
            data = response.json()
            return data["embeddings"] if isinstance(data, dict) else data

        detail = response.text[:500]
        # 503 = model not ready or inference semaphore busy — retry with backoff
        if response.status_code == 503 and attempt < MAX_RETRIES:
            wait = RETRY_BASE_SECONDS * (2 ** (attempt - 1))
            print(f"  503 from embed service ({detail}); retry {attempt}/{MAX_RETRIES} in {wait}s...")
            time.sleep(wait)
            last_error = requests.HTTPError(
                f"503 Server Error: {detail}", response=response
            )
            continue

        raise requests.HTTPError(
            f"{response.status_code} Error for {endpoint}: {detail}",
            response=response,
        )

    assert last_error is not None
    raise last_error


def generate_pinecone_embeddings(texts):
    model_name = pinecone_embed_model()
    total = len(texts)
    approx_tokens = sum(len(t) for t in texts) // 4
    print(
        f"Embedding {total} texts with Pinecone Inference ({model_name}), "
        f"~{approx_tokens:,} tokens (Starter plan: 5M per model per month)..."
    )
    all_embeddings = []
    for i in range(0, total, PINECONE_EMBED_BATCH):
        batch_texts = texts[i:i + PINECONE_EMBED_BATCH]
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                all_embeddings.extend(embed_texts(batch_texts, "passage"))
                break
            except Exception as exc:
                # Mostly 429s from the per-minute token limit, which clear
                # within a minute.
                if attempt == MAX_RETRIES or re.search(r"\bmonth", str(exc), re.IGNORECASE):
                    # The monthly limit doesn't clear by waiting a minute.
                    raise
                wait = min(RETRY_BASE_SECONDS * (2 ** (attempt - 1)), 60)
                print(f"  Pinecone embed failed ({exc}); retry {attempt}/{MAX_RETRIES} in {wait}s...")
                time.sleep(wait)
        print(f"  Processed {min(i + PINECONE_EMBED_BATCH, total)}/{total} chunks")
    return np.array(all_embeddings, dtype="float32"), f"pinecone/{model_name}"


def generate_embeddings(texts, embedding_url, batch_size=32):
    if embedding_provider() == "pinecone":
        embeddings, model_name = generate_pinecone_embeddings(texts)
        norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
        return (embeddings / np.maximum(norms, 1e-12)).astype("float32"), model_name

    model_name = ensure_service_ready(embedding_url)
    endpoint = f"{embedding_url.rstrip('/')}/embed"
    all_embeddings = []
    total = len(texts)
    print(f"Requesting embeddings from {endpoint} for {total} texts in batches of {batch_size}...")

    for i in range(0, total, batch_size):
        batch_texts = texts[i:i + batch_size]
        batch_vecs = post_embed(endpoint, batch_texts)
        all_embeddings.extend(batch_vecs)
        if (i + batch_size) % 320 == 0 or (i + batch_size) >= total:
            print(f"  Processed {min(i + batch_size, total)}/{total} chunks")

    embeddings = np.array(all_embeddings, dtype="float32")

    # L2 Normalization check/enforcement
    norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
    embeddings = (embeddings / np.maximum(norms, 1e-12)).astype("float32")

    return embeddings, model_name


def _embedding_text(chunk):
    text = str(chunk.get("text") or "")
    title = str(chunk.get("title") or "").strip()
    headings = " > ".join(str(chunk[field]).strip()
                          for field in ("h1", "h2", "h3", "h4") if chunk.get(field))
    prefix = []
    if title and not re.search(rf"(?m)^Document Title:[ \t]*{re.escape(title)}[ \t]*$", text):
        prefix.append(f"Document Title: {title}")
    if headings and not re.search(r"(?m)^H[1-4]:", text):
        prefix.append(f"Section: {headings}")
    return "\n".join([*prefix, text])



def main():
    print("Loading chunks...")
    chunks = load_chunks(CHUNKS_FILE)
    print(f"Loaded {len(chunks)} chunks")

    texts = [_embedding_text(chunk) for chunk in chunks]

    print("Generating embeddings...")
    embeddings, model_name = generate_embeddings(texts, EMBEDDING_URL, BATCH_SIZE)

    print(f"\nEmbedding shape: {embeddings.shape}")

    # Fix #11: stamp the embedding model identifier onto every chunk so a
    # future model upgrade can tell old vectors from new ones instead of
    # silently mixing incompatible embeddings in the same Qdrant collection.
    for chunk in chunks:
        chunk["embedding_model"] = model_name

    # SAVE OUTPUTS
    VECTOR_STORE_DIR.mkdir(parents=True, exist_ok=True)

    np.save(EMBEDDINGS_FILE, embeddings)

    with open(METADATA_FILE, "w", encoding="utf-8") as f:
        json.dump(chunks, f, ensure_ascii=False)

    print("\nSaved embeddings")
    print(f"Embeddings -> {EMBEDDINGS_FILE}")
    print(f"Metadata -> {METADATA_FILE}")


if __name__ == "__main__":
    main()
