"""Shared builders for Nodes 4, 16, 17, 18 and cross-node execution/caching tests."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Set

from pipeline.caching import (
    AuthorizationContext,
    CacheConfig,
    CacheEligibilityContext,
    CacheEngine,
    CacheLayer,
    CacheRequest,
    ContextFingerprintInput,
    InMemoryCacheBackend,
    VersionManager,
)
from pipeline.execution_routing import (
    AuthorizationScope as ExecAuthScope,
    CalendarExecutor,
    CampusPulseExecutor,
    ExecutionInput,
    ExecutionRoute,
    ExecutionRoutingEngine,
    ExecutionSemantics,
    ExecutionStatus,
    ExecutionUnit,
    ExecutorRegistry,
    PersonalDataExecutor,
    PublicRAGExecutor,
    RequestBudget,
    RequirementDisposition,
    TimetableExecutor,
    TransformationExecutor,
    TrustedPlanApproval,
    VariableBinding,
    compute_confirmation_digest,
)
from pipeline.fallback import (
    DependencyKind,
    ExecutionRecord,
    FailureEvent,
    FailureType,
    OperationKind,
    RecoveryBudgetView,
    RecoveryCheckpoint,
    RecoveryInput,
    RequirementSpec,
    SideEffectStatus,
    capture_failure,
)
from pipeline.input_processing import InputProcessor
from pipeline.prechecks import PreCheckRequest, run_prechecks

# ── Node 4 Pre-Check Builders ─────────────────────────────────────────────

NODE4_FIXED_NOW = datetime(2026, 12, 17, 10, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
NODE4_AUTH = {"erp_id": "student_001", "name": "Meet", "role": "student"}
NODE4_THREAD = "thread_001"
_DEFAULT_IDENTITY = object()


def make_node4_task(**overrides: Any) -> SimpleNamespace:
    values = {
        "task_id": "task_101",
        "erp_id": "student_001",
        "thread_id": NODE4_THREAD,
        "status": "WAITING_FOR_CONFIRMATION",
        "current_revision": 1,
        "plan_hash": "current-plan-hash",
        "expires_at": (NODE4_FIXED_NOW + timedelta(minutes=5)).isoformat(),
        "objective": "move IT314 event to 2026-12-18 at 11:00",
        "current_plan": "move IT314 event to 2026-12-18 at 11:00",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def assess_node4(query: str, *, processed: Any = None, identity: Any = _DEFAULT_IDENTITY, **kwargs: Any):
    processed = processed if processed is not None else InputProcessor().process({"query": query})
    values: dict[str, Any] = {"thread_id": NODE4_THREAD, "now": NODE4_FIXED_NOW}
    values.update(kwargs)
    request = PreCheckRequest(
        query=query,
        processed_query=processed,
        identity=NODE4_AUTH if identity is _DEFAULT_IDENTITY else identity,
        **values,
    )
    return run_prechecks(request)


def make_node2_processed(constraints: tuple = (), degraded: bool = False, ambiguity_flags: tuple = ()) -> SimpleNamespace:
    return SimpleNamespace(constraints=constraints, degraded=degraded, ambiguity_flags=ambiguity_flags)


# ── Node 16 Fallback Builders ─────────────────────────────────────────────


def make_n16_req(
    req_id: str = "req_1",
    text: str = "What are the B.Tech CS graduation requirements?",
    *,
    parent_question_id: Optional[str] = None,
    depends_on: Optional[List[str]] = None,
    dependency_kind: DependencyKind = DependencyKind.MANDATORY,
    authorized: bool = True,
    in_scope: bool = True,
    requires_enumeration: bool = False,
    explicit_entities: Optional[List[str]] = None,
    has_unresolved_pronoun: bool = False,
    intent_type: str = "public",
) -> RequirementSpec:
    deps = depends_on or []
    return RequirementSpec(
        requirement_id=req_id,
        text=text,
        parent_question_id=parent_question_id,
        depends_on=deps,
        dependency_kinds={d: dependency_kind for d in deps},
        authorized=authorized,
        in_scope=in_scope,
        requires_complete_enumeration=requires_enumeration,
        explicit_entities=explicit_entities or [],
        has_unresolved_pronoun=has_unresolved_pronoun,
        intent_type=intent_type,
    )


def make_checkpoint(
    *,
    request_id: str = "req_100",
    thread_id: str = "thr_1",
    user_id: str = "202301001",
    auth_fingerprint: str = "auth_fp_1",
    plan_digest: str = "plan_v1",
    semantic_digest: str = "sem_v1",
    scope_policy_version: str = "v1",
    metadata_version: str = "v1",
    capability_version: str = "v1",
    completed_ids: Optional[List[str]] = None,
    completed_results: Optional[Dict[str, Any]] = None,
    stage: str = "retrieval",
) -> RecoveryCheckpoint:
    c_results = completed_results if completed_results is not None else {"req_1": {"answer": "ok"}}
    c_ids = completed_ids if completed_ids is not None else list(c_results.keys())
    return RecoveryCheckpoint(
        checkpoint_id="ckpt_1",
        stage=stage,
        request_id=request_id,
        thread_id=thread_id,
        user_id=user_id,
        auth_fingerprint=auth_fingerprint,
        plan_digest=plan_digest,
        semantic_digest=semantic_digest,
        scope_policy_version=scope_policy_version,
        metadata_version=metadata_version,
        capability_version=capability_version,
        completed_requirement_ids=c_ids,
        completed_results=c_results,
        retrieval_folders=["academics"],
    )


def make_recovery_input(
    *,
    failure_type: FailureType = FailureType.PROVIDER_RATE_LIMIT,
    failure_event: Optional[FailureEvent] = None,
    stage: str = "generation",
    requirements: Optional[List[RequirementSpec]] = None,
    affected_ids: Optional[List[str]] = None,
    checkpoint: Optional[RecoveryCheckpoint] = None,
    execution_records: Optional[List[ExecutionRecord]] = None,
    operation_kind: OperationKind = OperationKind.READ_ONLY,
    side_effect_status: SideEffectStatus = SideEffectStatus.NO_SIDE_EFFECT,
    budget_view: Optional[RecoveryBudgetView] = None,
    raw_model_output: Optional[str] = None,
    expected_json_schema_keys: Optional[List[str]] = None,
    available_folders: Optional[List[str]] = None,
    selected_folders: Optional[List[str]] = None,
    authorized_folders: Optional[Set[str]] = None,
    requires_privacy_tier: bool = False,
    required_capabilities: Optional[Set[str]] = None,
    prior_providers: Optional[List[str]] = None,
    prior_recovery_signatures: Optional[List[str]] = None,
    recovery_transitions_used: int = 0,
    stream_started: bool = False,
    stream_tokens_emitted: int = 0,
    user_query: str = "What are the B.Tech CS graduation requirements?",
    request_id: str = "req_100",
    thread_id: str = "thr_1",
    user_id: str = "202301001",
    auth_fingerprint: str = "auth_fp_1",
    plan_digest: str = "plan_v1",
    semantic_digest: str = "sem_v1",
    scope_policy_version: str = "v1",
    metadata_version: str = "v1",
    capability_version: str = "v1",
) -> RecoveryInput:
    reqs = requirements if requirements is not None else [make_n16_req("req_1")]
    aff = affected_ids if affected_ids is not None else [r.requirement_id for r in reqs]
    fe = failure_event or capture_failure(
        stage=stage,
        explicit_type=failure_type,
        message=f"Simulated {failure_type.value}",
        affected_requirement_ids=aff,
        operation_kind=operation_kind,
        side_effect_status=side_effect_status,
        prior_providers=prior_providers,
    )
    return RecoveryInput(
        request_id=request_id,
        thread_id=thread_id,
        user_id=user_id,
        auth_fingerprint=auth_fingerprint,
        failure_event=fe,
        requirements=reqs,
        checkpoint=checkpoint,
        execution_records=execution_records or [],
        current_plan_digest=plan_digest,
        current_semantic_digest=semantic_digest,
        scope_policy_version=scope_policy_version,
        metadata_version=metadata_version,
        capability_version=capability_version,
        available_folders=available_folders or ["academics", "policies", "hostel", "admin_only"],
        selected_folders=selected_folders or ["academics"],
        authorized_folders=authorized_folders,
        requires_privacy_tier=requires_privacy_tier,
        required_capabilities=required_capabilities or set(),
        prior_recovery_signatures=prior_recovery_signatures or [],
        recovery_transitions_used=recovery_transitions_used,
        stream_started=stream_started,
        stream_tokens_emitted=stream_tokens_emitted,
        user_query=user_query,
        raw_model_output=raw_model_output,
        expected_json_schema_keys=expected_json_schema_keys or [],
        budget_view=budget_view or RecoveryBudgetView(),
    )


# ── Node 17 Execution Routing Builders ────────────────────────────────────


def make_exec_auth(
    *,
    user_id: str = "202301001",
    role: str = "student",
    authorized_folders: Sequence[str] = ("academics", "policies", "library"),
    allow_personal_data: bool = True,
    allow_calendar_write: bool = True,
    allow_campus_pulse_write: bool = True,
    target_user_id: str | None = None,
    verified_by_server: bool = True,
) -> ExecAuthScope:
    return ExecAuthScope(
        user_id=user_id,
        role=role,
        auth_fingerprint=f"fp_{user_id}_{role}",
        authorized_folders=frozenset(authorized_folders),
        allow_personal_data=allow_personal_data,
        allow_calendar_write=allow_calendar_write,
        allow_campus_pulse_write=allow_campus_pulse_write,
        target_user_id=target_user_id,
        verified_by_server=verified_by_server,
    )


def make_exec_unit(
    req_id: str = "r1",
    text: str = "Explain IE406 grading policy",
    *,
    parent_question_id: str | None = None,
    route: ExecutionRoute = ExecutionRoute.PUBLIC_RAG,
    operation: str = "query",
    entity_refs: Sequence[str] = (),
    depends_on: Sequence[str] = (),
    input_bindings: Sequence[VariableBinding] = (),
    plan_revision: int = 1,
    plan_digest: str = "dig_v1",
    requires_confirmation: bool = False,
    confirmed_by_user: bool = False,
    confirmation_digest: str = "",
    completeness_required: bool = False,
    execution_semantics: ExecutionSemantics = ExecutionSemantics.READ_ONLY,
    target_user_id: str | None = None,
    selected_folders: Sequence[str] = ("academics",),
    academic_year: str | None = None,
    semester: str | None = None,
    admission_batch: str | None = None,
    programme: str | None = None,
    required_attributes: Sequence[str] = (),
    negations: Sequence[str] = (),
    exclusions: Sequence[str] = (),
    comparison_targets: Sequence[str] = (),
    idempotency_key: str | None = None,
    action_parameters: dict[str, Any] | None = None,
    dedup_key: str | None = None,
) -> ExecutionUnit:
    params = action_parameters or {}
    cdig = confirmation_digest
    if confirmed_by_user and not cdig and (requires_confirmation or execution_semantics != ExecutionSemantics.READ_ONLY):
        cdig = compute_confirmation_digest(
            route=route,
            operation=operation,
            target_user_id=target_user_id,
            action_parameters=params,
        )
    return ExecutionUnit(
        requirement_id=req_id,
        parent_question_id=parent_question_id or req_id,
        text=text,
        route=route,
        operation=operation,
        entity_refs=tuple(entity_refs),
        depends_on=tuple(depends_on),
        input_bindings=tuple(input_bindings),
        plan_revision=plan_revision,
        plan_digest=plan_digest,
        requires_confirmation=requires_confirmation,
        confirmed_by_user=confirmed_by_user,
        confirmation_digest=cdig,
        completeness_required=completeness_required,
        execution_semantics=execution_semantics,
        target_user_id=target_user_id,
        selected_folders=tuple(selected_folders),
        academic_year=academic_year,
        semester=semester,
        admission_batch=admission_batch,
        programme=programme,
        required_attributes=tuple(required_attributes),
        negations=tuple(negations),
        exclusions=tuple(exclusions),
        comparison_targets=tuple(comparison_targets),
        idempotency_key=idempotency_key,
        action_parameters=params,
        dedup_key=dedup_key,
    )


def make_exec_input(
    units: Sequence[ExecutionUnit] = (),
    *,
    non_executable: Sequence[RequirementDisposition] = (),
    request_id: str = "req_17",
    thread_id: str = "thr_17",
    original_query: str = "Explain IE406 grading policy",
    auth: ExecAuthScope | None = None,
    budget: RequestBudget | None = None,
    approval: TrustedPlanApproval | None = None,
    omit_approval: bool = False,
    response_language: str = "en",
    output_format: str = "prose",
    prior_grounded_context: str = "",
    prior_grounded_authorized: bool = True,
) -> ExecutionInput:
    a = auth or make_exec_auth()
    disps: list[RequirementDisposition] = [
        RequirementDisposition(
            requirement_id=u.requirement_id,
            parent_question_id=u.parent_question_id,
            text=u.text,
            executable=True,
            initial_status=ExecutionStatus.SUCCESS,
            unit=u,
        )
        for u in units
    ]
    disps.extend(non_executable)

    appr = approval
    if appr is None and not omit_approval:
        appr = TrustedPlanApproval(
            request_id=request_id,
            thread_id=thread_id,
            user_id=a.user_id,
            plan_revision=units[0].plan_revision if units else 1,
            plan_digest=units[0].plan_digest if units else "dig_v1",
            approved_requirement_ids=frozenset(u.requirement_id for u in units),
            node13_approved=True,
            node15_approved_ids=frozenset(u.requirement_id for u in units),
            server_issued=True,
        )

    return ExecutionInput(
        request_id=request_id,
        thread_id=thread_id,
        original_query=original_query,
        normalized_query=original_query,
        authorization_scope=a,
        request_budget=budget or RequestBudget(),
        dispositions=tuple(disps),
        trusted_approval=appr,
        response_language=response_language,
        output_format=output_format,
        prior_grounded_context=prior_grounded_context,
        prior_grounded_authorized=prior_grounded_authorized,
    )


def make_wired_engine(
    *,
    rag_fn=None,
    personal_fn=None,
    timetable_fn=None,
    calendar_fn=None,
    pulse_fn=None,
    transform_fn=None,
    live_authorizer=None,
    llm_generator_fn=None,
    semantic_verifier_fn=None,
    node16_recovery_fn=None,
    node13_revalidator_fn=None,
) -> ExecutionRoutingEngine:
    reg = ExecutorRegistry()
    reg.register(
        PublicRAGExecutor(
            retriever_fn=rag_fn
            or (
                lambda unit, folders, bindings: {
                    "documents": [
                        {
                            "evidence_id": f"ev_{unit.requirement_id}",
                            "document_id": "doc_ie406",
                            "title": "IE406 Syllabus 2026-27",
                            "folder": "academics",
                            "content": "IE406 grading: 40% midsem, 40% endsem, 20% labs.",
                            "entity_refs": list(unit.entity_refs) or ["IE406"],
                            "supported_attributes": ["grading"],
                            "academic_year": unit.academic_year or "2026-27",
                            "semester": unit.semester or "Autumn",
                            "admission_batch": unit.admission_batch or "2023-24",
                            "applicable_programmes": [unit.programme] if unit.programme else ["B.Tech"],
                        }
                    ]
                }
            )
        )
    )
    reg.register(
        PersonalDataExecutor(
            fetch_fn=personal_fn or (lambda user_id, required_attributes, unit: {"cgpa": 8.9, "summary": "CGPA is 8.9"})
        )
    )
    reg.register(
        TimetableExecutor(
            timetable_fn=timetable_fn
            or (lambda user_id, unit, bindings: {"rendered_table": "| Time | Course |\n| 10:00 | IE406 |"})
        )
    )
    reg.register(
        CalendarExecutor(
            calendar_fn=calendar_fn or (lambda user_id, unit, bindings: {"event_id": "gcal_1", "summary": "Study Session"})
        )
    )
    reg.register(
        CampusPulseExecutor(
            pulse_fn=pulse_fn or (lambda user_id, unit, bindings: {"feedback_id": "cp_1", "summary": "Top rated course: IE406"})
        )
    )
    reg.register(TransformationExecutor(transform_fn=transform_fn))
    return ExecutionRoutingEngine(
        registry=reg,
        live_authorizer=live_authorizer,
        llm_generator_fn=llm_generator_fn,
        semantic_verifier_fn=semantic_verifier_fn,
        node16_recovery_fn=node16_recovery_fn,
        node13_revalidator_fn=node13_revalidator_fn,
    )


# ── Node 18 Caching Builders ──────────────────────────────────────────────


def make_cache_auth(
    *,
    user_id: str = "guest",
    tenant_id: str = "dau",
    role: str = "guest",
    effective_permissions: Sequence[str] = ("public_read",),
    authorized_folders: Sequence[str] = ("academics", "policies"),
    programme_restrictions: Sequence[str] = (),
    entitlement_version: str = "v1",
    server_verified: bool = True,
    is_public_only: bool = True,
) -> AuthorizationContext:
    return AuthorizationContext(
        user_id=user_id,
        tenant_id=tenant_id,
        role=role,
        effective_permissions=frozenset(effective_permissions),
        authorized_folders=frozenset(authorized_folders),
        programme_restrictions=frozenset(programme_restrictions),
        entitlement_version=entitlement_version,
        server_verified=server_verified,
        is_public_only=is_public_only,
    )


def make_cache_ctx(
    standalone_query: str = "What is IE406 grading policy?",
    *,
    resolved_entities: Sequence[str] = ("IE406",),
    referenced_turn_digests: Sequence[str] = (),
    inherited_constraints: Sequence[tuple[str, str]] = (),
    academic_year: str | None = "2026-27",
    semester: str | None = "Autumn",
    admission_batch: str | None = None,
    programme: str | None = "B.Tech",
    course_offering: str | None = None,
    section: str | None = None,
    requested_attributes: Sequence[str] = ("grading",),
    exclusions: Sequence[str] = (),
    negations: Sequence[str] = (),
    quantifiers: Sequence[str] = (),
    comparison_targets: Sequence[str] = (),
    output_language: str = "en",
    output_format: str = "prose",
    completeness_required: bool = False,
    profile_scope_digest: str | None = None,
    resolved_date: str | None = None,
    timezone_name: str = "Asia/Kolkata",
    producer_bindings: Sequence[tuple[str, str]] = (),
    producer_evidence_versions: Sequence[str] = (),
    context_reliable: bool = True,
) -> ContextFingerprintInput:
    return ContextFingerprintInput(
        standalone_query=standalone_query,
        resolved_entities=tuple(resolved_entities),
        referenced_turn_digests=tuple(referenced_turn_digests),
        inherited_constraints=tuple(inherited_constraints),
        academic_year=academic_year,
        semester=semester,
        admission_batch=admission_batch,
        programme=programme,
        course_offering=course_offering,
        section=section,
        requested_attributes=tuple(requested_attributes),
        exclusions=tuple(exclusions),
        negations=tuple(negations),
        quantifiers=tuple(quantifiers),
        comparison_targets=tuple(comparison_targets),
        output_language=output_language,
        output_format=output_format,
        completeness_required=completeness_required,
        profile_scope_digest=profile_scope_digest,
        resolved_date=resolved_date,
        timezone_name=timezone_name,
        producer_bindings=tuple(producer_bindings),
        producer_evidence_versions=tuple(producer_evidence_versions),
        context_reliable=context_reliable,
    )


def make_cache_req(
    query: str = "What is IE406 grading policy?",
    *,
    request_id: str = "req_18",
    cache_layer: CacheLayer = CacheLayer.L6_FINAL_RESPONSE,
    operation: str = "answer",
    auth: AuthorizationContext | None = None,
    ctx: ContextFingerprintInput | None = None,
    elig: CacheEligibilityContext | None = None,
    requirement_id: str | None = None,
    allow_stale_fallback: bool = False,
    estimated_llm_calls_saved: int = 1,
    estimated_retrievals_saved: int = 1,
    estimated_tokens_saved: int = 500,
) -> CacheRequest:
    return CacheRequest(
        request_id=request_id,
        cache_layer=cache_layer,
        operation=operation,
        normalized_input=query,
        authorization=auth or make_cache_auth(),
        context_input=ctx or make_cache_ctx(query),
        eligibility_context=elig or CacheEligibilityContext(),
        requirement_id=requirement_id,
        allow_stale_fallback=allow_stale_fallback,
        estimated_llm_calls_saved=estimated_llm_calls_saved,
        estimated_retrievals_saved=estimated_retrievals_saved,
        estimated_tokens_saved=estimated_tokens_saved,
    )


def make_cache_engine(
    *,
    config: CacheConfig | None = None,
    backend: InMemoryCacheBackend | None = None,
    version_manager: VersionManager | None = None,
    live_auth_check=None,
    plan_revalidator=None,
) -> tuple[CacheEngine, InMemoryCacheBackend, VersionManager]:
    be = backend or InMemoryCacheBackend()
    vm = version_manager or VersionManager()
    eng = CacheEngine(
        config=config or CacheConfig(),
        backend=be,
        version_manager=vm,
        live_auth_check=live_auth_check,
        plan_revalidator=plan_revalidator,
    )
    return eng, be, vm
