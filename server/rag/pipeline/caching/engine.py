"""Stage 18.12 Metrics & Central Node 18 CacheEngine Orchestrator."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timezone
from typing import Any

from .backend import (
    CacheBackend,
    CacheBackendError,
    CacheCorruptedPayloadError,
    CachePayloadTooLargeError,
    CircuitBreaker,
    InMemoryCacheBackend,
    SafeSerializer,
)
from .coordination_and_semantic import (
    OptionalSemanticCache,
    SemanticEquivalenceGuard,
    SingleFlightCoordinator,
)
from .eligibility import CacheEligibilityEngine, CacheLayerSelector
from .fingerprinting import (
    AuthorizationScopeBuilder,
    CanonicalKeyBuilder,
    ContextFingerprintBuilder,
)
from .schemas import (
    NODE18_SCHEMA_VERSION,
    CacheAdmissionStatus,
    CacheConfig,
    CacheDiagnostics,
    CacheEligibilityDecision,
    CacheEntry,
    CacheLayer,
    CacheLookupResult,
    CacheLookupStatus,
    CacheRequest,
    CacheWriteResult,
    InvalidationEvent,
    LayerMetrics,
)
from .verification_and_policies import (
    AdaptiveTTLPolicy,
    CacheAdmissionPolicy,
    CacheEntryValidator,
    LiveAuthCheckFn,
    PlanRevalidatorFn,
)
from .versioning_and_invalidation import InvalidationManager, VersionManager

logger = logging.getLogger(__name__)


class CacheMetricsCollector:
    """Stage 18.12: Privacy-safe per-layer telemetry (no raw queries, keys, or PII)."""

    def __init__(self) -> None:
        self._by_layer: dict[CacheLayer, LayerMetrics] = {layer: LayerMetrics() for layer in CacheLayer}
        self._total_requests: int = 0
        self._requests_with_useful_reuse: int = 0
        self._eligible_concurrent_duplicates: int = 0

    def layer(self, cache_layer: CacheLayer) -> LayerMetrics:
        return self._by_layer[cache_layer]

    def record_request(self, *, had_useful_reuse: bool) -> None:
        self._total_requests += 1
        if had_useful_reuse:
            self._requests_with_useful_reuse += 1

    def record_concurrent_duplicate(self, *, coalesced: bool, cache_layer: CacheLayer) -> None:
        self._eligible_concurrent_duplicates += 1
        if coalesced:
            self._by_layer[cache_layer].coalesced_requests += 1

    def record_lookup_status(
        self,
        cache_layer: CacheLayer,
        status: CacheLookupStatus,
        *,
        raw_hit: bool = False,
        useful: bool = False,
        latency_ms: float = 0.0,
        avoided_llm_calls: int = 0,
        avoided_retrievals: int = 0,
        avoided_tokens: int = 0,
    ) -> None:
        m = self._by_layer[cache_layer]
        m.lookups += 1
        m.total_lookup_latency_ms += latency_ms
        if raw_hit:
            m.raw_hits += 1
        if status == CacheLookupStatus.HIT:
            m.validated_hits += 1
            if useful:
                m.useful_hits += 1
                m.avoided_llm_calls += avoided_llm_calls
                m.avoided_retrievals += avoided_retrievals
                m.avoided_tokens += avoided_tokens
        elif status == CacheLookupStatus.MISS:
            m.misses += 1
        elif status == CacheLookupStatus.BYPASSED:
            m.bypasses += 1
        elif status == CacheLookupStatus.EXPIRED:
            m.expired += 1
        elif status == CacheLookupStatus.INVALIDATED:
            m.invalidated += 1
        elif status == CacheLookupStatus.CONTEXT_MISMATCH:
            m.context_mismatches += 1
        elif status == CacheLookupStatus.AUTHORIZATION_MISMATCH:
            m.authorization_mismatches += 1
        elif status == CacheLookupStatus.VERSION_MISMATCH:
            m.version_mismatches += 1
        elif status == CacheLookupStatus.CORRUPTED_ENTRY:
            m.corrupted_entries += 1
        elif status == CacheLookupStatus.SCHEMA_MISMATCH:
            m.schema_mismatches += 1
        elif status == CacheLookupStatus.VALIDATION_FAILED:
            m.validation_failures += 1
        elif status == CacheLookupStatus.REDIS_UNAVAILABLE:
            m.redis_failures += 1

    def record_write(
        self,
        cache_layer: CacheLayer,
        result: CacheWriteResult,
    ) -> None:
        m = self._by_layer[cache_layer]
        m.write_attempts += 1
        m.total_write_latency_ms += result.write_latency_ms
        if result.stored:
            m.writes_succeeded += 1
            m.total_entry_bytes += result.payload_bytes
        else:
            m.admission_rejections += 1

    def build_diagnostics(self, *, circuit_breaker_open: bool) -> CacheDiagnostics:
        total_lookups = sum(m.lookups for m in self._by_layer.values())
        total_useful = sum(m.useful_hits for m in self._by_layer.values())
        total_coalesced = sum(m.coalesced_requests for m in self._by_layer.values())
        overall_benefit = (
            self._requests_with_useful_reuse / self._total_requests
            if self._total_requests > 0
            else (total_useful / total_lookups if total_lookups > 0 else 0.0)
        )
        coal_eff = (
            total_coalesced / self._eligible_concurrent_duplicates
            if self._eligible_concurrent_duplicates > 0
            else 0.0
        )
        by_layer_dict: dict[str, dict[str, Any]] = {}
        for layer, m in self._by_layer.items():
            by_layer_dict[layer.value] = {
                "lookups": m.lookups,
                "raw_hits": m.raw_hits,
                "validated_hits": m.validated_hits,
                "useful_hits": m.useful_hits,
                "misses": m.misses,
                "bypasses": m.bypasses,
                "eligible_hit_rate": round(m.eligible_hit_rate, 4),
                "useful_hit_rate": round(m.useful_hit_rate, 4),
                "admission_rate": round(m.admission_rate, 4),
                "version_mismatches": m.version_mismatches,
                "authorization_mismatches": m.authorization_mismatches,
                "context_mismatches": m.context_mismatches,
                "corrupted_entries": m.corrupted_entries,
                "redis_failures": m.redis_failures,
                "coalesced_requests": m.coalesced_requests,
                "avoided_llm_calls": m.avoided_llm_calls,
                "avoided_retrievals": m.avoided_retrievals,
                "avoided_tokens": m.avoided_tokens,
            }
        return CacheDiagnostics(
            schema_version=NODE18_SCHEMA_VERSION,
            overall_cache_benefit_rate=round(overall_benefit, 4),
            coalescing_efficiency=round(coal_eff, 4),
            total_lookups=total_lookups,
            total_useful_hits=total_useful,
            total_avoided_llm_calls=sum(m.avoided_llm_calls for m in self._by_layer.values()),
            total_avoided_retrievals=sum(m.avoided_retrievals for m in self._by_layer.values()),
            total_avoided_tokens=sum(m.avoided_tokens for m in self._by_layer.values()),
            circuit_breaker_open=circuit_breaker_open,
            by_layer=by_layer_dict,
        )


class CacheEngine:
    """Central Node 18 Context-Aware Multi-Level Cache Management Engine."""

    def __init__(
        self,
        *,
        config: CacheConfig | None = None,
        backend: CacheBackend | None = None,
        version_manager: VersionManager | None = None,
        live_auth_check: LiveAuthCheckFn | None = None,
        plan_revalidator: PlanRevalidatorFn | None = None,
        ttl_policy: AdaptiveTTLPolicy | None = None,
    ) -> None:
        self.config = config or CacheConfig()
        self.backend: CacheBackend = backend if backend is not None else InMemoryCacheBackend()
        self.version_manager = version_manager or VersionManager()
        self.layer_selector = CacheLayerSelector()
        self.eligibility_engine = CacheEligibilityEngine(self.config, self.layer_selector)
        self.context_builder = ContextFingerprintBuilder(hmac_secret=self.config.hmac_secret)
        self.auth_builder = AuthorizationScopeBuilder(hmac_secret=self.config.hmac_secret)
        self.key_builder = CanonicalKeyBuilder(self.config)
        self.serializer = SafeSerializer(self.config)
        self.circuit_breaker = CircuitBreaker(
            failure_threshold=self.config.circuit_breaker_failure_threshold,
            cooldown_seconds=self.config.circuit_breaker_cooldown_seconds,
        )
        self.entry_validator = CacheEntryValidator(
            self.config,
            self.version_manager,
            live_auth_check=live_auth_check,
            plan_revalidator=plan_revalidator,
        )
        self.ttl_policy = ttl_policy or AdaptiveTTLPolicy(self.config)
        self.admission_policy = CacheAdmissionPolicy(self.config)
        self.invalidation_manager = InvalidationManager(self.config, self.backend, self.version_manager)
        self.singleflight = SingleFlightCoordinator(self.config, self.backend)
        self.semantic_cache = OptionalSemanticCache(self.config, SemanticEquivalenceGuard())
        self.metrics = CacheMetricsCollector()

    def build_key_context(
        self,
        request: CacheRequest,
        eligibility: CacheEligibilityDecision,
    ) -> tuple[str, str, Any, str, dict[str, str]]:
        include_fmt = request.cache_layer == CacheLayer.L6_FINAL_RESPONSE
        ctx_fp = self.context_builder.build(request.context_input, include_format=include_fmt)
        auth_fp = self.auth_builder.build_fingerprint(request.authorization, eligibility.isolation_scope)
        dep_versions = self.version_manager.snapshot_for_layer(
            request.cache_layer, override=request.dependency_versions
        )
        key, key_fp = self.key_builder.build(
            request=request,
            context_fp=ctx_fp,
            auth_fp=auth_fp,
            dependency_versions=dep_versions,
        )
        return key, key_fp, ctx_fp, auth_fp, dep_versions

    async def lookup(
        self,
        request: CacheRequest,
        *,
        now_utc: datetime | None = None,
        count_as_useful: bool = True,
        record_metrics: bool = True,
    ) -> CacheLookupResult:
        t0 = time.perf_counter()
        eligibility = self.eligibility_engine.evaluate(request)
        if not eligibility.read_allowed:
            lat = round((time.perf_counter() - t0) * 1000.0, 3)
            if record_metrics:
                self.metrics.record_lookup_status(request.cache_layer, CacheLookupStatus.BYPASSED, latency_ms=lat)
            return CacheLookupResult(
                status=CacheLookupStatus.BYPASSED,
                payload=None,
                cache_layer=request.cache_layer,
                reason_codes=eligibility.reason_codes,
                lookup_latency_ms=lat,
            )

        key, key_fp, ctx_fp, auth_fp, dep_versions = self.build_key_context(request, eligibility)

        if not self.circuit_breaker.allow_request():
            lat = round((time.perf_counter() - t0) * 1000.0, 3)
            if record_metrics:
                self.metrics.record_lookup_status(request.cache_layer, CacheLookupStatus.REDIS_UNAVAILABLE, latency_ms=lat)
            return CacheLookupResult(
                status=CacheLookupStatus.REDIS_UNAVAILABLE,
                payload=None,
                cache_layer=request.cache_layer,
                reason_codes=("circuit_breaker_open",),
                lookup_latency_ms=lat,
            )


        # Bounded Redis get (respects max_retries and operation_timeout_ms)
        blob: bytes | None = None
        last_err: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            try:
                blob = await asyncio.wait_for(
                    self.backend.get(key),
                    timeout=self.config.operation_timeout_ms / 1000.0,
                )
                self.circuit_breaker.record_success()
                last_err = None
                break
            except (CacheBackendError, asyncio.TimeoutError) as exc:
                last_err = exc
                self.circuit_breaker.record_failure()
                if self.circuit_breaker.is_open:
                    break
            except BaseException:
                # Cancellation and unexpected backend errors must settle the
                # half-open probe before the original exception propagates.
                self.circuit_breaker.record_failure()
                raise

        if last_err is not None:
            lat = round((time.perf_counter() - t0) * 1000.0, 3)
            if record_metrics:
                self.metrics.record_lookup_status(request.cache_layer, CacheLookupStatus.REDIS_UNAVAILABLE, latency_ms=lat)
            return CacheLookupResult(
                status=CacheLookupStatus.REDIS_UNAVAILABLE,
                payload=None,
                cache_layer=request.cache_layer,
                reason_codes=(f"backend_error:{type(last_err).__name__}",),
                lookup_latency_ms=lat,
            )

        if blob is None:
            lat = round((time.perf_counter() - t0) * 1000.0, 3)
            if record_metrics:
                self.metrics.record_lookup_status(request.cache_layer, CacheLookupStatus.MISS, latency_ms=lat)
            return CacheLookupResult(
                status=CacheLookupStatus.MISS,
                payload=None,
                cache_layer=request.cache_layer,
                reason_codes=("cache_miss",),
                lookup_latency_ms=lat,
            )

        # Raw Redis hit obtained -> deserialize safely and verify all 15 checks
        try:
            entry = self.serializer.deserialize(blob)
        except CacheCorruptedPayloadError as exc:
            lat = round((time.perf_counter() - t0) * 1000.0, 3)
            if record_metrics:
                self.metrics.record_lookup_status(
                    request.cache_layer, CacheLookupStatus.CORRUPTED_ENTRY, raw_hit=True, latency_ms=lat
                )
            # Safely evict corrupted entry
            try:
                await self.backend.delete(key)
            except Exception:
                logger.debug("Corrupted cache entry eviction failed", exc_info=True)
            return CacheLookupResult(
                status=CacheLookupStatus.CORRUPTED_ENTRY,
                payload=None,
                cache_layer=request.cache_layer,
                reason_codes=(str(exc),),
                lookup_latency_ms=lat,
            )

        verified = self.entry_validator.verify(
            request=request,
            eligibility=eligibility,
            entry=entry,
            expected_key_fp=key_fp,
            expected_context_fp=ctx_fp,
            expected_auth_fp=auth_fp,
            current_versions=dep_versions,
            now_utc=now_utc,
        )
        if verified.reusable and not await self.invalidation_manager.documents_available(entry.document_ids):
            verified = CacheLookupResult(
                status=CacheLookupStatus.INVALIDATED,
                payload=None, cache_layer=request.cache_layer,
                reason_codes=("shared_document_revoked_or_unavailable",),
            )
        lat = round((time.perf_counter() - t0) * 1000.0, 3)
        if record_metrics:
            self.metrics.record_lookup_status(
                request.cache_layer,
                verified.status,
                raw_hit=True,
                useful=(verified.reusable and count_as_useful),
                latency_ms=lat,
                avoided_llm_calls=request.estimated_llm_calls_saved if verified.reusable else 0,
                avoided_retrievals=request.estimated_retrievals_saved if verified.reusable else 0,
                avoided_tokens=request.estimated_tokens_saved if verified.reusable else 0,
            )
        return CacheLookupResult(
            status=verified.status,
            payload=verified.payload,
            cache_layer=verified.cache_layer,
            reason_codes=verified.reason_codes,
            requires_revalidation=verified.requires_revalidation,
            age_seconds=verified.age_seconds,
            entry=verified.entry,
            is_stale=verified.is_stale,
            lookup_latency_ms=lat,
        )

    async def store(
        self,
        request: CacheRequest,
        payload: dict[str, Any],
        *,
        dependency_snapshot: dict[str, str] | None = None,
        invalidation_revision: bytes | None = None,
        document_ids: Sequence[str] = (),
        provenance_refs: Sequence[str] = (),
        validation_status: str = "valid",
        now_utc: datetime | None = None,
    ) -> CacheWriteResult:
        t0 = time.perf_counter()
        eligibility = self.eligibility_engine.evaluate(request)
        if not eligibility.write_allowed:
            res = CacheWriteResult(
                admission_status=CacheAdmissionStatus.REJECTED_INELIGIBLE,
                stored=False,
                cache_layer=request.cache_layer,
                reason_codes=eligibility.reason_codes,
                write_latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
            self.metrics.record_write(request.cache_layer, res)
            return res

        # Stale-write race protection: reject write if dependency versions drifted during computation
        drifted = (
            dependency_snapshot is not None
            and self.version_manager.has_drifted(
                request.cache_layer, dependency_snapshot, override=request.dependency_versions
            )
        )
        if drifted:
            res = CacheWriteResult(
                admission_status=CacheAdmissionStatus.REJECTED_UNSTABLE,
                stored=False,
                cache_layer=request.cache_layer,
                reason_codes=("dependency_version_drifted_during_compute",),
                write_latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
            self.metrics.record_write(request.cache_layer, res)
            return res

        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        ectx = request.eligibility_context
        ttl_s, exp_dt, hard_dt = self.ttl_policy.compute_ttl_and_expiry(
            policy_name=eligibility.ttl_policy,
            now_utc=now,
            hard_expiry_utc=ectx.hard_expiry_utc,
            source_validity_utc=ectx.source_validity_utc,
            auth_validity_utc=ectx.auth_validity_utc,
        )

        key, key_fp, ctx_fp, auth_fp, dep_versions = self.build_key_context(request, eligibility)
        digest = self.serializer.compute_payload_digest(payload)
        ci = request.context_input
        entry = CacheEntry(
            schema_version=request.schema_version,
            cache_layer=request.cache_layer,
            isolation_scope=eligibility.isolation_scope,
            key_fingerprint=key_fp,
            payload=dict(payload),
            payload_digest=digest,
            created_at=now.isoformat(),
            expires_at=exp_dt.isoformat(),
            dependency_versions=dep_versions,
            context_fingerprint=ctx_fp.digest,
            authorization_fingerprint=auth_fp,
            provenance_refs=list(provenance_refs),
            document_ids=list(document_ids),
            completeness_status=ectx.completeness_status,
            validation_status=validation_status,
            academic_year=ci.academic_year,
            admission_batch=ci.admission_batch,
            programme=ci.programme,
            hard_expiry_utc=hard_dt.isoformat() if hard_dt else None,
        )

        try:
            blob = self.serializer.serialize(entry)
        except CachePayloadTooLargeError as exc:
            res = CacheWriteResult(
                admission_status=CacheAdmissionStatus.REJECTED_OVERSIZED,
                stored=False,
                cache_layer=request.cache_layer,
                reason_codes=(str(exc),),
                write_latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
            self.metrics.record_write(request.cache_layer, res)
            return res

        adm_status, adm_reasons = self.admission_policy.evaluate(
            request=request,
            eligibility=eligibility,
            payload=payload,
            serialized_bytes=len(blob),
            ttl_seconds=ttl_s,
            memory_pressure=self.backend.memory_pressure(),
            version_drifted=False,
        )
        if adm_status != CacheAdmissionStatus.ADMITTED:
            res = CacheWriteResult(
                admission_status=adm_status,
                stored=False,
                cache_layer=request.cache_layer,
                payload_bytes=len(blob),
                reason_codes=adm_reasons,
                write_latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
            self.metrics.record_write(request.cache_layer, res)
            return res

        if not self.circuit_breaker.allow_request():
            res = CacheWriteResult(
                admission_status=CacheAdmissionStatus.REJECTED_UNSTABLE,
                stored=False,
                cache_layer=request.cache_layer,
                reason_codes=("circuit_breaker_open",),
                write_latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )
            self.metrics.record_write(request.cache_layer, res)
            return res

        stored = False
        try:
            stored = await asyncio.wait_for(
                self.invalidation_manager.publish(key, blob, ttl_s, document_ids, invalidation_revision),
                timeout=self.config.operation_timeout_ms / 1000.0,
            )
            self.circuit_breaker.record_success()
        except (CacheBackendError, asyncio.TimeoutError):
            self.circuit_breaker.record_failure()
            stored = False
        except BaseException:
            self.circuit_breaker.record_failure()
            raise

        res = CacheWriteResult(
            admission_status=CacheAdmissionStatus.ADMITTED if stored else CacheAdmissionStatus.REJECTED_UNSTABLE,
            stored=stored,
            cache_layer=request.cache_layer,
            key=key if stored else None,
            ttl_seconds=ttl_s if stored else 0,
            payload_bytes=len(blob),
            reason_codes=("stored",) if stored else ("backend_write_failed",),
            write_latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )
        self.metrics.record_write(request.cache_layer, res)
        return res

    async def get_or_compute(
        self,
        request: CacheRequest,
        compute_fn: Callable[[], Awaitable[dict[str, Any]]],
        *,
        document_ids_extractor: Callable[[dict[str, Any]], Sequence[str]] | None = None,
        use_distributed_lock: bool = False,
    ) -> tuple[dict[str, Any], CacheLookupResult, CacheWriteResult | None]:
        """Cache-aside get_or_compute with single-flight coalescing and stale-write race guard."""
        eligibility = self.eligibility_engine.evaluate(request)
        if not eligibility.read_allowed:
            # Never coalesce ineligible/private/side-effecting requests
            self.metrics.record_lookup_status(request.cache_layer, CacheLookupStatus.BYPASSED)
            result = await compute_fn()
            self.metrics.record_request(had_useful_reuse=False)
            return (
                result,
                CacheLookupResult(
                    status=CacheLookupStatus.BYPASSED,
                    payload=None,
                    cache_layer=request.cache_layer,
                    reason_codes=eligibility.reason_codes,
                ),
                None,
            )

        first = await self.lookup(request)
        if first.reusable and first.payload is not None:
            self.metrics.record_request(had_useful_reuse=True)
            return first.payload, first, None

        key, _, _, _, dep_snapshot = self.build_key_context(request, eligibility)

        async def _poll_cache() -> tuple[dict[str, Any], CacheWriteResult | None] | None:
            polled = await self.lookup(request, count_as_useful=False, record_metrics=False)
            if polled.reusable and polled.payload is not None:
                return polled.payload, None
            return None

        async def _leader_work() -> tuple[dict[str, Any], CacheWriteResult | None]:
            # Second lookup inside single-flight leader (do not double-count miss metrics)
            second = await self.lookup(request, count_as_useful=False, record_metrics=False)
            if second.reusable and second.payload is not None:
                return second.payload, None

            revision = await self.invalidation_manager.current_revision() if document_ids_extractor else None
            computed = await compute_fn()
            doc_ids = tuple(document_ids_extractor(computed)) if document_ids_extractor else ()
            if doc_ids and revision is None:
                return computed, None
            write_res = await self.store(
                request,
                computed,
                dependency_snapshot=dep_snapshot,
                invalidation_revision=revision,
                document_ids=doc_ids,
            )
            return computed, write_res

        (payload, write_res), was_coalesced = await self.singleflight.execute(
            key,
            _leader_work,
            allow_coalesce=not request.eligibility_context.is_side_effecting_action,
            use_distributed_lock=use_distributed_lock,
            poll_fn=_poll_cache if use_distributed_lock else None,
        )
        if was_coalesced:
            self.metrics.record_concurrent_duplicate(coalesced=True, cache_layer=request.cache_layer)
            self.metrics.record_request(had_useful_reuse=True)
        else:
            self.metrics.record_request(had_useful_reuse=False)
        return payload, first, write_res

    async def execute_compound_requirements(
        self,
        requirements: Sequence[tuple[CacheRequest, Callable[[], Awaitable[dict[str, Any]]]]],
    ) -> list[tuple[str, dict[str, Any], CacheLookupStatus]]:
        """Section 21: Requirement-level caching for mixed public/private compound queries.

        Preserves original requirement order and executes non-cacheable requirements normally.
        """
        async def _run_one(
            req: CacheRequest, fn: Callable[[], Awaitable[dict[str, Any]]]
        ) -> tuple[str, dict[str, Any], CacheLookupStatus]:
            payload, lookup_res, _ = await self.get_or_compute(req, fn)
            return req.requirement_id or req.request_id, payload, lookup_res.status

        tasks = [_run_one(req, fn) for req, fn in requirements]
        return list(await asyncio.gather(*tasks))

    async def invalidate_document(
        self, document_id: str, *, bump_kb_version: str | None = None, revoke: bool = False
    ) -> InvalidationEvent:
        return await self.invalidation_manager.invalidate_document(
            document_id, bump_kb_version=bump_kb_version, revoke=revoke
        )

    async def invalidate_version(self, field_name: str, new_version: str) -> InvalidationEvent:
        return await self.invalidation_manager.invalidate_version(field_name, new_version)

    def build_diagnostics(self) -> CacheDiagnostics:
        return self.metrics.build_diagnostics(circuit_breaker_open=self.circuit_breaker.is_open)
