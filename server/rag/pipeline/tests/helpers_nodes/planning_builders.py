"""Shared builders for Nodes 11-15 and cross-node planning tests."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable

from pipeline.ambiguity import AmbiguityResolutionInput, ResolutionBudget, build_ambiguity_input
from pipeline.ambiguity.schemas import (
    AmbiguityResolutionResult,
    AssumptionRecord,
    RequirementResolution,
    RequirementStatus,
    ResolutionDecision,
    ResolutionDiagnostics,
)
from pipeline.correction import CorrectionConfig, CorrectionInput, build_correction_input
from pipeline.folder_selection import FolderSelectionInput
from pipeline.folder_selection.schemas import (
    AuthorizedFolderView,
    DeduplicatedRetrievalGroup,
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
from pipeline.plan_validation.schemas import (
    IntentSignature,
    PlanIntegrityBinding,
    ValidationDiagnostics,
    ValidationIssue,
    ValidationStatus,
)
from pipeline.scope_recheck import ScopeRecheckConfig, ScopeRecheckInput, build_scope_recheck_input
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AmbiguityRecord,
    AuthorizationScope,
    ContextRelation,
    ConversationOperation,
    DecompositionResult,
    DecompositionType,
    DependencyEdge,
    EntityCandidate,
    EntityExtractionResult,
    EntityMention,
    FollowupResult,
    HistoryMessage,
    InformationRequirement,
    ProcessingMode,
    ProtectedSpan,
    ReferenceBinding,
    RequestedAttribute,
    RewriteResult,
    RewriteStatus,
    ScopedConstraint,
    SemanticFrame,
    SemanticUnderstandingResult,
    SemanticUnderstandingStatus,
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
    allow_personal_data: bool | None = None,
) -> AuthorizationScope:
    return AuthorizationScope(
        effective_role=effective_role,
        allowed_roles=allowed_roles,
        authenticated=authenticated,
        user_id=user_id,
        thread_id=thread_id,
        allow_personal_data=authenticated if allow_personal_data is None else allow_personal_data,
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
            folder_id="academics", top_level_category="academics", display_name="Academics",
            chunk_count=100, document_count=10, allowed_roles=("public", "student", "faculty"),
            child_folder_ids=("academics/courses", "academics/programmes"),
        ),
        "academics/courses": FolderProfile(
            folder_id="academics/courses", top_level_category="academics", parent_folder_id="academics",
            depth=1, display_name="Courses", chunk_count=60, document_count=6,
            allowed_roles=("public", "student", "faculty"), course_codes=("IT301", "CS201", "SC205"),
        ),
        "academics/programmes": FolderProfile(
            folder_id="academics/programmes", top_level_category="academics", parent_folder_id="academics",
            depth=1, display_name="Programmes", chunk_count=40, document_count=4,
            allowed_roles=("public", "student", "faculty"), program_names=("B.Tech ICT", "B.Tech MnC", "M.Sc DS"),
        ),
        "admissions": FolderProfile(folder_id="admissions", top_level_category="admissions", display_name="Admissions", chunk_count=50, document_count=5, allowed_roles=("public", "student", "faculty")),
        "faculty": FolderProfile(folder_id="faculty", top_level_category="faculty", display_name="Faculty", chunk_count=80, document_count=8, allowed_roles=("public", "student", "faculty")),
        "policies": FolderProfile(folder_id="policies", top_level_category="policies", display_name="Policies", chunk_count=40, document_count=4, allowed_roles=("public", "student", "faculty")),
        "placements": FolderProfile(folder_id="placements", top_level_category="placements", display_name="Placements", chunk_count=30, document_count=3, allowed_roles=("public", "student", "faculty")),
        "student_services": FolderProfile(folder_id="student_services", top_level_category="student_services", display_name="Student Services", chunk_count=45, document_count=5, allowed_roles=("public", "student", "faculty")),
        "student_services/hostel": FolderProfile(folder_id="student_services/hostel", top_level_category="student_services", parent_folder_id="student_services", depth=1, display_name="Hostel", chunk_count=20, document_count=2, allowed_roles=("public", "student", "faculty")),
        "events": FolderProfile(folder_id="events", top_level_category="events", display_name="Events", chunk_count=25, document_count=3, allowed_roles=("public", "student", "faculty")),
        "research": FolderProfile(folder_id="research", top_level_category="research", display_name="Research", chunk_count=35, document_count=4, allowed_roles=("public", "student", "faculty")),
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
    request_id: str = "req-test-1",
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
    query: str = "What are the B.Tech ICT tuition fees for 2025-26?",
    *,
    original_query: str | None = None,
    request_id: str = "req-test-1",
    standalone_query: str | None = None,
    rewritten_query: str | None = None,
    requirements: tuple[InformationRequirement, ...] | None = None,
    dependency_edges: tuple[DependencyEdge, ...] = (),
    structural_valid: bool = True,
    mentions: tuple[EntityMention, ...] = (),
    candidates: tuple[EntityCandidate, ...] = (),
    requested_attributes: tuple[RequestedAttribute, ...] = (),
    constraints: tuple[ScopedConstraint, ...] = (),
    unresolved_references: tuple[ReferenceBinding, ...] = (),
    reference_bindings: tuple[ReferenceBinding, ...] = (),
    ambiguities: tuple[AmbiguityRecord, ...] = (),
    unknown_mention_ids: tuple[str, ...] = (),
    unresolved_mention_ids: tuple[str, ...] = (),
    protected_spans: tuple[ProtectedSpan, ...] = (),
    context_relation: ContextRelation = ContextRelation.NEW,
    operations: tuple[ConversationOperation, ...] = (ConversationOperation.ASK,),
    frames: tuple[SemanticFrame, ...] | None = None,
    status: SemanticUnderstandingStatus = SemanticUnderstandingStatus.COMPLETE,
    include_default_frame: bool = False,
) -> SemanticUnderstandingResult:
    oq = original_query if original_query is not None else query
    sq = rewritten_query if rewritten_query is not None else (standalone_query or oq)
    reqs = requirements if requirements is not None else (
        InformationRequirement(
            id="R1",
            parent_question_id="Q1",
            query=sq,
            operation="RETRIEVE",
            requested_attributes=tuple(a.name for a in requested_attributes) or (("fee",) if include_default_frame else ()),
        ),
    )
    sem_frames = frames if frames is not None else (
        (
            SemanticFrame(
                frame_id="f-1",
                parent_question_id="q-1",
                requested_attributes=("fee",),
                standalone_query=sq,
            ),
        )
        if include_default_frame
        else ()
    )
    return SemanticUnderstandingResult(
        request_id=request_id,
        original_query=oq,
        normalized_query=oq,
        followup=FollowupResult(context_relation=context_relation, operations=operations),
        rewrite=RewriteResult(
            original_query=oq,
            standalone_query=sq,
            reference_bindings=reference_bindings,
            unresolved_references=unresolved_references,
            semantic_frames=sem_frames,
            protected_spans=protected_spans,
            status=RewriteStatus.RESOLVED if sq != oq else RewriteStatus.UNCHANGED,
        ),
        decomposition=DecompositionResult(
            decomposition_types=(
                DecompositionType.MULTI_HOP if dependency_edges
                else (DecompositionType.PARALLEL if len(reqs) > 1 else DecompositionType.ATOMIC),
            ),
            requirements=reqs,
            dependency_edges=dependency_edges,
            constraints=constraints,
            structural_valid=structural_valid,
        ),
        extraction=EntityExtractionResult(
            mentions=mentions,
            candidates=candidates,
            requested_attributes=requested_attributes,
            constraints=constraints,
            subquery_entity_map={r.id: r.entity_refs for r in reqs if r.entity_refs},
            unknown_mention_ids=unknown_mention_ids,
            unresolved_mention_ids=unresolved_mention_ids,
        ),
        ambiguities=ambiguities,
        processing_mode=ProcessingMode.DETERMINISTIC,
        status=status,
        diagnostics=UnderstandingDiagnostics(
            request_id=request_id,
            processing_mode=ProcessingMode.DETERMINISTIC,
            followup_classification=context_relation.value,
            rewrite_status="unchanged",
            subquery_count=len(reqs),
            entity_count=len(mentions),
            unresolved_reference_count=len(unresolved_references),
            ambiguous_candidate_count=len(ambiguities),
            semantic_model_calls=0,
        ),
    )


def make_plan_understanding(
    *,
    request_id: str = "req-test-1",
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
    return make_understanding(
        original_query,
        request_id=request_id,
        rewritten_query=rw,
        requirements=reqs,
        protected_spans=protected_spans,
        context_relation=context_relation,
        operations=operations,
        frames=frames,
        include_default_frame=True,
    )


def make_validation_input(
    *,
    request_id: str = "req-test-1",
    original_query: str = "What are the B.Tech ICT tuition fees for 2025-26?",
    folder_selection: FolderSelectionResult | None = ...,  # type: ignore[assignment]
    authorization_scope: AuthorizationScope | None = ...,  # type: ignore[assignment]
    understanding_result: SemanticUnderstandingResult | None = None,
    ambiguity_result: AmbiguityResolutionResult | None = None,
    authorized_folder_view: AuthorizedFolderView | None = ...,  # type: ignore[assignment]
    current_registry_version: str | None = "v1-test-001",
    academic_scope: AcademicScopeSnapshot | None = None,
    compound_result: UpstreamCompoundSnapshot | None = None,
    intent_result: UpstreamIntentSnapshot | None = None,
    precheck_result: UpstreamPrecheckSnapshot | None = None,
    protected_spans: tuple[ProtectedSpan, ...] = (),
    selected_history: tuple[HistoryMessage, ...] = (),
    executor_capabilities: ExecutorCapabilities | None = None,
    plan_revision: int = 1,
    language_hint: str = "en",
    detected_scripts: frozenset[str] = frozenset({"latin"}),
    remaining_llm_budget: int = 1,
) -> PlanValidationInput:
    fs = make_folder_selection(request_id=request_id) if folder_selection is ... else folder_selection
    auth = make_auth_scope() if authorization_scope is ... else authorization_scope
    view = make_authorized_view() if authorized_folder_view is ... else authorized_folder_view
    return build_plan_validation_input(
        request_id=request_id,
        original_query=original_query,
        folder_selection=fs,
        authorization_scope=auth,
        understanding_result=understanding_result,
        ambiguity_result=ambiguity_result,
        authorized_folder_view=view,
        current_registry_version=current_registry_version,
        academic_scope=academic_scope,
        compound_result=compound_result,
        intent_result=intent_result,
        precheck_result=precheck_result,
        protected_spans=protected_spans,
        selected_history=selected_history,
        executor_capabilities=executor_capabilities or default_executor_capabilities(),
        plan_revision=plan_revision,
        language_hint=language_hint,
        detected_scripts=detected_scripts,
        remaining_llm_budget=remaining_llm_budget,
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
    und = understanding or make_plan_understanding(request_id=request_id, original_query=original_query)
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


def make_ambiguity_input(
    understanding: SemanticUnderstandingResult,
    *,
    auth_scope: AuthorizationScope | None = None,
    academic_scope: AcademicScopeSnapshot | None = None,
    selected_history: tuple[HistoryMessage, ...] = (),
    thread_summary: str | None = None,
    faculty_initials_choices: dict[str, tuple[str, ...]] | None = None,
    folder_plan: dict[str, Any] | None = None,
    precheck_result: Any = None,
    budget: ResolutionBudget | None = None,
    reference_date: str | None = "2026-01-15",
) -> AmbiguityResolutionInput:
    return build_ambiguity_input(
        understanding,
        authorization_scope=auth_scope or make_auth_scope(thread_id="thread_1"),
        academic_scope=academic_scope,
        selected_history=selected_history,
        thread_summary=thread_summary,
        faculty_initials_choices=faculty_initials_choices,
        folder_plan=folder_plan,
        precheck_result=precheck_result,
        budget=budget,
        reference_date=reference_date,
    )


def make_ambiguity_result(
    understanding: SemanticUnderstandingResult,
    *,
    overall_decision: ResolutionDecision = ResolutionDecision.PROCEED_UNCHANGED,
    req_resolutions: tuple[RequirementResolution, ...] | None = None,
    delegated_domain: str | None = None,
) -> AmbiguityResolutionResult:
    if req_resolutions is None:
        req_resolutions = tuple(
            RequirementResolution(
                requirement_id=r.id,
                parent_question_id=r.parent_question_id,
                original_query=understanding.original_query,
                resolved_query=r.query,
                status=RequirementStatus.READY,
                decision=overall_decision,
            )
            for r in understanding.decomposition.requirements
        )
    ready_ids = tuple(
        rr.requirement_id for rr in req_resolutions
        if rr.status in (
            RequirementStatus.READY,
            RequirementStatus.READY_WITH_ASSUMPTION,
            RequirementStatus.READY_WITH_ALTERNATIVES,
            RequirementStatus.DEFERRED_TO_RETRIEVAL,
        )
    )
    blocked_ids = tuple(rr.requirement_id for rr in req_resolutions if rr.requirement_id not in ready_ids)
    return AmbiguityResolutionResult(
        request_id=understanding.request_id,
        overall_decision=overall_decision,
        original_understanding=understanding,
        reconciled_understanding=understanding,
        requirement_resolutions=req_resolutions,
        delegated_domain=delegated_domain,
        ready_requirement_ids=ready_ids,
        blocked_requirement_ids=blocked_ids,
        diagnostics=ResolutionDiagnostics(request_id=understanding.request_id),
    )


def make_n15_req_plan(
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
    deferred = DeferredFolderPlan(requirement_id=req_id, depends_on_requirement_ids=deferred_deps) if deferred_deps else None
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


def make_n15_folder_plan(
    plans: tuple[RequirementFolderPlan, ...],
    *,
    request_id: str = "req-n15",
    effective_role: str = "student",
    allowed_roles: tuple[str, ...] = ("public", "student"),
) -> FolderSelectionResult:
    groups = tuple(
        DeduplicatedRetrievalGroup(group_id=f"G{idx}", requirement_ids=(rp.requirement_id,), primary_folders=rp.primary_folders, strategy=rp.strategy)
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
    req_objs = [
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
        for r in reqs
    ]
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


def make_sample_corpus_chunks() -> list[dict[str, Any]]:
    """Representative hierarchical corpus mirroring AURA vector_store/metadata.json structure."""
    return [
        {
            "chunk_id": "c_ct437_1", "document_id": "doc_ct437",
            "relative_path": "data/academics/course policies/autumn/CT437_Speech_Communication_Autumn2025.md",
            "cluster": "academics", "category": "course_policy", "document_type": "course_policy",
            "academic_year": "2026-27", "semester": "autumn", "course_code": "CT437",
            "faculty_name": "Prof. Hemant Patil", "title": "CT437 Speech Communication Course Policy",
            "h1": "CT437 Speech Communication", "h2": "Grading and Evaluation Policy",
            "authorization": ["faculty", "student"],
            "text": "CT437 Speech Communication grading scheme: 30% in-sem, 50% end-sem, 20% project.",
        },
        {
            "chunk_id": "c_it314_1", "document_id": "doc_it314",
            "relative_path": "data/academics/course policies/winter/IT314_Software_Engineering_Winter2026.md",
            "cluster": "academics", "category": "course_policy", "document_type": "course_policy",
            "academic_year": "2025-26", "semester": "winter", "course_code": "IT314",
            "faculty_name": "Prof. Saurabh Tiwari", "title": "IT314 Software Engineering Course Policy",
            "h1": "IT314 Software Engineering", "h2": "Prerequisites and Syllabus",
            "authorization": ["public"],
            "text": "IT314 Software Engineering prerequisites: IT205 Data Structures.",
        },
        {
            "chunk_id": "c_old_1", "document_id": "doc_old_cp",
            "relative_path": "data/academics/course policies_old/OLD101_Legacy.md",
            "cluster": "academics", "category": "course_policy", "academic_year": "2018-19",
            "course_code": "OLD101", "title": "Legacy Course Policy Archive",
            "authorization": ["public"], "text": "Archived course policy from 2018.",
        },
        {
            "chunk_id": "c_ar_1", "document_id": "doc_ar_btech",
            "relative_path": "data/academics/academic_requirements/BTech_ICT_Requirements.md",
            "cluster": "academics", "category": "academic_requirements", "program_name": "B.Tech ICT",
            "academic_year": "2025-26", "title": "B.Tech ICT Graduation and Credit Requirements",
            "h1": "Graduation Requirements", "h2": "Minimum Credits and Electives",
            "authorization": ["public"], "text": "B.Tech ICT requires 160 credits including core courses and open electives.",
        },
        {
            "chunk_id": "c_ug_1", "document_id": "doc_ug_ict",
            "relative_path": "data/academics/programs_of_study/undergraduate_programs/BTech_ICT.md",
            "cluster": "academics", "category": "program_list", "program_name": "B.Tech ICT",
            "title": "Undergraduate Programmes at DAU", "h1": "Undergraduate Programmes",
            "h2": "B.Tech in Information and Communication Technology", "authorization": ["public"],
            "text": "DAU offers B.Tech ICT, B.Tech ICT with CS, B.Tech MnC, and B.Tech EVD.",
        },
        {
            "chunk_id": "c_pg_1", "document_id": "doc_pg_mtech",
            "relative_path": "data/academics/programs_of_study/postgraduate_programs/MTech_ICT.md",
            "cluster": "academics", "category": "program_list", "program_name": "M.Tech ICT",
            "title": "Postgraduate Programmes at DAU", "h1": "Postgraduate Programmes",
            "h2": "M.Tech ICT and M.Sc IT", "authorization": ["public"],
            "text": "DAU offers M.Tech ICT, M.Sc IT, M.Sc Data Science, and M.Des.",
        },
        {
            "chunk_id": "c_phd_1", "document_id": "doc_phd",
            "relative_path": "data/academics/programs_of_study/doctoral_programs/PhD.md",
            "cluster": "academics", "category": "program_list", "program_name": "Ph.D.",
            "title": "Doctoral Programmes at DAU", "h1": "Doctoral Programmes",
            "authorization": ["public"], "text": "DAU offers Ph.D. programmes in ICT and allied areas.",
        },
        {
            "chunk_id": "c_fac_1", "document_id": "doc_fac_hp",
            "relative_path": "data/faculty/regular/Hemant_Patil.md",
            "cluster": "faculty", "category": "faculty_profile", "faculty_name": "Prof. Hemant Patil",
            "course_code": "CT437", "title": "Prof. Hemant Patil — Faculty Profile",
            "h1": "Prof. Hemant Patil", "h2": "Research Interests and Office",
            "authorization": ["public"], "text": "Prof. Hemant Patil researches Speech Processing and teaches CT437. Office FB-4105.",
        },
        {
            "chunk_id": "c_fac_2", "document_id": "doc_fac_st",
            "relative_path": "data/faculty/regular/Saurabh_Tiwari.md",
            "cluster": "faculty", "category": "faculty_profile", "faculty_name": "Prof. Saurabh Tiwari",
            "course_code": "IT314", "title": "Prof. Saurabh Tiwari — Faculty Profile",
            "h1": "Prof. Saurabh Tiwari", "h2": "Research Interests",
            "authorization": ["public"], "text": "Prof. Saurabh Tiwari researches Software Engineering and teaches IT314.",
        },
        {
            "chunk_id": "c_fac_adj_1", "document_id": "doc_fac_adj",
            "relative_path": "data/faculty/adjunct/Adjunct_Faculty.md",
            "cluster": "faculty", "category": "faculty_profile", "faculty_name": "Dr. Adjunct Mentor",
            "title": "Adjunct Faculty Directory", "authorization": ["public"], "text": "Adjunct faculty members at DAU.",
        },
        {
            "chunk_id": "c_pol_pub_1", "document_id": "doc_pol_att",
            "relative_path": "data/policies/Attendance_Policy.md",
            "cluster": "policies", "category": "policy", "title": "Student Attendance and Leave Policy",
            "h1": "Attendance Policy", "h2": "Medical Leave Rules", "authorization": ["public"],
            "text": "Minimum 80% attendance is required across all courses.",
        },
        {
            "chunk_id": "c_pol_secret_1", "document_id": "doc_pol_secret",
            "relative_path": "data/policies/Board_Confidential_Audit.md",
            "cluster": "policies", "category": "confidential_audit", "title": "SUPERSECRET_BOARD_AUDIT_2026",
            "h1": "Confidential Board Audit", "authorization": ["superadmin"],
            "text": "Confidential salary and board audit details.",
        },
        {
            "chunk_id": "c_intpol_1", "document_id": "doc_intpol_hr",
            "relative_path": "data/internal_policies/Faculty_HR_Leave_Rules.md",
            "cluster": "internal_policies", "category": "internal_policy", "title": "INTERNAL_ONLY_HR_APPRAISAL_RULES",
            "h1": "Internal HR Leave and Appraisal Policy", "authorization": ["faculty", "superadmin"],
            "text": "Internal faculty sabbatical and HR appraisal policy.",
        },
        {
            "chunk_id": "c_adm_1", "document_id": "doc_adm_ug",
            "relative_path": "data/admissions/undergraduate/BTech_Admissions_2026.md",
            "cluster": "admissions", "category": "admissions", "program_name": "B.Tech ICT",
            "title": "B.Tech Admissions Eligibility and Scholarships", "h1": "Undergraduate Admissions",
            "h2": "Eligibility, JEE Cutoff and Tuition Fees", "authorization": ["public"],
            "text": "B.Tech admissions use JEE Main and GUJCET ranks. Merit scholarships available.",
        },
        {
            "chunk_id": "c_plc_1", "document_id": "doc_plc_2025",
            "relative_path": "data/placements/Placement_Statistics_2025.md",
            "cluster": "placements", "category": "placements", "title": "DAU Placement Statistics and Recruiters",
            "h1": "Placements", "h2": "Highest and Average Package", "authorization": ["public"],
            "text": "Top recruiters include Google, Microsoft, Goldman Sachs. Average package 16 LPA.",
        },
        {
            "chunk_id": "c_ss_1", "document_id": "doc_ss_hostel",
            "relative_path": "data/student_services/Hostel_and_Mess_Fees.md",
            "cluster": "student_services", "category": "student_services",
            "title": "Hostel Fees, Mess Facilities and Library Hours", "h1": "Student Services",
            "h2": "Hostel and Library", "authorization": ["public"],
            "text": "Hostel fee is INR 35,000 per semester. Resource Centre open 8 AM to midnight.",
        },
        {
            "chunk_id": "c_res_1", "document_id": "doc_res_labs",
            "relative_path": "data/research/Speech_and_AI_Labs.md",
            "cluster": "research", "category": "research", "faculty_name": "Prof. Hemant Patil",
            "title": "Research Labs and Seed Grant Policy", "h1": "Research Centres",
            "authorization": ["public"], "text": "Speech Research Lab led by Prof. Hemant Patil. Seed grant up to 5 Lakhs.",
        },
        {
            "chunk_id": "c_evt_1", "document_id": "doc_evt_synapse",
            "relative_path": "data/events/Synapse_2026.md",
            "cluster": "events", "category": "events", "title": "Synapse Annual Tech and Cultural Festival",
            "h1": "Synapse 2026", "authorization": ["public"], "text": "Synapse is DAU's annual cultural festival held in February.",
        },
        {
            "chunk_id": "c_not_1", "document_id": "doc_not_1",
            "relative_path": "data/notices/Exam_Notice_2026.md",
            "cluster": "notices", "category": "notices", "title": "Mid-Sem Examination Notice",
            "h1": "Notice", "authorization": ["public"], "text": "Mid-semester exams begin next Monday.",
        },
        {
            "chunk_id": "c_uni_1", "document_id": "doc_uni_gu",
            "relative_path": "data/announcements/ગુજરાતી_નોટિસ/Scholarship_Notice.md",
            "cluster": "announcements", "category": "announcements", "title": "ગુજરાતી સ્કોલરશિપ નોટિસ",
            "authorization": ["public"], "text": "ગુજરાતી સ્કોલરશિપ અને ફી માફી જાહેરાત.",
        },
        *[
            {
                "chunk_id": f"c_admin_noise_{i}", "document_id": f"doc_admin_{i}",
                "relative_path": f"data/administration/Admin_Circular_{i}.md",
                "cluster": "administration", "category": "administration",
                "title": f"Administration Circular {i} Policy",
                "authorization": ["public"], "text": f"General administration office circular number {i}.",
            }
            for i in range(30)
        ],
    ]
