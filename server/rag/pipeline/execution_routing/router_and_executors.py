"""Stage 17.3: Deterministic Requirement Router, Typed Executor Registry, and Domain Executor Adapters."""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any, Protocol, runtime_checkable

from .idempotency_store import (
    IdempotencyAcquireResult,
    IdempotencyStatus,
    IdempotencyStore,
    IdempotencyStoreError,
    InMemoryIdempotencyStore,
)
from .schemas import (
    ApplicabilityStatus,
    CompletenessStatus,
    EvidenceProvenance,
    EvidenceRecord,
    EvidenceSupportStatus,
    ExecutionContext,
    ExecutionContract,
    ExecutionResult,
    ExecutionRoute,
    ExecutionSemantics,
    ExecutionStatus,
    ExecutionUnit,
    ExecutorCapabilities,
    GateCheckResult,
    SideEffectState,
)


@runtime_checkable
class RequirementExecutor(Protocol):
    """Common protocol for all AURA domain executors."""

    @property
    def capabilities(self) -> ExecutorCapabilities: ...

    async def execute(
        self,
        unit: ExecutionUnit,
        context: ExecutionContext,
    ) -> ExecutionResult: ...


class ExecutorRegistry:
    """Typed registry mapping ExecutionRoute -> RequirementExecutor with capability lookup."""

    def __init__(self) -> None:
        self._executors: dict[ExecutionRoute, RequirementExecutor] = {}

    def register(self, executor: RequirementExecutor) -> None:
        self._executors[executor.capabilities.route] = executor

    def get(self, route: ExecutionRoute) -> RequirementExecutor | None:
        return self._executors.get(route)

    def get_capabilities(self, route: ExecutionRoute) -> ExecutorCapabilities | None:
        ex = self._executors.get(route)
        return ex.capabilities if ex is not None else None

    def registered_routes(self) -> set[ExecutionRoute]:
        return set(self._executors.keys())


class DeterministicRequirementRouter:
    """Stage 17.3: 0-LLM deterministic router binding approved ExecutionUnits to registered executors.

    Never invokes an LLM, never falls back from personal -> public RAG,
    and never routes unsupported operations to public RAG.
    """

    def __init__(self, registry: ExecutorRegistry) -> None:
        self.registry = registry

    def route_units(
        self,
        contract: ExecutionContract,
        gate_result: GateCheckResult,
    ) -> tuple[list[ExecutionUnit], dict[str, ExecutionResult], float]:
        t0 = time.perf_counter()
        routed_units: list[ExecutionUnit] = []
        immediate_results: dict[str, ExecutionResult] = {}

        # Non-executable dispositions receive immediate explicit outcomes
        for disp in contract.non_executable_dispositions:
            immediate_results[disp.requirement_id] = ExecutionResult(
                requirement_id=disp.requirement_id,
                parent_question_id=disp.parent_question_id,
                route=disp.unit.route if disp.unit is not None else None,
                status=disp.initial_status,
                completeness=CompletenessStatus.NOT_APPLICABLE,
                side_effect_status=SideEffectState.NOT_APPLICABLE,
                user_notice=disp.reason,
            )

        # Gate-rejected units receive immediate controlled outcomes
        for unit in contract.executable_units:
            if unit.requirement_id in gate_result.rejected_units:
                st, reason = gate_result.rejected_units[unit.requirement_id]
                se_state = (
                    SideEffectState.AWAITING_CONFIRMATION
                    if st == ExecutionStatus.DEFERRED and "confirmation" in reason
                    else SideEffectState.NOT_STARTED
                )
                immediate_results[unit.requirement_id] = ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=unit.route,
                    status=st,
                    side_effect_status=se_state,
                    failure_refs=[reason],
                    user_notice=reason,
                )
                continue

            if unit.requirement_id not in gate_result.approved_unit_ids:
                immediate_results[unit.requirement_id] = ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=unit.route,
                    status=ExecutionStatus.BLOCKED,
                    failure_refs=["not_approved_by_integrity_gate"],
                )
                continue

            executor = self.registry.get(unit.route)
            if executor is None:
                immediate_results[unit.requirement_id] = ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=unit.route,
                    status=ExecutionStatus.FAILED,
                    failure_refs=[f"no_registered_executor:{unit.route.value}"],
                    user_notice="Requested service is not available.",
                )
                continue

            if unit.operation not in executor.capabilities.supported_operations:
                immediate_results[unit.requirement_id] = ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=unit.route,
                    status=ExecutionStatus.FAILED,
                    failure_refs=[f"unsupported_operation:{unit.operation}"],
                    user_notice="Requested operation is not supported by this service.",
                )
                continue

            routed_units.append(unit)

        latency_ms = (time.perf_counter() - t0) * 1000.0
        return routed_units, immediate_results, latency_ms


# ---------------------------------------------------------------------------
# Concrete Domain Executor Adapters (reusing existing AURA services)
# ---------------------------------------------------------------------------

def _normalize_doc_to_evidence(
    doc: dict[str, Any],
    *,
    requirement_id: str,
    idx: int,
    source_type: str = "kb_document",
    authorized: bool = True,
) -> EvidenceRecord:
    ev_id = str(doc.get("evidence_id") or doc.get("chunk_id") or f"ev_{requirement_id}_{idx}")
    prov = EvidenceProvenance(
        source_type=source_type,
        document_id=doc.get("document_id") or doc.get("doc_id"),
        chunk_id=doc.get("chunk_id"),
        title=str(doc.get("title") or doc.get("source") or doc.get("filename") or "AURA Document"),
        folder=doc.get("folder"),
        source_url=doc.get("source_url") if doc.get("url_verified") else None,
        url_verified=bool(doc.get("url_verified", False)),
        policy_version=doc.get("policy_version"),
        authority_rank=int(doc.get("authority_rank", 1)),
        effective_from=doc.get("effective_from"),
        effective_until=doc.get("effective_until"),
        supersedes_id=doc.get("supersedes_id"),
    )
    return EvidenceRecord(
        evidence_id=ev_id,
        requirement_id=requirement_id,
        content=str(doc.get("content") or doc.get("text") or ""),
        source_type=source_type,
        provenance=prov,
        entity_refs=list(doc.get("entity_refs") or []),
        supported_attributes=list(doc.get("supported_attributes") or []),
        academic_year=doc.get("academic_year"),
        semester=doc.get("semester"),
        admission_batch=doc.get("admission_batch"),
        applicable_programmes=list(doc.get("applicable_programmes") or []),
        curriculum_version=doc.get("curriculum_version"),
        applicability_status=ApplicabilityStatus.UNKNOWN,
        support_status=EvidenceSupportStatus.UNVERIFIABLE,
        authorized_at_runtime=authorized,
    )


def _coerce_idempotency_store(
    store: IdempotencyStore | dict[str, ExecutionResult] | None,
) -> IdempotencyStore:
    if store is None:
        return InMemoryIdempotencyStore()
    if isinstance(store, dict):
        return InMemoryIdempotencyStore(legacy_records=store)
    if isinstance(store, IdempotencyStore):
        return store
    raise TypeError(f"Unsupported idempotency_store type: {type(store).__name__}")


async def _store_acquire(
    store: IdempotencyStore,
    *,
    user_id: str,
    route: ExecutionRoute,
    operation: str,
    idempotency_key: str,
) -> IdempotencyAcquireResult:
    if isinstance(store, InMemoryIdempotencyStore):
        return store.acquire_or_get(
            user_id=user_id,
            route=route,
            operation=operation,
            idempotency_key=idempotency_key,
        )
    return await asyncio.to_thread(
        store.acquire_or_get,
        user_id=user_id,
        route=route,
        operation=operation,
        idempotency_key=idempotency_key,
    )


async def _store_complete(
    store: IdempotencyStore,
    *,
    user_id: str,
    route: ExecutionRoute,
    operation: str,
    idempotency_key: str,
    owner_token: str,
    result: ExecutionResult,
) -> bool:
    if isinstance(store, InMemoryIdempotencyStore):
        return store.complete(
            user_id=user_id,
            route=route,
            operation=operation,
            idempotency_key=idempotency_key,
            owner_token=owner_token,
            result=result,
        )
    return await asyncio.to_thread(
        store.complete,
        user_id=user_id,
        route=route,
        operation=operation,
        idempotency_key=idempotency_key,
        owner_token=owner_token,
        result=result,
    )


async def _store_release(
    store: IdempotencyStore,
    *,
    user_id: str,
    route: ExecutionRoute,
    operation: str,
    idempotency_key: str,
    owner_token: str,
) -> bool:
    if isinstance(store, InMemoryIdempotencyStore):
        return store.release(
            user_id=user_id,
            route=route,
            operation=operation,
            idempotency_key=idempotency_key,
            owner_token=owner_token,
        )
    return await asyncio.to_thread(
        store.release,
        user_id=user_id,
        route=route,
        operation=operation,
        idempotency_key=idempotency_key,
        owner_token=owner_token,
    )


def _build_replayed_result(
    existing: ExecutionResult,
    *,
    unit: ExecutionUnit,
    route: ExecutionRoute,
    latency_ms: float,
    success_notice: str,
    uncertain_notice: str,
) -> ExecutionResult:
    cloned_records = [replace(ev, requirement_id=unit.requirement_id) for ev in existing.evidence_records]
    if existing.status == ExecutionStatus.EXECUTION_UNCERTAIN:
        se_state = (
            existing.side_effect_status
            if existing.side_effect_status != SideEffectState.NOT_APPLICABLE
            else SideEffectState.UNKNOWN_OUTCOME
        )
        return ExecutionResult(
            requirement_id=unit.requirement_id,
            parent_question_id=unit.parent_question_id,
            route=route,
            status=ExecutionStatus.EXECUTION_UNCERTAIN,
            structured_data=existing.structured_data,
            evidence_records=cloned_records,
            evidence_refs=[e.evidence_id for e in cloned_records],
            produced_bindings=dict(existing.produced_bindings),
            completeness=existing.completeness,
            side_effect_status=se_state,
            failure_refs=list(existing.failure_refs) or ["duplicate_uncertain_write_blocked"],
            external_reference_id=existing.external_reference_id,
            user_notice=existing.user_notice or uncertain_notice,
            latency_ms=latency_ms,
        )
    return ExecutionResult(
        requirement_id=unit.requirement_id,
        parent_question_id=unit.parent_question_id,
        route=route,
        status=existing.status,
        structured_data=existing.structured_data,
        evidence_records=cloned_records,
        evidence_refs=[e.evidence_id for e in cloned_records],
        produced_bindings=dict(existing.produced_bindings),
        completeness=existing.completeness,
        side_effect_status=existing.side_effect_status,
        external_reference_id=existing.external_reference_id,
        user_notice=success_notice,
        latency_ms=latency_ms,
    )


class PublicRAGExecutor:
    """Adapter around existing AURA RetrievalPipeline / planned retrieval."""

    def __init__(
        self,
        retriever_fn: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self._retriever_fn = retriever_fn

    @property
    def capabilities(self) -> ExecutorCapabilities:
        return ExecutorCapabilities(
            route=ExecutionRoute.PUBLIC_RAG,
            supported_operations=frozenset({"query", "retrieve", "enumerate", "compare"}),
            supports_writes=False,
            requires_auth=False,
            supports_dependency_bindings=True,
            supports_idempotency=False,
            supports_cancellation=True,
            retry_safe_reads=True,
            supports_structured_output=True,
            supports_authoritative_enumeration=True,
        )

    async def execute(self, unit: ExecutionUnit, context: ExecutionContext) -> ExecutionResult:
        t0 = time.perf_counter()
        if self._retriever_fn is None:
            return ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.PUBLIC_RAG,
                status=ExecutionStatus.FAILED,
                failure_refs=["public_rag_retriever_not_configured"],
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # Enforce authorized folders at the data-access boundary
        auth_folders = context.authorization_scope.authorized_folders
        folders = list(unit.selected_folders)
        if auth_folders:
            folders = [f for f in folders if f in auth_folders]

        if inspect.iscoroutinefunction(self._retriever_fn):
            raw = await self._retriever_fn(
                unit=unit,
                folders=folders,
                bindings=context.resolved_bindings,
            )
        else:
            raw = await asyncio.to_thread(
                self._retriever_fn,
                unit=unit,
                folders=folders,
                bindings=context.resolved_bindings,
            )
        docs = list((raw or {}).get("documents") or [])
        produced = dict((raw or {}).get("produced_bindings") or {})
        authoritative_enum = bool((raw or {}).get("authoritative_enumeration", False))

        evidence_records: list[EvidenceRecord] = []
        for idx, d in enumerate(docs):
            doc_folder = d.get("folder")
            is_auth = (not auth_folders) or (doc_folder is None) or (doc_folder in auth_folders)
            if not is_auth:
                continue  # Defense-in-depth: drop unauthorized document at executor boundary
            evidence_records.append(
                _normalize_doc_to_evidence(
                    d,
                    requirement_id=unit.requirement_id,
                    idx=idx,
                    source_type="kb_document",
                    authorized=True,
                )
            )

        if unit.completeness_required:
            completeness = (
                CompletenessStatus.VERIFIED_COMPLETE
                if (authoritative_enum and len(evidence_records) > 0)
                else (CompletenessStatus.BEST_EFFORT if evidence_records else CompletenessStatus.INCOMPLETE)
            )
        else:
            completeness = CompletenessStatus.NOT_APPLICABLE

        status = ExecutionStatus.SUCCESS if evidence_records else ExecutionStatus.NO_EVIDENCE
        return ExecutionResult(
            requirement_id=unit.requirement_id,
            parent_question_id=unit.parent_question_id,
            route=ExecutionRoute.PUBLIC_RAG,
            status=status,
            structured_data=(raw or {}).get("structured_data"),
            evidence_records=evidence_records,
            evidence_refs=[e.evidence_id for e in evidence_records],
            produced_bindings=produced,
            completeness=completeness,
            side_effect_status=SideEffectState.NOT_APPLICABLE,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )


class PersonalDataExecutor:
    """Adapter around authenticated personal-data services (minimum-field projection)."""

    def __init__(self, fetch_fn: Callable[..., dict[str, Any]] | None = None) -> None:
        self._fetch_fn = fetch_fn

    @property
    def capabilities(self) -> ExecutorCapabilities:
        return ExecutorCapabilities(
            route=ExecutionRoute.PERSONAL_DATA,
            supported_operations=frozenset({"query", "read_profile", "read_grades", "read_attendance"}),
            supports_writes=False,
            requires_auth=True,
            supports_dependency_bindings=True,
            supports_cancellation=True,
            retry_safe_reads=True,
            supports_structured_output=True,
        )

    async def execute(self, unit: ExecutionUnit, context: ExecutionContext) -> ExecutionResult:
        t0 = time.perf_counter()
        auth = context.authorization_scope
        target_uid = unit.target_user_id or auth.user_id
        if target_uid != auth.user_id and auth.role != "admin":
            return ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.PERSONAL_DATA,
                status=ExecutionStatus.BLOCKED,
                failure_refs=["personal_data_ownership_violation"],
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if self._fetch_fn is None:
            return ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.PERSONAL_DATA,
                status=ExecutionStatus.FAILED,
                failure_refs=["personal_data_service_unavailable"],
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        data = await asyncio.to_thread(
            self._fetch_fn,
            user_id=target_uid,
            required_attributes=unit.required_attributes,
            unit=unit,
        )
        if not data:
            return ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.PERSONAL_DATA,
                status=ExecutionStatus.NO_EVIDENCE,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # Minimum-field projection when required_attributes are explicitly specified
        projected = (
            {k: v for k, v in data.items() if k in unit.required_attributes or k in ("summary", "record_id")}
            if unit.required_attributes
            else dict(data)
        )
        ev = EvidenceRecord(
            evidence_id=f"ev_personal_{unit.requirement_id}",
            requirement_id=unit.requirement_id,
            content=str(projected.get("summary") or projected),
            source_type="structured_record",
            provenance=EvidenceProvenance(
                source_type="structured_record",
                title="Verified Personal Academic Record",
                authority_rank=5,
            ),
            entity_refs=list(unit.entity_refs) or [target_uid],
            supported_attributes=list(projected.keys()),
            applicability_status=ApplicabilityStatus.APPLICABLE,
            support_status=EvidenceSupportStatus.SUPPORTED,
            authorized_at_runtime=True,
        )
        return ExecutionResult(
            requirement_id=unit.requirement_id,
            parent_question_id=unit.parent_question_id,
            route=ExecutionRoute.PERSONAL_DATA,
            status=ExecutionStatus.SUCCESS,
            structured_data=projected,
            evidence_records=[ev],
            evidence_refs=[ev.evidence_id],
            produced_bindings=dict(projected.get("bindings") or {}),
            completeness=CompletenessStatus.VERIFIED_COMPLETE,
            side_effect_status=SideEffectState.NOT_APPLICABLE,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )


class TimetableExecutor:
    """Adapter around existing AURA TimetableAgent / timetable service with injectable idempotency store."""

    def __init__(
        self,
        timetable_fn: Callable[..., dict[str, Any]] | None = None,
        idempotency_store: IdempotencyStore | dict[str, ExecutionResult] | None = None,
    ) -> None:
        self._timetable_fn = timetable_fn
        self._idempotency_store = _coerce_idempotency_store(idempotency_store)
        self.duplicate_actions_prevented = 0

    @property
    def capabilities(self) -> ExecutorCapabilities:
        return ExecutorCapabilities(
            route=ExecutionRoute.TIMETABLE,
            supported_operations=frozenset({"query", "read_timetable", "check_slots"}),
            supports_writes=False,
            requires_auth=True,
            supports_dependency_bindings=True,
            supports_idempotency=True,
            supports_cancellation=True,
            retry_safe_reads=True,
            supports_structured_output=True,
        )

    async def execute(self, unit: ExecutionUnit, context: ExecutionContext) -> ExecutionResult:
        t0 = time.perf_counter()
        auth = context.authorization_scope
        target_uid = unit.target_user_id or auth.user_id
        if target_uid != auth.user_id and auth.role != "admin":
            return ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.TIMETABLE,
                status=ExecutionStatus.BLOCKED,
                failure_refs=["timetable_ownership_violation"],
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        is_write = unit.execution_semantics != ExecutionSemantics.READ_ONLY
        if is_write and not unit.confirmed_by_user:
            return ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.TIMETABLE,
                status=ExecutionStatus.DEFERRED,
                side_effect_status=SideEffectState.AWAITING_CONFIRMATION,
                user_notice="Explicit confirmation is required before modifying your timetable.",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        idem_key = unit.idempotency_key
        owner_token: str | None = None
        lease_settled = False
        if idem_key:
            try:
                acquired = await _store_acquire(
                    self._idempotency_store,
                    user_id=auth.user_id,
                    route=ExecutionRoute.TIMETABLE,
                    operation=unit.operation,
                    idempotency_key=idem_key,
                )
            except IdempotencyStoreError:
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.TIMETABLE,
                    status=ExecutionStatus.FAILED,
                    side_effect_status=SideEffectState.NOT_STARTED if is_write else SideEffectState.NOT_APPLICABLE,
                    failure_refs=["idempotency_store_unavailable"],
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
            if acquired.status == IdempotencyStatus.COMPLETED and acquired.result is not None:
                self.duplicate_actions_prevented += 1
                return _build_replayed_result(
                    acquired.result,
                    unit=unit,
                    route=ExecutionRoute.TIMETABLE,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                    success_notice="Timetable action already processed for this idempotency key; duplicate execution prevented.",
                    uncertain_notice="Timetable action outcome could not be confirmed previously; duplicate retry prevented.",
                )
            if acquired.status == IdempotencyStatus.IN_PROGRESS:
                self.duplicate_actions_prevented += 1
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.TIMETABLE,
                    status=ExecutionStatus.EXECUTION_UNCERTAIN,
                    side_effect_status=SideEffectState.IN_PROGRESS,
                    failure_refs=["duplicate_concurrent_write_in_flight"],
                    user_notice="Timetable operation is already in progress for this idempotency key.",
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
            owner_token = acquired.owner_token

        try:
            if self._timetable_fn is None:
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.TIMETABLE,
                    status=ExecutionStatus.FAILED,
                    side_effect_status=SideEffectState.CONFIRMED_FAILURE if is_write else SideEffectState.NOT_APPLICABLE,
                    failure_refs=["timetable_service_unavailable"],
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )

            try:
                res = await asyncio.to_thread(
                    self._timetable_fn,
                    user_id=context.authorization_scope.user_id,
                    unit=unit,
                    bindings=context.resolved_bindings,
                )
            except TimeoutError:
                uncertain_out = ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.TIMETABLE,
                    status=ExecutionStatus.EXECUTION_UNCERTAIN if is_write else ExecutionStatus.FAILED,
                    side_effect_status=SideEffectState.UNKNOWN_OUTCOME if is_write else SideEffectState.NOT_APPLICABLE,
                    failure_refs=["timetable_timeout_uncertain" if is_write else "timetable_read_timeout"],
                    user_notice=(
                        "The timetable request timed out and its outcome could not be confirmed; no automatic retry was performed."
                        if is_write
                        else "The timetable service timed out."
                    ),
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
                if is_write and idem_key and owner_token is not None:
                    try:
                        await _store_complete(
                            self._idempotency_store,
                            user_id=auth.user_id,
                            route=ExecutionRoute.TIMETABLE,
                            operation=unit.operation,
                            idempotency_key=idem_key,
                            owner_token=owner_token,
                            result=uncertain_out,
                        )
                        lease_settled = True
                    except IdempotencyStoreError:
                        lease_settled = True
                return uncertain_out

            if not res:
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.TIMETABLE,
                    status=ExecutionStatus.NO_EVIDENCE,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )

            if res.get("uncertain"):
                uncertain_out = ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.TIMETABLE,
                    status=ExecutionStatus.EXECUTION_UNCERTAIN,
                    side_effect_status=SideEffectState.UNKNOWN_OUTCOME,
                    failure_refs=["timetable_uncertain_outcome"],
                    user_notice="The timetable operation outcome could not be confirmed.",
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
                if idem_key and owner_token is not None:
                    try:
                        await _store_complete(
                            self._idempotency_store,
                            user_id=auth.user_id,
                            route=ExecutionRoute.TIMETABLE,
                            operation=unit.operation,
                            idempotency_key=idem_key,
                            owner_token=owner_token,
                            result=uncertain_out,
                        )
                        lease_settled = True
                    except IdempotencyStoreError:
                        lease_settled = True
                return uncertain_out

            ev = EvidenceRecord(
                evidence_id=f"ev_timetable_{unit.requirement_id}",
                requirement_id=unit.requirement_id,
                content=str(res.get("rendered_table") or res.get("slots") or res),
                source_type="tool_result",
                provenance=EvidenceProvenance(
                    source_type="tool_result",
                    title="Verified Student Timetable",
                    authority_rank=5,
                ),
                entity_refs=list(unit.entity_refs) or [context.authorization_scope.user_id],
                supported_attributes=["timetable", "schedule", "slots"],
                academic_year=unit.academic_year,
                semester=unit.semester,
                applicability_status=ApplicabilityStatus.APPLICABLE,
                support_status=EvidenceSupportStatus.SUPPORTED,
                authorized_at_runtime=True,
            )
            out = ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.TIMETABLE,
                status=ExecutionStatus.SUCCESS,
                structured_data=dict(res),
                evidence_records=[ev],
                evidence_refs=[ev.evidence_id],
                completeness=CompletenessStatus.VERIFIED_COMPLETE,
                side_effect_status=SideEffectState.CONFIRMED_SUCCESS if is_write else SideEffectState.NOT_APPLICABLE,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
            if idem_key and owner_token is not None:
                try:
                    await _store_complete(
                        self._idempotency_store,
                        user_id=auth.user_id,
                        route=ExecutionRoute.TIMETABLE,
                        operation=unit.operation,
                        idempotency_key=idem_key,
                        owner_token=owner_token,
                        result=out,
                    )
                    lease_settled = True
                except IdempotencyStoreError:
                    lease_settled = True
                    if is_write:
                        return ExecutionResult(
                            requirement_id=unit.requirement_id,
                            parent_question_id=unit.parent_question_id,
                            route=ExecutionRoute.TIMETABLE,
                            status=ExecutionStatus.EXECUTION_UNCERTAIN,
                            side_effect_status=SideEffectState.UNKNOWN_OUTCOME,
                            failure_refs=["idempotency_store_commit_failed"],
                            user_notice="The timetable action outcome could not be durably recorded.",
                            latency_ms=(time.perf_counter() - t0) * 1000.0,
                        )
            return out
        finally:
            if idem_key and owner_token is not None and not lease_settled:
                try:
                    await _store_release(
                        self._idempotency_store,
                        user_id=auth.user_id,
                        route=ExecutionRoute.TIMETABLE,
                        operation=unit.operation,
                        idempotency_key=idem_key,
                        owner_token=owner_token,
                    )
                except IdempotencyStoreError:
                    pass


class CalendarExecutor:
    """Adapter around Google Calendar services with idempotency & side-effect safety."""

    def __init__(
        self,
        calendar_fn: Callable[..., dict[str, Any]] | None = None,
        idempotency_store: IdempotencyStore | dict[str, ExecutionResult] | None = None,
    ) -> None:
        self._calendar_fn = calendar_fn
        self._idempotency_store = _coerce_idempotency_store(idempotency_store)
        self.duplicate_actions_prevented = 0

    @property
    def capabilities(self) -> ExecutorCapabilities:
        return ExecutorCapabilities(
            route=ExecutionRoute.CALENDAR,
            supported_operations=frozenset({"query", "list_events", "create_event", "update_event", "delete_event"}),
            supports_writes=True,
            requires_auth=True,
            requires_confirmation_for_writes=True,
            supports_dependency_bindings=True,
            supports_idempotency=True,
            supports_cancellation=True,
            retry_safe_reads=True,
            supports_structured_output=True,
        )

    async def execute(self, unit: ExecutionUnit, context: ExecutionContext) -> ExecutionResult:
        t0 = time.perf_counter()
        auth = context.authorization_scope
        target_uid = unit.target_user_id or auth.user_id
        if target_uid != auth.user_id and auth.role != "admin":
            return ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.CALENDAR,
                status=ExecutionStatus.BLOCKED,
                side_effect_status=SideEffectState.NOT_STARTED,
                failure_refs=["calendar_ownership_violation"],
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
        is_write = unit.operation in ("create_event", "update_event", "delete_event") or (
            unit.execution_semantics != ExecutionSemantics.READ_ONLY
        )

        if is_write and not unit.confirmed_by_user:
            return ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.CALENDAR,
                status=ExecutionStatus.DEFERRED,
                side_effect_status=SideEffectState.AWAITING_CONFIRMATION,
                user_notice="Explicit user confirmation is required before modifying your calendar.",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        raw_idem_key = unit.idempotency_key
        owner_token: str | None = None
        lease_settled = False
        if is_write and raw_idem_key:
            try:
                acquired = await _store_acquire(
                    self._idempotency_store,
                    user_id=auth.user_id,
                    route=ExecutionRoute.CALENDAR,
                    operation=unit.operation,
                    idempotency_key=raw_idem_key,
                )
            except IdempotencyStoreError:
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.CALENDAR,
                    status=ExecutionStatus.FAILED,
                    side_effect_status=SideEffectState.NOT_STARTED,
                    failure_refs=["idempotency_store_unavailable"],
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
            if acquired.status == IdempotencyStatus.COMPLETED and acquired.result is not None:
                self.duplicate_actions_prevented += 1
                return _build_replayed_result(
                    acquired.result,
                    unit=unit,
                    route=ExecutionRoute.CALENDAR,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                    success_notice="Action already processed for this idempotency key; duplicate write prevented.",
                    uncertain_notice="The previous calendar request timed out with uncertain outcome; duplicate retry prevented.",
                )
            if acquired.status == IdempotencyStatus.IN_PROGRESS:
                self.duplicate_actions_prevented += 1
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.CALENDAR,
                    status=ExecutionStatus.EXECUTION_UNCERTAIN,
                    side_effect_status=SideEffectState.IN_PROGRESS,
                    failure_refs=["duplicate_concurrent_write_in_flight"],
                    user_notice="Action is already in progress for this idempotency key; duplicate concurrent write prevented.",
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
            owner_token = acquired.owner_token

        try:
            if self._calendar_fn is None:
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.CALENDAR,
                    status=ExecutionStatus.FAILED,
                    side_effect_status=SideEffectState.CONFIRMED_FAILURE if is_write else SideEffectState.NOT_APPLICABLE,
                    failure_refs=["calendar_service_unavailable"],
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )

            try:
                res = await asyncio.to_thread(
                    self._calendar_fn,
                    user_id=context.authorization_scope.user_id,
                    unit=unit,
                    bindings=context.resolved_bindings,
                )
            except TimeoutError:
                # Never claim success or failure on post-dispatch write timeout
                uncertain_out = ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.CALENDAR,
                    status=ExecutionStatus.EXECUTION_UNCERTAIN if is_write else ExecutionStatus.FAILED,
                    side_effect_status=SideEffectState.UNKNOWN_OUTCOME if is_write else SideEffectState.NOT_APPLICABLE,
                    failure_refs=["calendar_timeout_uncertain" if is_write else "calendar_read_timeout"],
                    user_notice=(
                        "The calendar request timed out and its outcome could not be confirmed; no automatic retry was performed."
                        if is_write
                        else "The calendar service timed out."
                    ),
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
                if is_write and raw_idem_key and owner_token is not None:
                    try:
                        await _store_complete(
                            self._idempotency_store,
                            user_id=auth.user_id,
                            route=ExecutionRoute.CALENDAR,
                            operation=unit.operation,
                            idempotency_key=raw_idem_key,
                            owner_token=owner_token,
                            result=uncertain_out,
                        )
                        lease_settled = True
                    except IdempotencyStoreError:
                        lease_settled = True
                return uncertain_out
            except Exception as exc:  # noqa: BLE001
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.CALENDAR,
                    status=ExecutionStatus.FAILED,
                    side_effect_status=SideEffectState.CONFIRMED_FAILURE if is_write else SideEffectState.NOT_APPLICABLE,
                    failure_refs=[f"calendar_error:{type(exc).__name__}"],
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )

            if res.get("uncertain"):
                uncertain_out = ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.CALENDAR,
                    status=ExecutionStatus.EXECUTION_UNCERTAIN,
                    side_effect_status=SideEffectState.UNKNOWN_OUTCOME,
                    failure_refs=["calendar_uncertain_outcome"],
                    user_notice="The calendar update outcome could not be confirmed.",
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
                if is_write and raw_idem_key and owner_token is not None:
                    try:
                        await _store_complete(
                            self._idempotency_store,
                            user_id=auth.user_id,
                            route=ExecutionRoute.CALENDAR,
                            operation=unit.operation,
                            idempotency_key=raw_idem_key,
                            owner_token=owner_token,
                            result=uncertain_out,
                        )
                        lease_settled = True
                    except IdempotencyStoreError:
                        lease_settled = True
                return uncertain_out

            se_state = SideEffectState.CONFIRMED_SUCCESS if is_write else SideEffectState.NOT_APPLICABLE
            ext_id = res.get("event_id") or res.get("external_reference_id")
            ev = EvidenceRecord(
                evidence_id=f"ev_calendar_{unit.requirement_id}",
                requirement_id=unit.requirement_id,
                content=str(res.get("summary") or res),
                source_type="tool_result",
                provenance=EvidenceProvenance(
                    source_type="tool_result",
                    title="Google Calendar Authoritative Result",
                    authority_rank=5,
                ),
                entity_refs=list(unit.entity_refs),
                supported_attributes=["calendar", unit.operation],
                applicability_status=ApplicabilityStatus.APPLICABLE,
                support_status=EvidenceSupportStatus.SUPPORTED,
                authorized_at_runtime=True,
            )
            out = ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.CALENDAR,
                status=ExecutionStatus.SUCCESS,
                structured_data=dict(res),
                evidence_records=[ev],
                evidence_refs=[ev.evidence_id],
                side_effect_status=se_state,
                external_reference_id=ext_id,
                completeness=CompletenessStatus.VERIFIED_COMPLETE,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
            if is_write and raw_idem_key and owner_token is not None:
                try:
                    await _store_complete(
                        self._idempotency_store,
                        user_id=auth.user_id,
                        route=ExecutionRoute.CALENDAR,
                        operation=unit.operation,
                        idempotency_key=raw_idem_key,
                        owner_token=owner_token,
                        result=out,
                    )
                    lease_settled = True
                except IdempotencyStoreError:
                    lease_settled = True
                    return ExecutionResult(
                        requirement_id=unit.requirement_id,
                        parent_question_id=unit.parent_question_id,
                        route=ExecutionRoute.CALENDAR,
                        status=ExecutionStatus.EXECUTION_UNCERTAIN,
                        side_effect_status=SideEffectState.UNKNOWN_OUTCOME,
                        external_reference_id=ext_id,
                        failure_refs=["idempotency_store_commit_failed"],
                        user_notice="The calendar update outcome could not be durably recorded.",
                        latency_ms=(time.perf_counter() - t0) * 1000.0,
                    )
            return out
        finally:
            if is_write and raw_idem_key and owner_token is not None and not lease_settled:
                try:
                    await _store_release(
                        self._idempotency_store,
                        user_id=auth.user_id,
                        route=ExecutionRoute.CALENDAR,
                        operation=unit.operation,
                        idempotency_key=raw_idem_key,
                        owner_token=owner_token,
                    )
                except IdempotencyStoreError:
                    pass


class CampusPulseExecutor:
    """Adapter around existing AURA Campus Pulse feedback & ranking services with idempotency safety."""

    def __init__(
        self,
        pulse_fn: Callable[..., dict[str, Any]] | None = None,
        idempotency_store: IdempotencyStore | dict[str, ExecutionResult] | None = None,
    ) -> None:
        self._pulse_fn = pulse_fn
        self._idempotency_store = _coerce_idempotency_store(idempotency_store)
        self.duplicate_actions_prevented = 0

    @property
    def capabilities(self) -> ExecutorCapabilities:
        return ExecutorCapabilities(
            route=ExecutionRoute.CAMPUS_PULSE,
            supported_operations=frozenset({"query", "rankings", "submit_feedback"}),
            supports_writes=True,
            requires_auth=True,
            requires_confirmation_for_writes=True,
            supports_dependency_bindings=True,
            supports_idempotency=True,
            supports_cancellation=True,
            retry_safe_reads=True,
            supports_structured_output=True,
        )

    async def execute(self, unit: ExecutionUnit, context: ExecutionContext) -> ExecutionResult:
        t0 = time.perf_counter()
        auth = context.authorization_scope
        target_uid = unit.target_user_id or auth.user_id
        if target_uid != auth.user_id and auth.role != "admin":
            return ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.CAMPUS_PULSE,
                status=ExecutionStatus.BLOCKED,
                side_effect_status=SideEffectState.NOT_STARTED,
                failure_refs=["campus_pulse_ownership_violation"],
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
        is_write = unit.operation == "submit_feedback" or unit.execution_semantics != ExecutionSemantics.READ_ONLY
        if is_write and not unit.confirmed_by_user:
            return ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.CAMPUS_PULSE,
                status=ExecutionStatus.DEFERRED,
                side_effect_status=SideEffectState.AWAITING_CONFIRMATION,
                user_notice="Explicit confirmation is required before submitting Campus Pulse feedback.",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        raw_idem_key = unit.idempotency_key
        owner_token: str | None = None
        lease_settled = False
        if is_write and raw_idem_key:
            try:
                acquired = await _store_acquire(
                    self._idempotency_store,
                    user_id=auth.user_id,
                    route=ExecutionRoute.CAMPUS_PULSE,
                    operation=unit.operation,
                    idempotency_key=raw_idem_key,
                )
            except IdempotencyStoreError:
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.CAMPUS_PULSE,
                    status=ExecutionStatus.FAILED,
                    side_effect_status=SideEffectState.NOT_STARTED,
                    failure_refs=["idempotency_store_unavailable"],
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
            if acquired.status == IdempotencyStatus.COMPLETED and acquired.result is not None:
                self.duplicate_actions_prevented += 1
                return _build_replayed_result(
                    acquired.result,
                    unit=unit,
                    route=ExecutionRoute.CAMPUS_PULSE,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                    success_notice="Feedback already processed for this idempotency key; duplicate submission prevented.",
                    uncertain_notice="The previous Campus Pulse submission timed out with uncertain outcome; duplicate retry prevented.",
                )
            if acquired.status == IdempotencyStatus.IN_PROGRESS:
                self.duplicate_actions_prevented += 1
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.CAMPUS_PULSE,
                    status=ExecutionStatus.EXECUTION_UNCERTAIN,
                    side_effect_status=SideEffectState.IN_PROGRESS,
                    failure_refs=["duplicate_concurrent_write_in_flight"],
                    user_notice="Feedback submission is already in progress; duplicate concurrent write prevented.",
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
            owner_token = acquired.owner_token

        try:
            if self._pulse_fn is None:
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.CAMPUS_PULSE,
                    status=ExecutionStatus.FAILED,
                    side_effect_status=SideEffectState.CONFIRMED_FAILURE if is_write else SideEffectState.NOT_APPLICABLE,
                    failure_refs=["campus_pulse_service_unavailable"],
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
            try:
                res = await asyncio.to_thread(
                    self._pulse_fn,
                    user_id=auth.user_id,
                    unit=unit,
                    bindings=context.resolved_bindings,
                )
            except TimeoutError:
                uncertain_out = ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.CAMPUS_PULSE,
                    status=ExecutionStatus.EXECUTION_UNCERTAIN if is_write else ExecutionStatus.FAILED,
                    side_effect_status=SideEffectState.UNKNOWN_OUTCOME if is_write else SideEffectState.NOT_APPLICABLE,
                    failure_refs=["campus_pulse_timeout_uncertain" if is_write else "campus_pulse_read_timeout"],
                    user_notice=(
                        "The Campus Pulse submission timed out and its outcome could not be confirmed; no automatic retry was performed."
                        if is_write
                        else "The Campus Pulse service timed out."
                    ),
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
                if is_write and raw_idem_key and owner_token is not None:
                    try:
                        await _store_complete(
                            self._idempotency_store,
                            user_id=auth.user_id,
                            route=ExecutionRoute.CAMPUS_PULSE,
                            operation=unit.operation,
                            idempotency_key=raw_idem_key,
                            owner_token=owner_token,
                            result=uncertain_out,
                        )
                        lease_settled = True
                    except IdempotencyStoreError:
                        lease_settled = True
                return uncertain_out
            except Exception as exc:  # noqa: BLE001
                return ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.CAMPUS_PULSE,
                    status=ExecutionStatus.FAILED,
                    side_effect_status=SideEffectState.CONFIRMED_FAILURE if is_write else SideEffectState.NOT_APPLICABLE,
                    failure_refs=[f"campus_pulse_error:{type(exc).__name__}"],
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )

            if res.get("uncertain"):
                uncertain_out = ExecutionResult(
                    requirement_id=unit.requirement_id,
                    parent_question_id=unit.parent_question_id,
                    route=ExecutionRoute.CAMPUS_PULSE,
                    status=ExecutionStatus.EXECUTION_UNCERTAIN,
                    side_effect_status=SideEffectState.UNKNOWN_OUTCOME,
                    failure_refs=["campus_pulse_uncertain_outcome"],
                    user_notice="The Campus Pulse submission outcome could not be confirmed.",
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )
                if is_write and raw_idem_key and owner_token is not None:
                    try:
                        await _store_complete(
                            self._idempotency_store,
                            user_id=auth.user_id,
                            route=ExecutionRoute.CAMPUS_PULSE,
                            operation=unit.operation,
                            idempotency_key=raw_idem_key,
                            owner_token=owner_token,
                            result=uncertain_out,
                        )
                        lease_settled = True
                    except IdempotencyStoreError:
                        lease_settled = True
                return uncertain_out

            ev = EvidenceRecord(
                evidence_id=f"ev_pulse_{unit.requirement_id}",
                requirement_id=unit.requirement_id,
                content=str(res.get("summary") or res),
                source_type="tool_result",
                provenance=EvidenceProvenance(
                    source_type="tool_result",
                    title="Campus Pulse Authoritative Service",
                    authority_rank=4,
                ),
                entity_refs=list(unit.entity_refs),
                supported_attributes=["campus_pulse", unit.operation],
                applicability_status=ApplicabilityStatus.APPLICABLE,
                support_status=EvidenceSupportStatus.SUPPORTED,
                authorized_at_runtime=True,
            )
            out = ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.CAMPUS_PULSE,
                status=ExecutionStatus.SUCCESS,
                structured_data=dict(res),
                evidence_records=[ev],
                evidence_refs=[ev.evidence_id],
                side_effect_status=SideEffectState.CONFIRMED_SUCCESS if is_write else SideEffectState.NOT_APPLICABLE,
                external_reference_id=res.get("feedback_id"),
                completeness=CompletenessStatus.VERIFIED_COMPLETE,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
            if is_write and raw_idem_key and owner_token is not None:
                try:
                    await _store_complete(
                        self._idempotency_store,
                        user_id=auth.user_id,
                        route=ExecutionRoute.CAMPUS_PULSE,
                        operation=unit.operation,
                        idempotency_key=raw_idem_key,
                        owner_token=owner_token,
                        result=out,
                    )
                    lease_settled = True
                except IdempotencyStoreError:
                    lease_settled = True
                    return ExecutionResult(
                        requirement_id=unit.requirement_id,
                        parent_question_id=unit.parent_question_id,
                        route=ExecutionRoute.CAMPUS_PULSE,
                        status=ExecutionStatus.EXECUTION_UNCERTAIN,
                        side_effect_status=SideEffectState.UNKNOWN_OUTCOME,
                        external_reference_id=res.get("feedback_id"),
                        failure_refs=["idempotency_store_commit_failed"],
                        user_notice="The Campus Pulse submission outcome could not be durably recorded.",
                        latency_ms=(time.perf_counter() - t0) * 1000.0,
                    )
            return out
        finally:
            if is_write and raw_idem_key and owner_token is not None and not lease_settled:
                try:
                    await _store_release(
                        self._idempotency_store,
                        user_id=auth.user_id,
                        route=ExecutionRoute.CAMPUS_PULSE,
                        operation=unit.operation,
                        idempotency_key=raw_idem_key,
                        owner_token=owner_token,
                    )
                except IdempotencyStoreError:
                    pass


class TransformationExecutor:
    """Pure transformation executor operating on authorized prior grounded content (0 retrieval)."""

    def __init__(self, transform_fn: Callable[..., str] | None = None) -> None:
        self._transform_fn = transform_fn

    @property
    def capabilities(self) -> ExecutorCapabilities:
        return ExecutorCapabilities(
            route=ExecutionRoute.TRANSFORMATION,
            supported_operations=frozenset({"summarize", "translate", "format_table", "simplify", "transform"}),
            supports_writes=False,
            requires_auth=False,
            supports_dependency_bindings=True,
            supports_cancellation=True,
            retry_safe_reads=True,
            supports_structured_output=True,
        )

    async def execute(self, unit: ExecutionUnit, context: ExecutionContext) -> ExecutionResult:
        t0 = time.perf_counter()
        if not context.prior_grounded_authorized:
            return ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.TRANSFORMATION,
                status=ExecutionStatus.BLOCKED,
                failure_refs=["prior_context_no_longer_authorized"],
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        source_text = context.prior_grounded_context or str(context.resolved_bindings or "")
        if not source_text.strip():
            return ExecutionResult(
                requirement_id=unit.requirement_id,
                parent_question_id=unit.parent_question_id,
                route=ExecutionRoute.TRANSFORMATION,
                status=ExecutionStatus.NO_EVIDENCE,
                failure_refs=["no_grounded_source_to_transform"],
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if self._transform_fn is not None:
            transformed = await asyncio.to_thread(self._transform_fn, source_text, unit)
        else:
            transformed = source_text.strip()

        ev = EvidenceRecord(
            evidence_id=f"ev_transform_{unit.requirement_id}",
            requirement_id=unit.requirement_id,
            content=transformed,
            source_type="prior_conversation",
            provenance=EvidenceProvenance(
                source_type="prior_conversation",
                title="Authorized Prior Grounded Context",
                authority_rank=3,
            ),
            applicability_status=ApplicabilityStatus.APPLICABLE,
            support_status=EvidenceSupportStatus.SUPPORTED,
            authorized_at_runtime=True,
        )
        return ExecutionResult(
            requirement_id=unit.requirement_id,
            parent_question_id=unit.parent_question_id,
            route=ExecutionRoute.TRANSFORMATION,
            status=ExecutionStatus.SUCCESS,
            structured_data={"transformed_text": transformed, "operation": unit.operation},
            evidence_records=[ev],
            evidence_refs=[ev.evidence_id],
            completeness=CompletenessStatus.VERIFIED_COMPLETE,
            side_effect_status=SideEffectState.NOT_APPLICABLE,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )
