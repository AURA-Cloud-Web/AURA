"""Node 18 response-cache adapter for eligible guest API turns."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from dataclasses import dataclass, replace
from functools import lru_cache
from uuid import uuid4

from pipeline.generation.grounding_notices import UNSUPPORTED_FIGURES_NOTICE
from pipeline.india_time import now_ist
from pipeline.memory.history_hygiene import is_failed_reply, is_unverified_reply
from pipeline.memory.response_cache import _cache_version
from pipeline.performance.model_profiles import routing_revision
from pipeline.retrieval.artifacts import artifact_dir, require_bundle

from .backend import RedisCacheBackend
from .engine import CacheEngine
from .schemas import (
    AuthorizationContext,
    CacheConfig,
    CacheDependencyVersions,
    CacheEligibilityContext,
    CacheLayer,
    CacheRequest,
    ContextFingerprintInput,
)

logger = logging.getLogger(__name__)


class PublicCacheUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _engine(redis_url, secret):
    config = CacheConfig(namespace_version="guest-response-v2", hmac_secret=secret)
    return CacheEngine(config=config, backend=RedisCacheBackend(redis_url, config))


def public_cache_versions():
    corpus = (os.getenv("AURA_CORPUS_VERSION") or "").strip()
    if (artifact_dir() / "manifest.json").exists():
        bundle = require_bundle()["sha256"]
    elif corpus:
        bundle = {}
    else:
        raise ValueError("No verified corpus version for response caching.")
    kb = hashlib.sha256(json.dumps([corpus, bundle], sort_keys=True).encode()).hexdigest()
    return CacheDependencyVersions(
        knowledge_base=kb,
        generation_model=routing_revision(),
        generation_prompt=_cache_version(),
        authorization_policy=os.getenv("AURA_AUTHORIZATION_POLICY_VERSION", "guest-public-v1"),
        response_validator="graph-node17-checked-v2",
        scope_policy="context-free-guest-v1",
    )


def _validated_payload(payload):
    if not isinstance(payload, dict):
        return None
    answer, sources = payload.get("answer"), payload.get("sources")
    if (
        not isinstance(answer, str)
        or not answer.strip()
        or is_failed_reply(answer)
        or is_unverified_reply(answer)
        or UNSUPPORTED_FIGURES_NOTICE in answer
    ):
        return None
    if not isinstance(sources, list) or not sources:
        return None
    if any(not isinstance(source, dict) or not any(
        isinstance(source.get(key), str) and source[key].strip() for key in ("path", "file", "url")
    ) for source in sources):
        return None
    return {"answer": answer, "sources": sources}


@dataclass
class PublicResponseTurn:
    engine: CacheEngine
    request: CacheRequest
    _lookup_attempted: bool = False
    _invalidation_revision: bytes | None = None

    @classmethod
    def prepare(cls, query, *, role, scope):
        # Existing scope eligibility has already checked history, preferences,
        # pending actions and tenant policy. A nonempty scope uses its own path.
        if role != "guest" or scope != {}:
            return None
        redis_url = (os.getenv("REDIS_URL") or "").strip()
        secret = os.getenv("AURA_NODE18_CACHE_SECRET")
        if not redis_url or not secret:
            return None
        try:
            versions = public_cache_versions()
            engine = _engine(redis_url, secret)
        except (KeyError, OSError, ValueError, RuntimeError) as exc:
            logger.info("node18_public_cache_unavailable detail=%s", type(exc).__name__)
            raise PublicCacheUnavailable from exc
        request = CacheRequest(
            request_id=uuid4().hex,
            cache_layer=CacheLayer.L6_FINAL_RESPONSE,
            operation="guest_chat_answer",
            normalized_input=query,
            authorization=AuthorizationContext(effective_permissions=frozenset({"public"})),
            context_input=ContextFingerprintInput(standalone_query=query, resolved_date=now_ist().date().isoformat()),
            eligibility_context=CacheEligibilityContext(),
            dependency_versions=versions,
            # Keep original capitalization and spacing in the key identity.
            configuration_fingerprint=hashlib.sha256(query.encode()).hexdigest(),
        )
        return cls(engine, request)

    async def lookup(self):
        self._lookup_attempted = True
        outcome = await self.engine.lookup(self.request)
        payload = _validated_payload(outcome.payload) if outcome.reusable else None
        if payload is None:
            self._invalidation_revision = await self.engine.invalidation_manager.current_revision()
        return payload

    async def store(self, result, payload):
        if self._lookup_attempted and self._invalidation_revision is None:
            return False
        eligibility = result.get("cache_eligibility")
        if not isinstance(eligibility, dict) or eligibility.get("eligible") is not True:
            return False
        if any(result.get(key) for key in (
            "is_personal_data", "action_required", "timetable_changed", "needs_clarification", "pulse_category",
        )) or eligibility.get("contains_personal_data") or eligibility.get("contains_side_effect_result"):
            return False
        checked = _validated_payload(payload)
        if checked is None:
            return False
        try:
            current = await asyncio.to_thread(public_cache_versions)
        except (KeyError, OSError, ValueError, RuntimeError):
            return False
        if self.request.context_input.resolved_date != now_ist().date().isoformat():
            return False
        if self.request.dependency_versions is None:
            return False
        snapshot = self.request.dependency_versions.select_for_layer(self.request.cache_layer)
        refreshed = replace(self.request, dependency_versions=current)
        checked["sources"] = [
            {key: source[key] for key in (
                "title", "url", "path", "file", "start_line", "end_line",
                "startLine", "endLine", "cluster", "visibility", "authorization",
            ) if key in source} for source in checked["sources"]
        ]
        document_ids = tuple(dict.fromkeys(
            next(source[key] for key in ("path", "file", "url")
                 if isinstance(source.get(key), str) and source[key].strip())
            for source in checked["sources"]
        ))
        outcome = await self.engine.store(
            refreshed, checked, dependency_snapshot=snapshot,
            invalidation_revision=self._invalidation_revision, document_ids=document_ids,
        )
        return outcome.stored
