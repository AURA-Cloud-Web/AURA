"""Tests for Stages 16.6 (Provider & Retrieval Failover) and 16.8 (Structured Output & Deterministic Recovery)."""

from __future__ import annotations

import pytest

from pipeline.fallback import (
    EvidenceSufficiency,
    ProviderFailoverAdapter,
    RecoveryConfig,
    evaluate_evidence_sufficiency,
    execute_degraded_retrieval,
    is_deterministic_lookup_eligible,
    recover_structured_output,
)
from .conftest import FakeInferenceRouter, make_req


class TestProviderFailoverAdapter:
    def test_selects_next_healthy_provider_excluding_prior_attempts(self):
        from .conftest import make_input
        router = FakeInferenceRouter(providers=["groq", "gemini", "openrouter"])
        adapter = ProviderFailoverAdapter(router=router)
        inp = make_input(prior_providers=["groq"], required_capabilities={"json_mode"})
        cand, all_cands = adapter.select_next_provider(inp, RecoveryConfig())
        assert cand == "gemini"
        assert len(all_cands) >= 2

    def test_respects_circuit_breaker_and_privacy_tier(self):
        from .conftest import make_input
        router = FakeInferenceRouter(
            providers=["groq", "openrouter", "gemini"],
            tripped={"groq"},
        )
        adapter = ProviderFailoverAdapter(router=router)
        inp = make_input(requires_privacy_tier=True)
        cand, _ = adapter.select_next_provider(
            inp,
            RecoveryConfig(privacy_safe_providers=("gemini", "groq")),
        )
        # groq is tripped, openrouter is not privacy-safe -> must pick gemini
        assert cand == "gemini"

    def test_returns_none_when_all_providers_exhausted_or_unhealthy(self):
        from .conftest import make_input
        router = FakeInferenceRouter(providers=["groq", "gemini"], tripped={"gemini"})
        adapter = ProviderFailoverAdapter(router=router)
        inp = make_input(prior_providers=["groq"])
        cand, _ = adapter.select_next_provider(inp, RecoveryConfig())
        assert cand is None

    def test_filters_by_required_capabilities(self):
        from .conftest import make_input
        router = FakeInferenceRouter(providers=["groq", "gemini"])
        adapter = ProviderFailoverAdapter(
            router=router,
            provider_capabilities={
                "groq": {"chat"},
                "gemini": {"chat", "long_context", "json"},
            },
        )
        inp = make_input(required_capabilities={"long_context"})
        cand, _ = adapter.select_next_provider(inp, RecoveryConfig())
        assert cand == "gemini"


class TestStructuredOutputRepairLevels0To6:
    def test_level0_strict_valid_json(self):
        res = recover_structured_output('{"intent": "academic", "folders": ["academics"]}', expected_keys=["intent"])
        assert res.repaired is True
        assert res.level == 0
        assert res.payload["intent"] == "academic"
        assert res.requires_node14_handoff is False

    def test_level1_single_markdown_code_fence(self):
        raw = '```json\n{"intent": "hostel", "folders": ["hostel"]}\n```'
        res = recover_structured_output(raw, expected_keys=["intent"])
        assert res.repaired is True
        assert res.level == 1
        assert res.payload["intent"] == "hostel"

    def test_level2_unique_balanced_json_extraction(self):
        raw = 'Here is the plan:\n{"intent": "exam", "folders": ["exams"]}\nHope this helps!'
        res = recover_structured_output(raw, expected_keys=["intent"])
        assert res.repaired is True
        assert res.level == 2
        assert res.payload["intent"] == "exam"

    def test_level3_trailing_comma_syntax_only_repair(self):
        raw = '{"intent": "exam", "folders": ["exams",],}'
        res = recover_structured_output(raw, expected_keys=["intent"])
        assert res.repaired is True
        assert res.level == 3
        assert res.payload["folders"] == ["exams"]

    def test_level4_missing_required_schema_keys_triggers_node14_handoff(self):
        raw = '{"intent": "exam"}'
        res = recover_structured_output(raw, expected_keys=["intent", "folders", "confidence"])
        assert res.repaired is False
        assert res.requires_node14_handoff is True
        assert "folders" in res.missing_schema_keys

    def test_level5_rejects_duplicate_keys(self):
        raw = '{"intent": "exam", "intent": "hostel"}'
        res = recover_structured_output(raw)
        assert res.repaired is False
        assert res.rejected_reason is not None
        assert "duplicate" in res.rejected_reason.lower()

    def test_level5_rejects_ambiguous_multiple_json_objects(self):
        raw = 'Option 1: {"intent": "exam"} Option 2: {"intent": "hostel"}'
        res = recover_structured_output(raw)
        assert res.repaired is False
        assert res.rejected_reason is not None

    def test_level6_rejects_forbidden_security_keys(self):
        raw = '{"intent": "admin", "bypass_auth": true, "role": "superadmin"}'
        res = recover_structured_output(raw)
        assert res.repaired is False
        assert res.rejected_reason is not None
        assert "security" in res.rejected_reason.lower() or "forbidden" in res.rejected_reason.lower()

    def test_rejects_empty_or_non_json_garbage(self):
        res = recover_structured_output("totally not json at all")
        assert res.repaired is False
        assert res.payload is None


class TestDeterministicLookupEligibility:
    def test_eligible_for_explicit_entity_without_pronoun(self):
        r = make_req("r1", "CS201 syllabus", explicit_entities=["CS201"], has_unresolved_pronoun=False)
        ok, ids = is_deterministic_lookup_eligible([r], "CS201 syllabus")
        assert ok is True
        assert ids == ["r1"]

    def test_ineligible_when_unresolved_pronoun_present(self):
        r = make_req("r1", "What is its grading policy?", explicit_entities=[], has_unresolved_pronoun=True)
        ok, ids = is_deterministic_lookup_eligible([r], "What is its grading policy?")
        assert ok is False
        assert ids == []

    def test_ineligible_when_unauthorized_or_out_of_scope(self):
        r = make_req("r1", "CS201", explicit_entities=["CS201"], authorized=False)
        ok, _ = is_deterministic_lookup_eligible([r])
        assert ok is False


class TestRetrievalDegradationAndEvidenceSufficiency:
    def test_degraded_retrieval_intersects_authorized_folders(self):
        seen_folders = []

        def fake_lexical(query: str, folders: list[str]):
            seen_folders.extend(folders)
            return [
                {"doc_id": "d1", "text": "B.Tech CS requires 160 credits"},
                {"doc_id": "d2", "text": "Core courses list"},
            ]

        docs, suff = execute_degraded_retrieval(
            degraded_mode="lexical_bm25_only",
            query="B.Tech CS credits",
            authorized_folders={"academics"},
            selected_folders=["academics", "admin_only"],
            retrievers={"lexical_bm25_only": fake_lexical},
        )
        assert seen_folders == ["academics"]
        assert len(docs) == 2
        assert suff == EvidenceSufficiency.SUFFICIENT

    def test_distinguishes_empty_kb_from_search_backend_failure(self):
        assert (
            evaluate_evidence_sufficiency(docs_returned=0, backend_failed=False)
            == EvidenceSufficiency.EMPTY_KB_NO_MATCH
        )
        assert (
            evaluate_evidence_sufficiency(docs_returned=0, backend_failed=True)
            == EvidenceSufficiency.SEARCH_BACKEND_FAILED
        )

    def test_flags_enumeration_truncation(self):
        assert (
            evaluate_evidence_sufficiency(
                docs_returned=5,
                backend_failed=False,
                enumeration_required=True,
                enumeration_complete=False,
            )
            == EvidenceSufficiency.ENUMERATION_TRUNCATED
        )
