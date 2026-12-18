"""Node 18 Tests: C31–C50 — Multi-Level Layers, Versioning, TTL/Freshness, Semantic Guard, Compound & Multi-Hop."""

from __future__ import annotations

import asyncio
import random
from datetime import datetime, timedelta, timezone

import pytest

from pipeline.caching import (
    AdaptiveTTLPolicy,
    CacheAdmissionStatus,
    CacheConfig,
    CacheEligibilityContext,
    CacheLayer,
    CacheLookupStatus,
    OptionalSemanticCache,
    SemanticEquivalenceGuard,
    SemanticFrame,
)

from .conftest import make_auth, make_ctx, make_engine, make_req


class TestVersioningFreshnessAndInvalidationC31ToC40:
    """C31–C40: Multi-level version isolation, schema mismatch, expiration, jitter bounds, stale-write races."""

    def test_c31_kb_update_invalidates_l4_l6_but_preserves_l1_embedding(self):
        eng, _, vm = make_engine()
        r_emb = make_req("IE406 grading", cache_layer=CacheLayer.L1_EMBEDDING, operation="embed")
        r_ans = make_req("IE406 grading", cache_layer=CacheLayer.L6_FINAL_RESPONSE, operation="answer")
        asyncio.run(eng.store(r_emb, {"vector": [0.1, 0.2, 0.3]}))
        asyncio.run(eng.store(r_ans, {"answer": "40/40/20", "sources": ["doc_1"]}))

        # Update knowledge_base version
        asyncio.run(eng.invalidate_version("knowledge_base", "kb-v2"))
        # L1 embedding MUST survive KB update!
        assert asyncio.run(eng.lookup(r_emb)).status == CacheLookupStatus.HIT
        # L6 answer MUST be invalidated!
        assert asyncio.run(eng.lookup(r_ans)).status == CacheLookupStatus.MISS

    def test_c32_c33_c34_layer_specific_version_invalidation(self):
        eng, _, _ = make_engine()
        r_emb = make_req("IE406", cache_layer=CacheLayer.L1_EMBEDDING, operation="embed")
        r_plan = make_req("IE406", cache_layer=CacheLayer.L3_PLANNING, operation="plan")
        r_ret = make_req("IE406", cache_layer=CacheLayer.L4_RETRIEVAL, operation="retrieve")

        asyncio.run(eng.store(r_emb, {"vector": [1.0, 0.0]}))
        asyncio.run(eng.store(r_plan, {"folders": ["academics"]}))
        asyncio.run(eng.store(r_ret, {"doc_ids": ["doc_1"]}))

        # C32: Embedding model update invalidates L1
        asyncio.run(eng.invalidate_version("embedding_model", "emb-v2"))
        assert asyncio.run(eng.lookup(r_emb)).status == CacheLookupStatus.MISS
        assert asyncio.run(eng.lookup(r_plan)).status == CacheLookupStatus.HIT

        # C33: Entity index update invalidates L3 and L4
        asyncio.run(eng.invalidate_version("entity_index", "ent-v2"))
        assert asyncio.run(eng.lookup(r_plan)).status == CacheLookupStatus.MISS
        assert asyncio.run(eng.lookup(r_ret)).status == CacheLookupStatus.MISS

        # C34: Folder registry update invalidates L3
        asyncio.run(eng.store(r_plan, {"folders": ["academics"]}))
        asyncio.run(eng.invalidate_version("folder_registry", "folders-v2"))
        assert asyncio.run(eng.lookup(r_plan)).status == CacheLookupStatus.MISS

    def test_c35_schema_update_rejects_incompatible_payload(self):
        eng, be, _ = make_engine()
        req = make_req("IE406 grading")
        wr = asyncio.run(eng.store(req, {"answer": "40/40/20", "sources": ["d1"]}))
        assert wr.stored and wr.key is not None
        # Mutate stored entry's schema_version directly
        blob = asyncio.run(be.get(wr.key))
        entry = eng.serializer.deserialize(blob)
        entry.schema_version = "17.0.0-old"
        be.raw_put(wr.key, eng.serializer.serialize(entry))
        res = asyncio.run(eng.lookup(req))
        assert res.status == CacheLookupStatus.SCHEMA_MISMATCH

    def test_c36_c37_c38_expiration_and_hard_boundary_jitter_clamping(self):
        cfg = CacheConfig(ttl_admission_deadline_seconds=600, ttl_jitter_ratio=0.10)
        ttl_pol = AdaptiveTTLPolicy(cfg, rng=random.Random(42))
        now = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)
        hard_deadline = now + timedelta(seconds=120)

        # Jitter MUST NEVER exceed hard_deadline across 50 samples
        for _ in range(50):
            ttl_s, exp_dt, hard_dt = ttl_pol.compute_ttl_and_expiry(
                policy_name="admission_deadline",
                now_utc=now,
                hard_expiry_utc=hard_deadline,
                apply_jitter=True,
            )
            assert ttl_s <= 120
            assert exp_dt <= hard_deadline

        # C36/C38: Lookup after expiration returns EXPIRED
        eng, _, _ = make_engine(config=cfg)
        req = make_req(
            "B.Tech admission deadline",
            elig=CacheEligibilityContext(information_category="admission_deadline", hard_expiry_utc=hard_deadline),
        )
        asyncio.run(eng.store(req, {"answer": "Dec 18 12:02 UTC", "sources": ["adm"]}, now_utc=now))
        assert asyncio.run(eng.lookup(req, now_utc=now + timedelta(seconds=60))).status == CacheLookupStatus.HIT
        assert asyncio.run(eng.lookup(req, now_utc=now + timedelta(seconds=125))).status == CacheLookupStatus.EXPIRED

    def test_c39_negative_cache_distinguishes_confirmed_absence_and_invalidates_on_kb_update(self):
        eng, _, _ = make_engine()
        # Provider failure must NOT be stored in L7 negative cache
        req_fail = make_req(
            "ZZ999 syllabus",
            cache_layer=CacheLayer.L7_NEGATIVE_RETRIEVAL,
            elig=CacheEligibilityContext(is_negative_confirmed_absence=False, is_provider_failure=True),
        )
        wr_fail = asyncio.run(eng.store(req_fail, {"empty": True}))
        assert wr_fail.stored is False

        # Confirmed absence IS stored in L7 and invalidated when KB updates
        req_ok = make_req(
            "ZZ999 syllabus",
            cache_layer=CacheLayer.L7_NEGATIVE_RETRIEVAL,
            elig=CacheEligibilityContext(is_negative_confirmed_absence=True),
        )
        wr_ok = asyncio.run(eng.store(req_ok, {"empty": True, "reason": "no_matching_course_doc"}))
        assert wr_ok.stored is True
        assert asyncio.run(eng.lookup(req_ok)).status == CacheLookupStatus.HIT

        asyncio.run(eng.invalidate_version("knowledge_base", "kb-v2"))
        assert asyncio.run(eng.lookup(req_ok)).status == CacheLookupStatus.MISS

    def test_c40_stale_write_race_rejected_when_version_changes_mid_compute(self):
        eng, _, vm = make_engine()
        req = make_req("IE406 grading")
        elig = eng.eligibility_engine.evaluate(req)
        _, _, _, _, snap_v1 = eng.build_key_context(req, elig)

        # Ingestion publishes V2 while request was computing V1
        vm.update_versions(knowledge_base="kb-v2")

        wr = asyncio.run(eng.store(req, {"answer": "Old V1 answer", "sources": ["d1"]}, dependency_snapshot=snap_v1))
        assert wr.stored is False
        assert wr.admission_status == CacheAdmissionStatus.REJECTED_UNSTABLE
        assert asyncio.run(eng.lookup(req)).status == CacheLookupStatus.MISS


class TestSemanticGuardCompoundAndMultiHopC41ToC50:
    """C41–C50: Semantic equivalence hard rejections, compound requirement reuse, multi-hop producer bindings."""

    def test_c41_to_c45_semantic_equivalence_guard_strict_rules(self):
        guard = SemanticEquivalenceGuard(similarity_threshold=0.90)
        base = SemanticFrame(
            query_text="What is the grading policy of IE406?",
            embedding=(0.9, 0.4, 0.1),
            course_codes=("IE406",),
            academic_year="2026-27",
            requested_attributes=("grading",),
            authorization_fingerprint="pub_v1",
            dependency_versions={"kb": "v1"},
        )
        # C41: Equivalent paraphrase passes
        paraphrase = SemanticFrame(
            query_text="How is IE406 graded?",
            embedding=(0.89, 0.42, 0.11),
            course_codes=("IE406",),
            academic_year="2026-27",
            requested_attributes=("grading",),
            authorization_fingerprint="pub_v1",
            dependency_versions={"kb": "v1"},
        )
        ok, _ = guard.check_equivalence(base, paraphrase)
        assert ok is True

        # C42: Different course code rejected EVEN with 1.0 cosine similarity!
        diff_course = SemanticFrame(
            query_text="How is IT582 graded?",
            embedding=(0.9, 0.4, 0.1),
            course_codes=("IT582",),
            academic_year="2026-27",
            requested_attributes=("grading",),
            authorization_fingerprint="pub_v1",
            dependency_versions={"kb": "v1"},
        )
        ok2, r2 = guard.check_equivalence(base, diff_course)
        assert ok2 is False and "course_code_mismatch" in r2

        # C43: Different negation rejected
        diff_neg = SemanticFrame(
            query_text="Not graded",
            embedding=(0.9, 0.4, 0.1),
            course_codes=("IE406",),
            academic_year="2026-27",
            requested_attributes=("grading",),
            negations=("not",),
            authorization_fingerprint="pub_v1",
            dependency_versions={"kb": "v1"},
        )
        ok3, r3 = guard.check_equivalence(base, diff_neg)
        assert ok3 is False and "negation_mismatch" in r3

        # C44: Different academic year rejected
        diff_ay = SemanticFrame(
            query_text="IE406 grading 2024-25",
            embedding=(0.9, 0.4, 0.1),
            course_codes=("IE406",),
            academic_year="2024-25",
            requested_attributes=("grading",),
            authorization_fingerprint="pub_v1",
            dependency_versions={"kb": "v1"},
        )
        ok4, r4 = guard.check_equivalence(base, diff_ay)
        assert ok4 is False and "academic_year_mismatch" in r4

        # C45: Different requested attribute rejected (deadline vs fee)
        diff_attr = SemanticFrame(
            query_text="IE406 fee",
            embedding=(0.9, 0.4, 0.1),
            course_codes=("IE406",),
            academic_year="2026-27",
            requested_attributes=("fee",),
            authorization_fingerprint="pub_v1",
            dependency_versions={"kb": "v1"},
        )
        ok5, r5 = guard.check_equivalence(base, diff_attr)
        assert ok5 is False and "requested_attribute_mismatch" in r5

        # Semantic final-answer cache is disabled by default
        sc = OptionalSemanticCache(CacheConfig())
        sc.register(base, {"answer": "40/40/20"})
        match, reasons = sc.find_match(paraphrase, is_final_answer=True)
        assert match is None and "semantic_answer_cache_disabled" in reasons

    def test_c46_c47_c48_compound_mixed_public_and_private_requirements(self):
        eng, _, _ = make_engine()
        calls = {"r1": 0, "r2": 0, "r3": 0}

        r1 = make_req("IE406 grading", requirement_id="r1")
        r2 = make_req("My timetable tomorrow", requirement_id="r2", elig=CacheEligibilityContext(is_personal_data=True))
        r3 = make_req("Library timings", requirement_id="r3", ctx=make_ctx("Library timings", resolved_entities=("library",)))

        async def c1():
            calls["r1"] += 1
            return {"answer": "IE406: 40/40/20", "sources": ["d1"]}

        async def c2():
            calls["r2"] += 1
            return {"answer": "Private timetable row"}

        async def c3():
            calls["r3"] += 1
            return {"answer": "Library 8am-10pm", "sources": ["d3"]}

        # First run: all 3 compute
        out1 = asyncio.run(eng.execute_compound_requirements([(r1, c1), (r2, c2), (r3, c3)]))
        assert [x[0] for x in out1] == ["r1", "r2", "r3"]
        assert calls == {"r1": 1, "r2": 1, "r3": 1}

        # Second run: r1 and r3 HIT cache, r2 (private timetable) MUST still execute!
        out2 = asyncio.run(eng.execute_compound_requirements([(r1, c1), (r2, c2), (r3, c3)]))
        assert [x[2] for x in out2] == [CacheLookupStatus.HIT, CacheLookupStatus.BYPASSED, CacheLookupStatus.HIT]
        assert calls == {"r1": 1, "r2": 2, "r3": 1}

    def test_c49_c50_multihop_consumer_key_depends_on_verified_producer_binding(self):
        eng, _, _ = make_engine()
        r2_patel = make_req(
            "his publications",
            ctx=make_ctx(
                "Dr. Patel publications",
                resolved_entities=("Dr. Patel",),
                producer_bindings=(("instructor", "Dr. Patel"),),
                producer_evidence_versions=("doc_ie406_v1",),
            ),
        )
        r2_sharma = make_req(
            "his publications",
            ctx=make_ctx(
                "Dr. Sharma publications",
                resolved_entities=("Dr. Sharma",),
                producer_bindings=(("instructor", "Dr. Sharma"),),
                producer_evidence_versions=("doc_ie406_v2",),
            ),
        )
        asyncio.run(eng.store(r2_patel, {"answer": "Dr. Patel IEEE papers", "sources": ["p1"]}))
        assert asyncio.run(eng.lookup(r2_patel)).status == CacheLookupStatus.HIT
        # Changed instructor binding MUST NOT reuse Dr. Patel's publications!
        assert asyncio.run(eng.lookup(r2_sharma)).status == CacheLookupStatus.MISS
