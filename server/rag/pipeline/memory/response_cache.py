import hashlib
import json
import logging
import os
import re
import time
from pipeline.campus_pulse import unified_planning
from pipeline.performance.model_profiles import routing_revision
from pipeline.india_time import now_ist
from pipeline.retrieval.lambda_reranker import gte_loose_score, gte_promotion_score
from pipeline.retrieval.relevance import gte_rescue_enabled, quality_guards_enabled, rescue_ranked_enabled
from pipeline.retrieval.reranker import reranker_mode
from pipeline.retrieval.artifacts import artifact_dir, require_bundle
from typing import Optional

from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

# After a failure, skip the cache this long. Otherwise every question during a
# Redis outage waits out the socket timeout twice.
_RETRY_INTERVAL_S = 15


def _cache_version() -> str:
    """Namespace for cached answers.

    Ingestion emits AURA_CORPUS_VERSION; every key also fingerprints the
    validated deployed bundle. Prompt changes invalidate answers independently.
    """
    corpus = (os.getenv("AURA_CORPUS_VERSION") or "0").strip()
    unified = unified_planning()
    try:
        from pipeline.generation.answer_generator import SYSTEM_PROMPT, ENTITY_SCOPE_ADDENDUM, GUIDANCE_ADDENDUM, prompt_layout_version
        effective_prompt = prompt_layout_version() + SYSTEM_PROMPT + ENTITY_SCOPE_ADDENDUM + GUIDANCE_ADDENDUM
        if quality_guards_enabled():
            from pipeline.prompts.answer_context import CITATION_REMINDER, DATE_CONTEXT
            effective_prompt += CITATION_REMINDER + DATE_CONTEXT
        prompt = hashlib.sha256(effective_prompt.encode()).hexdigest()[:8]
    except Exception:
        prompt = "noprompt"
    from pipeline.retrieval import programme_match

    # Invalidate cached answers selected with the previous retrieval ranking.
    route = "folder-v2" if unified else "legacy"
    if programme_match.enabled():
        route += "-programmes-v1"
    quality = "quality-v1" if quality_guards_enabled() else "original"
    if quality_guards_enabled() and gte_rescue_enabled():
        quality += "-gte-rescue-v1"
    if quality_guards_enabled() and rescue_ranked_enabled():
        quality += "-rescue-ranked-v1"
    if quality_guards_enabled() and reranker_mode() == "lambda":
        quality += f"-gte-{gte_promotion_score():g}-{gte_loose_score():g}"
    packing = os.getenv("AURA_DEDUP_EVIDENCE", "true").lower() == "true"
    node17 = os.getenv("AURA_NODE17_PUBLIC_EXECUTION", "false").lower() == "true"
    return (
        f"context-free-v9-{route}-{quality}-{corpus}-{prompt}"
        f"-dedup{int(packing)}-node17{int(node17)}-{routing_revision()}"
    )


class ResponseCache:
    def __init__(self):
        self.redis_url = os.environ.get("REDIS_URL", "").strip()
        self._prefix = f"aura:public-cache:{_cache_version()}:"
        self._ttl_seconds = 86400  # Default 24 hours (automatic expiration)
        self._r = None
        self._retry_at = 0.0

        if self.redis_url:
            try:
                import redis
                self._r = redis.Redis.from_url(
                    self.redis_url,
                    decode_responses=True,
                    socket_timeout=2,
                    socket_connect_timeout=2,
                )
            except Exception as e:
                logger.warning("Failed to initialize Redis for response cache: %s", e)

    def _key(self, query: str, scope=None) -> str:
        # Collapse whitespace + casefold, then strip trailing sentence punctuation
        # so "hostel rules?" and "hostel rules" share a cache entry. Guests are
        # the highest-volume path; do not
        # strip leading question words here — that would conflate distinct asks
        # ("what is X" vs "why is X").
        cleaned = " ".join(query.strip().lower().split())
        cleaned = re.sub(r"[?!.]+$", "", cleaned).strip()
        if quality_guards_enabled():
            cleaned = now_ist().date().isoformat() + ":" + cleaned
        manifest = require_bundle() if (artifact_dir() / "manifest.json").exists() else {}
        bundle = manifest.get("sha256", {})
        identity = {"query": cleaned, "scope": scope or {"roles": ["public"]}, "bundle": bundle}
        digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        return f"{self._prefix}{digest}"

    def _unavailable(self, operation: str, exc: Exception) -> None:
        logger.warning("Response cache %s unavailable (%s)", operation, type(exc).__name__)
        if isinstance(exc, RedisError):
            self._retry_at = time.monotonic() + _RETRY_INTERVAL_S

    def get(self, query: str, *, scope=None) -> Optional[dict]:
        if not self._r or time.monotonic() < self._retry_at:
            return None
        try:
            key = self._key(query, scope)
            val = self._r.get(key)
            return json.loads(val) if val else None
        except Exception as e:
            self._unavailable("lookup", e)
            return None

    def set(self, query: str, payload: dict, *, scope=None, ttl_seconds=None) -> None:
        if not self._r or time.monotonic() < self._retry_at:
            return
        # Only grounded answers are shared across guests: an answer that cites
        # no source is a refusal, a clarification or unverified text.
        if not payload.get("sources"):
            return
        try:
            key = self._key(query, scope)
            self._r.set(key, json.dumps(payload), ex=ttl_seconds or self._ttl_seconds)
        except Exception as e:
            self._unavailable("write", e)

_shared: Optional[ResponseCache] = None

def get_response_cache() -> ResponseCache:
    global _shared
    if _shared is None:
        _shared = ResponseCache()
    return _shared

def reset_response_cache_for_tests(cache: Optional[ResponseCache] = None) -> None:
    global _shared
    _shared = cache
