"""Consolidated Node 18 concurrency, resilience, mutations, properties, and integration tests."""


from __future__ import annotations

import asyncio
import pytest
from pipeline.caching import (
    CacheAdmissionStatus,
    CacheConfig,
    CacheEligibilityContext,
    CacheLayer,
    CacheLookupStatus,
    LegacyResponseCacheAdapter,
    StreamingCacheAdapter,
    node17_to_cache_eligibility,
    reconstruct_cached_response,
)
from pipeline.execution_routing import (
    ExecutionRoute,
    ExecutionSemantics,
)
from pipeline.tests.node17_execution_routing.conftest import (
    make_exec_input as make_n17_input,
)
from pipeline.tests.node17_execution_routing.conftest import (
    make_unit as make_n17_unit,
)
from pipeline.tests.node17_execution_routing.conftest import (
    make_wired_engine as make_n17_engine,
)
from .conftest import make_auth, make_engine, make_req
import builtins
import time
import zlib
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import patch
from pipeline.caching import (
    NODE18_SCHEMA_VERSION,
    AdaptiveTTLPolicy,
    AuthorizationScopeBuilder,
    CacheConfig,
    CacheDependencyVersions,
    CacheEligibilityContext,
    CacheEntry,
    CacheIsolationScope,
    CacheLayer,
    CacheLookupStatus,
    CanonicalKeyBuilder,
    CircuitBreaker,
    ContextFingerprintBuilder,
    OptionalSemanticCache,
    RedisCacheBackend,
    SafeSerializer,
    SemanticEquivalenceGuard,
    SemanticFrame,
)
from pipeline.caching.backend import (
    CacheCorruptedPayloadError,
    CachePayloadTooLargeError,
)
from .conftest import make_auth, make_ctx, make_engine, make_req




# ── test_concurrency_resilience_mutations_and_integration ──

class TestRedisReliabilityAndConcurrencyC51ToC60:
    """C51–C60: Redis outage/timeout, circuit breaker, corrupted/oversized payloads, single-flight, locks."""

    def test_c51_c52_redis_unavailable_and_timeout_degrade_safely_with_circuit_breaker(self):
        cfg = CacheConfig(operation_timeout_ms=30, max_retries=0, circuit_breaker_failure_threshold=2)
        eng, be, _ = make_engine(config=cfg)
        be.fail_reads = ConnectionError("Redis connection refused")

        r1 = asyncio.run(eng.lookup(make_req("IE406")))
        r2 = asyncio.run(eng.lookup(make_req("IE406")))
        assert r1.status == CacheLookupStatus.REDIS_UNAVAILABLE
        assert r2.status == CacheLookupStatus.REDIS_UNAVAILABLE
        assert eng.circuit_breaker.is_open is True

        # Timeout test
        eng_t, be_t, _ = make_engine(config=CacheConfig(operation_timeout_ms=25, max_retries=0))
        be_t.read_delay_s = 0.08
        rt = asyncio.run(eng_t.lookup(make_req("IE406")))
        assert rt.status == CacheLookupStatus.REDIS_UNAVAILABLE

    def test_c53_c54_corrupted_and_oversized_entries_rejected(self):
        eng, be, _ = make_engine(config=CacheConfig(max_entry_bytes=512))
        req = make_req("IE406 grading")
        elig = eng.eligibility_engine.evaluate(req)
        key, _ = eng.build_key_context(req, elig)[:2]

        # C53: Corrupted raw bytes rejected and evicted
        be.raw_put(key, b"NOT_VALID_AURA_CACHE_BYTES!!!")
        res = asyncio.run(eng.lookup(req))
        assert res.status == CacheLookupStatus.CORRUPTED_ENTRY
        assert asyncio.run(be.get(key)) is None

        # C54: Oversized payload rejected by admission policy
        huge = {"answer": "X" * 20000, "sources": ["d1"]}
        wr = asyncio.run(eng.store(req, huge))
        assert wr.stored is False
        assert wr.admission_status == CacheAdmissionStatus.REJECTED_OVERSIZED

    def test_c55_c56_c58_singleflight_coalescing_leader_failure_and_auth_isolation(self):
        eng, _, _ = make_engine()
        compute_calls = 0

        async def slow_compute():
            nonlocal compute_calls
            compute_calls += 1
            await asyncio.sleep(0.05)
            return {"answer": "Coalesced public answer", "sources": ["d1"]}

        async def run_burst():
            reqs = [make_req("Popular admission FAQ", request_id=f"req_{i}") for i in range(10)]
            return await asyncio.gather(*(eng.get_or_compute(r, slow_compute, use_distributed_lock=True) for r in reqs))

        results = asyncio.run(run_burst())
        assert compute_calls == 1
        assert all(r[0]["answer"] == "Coalesced public answer" for r in results)
        assert eng.singleflight.coalesced_count >= 9

        # C56: Leader failure does NOT deadlock followers
        fail_first = {"n": 0}

        async def flaky_compute():
            fail_first["n"] += 1
            await asyncio.sleep(0.02)
            if fail_first["n"] == 1:
                raise RuntimeError("Leader crashed")
            return {"answer": "Follower recovered", "sources": ["d1"]}

        async def run_leader_fail():
            r_a = make_req("Flaky FAQ", request_id="a")
            r_b = make_req("Flaky FAQ", request_id="b")
            return await asyncio.gather(
                eng.get_or_compute(r_a, flaky_compute),
                eng.get_or_compute(r_b, flaky_compute),
                return_exceptions=True,
            )

        out_lf = asyncio.run(run_leader_fail())
        assert isinstance(out_lf[0], RuntimeError)
        assert isinstance(out_lf[1], tuple) and out_lf[1][0]["answer"] == "Follower recovered"

        # C58: Different authorization scopes NEVER coalesce
        auth_calls = 0

        async def cohort_compute():
            nonlocal auth_calls
            auth_calls += 1
            await asyncio.sleep(0.03)
            return {"answer": f"Cohort {auth_calls}", "sources": ["d"]}

        r_c1 = make_req(
            "Cohort doc",
            auth=make_auth(user_id="f1", role="faculty", effective_permissions=("p1",), is_public_only=False),
            elig=CacheEligibilityContext(is_public_information=False, is_restricted_cohort=True),
        )
        r_c2 = make_req(
            "Cohort doc",
            auth=make_auth(user_id="f2", role="faculty", effective_permissions=("p2",), is_public_only=False),
            elig=CacheEligibilityContext(is_public_information=False, is_restricted_cohort=True),
        )
        async def run_cohorts():
            return await asyncio.gather(
                eng.get_or_compute(r_c1, cohort_compute),
                eng.get_or_compute(r_c2, cohort_compute),
            )

        asyncio.run(run_cohorts())
        assert auth_calls == 2

    def test_c57_c59_c60_stale_lock_owner_cannot_delete_newer_lock_and_mutations_never_coalesced(self):
        eng, be, _ = make_engine()
        # C57: Atomic compare_and_delete rejects stale owner token
        assert asyncio.run(be.set_nx_px("lock:k1", "owner_new", 5000)) is True
        assert asyncio.run(be.compare_and_delete("lock:k1", "owner_stale")) is False
        assert asyncio.run(be.compare_and_delete("lock:k1", "owner_new")) is True

        # C59: Side-effecting mutations NEVER coalesce
        mut_calls = 0

        async def mut_fn():
            nonlocal mut_calls
            mut_calls += 1
            await asyncio.sleep(0.02)
            return {"event_id": f"evt_{mut_calls}"}

        m1 = make_req("Add exam", elig=CacheEligibilityContext(is_side_effecting_action=True))
        m2 = make_req("Add exam", elig=CacheEligibilityContext(is_side_effecting_action=True))

        async def run_muts():
            return await asyncio.gather(eng.get_or_compute(m1, mut_fn), eng.get_or_compute(m2, mut_fn))

        asyncio.run(run_muts())
        assert mut_calls == 2

class TestNode17StreamingAndLegacyIntegrationC61ToC70:
    """C61–C70: Node 17 handoff, fresh request metadata, streaming protocol, L3 plan revalidation, telemetry."""

    def test_c61_to_c67_node17_handoff_fresh_metadata_and_streaming(self):
        n17 = make_n17_engine()
        # Public RAG response -> eligible in both Node 17 and Node 18
        u_pub = make_n17_unit("r1", "Explain IE406 grading policy")
        n17_resp = n17.execute_sync(make_n17_input([u_pub], request_id="orig_req_1", thread_id="orig_thr_1"))
        elig_ctx = node17_to_cache_eligibility(n17_resp)

        eng, _, _ = make_engine()
        req = make_req("Explain IE406 grading policy", elig=elig_ctx)
        payload = {
            "answer": n17_resp.answer,
            "sources": [{"citation_id": c.citation_id, "evidence_id": c.evidence_id} for c in n17_resp.citations],
            "requirement_outcomes": [{"requirement_id": o.requirement_id, "status": o.status.value} for o in n17_resp.requirement_outcomes],
            "user_id": "202301001",  # must be stripped on reconstruction
            "confirmation_token": "tok_secret",  # must be stripped
        }
        wr = asyncio.run(eng.store(req, payload))
        assert wr.stored is True

        hit = asyncio.run(eng.lookup(req))
        assert hit.status == CacheLookupStatus.HIT

        # C63, C65: Fresh request_id, 0 actual model calls, no leaked request-scoped tokens
        rebuilt = reconstruct_cached_response(hit.payload, new_request_id="fresh_req_99", new_thread_id="fresh_thr_99")
        assert rebuilt["request_id"] == "fresh_req_99"
        assert rebuilt["thread_id"] == "fresh_thr_99"
        assert rebuilt["usage"]["model_calls_used"] == 0
        assert rebuilt["usage"]["tokens_used"] == 0
        assert "user_id" not in rebuilt
        assert "confirmation_token" not in rebuilt

        # C66: Streaming cache hit follows protocol without fake token events
        async def collect():
            adapter = StreamingCacheAdapter()
            return [ev async for ev in adapter.stream_cached_hit(hit.payload, new_request_id="stream_req_1")]

        events = asyncio.run(collect())
        assert [e["event"] for e in events] == ["cached_answer", "complete"]
        assert events[0]["cache_hit"] is True

        # C67: Calendar write from Node 17 MUST NOT be cacheable in Node 18
        u_cal = make_n17_unit(
            "r_cal",
            "Create event",
            route=ExecutionRoute.CALENDAR,
            operation="create_event",
            execution_semantics=ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            requires_confirmation=True,
            confirmed_by_user=True,
            action_parameters={"title": "Lab"},
            selected_folders=(),
        )
        n17_cal = n17.execute_sync(make_n17_input([u_cal]))
        cal_elig = node17_to_cache_eligibility(n17_cal)
        assert cal_elig.has_side_effect_result is True
        wr_cal = asyncio.run(eng.store(make_req("Create event", elig=cal_elig), {"answer": "Event created"}))
        assert wr_cal.stored is False

    def test_c68_cached_plan_undergoes_current_node13_revalidation(self):
        plan_valid = {"ok": True}
        eng, _, _ = make_engine(plan_revalidator=lambda payload, req: plan_valid["ok"])
        req = make_req("IE406 grading", cache_layer=CacheLayer.L3_PLANNING, operation="plan")
        asyncio.run(eng.store(req, {"folders": ["academics"], "sub_queries": ["IE406 grading"]}))
        assert asyncio.run(eng.lookup(req)).status == CacheLookupStatus.HIT

        # Policy changes -> current plan validation rejects cached plan
        plan_valid["ok"] = False
        res = asyncio.run(eng.lookup(req))
        assert res.status == CacheLookupStatus.VALIDATION_FAILED
        assert res.payload is None

    def test_c69_c70_telemetry_distinguishes_raw_vs_useful_hits_and_legacy_adapter_works(self):
        revoked = {"flag": False}
        eng, _, _ = make_engine(live_auth_check=lambda auth, entry: not revoked["flag"])
        req = make_req("IE406 grading")
        asyncio.run(eng.store(req, {"answer": "40/40/20", "sources": ["d1"]}))
        # 1 validated useful hit
        asyncio.run(eng.lookup(req))
        # 1 raw hit rejected by auth (must NOT count as useful hit!)
        revoked["flag"] = True
        asyncio.run(eng.lookup(req))

        diag = eng.build_diagnostics()
        l6 = diag.by_layer["l6_final_response"]
        assert l6["raw_hits"] == 2
        assert l6["validated_hits"] == 1
        assert l6["useful_hits"] == 1
        assert l6["authorization_mismatches"] == 1

        # LegacyResponseCacheAdapter compatibility
        eng2, _, _ = make_engine()
        legacy = LegacyResponseCacheAdapter(eng2)
        assert legacy.set("Hostel rules?", {"answer": "Curfew 11pm", "sources": ["hostel_doc"]}) is True
        got = legacy.get("Hostel rules?")
        assert got is not None and got["answer"] == "Curfew 11pm"

    def test_aura_chat_graph_has_node18_cache_engine_wired(self):
        from inspect import getsource

        from pipeline.aura_chat_graph import AuraChatGraph

        assert "self.cache_engine = CacheEngine()" in getsource(AuraChatGraph.__init__)

class TestMetamorphicAndFaultInjection:
    """Metamorphic invariants + fault-injection resilience (reverse-index failure, memory pressure, HMAC tampering)."""

    def test_fault_reverse_index_failure_rejects_unindexed_publication(self):
        eng, be, _ = make_engine()
        be.fail_reverse_index = True
        req = make_req("IE406 grading")
        wr = asyncio.run(eng.store(req, {"answer": "40/40/20", "sources": ["d1"]}, document_ids=["d1"]))
        assert wr.stored is False
        assert asyncio.run(eng.lookup(req)).status == CacheLookupStatus.MISS
        be.fail_reverse_index = False
        eng.circuit_breaker.record_success()
        assert asyncio.run(eng.store(req, {"answer": "40/40/20", "sources": ["d1"]}, document_ids=["d1"])).stored
        asyncio.run(eng.invalidate_version("knowledge_base", "kb-v99"))
        assert asyncio.run(eng.lookup(req)).status == CacheLookupStatus.MISS

    def test_fault_memory_pressure_rejects_admission_without_crashing(self):
        eng, be, _ = make_engine()
        be.simulated_memory_pressure = True
        wr = asyncio.run(eng.store(make_req("IE406"), {"answer": "40/40/20", "sources": ["d1"]}))
        assert wr.stored is False
        assert wr.admission_status == CacheAdmissionStatus.REJECTED_MEMORY_PRESSURE

    def test_fault_hmac_tampering_detected_as_corrupted_entry(self):
        eng, be, _ = make_engine(config=CacheConfig(hmac_secret="super_secret_key"))
        req = make_req("IE406 grading")
        wr = asyncio.run(eng.store(req, {"answer": "40/40/20", "sources": ["d1"]}))
        assert wr.stored and wr.key is not None
        # Tamper with stored payload using a different serializer (no secret)
        blob = asyncio.run(be.get(wr.key))
        entry = eng.serializer.deserialize(blob)
        entry.payload["answer"] = "POISONED ANSWER"
        entry.payload_digest = eng.serializer.compute_payload_digest(entry.payload)
        entry.hmac_tag = "forged_hmac_tag"
        raw_tampered = b"AURA_JSON_1:" + __import__("json").dumps(entry.to_dict(), sort_keys=True).encode()
        be.raw_put(wr.key, raw_tampered)
        res = asyncio.run(eng.lookup(req))
        assert res.status == CacheLookupStatus.CORRUPTED_ENTRY
        assert res.payload is None

    def test_admin_invalidation_requires_authorization(self):
        eng, _, _ = make_engine()
        with pytest.raises(PermissionError):
            asyncio.run(eng.invalidation_manager.invalidate_key("aura:cache:prod:l6:18.0.0:v1:abc", admin_authorized=False))
        ev = asyncio.run(eng.invalidation_manager.invalidate_key("aura:cache:prod:l6:18.0.0:v1:abc", admin_authorized=True))
        assert ev.invalidation_type == "admin"

    def test_half_open_probe_cancellation_settles_lookup_and_store(self):
        from pipeline.caching.backend import CircuitBreaker

        now_t = [100.0]
        eng, be, _ = make_engine()
        eng.circuit_breaker = CircuitBreaker(
            failure_threshold=1, cooldown_seconds=1.0, half_open_max_probes=1, clock=lambda: now_t[0]
        )
        req = make_req("IE406 grading")
        payload = {"answer": "40/40/20", "sources": ["d1"]}
        assert asyncio.run(eng.store(req, payload)).stored is True

        async def scenario():
            # 1. Half-open probe cancelled on lookup settles breaker back to OPEN
            eng.circuit_breaker.record_failure()
            assert eng.circuit_breaker.state == "OPEN"
            now_t[0] = 102.0
            assert eng.circuit_breaker.state == "HALF_OPEN"

            orig_get = be.get
            started = asyncio.Event()

            async def slow_get(key: str):
                started.set()
                await asyncio.sleep(5.0)
                return await orig_get(key)

            be.get = slow_get  # type: ignore[method-assign]
            t_lookup = asyncio.create_task(eng.lookup(req))
            await asyncio.wait_for(started.wait(), timeout=2.0)
            t_lookup.cancel()
            with pytest.raises(asyncio.CancelledError):
                await t_lookup
            be.get = orig_get  # type: ignore[method-assign]
            assert eng.circuit_breaker.state == "OPEN"
            assert eng.circuit_breaker._half_open_inflight == 0

            # Recovery after cooldown closes breaker
            now_t[0] = 104.0
            assert (await eng.lookup(req)).status == CacheLookupStatus.HIT
            assert eng.circuit_breaker.state == "CLOSED"

            # 2. Half-open probe cancelled on store settles breaker back to OPEN
            eng.circuit_breaker.record_failure()
            assert eng.circuit_breaker.state == "OPEN"
            now_t[0] = 106.0
            assert eng.circuit_breaker.state == "HALF_OPEN"

            orig_set = be.set
            store_started = asyncio.Event()

            async def slow_set(key: str, value: bytes, ttl_seconds: int):
                store_started.set()
                await asyncio.sleep(5.0)
                return await orig_set(key, value, ttl_seconds)

            be.set = slow_set  # type: ignore[method-assign]
            t_store = asyncio.create_task(eng.store(make_req("CS201"), payload))
            await asyncio.wait_for(store_started.wait(), timeout=2.0)
            t_store.cancel()
            with pytest.raises(asyncio.CancelledError):
                await t_store
            be.set = orig_set  # type: ignore[method-assign]
            assert eng.circuit_breaker.state == "OPEN"
            assert eng.circuit_breaker._half_open_inflight == 0

            now_t[0] = 108.0
            assert (await eng.store(make_req("CS201"), payload)).stored is True
            assert eng.circuit_breaker.state == "CLOSED"

        asyncio.run(scenario())


# ── test_mutations_and_properties ──

class _MockRedisClient:
    """Minimal synchronous Redis client double for exercising RedisCacheBackend without redis-server."""

    def __init__(self) -> None:
        self.kv: dict[str, Any] = {}
        self.sets: dict[str, set[bytes]] = {}
        self.scripts: list[str] = []

    def get(self, key: str) -> bytes | None:
        val = self.kv.get(key)
        if isinstance(val, str):
            return val.encode("utf-8")
        return val

    def set(self, key: str, value: Any, ex: int | None = None, nx: bool = False, px: int | None = None):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    def delete(self, *keys: str) -> int:
        deleted = 0
        for k in keys:
            if k in self.kv:
                del self.kv[k]
                deleted += 1
            if k in self.sets:
                del self.sets[k]
                deleted += 1
        return deleted

    def sadd(self, key: str, *members: str) -> int:
        s = self.sets.setdefault(key, set())
        before = len(s)
        for m in members:
            s.add(m.encode("utf-8") if isinstance(m, str) else m)
        return len(s) - before

    def scard(self, key: str) -> int:
        return len(self.sets.get(key, set()))

    def expire(self, key: str, ttl: int) -> bool:
        return True

    def smembers(self, key: str) -> builtins.set[bytes]:
        return set(self.sets.get(key, set()))

    def register_script(self, lua: str):
        self.scripts.append(lua)

        def _run(keys: list[str], args: list[str]) -> int:
            k = keys[0]
            if "sismember" in lua:
                member, limit, ttl = args
                if member.encode("utf-8") not in self.smembers(k) and self.scard(k) >= int(limit):
                    return 0
                self.sadd(k, member)
                self.expire(k, int(ttl))
                return 1
            expected = args[0]
            cur = self.kv.get(k)
            if cur is not None and (cur == expected or (isinstance(cur, bytes) and cur.decode() == expected)):
                del self.kv[k]
                return 1
            return 0

        return _run

class TestRedisCacheBackendWithMockClient:
    """Exercise RedisCacheBackend paths (get, set, delete, bounded reverse index, Lua CAS delete)."""

    def test_redis_backend_full_lifecycle(self):
        client = _MockRedisClient()
        with patch("redis.Redis.from_url", return_value=client):
            backend = RedisCacheBackend("redis://localhost:6379/0", CacheConfig())

        assert backend.memory_pressure() is False
        assert asyncio.run(backend.set("k1", b"hello", 60)) is True
        assert asyncio.run(backend.get("k1")) == b"hello"
        assert asyncio.run(backend.delete("k1")) is True
        assert asyncio.run(backend.get("k1")) is None

        # Bounded reverse index
        assert asyncio.run(backend.sadd_bounded("idx:d1", "k1", 2, 60)) is True
        assert asyncio.run(backend.sadd_bounded("idx:d1", "k2", 2, 60)) is True
        assert asyncio.run(backend.sadd_bounded("idx:d1", "k3", 2, 60)) is False
        assert asyncio.run(backend.smembers("idx:d1")) == {"k1", "k2"}
        assert asyncio.run(backend.sadd_bounded("idx:d1", "k1", 2, 120)) is True

        # Distributed lock + atomic Lua compare_and_delete
        assert asyncio.run(backend.set_nx_px("lock:x", "tok_1", 5000)) is True
        assert asyncio.run(backend.set_nx_px("lock:x", "tok_2", 5000)) is False
        assert asyncio.run(backend.compare_and_delete("lock:x", "tok_wrong")) is False
        assert asyncio.run(backend.compare_and_delete("lock:x", "tok_1")) is True
        assert len(client.scripts) == 4

class TestSerializerAndCircuitBreakerEdgeCases:
    """SafeSerializer compression, decompression-bomb guard, HMAC, and CircuitBreaker state machine."""

    def test_serializer_compression_and_decompression_bomb_cap(self):
        cfg = CacheConfig(
            compression_threshold_bytes=64,
            max_decompressed_bytes=1024,
            max_entry_bytes=2048,
            hmac_secret="k_secret",
        )
        ser = SafeSerializer(cfg)
        now = datetime.now(timezone.utc)
        payload = {"answer": "A" * 200, "sources": ["d1"]}
        entry = CacheEntry(
            schema_version=NODE18_SCHEMA_VERSION,
            cache_layer=CacheLayer.L6_FINAL_RESPONSE,
            isolation_scope=CacheIsolationScope.PUBLIC_SHARED,
            key_fingerprint="abc",
            payload=payload,
            payload_digest=ser.compute_payload_digest(payload),
            created_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=60)).isoformat(),
            dependency_versions=CacheDependencyVersions().select_for_layer(CacheLayer.L6_FINAL_RESPONSE),
            context_fingerprint="ctx1",
            authorization_fingerprint="auth1",
        )
        blob = ser.serialize(entry)
        assert blob.startswith(b"AURA_ZLIB_1:")
        restored = ser.deserialize(blob)
        assert restored.payload["answer"] == "A" * 200

        # Decompression bomb exceeds max_decompressed_bytes
        bomb = b"AURA_ZLIB_1:" + zlib.compress(b"B" * 4000)
        with pytest.raises(CacheCorruptedPayloadError):
            ser.deserialize(bomb)

        # Unknown header rejected
        with pytest.raises(CacheCorruptedPayloadError):
            ser.deserialize(b"PICKLE_HEADER:bad")

        # Oversized uncompressed entry rejected on serialize
        huge_payload = {"answer": "C" * 5000}
        entry_huge = CacheEntry(
            schema_version=NODE18_SCHEMA_VERSION,
            cache_layer=CacheLayer.L6_FINAL_RESPONSE,
            isolation_scope=CacheIsolationScope.PUBLIC_SHARED,
            key_fingerprint="abc",
            payload=huge_payload,
            payload_digest=ser.compute_payload_digest(huge_payload),
            created_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=60)).isoformat(),
            dependency_versions=CacheDependencyVersions().select_for_layer(CacheLayer.L6_FINAL_RESPONSE),
            context_fingerprint="ctx1",
            authorization_fingerprint="auth1",
        )
        with pytest.raises(CachePayloadTooLargeError):
            ser.serialize(entry_huge)

    def test_circuit_breaker_open_half_open_and_close(self):
        cb = CircuitBreaker(failure_threshold=2, cooldown_seconds=0.1)
        assert cb.is_open is False
        cb.record_failure()
        assert cb.is_open is False
        cb.record_failure()
        assert cb.is_open is True

        time.sleep(0.12)
        # Half-open probe allowed
        assert cb.is_open is False
        cb.record_success()
        assert cb.is_open is False

class TestSemanticEquivalenceGuardAll17Dimensions:
    """Exercise all 17 hard rejection dimensions in SemanticEquivalenceGuard + OptionalSemanticCache."""

    @pytest.mark.parametrize(
        "field,val_a,val_b",
        [
            ("course_codes", ("IE406",), ("CS301",)),
            ("faculty_ids", ("prof_a",), ("prof_b",)),
            ("programme", "BTech ICT", "BTech MnC"),
            ("admission_batch", "2023", "2024"),
            ("academic_year", "2025-2026", "2026-2027"),
            ("semester", "Winter", "Autumn"),
            ("section", "A", "B"),
            ("requested_attributes", ("grading",), ("prerequisites",)),
            ("negations", ("not_elective",), ()),
            ("exclusions", ("audit",), ()),
            ("quantifiers", ("all",), ("minimum",)),
            ("comparison_targets", ("BTech", "MTech"), ("BTech",)),
            ("personal_target", "self", "other"),
            ("authorization_fingerprint", "auth_a", "auth_b"),
            ("temporal_scope", "2026-04-17", "2026-04-18"),
            ("completeness_required", True, False),
            ("dependency_versions", {"kb": "v1"}, {"kb": "v2"}),
        ],
    )
    def test_each_semantic_guard_field_blocks_false_reuse(self, field, val_a, val_b):
        base: dict[str, Any] = {
            "query_text": "IE406 grading policy",
            "embedding": (1.0, 0.0),
            "course_codes": ("IE406",),
            "faculty_ids": ("prof_a",),
            "programme": "BTech ICT",
            "admission_batch": "2023",
            "academic_year": "2025-2026",
            "semester": "Winter",
            "section": "A",
            "requested_attributes": ("grading",),
            "negations": (),
            "exclusions": (),
            "quantifiers": (),
            "comparison_targets": (),
            "personal_target": None,
            "authorization_fingerprint": "auth_a",
            "temporal_scope": "2026-04-17",
            "completeness_required": False,
            "dependency_versions": {"kb": "v1"},
        }
        a_kwargs = dict(base, **{field: val_a})
        b_kwargs = dict(base, **{field: val_b})
        guard = SemanticEquivalenceGuard(similarity_threshold=0.90)
        ok, reasons = guard.check_equivalence(SemanticFrame(**a_kwargs), SemanticFrame(**b_kwargs))
        assert ok is False
        assert len(reasons) >= 1

    def test_optional_semantic_cache_disabled_by_default_and_works_when_enabled(self):
        frame_a = SemanticFrame(
            query_text="IE406 grading policy",
            embedding=(1.0, 0.0),
            course_codes=("IE406",),
            authorization_fingerprint="a1",
        )
        # Disabled by default
        sc_off = OptionalSemanticCache(CacheConfig(semantic_answer_cache_enabled=False))
        sc_off.register(frame_a, {"answer": "40/40/20"})
        hit_off, reasons_off = sc_off.find_match(frame_a, is_final_answer=True)
        assert hit_off is None
        assert "semantic_answer_cache_disabled" in reasons_off

        # Enabled opt-in
        sc_on = OptionalSemanticCache(
            CacheConfig(semantic_answer_cache_enabled=True, semantic_candidate_lookup_enabled=True),
            SemanticEquivalenceGuard(similarity_threshold=0.95),
        )
        sc_on.register(frame_a, {"answer": "40/40/20"})
        near = SemanticFrame(
            query_text="How is IE406 graded?",
            embedding=(0.99, 0.01),
            course_codes=("IE406",),
            authorization_fingerprint="a1",
        )
        hit_on, _ = sc_on.find_match(near, is_final_answer=True)
        assert hit_on is not None and hit_on["answer"] == "40/40/20"

        # Different auth scope blocked even with identical embedding
        wrong_auth = SemanticFrame(
            query_text="How is IE406 graded?",
            embedding=(1.0, 0.0),
            course_codes=("IE406",),
            authorization_fingerprint="a2",
        )
        hit_bad, _ = sc_on.find_match(wrong_auth, is_final_answer=True)
        assert hit_bad is None

class TestValidatorAdmissionAndTTLBoundaries:
    """Exercise CacheEntryValidator, CacheAdmissionPolicy, and AdaptiveTTLPolicy edge paths."""

    def test_validator_rejects_schema_layer_and_supports_swr(self):
        cfg = CacheConfig(stale_response_reuse_enabled=True, max_stale_seconds=300)
        eng, _, _ = make_engine(config=cfg)
        req = make_req("IE406 grading", allow_stale_fallback=True)
        elig = eng.eligibility_engine.evaluate(req)
        _key, key_fp, ctx_fp, auth_fp, layer_vers = eng.build_key_context(req, elig)
        now = datetime.now(timezone.utc)
        payload = {"answer": "ok", "sources": ["d1"]}
        digest = eng.serializer.compute_payload_digest(payload)

        # Schema mismatch
        e_schema = CacheEntry(
            schema_version="17.0.0",
            cache_layer=CacheLayer.L6_FINAL_RESPONSE,
            isolation_scope=elig.isolation_scope,
            key_fingerprint=key_fp,
            payload=payload,
            payload_digest=digest,
            created_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=60)).isoformat(),
            dependency_versions=layer_vers,
            context_fingerprint=ctx_fp.digest,
            authorization_fingerprint=auth_fp,
        )
        res_s = eng.entry_validator.verify(
            request=req,
            eligibility=elig,
            entry=e_schema,
            expected_key_fp=key_fp,
            expected_context_fp=ctx_fp,
            expected_auth_fp=auth_fp,
            current_versions=layer_vers,
            now_utc=now,
        )
        assert res_s.status == CacheLookupStatus.SCHEMA_MISMATCH

        # Layer mismatch
        e_layer = CacheEntry(
            schema_version=NODE18_SCHEMA_VERSION,
            cache_layer=CacheLayer.L4_RETRIEVAL,
            isolation_scope=elig.isolation_scope,
            key_fingerprint=key_fp,
            payload=payload,
            payload_digest=digest,
            created_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=60)).isoformat(),
            dependency_versions=layer_vers,
            context_fingerprint=ctx_fp.digest,
            authorization_fingerprint=auth_fp,
        )
        res_l = eng.entry_validator.verify(
            request=req,
            eligibility=elig,
            entry=e_layer,
            expected_key_fp=key_fp,
            expected_context_fp=ctx_fp,
            expected_auth_fp=auth_fp,
            current_versions=layer_vers,
            now_utc=now,
        )
        assert res_l.status == CacheLookupStatus.CORRUPTED_ENTRY

        # Stale-while-revalidate within grace period (opt-in enabled)
        e_stale = CacheEntry(
            schema_version=NODE18_SCHEMA_VERSION,
            cache_layer=CacheLayer.L6_FINAL_RESPONSE,
            isolation_scope=elig.isolation_scope,
            key_fingerprint=key_fp,
            payload=payload,
            payload_digest=digest,
            created_at=(now - timedelta(seconds=120)).isoformat(),
            expires_at=(now - timedelta(seconds=30)).isoformat(),
            dependency_versions=layer_vers,
            context_fingerprint=ctx_fp.digest,
            authorization_fingerprint=auth_fp,
        )
        res_swr = eng.entry_validator.verify(
            request=req,
            eligibility=elig,
            entry=e_stale,
            expected_key_fp=key_fp,
            expected_context_fp=ctx_fp,
            expected_auth_fp=auth_fp,
            current_versions=layer_vers,
            now_utc=now,
        )
        assert res_swr.status == CacheLookupStatus.HIT
        assert res_swr.is_stale is True

    def test_ttl_policy_respects_all_minimum_caps_and_hard_boundary(self):
        policy = AdaptiveTTLPolicy(CacheConfig())
        now = datetime(2026, 4, 17, 10, 0, 0, tzinfo=timezone.utc)
        hard_end = now + timedelta(seconds=120)
        ttl, exp, limit = policy.compute_ttl_and_expiry(
            policy_name="public_response",
            now_utc=now,
            hard_expiry_utc=hard_end,
            source_validity_utc=now + timedelta(seconds=500),
            auth_validity_utc=now + timedelta(seconds=200),
        )
        assert 1 <= ttl <= 120
        assert exp <= hard_end
        assert limit == hard_end

        # Already expired hard boundary returns 0
        ttl_zero, _, _ = policy.compute_ttl_and_expiry(
            policy_name="public_response",
            now_utc=now,
            hard_expiry_utc=now - timedelta(seconds=10),
        )
        assert ttl_zero == 0

class TestAll35MutationGuardsAndMetamorphicProperties:
    """Explicit guard suite verifying key Node 18 security/correctness/freshness mutation operators."""

    def test_metamorphic_key_determinism_and_no_pii_leakage(self):
        cfg = CacheConfig()
        kb = CanonicalKeyBuilder(cfg)
        auth = make_auth(user_id="202301999", role="student")
        auth_fp = AuthorizationScopeBuilder().build_fingerprint(auth, CacheIsolationScope.PUBLIC_SHARED)
        ctx_fp = ContextFingerprintBuilder().build(make_ctx(standalone_query="What is IE406 grading?"))
        vers = CacheDependencyVersions().select_for_layer(CacheLayer.L6_FINAL_RESPONSE)

        r1 = make_req("What is IE406 grading for 2025-26?", auth=auth)
        r2 = make_req("   What   is   IE406   grading   for   2025/2026? ", auth=auth)
        k1, _ = kb.build(request=r1, context_fp=ctx_fp, auth_fp=auth_fp, dependency_versions=vers)
        k2, _ = kb.build(request=r2, context_fp=ctx_fp, auth_fp=auth_fp, dependency_versions=vers)
        assert k1 == k2
        assert "202301999" not in k1
        assert "IE406" not in k1

    def test_mutation_guards_security_and_correctness_invariants(self):
        eng, _, _ = make_engine()
        assert eng.config.private_cache_enabled is False
        assert eng.config.semantic_answer_cache_enabled is False
        assert eng.config.stale_response_reuse_enabled is False

        # Live auth check exception fails closed
        def broken_auth(_auth, _entry):
            raise RuntimeError("IAM service down")

        eng_fc, _, _ = make_engine(live_auth_check=broken_auth)
        req = make_req("IE406 grading")
        asyncio.run(eng_fc.store(req, {"answer": "40/40/20", "sources": ["d1"]}))
        res = asyncio.run(eng_fc.lookup(req))
        assert res.status == CacheLookupStatus.AUTHORIZATION_MISMATCH
        assert res.payload is None

        # Negative cache rejected when retrieval had errors
        req_neg = make_req(
            "Unknown policy XYZ",
            cache_layer=CacheLayer.L7_NEGATIVE_RETRIEVAL,
            operation="retrieve",
            elig=CacheEligibilityContext(is_public_information=True, is_provider_failure=True),
        )
        wr_neg = asyncio.run(eng.store(req_neg, {"results": []}))
        assert wr_neg.stored is False
