"""Central Node 17 Orchestrator: ExecutionRoutingEngine (Stages 17.1–17.10)."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Sequence, Tuple

from .evidence_verifier import ClaimEvidenceGraph, EvidenceVerifier
from .execution_contract import (
    ExecutionContractBuilder,
    ExecutionIntegrityGate,
    LiveAuthorizerFn,
)
from .response_pipeline import (
    AdaptiveAnswerGenerator,
    BoundedResponseRepair,
    CitationManager,
    FinalResponseValidator,
    GroundedLLMGeneratorFn,
    ResponsePlanner,
    SafeStreamingAdapter,
    SemanticVerifierFn,
    build_cache_eligibility,
)
from .router_and_executors import (
    CalendarExecutor,
    CampusPulseExecutor,
    DeterministicRequirementRouter,
    ExecutorRegistry,
    PersonalDataExecutor,
    PublicRAGExecutor,
    RequirementExecutor,
    TimetableExecutor,
    TransformationExecutor,
)
from .scheduler import AtomicBudgetManager, DependencyScheduler, ResultCollector
from .schemas import (
    ClarificationRequest,
    CompletenessStatus,
    EvidenceSufficiencyStatus,
    ExecutionContract,
    ExecutionInput,
    ExecutionOutcome,
    ExecutionResult,
    ExecutionRoute,
    ExecutionStatus,
    FinalResponse,
    RequirementOutcome,
    ResponseDiagnostics,
    ResponseLimitation,
    ResponseStatus,
    ResponseValidationStatus,
    SideEffectState,
)


# Node 16 recovery hook: (contract, results, evidence_report) -> Optional[Dict[str, Any]]
# May return {"revalidated": bool, "updated_results": Dict[str, ExecutionResult]}
Node16RecoveryFn = Callable[[ExecutionContract, List[ExecutionResult], Any], Optional[Dict[str, Any]]]
Node13RevalidatorFn = Callable[[ExecutionContract, Dict[str, Any]], bool]


class ExecutionRoutingEngine:
    """Node 17 Unified Execution Routing and Grounded Response Engine.

    Orchestrates:
      17.1 ExecutionContractBuilder
      17.2 ExecutionIntegrityGate (fail-closed)
      17.3 DeterministicRequirementRouter (0 LLM calls)
      17.4 DependencyScheduler (O(V+E) bounded async DAG)
      17.5 ResultCollector (100% requirement accounting)
      17.6 EvidenceVerifier & ClaimEvidenceGraph
      Node 16 Recovery Handoff (with mandatory Node 13 revalidation on plan change)
      17.7 ResponsePlanner
      17.8 AdaptiveAnswerGenerator (Deterministic / Grounded / Hybrid)
      17.9 FinalResponseValidator + BoundedResponseRepair
      17.10 FinalResponse + SafeStreaming + Node 18 Cache Eligibility + Node 19 Telemetry
    """

    def __init__(
        self,
        *,
        registry: Optional[ExecutorRegistry] = None,
        live_authorizer: Optional[LiveAuthorizerFn] = None,
        llm_generator_fn: Optional[GroundedLLMGeneratorFn] = None,
        semantic_verifier_fn: Optional[SemanticVerifierFn] = None,
        node16_recovery_fn: Optional[Node16RecoveryFn] = None,
        node13_revalidator_fn: Optional[Node13RevalidatorFn] = None,
    ) -> None:
        self.registry = registry or self._default_registry()
        self.contract_builder = ExecutionContractBuilder()
        self.execution_gate = ExecutionIntegrityGate(
            capabilities_lookup=self.registry.get_capabilities,
            live_authorizer=live_authorizer,
        )
        self.router = DeterministicRequirementRouter(self.registry)
        self.scheduler = DependencyScheduler(self.registry)
        self.collector = ResultCollector()
        self.evidence_verifier = EvidenceVerifier()
        self.response_planner = ResponsePlanner()
        self.citation_manager = CitationManager()
        self.answer_generator = AdaptiveAnswerGenerator(llm_generator_fn=llm_generator_fn)
        self.response_validator = FinalResponseValidator(semantic_verifier_fn=semantic_verifier_fn)
        self.response_repair = BoundedResponseRepair()
        self.streaming_adapter = SafeStreamingAdapter()
        self._node16_recovery_fn = node16_recovery_fn
        self._node13_revalidator_fn = node13_revalidator_fn

    @staticmethod
    def _default_registry() -> ExecutorRegistry:
        reg = ExecutorRegistry()
        reg.register(PublicRAGExecutor())
        reg.register(PersonalDataExecutor())
        reg.register(TimetableExecutor())
        reg.register(CalendarExecutor())
        reg.register(CampusPulseExecutor())
        reg.register(TransformationExecutor())
        return reg

    def register_executor(self, executor: RequirementExecutor) -> None:
        self.registry.register(executor)

    async def execute(self, execution_input: ExecutionInput) -> FinalResponse:
        t_start = time.perf_counter()
        diag = ResponseDiagnostics()
        budget_mgr = AtomicBudgetManager(execution_input.request_budget)

        # Stage 17.1: Immutable Execution Contract
        t_c = time.perf_counter()
        contract = self.contract_builder.build(execution_input)
        diag.contract_latency_ms = round((time.perf_counter() - t_c) * 1000.0, 3)

        # Stage 17.2: Fail-Closed Execution Integrity Gate
        gate_result = self.execution_gate.verify(contract)
        diag.gate_latency_ms = round(gate_result.latency_ms, 3)

        # Stage 17.3: Deterministic Requirement Routing (0 LLM calls)
        routed_units, immediate_results, routing_ms = self.router.route_units(contract, gate_result)
        diag.routing_latency_ms = round(routing_ms, 3)
        diag.routing_llm_calls = 0

        # Stage 17.4: Dependency-Aware Async DAG Scheduling
        raw_results, sched_ms, dep_failures = await self.scheduler.execute(
            routed_units,
            contract=contract,
            initial_results=immediate_results,
            budget_manager=budget_mgr,
        )
        diag.scheduler_latency_ms = round(sched_ms, 3)
        diag.dependency_failures = dep_failures

        # Stage 17.5: Unified Result Collection (100% requirement accounting)
        collected_results = self.collector.collect(contract, raw_results)
        for r in collected_results:
            if r.route is not None:
                key = r.route.value
                diag.executor_latency_by_route_ms[key] = round(
                    diag.executor_latency_by_route_ms.get(key, 0.0) + r.latency_ms, 3
                )

        dup_count = 0
        for route_key in self.registry.registered_routes():
            ex = self.registry.get(route_key)
            dup_count += int(getattr(ex, "duplicate_actions_prevented", 0) or 0)
        diag.duplicate_actions_prevented = dup_count

        # Stage 17.6: Evidence Verification & Claim-Evidence Graph
        evidence_report, claim_graph = self.evidence_verifier.verify(contract, collected_results)
        diag.evidence_verification_latency_ms = round(evidence_report.latency_ms, 3)

        # Optional Node 16 Recovery Handoff for recoverable evidence/execution gaps
        if evidence_report.recoverable_gaps and self._node16_recovery_fn is not None:
            stop, _ = budget_mgr.is_cancelled_or_expired()
            if not stop:
                diag.recovery_invocations += 1
                rec_out = self._node16_recovery_fn(contract, collected_results, evidence_report)
                if rec_out and isinstance(rec_out.get("updated_results"), dict):
                    plan_modified = bool(rec_out.get("plan_modified", False))
                    revalidated = True
                    if plan_modified:
                        # Mandatory Node 13 revalidation if recovery modified the executable plan
                        if self._node13_revalidator_fn is not None:
                            revalidated = bool(self._node13_revalidator_fn(contract, rec_out))
                        else:
                            revalidated = bool(rec_out.get("node13_revalidated", False))
                    if revalidated:
                        by_id = {r.requirement_id: r for r in collected_results}
                        for rid, new_res in rec_out["updated_results"].items():
                            # Never discard already-succeeded independent results
                            existing = by_id.get(rid)
                            if existing and existing.status == ExecutionStatus.SUCCESS:
                                continue
                            by_id[rid] = new_res
                        collected_results = self.collector.collect(contract, by_id)
                        evidence_report, claim_graph = self.evidence_verifier.verify(contract, collected_results)

        # Stage 17.7: Deterministic Response Planning
        response_plan = self.response_planner.build(contract, collected_results, evidence_report)
        diag.generation_mode = response_plan.generation_mode.value

        # Stage 17.8: Adaptive Answer Generation
        sections, gen_calls, gen_ms = await self.answer_generator.generate(
            response_plan, collected_results, evidence_report, claim_graph, budget_mgr
        )
        diag.generation_latency_ms = round(gen_ms, 3)
        diag.model_calls_used += gen_calls

        # Centralized Citation Construction
        citations = self.citation_manager.build_citations(sections, evidence_report.verified_evidence)

        # Stage 17.9: Final Response Validation
        validation = await self.response_validator.validate(
            contract, response_plan, sections, citations, collected_results, evidence_report, budget_mgr
        )
        diag.validation_latency_ms = round(validation.latency_ms, 3)
        if validation.semantic_verification_used:
            diag.semantic_verification_calls += 1
            diag.model_calls_used += 1
        diag.citation_validation_failures = sum(
            1 for i in validation.issues if i.code in ("INVALID_CITATION", "UNAUTHORIZED_CITATION")
        )
        diag.unsupported_claims_detected = sum(
            1 for i in validation.issues if i.code in ("UNSUPPORTED_CLAIM", "CONTRADICTED_CLAIM")
        )

        # Bounded Response Repair + Mandatory Revalidation (never replays external side effects)
        if validation.status in (
            ResponseValidationStatus.REPAIR_REQUIRED,
            ResponseValidationStatus.SAFE_PARTIAL_REQUIRED,
            ResponseValidationStatus.SECURITY_BLOCKED,
        ):
            sections, rep_ms = self.response_repair.repair(
                contract, sections, validation, collected_results, evidence_report
            )
            diag.repair_latency_ms = round(rep_ms, 3)
            diag.response_repair_calls += 1
            citations = self.citation_manager.build_citations(sections, evidence_report.verified_evidence)
            validation = await self.response_validator.validate(
                contract, response_plan, sections, citations, collected_results, evidence_report, budget_mgr
            )

        # Stage 17.10: Unified Final Response Assembly
        final_status = self._determine_response_status(collected_results, gate_result, validation)
        if validation.status not in (ResponseValidationStatus.VALID, ResponseValidationStatus.VALID_WITH_WARNINGS):
            blocked_ids = {issue.requirement_id for issue in validation.blocking_issues}
            block_all = (
                not blocked_ids or None in blocked_ids
                or validation.status in (ResponseValidationStatus.SECURITY_BLOCKED, ResponseValidationStatus.FAILED)
            )
            sections = [
                replace(
                    section,
                    content="I could not verify this part of the response safely.",
                    status=ExecutionStatus.BLOCKED,
                    evidence_refs=[], citation_ids=[], claims=[],
                )
                if block_all or section.requirement_id in blocked_ids else section
                for section in sections
            ]
            citations = self.citation_manager.build_citations(sections, evidence_report.verified_evidence)
            if final_status == ResponseStatus.SUCCESS:
                final_status = (
                    ResponseStatus.PARTIAL_SUCCESS
                    if any(section.status == ExecutionStatus.SUCCESS for section in sections)
                    else ResponseStatus.FAILED
                )
        answer_text = self._compose_answer_text(sections)
        diag.time_to_first_safe_content_ms = round((time.perf_counter() - t_start) * 1000.0, 3)

        sec_by_id = {s.requirement_id: s for s in sections}
        req_outcomes = [
            RequirementOutcome(
                requirement_id=r.requirement_id,
                parent_question_id=r.parent_question_id,
                status=(sec_by_id[r.requirement_id].status if r.requirement_id in sec_by_id else r.status),
                route=r.route,
                completeness=evidence_report.completeness_by_requirement.get(r.requirement_id, r.completeness),
                side_effect_status=r.side_effect_status,
                citation_ids=tuple(sec_by_id[r.requirement_id].citation_ids) if r.requirement_id in sec_by_id else (),
                reason=r.user_notice or (r.failure_refs[0] if r.failure_refs else ""),
            )
            for r in collected_results
        ]

        exec_outcomes = [
            ExecutionOutcome(
                requirement_id=r.requirement_id,
                route=r.route,
                operation="action",
                side_effect_status=r.side_effect_status,
                external_reference_id=r.external_reference_id,
                message=r.user_notice,
            )
            for r in collected_results
            if r.route is not None and r.side_effect_status != SideEffectState.NOT_APPLICABLE
        ]

        limitations: List[ResponseLimitation] = []
        for s in sections:
            for lim in s.limitations:
                limitations.append(ResponseLimitation(requirement_id=s.requirement_id, code="section_limitation", message=lim))
        for issue in validation.blocking_issues:
            limitations.append(ResponseLimitation(requirement_id=issue.requirement_id, code=issue.code, message=issue.message))

        clar_ids = tuple(r.requirement_id for r in collected_results if r.status == ExecutionStatus.CLARIFICATION_REQUIRED)
        clarification = (
            ClarificationRequest(
                requirement_ids=clar_ids,
                prompt=sec_by_id[clar_ids[0]].content if clar_ids and clar_ids[0] in sec_by_id else "Please clarify your request.",
            )
            if clar_ids
            else None
        )

        cache_elig = build_cache_eligibility(
            status=final_status,
            contract=contract,
            results=collected_results,
            validation=validation,
            evidence_report=evidence_report,
        )

        diag.total_latency_ms = round((time.perf_counter() - t_start) * 1000.0, 3)

        return FinalResponse(
            request_id=execution_input.request_id,
            status=final_status,
            answer=answer_text,
            sections=sections,
            citations=citations,
            requirement_outcomes=req_outcomes,
            clarification=clarification,
            execution_outcomes=exec_outcomes,
            limitations=limitations,
            cache_eligibility=cache_elig,
            diagnostics=diag,
            validation=validation,
        )

    def execute_sync(self, execution_input: ExecutionInput) -> FinalResponse:
        """Synchronous convenience wrapper for non-async callers."""
        return asyncio.run(self.execute(execution_input))

    async def stream(self, execution_input: ExecutionInput) -> AsyncIterator[Dict[str, Any]]:
        """Safe streaming: executes and validates sections before emitting user-visible events."""
        budget_mgr = AtomicBudgetManager(execution_input.request_budget)
        final = await self.execute(execution_input)
        async for event in self.streaming_adapter.stream_validated_sections(
            final.sections, final.validation, budget_mgr,
        ):
            yield event

    @staticmethod
    def _determine_response_status(
        results: Sequence[ExecutionResult],
        gate_result: Any,
        validation: Any,
    ) -> ResponseStatus:
        if validation.status == ResponseValidationStatus.SECURITY_BLOCKED:
            return ResponseStatus.ACCESS_DENIED
        if not results:
            return ResponseStatus.FAILED

        statuses = [r.status for r in results]
        if all(s == ExecutionStatus.CANCELLED for s in statuses):
            return ResponseStatus.CANCELLED
        if all(s == ExecutionStatus.OUT_OF_SCOPE for s in statuses):
            return ResponseStatus.OUT_OF_SCOPE
        if all(s == ExecutionStatus.BLOCKED for s in statuses):
            return ResponseStatus.ACCESS_DENIED
        if any(s == ExecutionStatus.EXECUTION_UNCERTAIN for s in statuses) and not any(
            s == ExecutionStatus.SUCCESS for s in statuses
        ):
            return ResponseStatus.EXECUTION_UNCERTAIN
        if all(s == ExecutionStatus.CLARIFICATION_REQUIRED for s in statuses):
            return ResponseStatus.CLARIFICATION_REQUIRED
        if all(s == ExecutionStatus.SUCCESS for s in statuses):
            return ResponseStatus.SUCCESS
        if any(s in (ExecutionStatus.SUCCESS, ExecutionStatus.PARTIAL) for s in statuses):
            return ResponseStatus.PARTIAL_SUCCESS
        if any(s == ExecutionStatus.CLARIFICATION_REQUIRED for s in statuses):
            return ResponseStatus.CLARIFICATION_REQUIRED
        if any(s == ExecutionStatus.EXECUTION_UNCERTAIN for s in statuses):
            return ResponseStatus.EXECUTION_UNCERTAIN
        if gate_result.security_violation:
            return ResponseStatus.ACCESS_DENIED
        return ResponseStatus.FAILED

    @staticmethod
    def _compose_answer_text(sections: Sequence[Any]) -> str:
        if not sections:
            return ""
        if len(sections) == 1:
            return sections[0].content.strip()
        parts: List[str] = []
        for s in sections:
            body = s.content.strip()
            if body:
                parts.append(body)
        return "\n\n".join(parts)
