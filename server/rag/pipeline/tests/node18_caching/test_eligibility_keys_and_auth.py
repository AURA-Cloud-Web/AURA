"""Node 18 Tests: C01–C30 — Eligibility, Context Fingerprints, Canonical Keys, Authorization & Privacy."""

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


def test_document_index_capacity_and_revocation_are_shared_across_engines():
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


def test_document_invalidation_fences_inflight_computation_across_engines():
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
