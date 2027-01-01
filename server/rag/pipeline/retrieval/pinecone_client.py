"""Pinecone adapter for AURA's dense (vector) retrieval and ingestion.

`PineconeIndexAdapter.query(vector=, top_k=, include_metadata=, filter=)` returns
`{"matches": [{"id", "score", "metadata"}, ...]}`, the shape every call site in
retrieval_pipeline.py / retriever.py already consumes. Those call sites build
Pinecone-style metadata filters (`{"field": {"$eq": v}}`, `$in`, `$and`, `$or`),
which Pinecone accepts natively, so `normalize_filter` only tidies them up
(drops empty clauses, which Pinecone rejects) instead of translating.

Pinecone is stricter than the previous store about what a record may carry, so
ingestion goes through `sanitize_metadata` and reads go through `restore_metadata`:

  * metadata values must be str / number / bool / list[str]   -> None and nested
    objects are dropped or stringified;
  * metadata is capped at ~40 KB per vector                    -> the chunk text is
    trimmed if a record would exceed it;
  * numbers come back as floats                                -> integral floats are
    turned back into ints so e.g. a year does not render as "2024.0".

Environment:
    PINECONE_API_KEY        required
    PINECONE_INDEX          index name (required)
    PINECONE_INDEX_HOST     optional; skips a control-plane lookup at startup
    PINECONE_NAMESPACE      optional; default namespace
    PINECONE_CLOUD/REGION   used only when ingestion creates the index (aws / us-east-1)
    PINECONE_DIMENSION      used only when creating the index and only if it can't be read from
                            embeddings.npy; must equal the embedding model's output size
                            (bge-base-en-v1.5 = 768, bge-m3 = 1024). Fixed once the index exists.
    PINECONE_TIMEOUT_S      timeout in seconds of one try to embed or search a question (default 4)
    AURA_PINECONE_BREAKER   "true" stops calling Pinecone for 30 s after 3 failures in a row
"""
from __future__ import annotations

import json
import logging
import math
import os
from typing import Any, Iterable, Optional, Sequence

from pipeline.circuit_breaker import CircuitBreaker
from pipeline.model_call_budget import charge_operation, remaining_seconds
from pipeline.performance.profiling import profiled
from pipeline.query_diagnostics import record_degraded

logger = logging.getLogger(__name__)

# Pinecone allows 40 KB of metadata per vector; stay clear of the edge so JSON
# encoding differences between us and the server can't tip a record over.
MAX_METADATA_BYTES = 38_000
UPSERT_BATCH = 100
DELETE_BATCH = 1000  # Pinecone's per-request cap on delete-by-ids

_FIELD_OPS = {"$eq", "$ne", "$gt", "$gte", "$lt", "$lte", "$in", "$nin", "$exists"}


# ── metadata ────────────────────────────────────────────────────────────────

def _clean_value(value: Any) -> Any:
    """One metadata value -> something Pinecone accepts, or None to drop it."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple, set)):
        items = [str(v) for v in value if v is not None]
        return items or None
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True) if value else None
    return str(value)


def _size(md: dict) -> int:
    return len(json.dumps(md, ensure_ascii=False).encode("utf-8"))


def sanitize_metadata(record: dict, max_bytes: int = MAX_METADATA_BYTES) -> dict:
    """Make one chunk record storable as Pinecone metadata."""
    md = {}
    for key, value in record.items():
        cleaned = _clean_value(value)
        if cleaned is not None:
            md[str(key)] = cleaned

    overflow = _size(md) - max_bytes
    text = md.get("text")
    if overflow > 0 and isinstance(text, str):
        # `text` is by far the largest field; trim it rather than lose the record.
        # Work in bytes because the limit is bytes, then drop any split character.
        encoded = text.encode("utf-8")
        keep = max(0, len(encoded) - overflow - 64)
        md["text"] = encoded[:keep].decode("utf-8", errors="ignore")
        logger.warning(
            "Chunk %s exceeded Pinecone's metadata limit; text trimmed from %d to %d bytes.",
            md.get("chunk_id", "?"), len(encoded), keep,
        )
    return md


def restore_metadata(md: Optional[dict]) -> dict:
    """Undo Pinecone's number widening so downstream code sees the original ints."""
    out = {}
    for key, value in (md or {}).items():
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        out[key] = value
    return out


# ── filters ─────────────────────────────────────────────────────────────────

class MatchNothing(Exception):
    """The filter can never match a record (e.g. `$in` over an empty list)."""


def _normalize(flt: Optional[dict]) -> Optional[dict]:
    if not flt:
        return None

    if "$and" in flt:
        # Any child that can match nothing makes the whole conjunction match nothing.
        subs = [s for s in (_normalize(c) for c in flt["$and"]) if s]
        if not subs:
            return None
        return subs[0] if len(subs) == 1 else {"$and": subs}

    if "$or" in flt:
        subs = []
        for child in flt["$or"]:
            try:
                normalized = _normalize(child)
            except MatchNothing:
                continue  # an impossible branch just contributes nothing
            if normalized:
                subs.append(normalized)
        if not subs:
            raise MatchNothing()
        return subs[0] if len(subs) == 1 else {"$or": subs}

    out: dict = {}
    for field, cond in flt.items():
        if not isinstance(cond, dict):
            out[field] = {"$eq": cond}  # bare value == equality
            continue
        bad = set(cond) - _FIELD_OPS
        if bad:
            raise ValueError(f"Unsupported filter operator(s) {sorted(bad)} for field {field!r}")
        cond = dict(cond)
        if "$in" in cond:
            cond["$in"] = list(cond["$in"])
            if not cond["$in"]:
                # `field IN ()` matches nothing. Dropping it instead would widen the
                # search, which for an authorization filter means leaking content.
                raise MatchNothing()
        if "$nin" in cond:
            cond["$nin"] = list(cond["$nin"])
            if not cond["$nin"]:
                del cond["$nin"]  # NOT IN () excludes nothing
        if cond:
            out[field] = cond
    return out or None


def normalize_filter(flt: Optional[dict]) -> Optional[dict]:
    """Tidy a Pinecone-style filter. Returns None when nothing is left to filter on.

    Pinecone rejects empty `$and` / `$or`, so clauses that reduce to nothing are
    dropped, and a combinator with a single child collapses to that child.
    Unknown operators raise ValueError (as the old Qdrant translator did); a filter
    that cannot match anything raises MatchNothing.
    """
    return _normalize(flt)


# ── outages ─────────────────────────────────────────────────────────────────

# Search and embeddings are separate Pinecone services and fail separately.
search_breaker = CircuitBreaker("Pinecone search")
embedding_breaker = CircuitBreaker("Pinecone embeddings")

# A call given less time than this can run out without Pinecone being down.
_MIN_FAIR_TIMEOUT_S = 2.0


class PineconePaused(RuntimeError):
    """Not called: Pinecone failed several times in a row and is being rested."""


def breaker_enabled() -> bool:
    return os.getenv("AURA_PINECONE_BREAKER", "false").strip().lower() == "true"


def _is_outage(exc: Exception) -> bool:
    """False when Pinecone answered and refused this one request (a 4xx)."""
    status = getattr(exc, "status_code", None)
    return not (isinstance(status, int) and 400 <= status < 500 and status not in (408, 429))


# ── adapter ─────────────────────────────────────────────────────────────────

def _get(obj: Any, name: str, default: Any = None) -> Any:
    """Attribute-or-key access: SDK response models differ across versions."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    value = getattr(obj, name, None)
    if value is None:
        try:
            value = obj[name]
        except Exception:
            value = None
    return default if value is None else value


class PineconeIndexAdapter:
    """Pinecone-`Index`-shaped facade used by the retrieval pipeline."""

    def __init__(self, index: Any, namespace: str = "", timeout: float = 10.0):
        self._index = index
        self._namespace = namespace
        self._timeout = timeout

    def check_bundle_size(self, expected: int) -> None:
        """Advisory only. Count the configured namespace, never other tenants."""
        try:
            stats = self._index.describe_index_stats(timeout=min(self._timeout, 3.0))
            namespaces = _get(stats, "namespaces")
            if namespaces is None:
                return
            entry = namespaces.get(self._namespace)
            if entry is None and self._namespace in ("", "__default__"):
                # Pinecone reports the default namespace under either name.
                entry = namespaces.get("__default__") or namespaces.get("")
            count = 0 if entry is None else int(_get(entry, "vector_count"))
            if count != expected:
                logger.warning("retrieval.index_mismatch expected_chunks=%d namespace_vectors=%d", expected, count)
        except Exception as exc:
            logger.info("Could not verify dense index size (%s)", type(exc).__name__)

    @profiled("vector_search")
    def query(
        self,
        vector: Sequence[float],
        top_k: int = 10,
        include_metadata: bool = True,
        filter: Optional[dict] = None,
    ) -> dict:
        # Outside the try: an unsupported operator is a programming error and must
        # surface, not look like an outage.
        try:
            normalized = normalize_filter(filter)
        except MatchNothing:
            return {"matches": []}

        kwargs: dict = {
            "vector": list(vector),
            "top_k": top_k,
            "include_metadata": include_metadata,
            "namespace": self._namespace,
            "timeout": self._timeout,
        }
        if normalized:
            kwargs["filter"] = normalized
        try:
            charge_operation("retrieval")
            remaining = remaining_seconds()
        except Exception as exc:
            logger.warning("Pinecone query failed: %s", exc)
            record_degraded("retrieval.dense_unavailable")
            return {"matches": []}
        if remaining is not None:
            kwargs["timeout"] = min(self._timeout, remaining)
        guarded = breaker_enabled()
        if guarded and not search_breaker.allow():
            record_degraded("retrieval.pinecone_paused")
            return {"matches": []}
        try:
            response = self._index.query(**kwargs)
        except Exception as exc:
            logger.warning("Pinecone query failed: %s", exc)
            if guarded and kwargs["timeout"] >= min(self._timeout, _MIN_FAIR_TIMEOUT_S) and _is_outage(exc):
                search_breaker.failure()
            record_degraded("retrieval.dense_unavailable")
            return {"matches": []}
        if guarded:
            search_breaker.success()

        return {
            "matches": [
                {
                    "id": str(_get(m, "id")),
                    "score": _get(m, "score", 0.0),
                    "metadata": restore_metadata(_get(m, "metadata", {})),
                }
                for m in (_get(response, "matches", []) or [])
            ]
        }

    # Ingestion helpers -----------------------------------------------------

    def upsert_chunks(
        self,
        ids: Sequence[str],
        vectors: Sequence[Sequence[float]],
        records: Sequence[dict],
        batch_size: int = UPSERT_BATCH,
    ) -> int:
        """Upsert aligned (id, vector, record) triples. Returns the count written."""
        if not (len(ids) == len(vectors) == len(records)):
            raise ValueError("ids, vectors and records must be the same length")
        written = 0
        for start in range(0, len(ids), batch_size):
            batch = [
                {"id": str(i), "values": list(map(float, v)), "metadata": sanitize_metadata(r)}
                for i, v, r in zip(
                    ids[start:start + batch_size],
                    vectors[start:start + batch_size],
                    records[start:start + batch_size],
                )
            ]
            self._index.upsert(vectors=batch, namespace=self._namespace, show_progress=False)
            written += len(batch)
        return written

    def delete_ids(self, ids: Iterable[str]) -> int:
        """Delete by vector id (works on every index type, unlike filter deletes)."""
        ids = [str(i) for i in ids]
        for start in range(0, len(ids), DELETE_BATCH):
            self._index.delete(ids=ids[start:start + DELETE_BATCH], namespace=self._namespace)
        return len(ids)


# ── construction ────────────────────────────────────────────────────────────

def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _timeout_s() -> float:
    # The SDK makes up to four tries and takes no retry setting for an index, so a
    # question's wait for all of them is limited in performance/admission.py.
    return float(_env("PINECONE_TIMEOUT_S", "4") or 4)


def _client(**options):
    from pinecone import Pinecone  # lazy: keeps pipeline imports light

    api_key = _env("PINECONE_API_KEY")
    if not api_key:
        raise RuntimeError("PINECONE_API_KEY is not set.")
    return Pinecone(api_key=api_key, **options)


def _open_index(pc: Any, name: str, host: str) -> Any:
    if not host:
        host = _get(pc.describe_index(name), "host") or ""
    if not host:
        raise RuntimeError(f"Pinecone index '{name}' has no host yet (still initializing?).")
    return pc.Index(host=host)


def build_index_adapter() -> Optional[PineconeIndexAdapter]:
    """Connect to the configured index, or return None so BM25-only search still works."""
    name = _env("PINECONE_INDEX")
    if not name or not _env("PINECONE_API_KEY"):
        logger.warning("PINECONE_API_KEY / PINECONE_INDEX not set. Dense search will be disabled.")
        return None
    try:
        pc = _client()
        index = _open_index(pc, name, _env("PINECONE_INDEX_HOST"))
        timeout = _timeout_s()
        logger.info("Pinecone index '%s' connected.", name)
        return PineconeIndexAdapter(index, namespace=_env("PINECONE_NAMESPACE"), timeout=timeout)
    except Exception as exc:
        logger.warning("Failed to connect to Pinecone index '%s': %s. Dense search will be disabled.", name, exc)
        return None


def connect_for_ingestion(dimension: Optional[int] = None) -> PineconeIndexAdapter:
    """Like build_index_adapter, but raises on failure and creates the index when
    it does not exist yet (serverless, cosine). For the ingestion scripts."""
    name = _env("PINECONE_INDEX")
    if not name:
        raise RuntimeError("PINECONE_INDEX is not set.")
    pc = _client()
    if not pc.has_index(name):
        from pinecone import ServerlessSpec

        dim = int(dimension or _env("PINECONE_DIMENSION", "768"))
        cloud, region = _env("PINECONE_CLOUD", "aws"), _env("PINECONE_REGION", "us-east-1")
        logger.info("Creating Pinecone index '%s' (dim=%d, cosine, %s/%s)...", name, dim, cloud, region)
        pc.create_index(name=name, dimension=dim, metric="cosine", spec=ServerlessSpec(cloud=cloud, region=region))
    return PineconeIndexAdapter(
        _open_index(pc, name, _env("PINECONE_INDEX_HOST")),
        namespace=_env("PINECONE_NAMESPACE"),
        timeout=_timeout_s(),
    )


# ── hosted embeddings (Pinecone Inference) ──────────────────────────────────
#
# EMBEDDING_PROVIDER=pinecone embeds both the corpus (ingestion) and queries with
# a model hosted by Pinecone instead of bge-base-en-v1.5, so the API process needs
# no torch and fits a 512 MB host. Query and corpus vectors must come from the
# same model: re-run the full ingestion after switching provider or model.
#
#     PINECONE_EMBED_MODEL      default llama-text-embed-v2
#     PINECONE_EMBED_DIMENSION  optional; the model's default when unset
#                               (llama-text-embed-v2: 1024; also 384/512/768/2048)
#
# Starter plan: 5M tokens per model per month, so one full ingestion (~3M) fits
# but a second one in the same month may not.

PINECONE_EMBED_BATCH = 96  # llama-text-embed-v2's per-request input cap

_inference_client = None


def _embedding_client(input_type: str):
    """The process-wide embedding client. The first call decides how patient it is:
    a question can't wait out the SDK's default of three retries at 30 s each,
    while ingestion embeds large batches and should."""
    global _inference_client
    if _inference_client is None:
        if input_type == "query":
            from pinecone import RetryConfig

            _inference_client = _client(timeout=_timeout_s(), retry_config=RetryConfig(max_retries=1))
        else:
            _inference_client = _client()
    return _inference_client


def embedding_provider() -> str:
    return _env("EMBEDDING_PROVIDER").lower()


def pinecone_embed_model() -> str:
    return _env("PINECONE_EMBED_MODEL", "llama-text-embed-v2")


@profiled("pinecone_embeddings")
def embed_texts(texts: Sequence[str], input_type: str) -> list[list[float]]:
    """Embed up to PINECONE_EMBED_BATCH texts. input_type is "query" or "passage"."""
    guarded = breaker_enabled() and input_type == "query"  # ingestion always tries
    parameters: dict[str, Any] = {"input_type": input_type, "truncate": "END"}
    dimension = _env("PINECONE_EMBED_DIMENSION")
    if dimension:
        parameters["dimension"] = int(dimension)
    charge_operation("embedding")
    if guarded and not embedding_breaker.allow():
        raise PineconePaused("Pinecone embeddings are paused after repeated failures.")
    try:
        result = _embedding_client(input_type).inference.embed(
            model=pinecone_embed_model(), inputs=list(texts), parameters=parameters
        )
    except Exception as exc:
        if guarded and _is_outage(exc):
            embedding_breaker.failure()
        raise
    if guarded:
        embedding_breaker.success()
    return [list(_get(item, "values")) for item in _get(result, "data", [])]
