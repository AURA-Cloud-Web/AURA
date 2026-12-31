import os
import logging
import threading
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv

# Query-time embeddings MUST use the same model as ingestion-time
# embeddings or retrieval silently degrades — single source of truth.
from pipeline.ingestion.chunking.config import MODEL_NAME

from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.rrf import fuse
from pipeline.model_call_budget import (
    ModelBudgetExceeded, charge_operation, remaining_seconds, reuse_query_embedding, wait_within_budget,
)
from pipeline.performance.admission import overlap_dense
from pipeline.performance.profiling import profiled, track
from pipeline.retrieval.pinecone_client import (
    PINECONE_EMBED_BATCH, build_index_adapter, embed_texts, embedding_provider, pinecone_embed_model,
)

_dbg_logger = logging.getLogger(__name__)


def _dbg(*args):
    _dbg_logger.debug(" ".join(str(a) for a in args))


logger = logging.getLogger(__name__)
TOP_K = 3

# One brief retry before local fallback: a 503 from node4's concurrency gate
# usually clears within a second, while the local SentenceTransformer fallback
# runs on CPU and may pay a first-time model load.
EMBED_REMOTE_ATTEMPTS = max(1, int(os.getenv("EMBED_REMOTE_ATTEMPTS", "2")))
EMBED_REMOTE_BACKOFF_S = max(0.0, float(os.getenv("EMBED_REMOTE_BACKOFF_S", "0.3")))

# Fix LOAD-1: embed_query used a bare `requests.post` per call, paying a full
# TCP (+TLS) handshake on every single embedding round trip. Under concurrent
# load — every retrieval, and now potentially one per sub-question of a
# compound message — that overhead compounds fast. One process-wide Session
# with a pooled HTTPAdapter keeps connections alive and reused, mirroring the
# same keep-alive-pool approach inference_router.py already uses for vLLM.
# Retry semantics are unchanged: this pools the SOCKET only, at max_retries=0
# on the adapter, so the existing EMBED_REMOTE_ATTEMPTS loop below is still
# the only retry layer (stacking urllib3-level retries under it would extend
# tail latency and double-count failures against the same budget).
EMBED_HTTP_POOL_SIZE = max(1, int(os.getenv("EMBED_HTTP_POOL_SIZE", "32")))
_embed_session_lock = threading.Lock()
_embed_session = None


def _get_embed_session():
    global _embed_session
    if _embed_session is None:
        with _embed_session_lock:
            if _embed_session is None:
                import requests
                session = requests.Session()
                adapter = requests.adapters.HTTPAdapter(
                    pool_connections=EMBED_HTTP_POOL_SIZE,
                    pool_maxsize=EMBED_HTTP_POOL_SIZE,
                )
                session.mount("http://", adapter)
                session.mount("https://", adapter)
                _embed_session = session
    return _embed_session


class Retriever:

    def __init__(self):

        load_dotenv()

        self.model = None

        from .artifacts import artifact_dir
        metadata_path = artifact_dir() / "metadata.json"

        self.bm25 = None
        if metadata_path.exists():
            try:
                self.bm25 = BM25Retriever(
                    str(metadata_path)
                )
                logger.info("BM25 Retriever initialized successfully from local metadata.")
            except Exception as e:
                logger.warning("Failed to initialize BM25 Retriever: %s. Sparse search will be disabled.", e)
        else:
            logger.warning(
                "Local metadata.json not found at %s. BM25 sparse search is disabled. Run sync_db.py to generate it.",
                metadata_path
            )
        
        # Dense vector search goes through Pinecone (see pinecone_client.py).
        # build_index_adapter() returns None when Pinecone is not configured or
        # unreachable, in which case retrieval falls back to BM25 alone.
        self.index = build_index_adapter()
        if self.index is not None and self.bm25 is not None and os.getenv("AURA_CHECK_INDEX_SIZE", "1") != "0":
            from pipeline.retrieval.pinecone_client import PineconeIndexAdapter
            if isinstance(self.index, PineconeIndexAdapter):
                # One diagnostic per initialized retriever, outside request latency.
                threading.Thread(
                    target=self.index.check_bundle_size, args=(len(self.bm25.chunks),),
                    name="retrieval-index-check", daemon=True,
                ).start()

    # Fix LOAD-2: _local_model had no lock. A burst of concurrent requests
    # arriving while the remote embedding service is down (the only time this
    # fallback is reached, at the moment the system is already most stressed)
    # would each pass the `if self.model is None` check before any of them
    # finished loading, racing to construct several multi-hundred-MB
    # SentenceTransformer instances at once. Double-checked locking, same
    # pattern as api/deps.py::get_aura(): the fast (already-loaded) path
    # never touches the lock.
    _local_model_lock = threading.Lock()

    def _local_model(self):
        if self.model is None:
            with self._local_model_lock:
                if self.model is None:
                    from sentence_transformers import SentenceTransformer
                    self.model = SentenceTransformer(MODEL_NAME)
        return self.model

    def embed_query(self, query: str) -> Optional[list[float]]:
        key = (
            self, embedding_provider(), pinecone_embed_model(), os.getenv("PINECONE_EMBED_DIMENSION"),
            MODEL_NAME, os.getenv("EMBEDDING_SERVICE_URL"), query,
        )
        if os.getenv("AURA_REUSE_QUERY_EMBEDDINGS", "true").lower() != "true":
            return self._embed_query(query)
        return reuse_query_embedding(key, lambda: self._embed_query(query))

    @profiled("embedding")
    def _embed_query(self, query: str) -> Optional[list[float]]:
        import time
        t0 = time.time()
        if embedding_provider() == "pinecone":
            # Hosted model, so there is no local fallback: a failure means this
            # query runs on BM25 alone. Pinecone's models take the bare query
            # (input_type="query"), not the bge instruction prefix below.
            try:
                return embed_texts([query], "query")[0]
            except Exception as e:
                logger.warning("Pinecone embedding failed: %s", e)
                from pipeline.query_diagnostics import record_degraded
                record_degraded('retrieval.hosted_embedding_failed')
                return None
        query_text = (
            "Represent this sentence for searching relevant passages: "
            + query
        )
        embedding_service_url = os.getenv("EMBEDDING_SERVICE_URL")
        embedding = None

        if embedding_service_url:
            session = _get_embed_session()
            for attempt in range(1, EMBED_REMOTE_ATTEMPTS + 1):
                try:
                    charge_operation("embedding")
                    resp = session.post(
                        f"{embedding_service_url.rstrip('/')}/embed",
                        json={"texts": [query_text], "normalize": True},
                        timeout=min(5, remaining_seconds() or 5)
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        if "embeddings" in data and len(data["embeddings"]) > 0:
                            embedding = data["embeddings"][0]
                        break
                    if resp.status_code != 503:
                        # Non-503 failures won't heal on retry — fall back now.
                        logger.warning(
                            "Remote embedding service returned HTTP %s. Falling back to local model.",
                            resp.status_code,
                        )
                        break
                    logger.warning(
                        "Remote embedding service busy (503), attempt %d/%d.",
                        attempt, EMBED_REMOTE_ATTEMPTS,
                    )
                except ModelBudgetExceeded:
                    return None
                except Exception as e:
                    logger.warning(
                        "Remote embedding service failed (attempt %d/%d): %s",
                        attempt, EMBED_REMOTE_ATTEMPTS, e,
                    )
                if attempt < EMBED_REMOTE_ATTEMPTS:
                    try:
                        remaining = remaining_seconds()
                        if remaining is not None and EMBED_REMOTE_BACKOFF_S >= remaining:
                            return None
                        wait_within_budget(EMBED_REMOTE_BACKOFF_S)
                    except ModelBudgetExceeded:
                        return None
            if embedding is None:
                logger.warning("Remote embedding service unavailable. Falling back to local model.")
                from pipeline.query_diagnostics import record_degraded
                record_degraded('retrieval.local_embedding_fallback')

        if embedding is None:
            try:
                charge_operation("embedding")
                query_embedding = self._local_model().encode(
                    [query_text],
                    normalize_embeddings=True,
                    convert_to_numpy=True
                )
                embedding = query_embedding[0].tolist()
            except Exception as e:
                logger.warning("Local embedding model failed: %s", e)
                from pipeline.query_diagnostics import record_degraded
                record_degraded('retrieval.local_embedding_failed')
                embedding = None

        t_elapsed = time.time() - t0
        dim = len(embedding) if embedding else 0
        _dbg(f"\n===== QUERY EMBEDDING =====\nDimension: {dim} | Time: {t_elapsed:.4f}s")
        return embedding

    def retrieve(
        self, query, top_k=TOP_K, metadata_filter=None, allowed_roles=None
    ):
        from pipeline.retrieval.langchain_retrievers import HybridRetriever
        retriever = HybridRetriever(backend=self, top_k=top_k,
                                    metadata_filter=metadata_filter,
                                    allowed_roles=allowed_roles)
        return [doc.metadata["aura_result"] for doc in retriever.invoke(query)]

    @profiled("document_embeddings")
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Use the ingestion model without the query-only BGE instruction."""
        if not texts:
            return []
        if embedding_provider() == "pinecone":
            try:
                vectors = []
                for start in range(0, len(texts), PINECONE_EMBED_BATCH):
                    batch_texts = texts[start:start + PINECONE_EMBED_BATCH]
                    batch = embed_texts(batch_texts, "passage")
                    if len(batch) != len(batch_texts):
                        raise ValueError("embedding batch length mismatch")
                    vectors.extend(batch)
                return vectors
            except Exception as exc:
                logger.warning("Pinecone MMR embeddings failed (%s)", type(exc).__name__)
                return []
        url = os.getenv("EMBEDDING_SERVICE_URL")
        if url:
            try:
                vectors = []
                for start in range(0, len(texts), 32):
                    charge_operation("embedding")
                    response = _get_embed_session().post(
                        f"{url.rstrip('/')}/embed",
                        json={"texts": texts[start:start + 32], "normalize": True},
                        timeout=min(5, remaining_seconds() or 5),
                    )
                    response.raise_for_status()
                    batch = response.json()["embeddings"]
                    if len(batch) != len(texts[start:start + 32]):
                        raise ValueError("embedding batch length mismatch")
                    vectors.extend(batch)
                return vectors
            except Exception as exc:
                logger.warning("MMR document embeddings failed (%s)", type(exc).__name__)
                return []
        try:
            charge_operation("embedding")
            return self._local_model().encode(texts, normalize_embeddings=True,
                                             convert_to_numpy=True).tolist()
        except ModelBudgetExceeded:
            return []
        except ModuleNotFoundError as exc:
            if exc.name not in {"torch", "transformers", "sentence_transformers"}:
                raise
            logger.warning("Local MMR embeddings unavailable; preserving retrieval order.")
            return []

    @profiled("dense_retrieval")
    def _dense_results(self, query, top_k, metadata_filter):
        query_embedding_list = self.embed_query(query) if self.index else None

        dense_results = []
        if self.index and query_embedding_list is not None:
            try:
                results = self.index.query(
                    vector=query_embedding_list,
                    top_k=top_k,
                    include_metadata=True,
                    filter=metadata_filter
                )
                for match in results["matches"]:
                    dense_results.append(
                        {
                            "id":
                                match["id"],

                            # Fix #1A: store the raw Pinecone cosine score separately
                            # so the confidence router can use it even after RRF fusion
                            # overwrites 'score' with the hybrid rrf_score.
                            "score":
                                match["score"],

                            "cosine_score":
                                match["score"],

                            "metadata":
                                match["metadata"]
                        }
                    )
            except Exception as e:
                logger.warning("Pinecone query failed: %s", e)
                from pipeline.query_diagnostics import record_degraded
                record_degraded('retrieval.dense_query_failed')

        return dense_results

    def _retrieve(self, query, top_k=TOP_K, metadata_filter=None, allowed_roles=None):
        if self.bm25 is None:
            return self._dense_results(query, top_k, metadata_filter)

        # Both searches receive the same caller-supplied authorization and
        # academic filters. Fusion still sees the original dense/lexical order.
        with overlap_dense(self._dense_results, query, top_k, metadata_filter, enabled=self.index is not None) as dense:
            with track("lexical_retrieval"):
                bm25_results = self.bm25.retrieve(
                    query=query, top_k=top_k, metadata_filter=metadata_filter,
                    allowed_roles=allowed_roles,
                )
            try:
                dense_results = dense()
            except TimeoutError:
                from pipeline.query_diagnostics import record_degraded
                record_degraded("retrieval.dense_deadline")
                dense_results = []
        return fuse(dense_results, bm25_results)

    def retrieve_by_ids(
        self,
        chunk_ids: list[str],
    ) -> list[dict]:
        """
        Hydrate a list of chunk IDs into full result dicts using the local
        BM25 metadata store.  Used by the retrieval pipeline to pull
        entity-matched chunks without an extra Pinecone query.

        Returns only chunks whose IDs are present in the local store.
        score is set to 0.0 (entity-match is boolean; reranker scores it).
        """
        if not self.bm25 or not chunk_ids:
            return []

        id_set = set(chunk_ids)
        results = []

        for chunk in self.bm25.chunks:
            cid = chunk.get("chunk_id")
            if cid in id_set:
                results.append({
                    "id": cid,
                    "score": 0.0,
                    "metadata": chunk,
                })

        return results
