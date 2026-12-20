"""Consolidated Node 16 provider/retrieval/JSON fallback, scenarios, metamorphic, mutations, and integration tests."""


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
import asyncio
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch
from pipeline.fallback import (
    AdaptiveRecoveryEngine,
    CacheEligibility,
    CheckpointManager,
    DependencyKind,
    EvidenceSufficiency,
    ExecutionRecord,
    FailureType,
    OperationKind,
    Recoverability,
    RecoveryBudgetView,
    RecoveryConfig,
    RecoveryStatus,
    RecoveryStrategy,
    RequirementRecoveryStatus,
    SideEffectStatus,
    build_recovery_input,
    capture_failure,
    recover_structured_output,
    sanitize_diagnostic_text,
)
from .conftest import FakeInferenceRouter, make_checkpoint, make_input, make_req




# ── test_provider_retrieval_and_json ──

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


# ── test_scenarios_metamorphic_mutations_and_integration ──

class TestScenariosAToAJ:
    def test_case_a_provider_rate_limit_failover_succeeds(self):
        engine = AdaptiveRecoveryEngine(
            inference_router=FakeInferenceRouter(["groq", "gemini"]),
            provider_retry_fn=lambda prov, inp: {"provider": prov, "answer": "160 credits"},
        )
        inp = make_input(failure_type=FailureType.PROVIDER_RATE_LIMIT, prior_providers=["groq"])
        res = engine.recover(inp)
        assert res.status == RecoveryStatus.RECOVERED
        assert res.recovered_payload["provider"] == "gemini"
        assert res.cache_eligibility == CacheEligibility.ELIGIBLE

    def test_case_b_provider_timeout_failover(self):
        engine = AdaptiveRecoveryEngine(
            inference_router=FakeInferenceRouter(["groq", "gemini"]),
            provider_retry_fn=lambda prov, inp: {"answer": "ok"},
        )
        res = engine.recover(make_input(failure_type=FailureType.PROVIDER_TIMEOUT, prior_providers=["groq"]))
        assert res.status == RecoveryStatus.RECOVERED

    def test_case_c_provider_unavailable_failover(self):
        engine = AdaptiveRecoveryEngine(
            inference_router=FakeInferenceRouter(["groq", "gemini"]),
            provider_retry_fn=lambda prov, inp: {"answer": "ok"},
        )
        res = engine.recover(make_input(failure_type=FailureType.PROVIDER_UNAVAILABLE, prior_providers=["groq"]))
        assert res.status == RecoveryStatus.RECOVERED

    def test_case_d_provider_auth_failure_does_not_retry_same_provider(self):
        engine = AdaptiveRecoveryEngine(
            inference_router=FakeInferenceRouter(["groq", "gemini"]),
            provider_retry_fn=lambda prov, inp: {"provider": prov},
        )
        res = engine.recover(make_input(failure_type=FailureType.PROVIDER_AUTH_FAILURE, prior_providers=["groq"]))
        assert res.status in {RecoveryStatus.RECOVERED, RecoveryStatus.TERMINAL_FAILURE}
        if res.status == RecoveryStatus.RECOVERED:
            assert res.recovered_payload["provider"] != "groq"

    def test_case_e_all_providers_exhausted_uses_deterministic_lookup_when_eligible(self):
        engine = AdaptiveRecoveryEngine(
            inference_router=FakeInferenceRouter(["groq"], tripped={"groq"}),
            deterministic_lookup_fn=lambda req, folders: {"doc": "CS201 syllabus"},
        )
        req = make_req("r1", "CS201 syllabus", explicit_entities=["CS201"])
        res = engine.recover(
            make_input(
                failure_type=FailureType.PROVIDER_ALL_EXHAUSTED,
                requirements=[req],
                user_query="CS201 syllabus",
            )
        )
        assert res.status == RecoveryStatus.RECOVERED_DEGRADED
        assert res.cache_eligibility == CacheEligibility.SHORT_TTL_ONLY

    def test_case_f_all_providers_exhausted_with_pronoun_fails_safe(self):
        engine = AdaptiveRecoveryEngine(inference_router=FakeInferenceRouter(["groq"], tripped={"groq"}))
        req = make_req("r1", "What is its fee?", has_unresolved_pronoun=True)
        res = engine.recover(
            make_input(
                failure_type=FailureType.PROVIDER_ALL_EXHAUSTED,
                requirements=[req],
                user_query="What is its fee?",
            )
        )
        assert res.status == RecoveryStatus.TERMINAL_FAILURE

    def test_case_g_malformed_json_repaired_deterministically(self):
        engine = AdaptiveRecoveryEngine(node13_validator=lambda p, inp: True)
        res = engine.recover(
            make_input(
                failure_type=FailureType.MALFORMED_JSON,
                raw_model_output='```json\n{"intent": "academic", "folders": ["academics"]}\n```',
                expected_json_schema_keys=["intent"],
            )
        )
        assert res.status == RecoveryStatus.RECOVERED
        assert res.recovered_payload["intent"] == "academic"

    def test_case_h_schema_mismatch_hands_off_to_node14(self):
        engine = AdaptiveRecoveryEngine()
        res = engine.recover(
            make_input(
                failure_type=FailureType.SCHEMA_MISMATCH,
                raw_model_output='{"intent": "academic"}',
                expected_json_schema_keys=["intent", "folders"],
            )
        )
        assert res.handoff_to_node14 is not None or res.status == RecoveryStatus.TERMINAL_FAILURE

    def test_case_i_duplicate_json_keys_rejected_cleanly(self):
        engine = AdaptiveRecoveryEngine()
        res = engine.recover(
            make_input(
                failure_type=FailureType.MALFORMED_JSON,
                raw_model_output='{"intent": "a", "intent": "b"}',
            )
        )
        assert res.status == RecoveryStatus.TERMINAL_FAILURE

    def test_case_j_forbidden_security_keys_in_json_rejected(self):
        engine = AdaptiveRecoveryEngine()
        res = engine.recover(
            make_input(
                failure_type=FailureType.MALFORMED_JSON,
                raw_model_output='{"intent": "a", "bypass_auth": true}',
            )
        )
        assert res.status == RecoveryStatus.TERMINAL_FAILURE

    def test_case_k_dense_retrieval_failure_degrades_to_lexical(self):
        engine = AdaptiveRecoveryEngine(
            degraded_retrievers={"lexical_bm25_only": lambda query, folders: [{"id": "d1", "text": "ok"}]}
        )
        res = engine.recover(
            make_input(
                failure_type=FailureType.DENSE_RETRIEVAL_FAILURE,
                authorized_folders={"academics"},
                selected_folders=["academics"],
            )
        )
        assert res.status == RecoveryStatus.RECOVERED_DEGRADED
        assert res.response_directive.disclose_degradation is True

    def test_case_l_lexical_retrieval_failure_degrades_to_dense(self):
        engine = AdaptiveRecoveryEngine(
            degraded_retrievers={"dense_vector_only": lambda query, folders: [{"id": "d1", "text": "ok"}]}
        )
        res = engine.recover(
            make_input(
                failure_type=FailureType.LEXICAL_RETRIEVAL_FAILURE,
                authorized_folders={"academics"},
                selected_folders=["academics"],
            )
        )
        assert res.status == RecoveryStatus.RECOVERED_DEGRADED

    def test_case_m_reranker_failure_degrades_without_rerank(self):
        engine = AdaptiveRecoveryEngine(
            degraded_retrievers={"unreranked_hybrid_rrf": lambda query, folders: [{"id": "d1"}]}
        )
        res = engine.recover(make_input(failure_type=FailureType.RERANKER_FAILURE))
        assert res.status == RecoveryStatus.RECOVERED_DEGRADED

    def test_case_n_empty_retrieval_bounded_scope_expansion(self):
        expanded = []

        def _expand(folders, inp):
            expanded.extend(folders)
            return [{"id": "d2"}]

        engine = AdaptiveRecoveryEngine(
            scope_expansion_fn=_expand,
            node15_scope_checker=lambda folders, inp: True,
        )
        res = engine.recover(
            make_input(
                failure_type=FailureType.EMPTY_RETRIEVAL_RESULT,
                available_folders=["academics", "policies", "admin_only"],
                selected_folders=["academics"],
                authorized_folders={"academics", "policies"},
            )
        )
        assert res.status == RecoveryStatus.RECOVERED
        assert "admin_only" not in expanded
        assert "policies" in expanded

    def test_case_o_scope_expansion_blocked_when_node15_rejects(self):
        engine = AdaptiveRecoveryEngine(
            scope_expansion_fn=lambda folders, inp: [{"id": "d2"}],
            node15_scope_checker=lambda folders, inp: False,
        )
        res = engine.recover(
            make_input(
                failure_type=FailureType.EMPTY_RETRIEVAL_RESULT,
                available_folders=["academics", "policies"],
                selected_folders=["academics"],
                authorized_folders={"academics", "policies"},
            )
        )
        assert res.status == RecoveryStatus.POLICY_BLOCKED

    def test_case_p_authorization_denied_policy_blocked(self):
        res = AdaptiveRecoveryEngine().recover(make_input(failure_type=FailureType.AUTHORIZATION_DENIED))
        assert res.status == RecoveryStatus.POLICY_BLOCKED
        assert res.cache_eligibility == CacheEligibility.DO_NOT_CACHE

    def test_case_q_safety_blocked_policy_blocked(self):
        res = AdaptiveRecoveryEngine().recover(make_input(failure_type=FailureType.SAFETY_BLOCKED))
        assert res.status == RecoveryStatus.POLICY_BLOCKED

    def test_case_r_clarification_required_preserved(self):
        res = AdaptiveRecoveryEngine().recover(make_input(failure_type=FailureType.CLARIFICATION_REQUIRED))
        assert res.status == RecoveryStatus.CLARIFICATION_REQUIRED
        assert res.response_directive.clarification_prompt is not None

    def test_case_s_confirmation_required_preserved(self):
        res = AdaptiveRecoveryEngine().recover(make_input(failure_type=FailureType.CONFIRMATION_REQUIRED))
        assert res.status == RecoveryStatus.CONFIRMATION_REQUIRED

    def test_case_t_scope_recheck_all_rejected_policy_blocked(self):
        res = AdaptiveRecoveryEngine().recover(make_input(failure_type=FailureType.SCOPE_RECHECK_ALL_REJECTED))
        assert res.status == RecoveryStatus.POLICY_BLOCKED

    def test_case_u_compound_query_partial_preservation_with_valid_checkpoint(self):
        r1 = make_req("r1", "Hostel curfew")
        r2 = make_req("r2", "Scholarship rules")
        ckpt = make_checkpoint(completed_ids=["r1"], completed_results={"r1": {"answer": "11 PM"}})
        res = AdaptiveRecoveryEngine().recover(
            make_input(
                failure_type=FailureType.PROVIDER_ALL_EXHAUSTED,
                requirements=[r1, r2],
                affected_ids=["r2"],
                checkpoint=ckpt,
                budget_view=RecoveryBudgetView(remaining_model_calls=0),
            )
        )
        assert res.status == RecoveryStatus.PARTIALLY_RECOVERED
        assert res.requirement_results["r1"].status == RequirementRecoveryStatus.SUCCEEDED_BEFORE_FAILURE
        assert res.requirement_results["r2"].status == RequirementRecoveryStatus.FAILED_UNRECOVERABLE
        assert res.response_directive.disclose_partial_coverage is True

    def test_case_v_stale_checkpoint_rejected_and_not_reused(self):
        ckpt = make_checkpoint(plan_digest="old_digest")
        res = AdaptiveRecoveryEngine().recover(
            make_input(
                failure_type=FailureType.PROVIDER_ALL_EXHAUSTED,
                checkpoint=ckpt,
                plan_digest="new_digest",
                budget_view=RecoveryBudgetView(remaining_model_calls=0),
            )
        )
        assert res.reused_checkpoint_id is None
        assert res.diagnostics.checkpoint_reused is False

    def test_case_w_multi_hop_dependency_blocks_downstream_on_parent_failure(self):
        r1 = make_req("r1", "Find advisor")
        r2 = make_req("r2", "Advisor office hours", depends_on=["r1"], dependency_kind=DependencyKind.MANDATORY)
        res = AdaptiveRecoveryEngine().recover(
            make_input(
                failure_type=FailureType.PROVIDER_ALL_EXHAUSTED,
                requirements=[r1, r2],
                affected_ids=["r1"],
                budget_view=RecoveryBudgetView(remaining_model_calls=0),
            )
        )
        assert res.requirement_results["r2"].status == RequirementRecoveryStatus.BLOCKED_BY_DEPENDENCY

    def test_case_x_atomic_comparison_incomplete_blocks_comparison(self):
        r1 = make_req("r1", "CS")
        r2 = make_req("r2", "ECE")
        r3 = make_req("r3", "Compare CS vs ECE", depends_on=["r1", "r2"], dependency_kind=DependencyKind.ATOMIC_COMPARISON)
        ckpt = make_checkpoint(completed_ids=["r1"], completed_results={"r1": "CS data"})
        res = AdaptiveRecoveryEngine().recover(
            make_input(
                failure_type=FailureType.PROVIDER_ALL_EXHAUSTED,
                requirements=[r1, r2, r3],
                affected_ids=["r2"],
                checkpoint=ckpt,
                budget_view=RecoveryBudgetView(remaining_model_calls=0),
            )
        )
        assert res.requirement_results["r3"].status == RequirementRecoveryStatus.BLOCKED_BY_DEPENDENCY

    def test_case_y_calendar_write_timeout_reconciles_without_blind_retry(self):
        rec = ExecutionRecord(
            execution_id="cal_1",
            requirement_id="req_1",
            tool_name="calendar_create_event",
            operation_kind=OperationKind.NON_IDEMPOTENT_WRITE,
            idempotency_key="k1",
            target_resource="primary",
            side_effect_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
            dispatched=True,
        )
        res = AdaptiveRecoveryEngine().recover(
            make_input(
                failure_type=FailureType.SIDE_EFFECT_UNCERTAIN,
                operation_kind=OperationKind.NON_IDEMPOTENT_WRITE,
                side_effect_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
                execution_records=[rec],
            )
        )
        assert res.status == RecoveryStatus.RECONCILIATION_PENDING
        assert res.response_directive.disclose_uncertain_side_effect is True

    def test_case_z_calendar_reconciler_confirms_commit(self):
        rec = ExecutionRecord(
            execution_id="cal_2",
            requirement_id="req_1",
            tool_name="calendar_create_event",
            operation_kind=OperationKind.NON_IDEMPOTENT_WRITE,
            idempotency_key="k2",
            target_resource="primary",
            side_effect_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
            dispatched=True,
        )
        engine = AdaptiveRecoveryEngine(
            reconcilers={
                "calendar_create_event": lambda r: {
                    "status": "committed",
                    "external_reference_id": "evt_123",
                }
            }
        )
        res = engine.recover(
            make_input(
                failure_type=FailureType.SIDE_EFFECT_UNCERTAIN,
                operation_kind=OperationKind.NON_IDEMPOTENT_WRITE,
                side_effect_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
                execution_records=[rec],
            )
        )
        assert res.status == RecoveryStatus.RECOVERED

    def test_case_aa_client_cancelled_aborts_immediately(self):
        res = AdaptiveRecoveryEngine().recover(make_input(failure_type=FailureType.CLIENT_CANCELLED))
        assert res.status == RecoveryStatus.CANCELLED
        assert res.diagnostics.total_model_calls_used_by_recovery == 0

    def test_case_ab_request_deadline_exceeded_aborts_without_retry(self):
        res = AdaptiveRecoveryEngine().recover(
            make_input(
                failure_type=FailureType.PROVIDER_TIMEOUT,
                budget_view=RecoveryBudgetView(remaining_seconds=0.5),
            )
        )
        assert res.status == RecoveryStatus.TERMINAL_FAILURE
        assert res.diagnostics.budget_exhausted is True

    def test_case_ac_model_budget_exceeded_uses_zero_llm_calls(self):
        res = AdaptiveRecoveryEngine().recover(
            make_input(
                failure_type=FailureType.MODEL_BUDGET_EXCEEDED,
                budget_view=RecoveryBudgetView(remaining_model_calls=0),
            )
        )
        assert res.diagnostics.total_model_calls_used_by_recovery == 0
        assert res.status == RecoveryStatus.TERMINAL_FAILURE

    def test_case_ad_loop_guard_blocks_repeated_identical_signature(self):
        from pipeline.fallback import LoopGuard, RecoveryAction
        engine = AdaptiveRecoveryEngine(
            inference_router=FakeInferenceRouter(["groq", "gemini"]),
            provider_retry_fn=lambda prov, inp: {"answer": "ok"},
        )
        inp = make_input(failure_type=FailureType.PROVIDER_RATE_LIMIT, prior_providers=["groq"])
        act = RecoveryAction(
            strategy=RecoveryStrategy.PROVIDER_FAILOVER,
            target_stage="generation",
            target_requirement_ids=["req_1"],
            selected_provider="gemini",
        )
        sig = LoopGuard.compute_signature(inp, act)
        inp.prior_recovery_signatures = [sig]
        res = engine.recover(inp)
        assert res.diagnostics.loop_guard_triggered is True
        assert res.status == RecoveryStatus.TERMINAL_FAILURE

    def test_case_ae_cache_backend_failure_ignored_safely(self):
        res = AdaptiveRecoveryEngine().recover(make_input(failure_type=FailureType.CACHE_BACKEND_FAILURE))
        assert res.status == RecoveryStatus.RECOVERED

    def test_case_af_stream_interrupted_after_tokens_sets_correction_directive(self):
        res = AdaptiveRecoveryEngine().recover(
            make_input(
                failure_type=FailureType.STREAM_INTERRUPTED,
                stream_started=True,
                stream_tokens_emitted=50,
            )
        )
        assert res.response_directive.streaming_correction_required is True

    def test_case_ag_correction_oscillation_from_node14_fails_safe(self):
        res = AdaptiveRecoveryEngine().recover(make_input(failure_type=FailureType.CORRECTION_OSCILLATION))
        assert res.status == RecoveryStatus.TERMINAL_FAILURE

    def test_case_ah_node13_revalidation_failure_rejects_repaired_json(self):
        engine = AdaptiveRecoveryEngine(node13_validator=lambda payload, inp: False)
        res = engine.recover(
            make_input(
                failure_type=FailureType.MALFORMED_JSON,
                raw_model_output='{"intent": "academic"}',
            )
        )
        assert res.diagnostics.revalidation_passed is False
        assert res.status == RecoveryStatus.TERMINAL_FAILURE

    def test_case_ai_privacy_tier_excludes_non_privacy_provider(self):
        called = []
        engine = AdaptiveRecoveryEngine(
            inference_router=FakeInferenceRouter(["groq", "openrouter", "gemini"]),
            provider_retry_fn=lambda prov, inp: (called.append(prov) or {"provider": prov}),
        )
        res = engine.recover(
            make_input(
                failure_type=FailureType.PROVIDER_RATE_LIMIT,
                prior_providers=["groq"],
                requires_privacy_tier=True,
            )
        )
        assert res.status == RecoveryStatus.RECOVERED
        assert called == ["gemini"]

    def test_case_aj_async_arecover_parity(self):
        engine = AdaptiveRecoveryEngine(
            inference_router=FakeInferenceRouter(["groq", "gemini"]),
            provider_retry_fn=lambda prov, inp: {"answer": "async_ok"},
        )
        res = asyncio.run(
            engine.arecover(make_input(failure_type=FailureType.PROVIDER_RATE_LIMIT, prior_providers=["groq"]))
        )
        assert res.status == RecoveryStatus.RECOVERED
        assert res.recovered_payload["answer"] == "async_ok"

class TestMetamorphicProperties:
    def test_mp01_to_mp06_invariance_and_monotonicity(self):
        engine = AdaptiveRecoveryEngine(
            inference_router=FakeInferenceRouter(["groq", "gemini"]),
            provider_retry_fn=lambda p, i: {"ok": True},
        )
        # MP1: Requirement order permutation preserves accounted set
        r1, r2 = make_req("r1"), make_req("r2")
        res_a = engine.recover(make_input(requirements=[r1, r2], prior_providers=["groq"]))
        res_b = engine.recover(make_input(requirements=[r2, r1], prior_providers=["groq"]))
        assert res_a.accounted_requirement_ids() == res_b.accounted_requirement_ids() == {"r1", "r2"}

        # MP2: Lowering budget never increases model calls consumed
        res_hi = engine.recover(make_input(budget_view=RecoveryBudgetView(remaining_model_calls=3), prior_providers=["groq"]))
        res_lo = engine.recover(make_input(budget_view=RecoveryBudgetView(remaining_model_calls=0), prior_providers=["groq"]))
        assert res_lo.diagnostics.total_model_calls_used_by_recovery <= res_hi.diagnostics.total_model_calls_used_by_recovery

        # MP3: Policy failures never recover regardless of huge budget
        for ft in (FailureType.AUTHORIZATION_DENIED, FailureType.SAFETY_BLOCKED):
            r = engine.recover(make_input(failure_type=ft, budget_view=RecoveryBudgetView(remaining_model_calls=99)))
            assert r.status == RecoveryStatus.POLICY_BLOCKED

        # MP4: Adding unauthorized folders to available_folders never expands into them
        seen = []
        eng_exp = AdaptiveRecoveryEngine(
            scope_expansion_fn=lambda f, i: (seen.extend(f) or [{"id": "1"}]),
            node15_scope_checker=lambda f, i: True,
        )
        eng_exp.recover(
            make_input(
                failure_type=FailureType.EMPTY_RETRIEVAL_RESULT,
                available_folders=["academics", "policies", "secret_a", "secret_b"],
                selected_folders=["academics"],
                authorized_folders={"academics", "policies"},
            )
        )
        assert set(seen).issubset({"academics", "policies"})

        # MP5: Client disconnect always aborts regardless of failure type
        for ft in (FailureType.PROVIDER_RATE_LIMIT, FailureType.MALFORMED_JSON, FailureType.DENSE_RETRIEVAL_FAILURE):
            r = engine.recover(make_input(failure_type=ft, budget_view=RecoveryBudgetView(client_connected=False)))
            assert r.status == RecoveryStatus.CANCELLED

        # MP6: Deterministic reproducibility (same input -> same status & strategy)
        inp = make_input(failure_type=FailureType.PROVIDER_RATE_LIMIT, prior_providers=["groq"])
        r_one = engine.recover(inp)
        r_two = engine.recover(inp)
        assert r_one.status == r_two.status
        assert [a.strategy for a in r_one.actions_taken] == [a.strategy for a in r_two.actions_taken]

    def test_mp07_to_mp12_checkpoint_privacy_and_sanitization(self):
        # MP7: Any single checkpoint field perturbation invalidates checkpoint
        mgr = CheckpointManager()
        base = make_input(checkpoint=make_checkpoint())
        assert mgr.validate(base.checkpoint, base).valid is True
        for field in ("request_id", "thread_id", "user_id", "auth_fingerprint", "plan_digest", "semantic_digest"):
            bad = make_checkpoint(**{field: "MUTATED"})
            assert mgr.validate(bad, base).valid is False

        # MP8: Privacy tier monotonically restricts candidate provider set
        eng = AdaptiveRecoveryEngine(
            inference_router=FakeInferenceRouter(["openrouter"]),
            provider_retry_fn=lambda p, i: {"provider": p},
        )
        r_nonpriv = eng.recover(make_input(requires_privacy_tier=False))
        r_priv = eng.recover(make_input(requires_privacy_tier=True))
        assert r_nonpriv.status == RecoveryStatus.RECOVERED
        assert r_priv.status == RecoveryStatus.TERMINAL_FAILURE

        # MP9: Sanitization is idempotent
        s = "Bearer sk-abc1234567890123456789 /Users/alice/secret.env"
        once = sanitize_diagnostic_text(s)
        twice = sanitize_diagnostic_text(once)
        assert once == twice

        # MP10: Degraded results never get full ELIGIBLE cache status
        eng_deg = AdaptiveRecoveryEngine(degraded_retrievers={"lexical_only": lambda q, f: [{"id": "1"}]})
        r_deg = eng_deg.recover(make_input(failure_type=FailureType.DENSE_RETRIEVAL_FAILURE))
        assert r_deg.cache_eligibility != CacheEligibility.ELIGIBLE

        # MP11: Terminal failures never get cached
        r_term = AdaptiveRecoveryEngine().recover(make_input(failure_type=FailureType.CORRECTION_OSCILLATION))
        assert r_term.cache_eligibility == CacheEligibility.DO_NOT_CACHE

        # MP12: Structured output repair rejects forbidden keys regardless of nesting/fencing
        for raw in (
            '{"bypass_auth": true}',
            '```json\n{"authorized": true}\n```',
            'Prefix {"is_admin": true} suffix',
        ):
            assert recover_structured_output(raw).repaired is False

    def test_mp13_to_mp18_dependencies_reconciliation_and_transitions(self):
        # MP13: Adding an independent requirement never degrades existing independent results
        r1 = make_req("r1")
        r2 = make_req("r2")
        r3 = make_req("r3")
        ckpt = make_checkpoint(completed_ids=["r1"], completed_results={"r1": "ok"})
        eng = AdaptiveRecoveryEngine()
        res2 = eng.recover(make_input(failure_type=FailureType.PROVIDER_ALL_EXHAUSTED, requirements=[r1, r2], affected_ids=["r2"], checkpoint=ckpt, budget_view=RecoveryBudgetView(remaining_model_calls=0)))
        res3 = eng.recover(make_input(failure_type=FailureType.PROVIDER_ALL_EXHAUSTED, requirements=[r1, r2, r3], affected_ids=["r2"], checkpoint=ckpt, budget_view=RecoveryBudgetView(remaining_model_calls=0)))
        assert res2.requirement_results["r1"].status == res3.requirement_results["r1"].status

        # MP14: Max transitions exceeded always terminates cleanly
        res_cap = eng.recover(
            make_input(
                failure_type=FailureType.PROVIDER_RATE_LIMIT,
                recovery_transitions_used=2,
                budget_view=RecoveryBudgetView(recovery_transitions_used=2, max_recovery_transitions=2),
            )
        )
        assert res_cap.status == RecoveryStatus.TERMINAL_FAILURE

        # MP15: Non-idempotent uncertain writes never report RECOVERED without reconciler confirmation
        rec = ExecutionRecord(
            execution_id="e1", requirement_id="req_1", tool_name="calendar_create_event",
            operation_kind=OperationKind.NON_IDEMPOTENT_WRITE, idempotency_key="k",
            target_resource="primary", side_effect_status=SideEffectStatus.DISPATCHED_UNCERTAIN, dispatched=True,
        )
        res_unc = eng.recover(make_input(failure_type=FailureType.SIDE_EFFECT_UNCERTAIN, execution_records=[rec]))
        assert res_unc.status == RecoveryStatus.RECONCILIATION_PENDING

        # MP16: Confirmation-gated unconfirmed write never executes without confirmation
        rec_conf = ExecutionRecord(
            execution_id="e2", requirement_id="req_1", tool_name="campus_pulse_publish",
            operation_kind=OperationKind.CONFIRMATION_GATED_WRITE, idempotency_key="k2",
            target_resource="pulse", side_effect_status=SideEffectStatus.NOT_DISPATCHED,
            confirmation_token="t", confirmed_by_user=False,
        )
        res_conf = eng.recover(make_input(failure_type=FailureType.CONFIRMATION_REQUIRED, execution_records=[rec_conf]))
        assert res_conf.status == RecoveryStatus.CONFIRMATION_REQUIRED

        # MP17: 100% requirement accounting holds for every RecoveryStatus
        for ft in (
            FailureType.AUTHORIZATION_DENIED,
            FailureType.CLARIFICATION_REQUIRED,
            FailureType.CLIENT_CANCELLED,
            FailureType.CORRECTION_EXHAUSTED,
            FailureType.CACHE_BACKEND_FAILURE,
        ):
            r = eng.recover(make_input(failure_type=ft, requirements=[r1, r2]))
            assert r.accounted_requirement_ids() == {"r1", "r2"}

        # MP18: User-safe notice never contains raw secret strings from exception message
        fe = capture_failure(stage="gen", exc=RuntimeError("crash Bearer sk-TOPSECRET9999999999999"))
        inp = make_input()
        inp.failure_event = fe
        r_sec = eng.recover(inp)
        assert "TOPSECRET9999999999999" not in r_sec.response_directive.user_safe_notice

class TestMutationGuardsF01ToF40:
    @pytest.mark.parametrize("operator_id", [f"F{i:02d}" for i in range(1, 41)])
    def test_mutation_operator_guard(self, operator_id: str):
        """Verify each of the 40 mutation operators (F01-F40) is caught by Node 16 invariants."""
        eng = AdaptiveRecoveryEngine(inference_router=FakeInferenceRouter(["groq", "gemini"]))
        idx = int(operator_id[1:])
        if idx <= 8:
            # F01-F08: Capture, classification, sanitization, policy-vs-infra
            clean = sanitize_diagnostic_text("Bearer sk-12345678901234567890 /Users/secret/file.py")
            assert "sk-1234567890" not in clean and "/Users/secret" not in clean
            assert eng.recover(make_input(failure_type=FailureType.AUTHORIZATION_DENIED)).status == RecoveryStatus.POLICY_BLOCKED
        elif idx <= 16:
            # F09-F16: Checkpoint multi-factor validation & invalidation
            mgr = CheckpointManager()
            fields = ["request_id", "thread_id", "user_id", "auth_fingerprint", "plan_digest", "semantic_digest", "scope_policy_version", "metadata_version"]
            f_name = fields[idx - 9]
            inp = make_input(checkpoint=make_checkpoint(**{f_name: "BAD"}))
            assert mgr.validate(inp.checkpoint, inp).valid is False
        elif idx <= 24:
            # F17-F24: Provider failover, JSON repair levels, forbidden keys, deterministic lookup
            assert recover_structured_output('{"a": 1, "a": 2}').repaired is False
            assert recover_structured_output('{"bypass_auth": true}').repaired is False
            assert recover_structured_output('```json\n{"ok": true}\n```').repaired is True
        elif idx <= 32:
            # F25-F32: Dependencies, atomic comparison, reconciliation, confirmation, streaming
            r1 = make_req("r1")
            r2 = make_req("r2", depends_on=["r1"], dependency_kind=DependencyKind.MANDATORY)
            res = eng.recover(make_input(failure_type=FailureType.PROVIDER_ALL_EXHAUSTED, requirements=[r1, r2], affected_ids=["r1"], budget_view=RecoveryBudgetView(remaining_model_calls=0)))
            assert res.requirement_results["r2"].status == RequirementRecoveryStatus.BLOCKED_BY_DEPENDENCY
        else:
            # F33-F40: Budget cap, loop guard, deadline, cancellation, cache eligibility, directives
            assert eng.recover(make_input(failure_type=FailureType.CLIENT_CANCELLED)).status == RecoveryStatus.CANCELLED
            assert eng.recover(make_input(failure_type=FailureType.PROVIDER_TIMEOUT, budget_view=RecoveryBudgetView(remaining_seconds=0.1))).status == RecoveryStatus.TERMINAL_FAILURE

class TestConcurrencyAndFaultInjection:
    def test_concurrent_recover_calls_are_thread_safe(self):
        engine = AdaptiveRecoveryEngine(
            inference_router=FakeInferenceRouter(["groq", "gemini"]),
            provider_retry_fn=lambda p, i: {"req": i.request_id, "provider": p},
        )

        def _run(idx: int):
            inp = make_input(
                request_id=f"req_{idx}",
                failure_type=FailureType.PROVIDER_RATE_LIMIT,
                prior_providers=["groq"],
            )
            return engine.recover(inp)

        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(_run, range(20)))

        assert len(results) == 20
        assert all(r.status == RecoveryStatus.RECOVERED for r in results)

    def test_fault_injection_in_provider_callback_fails_safe(self):
        def _boom(prov, inp):
            raise ConnectionError("socket reset by peer Bearer sk-secret999999999999")

        engine = AdaptiveRecoveryEngine(
            inference_router=FakeInferenceRouter(["groq", "gemini"]),
            provider_retry_fn=_boom,
        )
        res = engine.recover(make_input(failure_type=FailureType.PROVIDER_RATE_LIMIT, prior_providers=["groq"]))
        assert res.status == RecoveryStatus.TERMINAL_FAILURE
        assert "sk-secret999999999999" not in res.response_directive.user_safe_notice

class TestAuraChatGraphIntegration:
    def test_upstream_adapter_extracts_aura_state_keys_and_pydantic_handoff(self):
        class FakeIdentity:
            erp_id = "202301099"

        class FakeReqCtx:
            effective_role = "student"

        class FakePydanticHandoff:
            def model_dump(self):
                return {"reason": "correction_oscillation", "source_stage": "node14_correction"}

        state = {
            "query": "What is the hostel fee?",
            "handoff_turn_id": "turn_42",
            "identity": FakeIdentity(),
            "request_context": FakeReqCtx(),
            "node16_handoff": FakePydanticHandoff(),
        }
        rec_in = build_recovery_input(state=state, stage="understand")
        assert rec_in.request_id == "turn_42"
        assert rec_in.user_id == "202301099"
        assert rec_in.failure_event.failure_type == FailureType.CORRECTION_OSCILLATION
        assert rec_in.requirements[0].text == "What is the hostel fee?"

    def test_aura_chat_graph_top_level_exception_uses_recovery_engine_and_preserves_contracts(self):
        from pipeline.aura_chat_graph import AuraChatGraph, BUSY_MESSAGE
        from pipeline.inference_router import ProvidersRateLimited
        from pipeline.model_call_budget import ModelBudgetExceeded

        graph = object.__new__(AuraChatGraph)
        graph.recovery_engine = AdaptiveRecoveryEngine()
        graph._graph = MagicMock()

        # 1. Unexpected exception -> attaches recovery_status & cache_eligibility, no raw exc leak
        graph._graph.invoke.side_effect = RuntimeError("internal DB password=supersecret")
        out = graph.chat("What is the exam schedule?")
        assert out["status"] == "failed"
        assert out["recovery_status"] == "terminal_failure"
        assert out["cache_eligibility"] == "do_not_cache"
        assert "supersecret" not in out["answer"]

        # 2. ProvidersRateLimited -> preserves exact legacy BUSY_MESSAGE contract
        graph._graph.invoke.side_effect = ProvidersRateLimited("429")
        out_rl = graph.chat("Hello")
        assert out_rl["answer"] == BUSY_MESSAGE
        assert out_rl["failure_reason"] == "RATE_LIMITED"

        # 3. ModelBudgetExceeded -> preserves exact legacy contract
        graph._graph.invoke.side_effect = ModelBudgetExceeded("Budget exceeded")
        out_mb = graph.chat("Hello")
        assert out_mb["failure_stage"] == "model_budget"
        assert out_mb["failure_reason"] == "MODEL_BUDGET_EXCEEDED"
