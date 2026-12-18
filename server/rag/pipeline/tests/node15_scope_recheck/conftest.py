"""Shared fixtures and builders for AURA Node 15 (RCSRE) tests."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable

import pytest

from pipeline.folder_selection.schemas import (
    DeduplicatedRetrievalGroup,
    DeferredFolderPlan,
    FolderScopeStrategy,
    FolderSelectionDiagnostics,
    FolderSelectionResult,
    PlanningCoverageStatus,
    RequirementFolderPlan,
)
from pipeline.plan_validation.engine import PlanValidationEngine
from pipeline.plan_validation.schemas import (
    IntentSignature,
    PlanIntegrityBinding,
    PlanValidationInput,
    PlanValidationResult,
    ValidationDiagnostics,
    ValidationIssue,
    ValidationSeverity,
    ValidationStatus,
)
from pipeline.scope_recheck import (
    DomainScopeRegistry,
    ScopeRecheckConfig,
    ScopeRecheckEngine,
    ScopeRecheckInput,
    build_scope_recheck_input,
)
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    HistoryMessage,
)


def make_req_plan(
    req_id: str,
    query: str,
    *,
    parent_id: str = "Q1",
    folders: tuple[str, ...] = ("academics",),
    coverage: PlanningCoverageStatus = PlanningCoverageStatus.SUPPORTED,
    delegated_domain: str | None = None,
    deferred_deps: tuple[str, ...] = (),
    non_dispatch_reason: str | None = None,
    dispatchable_to_rag: bool | None = None,
) -> RequirementFolderPlan:
    deferred = (
        DeferredFolderPlan(
            requirement_id=req_id,
            depends_on_requirement_ids=deferred_deps,
        )
        if deferred_deps
        else None
    )
    if dispatchable_to_rag is None:
        dispatchable_to_rag = (
            coverage in {PlanningCoverageStatus.SUPPORTED, PlanningCoverageStatus.PARTIALLY_SUPPORTED}
            and delegated_domain is None
            and deferred is None
        )
    return RequirementFolderPlan(
        requirement_id=req_id,
        parent_question_id=parent_id,
        original_query=query,
        resolved_query=query,
        coverage_status=coverage,
        strategy=FolderScopeStrategy.FOCUSED_SOFT_BOOST,
        primary_folders=tuple(folders),
        dispatchable_to_rag=dispatchable_to_rag,
        delegated_domain=delegated_domain,
        deferred_plan=deferred,
        non_dispatch_reason=non_dispatch_reason,
    )


def make_folder_plan(
    plans: tuple[RequirementFolderPlan, ...],
    *,
    request_id: str = "req-n15",
    effective_role: str = "student",
    allowed_roles: tuple[str, ...] = ("public", "student"),
) -> FolderSelectionResult:
    groups = tuple(
        DeduplicatedRetrievalGroup(
            group_id=f"G{idx}",
            requirement_ids=(rp.requirement_id,),
            primary_folders=rp.primary_folders,
            strategy=rp.strategy,
        )
        for idx, rp in enumerate(plans, start=1)
    )
    return FolderSelectionResult(
        request_id=request_id,
        effective_role=effective_role,
        allowed_roles=allowed_roles,
        registry_version="v1-test",
        requirement_plans=plans,
        deduplicated_groups=groups,
        diagnostics=FolderSelectionDiagnostics(
            request_id=request_id,
            requirements_total=len(plans),
            requirements_dispatchable=sum(1 for p in plans if p.dispatchable_to_rag),
            requirements_blocked=sum(1 for p in plans if p.coverage_status == PlanningCoverageStatus.BLOCKED),
            requirements_deferred=sum(1 for p in plans if p.coverage_status == PlanningCoverageStatus.DEFERRED),
        ),
    )


def make_fake_understanding(
    reqs: list[dict[str, Any]],
    *,
    edges: list[dict[str, Any]] | None = None,
    mentions: list[dict[str, Any]] | None = None,
    inherited_kept: list[str] | None = None,
) -> Any:
    """Lightweight duck-typed SemanticUnderstandingResult for requirement inventory & dependency tests."""
    req_objs = []
    for r in reqs:
        req_objs.append(
            SimpleNamespace(
                requirement_id=r["id"],
                parent_question_id=r.get("parent", "Q1"),
                original_text=r["text"],
                resolved_query=r.get("resolved", r["text"]),
                operation=r.get("operation", "RETRIEVE"),
                depends_on=tuple(r.get("depends_on", ())),
                produces=tuple(r.get("produces", ())),
                requested_attributes=tuple(r.get("attributes", ())),
                course_codes=tuple(r.get("course_codes", ())),
                programmes=tuple(r.get("programmes", ())),
                academic_years=tuple(r.get("academic_years", ())),
                semesters=tuple(r.get("semesters", ())),
            )
        )
    edge_objs = [
        SimpleNamespace(
            source_requirement_id=e["src"],
            target_requirement_id=e["tgt"],
            dependency_type=e.get("type", "mandatory"),
            binding_field=e.get("binding", ""),
            description=e.get("desc", ""),
        )
        for e in (edges or [])
    ]
    mention_objs = [
        SimpleNamespace(
            requirement_id=m.get("requirement_id"),
            surface=m.get("surface", ""),
            entity_type=m.get("entity_type", "COURSE"),
            resolved_id=m.get("resolved_id"),
            canonical_name=m.get("canonical_name"),
            from_context=m.get("from_context", False),
        )
        for m in (mentions or [])
    ]
    kept_objs = [SimpleNamespace(value=v) for v in (inherited_kept or [])]
    return SimpleNamespace(
        decomposition=SimpleNamespace(requirements=tuple(req_objs), dependencies=tuple(edge_objs)),
        entities=SimpleNamespace(mentions=tuple(mention_objs)),
        followup=SimpleNamespace(inheritance_patch=SimpleNamespace(kept=tuple(kept_objs))),
        rewriting=SimpleNamespace(rewritten_questions=()),
    )


def make_validation_result(
    *,
    request_id: str = "req-n15",
    status: ValidationStatus = ValidationStatus.VALID,
    issues: tuple[ValidationIssue, ...] = (),
    plan_revision: int = 1,
) -> PlanValidationResult:
    return PlanValidationResult(
        request_id=request_id,
        status=status,
        plan_revision=plan_revision,
        integrity=PlanIntegrityBinding(
            request_id=request_id,
            plan_revision=plan_revision,
            plan_digest="0" * 16,
            authorization_fingerprint="auth-fp",
            registry_version="v1-test",
            executor_capability_version="planned_retrieval_v1",
        ),
        intent_signature=IntentSignature(),
        issues=issues,
        diagnostics=ValidationDiagnostics(request_id=request_id, plan_revision=plan_revision),
    )


def make_scope_input(
    query: str,
    *,
    request_id: str = "req-n15",
    initial_guardrail_verdict: str | None = "safe",
    safety_blocked: bool = False,
    fallback_questions: tuple[str, ...] = (),
    understanding: Any = None,
    folder_plan: FolderSelectionResult | None = None,
    plan_validation: PlanValidationResult | None = None,
    plan_validation_input: PlanValidationInput | None = None,
    history: list[dict[str, str]] | None = None,
    followup_type: str = "new",
    remaining_llm_budget: int = 1,
    config: ScopeRecheckConfig | None = None,
    adjudicator: Callable[[dict[str, Any]], Any] | None = None,
    cancellation_check: Callable[[], bool] | None = None,
    role: str = "student",
) -> ScopeRecheckInput:
    return build_scope_recheck_input(
        request_id=request_id,
        original_query=query,
        initial_guardrail_verdict=initial_guardrail_verdict,
        safety_blocked=safety_blocked,
        understanding_result=understanding,
        folder_selection=folder_plan,
        plan_validation=plan_validation,
        plan_validation_input=plan_validation_input,
        authorization_scope=AuthorizationScope(
            effective_role=role,
            allowed_roles=("public",) if role == "guest" else ("public", role),
        ),
        academic_scope=AcademicScopeSnapshot(programme_id="B.Tech ICT", current_semester=6),
        selected_history=history or [],
        fallback_questions=fallback_questions,
        followup_type=followup_type,
        remaining_llm_budget=remaining_llm_budget,
        config=config,
        semantic_adjudicator_fn=adjudicator,
        cancellation_check=cancellation_check,
    )


@pytest.fixture
def engine() -> ScopeRecheckEngine:
    return ScopeRecheckEngine(validation_engine=PlanValidationEngine())


@pytest.fixture
def registry() -> DomainScopeRegistry:
    return DomainScopeRegistry()
