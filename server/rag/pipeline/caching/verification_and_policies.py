"""Stages 18.8 & 18.10: Cache Entry Verification (15 Checks), Adaptive TTL, Admission & Negative Policies."""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from .schemas import (
    AuthorizationContext,
    CacheAdmissionStatus,
    CacheConfig,
    CacheEligibilityDecision,
    CacheEntry,
    CacheIsolationScope,
    CacheLayer,
    CacheLookupResult,
    CacheLookupStatus,
    CacheRequest,
    ContextFingerprint,
)
from .versioning_and_invalidation import VersionManager

LiveAuthCheckFn = Callable[[AuthorizationContext, CacheEntry], bool]
PlanRevalidatorFn = Callable[[dict[str, Any], CacheRequest], bool]


def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class AdaptiveTTLPolicy:
    """Computes effective TTL with hard temporal boundaries and bounded jitter.

    Effective expiration = min(policy_exp, source_validity, temporal_boundary, auth_validity).
    Jitter NEVER extends expiration beyond a hard validity boundary.
    """

    def __init__(self, config: CacheConfig, *, rng: random.Random | None = None) -> None:
        self._config = config
        self._rng = rng or random.Random()

    def base_ttl_seconds(self, policy_name: str | None) -> int:
        c = self._config
        table = {
            "embedding": c.ttl_embedding_seconds,
            "understanding": c.ttl_understanding_seconds,
            "contextual_understanding": c.ttl_contextual_understanding_seconds,
            "planning": c.ttl_planning_seconds,
            "retrieval": c.ttl_retrieval_seconds,
            "evidence": c.ttl_evidence_seconds,
            "public_response": c.ttl_public_response_seconds,
            "faculty_profile": c.ttl_faculty_profile_seconds,
            "academic_calendar": c.ttl_academic_calendar_seconds,
            "admission_deadline": c.ttl_admission_deadline_seconds,
            "upcoming_event": c.ttl_upcoming_event_seconds,
            "negative": c.ttl_negative_seconds,
        }
        return table.get(policy_name or "public_response", c.ttl_public_response_seconds)

    def compute_ttl_and_expiry(
        self,
        *,
        policy_name: str | None,
        now_utc: datetime | None = None,
        hard_expiry_utc: datetime | None = None,
        source_validity_utc: datetime | None = None,
        auth_validity_utc: datetime | None = None,
        apply_jitter: bool = True,
    ) -> tuple[int, datetime, datetime | None]:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        base_ttl = max(1, self.base_ttl_seconds(policy_name))

        # Apply bounded randomized jitter around base TTL
        if apply_jitter and self._config.ttl_jitter_ratio > 0:
            r = self._config.ttl_jitter_ratio
            factor = self._rng.uniform(1.0 - r, 1.0 + r)
            jittered_ttl = max(1, round(base_ttl * factor))
        else:
            jittered_ttl = base_ttl

        policy_exp = now + timedelta(seconds=jittered_ttl)

        # Compute earliest hard boundary
        boundaries = [
            b.astimezone(timezone.utc)
            for b in (hard_expiry_utc, source_validity_utc, auth_validity_utc)
            if b is not None
        ]
        hard_limit = min(boundaries) if boundaries else None

        # Effective expiration MUST NOT exceed hard_limit
        effective_exp = min(policy_exp, hard_limit) if hard_limit is not None else policy_exp
        effective_ttl = int((effective_exp - now).total_seconds())
        if effective_ttl <= 0:
            return 0, now, hard_limit
        return effective_ttl, effective_exp, hard_limit


class CacheEntryValidator:
    """Stage 18.8: 15-point cache entry verification engine.

    Distinguishes why a raw Redis hit was rejected rather than collapsing everything into MISS.
    """

    def __init__(
        self,
        config: CacheConfig,
        version_manager: VersionManager,
        *,
        live_auth_check: LiveAuthCheckFn | None = None,
        plan_revalidator: PlanRevalidatorFn | None = None,
    ) -> None:
        self._config = config
        self._versions = version_manager
        self._live_auth_check = live_auth_check
        self._plan_revalidator = plan_revalidator

    def verify(
        self,
        *,
        request: CacheRequest,
        eligibility: CacheEligibilityDecision,
        entry: CacheEntry,
        expected_key_fp: str,
        expected_context_fp: ContextFingerprint,
        expected_auth_fp: str,
        current_versions: dict[str, str],
        now_utc: datetime | None = None,
    ) -> CacheLookupResult:
        t0 = time.perf_counter()
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        layer = request.cache_layer

        # 1. Schema compatibility
        if entry.schema_version != request.schema_version:
            return self._reject(layer, CacheLookupStatus.SCHEMA_MISMATCH, ("schema_version_mismatch",), t0)

        # 2. Layer match
        if entry.cache_layer != layer:
            return self._reject(layer, CacheLookupStatus.CORRUPTED_ENTRY, ("cache_layer_mismatch",), t0)

        # 3. Key fingerprint match
        if entry.key_fingerprint != expected_key_fp:
            return self._reject(layer, CacheLookupStatus.CORRUPTED_ENTRY, ("key_fingerprint_mismatch",), t0)

        # 4. Isolation scope compatibility (never allow restricted entry into public or cross-scope reuse)
        if entry.isolation_scope != eligibility.isolation_scope:
            return self._reject(layer, CacheLookupStatus.AUTHORIZATION_MISMATCH, ("isolation_scope_mismatch",), t0)

        # 5. Authorization fingerprint match
        if entry.authorization_fingerprint != expected_auth_fp:
            return self._reject(layer, CacheLookupStatus.AUTHORIZATION_MISMATCH, ("authorization_fingerprint_mismatch",), t0)

        # 6. Current authorization live recheck (never treat cached auth as permanent)
        if self._config.require_authorization_recheck and self._live_auth_check is not None:
            try:
                allowed = bool(self._live_auth_check(request.authorization, entry))
            except Exception:  # noqa: BLE001 -- fail closed on live authorization callback error
                # Fail closed on authorization service failure!
                allowed = False
            if not allowed:
                return self._reject(layer, CacheLookupStatus.AUTHORIZATION_MISMATCH, ("live_authorization_denied",), t0)

        # 7. Context fingerprint match
        if entry.context_fingerprint != expected_context_fp.digest:
            return self._reject(layer, CacheLookupStatus.CONTEXT_MISMATCH, ("context_fingerprint_mismatch",), t0)

        # 8. Required dependency versions match
        if self._config.require_version_verification:
            for req_v in eligibility.required_versions:
                if req_v not in entry.dependency_versions or entry.dependency_versions.get(req_v) != current_versions.get(req_v):
                    return self._reject(
                        layer,
                        CacheLookupStatus.VERSION_MISMATCH,
                        (f"version_mismatch:{req_v}",),
                        t0,
                    )
            if entry.dependency_versions != current_versions:
                return self._reject(layer, CacheLookupStatus.VERSION_MISMATCH, ("dependency_vector_mismatch",), t0)

        # 9. Document availability / revocation check (never stale-acceptable!)
        for doc_id in entry.document_ids:
            if self._versions.is_document_revoked(doc_id):
                return self._reject(layer, CacheLookupStatus.INVALIDATED, (f"document_revoked:{doc_id}",), t0)

        # 10. Academic applicability preservation
        ci = request.context_input
        if ci.academic_year and entry.academic_year and entry.academic_year != ci.academic_year:
            return self._reject(layer, CacheLookupStatus.CONTEXT_MISMATCH, ("academic_year_mismatch",), t0)
        if ci.admission_batch and entry.admission_batch and entry.admission_batch != ci.admission_batch:
            return self._reject(layer, CacheLookupStatus.CONTEXT_MISMATCH, ("admission_batch_mismatch",), t0)
        if ci.programme and entry.programme and entry.programme.lower() != ci.programme.lower():
            return self._reject(layer, CacheLookupStatus.CONTEXT_MISMATCH, ("programme_mismatch",), t0)

        # 11. Expiration & hard validity boundary check (plus optional stale-while-revalidate)
        created_dt = _parse_iso_utc(entry.created_at) or now
        expires_dt = _parse_iso_utc(entry.expires_at)
        hard_dt = _parse_iso_utc(entry.hard_expiry_utc)
        age_seconds = max(0.0, (now - created_dt).total_seconds())
        is_stale = False

        if hard_dt is not None and now >= hard_dt:
            return self._reject(layer, CacheLookupStatus.EXPIRED, ("hard_validity_boundary_exceeded",), t0)

        if expires_dt is not None and now >= expires_dt:
            # Stale reuse allowed ONLY when explicitly enabled, low-risk public category, and within max_stale_seconds
            high_risk_cats = {"admission_deadline", "upcoming_event", "academic_calendar", "fees", "exam_schedule"}
            stale_ok = (
                self._config.stale_response_reuse_enabled
                and request.allow_stale_fallback
                and entry.isolation_scope == CacheIsolationScope.PUBLIC_SHARED
                and request.eligibility_context.information_category not in high_risk_cats
                and (now - expires_dt).total_seconds() <= self._config.max_stale_seconds
            )
            if not stale_ok:
                return self._reject(layer, CacheLookupStatus.EXPIRED, ("entry_expired",), t0)
            is_stale = True

        # 12. Validation status check (L6 final responses must be validated)
        if (
            layer == CacheLayer.L6_FINAL_RESPONSE
            and entry.validation_status not in ("valid", "repaired")
            and not self._config.allow_unvalidated_response_cache
        ):
            return self._reject(layer, CacheLookupStatus.VALIDATION_FAILED, ("unvalidated_cached_response",), t0)

        # 13. Citation integrity check for L6 responses
        if layer == CacheLayer.L6_FINAL_RESPONSE:
            cites = entry.payload.get("citations") or entry.payload.get("sources")
            if cites is not None and not isinstance(cites, list):
                return self._reject(layer, CacheLookupStatus.CORRUPTED_ENTRY, ("malformed_citations",), t0)

        # 14. Completeness check (do not satisfy completeness_required=True with incomplete entry)
        if ci.completeness_required and entry.completeness_status in ("incomplete", "unknown"):
            return self._reject(layer, CacheLookupStatus.VALIDATION_FAILED, ("insufficient_completeness",), t0)

        # 15. L3 Planning revalidation hook (cached plans MUST pass current Node 13 validation)
        if layer == CacheLayer.L3_PLANNING and self._plan_revalidator is not None:
            try:
                plan_ok = bool(self._plan_revalidator(entry.payload, request))
            except Exception:  # noqa: BLE001 -- fail closed on plan revalidator error
                plan_ok = False
            if not plan_ok:
                return self._reject(layer, CacheLookupStatus.VALIDATION_FAILED, ("cached_plan_failed_current_validation",), t0)

        return CacheLookupResult(
            status=CacheLookupStatus.HIT,
            payload=dict(entry.payload),
            cache_layer=layer,
            reason_codes=("stale_while_revalidate",) if is_stale else ("validated_hit",),
            requires_revalidation=eligibility.requires_revalidation,
            age_seconds=round(age_seconds, 3),
            entry=entry,
            is_stale=is_stale,
            lookup_latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    @staticmethod
    def _reject(
        layer: CacheLayer,
        status: CacheLookupStatus,
        reasons: tuple[str, ...],
        t0: float,
    ) -> CacheLookupResult:
        return CacheLookupResult(
            status=status,
            payload=None,
            cache_layer=layer,
            reason_codes=reasons,
            lookup_latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )


_PROHIBITED_SHARED_KEYS = frozenset({
    "api_key",
    "password",
    "access_token",
    "refresh_token",
    "secret_key",
    "private_key",
})
_SECRET_VALUE_PREFIXES = ("gsk_", "AIza", "sk-", "Bearer ")


def _payload_contains_prohibited_secrets(obj: Any) -> bool:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in _PROHIBITED_SHARED_KEYS and v:
                return True
            if _payload_contains_prohibited_secrets(v):
                return True
    elif isinstance(obj, (list, tuple)):
        return any(_payload_contains_prohibited_secrets(x) for x in obj)
    elif isinstance(obj, str):
        for marker in _SECRET_VALUE_PREFIXES:
            if marker in obj:
                return True
    return False


class CacheAdmissionPolicy:
    """Stage 18.10: Selective admission controlling what enters Redis."""

    def __init__(self, config: CacheConfig) -> None:
        self._config = config

    def evaluate(
        self,
        *,
        request: CacheRequest,
        eligibility: CacheEligibilityDecision,
        payload: dict[str, Any],
        serialized_bytes: int,
        ttl_seconds: int,
        memory_pressure: bool = False,
        version_drifted: bool = False,
    ) -> tuple[CacheAdmissionStatus, tuple[str, ...]]:
        if not eligibility.write_allowed:
            return CacheAdmissionStatus.REJECTED_INELIGIBLE, eligibility.reason_codes

        if version_drifted:
            return CacheAdmissionStatus.REJECTED_UNSTABLE, ("dependency_version_drifted_during_compute",)

        if ttl_seconds <= 0:
            return CacheAdmissionStatus.REJECTED_UNSTABLE, ("effective_ttl_zero_or_expired",)

        if serialized_bytes > self._config.max_entry_bytes:
            return CacheAdmissionStatus.REJECTED_OVERSIZED, (f"payload_exceeds_max_bytes:{serialized_bytes}",)

        if memory_pressure:
            return CacheAdmissionStatus.REJECTED_MEMORY_PRESSURE, ("backend_memory_pressure",)

        if eligibility.isolation_scope in (
            CacheIsolationScope.PUBLIC_SHARED,
            CacheIsolationScope.AUTHORIZATION_COHORT,
        ) and _payload_contains_prohibited_secrets(payload):
            return CacheAdmissionStatus.REJECTED_INELIGIBLE, ("prohibited_secret_or_token_in_payload",)

        if request.cache_layer == CacheLayer.L6_FINAL_RESPONSE:
            if not request.eligibility_context.response_validated and not self._config.allow_unvalidated_response_cache:
                return CacheAdmissionStatus.REJECTED_UNVALIDATED, ("response_not_validated",)
            if not payload.get("answer"):
                return CacheAdmissionStatus.REJECTED_UNVALIDATED, ("empty_response_payload",)

        # Negative cache must be confirmed absence, never failure
        if request.cache_layer == CacheLayer.L7_NEGATIVE_RETRIEVAL:
            ctx = request.eligibility_context
            if not ctx.is_negative_confirmed_absence or ctx.is_provider_failure or ctx.is_auth_failure:
                return CacheAdmissionStatus.REJECTED_INELIGIBLE, ("negative_cache_requires_confirmed_absence",)

        return CacheAdmissionStatus.ADMITTED, ("admitted",)
