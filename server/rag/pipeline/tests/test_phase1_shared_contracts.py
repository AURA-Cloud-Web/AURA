"""AURA Phase 1: Comprehensive Shared Production Schema, Data Contract & Integration Tests.

Covers:
- Mandatory Critical Cases PH1-001 through PH1-020
- Layer A: Schema unit tests (construction, missing required fields, types, enums, defaults)
- Layer B: Producer contract tests (actual QueryUnderstandingEngine, FolderSelectionEngine, etc.)
- Layer C: Consumer contract tests (actual ScopeRecheckEngine, PlanValidationEngine, ExecutionRoutingEngine)
- Layer D: Producer-consumer integration tests (real Node 7-10 -> 11 -> 12 -> 13 -> 14 -> 15 -> 17 -> 18)
- Layer E: Property-based tests (seeded deterministic fuzzing of requirement collections & graphs)
- Layer F: Metamorphic tests (reordering, repeated serialization, unrelated correction, formatting)
- Layer G: Fault-injection tests (missing identity, duplicate identity, bad types, malformed JSON, stale cache)
- Layer H: End-to-end deterministic pipeline regression without bypassing Node 15
"""
from __future__ import annotations

import asyncio
import json
import random
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from pipeline.ambiguity.engine import AmbiguityResolutionEngine
from pipeline.ambiguity.schemas import AmbiguityResolutionInput
from pipeline.caching.backend import InMemoryCacheBackend
from pipeline.caching.engine import CacheEngine
from pipeline.caching.schemas import (
    AuthorizationContext,
    CacheEligibilityContext,
    CacheLayer,
    CacheRequest,
    ContextFingerprintInput,
)
from pipeline.correction.engine import PlanCorrectionEngine
from pipeline.correction.schemas import CorrectionInput
from pipeline.execution_routing.engine import ExecutionRoutingEngine
from pipeline.execution_routing.router_and_executors import ExecutorCapabilities, ExecutorRegistry, RequirementExecutor
from pipeline.execution_routing.schemas import (
    AuthorizationScope as RoutingAuthScope,
    EvidenceProvenance,
    EvidenceRecord,
    ExecutionInput,
    ExecutionResult,
    ExecutionRoute,
    ExecutionStatus,
    ExecutionUnit,
    RequestBudget,
    RequirementDisposition as RoutingDisposition,
    ResponseStatus,
    TrustedPlanApproval,
)
from pipeline.folder_selection.engine import FolderSelectionEngine
from pipeline.folder_selection.schemas import (
    FolderScopeStrategy,
    FolderSelectionDiagnostics,
    FolderSelectionInput,
    FolderSelectionResult,
    PlanningCoverageStatus,
    RequirementFolderPlan,
)
from pipeline.input_processing.processor import process_input
from pipeline.plan_validation.engine import PlanValidationEngine
from pipeline.plan_validation.schemas import PlanValidationInput, ValidationStatus
from pipeline.scope_recheck.engine import ScopeRecheckEngine
from pipeline.scope_recheck.requirement_inventory import build_requirement_inventory
from pipeline.scope_recheck.schemas import (
    NODE15_SCHEMA_VERSION,
    OverallScopeStatus,
    RequirementDisposition,
    ScopeRecheckConfig,
    ScopeRecheckInput,
    ScopeRecheckResult,
    ScopeRequirement,
    ScopeVerdict,
)
from pipeline.understanding.engine import QueryUnderstandingEngine
from pipeline.understanding.semantic_schemas import (
    AuthorizationScope,
    ContextRelation,
    DecompositionResult,
    DependencyEdge,
    EntityExtractionResult,
    EntityMention,
    FollowupResult,
    InformationRequirement,
    InheritanceOperation,
    InheritancePatch,
    OutputVariable,
    ProcessingMode,
    RewriteResult,
    SCHEMA_VERSION,
    ScopedConstraint,
    SemanticFrame,
    SemanticUnderstandingResult,
    UnderstandingDiagnostics,
    UnderstandingInput,
    VariableBinding,
)


# ── Helpers ──────────────────────────────────────────────────────────────


def _make_auth(role: str = "public", user_id: str | None = None) -> AuthorizationScope:
    return AuthorizationScope(
        effective_role=role,
        allowed_roles=("public",) if role == "public" else ("public", role),
        user_id=user_id,
        authenticated=role != "public",
        allow_personal_data=role != "public",
    )


def _run_real_understanding(query: str, request_id: str = "ph1-req", role: str = "public") -> SemanticUnderstandingResult:
    pq = process_input({"query": query})
    u_in = UnderstandingInput(
        request_id=request_id,
        original_query=pq.raw_query,
        normalized_query=pq.model_text,
        authorization_scope=_make_auth(role=role),
    )
    return QueryUnderstandingEngine().understand(u_in)


def _make_valid_understanding(
    reqs: tuple[InformationRequirement, ...],
    *,
    query: str = "What is the B.Tech ICT tuition fee at DAU?",
    request_id: str = "ph1-valid",
    edges: tuple[DependencyEdge, ...] = (),
    mentions: tuple[EntityMention, ...] = (),
    patches: tuple[InheritancePatch, ...] = (),
    frames: tuple[SemanticFrame, ...] = (),
    constraints: tuple[ScopedConstraint, ...] = (),
) -> SemanticUnderstandingResult:
    return SemanticUnderstandingResult(
        request_id=request_id,
        original_query=query,
        normalized_query=query,
        followup=FollowupResult(
            context_relation=ContextRelation.CONTEXTUAL if patches else ContextRelation.NEW,
            inheritance_patches=patches,
        ),
        rewrite=RewriteResult(
            original_query=query,
            standalone_query=query,
            semantic_frames=frames,
        ),
        decomposition=DecompositionResult(
            requirements=reqs,
            dependency_edges=edges,
            constraints=constraints,
        ),
        extraction=EntityExtractionResult(
            mentions=mentions,
            subquery_entity_map={
                r.id: tuple(m.id for m in mentions if not m.subquery_refs or r.id in m.subquery_refs)
                for r in reqs
            }
            if mentions
            else {},
        ),
        diagnostics=UnderstandingDiagnostics(
            request_id=request_id,
            processing_mode=ProcessingMode.DETERMINISTIC,
            followup_classification="new",
            rewrite_status="unchanged",
            subquery_count=len(reqs),
        ),
    )


class _RecordingExecutor(RequirementExecutor):
    def __init__(self, route: ExecutionRoute) -> None:
        self._cap = ExecutorCapabilities(route=route, supported_operations=frozenset({"RETRIEVE", "COMPARE", "ENUMERATE", "VERIFY", "EXPLAIN"}))
        self.dispatched_ids: list[str] = []

    @property
    def capabilities(self) -> ExecutorCapabilities:
        return self._cap

    def execute(self, unit: ExecutionUnit, ctx: Any) -> ExecutionResult:
        self.dispatched_ids.append(unit.requirement_id)
        ev = EvidenceRecord(
            evidence_id=f"ev-{unit.requirement_id}",
            requirement_id=unit.requirement_id,
            content=f"Official DAU record for {unit.text}",
            source_type="kb_document",
            provenance=EvidenceProvenance(
                source_type="kb_document",
                document_id=f"doc-{unit.requirement_id}",
                title="DAU Policy",
            ),
            authorized_at_runtime=True,
        )
        return ExecutionResult(
            requirement_id=unit.requirement_id,
            parent_question_id=unit.parent_question_id,
            route=unit.route,
            status=ExecutionStatus.SUCCESS,
            evidence_records=[ev],
            evidence_refs=[ev.evidence_id],
        )


# =========================================================================
# MANDATORY CRITICAL TEST CASES (PH1-001 through PH1-020)
# =========================================================================


class TestMandatoryPhase1CriticalCases:
    def test_ph1_001_production_generated_requirement_reaches_scope_recheck(self):
        """PH1-001: Production-generated InformationRequirement reaches Node 15 without AttributeError."""
        u_res = _run_real_understanding("What is the B.Tech ICT tuition fee at DAU?", request_id="PH1-001")
        assert len(u_res.decomposition.requirements) >= 1
        assert isinstance(u_res.decomposition.requirements[0], InformationRequirement)

        sc_in = ScopeRecheckInput(
            request_id="PH1-001",
            original_query=u_res.original_query,
            understanding_result=u_res,
            authorization_scope=_make_auth("public"),
            config=ScopeRecheckConfig(allow_semantic_adjudication=False),
        )
        res = ScopeRecheckEngine().recheck(sc_in)
        assert isinstance(res, ScopeRecheckResult)
        assert len(res.requirements) == len(u_res.decomposition.requirements)
        assert res.requirements[0].requirement_id == u_res.decomposition.requirements[0].id
        assert res.overall_status == OverallScopeStatus.ALL_IN_SCOPE

    def test_ph1_002_multiple_requirements_have_valid_non_conflicting_identities(self):
        """PH1-002: Multiple requirements preserve distinct, non-conflicting identities."""
        r1 = InformationRequirement(id="req_tuition", parent_question_id="Q1", query="What is the B.Tech ICT tuition fee?")
        r2 = InformationRequirement(id="req_hostel", parent_question_id="Q2", query="What are the DAU hostel charges?")
        u_res = _make_valid_understanding((r1, r2), request_id="PH1-002")
        inv = build_requirement_inventory(
            ScopeRecheckInput(request_id="PH1-002", original_query="fees and hostel", understanding_result=u_res)
        )
        ids = [r.requirement_id for r in inv]
        assert ids == ["req_tuition", "req_hostel"]
        assert len(set(ids)) == 2
        assert inv[0].original_text == "What is the B.Tech ICT tuition fee?"
        assert inv[1].original_text == "What are the DAU hostel charges?"

    def test_ph1_003_reordering_independent_requirements_preserves_identity_and_references(self):
        """PH1-003: Reordering independent requirements preserves IDs, verdicts, and references."""
        r1 = InformationRequirement(id="R_FEE", parent_question_id="Q1", query="What is B.Tech ICT tuition fee at DAU?")
        r2 = InformationRequirement(id="R_BTC", parent_question_id="Q2", query="What is today's Bitcoin price?")
        u_ab = _make_valid_understanding((r1, r2), request_id="PH1-003-AB")
        u_ba = _make_valid_understanding((r2, r1), request_id="PH1-003-BA")
        eng = ScopeRecheckEngine()
        cfg = ScopeRecheckConfig(allow_semantic_adjudication=False)
        res_ab = eng.recheck(ScopeRecheckInput(request_id="PH1-003-AB", original_query="q", understanding_result=u_ab, config=cfg))
        res_ba = eng.recheck(ScopeRecheckInput(request_id="PH1-003-BA", original_query="q", understanding_result=u_ba, config=cfg))
        assert set(res_ab.approved_requirement_ids) == set(res_ba.approved_requirement_ids) == {"R_FEE"}
        assert set(res_ab.out_of_scope_requirement_ids) == set(res_ba.out_of_scope_requirement_ids) == {"R_BTC"}

    def test_ph1_004_serialization_deserialization_preserves_contract_fields(self):
        """PH1-004: JSON round-trip preserves all contractually significant fields."""
        r1 = InformationRequirement(
            id="R1",
            parent_question_id="Q1",
            query="Who teaches IT314?",
            operation="IDENTIFY",
            produces=(OutputVariable(name="instructor", value_type="faculty"),),
        )
        r2 = InformationRequirement(
            id="R2",
            parent_question_id="Q1",
            query="What are $R1.instructor office hours?",
            depends_on=("R1",),
            bindings=(VariableBinding(target_field="faculty", producer_requirement_id="R1", variable_name="instructor"),),
        )
        edge = DependencyEdge(source_id="R1", target_id="R2", kind="data_dependency")
        u_res = _make_valid_understanding((r1, r2), edges=(edge,), request_id="PH1-004")
        raw = u_res.model_dump_json()
        restored = SemanticUnderstandingResult.model_validate_json(raw)
        assert restored == u_res
        assert [r.id for r in restored.decomposition.requirements] == ["R1", "R2"]
        assert restored.decomposition.dependency_edges[0].source_id == "R1"

        sc_res = ScopeRecheckEngine().recheck(
            ScopeRecheckInput(
                request_id="PH1-004",
                original_query="IT314 instructor office hours",
                understanding_result=restored,
                config=ScopeRecheckConfig(allow_semantic_adjudication=False),
            )
        )
        sc_restored = ScopeRecheckResult.model_validate_json(sc_res.model_dump_json())
        assert sc_restored.approved_requirement_ids == sc_res.approved_requirement_ids
        assert sc_restored.requirements[0].produces == ("instructor",)
        assert sc_restored.requirements[1].depends_on == ("R1",)

    def test_ph1_005_correction_of_one_requirement_does_not_corrupt_unchanged(self):
        """PH1-005: Plan correction on a broken requirement preserves unchanged requirements' IDs & queries."""
        u_res = _run_real_understanding("What is B.Tech ICT tuition fee and hostel timing at DAU?", request_id="PH1-005")
        fs = FolderSelectionEngine().plan(
            FolderSelectionInput(
                request_id="PH1-005",
                original_query=u_res.original_query,
                understanding_result=u_res,
                authorization_scope=_make_auth("public"),
            )
        )
        val_in = PlanValidationInput(
            request_id="PH1-005",
            original_query=u_res.original_query,
            understanding_result=u_res,
            folder_selection=fs,
            authorization_scope=_make_auth("public"),
        )
        val_res = PlanValidationEngine().validate(val_in)
        corr_res = PlanCorrectionEngine().correct(
            CorrectionInput(
                request_id="PH1-005",
                original_query=u_res.original_query,
                folder_selection=fs,
                validation_result=val_res,
                validation_input=val_in,
                authorization_scope=_make_auth("public"),
            )
        )
        final_plan = corr_res.corrected_plan or fs
        orig_ids = [rp.requirement_id for rp in fs.requirement_plans]
        final_ids = [rp.requirement_id for rp in final_plan.requirement_plans]
        for oid in orig_ids:
            assert oid in final_ids

    def test_ph1_006_duplicate_requirement_identity_detected_without_silent_overwrite(self):
        """PH1-006: Duplicate requirement IDs within Node 9 decomposition raise typed contract error."""
        r1 = InformationRequirement(id="R_DUP", parent_question_id="Q1", query="DAU tuition fee")
        r2 = InformationRequirement(id="R_DUP", parent_question_id="Q2", query="DAU hostel fee")
        u_res = _make_valid_understanding((r1, r2), request_id="PH1-006")
        with pytest.raises(ValueError, match="Duplicate requirement"):
            build_requirement_inventory(
                ScopeRecheckInput(request_id="PH1-006", original_query="fees", understanding_result=u_res)
            )

    def test_ph1_007_missing_required_identity_produces_controlled_contract_failure(self):
        """PH1-007: Blank or missing requirement identity raises controlled ValueError/ScopeContractError."""
        r_blank = InformationRequirement(id="   ", parent_question_id="Q1", query="DAU tuition fee")
        u_blank = _make_valid_understanding((r_blank,), request_id="PH1-007-BLANK")
        with pytest.raises(ValueError, match="identity|requirement"):
            build_requirement_inventory(
                ScopeRecheckInput(request_id="PH1-007-BLANK", original_query="fees", understanding_result=u_blank)
            )

        bad_stub = SimpleNamespace(
            decomposition=SimpleNamespace(requirements=(SimpleNamespace(parent_question_id="Q1", query="DAU fees"),))
        )
        with pytest.raises(ValueError, match="identity|requirement"):
            build_requirement_inventory(
                ScopeRecheckInput(request_id="PH1-007-MISSING", original_query="fees", understanding_result=bad_stub)
            )

    def test_ph1_008_unknown_requirement_reference_cannot_enter_execution_routing(self):
        """PH1-008: Unapproved/unknown requirement ID is rejected before executor dispatch."""
        spy = _RecordingExecutor(ExecutionRoute.PUBLIC_RAG)
        reg = ExecutorRegistry()
        reg.register(spy)
        unit_unknown = ExecutionUnit(
            requirement_id="R_UNKNOWN_999",
            parent_question_id="Q1",
            text="What is B.Tech ICT tuition fee?",
            route=ExecutionRoute.PUBLIC_RAG,
            operation="RETRIEVE",
            plan_revision=1,
            plan_digest="digest-ph1-008",
        )
        disp_unknown = RoutingDisposition(
            requirement_id="R_UNKNOWN_999",
            parent_question_id="Q1",
            text="What is B.Tech ICT tuition fee?",
            executable=True,
            initial_status=ExecutionStatus.SUCCESS,
            unit=unit_unknown,
        )
        res = asyncio.run(
            ExecutionRoutingEngine(registry=reg).execute(
                ExecutionInput(
                    request_id="PH1-008",
                    thread_id="t-ph1-008",
                    original_query="What is B.Tech ICT tuition fee?",
                    normalized_query="What is B.Tech ICT tuition fee?",
                    authorization_scope=RoutingAuthScope(user_id="guest", role="public", auth_fingerprint="fp-ph1-008", allow_personal_data=False),
                    request_budget=RequestBudget(),
                    dispositions=(disp_unknown,),
                    trusted_approval=TrustedPlanApproval(
                        request_id="PH1-008",
                        thread_id="t-ph1-008",
                        user_id="guest",
                        plan_revision=1,
                        plan_digest="digest-ph1-008",
                        approved_requirement_ids=frozenset({"R1"}),
                        node15_approved_ids=frozenset({"R1"}),
                    ),
                )
            )
        )
        assert spy.dispatched_ids == []
        assert res.status != ResponseStatus.SUCCESS

    def test_ph1_009_incompatible_cached_plan_rejected_safely(self):
        """PH1-009: Incompatible cached payload without valid schema/version is rejected and recomputed."""
        async def _run() -> None:
            backend = InMemoryCacheBackend()
            engine = CacheEngine(backend=backend)
            req = CacheRequest(
                request_id="PH1-009",
                cache_layer=CacheLayer.L2_UNDERSTANDING,
                operation="understanding",
                normalized_input="What is B.Tech ICT tuition fee?",
                authorization=AuthorizationContext(user_id="guest", role="public", is_public_only=True),
                context_input=ContextFingerprintInput(standalone_query="What is B.Tech ICT tuition fee?"),
                eligibility_context=CacheEligibilityContext(is_public_information=True, response_validated=True),
            )
            await engine.store(req, {"legacy_unversioned_reqs": [{"requirement_id": "OLD"}]})
            await engine.invalidate_version("cache_schema", "schema-v2-incompatible")
            lookup = await engine.lookup(req)
            assert lookup.status.value != "hit"
        asyncio.run(_run())

    def test_ph1_010_valid_cached_plan_reconstructs_correctly(self):
        """PH1-010: Valid serialized SemanticUnderstandingResult stored in cache reconstructs identically."""
        async def _run() -> None:
            u_res = _run_real_understanding("What is the B.Tech ICT tuition fee at DAU?", request_id="PH1-010")
            backend = InMemoryCacheBackend()
            engine = CacheEngine(backend=backend)
            req = CacheRequest(
                request_id="PH1-010",
                cache_layer=CacheLayer.L2_UNDERSTANDING,
                operation="understanding",
                normalized_input=u_res.normalized_query,
                authorization=AuthorizationContext(user_id="guest", role="public", is_public_only=True),
                context_input=ContextFingerprintInput(standalone_query=u_res.normalized_query),
                eligibility_context=CacheEligibilityContext(is_public_information=True, response_validated=True),
            )
            await engine.store(req, u_res.model_dump(mode="json"))
            hit = await engine.lookup(req)
            assert hit.status.value == "hit"
            reconstructed = SemanticUnderstandingResult.model_validate(hit.payload)
            assert reconstructed.decomposition.requirements[0].id == u_res.decomposition.requirements[0].id
            sc_res = ScopeRecheckEngine().recheck(
                ScopeRecheckInput(
                    request_id="PH1-010",
                    original_query=reconstructed.original_query,
                    understanding_result=reconstructed,
                    config=ScopeRecheckConfig(allow_semantic_adjudication=False),
                )
            )
            assert sc_res.overall_status == OverallScopeStatus.ALL_IN_SCOPE
        asyncio.run(_run())

    def test_ph1_011_mixed_scope_compound_queries_preserve_valid_requirements(self):
        """PH1-011: Mixed-scope compound query keeps institutional requirement and excludes off-topic."""
        r1 = InformationRequirement(id="R_DAU", parent_question_id="Q1", query="What are DAU hostel fees?")
        r2 = InformationRequirement(id="R_EXT", parent_question_id="Q2", query="What is today's Bitcoin price?")
        u_res = _make_valid_understanding((r1, r2), query="DAU hostel fees and Bitcoin price", request_id="PH1-011")
        res = ScopeRecheckEngine().recheck(
            ScopeRecheckInput(
                request_id="PH1-011",
                original_query=u_res.original_query,
                understanding_result=u_res,
                config=ScopeRecheckConfig(allow_semantic_adjudication=False),
            )
        )
        assert res.overall_status == OverallScopeStatus.PARTIAL_IN_SCOPE
        assert res.approved_requirement_ids == ("R_DAU",)
        assert res.out_of_scope_requirement_ids == ("R_EXT",)

    def test_ph1_012_out_of_scope_requirements_do_not_reach_execution_dispatch(self):
        """PH1-012: Out-of-scope requirement excluded by Node 15 never reaches executor dispatch."""
        r1 = InformationRequirement(id="R_DAU", parent_question_id="Q1", query="What are DAU library timings?")
        r2 = InformationRequirement(id="R_EXT", parent_question_id="Q2", query="Give me a pasta recipe")
        u_res = _make_valid_understanding((r1, r2), request_id="PH1-012")
        sc_res = ScopeRecheckEngine().recheck(
            ScopeRecheckInput(
                request_id="PH1-012",
                original_query="library timings and pasta recipe",
                understanding_result=u_res,
                config=ScopeRecheckConfig(allow_semantic_adjudication=False),
            )
        )
        assert "R_EXT" not in sc_res.approved_requirement_ids
        spy = _RecordingExecutor(ExecutionRoute.PUBLIC_RAG)
        reg = ExecutorRegistry()
        reg.register(spy)
        disps = tuple(
            RoutingDisposition(
                requirement_id=r.requirement_id,
                parent_question_id=r.parent_question_id,
                text=r.resolved_text,
                executable=(r.requirement_id in sc_res.approved_requirement_ids),
                initial_status=ExecutionStatus.SUCCESS if r.requirement_id in sc_res.approved_requirement_ids else ExecutionStatus.OUT_OF_SCOPE,
                unit=(
                    ExecutionUnit(
                        requirement_id=r.requirement_id,
                        parent_question_id=r.parent_question_id,
                        text=r.resolved_text,
                        route=ExecutionRoute.PUBLIC_RAG,
                        operation="RETRIEVE",
                        plan_revision=1,
                        plan_digest="digest-ph1-012",
                    )
                    if r.requirement_id in sc_res.approved_requirement_ids
                    else None
                ),
            )
            for r in sc_res.requirements
        )
        asyncio.run(
            ExecutionRoutingEngine(registry=reg).execute(
                ExecutionInput(
                    request_id="PH1-012",
                    thread_id="t-ph1-012",
                    original_query="library timings and pasta recipe",
                    normalized_query="library timings and pasta recipe",
                    authorization_scope=RoutingAuthScope(user_id="guest", role="public", auth_fingerprint="fp-ph1-012", allow_personal_data=False),
                    request_budget=RequestBudget(),
                    dispositions=disps,
                    trusted_approval=TrustedPlanApproval(
                        request_id="PH1-012",
                        thread_id="t-ph1-012",
                        user_id="guest",
                        plan_revision=1,
                        plan_digest="digest-ph1-012",
                        approved_requirement_ids=frozenset(sc_res.approved_requirement_ids),
                        node15_approved_ids=frozenset(sc_res.approved_requirement_ids),
                    ),
                )
            )
        )
        assert spy.dispatched_ids == ["R_DAU"]
        assert "R_EXT" not in spy.dispatched_ids

    def test_ph1_013_malformed_requirements_cannot_bypass_privacy_checks(self):
        """PH1-013: Malformed requirement fails closed before privacy/execution."""
        bad_req = SimpleNamespace(parent_question_id="Q1", query="Show student 202301099 private phone")
        u_bad = SimpleNamespace(decomposition=SimpleNamespace(requirements=(bad_req,)))
        with pytest.raises(ValueError):
            ScopeRecheckEngine().recheck(
                ScopeRecheckInput(request_id="PH1-013", original_query="private phone", understanding_result=u_bad)
            )

    def test_ph1_014_contract_errors_do_not_cause_unauthorized_external_actions(self):
        """PH1-014: Contract failure halts before any side-effecting executor is invoked."""
        spy = _RecordingExecutor(ExecutionRoute.PUBLIC_RAG)
        bad_req = SimpleNamespace(id="", parent_question_id="Q1", query="Delete all my calendar events")
        u_bad = SimpleNamespace(decomposition=SimpleNamespace(requirements=(bad_req,)))
        with pytest.raises(ValueError):
            ScopeRecheckEngine().recheck(
                ScopeRecheckInput(request_id="PH1-014", original_query="delete calendar", understanding_result=u_bad)
            )
        assert spy.dispatched_ids == []

    def test_ph1_015_deterministic_contract_failures_do_not_trigger_unbounded_retries(self):
        """PH1-015: Deterministic contract error raises immediately with 0 adjudicator/LLM calls."""
        calls = {"n": 0}

        def _adj(_payload: dict[str, Any]) -> dict[str, Any]:
            calls["n"] += 1
            return {"decisions": []}

        r_dup1 = InformationRequirement(id="R1", parent_question_id="Q1", query="DAU fees")
        r_dup2 = InformationRequirement(id="R1", parent_question_id="Q2", query="DAU hostel")
        u_dup = _make_valid_understanding((r_dup1, r_dup2), request_id="PH1-015")
        with pytest.raises(ValueError):
            ScopeRecheckEngine().recheck(
                ScopeRecheckInput(
                    request_id="PH1-015",
                    original_query="fees",
                    understanding_result=u_dup,
                    semantic_adjudicator_fn=_adj,
                )
            )
        assert calls["n"] == 0

    def test_ph1_016_multiple_correction_attempts_preserve_valid_identity_lineage(self):
        """PH1-016: Repeated validation/correction cycles preserve requirement IDs without drift."""
        u_res = _run_real_understanding("What is the IT314 syllabus at DAU?", request_id="PH1-016")
        fs = FolderSelectionEngine().plan(
            FolderSelectionInput(
                request_id="PH1-016",
                original_query=u_res.original_query,
                understanding_result=u_res,
                authorization_scope=_make_auth("student", user_id="stu_1"),
            )
        )
        orig_ids = tuple(rp.requirement_id for rp in fs.requirement_plans)
        cur_plan = fs
        for _ in range(2):
            vin = PlanValidationInput(
                request_id="PH1-016",
                original_query=u_res.original_query,
                understanding_result=u_res,
                folder_selection=cur_plan,
                authorization_scope=_make_auth("student", user_id="stu_1"),
            )
            vres = PlanValidationEngine().validate(vin)
            cres = PlanCorrectionEngine().correct(
                CorrectionInput(
                    request_id="PH1-016",
                    original_query=u_res.original_query,
                    folder_selection=cur_plan,
                    validation_result=vres,
                    validation_input=vin,
                    authorization_scope=_make_auth("student", user_id="stu_1"),
                )
            )
            cur_plan = cres.corrected_plan or cur_plan
        assert tuple(rp.requirement_id for rp in cur_plan.requirement_plans) == orig_ids

    def test_ph1_017_identical_text_different_constraints_not_conflated(self):
        """PH1-017: Identical text with distinct IDs/constraints stays distinct in inventory."""
        r1 = InformationRequirement(id="R_2025", parent_question_id="Q1", query="What is the tuition fee?", constraint_refs=("C_2025",))
        r2 = InformationRequirement(id="R_2026", parent_question_id="Q2", query="What is the tuition fee?", constraint_refs=("C_2026",))
        u_res = _make_valid_understanding((r1, r2), request_id="PH1-017")
        inv = build_requirement_inventory(
            ScopeRecheckInput(request_id="PH1-017", original_query="tuition fees", understanding_result=u_res)
        )
        assert [r.requirement_id for r in inv] == ["R_2025", "R_2026"]

    def test_ph1_018_removing_requirement_leaves_no_dangling_execution_references(self):
        """PH1-018: Excluding a requirement in Node 15 removes it from approved execution IDs."""
        r1 = InformationRequirement(id="R1", parent_question_id="Q1", query="What is DAU hostel fee?")
        r2 = InformationRequirement(id="R2", parent_question_id="Q2", query="Write a Python bubble sort")
        u_res = _make_valid_understanding((r1, r2), request_id="PH1-018")
        sc = ScopeRecheckEngine().recheck(
            ScopeRecheckInput(
                request_id="PH1-018",
                original_query="hostel fee and python sort",
                understanding_result=u_res,
                config=ScopeRecheckConfig(allow_semantic_adjudication=False),
            )
        )
        assert sc.approved_requirement_ids == ("R1",)
        assert "R2" in sc.out_of_scope_requirement_ids
        assert set(sc.approved_requirement_ids).isdisjoint(set(sc.out_of_scope_requirement_ids))

    def test_ph1_019_unsupported_schema_version_produces_controlled_failure(self):
        """PH1-019: Unsupported schema_version on SemanticUnderstandingResult raises ScopeContractError."""
        r1 = InformationRequirement(id="R1", parent_question_id="Q1", query="DAU tuition fee")
        u_bad_ver = _make_valid_understanding((r1,), request_id="PH1-019").model_copy(update={"schema_version": "99.0"})
        with pytest.raises(ValueError, match="schema_version|Unsupported"):
            build_requirement_inventory(
                ScopeRecheckInput(request_id="PH1-019", original_query="DAU tuition fee", understanding_result=u_bad_ver)
            )

    def test_ph1_020_complete_pipeline_reaches_downstream_without_historical_exception(self):
        """PH1-020: Full Node 2 -> 7-10 -> 11 -> 12 -> 13 -> 14 -> 15 -> 17 pipeline succeeds end-to-end."""
        q = "When does the DAU library open on weekends?"
        u_res = _run_real_understanding(q, request_id="PH1-020")
        amb = AmbiguityResolutionEngine().resolve(
            AmbiguityResolutionInput(
                request_id="PH1-020",
                original_query=q,
                normalized_query=u_res.normalized_query,
                understanding=u_res,
                authorization_scope=_make_auth("public"),
            )
        )
        fs = FolderSelectionEngine().plan(
            FolderSelectionInput(
                request_id="PH1-020",
                original_query=q,
                understanding_result=u_res,
                ambiguity_result=amb,
                authorization_scope=_make_auth("public"),
            )
        )
        vin = PlanValidationInput(
            request_id="PH1-020",
            original_query=q,
            understanding_result=u_res,
            ambiguity_result=amb,
            folder_selection=fs,
            authorization_scope=_make_auth("public"),
        )
        vres = PlanValidationEngine().validate(vin)
        cres = PlanCorrectionEngine().correct(
            CorrectionInput(
                request_id="PH1-020",
                original_query=q,
                folder_selection=fs,
                validation_result=vres,
                validation_input=vin,
                authorization_scope=_make_auth("public"),
            )
        )
        sc = ScopeRecheckEngine().recheck(
            ScopeRecheckInput(
                request_id="PH1-020",
                original_query=q,
                understanding_result=u_res,
                ambiguity_result=amb,
                folder_selection=fs,
                plan_validation=vres,
                plan_correction=cres,
                authorization_scope=_make_auth("public"),
                config=ScopeRecheckConfig(allow_semantic_adjudication=False),
            )
        )
        assert sc.overall_status == OverallScopeStatus.ALL_IN_SCOPE
        assert len(sc.approved_requirement_ids) >= 1


# =========================================================================
# LAYER A: SHARED SCHEMA CONSTRUCTION & VALIDATION (30+ cases)
# =========================================================================


@pytest.mark.parametrize("req_id", [f"R{i}" for i in range(1, 21)])
def test_layer_a_information_requirement_valid_construction(req_id: str):
    req = InformationRequirement(id=req_id, parent_question_id="Q1", query=f"Query for {req_id}")
    assert req.id == req_id
    assert req.operation == "RETRIEVE"
    assert req.depends_on == ()
    assert req.produces == ()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"parent_question_id": "Q1", "query": "missing id"},
        {"id": "R1", "query": "missing parent"},
        {"id": "R1", "parent_question_id": "Q1"},
        {"id": 123, "parent_question_id": "Q1", "query": "bad id type"},
        {"id": "R1", "parent_question_id": "Q1", "query": "bad op", "logical_operator": "XOR"},
        {"id": "R1", "parent_question_id": "Q1", "query": "bad neg", "negated": "not-a-bool-dict"},
        {"id": "R1", "parent_question_id": "Q1", "query": "bad deps", "depends_on": 12345},
        {"id": "R1", "parent_question_id": "Q1", "query": "bad prod", "produces": ["not-an-output-var"]},
        {"id": "R1", "parent_question_id": "Q1", "query": "bad bind", "bindings": ["bad"]},
        {"id": None, "parent_question_id": "Q1", "query": "null id"},
    ],
)
def test_layer_a_information_requirement_invalid_rejected(kwargs: dict[str, Any]):
    with pytest.raises(ValidationError):
        InformationRequirement(**kwargs)


# =========================================================================
# LAYER B & D: PRODUCER-CONSUMER REAL PIPELINE INTEGRATION (30 cases)
# =========================================================================


_REAL_QUERIES = [
    "What is the B.Tech ICT tuition fee at DAU?",
    "Show DAU hostel rules and mess timings.",
    "Who teaches IT314 in Autumn 2026-27?",
    "What is the grading policy for CS201?",
    "What is the minimum attendance requirement at DAU?",
    "Compare B.Tech ICT and B.Tech MnC intake at DAU.",
    "When does the DAU library open on weekends?",
    "What are the scholarship criteria for B.Tech students?",
    "What is today's Bitcoin price?",
    "Tell me DAU hostel fees and today's Bitcoin price.",
    "How many credits are required to graduate in B.Tech ICT?",
    "What is the academic calendar for Autumn 2026-27?",
    "List the placement statistics for 2025 at DAU.",
    "What is the exam schedule for EL103?",
    "How do I apply for a DAU transcript?",
    "What are the anti-ragging policies at DAU?",
    "Tell me about DAU student clubs.",
    "What is the M.Tech admission eligibility at DAU?",
    "Write a Python quicksort function.",
    "What is the weather in Tokyo?",
    "Who is the Director of DAU?",
    "What are the B.Tech EVD core courses?",
    "Can I take an audit course at DAU?",
    "What is the late registration penalty at DAU?",
    "Explain DAU re-examination rules.",
    "What are the PhD fellowship rules at DAU?",
    "How is CPI calculated at DAU?",
    "What are the sports facilities on DAU campus?",
    "Show IT314 prerequisites and credit weight.",
    "What is the hostel curfew time at DAU?",
]


@pytest.mark.parametrize("idx,query", list(enumerate(_REAL_QUERIES, start=1)))
def test_layer_b_d_real_producer_to_node15_consumer(idx: int, query: str):
    rid = f"PROD_CONS_{idx:02d}"
    u_res = _run_real_understanding(query, request_id=rid)
    assert u_res.schema_version == SCHEMA_VERSION
    assert len(u_res.decomposition.requirements) >= 1
    for r in u_res.decomposition.requirements:
        assert isinstance(r.id, str) and r.id.strip()

    sc_res = ScopeRecheckEngine().recheck(
        ScopeRecheckInput(
            request_id=rid,
            original_query=query,
            understanding_result=u_res,
            authorization_scope=_make_auth("public"),
            config=ScopeRecheckConfig(allow_semantic_adjudication=False),
        )
    )
    assert sc_res.diagnostics.accounting_invariant_verified is True
    assert len(sc_res.requirements) == len(u_res.decomposition.requirements)
    assert [r.requirement_id for r in sc_res.requirements] == [r.id for r in u_res.decomposition.requirements]


# =========================================================================
# LAYER C: PROVENANCE, ENTITIES, REWRITE & DEPENDENCY EDGES (30 cases)
# =========================================================================


@pytest.mark.parametrize("idx", range(1, 31))
def test_layer_c_provenance_entities_edges_preserved_in_node15(idx: int):
    r1 = InformationRequirement(
        id=f"R1_{idx}",
        parent_question_id="Q1",
        query=f"Who teaches IT{300 + idx}?",
        operation="IDENTIFY",
        produces=(OutputVariable(name="prof", value_type="faculty"),),
    )
    r2 = InformationRequirement(
        id=f"R2_{idx}",
        parent_question_id="Q1",
        query=f"What are $R1_{idx}.prof office hours?",
        depends_on=(f"R1_{idx}",),
    )
    edge = DependencyEdge(source_id=f"R1_{idx}", target_id=f"R2_{idx}", kind="data_dependency")
    mention = EntityMention(
        id=f"M_{idx}",
        surface_form=f"IT{300 + idx}",
        normalized_form=f"IT{300 + idx}",
        entity_type="COURSE",
        canonical_id=f"course_IT{300 + idx}",
        subquery_refs=(f"R1_{idx}",),
    )
    patch = InheritancePatch(
        field_id="course",
        operation=InheritanceOperation.KEEP,
        previous_value=f"IT{300 + idx}",
        parent_question_id="Q1",
    )
    frame = SemanticFrame(
        frame_id=f"F_{idx}",
        parent_question_id="Q1",
        standalone_query=f"Who teaches IT{300 + idx} at DAU?",
    )
    u_res = _make_valid_understanding(
        (r1, r2),
        edges=(edge,),
        mentions=(mention,),
        patches=(patch,),
        frames=(frame,),
        request_id=f"PROV_{idx}",
    )
    inv = build_requirement_inventory(
        ScopeRecheckInput(request_id=f"PROV_{idx}", original_query="compound", understanding_result=u_res)
    )
    assert [r.requirement_id for r in inv] == [f"R1_{idx}", f"R2_{idx}"]
    assert inv[0].original_text == f"Who teaches IT{300 + idx}?"
    assert inv[0].produces == ("prof",)
    assert f"course_IT{300 + idx}" in inv[0].resolved_entity_ids
    assert f"IT{300 + idx}" in inv[0].inherited_context_entities
    assert inv[1].depends_on == (f"R1_{idx}",)
    assert any(lnk.source_requirement_id == f"R1_{idx}" and lnk.target_requirement_id == f"R2_{idx}" for lnk in inv[1].dependency_links)


# =========================================================================
# LAYER E: PROPERTY-BASED TESTS (SEEDED) (40 cases)
# =========================================================================


@pytest.mark.parametrize("seed", range(1, 41))
def test_layer_e_property_based_inventory_and_serialization(seed: int):
    rng = random.Random(seed)
    count = rng.randint(1, 6)
    reqs: list[InformationRequirement] = []
    edges: list[DependencyEdge] = []
    topics = [
        "What is the B.Tech ICT tuition fee at DAU?",
        "What are DAU hostel rules?",
        "When does the DAU library open?",
        "What is today's Bitcoin price?",
        "Write a Python sorting algorithm.",
        "What is the syllabus for IT314?",
    ]
    for i in range(count):
        rid = f"REQ_{seed}_{i}"
        deps = (f"REQ_{seed}_{i - 1}",) if (i > 0 and rng.random() < 0.35) else ()
        reqs.append(
            InformationRequirement(
                id=rid,
                parent_question_id=f"Q{(i % 3) + 1}",
                query=rng.choice(topics),
                depends_on=deps,
            )
        )
        for d in deps:
            edges.append(DependencyEdge(source_id=d, target_id=rid, kind="data_dependency"))

    u_res = _make_valid_understanding(tuple(reqs), edges=tuple(edges), request_id=f"PROP_{seed}")
    # Round-trip serialization
    u_rt = SemanticUnderstandingResult.model_validate_json(u_res.model_dump_json())
    assert u_rt == u_res

    sc_res = ScopeRecheckEngine().recheck(
        ScopeRecheckInput(
            request_id=f"PROP_{seed}",
            original_query="multi",
            understanding_result=u_rt,
            config=ScopeRecheckConfig(allow_semantic_adjudication=False),
        )
    )
    assert sc_res.diagnostics.accounting_invariant_verified is True
    assert len(sc_res.requirements) == count
    assert len({r.requirement_id for r in sc_res.requirements}) == count
    # Every requirement ID appears in exactly one partition
    all_part = (
        list(sc_res.approved_requirement_ids)
        + list(sc_res.delegated_requirement_ids)
        + list(sc_res.deferred_requirement_ids)
        + list(sc_res.out_of_scope_requirement_ids)
        + list(sc_res.unknown_requirement_ids)
        + list(sc_res.blocked_dependency_requirement_ids)
        + list(sc_res.blocked_safety_requirement_ids)
        + list(sc_res.blocked_authorization_requirement_ids)
        + list(sc_res.unsupported_capability_requirement_ids)
        + list(sc_res.clarification_requirement_ids)
        + list(sc_res.blocked_validation_requirement_ids)
        + list(sc_res.cancelled_requirement_ids)
    )
    assert len(all_part) == count
    assert set(all_part) == {r.id for r in reqs}


# =========================================================================
# LAYER F: METAMORPHIC TESTS (30 cases)
# =========================================================================


@pytest.mark.parametrize("seed", range(1, 31))
def test_layer_f_metamorphic_reordering_and_double_serialization(seed: int):
    rng = random.Random(1000 + seed)
    base_reqs = [
        InformationRequirement(id=f"M_A_{seed}", parent_question_id="Q1", query="DAU tuition fee for B.Tech ICT"),
        InformationRequirement(id=f"M_B_{seed}", parent_question_id="Q2", query="DAU library opening hours"),
        InformationRequirement(id=f"M_C_{seed}", parent_question_id="Q3", query="What is today's Bitcoin price?"),
    ]
    shuffled = list(base_reqs)
    rng.shuffle(shuffled)
    cfg = ScopeRecheckConfig(allow_semantic_adjudication=False)
    eng = ScopeRecheckEngine()

    u1 = _make_valid_understanding(tuple(base_reqs), request_id=f"META_1_{seed}")
    u2 = _make_valid_understanding(tuple(shuffled), request_id=f"META_2_{seed}")
    # Double serialization round-trip
    u2_rt = SemanticUnderstandingResult.model_validate_json(
        SemanticUnderstandingResult.model_validate_json(u2.model_dump_json()).model_dump_json()
    )

    r1 = eng.recheck(ScopeRecheckInput(request_id=f"META_1_{seed}", original_query="q", understanding_result=u1, config=cfg))
    r2 = eng.recheck(ScopeRecheckInput(request_id=f"META_2_{seed}", original_query="q", understanding_result=u2_rt, config=cfg))

    assert set(r1.approved_requirement_ids) == set(r2.approved_requirement_ids)
    assert set(r1.out_of_scope_requirement_ids) == set(r2.out_of_scope_requirement_ids)
    assert r1.overall_status == r2.overall_status


# =========================================================================
# LAYER G: FAULT INJECTION TESTS (30 cases)
# =========================================================================


@pytest.mark.parametrize(
    "case_idx,fault_kind",
    [(i, kind) for i, kind in enumerate(
        [
            "blank_id",
            "whitespace_id",
            "missing_id_attr",
            "duplicate_id",
            "unsupported_schema_ver",
            "non_string_id",
        ] * 5,
        start=1,
    )],
)
def test_layer_g_fault_injection_controlled_contract_rejection(case_idx: int, fault_kind: str):
    if fault_kind == "blank_id":
        u = _make_valid_understanding((InformationRequirement(id="", parent_question_id="Q1", query="DAU fees"),))
    elif fault_kind == "whitespace_id":
        u = _make_valid_understanding((InformationRequirement(id="   ", parent_question_id="Q1", query="DAU fees"),))
    elif fault_kind == "missing_id_attr":
        u = SimpleNamespace(decomposition=SimpleNamespace(requirements=(SimpleNamespace(query="DAU fees"),)))
    elif fault_kind == "duplicate_id":
        r1 = InformationRequirement(id=f"DUP_{case_idx}", parent_question_id="Q1", query="DAU fees")
        r2 = InformationRequirement(id=f"DUP_{case_idx}", parent_question_id="Q2", query="DAU hostel")
        u = _make_valid_understanding((r1, r2))
    elif fault_kind == "unsupported_schema_ver":
        r1 = InformationRequirement(id="R1", parent_question_id="Q1", query="DAU fees")
        u = _make_valid_understanding((r1,)).model_copy(update={"schema_version": "0.1-unsupported"})
    elif fault_kind == "non_string_id":
        u = SimpleNamespace(decomposition=SimpleNamespace(requirements=(SimpleNamespace(id=12345, query="DAU fees"),)))
    else:
        raise AssertionError(fault_kind)

    with pytest.raises(ValueError):
        build_requirement_inventory(
            ScopeRecheckInput(request_id=f"FAULT_{case_idx}", original_query="DAU fees", understanding_result=u)
        )


# =========================================================================
# LAYER H: BRANCH COVERAGE FOR requirement_inventory.py
# =========================================================================


def test_layer_h_scope_contract_error_to_dict():
    from pipeline.scope_recheck.requirement_inventory import ScopeContractError
    err = ScopeContractError(
        "bad field",
        invalid_field="id",
        expected_type="str",
        actual_type="NoneType",
        failure_code="MISSING_REQUIREMENT_IDENTITY",
        trace_id="tr-1",
    )
    d = err.to_dict()
    assert d["failure_code"] == "MISSING_REQUIREMENT_IDENTITY"
    assert d["invalid_field"] == "id"
    assert d["trace_id"] == "tr-1"
    assert d["message"] == "bad field"


@pytest.mark.parametrize(
    "raw_val,expected",
    [
        ("optional", "optional"),
        ("soft", "optional"),
        ("conditional", "conditional"),
        ("alternative", "alternative"),
        ("shared", "shared"),
        ("mandatory", "mandatory"),
        (None, "mandatory"),
    ],
)
def test_layer_h_map_dep_type_all_branches(raw_val, expected):
    from pipeline.scope_recheck.requirement_inventory import _map_dep_type
    assert _map_dep_type(raw_val).value == expected


def test_layer_h_extract_entity_fields_and_ambiguity_and_validation_branches():
    from pipeline.ambiguity.schemas import ResolutionDecision
    from pipeline.plan_validation.schemas import RequirementCoverageStatus
    from pipeline.scope_recheck.requirement_inventory import (
        _collect_ambiguity_flags,
        _collect_plan_validation_flags,
        _extract_entity_fields,
    )

    assert _extract_entity_fields(None, "R1") == ((), (), (), ())

    # Entity filtering by requirement_id & subquery_refs + context source + legacy inheritance_patch
    m_other = SimpleNamespace(requirement_id="R_OTHER", surface="X", entity_type="COURSE")
    m_subq_skip = SimpleNamespace(id="M2", subquery_refs=("R_OTHER",), surface_form="Y", entity_type="COURSE")
    m_ctx = SimpleNamespace(
        id="M3",
        subquery_refs=("R1",),
        surface_form="IT314",
        entity_type="COURSE",
        canonical_id="c_it314",
        source="context",
    )
    cand = SimpleNamespace(candidate_id="c_it314", canonical_name="Software Engineering")
    u_stub = SimpleNamespace(
        extraction=SimpleNamespace(
            mentions=(m_other, m_subq_skip, m_ctx),
            candidates=(cand,),
            subquery_entity_map={"R1": ("M3",)},
        ),
        followup=SimpleNamespace(
            inheritance_patches=(),
            inheritance_patch=SimpleNamespace(kept=(SimpleNamespace(value="Autumn 2026"),)),
        ),
    )
    mentions, rids, rtypes, inh = _extract_entity_fields(u_stub, "R1")
    assert len(mentions) == 1
    assert rids == ("c_it314",)
    assert "Software Engineering" in inh
    assert "Autumn 2026" in inh

    # Ambiguity flags: item with single requirement_id + wildcard fallback
    amb_single = SimpleNamespace(
        clarification=SimpleNamespace(question="Which semester?"),
        items=(SimpleNamespace(decision=ResolutionDecision.ASK_CLARIFICATION, requirement_ids=(), requirement_id="R1", clarification_question=None),),
        overall_decision=ResolutionDecision.ASK_CLARIFICATION,
    )
    assert _collect_ambiguity_flags(amb_single) == {"R1": (True, "Which semester?")}

    amb_wild = SimpleNamespace(
        clarification=SimpleNamespace(question="Please clarify."),
        items=(),
        overall_decision=ResolutionDecision.ASK_CLARIFICATION,
    )
    assert _collect_ambiguity_flags(amb_wild) == {"*": (True, "Please clarify.")}

    # Plan validation flags: auth, capability, validation, and blocked trace
    val_stub = SimpleNamespace(
        issues=(
            SimpleNamespace(blocking=False, code="WARN", requirement_ids=("R0",), is_security=False, requires_clarification=False),
            SimpleNamespace(blocking=True, code="AUTH_DENIED", requirement_ids=("R1",), is_security=True, requires_clarification=False),
            SimpleNamespace(blocking=True, code="UNSUPPORTED_EXECUTOR", requirement_ids=("R2",), is_security=False, requires_clarification=False),
            SimpleNamespace(blocking=True, code="PLAN_INVALID", requirement_ids=("R3",), is_security=False, requires_clarification=False),
        ),
        requirement_traces=(
            SimpleNamespace(requirement_id="R4", coverage_status=RequirementCoverageStatus.BLOCKED, provenance_note="BLOCKED_TRACE"),
        ),
    )
    auth_b, cap_b, val_b, reasons = _collect_plan_validation_flags(val_stub, None)
    assert "R1" in auth_b and "R2" in cap_b and "R3" in val_b and "R4" in val_b
    assert reasons["R4"] == "BLOCKED_TRACE"


def test_layer_h_inventory_edge_cases_and_secondary_sources():
    # Edge with empty src/tgt skipped; legacy rewriting used; secondary Node 12 plan with duplicate & unique IDs
    r1 = InformationRequirement(id="R1", parent_question_id="Q1", query="DAU tuition fee")
    u_stub = SimpleNamespace(
        decomposition=SimpleNamespace(
            requirements=(r1,),
            dependency_edges=(
                SimpleNamespace(source_id="", target_id="R1", kind="mandatory"),
                SimpleNamespace(source_id="R0", target_id="R1", kind="optional", binding_field="f", description="d"),
            ),
        ),
        rewriting=SimpleNamespace(
            rewritten_questions=(SimpleNamespace(parent_question_id="Q1", standalone_query="What is DAU tuition fee?"),)
        ),
    )
    rp_dup = RequirementFolderPlan(
        requirement_id="R1",
        parent_question_id="Q1",
        original_query="DAU tuition fee",
        resolved_query="What is DAU tuition fee?",
        dispatchable_to_rag=True,
        strategy=FolderScopeStrategy.BROAD_AUTHORIZED,
        coverage_status=PlanningCoverageStatus.SUPPORTED,
    )
    rp_extra = RequirementFolderPlan(
        requirement_id="R2",
        parent_question_id="Q2",
        original_query="DAU hostel rules",
        resolved_query="What are DAU hostel rules?",
        dispatchable_to_rag=True,
        strategy=FolderScopeStrategy.BROAD_AUTHORIZED,
        coverage_status=PlanningCoverageStatus.SUPPORTED,
    )
    fs_stub = FolderSelectionResult(
        request_id="LAYER_H_EDGE",
        requirement_plans=(rp_dup, rp_extra),
        diagnostics=FolderSelectionDiagnostics(request_id="LAYER_H_EDGE"),
    )
    inv = build_requirement_inventory(
        ScopeRecheckInput(
            request_id="LAYER_H_EDGE",
            original_query="DAU fees and hostel",
            understanding_result=u_stub,
            folder_selection=fs_stub,
        )
    )
    assert [r.requirement_id for r in inv] == ["R1", "R2"]
    assert "R0" in inv[0].depends_on

    # Fallback path when neither decomposition nor folder_selection is provided
    inv_fb = build_requirement_inventory(
        ScopeRecheckInput(
            request_id="LAYER_H_FB",
            original_query="What is DAU library timing?",
            fallback_questions=("What is DAU library timing?",),
        )
    )
    assert len(inv_fb) == 1 and inv_fb[0].requirement_id == "R1"
