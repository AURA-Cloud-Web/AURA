"""Shared fixtures and builders for AURA Node 14 Plan Correction Engine tests."""
from __future__ import annotations

from typing import Any, Callable

import pytest

from pipeline.ambiguity.schemas import (
    AmbiguityResolutionResult,
    AssumptionRecord,
    ClarificationOption,
    ClarificationRequest,
    ResolutionDecision,
    ResolutionDiagnostics,
)
from pipeline.correction import (
    CorrectionConfig,
    CorrectionInput,
    PlanCorrectionEngine,
    build_correction_input,
)
from pipeline.folder_selection import (
    FolderSelectionEngine,
    FolderSelectionInput,
    build_folder_selection_input,
)
from pipeline.folder_selection.schemas import (
    AuthorizedFolderView,
    CompletenessStatus,
    DeferredFolderPlan,
    EnumerationPolicy,
    ExpansionPolicy,
    ExplicitSourceRestriction,
    FolderProfile,
    FolderScopeStrategy,
    FolderSelectionDiagnostics,
    FolderSelectionResult,
    PlanningCoverageStatus,
    RegistryHealthStatus,
    RequirementFolderPlan,
    RestrictionEnforceability,
    SoftBoostConfig,
)
from pipeline.plan_validation import (
    ExecutorCapabilities,
    PlanValidationEngine,
    PlanValidationInput,
    PlanValidationResult,
    build_plan_validation_input,
    default_executor_capabilities,
)
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    ContextRelation,
    ConversationOperation,
    DecompositionResult,
    EntityExtractionResult,
    FollowupResult,
    HistoryMessage,
    InformationRequirement,
    ProcessingMode,
    ProtectedSpan,
    RewriteResult,
    SemanticFrame,
    SemanticUnderstandingResult,
    UnderstandingDiagnostics,
    UpstreamCompoundSnapshot,
    UpstreamIntentSnapshot,
    UpstreamPrecheckSnapshot,
)


def make_auth_scope(
    *,
    effective_role: str = "student",
    allowed_roles: tuple[str, ...] = ("public", "student"),
    authenticated: bool = True,
    user_id: str | None = "202301001",
    thread_id: str | None = "thread-1",
) -> AuthorizationScope:
    return AuthorizationScope(
        effective_role=effective_role,
        allowed_roles=allowed_roles,
        authenticated=authenticated,
        user_id=user_id,
        thread_id=thread_id,
    )


def make_authorized_view(
    *,
    effective_role: str = "student",
    allowed_roles: tuple[str, ...] = ("public", "student"),
    registry_version: str = "v1-test-001",
    extra_folders: dict[str, FolderProfile] | None = None,
    health: RegistryHealthStatus = RegistryHealthStatus.HEALTHY,
) -> AuthorizedFolderView:
    base_folders: dict[str, FolderProfile] = {
        "academics": FolderProfile(
            folder_id="academics",
            top_level_category="academics",
            display_name="Academics",
            chunk_count=100,
            document_count=10,
            allowed_roles=("public", "student", "faculty"),
            child_folder_ids=("academics/courses", "academics/programmes"),
        ),
        "academics/courses": FolderProfile(
            folder_id="academics/courses",
            top_level_category="academics",
            parent_folder_id="academics",
            depth=1,
            display_name="Courses",
            chunk_count=60,
            document_count=6,
            allowed_roles=("public", "student", "faculty"),
            course_codes=("IT301", "CS201", "SC205"),
        ),
        "academics/programmes": FolderProfile(
            folder_id="academics/programmes",
            top_level_category="academics",
            parent_folder_id="academics",
            depth=1,
            display_name="Programmes",
            chunk_count=40,
            document_count=4,
            allowed_roles=("public", "student", "faculty"),
            program_names=("B.Tech ICT", "B.Tech MnC", "M.Sc DS"),
        ),
        "admissions": FolderProfile(
            folder_id="admissions",
            top_level_category="admissions",
            display_name="Admissions",
            chunk_count=50,
            document_count=5,
            allowed_roles=("public", "student", "faculty"),
        ),
        "faculty": FolderProfile(
            folder_id="faculty",
            top_level_category="faculty",
            display_name="Faculty",
            chunk_count=80,
            document_count=8,
            allowed_roles=("public", "student", "faculty"),
        ),
        "policies": FolderProfile(
            folder_id="policies",
            top_level_category="policies",
            display_name="Policies",
            chunk_count=40,
            document_count=4,
            allowed_roles=("public", "student", "faculty"),
        ),
        "placements": FolderProfile(
            folder_id="placements",
            top_level_category="placements",
            display_name="Placements",
            chunk_count=30,
            document_count=3,
            allowed_roles=("public", "student", "faculty"),
        ),
        "student_services": FolderProfile(
            folder_id="student_services",
            top_level_category="student_services",
            display_name="Student Services",
            chunk_count=45,
            document_count=5,
            allowed_roles=("public", "student", "faculty"),
        ),
        "student_services/hostel": FolderProfile(
            folder_id="student_services/hostel",
            top_level_category="student_services",
            parent_folder_id="student_services",
            depth=1,
            display_name="Hostel",
            chunk_count=20,
            document_count=2,
            allowed_roles=("public", "student", "faculty"),
        ),
        "events": FolderProfile(
            folder_id="events",
            top_level_category="events",
            display_name="Events",
            chunk_count=25,
            document_count=3,
            allowed_roles=("public", "student", "faculty"),
        ),
        "research": FolderProfile(
            folder_id="research",
            top_level_category="research",
            display_name="Research",
            chunk_count=35,
            document_count=4,
            allowed_roles=("public", "student", "faculty"),
        ),
    }
    if extra_folders:
        base_folders.update(extra_folders)
    return AuthorizedFolderView(
        registry_version=registry_version,
        effective_role=effective_role,
        allowed_roles=allowed_roles,
        health=health,
        folders=base_folders,
        top_level_folders=tuple(sorted({fp.top_level_category for fp in base_folders.values()})),
    )


def make_req_plan(
    *,
    requirement_id: str = "req-1",
    parent_question_id: str = "q-1",
    original_query: str = "What are the B.Tech ICT tuition fees for 2025-26?",
    resolved_query: str | None = None,
    dispatchable_to_rag: bool = True,
    non_dispatch_reason: str | None = None,
    delegated_domain: str | None = None,
    strategy: FolderScopeStrategy = FolderScopeStrategy.FOCUSED_SOFT_BOOST,
    coverage_status: PlanningCoverageStatus = PlanningCoverageStatus.SUPPORTED,
    primary_folders: tuple[str, ...] = ("admissions",),
    secondary_folders: tuple[str, ...] = ("academics/programmes",),
    excluded_folders: tuple[str, ...] = (),
    boost_config: SoftBoostConfig | None = None,
    enumeration_policy: EnumerationPolicy | None = None,
    expansion_policy: ExpansionPolicy | None = None,
    deferred_plan: DeferredFolderPlan | None = None,
    source_restrictions: tuple[ExplicitSourceRestriction, ...] = (),
    preserved_constraints: dict[str, Any] | None = None,
    assumptions: tuple[AssumptionRecord, ...] = (),
    reason_codes: tuple[str, ...] = (),
) -> RequirementFolderPlan:
    return RequirementFolderPlan(
        requirement_id=requirement_id,
        parent_question_id=parent_question_id,
        original_query=original_query,
        resolved_query=resolved_query if resolved_query is not None else original_query,
        dispatchable_to_rag=dispatchable_to_rag,
        non_dispatch_reason=non_dispatch_reason,
        delegated_domain=delegated_domain,
        strategy=strategy,
        coverage_status=coverage_status,
        primary_folders=primary_folders,
        secondary_folders=secondary_folders,
        excluded_folders=excluded_folders,
        top_level_folders=tuple(dict.fromkeys(f.split("/")[0] for f in primary_folders if f)),
        boost_config=boost_config or SoftBoostConfig(),
        enumeration_policy=enumeration_policy or EnumerationPolicy(),
        expansion_policy=expansion_policy or ExpansionPolicy(),
        deferred_plan=deferred_plan,
        source_restrictions=source_restrictions,
        preserved_constraints=preserved_constraints or {},
        assumptions=assumptions,
        reason_codes=reason_codes,
    )


def make_folder_selection(
    *,
    request_id: str = "req-n14-1",
    effective_role: str = "student",
    allowed_roles: tuple[str, ...] = ("public", "student"),
    registry_version: str = "v1-test-001",
    requirement_plans: tuple[RequirementFolderPlan, ...] | None = None,
    overall_strategy: FolderScopeStrategy = FolderScopeStrategy.FOCUSED_SOFT_BOOST,
    schema_version: str = "1.0",
) -> FolderSelectionResult:
    plans = requirement_plans if requirement_plans is not None else (make_req_plan(),)
    return FolderSelectionResult(
        schema_version=schema_version,
        request_id=request_id,
        effective_role=effective_role,
        allowed_roles=allowed_roles,
        registry_version=registry_version,
        requirement_plans=plans,
        overall_strategy=overall_strategy,
        diagnostics=FolderSelectionDiagnostics(
            request_id=request_id,
            registry_version=registry_version,
            authorized_folder_count=11,
            requirements_total=len(plans),
            requirements_dispatchable=sum(1 for p in plans if p.dispatchable_to_rag),
        ),
    )


def make_understanding(
    *,
    request_id: str = "req-n14-1",
    original_query: str = "What are the B.Tech ICT tuition fees for 2025-26?",
    rewritten_query: str | None = None,
    requirements: tuple[InformationRequirement, ...] | None = None,
    protected_spans: tuple[ProtectedSpan, ...] = (),
    context_relation: ContextRelation = ContextRelation.NEW,
    operations: tuple[ConversationOperation, ...] = (ConversationOperation.ASK,),
    frames: tuple[SemanticFrame, ...] | None = None,
) -> SemanticUnderstandingResult:
    rw = rewritten_query if rewritten_query is not None else original_query
    reqs = requirements if requirements is not None else (
        InformationRequirement(
            id="req-1",
            parent_question_id="q-1",
            query=rw,
            operation="RETRIEVE",
            requested_attributes=("fee",),
        ),
    )
    sem_frames = frames if frames is not None else (
        SemanticFrame(
            frame_id="f-1",
            parent_question_id="q-1",
            requested_attributes=("fee",),
            standalone_query=rw,
        ),
    )
    return SemanticUnderstandingResult(
        request_id=request_id,
        original_query=original_query,
        normalized_query=original_query,
        followup=FollowupResult(
            context_relation=context_relation,
            operations=operations,
        ),
        rewrite=RewriteResult(
            original_query=original_query,
            standalone_query=rw,
            semantic_frames=sem_frames,
            protected_spans=protected_spans,
        ),
        decomposition=DecompositionResult(
            requirements=reqs,
        ),
        extraction=EntityExtractionResult(),
        diagnostics=UnderstandingDiagnostics(
            request_id=request_id,
            processing_mode=ProcessingMode.DETERMINISTIC,
            followup_classification=context_relation.value,
            rewrite_status="unchanged",
        ),
    )


def build_validated_bundle(
    *,
    validator: PlanValidationEngine,
    request_id: str = "req-n14-1",
    original_query: str = "What are the B.Tech ICT tuition fees for 2025-26?",
    plan: FolderSelectionResult | None = ...,  # type: ignore[assignment]
    auth_scope: AuthorizationScope | None = None,
    understanding: SemanticUnderstandingResult | None = None,
    ambiguity: AmbiguityResolutionResult | None = None,
    view: AuthorizedFolderView | None = None,
    current_registry_version: str = "v1-test-001",
    academic_scope: AcademicScopeSnapshot | None = None,
    compound_result: UpstreamCompoundSnapshot | None = None,
    intent_result: UpstreamIntentSnapshot | None = None,
    precheck_result: UpstreamPrecheckSnapshot | None = None,
    protected_spans: tuple[ProtectedSpan, ...] = (),
    selected_history: tuple[HistoryMessage, ...] = (),
    executor_capabilities: ExecutorCapabilities | None = None,
    folder_selection_input: FolderSelectionInput | None = None,
    config: CorrectionConfig | None = None,
    semantic_repair_fn: Callable[[dict[str, Any]], Any] | None = None,
    cancellation_check: Callable[[], bool] | None = None,
    plan_revision: int = 1,
) -> tuple[PlanValidationInput, PlanValidationResult, CorrectionInput]:
    auth = auth_scope or make_auth_scope()
    v = view or make_authorized_view(
        effective_role=auth.effective_role,
        allowed_roles=auth.allowed_roles,
        registry_version=current_registry_version,
    )
    fs = make_folder_selection(request_id=request_id, registry_version=current_registry_version) if plan is ... else plan
    und = understanding or make_understanding(request_id=request_id, original_query=original_query)
    pv_input = build_plan_validation_input(
        request_id=request_id,
        original_query=original_query,
        folder_selection=fs,
        authorization_scope=auth,
        understanding_result=und,
        ambiguity_result=ambiguity,
        authorized_folder_view=v,
        current_registry_version=current_registry_version,
        academic_scope=academic_scope,
        compound_result=compound_result,
        intent_result=intent_result,
        precheck_result=precheck_result,
        protected_spans=protected_spans,
        selected_history=selected_history,
        executor_capabilities=executor_capabilities or default_executor_capabilities(),
        plan_revision=plan_revision,
    )
    pv_result = validator.validate(pv_input)
    corr_input = build_correction_input(
        request_id=request_id,
        original_query=original_query,
        current_plan=fs,
        validation_result=pv_result,
        validation_input=pv_input,
        folder_selection_input=folder_selection_input,
        authorization_scope=auth,
        academic_scope=academic_scope,
        current_registry_version=current_registry_version,
        executor_capabilities=executor_capabilities or default_executor_capabilities(),
        config=config or CorrectionConfig(),
        semantic_repair_fn=semantic_repair_fn,
        cancellation_check=cancellation_check,
    )
    return pv_input, pv_result, corr_input


@pytest.fixture
def validator() -> PlanValidationEngine:
    return PlanValidationEngine()


@pytest.fixture(scope="session")
def real_folder_engine() -> FolderSelectionEngine:
    return FolderSelectionEngine()


@pytest.fixture
def corrector(validator: PlanValidationEngine, real_folder_engine: FolderSelectionEngine) -> PlanCorrectionEngine:
    return PlanCorrectionEngine(
        validation_engine=validator,
        folder_selection_engine=real_folder_engine,
    )
