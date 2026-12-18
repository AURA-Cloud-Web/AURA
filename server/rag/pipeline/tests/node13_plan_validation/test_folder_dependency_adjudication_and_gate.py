"""Tests for Stages 13.6 (Folder Scope), 13.7 (Dependencies & Capabilities), 13.9 (Adjudication), and 13.10 + ExecutionGate."""
from __future__ import annotations

from pipeline.folder_selection.schemas import (
    CompletenessStatus,
    DeferredFolderPlan,
    EnumerationPolicy,
    ExpansionPolicy,
    ExplicitSourceRestriction,
    FolderScopeStrategy,
    PlanningCoverageStatus,
    RegistryHealthStatus,
    RestrictionEnforceability,
    SoftBoostConfig,
)
from pipeline.plan_validation import (
    ExecutionGate,
    ExecutionGateError,
    ExecutorCapabilities,
    IssueCode,
    PlanValidationConfig,
    PlanValidationEngine,
    ValidationStatus,
)
from pipeline.understanding.semantic_schemas import InformationRequirement

from .conftest import (
    make_auth_scope,
    make_authorized_view,
    make_folder_selection,
    make_req_plan,
    make_understanding,
    make_validation_input,
)


class TestFolderScopeValidation:
    def test_invalid_folder_path_traversal_detected(self, engine: PlanValidationEngine):
        rp = make_req_plan(primary_folders=("../secrets",))
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.INVALID_FOLDER_PATH.value in res.reason_codes

    def test_stale_registry_version_detected(self, engine: PlanValidationEngine):
        fs = make_folder_selection(registry_version="v1-old-999")
        vi = make_validation_input(folder_selection=fs, current_registry_version="v1-new-002")
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.STALE_REGISTRY_VERSION.value in res.reason_codes

    def test_unjustified_hard_folder_restriction_detected(self, engine: PlanValidationEngine):
        rp = make_req_plan(
            primary_folders=("admissions",),
            boost_config=SoftBoostConfig(hard_restrict_to_folders=True, global_retention_ratio=0.0),
            source_restrictions=(),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.UNJUSTIFIED_HARD_FOLDER_RESTRICTION.value in res.reason_codes

    def test_explicit_source_restriction_respected_allows_hard_restrict(self, engine: PlanValidationEngine):
        restr = ExplicitSourceRestriction(
            restriction_id="r-1",
            mode="include_only",
            raw_phrase="only from admissions",
            target_folder_hints=("admissions",),
            resolved_folder_ids=("admissions",),
            enforceability=RestrictionEnforceability.ENFORCEABLE,
        )
        rp = make_req_plan(
            primary_folders=("admissions",),
            secondary_folders=(),
            boost_config=SoftBoostConfig(hard_restrict_to_folders=True, global_retention_ratio=0.0),
            expansion_policy=ExpansionPolicy(allow_broad_authorized_final_round=False),
            source_restrictions=(restr,),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.VALID

    def test_explicit_restriction_violated_detected(self, engine: PlanValidationEngine):
        restr = ExplicitSourceRestriction(
            restriction_id="r-1",
            mode="exclude",
            raw_phrase="exclude policies",
            target_folder_hints=("policies",),
            resolved_folder_ids=("policies",),
            enforceability=RestrictionEnforceability.ENFORCEABLE,
        )
        rp = make_req_plan(
            primary_folders=("admissions", "policies"),
            source_restrictions=(restr,),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.EXPLICIT_RESTRICTION_VIOLATED.value in res.reason_codes

    def test_broad_fallback_disallowed_by_include_only_restriction(self, engine: PlanValidationEngine):
        restr = ExplicitSourceRestriction(
            restriction_id="r-1",
            mode="include_only",
            raw_phrase="only from admissions",
            resolved_folder_ids=("admissions",),
            enforceability=RestrictionEnforceability.ENFORCEABLE,
        )
        rp = make_req_plan(
            primary_folders=("admissions",),
            secondary_folders=(),
            expansion_policy=ExpansionPolicy(allow_broad_authorized_final_round=True),
            source_restrictions=(restr,),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.BROAD_FALLBACK_DISALLOWED_BY_RESTRICTION.value in res.reason_codes

    def test_complete_list_scope_incomplete_detected(self, engine: PlanValidationEngine):
        q = "List all B.Tech programmes offered at DAU"
        rp = make_req_plan(
            original_query=q,
            resolved_query=q,
            strategy=FolderScopeStrategy.FOCUSED_SOFT_BOOST,
            primary_folders=("academics/programmes",),
            enumeration_policy=EnumerationPolicy(completeness_required=False),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(original_query=q, folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.COMPLETE_LIST_SCOPE_INCOMPLETE.value in res.reason_codes


class TestDependencyAndCapabilityValidation:
    def test_self_dependency_detected(self, engine: PlanValidationEngine):
        rp = make_req_plan(
            requirement_id="req-1",
            coverage_status=PlanningCoverageStatus.DEFERRED,
            deferred_plan=DeferredFolderPlan(
                requirement_id="req-1",
                depends_on_requirement_ids=("req-1",),
                expected_binding_fields=("instructor",),
            ),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.SELF_DEPENDENCY.value in res.reason_codes

    def test_dependency_cycle_detected(self, engine: PlanValidationEngine):
        rp1 = make_req_plan(
            requirement_id="req-1",
            coverage_status=PlanningCoverageStatus.DEFERRED,
            deferred_plan=DeferredFolderPlan(
                requirement_id="req-1",
                depends_on_requirement_ids=("req-2",),
                expected_binding_fields=("a",),
            ),
        )
        rp2 = make_req_plan(
            requirement_id="req-2",
            coverage_status=PlanningCoverageStatus.DEFERRED,
            deferred_plan=DeferredFolderPlan(
                requirement_id="req-2",
                depends_on_requirement_ids=("req-1",),
                expected_binding_fields=("b",),
            ),
        )
        fs = make_folder_selection(requirement_plans=(rp1, rp2))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.DEPENDENCY_CYCLE.value in res.reason_codes

    def test_unknown_dependency_ref_detected(self, engine: PlanValidationEngine):
        rp1 = make_req_plan(
            requirement_id="req-1",
            coverage_status=PlanningCoverageStatus.DEFERRED,
            deferred_plan=DeferredFolderPlan(
                requirement_id="req-1",
                depends_on_requirement_ids=("req-ghost",),
                expected_binding_fields=("instructor",),
            ),
        )
        fs = make_folder_selection(requirement_plans=(rp1,))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.UNKNOWN_DEPENDENCY_REF.value in res.reason_codes

    def test_blocked_producer_propagates_to_dependent(self, engine: PlanValidationEngine):
        rp1 = make_req_plan(
            requirement_id="req-1",
            coverage_status=PlanningCoverageStatus.BLOCKED,
            dispatchable_to_rag=False,
            non_dispatch_reason="blocked",
        )
        rp2 = make_req_plan(
            requirement_id="req-2",
            coverage_status=PlanningCoverageStatus.DEFERRED,
            dispatchable_to_rag=True,
            deferred_plan=DeferredFolderPlan(
                requirement_id="req-2",
                depends_on_requirement_ids=("req-1",),
                expected_binding_fields=("x",),
            ),
        )
        fs = make_folder_selection(requirement_plans=(rp1, rp2))
        vi = make_validation_input(folder_selection=fs)
        res = engine.validate(vi)
        assert IssueCode.BLOCKED_DEPENDENCY_EXECUTABLE.value in res.reason_codes

    def test_capability_subquery_budget_exceeded(self, engine: PlanValidationEngine):
        rps = tuple(
            make_req_plan(requirement_id=f"req-{i}", parent_question_id=f"q-{i}")
            for i in range(1, 5)
        )
        fs = make_folder_selection(requirement_plans=rps)
        caps = ExecutorCapabilities(max_subqueries=2, max_total_operations=2)
        vi = make_validation_input(folder_selection=fs, executor_capabilities=caps)
        res = engine.validate(vi)
        assert IssueCode.CAPABILITY_BUDGET_EXCEEDED.value in res.reason_codes

    def test_unsupported_enumeration_type_requires_fallback(self, engine: PlanValidationEngine):
        q = "List all secret patents"
        rp = make_req_plan(
            original_query=q,
            resolved_query=q,
            strategy=FolderScopeStrategy.EXHAUSTIVE_RELEVANT,
            primary_folders=("research",),
            enumeration_policy=EnumerationPolicy(
                completeness_required=True,
                target_entity_type="unsupported_widget_type",
                authorized_folders_to_cover=("research",),
                status=CompletenessStatus.COMPLETE_ENUMERABLE,
            ),
        )
        fs = make_folder_selection(requirement_plans=(rp,))
        vi = make_validation_input(original_query=q, folder_selection=fs)
        res = engine.validate(vi)
        assert res.status == ValidationStatus.FALLBACK_REQUIRED
        assert IssueCode.UNSUPPORTED_ENUMERATION_CAPABILITY.value in res.reason_codes


class TestSemanticAdjudication:
    def test_default_zero_llm_never_calls_provider(self):
        called = {"count": 0}

        def provider(prompt: str):
            called["count"] += 1
            return {"relation": "ENTAILS", "confidence": 0.99}

        eng = PlanValidationEngine(
            config=PlanValidationConfig(allow_semantic_adjudication=False),
            adjudicator_fn=provider,
        )
        vi = make_validation_input(
            original_query="What are the B.Tech ICT tuition fees?",
            folder_selection=make_folder_selection(
                requirement_plans=(
                    make_req_plan(
                        original_query="What are the B.Tech ICT tuition fees?",
                        resolved_query="DAU undergraduate ICT annual fee schedule",
                    ),
                )
            ),
        )
        res = eng.validate(vi)
        assert called["count"] == 0
        assert res.diagnostics.llm_calls == 0

    def test_adjudicator_detects_contradiction_when_enabled(self):
        def provider(prompt: str):
            return {
                "relation": "CONTRADICTS",
                "confidence": 0.92,
                "reason": "Rewritten plan asks for postgraduate instead of undergraduate fees.",
            }

        eng = PlanValidationEngine(
            config=PlanValidationConfig(allow_semantic_adjudication=True),
            adjudicator_fn=provider,
        )
        # Low lexical overlap triggers adjudication
        vi = make_validation_input(
            original_query="How much do undergrads pay per term?",
            folder_selection=make_folder_selection(
                requirement_plans=(
                    make_req_plan(
                        original_query="How much do undergrads pay per term?",
                        resolved_query="Doctoral fellowship stipend disbursement policy",
                        primary_folders=("admissions",),
                    ),
                )
            ),
        )
        res = eng.validate(vi)
        assert res.diagnostics.semantic_adjudication_invoked is True
        assert res.diagnostics.llm_calls == 1
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert IssueCode.SEMANTIC_CONTRADICTION.value in res.reason_codes

    def test_adjudicator_timeout_and_budget_exhausted_degrade_safely(self):
        def timeout_provider(prompt: str):
            raise TimeoutError("provider timed out")

        eng = PlanValidationEngine(
            config=PlanValidationConfig(allow_semantic_adjudication=True),
            adjudicator_fn=timeout_provider,
        )
        vi = make_validation_input(
            original_query="How much do undergrads pay per term?",
            folder_selection=make_folder_selection(
                requirement_plans=(
                    make_req_plan(
                        original_query="How much do undergrads pay per term?",
                        resolved_query="Undergraduate tuition cost structure at DAU",
                        primary_folders=("admissions",),
                    ),
                )
            ),
        )
        res = eng.validate(vi)
        assert IssueCode.SEMANTIC_ADJUDICATION_TIMEOUT.value in res.reason_codes

        # Budget exhausted
        vi_no_budget = make_validation_input(
            original_query="How much do undergrads pay per term?",
            folder_selection=make_folder_selection(
                requirement_plans=(
                    make_req_plan(
                        original_query="How much do undergrads pay per term?",
                        resolved_query="Undergraduate tuition cost structure at DAU",
                        primary_folders=("admissions",),
                    ),
                )
            ),
            remaining_llm_budget=0,
        )
        res2 = eng.validate(vi_no_budget)
        assert IssueCode.SEMANTIC_ADJUDICATION_BUDGET_EXHAUSTED.value in res2.reason_codes

    def test_adjudicator_never_overrides_security_block(self):
        called = {"count": 0}

        def provider(prompt: str):
            called["count"] += 1
            return {"relation": "ENTAILS", "confidence": 1.0}

        eng = PlanValidationEngine(
            config=PlanValidationConfig(allow_semantic_adjudication=True),
            adjudicator_fn=provider,
        )
        vi = make_validation_input(authorization_scope=None)
        res = eng.validate(vi)
        assert res.status == ValidationStatus.SECURITY_BLOCKED
        assert called["count"] == 0


class TestDecisionEngineAndExecutionGate:
    def test_partial_continuation_approved_for_independent_valid_requirement(self, engine: PlanValidationEngine):
        rp_good = make_req_plan(
            requirement_id="req-good",
            parent_question_id="q-1",
            original_query="What are the B.Tech ICT tuition fees for 2025-26?",
            resolved_query="What are the B.Tech ICT tuition fees for 2025-26?",
            primary_folders=("admissions",),
        )
        rp_bad = make_req_plan(
            requirement_id="req-bad",
            parent_question_id="q-2",
            original_query="What are the hostel rules?",
            resolved_query="What are the hostel rules?",
            primary_folders=("student_services/hostel",),
            boost_config=SoftBoostConfig(hard_restrict_to_folders=True, global_retention_ratio=0.0),
        )
        fs = make_folder_selection(requirement_plans=(rp_good, rp_bad))
        vi = make_validation_input(
            original_query="What are the B.Tech ICT tuition fees for 2025-26 and what are the hostel rules?",
            folder_selection=fs,
        )
        res = engine.validate(vi)
        assert res.status == ValidationStatus.REPAIR_REQUIRED
        assert res.is_executable is True
        assert "req-good" in res.approved_execution_requirement_ids
        assert "req-bad" in res.blocked_requirement_ids

    def test_execution_gate_allows_clean_validated_plan(self, engine: PlanValidationEngine):
        auth = make_auth_scope()
        fs = make_folder_selection()
        vi = make_validation_input(folder_selection=fs, authorization_scope=auth)
        res = engine.validate(vi)
        gate = ExecutionGate.verify(
            plan=fs,
            validation_result=res,
            request_id=fs.request_id,
            authorization_scope=auth,
            current_registry_version="v1-test-001",
        )
        assert gate.allowed is True
        assert gate.approved_requirement_ids == ("req-1",)

    def test_execution_gate_rejects_post_validation_mutation(self, engine: PlanValidationEngine):
        auth = make_auth_scope()
        fs = make_folder_selection()
        vi = make_validation_input(folder_selection=fs, authorization_scope=auth)
        res = engine.validate(vi)

        # Mutate the plan after validation
        mutated_rp = fs.requirement_plans[0].model_copy(
            update={"primary_folders": ("admissions", "research")}
        )
        mutated_fs = fs.model_copy(update={"requirement_plans": (mutated_rp,)})

        gate = ExecutionGate.verify(
            plan=mutated_fs,
            validation_result=res,
            request_id=fs.request_id,
            authorization_scope=auth,
            current_registry_version="v1-test-001",
        )
        assert gate.allowed is False
        assert gate.rejection_code == IssueCode.PLAN_DIGEST_MISMATCH

    def test_execution_gate_rejects_auth_fingerprint_and_registry_drift(self, engine: PlanValidationEngine):
        auth = make_auth_scope(effective_role="student")
        fs = make_folder_selection()
        vi = make_validation_input(folder_selection=fs, authorization_scope=auth)
        res = engine.validate(vi)

        # Auth drift
        other_auth = make_auth_scope(effective_role="guest", allowed_roles=("public",), authenticated=False, user_id=None)
        gate_auth = ExecutionGate.verify(
            plan=fs,
            validation_result=res,
            request_id=fs.request_id,
            authorization_scope=other_auth,
            current_registry_version="v1-test-001",
        )
        assert gate_auth.allowed is False
        assert gate_auth.rejection_code == IssueCode.AUTHORIZATION_FINGERPRINT_MISMATCH

        # Registry drift
        gate_reg = ExecutionGate.verify(
            plan=fs,
            validation_result=res,
            request_id=fs.request_id,
            authorization_scope=auth,
            current_registry_version="v2-newer-registry",
        )
        assert gate_reg.allowed is False
        assert gate_reg.rejection_code == IssueCode.STALE_VALIDATION_RESULT

        # raise_on_reject=True raises ExecutionGateError
        try:
            ExecutionGate.verify(
                plan=fs,
                validation_result=res,
                request_id=fs.request_id,
                authorization_scope=other_auth,
                raise_on_reject=True,
            )
            assert False, "Expected ExecutionGateError"
        except ExecutionGateError as exc:
            assert exc.code == IssueCode.AUTHORIZATION_FINGERPRINT_MISMATCH
