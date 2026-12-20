"""Consolidated Node 18 eligibility, keys, auth, versioning, TTL, semantic, and compound caching tests."""


from __future__ import annotations

import asyncio
import pytest
from pipeline.caching import (
    CacheConfig,
    CacheEligibilityContext,
    CacheIsolationScope,
    CacheLookupStatus,
    normalize_semantic_input,
)
from .conftest import make_auth, make_ctx, make_engine, make_req
import random
from datetime import datetime, timedelta, timezone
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
from .conftest import make_ctx, make_engine, make_req




# ── test_eligibility_keys_and_auth ──

class TestEligibilityKeysAndAuth:
    def test_document_index_capacity_and_revocation_are_shared_across_engines(self):
        from pipeline.caching import CacheEngine, InMemoryCacheBackend

        async def scenario():
            backend = InMemoryCacheBackend()
            cfg = CacheConfig(hmac_secret="synthetic", max_reverse_index_members=1)
            first = CacheEngine(config=cfg, backend=backend)
            second = CacheEngine(config=cfg, backend=backend)
            req_a, req_b, other = (make_req(query) for query in ("first", "second", "other"))
            payload = {"answer": "Verified", "sources": []}
            assert (await first.store(req_a, payload, document_ids=["doc"])).stored
            assert not (await second.store(req_b, payload, document_ids=["doc"])).stored
            assert (await second.store(other, payload, document_ids=["unrelated"])).stored
            # Simulate a pre-fix entry with a missing reverse-index registration.
            key_a = first.build_key_context(req_a, first.eligibility_engine.evaluate(req_a))[0]
            raw = await backend.get(key_a)
            await backend.delete(first.invalidation_manager._doc_index_key("doc"))
            await first.invalidate_document("doc", revoke=True)
            backend.raw_put(key_a, raw)
            assert (await second.lookup(req_a)).status == CacheLookupStatus.INVALIDATED
            assert not (await second.store(req_b, payload, document_ids=["doc"])).stored
            assert (await second.lookup(other)).status == CacheLookupStatus.HIT

        asyncio.run(scenario())

    def test_document_invalidation_fences_inflight_computation_across_engines(self):
        from pipeline.caching import CacheEngine, InMemoryCacheBackend

        async def scenario():
            backend = InMemoryCacheBackend()
            first, second = CacheEngine(backend=backend), CacheEngine(backend=backend)
            request = make_req("Fresh evidence")
            started, release = asyncio.Event(), asyncio.Event()

            async def compute():
                started.set()
                await release.wait()
                return {"answer": "Stale evidence"}

            task = asyncio.create_task(second.get_or_compute(
                request, compute, document_ids_extractor=lambda _: ["document"],
            ))
            await asyncio.wait_for(started.wait(), timeout=2)
            await first.invalidate_document("document")
            release.set()
            _, _, write = await task
            assert write is not None and not write.stored
            assert (await second.lookup(request)).status == CacheLookupStatus.MISS
            assert (await second.store(request, {"answer": "Current evidence"}, document_ids=["document"])).stored
            assert (await second.lookup(request)).payload == {"answer": "Current evidence"}

        asyncio.run(scenario())

class TestCacheEligibilityC01ToC10:
    """C01–C10: Read/write eligibility separation and mandatory exclusions."""

    def test_c01_stable_public_academic_answer_eligible(self):
        eng, _, _ = make_engine()
        d = eng.eligibility_engine.evaluate(make_req("What is IE406 grading policy?"))
        assert d.read_allowed is True
        assert d.write_allowed is True
        assert d.isolation_scope == CacheIsolationScope.PUBLIC_SHARED

    @pytest.mark.parametrize(
        "label,kwargs",
        [
            ("c02_personal_grades", {"is_personal_data": True}),
            ("c03_personal_timetable", {"is_private_record": True}),
            ("c04_calendar_creation", {"is_side_effecting_action": True}),
            ("c05_campus_pulse_mutation", {"has_side_effect_result": True}),
            ("c06_pending_clarification", {"is_pending_clarification": True}),
            ("c07_pending_confirmation", {"is_pending_confirmation": True}),
            ("uncertain_outcome", {"is_uncertain_outcome": True}),
            ("unsafe_request", {"is_unsafe_request": True}),
            ("contains_secrets", {"contains_secrets": True}),
            ("auth_failure", {"is_auth_failure": True}),
        ],
    )
    def test_c02_to_c07_hard_exclusions_deny_read_and_write(self, label, kwargs):
        eng, _, _ = make_engine()
        req = make_req("Query", elig=CacheEligibilityContext(**kwargs))
        d = eng.eligibility_engine.evaluate(req)
        assert d.read_allowed is False
        assert d.write_allowed is False
        assert d.isolation_scope == CacheIsolationScope.NO_CACHE

    @pytest.mark.parametrize(
        "label,kwargs",
        [
            ("c08_unvalidated_response", {"response_validated": False}),
            ("c09_incomplete_stream", {"is_incomplete_stream": True}),
            ("c10_provider_failure", {"is_provider_failure": True}),
            ("node17_veto", {"node17_eligible": False, "node17_reason_codes": ("partial_result",)}),
        ],
    )
    def test_c08_to_c10_write_denied_separately_from_read(self, label, kwargs):
        eng, _, _ = make_engine()
        req = make_req("What is IE406 grading policy?", elig=CacheEligibilityContext(**kwargs))
        d = eng.eligibility_engine.evaluate(req)
        assert d.write_allowed is False
        assert d.read_allowed is True

class TestContextFingerprintsAndCanonicalKeysC11ToC20:
    """C11–C20: Canonical key stability, collision prevention, context-aware fingerprinting."""

    def _key(self, eng, req):
        elig = eng.eligibility_engine.evaluate(req)
        key, _ = eng.build_key_context(req, elig)[:2]
        return key

    def test_c11_equivalent_canonical_inputs_produce_stable_keys(self):
        eng, _, _ = make_engine()
        k1 = self._key(eng, make_req("IE406   grading  for  2025–26", ctx=make_ctx("IE406 grading for 2025-26", academic_year="2025–26")))
        k2 = self._key(eng, make_req("IE406 grading for 2025/2026", ctx=make_ctx("IE406 grading for 2025/2026", academic_year="2025/2026")))
        assert k1 == k2
        assert normalize_semantic_input("2025–26") == "2025-26"

    def test_c12_different_course_codes_produce_different_keys(self):
        eng, _, _ = make_engine()
        k1 = self._key(eng, make_req("Who teaches IE406?", ctx=make_ctx("Who teaches IE406?", resolved_entities=("IE406",))))
        k2 = self._key(eng, make_req("Who teaches IT582?", ctx=make_ctx("Who teaches IT582?", resolved_entities=("IT582",))))
        assert k1 != k2

    def test_c13_different_academic_years_produce_different_keys(self):
        eng, _, _ = make_engine()
        k1 = self._key(eng, make_req("IE406 grading", ctx=make_ctx("IE406 grading", academic_year="2025-26")))
        k2 = self._key(eng, make_req("IE406 grading", ctx=make_ctx("IE406 grading", academic_year="2026-27")))
        assert k1 != k2

    def test_c14_different_admission_batches_produce_different_keys(self):
        eng, _, _ = make_engine()
        k1 = self._key(eng, make_req("Compulsory courses", ctx=make_ctx("Compulsory courses", admission_batch="2021-22")))
        k2 = self._key(eng, make_req("Compulsory courses", ctx=make_ctx("Compulsory courses", admission_batch="2026-27")))
        assert k1 != k2

    def test_c15_negation_changes_key(self):
        eng, _, _ = make_engine()
        k1 = self._key(eng, make_req("Mandatory attendance", ctx=make_ctx("Mandatory attendance", negations=())))
        k2 = self._key(eng, make_req("Not mandatory attendance", ctx=make_ctx("Not mandatory attendance", negations=("not",))))
        assert k1 != k2

    def test_c16_exclusion_changes_key(self):
        eng, _, _ = make_engine()
        k1 = self._key(eng, make_req("List visiting faculty", ctx=make_ctx("List visiting faculty", exclusions=())))
        k2 = self._key(eng, make_req("List faculty excluding visiting faculty", ctx=make_ctx("List faculty excluding visiting faculty", exclusions=("visiting",))))
        assert k1 != k2

    def test_c17_comparison_targets_and_quantifiers_change_key(self):
        eng, _, _ = make_engine()
        k1 = self._key(eng, make_req("Compare B.Tech and M.Tech", ctx=make_ctx("Compare", comparison_targets=("B.Tech", "M.Tech"))))
        k2 = self._key(eng, make_req("Compare B.Tech and PhD", ctx=make_ctx("Compare", comparison_targets=("B.Tech", "PhD"))))
        assert k1 != k2

        q1 = self._key(eng, make_req("List all compulsory courses", ctx=make_ctx("List compulsory courses", quantifiers=("all",), completeness_required=True)))
        q2 = self._key(eng, make_req("List five compulsory courses", ctx=make_ctx("List compulsory courses", quantifiers=("5",), completeness_required=False)))
        assert q1 != q2

    def test_c18_different_followup_contexts_produce_different_keys(self):
        eng, _, _ = make_engine()
        k1 = self._key(eng, make_req("What about the instructor?", ctx=make_ctx("Who teaches IE406?", resolved_entities=("IE406",), referenced_turn_digests=("turn_ie406",))))
        k2 = self._key(eng, make_req("What about the instructor?", ctx=make_ctx("Who teaches IT582?", resolved_entities=("IT582",), referenced_turn_digests=("turn_it582",))))
        assert k1 != k2

    def test_c19_irrelevant_history_does_not_break_standalone_reuse(self):
        eng, _, _ = make_engine()
        # Both standalone public queries have no referenced turns; unrelated chat history is never hashed
        r1 = make_req("What is the library timing?", request_id="u1_req", ctx=make_ctx("What is the library timing?", resolved_entities=("library",)))
        r2 = make_req("What is the library timing?", request_id="u2_req", ctx=make_ctx("What is the library timing?", resolved_entities=("library",)))
        assert self._key(eng, r1) == self._key(eng, r2)

    def test_c20_relative_dates_resolve_to_distinct_temporal_keys(self):
        eng, _, _ = make_engine()
        k1 = self._key(eng, make_req("What events are happening tomorrow?", ctx=make_ctx("Events", resolved_date="2026-12-19")))
        k2 = self._key(eng, make_req("What events are happening tomorrow?", ctx=make_ctx("Events", resolved_date="2026-12-20")))
        assert k1 != k2

class TestAuthorizationAndPrivacyC21ToC30:
    """C21–C30: Public reuse, cohort isolation, role revocation, no raw PII in keys, live recheck."""

    def test_c21_public_content_reused_across_eligible_users(self):
        eng, _, _ = make_engine()
        u1 = make_req("IE406 grading", auth=make_auth(user_id="202301001", role="student", is_public_only=True))
        u2 = make_req("IE406 grading", auth=make_auth(user_id="202301002", role="guest", is_public_only=True))
        asyncio.run(eng.store(u1, {"answer": "40/40/20", "sources": ["doc_ie406"]}))
        hit = asyncio.run(eng.lookup(u2))
        assert hit.status == CacheLookupStatus.HIT
        assert hit.payload["answer"] == "40/40/20"

    def test_c22_c23_restricted_cohort_isolated_from_public_and_other_cohorts(self):
        eng, _, _ = make_engine()
        r_fac = make_req(
            "Internal senate memo",
            auth=make_auth(user_id="fac_1", role="faculty", effective_permissions=("faculty_read",), authorized_folders=("senate",), is_public_only=False),
            elig=CacheEligibilityContext(is_public_information=False, is_restricted_cohort=True),
        )
        r_pub = make_req(
            "Internal senate memo",
            auth=make_auth(user_id="guest_1", role="guest", is_public_only=True),
            elig=CacheEligibilityContext(is_public_information=True),
        )
        r_other_fac = make_req(
            "Internal senate memo",
            auth=make_auth(user_id="fac_2", role="faculty", effective_permissions=("basic_read",), authorized_folders=("academics",), is_public_only=False),
            elig=CacheEligibilityContext(is_public_information=False, is_restricted_cohort=True),
        )
        asyncio.run(eng.store(r_fac, {"answer": "Restricted senate rule", "sources": ["senate_doc"]}))
        assert asyncio.run(eng.lookup(r_pub)).status == CacheLookupStatus.MISS
        assert asyncio.run(eng.lookup(r_other_fac)).status == CacheLookupStatus.MISS

    def test_c24_role_revocation_prevents_subsequent_reuse(self):
        revoked = {"flag": False}
        eng, _, _ = make_engine(live_auth_check=lambda auth, entry: not revoked["flag"])
        req = make_req("IE406 grading")
        asyncio.run(eng.store(req, {"answer": "40/40/20", "sources": ["doc_ie406"]}))
        assert asyncio.run(eng.lookup(req)).status == CacheLookupStatus.HIT
        revoked["flag"] = True
        denied = asyncio.run(eng.lookup(req))
        assert denied.status == CacheLookupStatus.AUTHORIZATION_MISMATCH
        assert denied.payload is None

    def test_c25_document_visibility_change_revocation_prevents_reuse(self):
        eng, _, _ = make_engine()
        req = make_req("Draft exam schedule")
        asyncio.run(eng.store(req, {"answer": "Dec 20", "sources": ["doc_exam"]}, document_ids=["doc_exam"]))
        assert asyncio.run(eng.lookup(req)).status == CacheLookupStatus.HIT
        asyncio.run(eng.invalidate_document("doc_exam", revoke=True))
        res = asyncio.run(eng.lookup(req))
        assert res.status in (CacheLookupStatus.MISS, CacheLookupStatus.INVALIDATED)

    def test_c26_c27_raw_pii_absent_from_redis_keys(self):
        eng, _, _ = make_engine(config=CacheConfig(hmac_secret="test_hmac_secret"))
        req = make_req(
            "IE406 grading",
            auth=make_auth(user_id="meet.virugama@dau.ac.in", role="student", is_public_only=False),
            elig=CacheEligibilityContext(is_public_information=False, is_restricted_cohort=True),
        )
        elig = eng.eligibility_engine.evaluate(req)
        key, _ = eng.build_key_context(req, elig)[:2]
        assert "meet.virugama" not in key
        assert "dau.ac.in" not in key
        assert "IE406" not in key

    def test_c28_c29_c30_client_auth_fingerprint_and_live_auth_outage_fail_closed(self):
        # C28: Client-supplied auth fingerprint rejected
        eng, _, _ = make_engine()
        req_forged = make_req("IE406", elig=CacheEligibilityContext(client_supplied_auth_fingerprint=True))
        assert asyncio.run(eng.lookup(req_forged)).status == CacheLookupStatus.BYPASSED

        # C30: Live auth exception fails closed (never falls back to unrestricted reuse)
        def auth_crash(auth, entry):
            raise ConnectionError("RBAC service down")

        eng_crash, _, _ = make_engine(live_auth_check=auth_crash)
        req = make_req("IE406 grading")
        asyncio.run(eng_crash.store(req, {"answer": "40/40/20", "sources": ["doc_1"]}))
        res = asyncio.run(eng_crash.lookup(req))
        assert res.status == CacheLookupStatus.AUTHORIZATION_MISMATCH
        assert res.payload is None


# ── test_versioning_ttl_semantic_and_compound ──

class TestVersioningFreshnessAndInvalidationC31ToC40:
    """C31–C40: Multi-level version isolation, schema mismatch, expiration, jitter bounds, stale-write races."""

    def test_c31_kb_update_invalidates_l4_l6_but_preserves_l1_embedding(self):
        eng, _, _vm = make_engine()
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
            ttl_s, exp_dt, _hard_dt = ttl_pol.compute_ttl_and_expiry(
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
