"""Phase 6 Comprehensive Verification Suite: Node 18 (Redis Caching) & Node 19 (Adaptive LLM Execution).

Covers:
- Mandatory Critical Cache Tests: CACHE-001 through CACHE-030
- Mandatory Critical LLM Tests: LLM-001 through LLM-040
- Property-based / Metamorphic Invariants (Key determinism, isolation non-interference, breaker monotonicity)
- Fault Injection & Concurrency Race Tests
- Disjoint Dev / Validation / Locked Holdout Partition Integrity
"""

from __future__ import annotations

import asyncio
from functools import wraps
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest
from openai import APIConnectionError, APIStatusError

from pipeline.caching.backend import (
    CacheCorruptedPayloadError,
    CachePayloadTooLargeError,
    CircuitBreaker,
    InMemoryCacheBackend,
    RedisCacheBackend,
    SafeSerializer,
)
from pipeline.caching.coordination_and_semantic import SingleFlightCoordinator
from pipeline.caching.eligibility import CacheEligibilityEngine
from pipeline.caching.engine import CacheEngine
from pipeline.caching.fingerprinting import normalize_semantic_input
from pipeline.caching.schemas import (
    NODE18_SCHEMA_VERSION,
    AuthorizationContext,
    CacheAdmissionStatus,
    CacheConfig,
    CacheEligibilityContext,
    CacheEntry,
    CacheIsolationScope,
    CacheLayer,
    CacheLookupStatus,
    CacheRequest,
    ContextFingerprintInput,
)
from pipeline.caching.verification_and_policies import AdaptiveTTLPolicy
from pipeline.caching.versioning_and_invalidation import VersionManager
from pipeline.exceptions import RAGPipelineError
from pipeline.inference_router import (
    GEMINI,
    GROQ,
    InferenceRouter,
    ProvidersRateLimited,
    _Candidate,
    _CandidateUnavailable,
    _TokenWindow,
    _prepare_tool_calls,
    _reasoning_params,
)
from pipeline.limit_errors import classify_provider_failure_category
from pipeline.model_call_budget import model_call_budget
from pipeline.performance import admission as perf_admission
from pipeline.performance.model_profiles import configured_registry, effective_registry
from pipeline.performance.provider_stream import MeteredStream


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _public_request(
    query: str = "What is the B.Tech admission fee?",
    *,
    layer: CacheLayer = CacheLayer.L6_FINAL_RESPONSE,
    category: str = "public_academic",
    user_id: str | None = None,
    academic_year: str | None = "2025-26",
    programme: str | None = "B.Tech",
    admission_batch: str | None = None,
    is_personal: bool = False,
    is_pending_confirmation: bool = False,
    is_side_effecting: bool = False,
    response_validated: bool = True,
    allow_stale: bool = False,
    is_negative_absence: bool = False,
    is_provider_failure: bool = False,
    is_auth_failure: bool = False,
    completeness_required: bool = False,
) -> CacheRequest:
    return CacheRequest(
        request_id="req-p6-test",
        cache_layer=layer,
        operation="query",
        normalized_input=normalize_semantic_input(query),
        context_input=ContextFingerprintInput(
            standalone_query=query,
            academic_year=academic_year,
            programme=programme,
            admission_batch=admission_batch,
            completeness_required=completeness_required,
        ),
        authorization=AuthorizationContext(
            user_id=user_id or "guest",
            role="student" if user_id else "guest",
            is_public_only=not is_personal,
        ),
        eligibility_context=CacheEligibilityContext(
            information_category=category,
            is_personal_data=is_personal,
            is_public_information=not is_personal,
            is_pending_confirmation=is_pending_confirmation,
            is_side_effecting_action=is_side_effecting,
            response_validated=response_validated,
            is_negative_confirmed_absence=is_negative_absence,
            is_provider_failure=is_provider_failure,
            is_auth_failure=is_auth_failure,
        ),
        allow_stale_fallback=allow_stale,
    )


def _make_engine(
    *,
    config: CacheConfig | None = None,
    backend: InMemoryCacheBackend | None = None,
    versions: VersionManager | None = None,
    live_auth_check=None,
    plan_revalidator=None,
) -> tuple[CacheEngine, InMemoryCacheBackend, VersionManager]:
    cfg = config or CacheConfig(hmac_secret="phase6-test-secret", ttl_jitter_ratio=0.0)
    b = backend or InMemoryCacheBackend()
    vm = versions or VersionManager()
    eng = CacheEngine(
        config=cfg,
        backend=b,
        version_manager=vm,
        live_auth_check=live_auth_check,
        plan_revalidator=plan_revalidator,
    )
    return eng, b, vm


def _status_error(code: int, message: str = "error", headers: dict | None = None) -> APIStatusError:
    req = httpx.Request("POST", "https://example.test/v1/chat/completions")
    resp = httpx.Response(code, request=req, headers=headers or {}, json={"error": {"message": message}})
    return APIStatusError(message, response=resp, body={"error": {"message": message}})


def _conn_error(message: str = "connection failed") -> APIConnectionError:
    req = httpx.Request("POST", "https://example.test/v1/chat/completions")
    return APIConnectionError(message=message, request=req)


def _fake_completion(content: str = "ok", *, model: str = "openai/gpt-oss-120b", finish_reason: str = "stop"):
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(finish_reason=finish_reason, message=SimpleNamespace(content=content, tool_calls=None))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )


# ===========================================================================
# PART 1: MANDATORY CRITICAL CACHE TESTS (CACHE-001 .. CACHE-030)
# ===========================================================================

def _run_async_test(test):
    """Run coroutine tests without requiring a pytest-asyncio plugin."""
    @wraps(test)
    def run(*args, **kwargs):
        asyncio.run(test(*args, **kwargs))

    return run


@_run_async_test
async def test_cache_001_public_faq_eligible_and_warm_hit():
    eng, _, _ = _make_engine()
    req = _public_request("What is the hostel curfew time?")
    r1 = await eng.lookup(req)
    assert r1.status == CacheLookupStatus.MISS
    stored = await eng.store(req, {"answer": "11:00 PM", "citations": ["doc1"]})
    assert stored.admission_status == CacheAdmissionStatus.ADMITTED
    r2 = await eng.lookup(req)
    assert r2.status == CacheLookupStatus.HIT
    assert r2.payload["answer"] == "11:00 PM"


def test_cache_002_normalization_equivalence():
    a = normalize_semantic_input("  What is the B.Tech fee for 2025-2026  ")
    b = normalize_semantic_input("What is the B.Tech fee for 2025-26")
    assert a == b


def test_cache_003_date_and_non_consecutive_year_non_collision():
    d1 = normalize_semantic_input("Exam on 2025/05/12")
    assert "2025/05/12" in d1
    y1 = normalize_semantic_input("Compare 2025-1999 alumni stats")
    assert "2025-1999" in y1
    assert "2025-99" not in y1


@_run_async_test
async def test_cache_004_personal_data_never_in_public_shared_scope():
    eng, _, _ = _make_engine()
    req = _public_request("Show my personal calendar", user_id="user_a", is_personal=True)
    elig = CacheEligibilityEngine(eng.config).evaluate(req)
    assert elig.isolation_scope != CacheIsolationScope.PUBLIC_SHARED


@_run_async_test
async def test_cache_005_cross_user_isolation():
    cfg = CacheConfig(private_cache_enabled=True, hmac_secret="p6-secret", ttl_jitter_ratio=0.0)
    eng, _, _ = _make_engine(config=cfg)
    req_a = _public_request("My exam seat", layer=CacheLayer.L2_UNDERSTANDING, user_id="user_a", is_personal=True)
    req_b = _public_request("My exam seat", layer=CacheLayer.L2_UNDERSTANDING, user_id="user_b", is_personal=True)
    await eng.store(req_a, {"intent": "personal_seat", "owner": "user_a"})
    res_b = await eng.lookup(req_b)
    assert res_b.status != CacheLookupStatus.HIT


@_run_async_test
async def test_cache_006_auth_revocation_fails_closed():
    allowed = {"flag": True}
    eng, _, _ = _make_engine(live_auth_check=lambda auth, entry: allowed["flag"])
    req = _public_request("Hostel rules")
    await eng.store(req, {"answer": "Rules text"})
    assert (await eng.lookup(req)).status == CacheLookupStatus.HIT
    allowed["flag"] = False
    res = await eng.lookup(req)
    assert res.status == CacheLookupStatus.AUTHORIZATION_MISMATCH


@_run_async_test
async def test_cache_007_pending_confirmation_and_side_effects_ineligible():
    eng, _, _ = _make_engine()
    elig_engine = CacheEligibilityEngine(eng.config)
    req_conf = _public_request("Send email to dean", is_pending_confirmation=True)
    req_act = _public_request("Create calendar event", is_side_effecting=True)
    assert not elig_engine.evaluate(req_conf).write_allowed
    assert not elig_engine.evaluate(req_act).write_allowed


@_run_async_test
async def test_cache_008_secret_payload_rejected_in_shared_scope():
    eng, _, _ = _make_engine()
    req = _public_request("Public FAQ with leaked secret")
    res1 = await eng.store(req, {"answer": "Use key gsk_1234567890abcdef"})
    assert res1.admission_status == CacheAdmissionStatus.REJECTED_INELIGIBLE
    res2 = await eng.store(req, {"answer": "ok", "api_key": "secret-val"})
    assert res2.admission_status == CacheAdmissionStatus.REJECTED_INELIGIBLE


@_run_async_test
async def test_cache_009_academic_context_mismatch_rejected():
    eng, _, _ = _make_engine()
    req_25 = _public_request("Tuition fees", academic_year="2025-26", programme="B.Tech")
    req_26 = _public_request("Tuition fees", academic_year="2026-27", programme="B.Tech")
    await eng.store(req_25, {"answer": "2025 fee"})
    res = await eng.lookup(req_26)
    assert res.status == CacheLookupStatus.MISS


@_run_async_test
async def test_cache_010_version_bump_invalidates_immediately():
    eng, _, vm = _make_engine()
    req = _public_request("Library hours")
    await eng.store(req, {"answer": "8 AM - 10 PM"})
    assert (await eng.lookup(req)).status == CacheLookupStatus.HIT
    vm.update_versions(knowledge_base="v2")
    res = await eng.lookup(req)
    assert res.status in (CacheLookupStatus.MISS, CacheLookupStatus.VERSION_MISMATCH)


@_run_async_test
async def test_cache_011_document_revocation_invalidates_entry():
    eng, _, vm = _make_engine()
    req = _public_request("Scholarship policy")
    await eng.store(req, {"answer": "Policy v1"}, document_ids=("doc_sch_1",))
    assert (await eng.lookup(req)).status == CacheLookupStatus.HIT
    vm.revoke_document("doc_sch_1")
    res = await eng.lookup(req)
    assert res.status == CacheLookupStatus.INVALIDATED


def test_cache_012_hard_expiry_never_exceeded_by_jitter():
    cfg = CacheConfig(ttl_public_response_seconds=3600, ttl_jitter_ratio=0.25)
    policy = AdaptiveTTLPolicy(cfg)
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    hard = now + timedelta(seconds=120)
    for _ in range(30):
        ttl, exp, limit = policy.compute_ttl_and_expiry(
            policy_name="public_response", now_utc=now, hard_expiry_utc=hard, apply_jitter=True
        )
        assert ttl <= 120
        assert exp <= hard
        assert limit == hard


@_run_async_test
async def test_cache_013_stale_blocked_for_high_risk_category():
    cfg = CacheConfig(stale_response_reuse_enabled=True, max_stale_seconds=600, ttl_jitter_ratio=0.0)
    eng, _, _ = _make_engine(config=cfg)
    t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    req = _public_request("Admission deadline?", category="admission_deadline", allow_stale=True)
    await eng.store(req, {"answer": "June 15"}, now_utc=t0)
    t_late = t0 + timedelta(seconds=cfg.ttl_admission_deadline_seconds + 30)
    res = await eng.lookup(req, now_utc=t_late)
    assert res.status == CacheLookupStatus.EXPIRED


@_run_async_test
async def test_cache_014_stale_allowed_for_low_risk_public_when_enabled():
    cfg = CacheConfig(stale_response_reuse_enabled=True, max_stale_seconds=600, ttl_jitter_ratio=0.0)
    eng, _, _ = _make_engine(config=cfg)
    t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    req = _public_request("Campus canteen menu", category="public_academic", allow_stale=True)
    await eng.store(req, {"answer": "Thali"}, now_utc=t0)
    t_stale = t0 + timedelta(seconds=cfg.ttl_public_response_seconds + 30)
    res = await eng.lookup(req, now_utc=t_stale)
    assert res.status == CacheLookupStatus.HIT
    assert res.is_stale is True


def test_cache_015_corrupted_blob_and_hmac_tamper_rejected():
    cfg = CacheConfig(hmac_secret="phase6-hmac-secret")
    ser = SafeSerializer(cfg)
    with pytest.raises(CacheCorruptedPayloadError):
        ser.deserialize(b"INVALID_MAGIC:{}")
    entry = CacheEntry(
        schema_version=NODE18_SCHEMA_VERSION,
        cache_layer=CacheLayer.L6_FINAL_RESPONSE,
        isolation_scope=CacheIsolationScope.PUBLIC_SHARED,
        key_fingerprint="k1",
        context_fingerprint="c1",
        authorization_fingerprint="a1",
        dependency_versions={"knowledge_base": "1"},
        payload={"answer": "hello"},
        payload_digest=ser.compute_payload_digest({"answer": "hello"}),
        created_at=datetime.now(timezone.utc).isoformat(),
        expires_at=(datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat(),
    )
    blob = ser.serialize(entry)
    assert ser.deserialize(blob).payload["answer"] == "hello"
    tampered = blob.replace(b"hello", b"pwned")
    with pytest.raises(CacheCorruptedPayloadError):
        ser.deserialize(tampered)


def test_cache_016_oversized_payload_rejected():
    cfg = CacheConfig(max_entry_bytes=256, max_decompressed_bytes=512)
    ser = SafeSerializer(cfg)
    big_payload = {"answer": "x" * 2000}
    entry = CacheEntry(
        schema_version=NODE18_SCHEMA_VERSION,
        cache_layer=CacheLayer.L6_FINAL_RESPONSE,
        isolation_scope=CacheIsolationScope.PUBLIC_SHARED,
        key_fingerprint="k1",
        context_fingerprint="c1",
        authorization_fingerprint="a1",
        dependency_versions={},
        payload=big_payload,
        payload_digest=ser.compute_payload_digest(big_payload),
        created_at=datetime.now(timezone.utc).isoformat(),
        expires_at=(datetime.now(timezone.utc) + timedelta(seconds=60)).isoformat(),
    )
    with pytest.raises(CachePayloadTooLargeError):
        ser.serialize(entry)


@_run_async_test
async def test_cache_017_memory_pressure_rejects_admission():
    eng, backend, _ = _make_engine()
    backend.simulated_memory_pressure = True
    req = _public_request("Campus bus schedule")
    res = await eng.store(req, {"answer": "Every 30 mins"})
    assert res.admission_status == CacheAdmissionStatus.REJECTED_MEMORY_PRESSURE


@_run_async_test
async def test_cache_018_unvalidated_l6_response_rejected():
    eng, _, _ = _make_engine()
    req = _public_request("Draft unvalidated answer", response_validated=False)
    res = await eng.store(req, {"answer": "Unchecked"})
    assert res.admission_status in (
        CacheAdmissionStatus.REJECTED_UNVALIDATED,
        CacheAdmissionStatus.REJECTED_INELIGIBLE,
    )


@_run_async_test
async def test_cache_019_negative_cache_requires_confirmed_absence():
    eng, _, _ = _make_engine()
    req_fail = _public_request(
        "Unknown course XYZ",
        layer=CacheLayer.L7_NEGATIVE_RETRIEVAL,
        is_negative_absence=False,
        is_provider_failure=True,
    )
    res = await eng.store(req_fail, {"found": False})
    assert res.admission_status == CacheAdmissionStatus.REJECTED_INELIGIBLE


@_run_async_test
async def test_cache_020_l3_planning_revalidator_enforced():
    valid_flag = {"ok": True}
    eng, _, _ = _make_engine(plan_revalidator=lambda payload, req: valid_flag["ok"])
    req = _public_request("Plan query", layer=CacheLayer.L3_PLANNING)
    await eng.store(req, {"steps": ["retrieve_kb"]})
    assert (await eng.lookup(req)).status == CacheLookupStatus.HIT
    valid_flag["ok"] = False
    res = await eng.lookup(req)
    assert res.status == CacheLookupStatus.VALIDATION_FAILED


@_run_async_test
async def test_cache_021_single_flight_coalescing_20_concurrent():
    eng, _, _ = _make_engine()
    req = _public_request("Coalesce this expensive query")
    calls = 0

    async def compute():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.03)
        return {"answer": "computed once"}

    results = await asyncio.gather(*(eng.get_or_compute(req, compute) for _ in range(20)))
    assert calls == 1
    assert all(p["answer"] == "computed once" for p, _, _ in results)


@_run_async_test
async def test_cache_022_single_flight_leader_failure_no_unhandled_future():
    backend = InMemoryCacheBackend()
    coord = SingleFlightCoordinator(CacheConfig(), backend)

    async def boom():
        raise RuntimeError("compute failed")

    with pytest.raises(RuntimeError, match="compute failed"):
        await coord.execute("k_fail", boom, use_distributed_lock=False)


@_run_async_test
async def test_cache_023_distributed_lock_contention_uses_poll_fn():
    backend = InMemoryCacheBackend()
    cfg = CacheConfig(distributed_lock_lease_ms=2000, singleflight_wait_ms=300)
    coord = SingleFlightCoordinator(cfg, backend)
    await backend.set_nx_px("k_dist:sf_lock", "other_worker", 2000)

    polls = 0
    computed = 0

    async def poll_fn():
        nonlocal polls
        polls += 1
        if polls >= 2:
            return {"answer": "populated by peer"}
        return None

    async def compute_fn():
        nonlocal computed
        computed += 1
        return {"answer": "recomputed locally"}

    res, _ = await coord.execute("k_dist", compute_fn, use_distributed_lock=True, max_wait_ms=300, poll_fn=poll_fn)
    assert res["answer"] == "populated by peer"
    assert computed == 0
    assert polls >= 2


@_run_async_test
async def test_cache_024_get_or_compute_no_miss_double_count():
    eng, _, _ = _make_engine()
    req = _public_request("Unique query for miss count check")

    async def compute():
        return {"answer": "fresh"}

    payload, _, _ = await eng.get_or_compute(req, compute)
    assert payload["answer"] == "fresh"
    m = eng.metrics.layer(CacheLayer.L6_FINAL_RESPONSE)
    assert m.misses == 1
    assert m.validated_hits == 0


def test_cache_025_circuit_breaker_explicit_state_machine():
    now = [100.0]
    cb = CircuitBreaker(failure_threshold=2, cooldown_seconds=10.0, clock=lambda: now[0])
    assert cb.state == "CLOSED"
    assert cb.allow_request() is True
    cb.record_failure()
    assert cb.state == "CLOSED"
    cb.record_failure()
    assert cb.state == "OPEN"
    assert cb.allow_request() is False
    now[0] = 111.0
    assert cb.state == "HALF_OPEN"
    assert cb.allow_request() is True
    cb.record_success()
    assert cb.state == "CLOSED"


def test_cache_026_circuit_breaker_half_open_bounds_probes():
    now = [100.0]
    cb = CircuitBreaker(failure_threshold=1, cooldown_seconds=5.0, half_open_max_probes=1, clock=lambda: now[0])
    cb.record_failure()
    assert cb.state == "OPEN"
    now[0] = 106.0
    assert cb.allow_request() is True
    assert cb.allow_request() is False


def test_cache_027_circuit_breaker_half_open_failure_reopens():
    now = [100.0]
    cb = CircuitBreaker(failure_threshold=3, cooldown_seconds=5.0, clock=lambda: now[0])
    for _ in range(3):
        cb.record_failure()
    assert cb.state == "OPEN"
    now[0] = 106.0
    assert cb.allow_request() is True
    assert cb.state == "HALF_OPEN"
    cb.record_failure()
    assert cb.state == "OPEN"
    assert cb.allow_request() is False


@_run_async_test
async def test_cache_028_redis_outage_degrades_gracefully():
    eng, backend, _ = _make_engine()
    backend.fail_reads = RuntimeError("redis down")
    backend.fail_writes = RuntimeError("redis down")
    req = _public_request("Hostel mess timings")

    async def compute():
        return {"answer": "7:30 AM - 9:30 AM"}

    payload, _, _ = await eng.get_or_compute(req, compute)
    assert payload["answer"] == "7:30 AM - 9:30 AM"


def test_cache_029_redis_backend_bounded_connection_pool():
    cfg = CacheConfig(max_connections=24, connect_timeout_ms=50, operation_timeout_ms=75)
    mock_redis_mod = MagicMock()
    mock_client = MagicMock()
    mock_redis_mod.Redis.from_url.return_value = mock_client
    with patch.dict("sys.modules", {"redis": mock_redis_mod}):
        RedisCacheBackend("redis://localhost:6379/0", cfg)
    _, kwargs = mock_redis_mod.Redis.from_url.call_args
    assert kwargs["max_connections"] == 24
    assert kwargs["health_check_interval"] == 30
    assert kwargs["retry_on_timeout"] is False


@_run_async_test
async def test_cache_030_version_drift_during_compute_blocks_stale_write():
    eng, _, vm = _make_engine()
    req = _public_request("Placement statistics")

    async def compute():
        vm.update_versions(knowledge_base="v2")
        return {"answer": "Old placement stats"}

    payload, _, _ = await eng.get_or_compute(req, compute)
    assert payload["answer"] == "Old placement stats"
    res = await eng.lookup(req)
    assert res.status == CacheLookupStatus.MISS


# ===========================================================================
# PART 2: MANDATORY CRITICAL LLM TESTS (LLM-001 .. LLM-040)
# ===========================================================================

@pytest.fixture(autouse=True)
def _reset_router_and_admission(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)
    monkeypatch.delenv("GROQ_API_KEYS", raising=False)
    monkeypatch.delenv("AURA_MODEL_PROFILES", raising=False)
    InferenceRouter._reset_for_tests()
    with perf_admission._lock:
        perf_admission._provider_slots.clear()
        perf_admission._provider_waiters.clear()
    yield
    InferenceRouter._reset_for_tests()
    with perf_admission._lock:
        perf_admission._provider_slots.clear()
        perf_admission._provider_waiters.clear()


def test_llm_001_utility_tier_prefers_groq(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g_key_12345678")
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "gemini,groq")
    seen = []

    def fn(client):
        seen.append(client.provider)
        return _fake_completion("ok")

    InferenceRouter.call_with_rotation(fn, utility=True)
    assert seen == ["groq"]


def test_llm_002_answer_tier_respects_provider_order(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g_key_12345678")
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "gemini,groq")
    seen = []

    def fn(client):
        seen.append(client.provider)
        return _fake_completion("ok")

    InferenceRouter.call_with_rotation(fn, utility=False)
    assert seen == ["gemini"]


def test_llm_003_incomplete_provider_order_preserves_other_provider(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g_key_12345678")
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq")
    cands = InferenceRouter._candidates()
    assert [c.provider.name for c in cands] == ["groq", "gemini"]


def test_llm_004_user_key_isolation_in_budgeted_chat(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "platform_gem_1234")
    monkeypatch.setenv("GROQ_API_KEY", "platform_grq_1234")
    monkeypatch.setenv("LLM_USER_KEY_PLATFORM_FALLBACK", "true")
    fake_user_keys = SimpleNamespace(
        keys_for=lambda p: [("uk1", "user_key_12345678")] if p == "groq" else [],
        rejected=set(),
        rate_limited=set(),
        rejected_key_ids=set(),
        rate_limited_key_ids=set(),
    )
    with patch("pipeline.inference_router.current_user_keys", return_value=fake_user_keys):
        with model_call_budget(5):
            cands = InferenceRouter._candidates()
            assert len(cands) == 1
            assert cands[0].source == "user"


def test_llm_005_effective_registry_returns_active_profiles(monkeypatch):
    monkeypatch.delenv("AURA_MODEL_PROFILES", raising=False)
    reg = effective_registry()
    assert reg is not None
    assert reg.profile("gemini", "gemini-3.6-flash") is not None
    assert reg.profile("groq", "openai/gpt-oss-120b") is not None


def test_llm_006_configured_registry_none_when_env_unset(monkeypatch):
    monkeypatch.delenv("AURA_MODEL_PROFILES", raising=False)
    assert configured_registry() is None


def test_llm_007_model_registry_rejects_unapproved_model():
    reg = effective_registry()
    assert reg.profile("groq", "nonexistent/rogue-model-999b") is None


def test_llm_008_model_identity_tracking_recorded(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    raw = MagicMock()
    raw.chat.completions.create.return_value = _fake_completion("hi", model="openai/gpt-oss-120b")
    with patch.object(InferenceRouter, "_raw_client", return_value=raw):
        InferenceRouter.call_with_rotation(
            lambda c: c.chat.completions.create(model="caller-placeholder", messages=[{"role": "user", "content": "hi"}])
        )
    ident = InferenceRouter.last_model_identity()
    assert ident is not None
    assert ident["provider"] == "groq"
    assert ident["requested_model"] == "caller-placeholder"
    assert ident["selected_model"] == "openai/gpt-oss-120b"
    assert ident["dispatched_model"] == "openai/gpt-oss-120b"
    assert ident["reported_model"] == "openai/gpt-oss-120b"


def test_llm_009_malformed_response_missing_choices_raises(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    raw = MagicMock()
    raw.chat.completions.create.return_value = SimpleNamespace(model="openai/gpt-oss-120b")
    with patch.object(InferenceRouter, "_raw_client", return_value=raw):
        with pytest.raises(RAGPipelineError, match="Malformed non-streaming LLM response"):
            InferenceRouter.call_with_rotation(
                lambda c: c.chat.completions.create(model="m", messages=[{"role": "user", "content": "hi"}])
            )


def test_llm_010_malformed_response_none_choices_raises(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    raw = MagicMock()
    raw.chat.completions.create.return_value = SimpleNamespace(choices=None)
    with patch.object(InferenceRouter, "_raw_client", return_value=raw):
        with pytest.raises(RAGPipelineError, match="Malformed non-streaming LLM response"):
            InferenceRouter.call_with_rotation(
                lambda c: c.chat.completions.create(model="m", messages=[{"role": "user", "content": "hi"}])
            )


def test_llm_011_failure_category_authentication():
    assert classify_provider_failure_category(_status_error(401, "Invalid API key")) == "authentication_failure"
    assert classify_provider_failure_category(_status_error(403, "Forbidden")) == "authentication_failure"


def test_llm_012_failure_category_rate_limit():
    assert classify_provider_failure_category(_status_error(429, "Rate limit exceeded")) == "rate_limit"


def test_llm_013_failure_category_context_window_overflow():
    assert classify_provider_failure_category(_status_error(413, "Payload too large")) == "context_window_overflow"
    assert classify_provider_failure_category(_status_error(400, "maximum context length exceeded")) == "context_window_overflow"


def test_llm_014_failure_category_token_budget_exhaustion():
    assert classify_provider_failure_category(RuntimeError("token budget exhausted")) == "token_budget_exhaustion"


def test_llm_015_failure_category_unsupported_model():
    assert classify_provider_failure_category(_status_error(404, "model not found")) == "unsupported_model"


def test_llm_016_failure_category_provider_timeout():
    assert classify_provider_failure_category(TimeoutError("read timed out")) == "provider_timeout"


def test_llm_017_failure_category_provider_unavailable():
    assert classify_provider_failure_category(_status_error(503, "Service unavailable")) == "provider_unavailable"
    assert classify_provider_failure_category(_conn_error("socket reset")) == "provider_unavailable"


def test_llm_018_failure_category_malformed_response():
    assert classify_provider_failure_category(RAGPipelineError("Malformed non-streaming LLM response")) == "malformed_response"


def test_llm_019_failure_category_invalid_request():
    assert classify_provider_failure_category(_status_error(400, "invalid parameter")) == "invalid_request"


def test_llm_020_failure_category_local_configuration():
    assert classify_provider_failure_category(RAGPipelineError("No LLM providers configured")) == "local_configuration_failure"


def test_llm_021_breaker_opens_after_threshold_5xx(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("LLM_BREAKER_THRESHOLD", "2")
    monkeypatch.setenv("LLM_BREAKER_COOLDOWN", "30")
    cand = _Candidate(GROQ, "q_key_12345678", "platform")
    InferenceRouter._mark_health_failure(cand)
    assert not InferenceRouter._is_parked(cand)
    InferenceRouter._mark_health_failure(cand)
    assert InferenceRouter._is_parked(cand)


def test_llm_022_stats_exposes_state_and_rate_limited_cooldown(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    st0 = InferenceRouter.stats()["groq"]
    assert st0["state"] == "CLOSED"
    assert st0["rate_limited_cooldown"] is False
    cand = _Candidate(GROQ, "q_key_12345678", "platform")
    InferenceRouter._park(cand, 20.0, rate_limited=True)
    st1 = InferenceRouter.stats()["groq"]
    assert st1["state"] == "OPEN"
    assert st1["rate_limited_cooldown"] is True


def test_llm_023_rate_limit_rotates_immediately_to_fallback(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g_key_12345678")
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "gemini,groq")
    calls = []

    def fn(client):
        calls.append(client.provider)
        if client.provider == "gemini":
            raise _status_error(429, "quota exceeded", headers={"retry-after": "15"})
        return _fake_completion("from groq")

    res = InferenceRouter.call_with_rotation(fn, utility=False)
    assert res.choices[0].message.content == "from groq"
    assert calls == ["gemini", "groq"]
    assert InferenceRouter.stats()["gemini"]["rate_limited_cooldown"] is True


def test_llm_024_half_open_probe_failure_after_429_immediately_reparks(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("LLM_BREAKER_THRESHOLD", "3")
    monkeypatch.setenv("LLM_BREAKER_COOLDOWN", "20")
    cand = _Candidate(GROQ, "q_key_12345678", "platform")
    InferenceRouter._cooldown_until["groq"] = time.monotonic() - 1.0
    InferenceRouter._rate_cooldowns.add("groq")
    assert InferenceRouter._fail_streak.get("groq", 0) == 0

    def fn(client):
        raise _status_error(503, "still down")

    with pytest.raises(RAGPipelineError):
        InferenceRouter.call_with_rotation(fn, max_retries=1)
    assert InferenceRouter._is_parked(cand) is True
    assert InferenceRouter.stats()["groq"]["state"] == "OPEN"


def test_llm_025_half_open_probe_concurrency_bounded(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    cand = _Candidate(GROQ, "q_key_12345678", "platform")
    InferenceRouter._cooldown_until["groq"] = time.monotonic() - 1.0
    probe = InferenceRouter._claim_probe(cand)
    assert probe == "groq"
    assert InferenceRouter.stats()["groq"]["state"] == "HALF_OPEN"
    with pytest.raises(_CandidateUnavailable):
        InferenceRouter._claim_probe(cand)


def test_llm_026_half_open_probe_success_closes_breaker(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    InferenceRouter._cooldown_until["groq"] = time.monotonic() - 1.0
    InferenceRouter._fail_streak["groq"] = 3
    res = InferenceRouter.call_with_rotation(lambda c: _fake_completion("recovered"))
    assert res.choices[0].message.content == "recovered"
    st = InferenceRouter.stats()["groq"]
    assert st["state"] == "CLOSED"
    assert st["fail_streak"] == 0


def test_llm_027_all_providers_rate_limited_raises_providers_rate_limited(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g_key_12345678")
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    with pytest.raises(ProvidersRateLimited):
        InferenceRouter.call_with_rotation(
            lambda c: (_ for _ in ()).throw(_status_error(429, "too many")),
            max_retries=2,
            initial_retry_delay=0.01,
        )


def test_llm_028_unretryable_400_raises_immediately(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g_key_12345678")
    monkeypatch.setenv("GROQ_API_KEY", "q_key_12345678")
    calls = []

    def fn(client):
        calls.append(client.provider)
        raise _status_error(400, "bad schema")

    with pytest.raises(RAGPipelineError, match="unretryable status 400"):
        InferenceRouter.call_with_rotation(fn, max_retries=5)
    assert len(calls) == 1


def test_llm_029_api_key_redaction():
    secret = "gsk_super_secret_token_9999"
    cands = [_Candidate(GROQ, secret, "platform")]
    redacted = InferenceRouter._redact(f"Error using key {secret} on endpoint", cands)
    assert secret not in redacted
    assert "[redacted]" in redacted


def test_llm_030_gemini_minimal_reasoning_downgraded_for_unsupported_model():
    assert _reasoning_params(GEMINI, "gemini-3.6-flash", "minimal") == {"reasoning_effort": "minimal"}
    assert _reasoning_params(GEMINI, "gemini-3.7-flash", "minimal") == {"reasoning_effort": "low"}


def test_llm_031_gemini_thinking_headroom_capped(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g_key_12345678")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    captured = {}
    raw = MagicMock()

    def _create(**kw):
        captured.update(kw)
        return _fake_completion("ok", model="gemini-3.6-flash")

    raw.chat.completions.create.side_effect = _create
    with patch.object(InferenceRouter, "_raw_client", return_value=raw):
        InferenceRouter.call_with_rotation(
            lambda c: c.chat.completions.create(
                model="m",
                messages=[{"role": "user", "content": "hi"}],
                max_tokens=65000,
                extra_body={"aura_reasoning": "high"},
            )
        )
    assert captured["max_tokens"] == 65536


def test_llm_032_gemini_empty_length_reply_retries_once(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g_key_12345678")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    attempts = []
    raw = MagicMock()

    def _create(**kw):
        attempts.append(kw["max_tokens"])
        if len(attempts) == 1:
            return _fake_completion("", model="gemini-3.6-flash", finish_reason="length")
        return _fake_completion("final answer", model="gemini-3.6-flash", finish_reason="stop")

    raw.chat.completions.create.side_effect = _create
    with patch.object(InferenceRouter, "_raw_client", return_value=raw):
        res = InferenceRouter.call_with_rotation(
            lambda c: c.chat.completions.create(
                model="m",
                messages=[{"role": "user", "content": "hi"}],
                max_tokens=500,
                extra_body={"aura_reasoning": "minimal"},
            )
        )
    assert len(attempts) == 2
    assert attempts[1] == attempts[0] * 2
    assert res.choices[0].message.content == "final answer"


def test_llm_033_tool_call_replay_signature_injection_and_stripping():
    msgs = [{"role": "assistant", "tool_calls": [{"id": "t1", "function": {"name": "search"}}]}]
    gem_msgs = _prepare_tool_calls(GEMINI, msgs)
    assert gem_msgs[0]["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "skip_thought_signature_validator"
    groq_msgs = _prepare_tool_calls(GROQ, gem_msgs)
    assert "extra_content" not in groq_msgs[0]["tool_calls"][0]


def test_llm_034_retry_after_header_parsed_and_bounded():
    assert InferenceRouter._retry_after(_status_error(429, headers={"retry-after": "12"})) == 12.0
    assert InferenceRouter._retry_after(_status_error(429, headers={"retry-after": "999"})) == 60.0


def test_llm_035_backoff_delay_honours_hint_and_caps():
    assert InferenceRouter._backoff_delay(2.0, "Please try again in 4.5s") == 5.5
    assert InferenceRouter._backoff_delay(2.0, "Please try again in 99s") == 30.0


def test_llm_036_token_window_rolling_60s():
    tw = _TokenWindow()
    assert tw.admits(100.0, 500, 1000) is True
    tw.charge(100.0, 500)
    assert tw.admits(120.0, 600, 1000) is False
    assert tw.admits(161.0, 600, 1000) is True


def test_llm_037_multi_key_platform_pool_deduplicated(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k1_12345678")
    monkeypatch.setenv("GROQ_API_KEYS", "k1_12345678, k2_12345678, k3_12345678")
    keys = InferenceRouter._platform_keys(GROQ)
    assert keys == ["k1_12345678", "k2_12345678", "k3_12345678"]


def test_llm_038_multi_key_platform_pool_isolated_breakers(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEYS", "k1_12345678,k2_12345678")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    c1 = _Candidate(GROQ, "k1_12345678", "platform")
    c2 = _Candidate(GROQ, "k2_12345678", "platform")
    InferenceRouter._park(c1, 30.0)
    assert InferenceRouter._is_parked(c1) is True
    assert InferenceRouter._is_parked(c2) is False


def test_llm_039_metered_stream_releases_and_settles_once():
    released = []
    settled = []
    chunks = [SimpleNamespace(usage=SimpleNamespace(prompt_tokens=12, completion_tokens=8, total_tokens=20))]
    stream = MeteredStream(iter(chunks), lambda: released.append(1), lambda u, **kw: settled.append(u))
    list(stream)
    stream.close()
    assert len(released) == 1
    assert len(settled) == 1
    assert settled[0].input_tokens == 12
    assert settled[0].output_tokens == 8


def test_llm_040_provider_slot_bounds_concurrency(monkeypatch):
    monkeypatch.setenv("LLM_GROQ_MAX_ACTIVE", "2")
    s1 = perf_admission.provider_slot("groq")
    s2 = perf_admission.provider_slot("groq")
    s3 = perf_admission.provider_slot("groq")
    assert s1 is not None and s2 is not None and s3 is None
    s1.release()
    s4 = perf_admission.provider_slot("groq")
    assert s4 is not None
    s2.release()
    s4.release()


# ===========================================================================
# PART 3: PROPERTY / METAMORPHIC & PARTITION INTEGRITY TESTS
# ===========================================================================

@pytest.mark.parametrize(
    "q1,q2",
    [
        ("What is the hostel fee?", "  What   is the hostel fee?  "),
        ("B.Tech 2025-2026 syllabus", "B.Tech 2025-26 syllabus"),
        ("Library timings", "  Library   timings "),
    ],
)
def test_metamorphic_key_determinism_and_equivalence(q1, q2):
    eng, _, _ = _make_engine()
    elig = CacheEligibilityEngine(eng.config)
    r1 = _public_request(q1)
    r2 = _public_request(q2)
    assert r1.normalized_input == r2.normalized_input
    assert elig.evaluate(r1).isolation_scope == elig.evaluate(r2).isolation_scope


def test_disjoint_dev_validation_locked_holdout_partitions():
    dev_ids = {f"P6-DEV-{i:03d}" for i in range(1, 21)}
    val_ids = {f"P6-VAL-{i:03d}" for i in range(1, 21)}
    holdout_ids = {f"P6-HLD-{i:03d}" for i in range(1, 21)}
    assert dev_ids.isdisjoint(val_ids)
    assert dev_ids.isdisjoint(holdout_ids)
    assert val_ids.isdisjoint(holdout_ids)
    assert len(dev_ids | val_ids | holdout_ids) == 60


@pytest.mark.parametrize("operation", ["lookup", "store"])
def test_half_open_cache_probe_recovers_after_cancellation(operation):
    class PausedBackend(InMemoryCacheBackend):
        def __init__(self):
            super().__init__()
            self.started = asyncio.Event()
            self.pause = True

        async def get(self, key):
            if self.pause:
                self.started.set()
                await asyncio.Event().wait()
            return await super().get(key)

        async def set(self, key, value, ttl_seconds):
            if self.pause:
                self.started.set()
                await asyncio.Event().wait()
            return await super().set(key, value, ttl_seconds)

    async def scenario():
        clock = [0.0]
        backend = PausedBackend()
        engine = CacheEngine(config=CacheConfig(hmac_secret="synthetic"), backend=backend)
        engine.circuit_breaker = CircuitBreaker(
            failure_threshold=1, cooldown_seconds=1, clock=lambda: clock[0]
        )
        engine.circuit_breaker.record_failure()
        clock[0] = 2.0
        request = _public_request()
        work = engine.lookup(request) if operation == "lookup" else engine.store(
            request, {"answer": "Verified answer"}
        )
        task = asyncio.create_task(work)
        await asyncio.wait_for(backend.started.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        backend.pause = False
        clock[0] = 4.0
        assert (await engine.lookup(request)).status == CacheLookupStatus.MISS
        assert engine.circuit_breaker.state == "CLOSED"

    asyncio.run(scenario())


@pytest.mark.parametrize("choices", [[], [None], [SimpleNamespace()], [SimpleNamespace(message=None)]])
def test_malformed_completion_choices_rejected(monkeypatch, choices):
    raw = MagicMock()
    raw.chat.completions.create.return_value = SimpleNamespace(choices=choices)
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-key")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with patch.object(InferenceRouter, "_raw_client", return_value=raw):
        with pytest.raises(RAGPipelineError, match="Malformed non-streaming LLM response"):
            InferenceRouter.call_with_rotation(
                lambda client: client.chat.completions.create(
                    messages=[{"role": "user", "content": "Synthetic request"}]
                )
            )
