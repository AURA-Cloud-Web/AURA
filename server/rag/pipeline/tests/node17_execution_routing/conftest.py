"""Shared factories and fixtures for Node 17 tests."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from pipeline.execution_routing import (
    AuthorizationScope,
    CalendarExecutor,
    CampusPulseExecutor,
    CompletenessStatus,
    EvidenceProvenance,
    EvidenceRecord,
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


def make_auth(
    *,
    user_id: str = "202301001",
    role: str = "student",
    authorized_folders: Sequence[str] = ("academics", "policies", "library"),
    allow_personal_data: bool = True,
    allow_calendar_write: bool = True,
    allow_campus_pulse_write: bool = True,
    target_user_id: Optional[str] = None,
    verified_by_server: bool = True,
) -> AuthorizationScope:
    return AuthorizationScope(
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


def make_unit(
    req_id: str = "r1",
    text: str = "Explain IE406 grading policy",
    *,
    parent_question_id: Optional[str] = None,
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
    target_user_id: Optional[str] = None,
    selected_folders: Sequence[str] = ("academics",),
    academic_year: Optional[str] = None,
    semester: Optional[str] = None,
    admission_batch: Optional[str] = None,
    programme: Optional[str] = None,
    required_attributes: Sequence[str] = (),
    negations: Sequence[str] = (),
    exclusions: Sequence[str] = (),
    comparison_targets: Sequence[str] = (),
    idempotency_key: Optional[str] = None,
    action_parameters: Optional[Dict[str, Any]] = None,
    dedup_key: Optional[str] = None,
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
    auth: Optional[AuthorizationScope] = None,
    budget: Optional[RequestBudget] = None,
    approval: Optional[TrustedPlanApproval] = None,
    omit_approval: bool = False,
    response_language: str = "en",
    output_format: str = "prose",
    prior_grounded_context: str = "",
    prior_grounded_authorized: bool = True,
) -> ExecutionInput:
    a = auth or make_auth()
    disps: List[RequirementDisposition] = [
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
