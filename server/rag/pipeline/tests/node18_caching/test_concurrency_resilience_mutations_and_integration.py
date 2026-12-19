"""Node 18 Tests: C51–C70 — Concurrency, Single-Flight, Resilience, 35 Mutations, Fault Injection & Integration."""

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
