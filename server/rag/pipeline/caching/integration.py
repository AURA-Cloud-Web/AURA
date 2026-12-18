"""Node 17 Handoff, Streaming Cache Adapter, Fresh-Metadata Reconstruction, and Legacy ResponseCache Adapter."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence, Tuple

from .engine import CacheEngine
from .schemas import (
    AuthorizationContext,
    CacheEligibilityContext,
    CacheLayer,
    CacheLookupResult,
    CacheLookupStatus,
    CacheRequest,
    ContextFingerprintInput,
)


def node17_to_cache_eligibility(
    final_response: Any,
    *,
    is_incomplete_stream: bool = False,
    information_category: str = "public_academic",
) -> CacheEligibilityContext:
    """Section 30: Convert Node 17 FinalResponse + CacheEligibilityDecision into Node 18 eligibility context.

    Node 18 independently enforces its storage policy; Node 17 eligibility is necessary
    but never sufficient by itself.
    """
    ce = getattr(final_response, "cache_eligibility", None)
    status = getattr(final_response, "status", None)
    status_val = status.value if hasattr(status, "value") else str(status or "")

    is_personal = bool(getattr(ce, "contains_personal_data", False))
    has_se = bool(getattr(ce, "contains_side_effect_result", False))
    n17_elig = getattr(ce, "eligible", None)
    n17_reasons = tuple(getattr(ce, "reason_codes", ()) or ())

    is_pending_clar = status_val == "clarification_required"
    is_uncertain = status_val == "execution_uncertain"
    is_auth_fail = status_val == "access_denied"
    is_failed = status_val in ("failed", "cancelled")
    response_validated = status_val in ("success", "partial_success") and not is_incomplete_stream

    # Extract completeness from requirement outcomes
    outcomes = getattr(final_response, "requirement_outcomes", ()) or ()
    completeness = "not_applicable"
    for o in outcomes:
        c = getattr(o, "completeness", None)
        c_val = c.value if hasattr(c, "value") else str(c or "not_applicable")
        if c_val in ("incomplete", "unknown"):
            completeness = c_val
            break
        if c_val == "verified_complete":
            completeness = c_val

    return CacheEligibilityContext(
        is_personal_data=is_personal,
        is_private_record=is_personal,
        is_side_effecting_action=has_se,
        has_side_effect_result=has_se,
        is_pending_clarification=is_pending_clar,
        is_uncertain_outcome=is_uncertain,
        is_auth_failure=is_auth_fail,
        is_provider_failure=is_failed,
        is_incomplete_stream=is_incomplete_stream,
        response_validated=response_validated,
        is_public_information=not is_personal,
        information_category=information_category,
        completeness_status=completeness,
        node17_eligible=n17_elig,
        node17_reason_codes=n17_reasons,
    )


def reconstruct_cached_response(
    cached_payload: Dict[str, Any],
    *,
    new_request_id: Optional[str] = None,
    new_thread_id: Optional[str] = None,
    cache_age_seconds: Optional[float] = None,
    is_stale: bool = False,
) -> Dict[str, Any]:
    """Section 31: Reconstruct API response envelope with fresh request-specific metadata.

    NEVER reuses another request's request_id, thread_id, user_id, confirmation token,
    execution approval, idempotency key, or original LLM token/call counts.
    """
    out = {
        "request_id": new_request_id or f"req_{uuid.uuid4().hex[:12]}",
        "thread_id": new_thread_id,
        "answer": cached_payload.get("answer", ""),
        "sources": list(cached_payload.get("sources") or cached_payload.get("citations") or []),
        "requirement_outcomes": list(cached_payload.get("requirement_outcomes") or []),
        "limitations": list(cached_payload.get("limitations") or []),
        "completeness_status": cached_payload.get("completeness_status", "not_applicable"),
        "status": cached_payload.get("status", "passed"),
        "cache_hit": True,
        "cache_age_seconds": cache_age_seconds,
        "cache_stale": is_stale,
        # Actual usage for this request is 0 LLM calls / 0 tokens (never copy original request usage)
        "usage": {
            "model_calls_used": 0,
            "tokens_used": 0,
        },
    }
    # Explicitly strip any forbidden request-scoped keys if somehow present
    for forbidden in ("user_id", "confirmation_token", "idempotency_key", "execution_approval", "external_reference_id"):
        out.pop(forbidden, None)
    return out


class StreamingCacheAdapter:
    """Section 31: Emits validated cached responses through the streaming protocol without fake token events."""

    async def stream_cached_hit(
        self,
        cached_payload: Dict[str, Any],
        *,
        new_request_id: str,
        cache_age_seconds: Optional[float] = None,
    ) -> AsyncIterator[Dict[str, Any]]:
        envelope = reconstruct_cached_response(
            cached_payload,
            new_request_id=new_request_id,
            cache_age_seconds=cache_age_seconds,
        )
        yield {
            "event": "cached_answer",
            "request_id": envelope["request_id"],
            "answer": envelope["answer"],
            "sources": envelope["sources"],
            "limitations": envelope["limitations"],
            "cache_hit": True,
        }
        yield {
            "event": "complete",
            "request_id": envelope["request_id"],
            "complete": True,
            "usage": envelope["usage"],
        }


class LegacyResponseCacheAdapter:
    """Compatibility adapter bridging existing memory/response_cache.py callers to Node 18 CacheEngine."""

    def __init__(self, engine: CacheEngine) -> None:
        self._engine = engine

    def get(
        self,
        query: str,
        *,
        scope: Optional[Dict[str, Any]] = None,
        academic_year: Optional[str] = None,
        admission_batch: Optional[str] = None,
        programme: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        req = self._build_request(
            query,
            scope=scope,
            academic_year=academic_year,
            admission_batch=admission_batch,
            programme=programme,
        )
        res = asyncio.run(self._engine.lookup(req))
        if res.reusable and res.payload is not None:
            return reconstruct_cached_response(res.payload, cache_age_seconds=res.age_seconds, is_stale=res.is_stale)
        return None

    def set(
        self,
        query: str,
        payload: Dict[str, Any],
        *,
        scope: Optional[Dict[str, Any]] = None,
        academic_year: Optional[str] = None,
        admission_batch: Optional[str] = None,
        programme: Optional[str] = None,
        response_validated: bool = True,
        document_ids: Sequence[str] = (),
    ) -> bool:
        req = self._build_request(
            query,
            scope=scope,
            academic_year=academic_year,
            admission_batch=admission_batch,
            programme=programme,
            response_validated=response_validated,
        )
        wr = asyncio.run(self._engine.store(req, payload, document_ids=document_ids))
        return wr.stored

    @staticmethod
    def _build_request(
        query: str,
        *,
        scope: Optional[Dict[str, Any]] = None,
        academic_year: Optional[str] = None,
        admission_batch: Optional[str] = None,
        programme: Optional[str] = None,
        response_validated: bool = True,
    ) -> CacheRequest:
        roles = tuple((scope or {}).get("roles") or ("public",))
        is_pub = roles == ("public",) or roles == ("guest",)
        auth = AuthorizationContext(
            role=roles[0] if roles else "guest",
            effective_permissions=frozenset(roles),
            is_public_only=is_pub,
            server_verified=True,
        )
        ctx_in = ContextFingerprintInput(
            standalone_query=query,
            academic_year=academic_year,
            admission_batch=admission_batch,
            programme=programme,
        )
        elig_ctx = CacheEligibilityContext(
            is_public_information=is_pub,
            is_restricted_cohort=not is_pub,
            response_validated=response_validated,
        )
        return CacheRequest(
            request_id=f"legacy_{uuid.uuid4().hex[:8]}",
            cache_layer=CacheLayer.L6_FINAL_RESPONSE,
            operation="answer",
            normalized_input=query,
            authorization=auth,
            context_input=ctx_in,
            eligibility_context=elig_ctx,
        )
