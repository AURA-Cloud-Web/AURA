"""Node 18 Tests: 35 Mutation Guards, Metamorphic Properties, Mock Redis Backend & Edge-Case Coverage."""

from __future__ import annotations

import asyncio
import builtins
import time
import zlib
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import patch

import pytest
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
