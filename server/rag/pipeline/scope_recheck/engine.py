"""Node 15 Engine — Requirement-Level Context-Aware Scope Revalidation Engine (RCSRE).

Orchestrates Stages 15.1–15.9:
  15.1 Requirement Inventory & Missing-Requirement Detection
  15.2 Versioned Domain Scope Registry Verification
  15.3 Contextual Relevance & Operation-Sensitive Institutional Analysis
  15.4 Deterministic Scope Classification (0 LLM calls, bidirectional reconciliation)
  15.5 Batched Semantic Scope Adjudication (<= 1 LLM call for UNKNOWN only)
  15.6 Dependency-Aware Scope Propagation
  15.7 Requirement-Level Scope Partitioning (100% Accounting Invariant)
  15.8 Execution Plan Projection & Node 13 Integrity Verification
  15.9 Scope Output Contract, Node 17 Directives & Node 16 Handoff
"""
from __future__ import annotations
from pipeline.performance.profiling import profiled

import asyncio
import time
from typing import Literal

from pipeline.plan_validation.engine import PlanValidationEngine

from .classifier import (
    DeterministicScopeClassification,
    adjudicate_unknown_batch,
    classify_requirement_deterministic,
)
from .contextual_relevance import analyze_contextual_relevance
from .domain_registry import DomainScopeRegistry, get_default_domain_registry
from .projection_and_directives import (
    build_node16_handoff,
    build_response_directives,
    project_execution_plan,
)
from .reconciler_and_dependencies import reconcile_and_propagate
from .requirement_inventory import build_requirement_inventory
from .schemas import (
    ExecutionProjection,
    ExecutionReadinessStatus,
    OverallScopeStatus,
    RequirementDisposition,
    ScopeDiagnostics,
    ScopeRecheckInput,
    ScopeRecheckResult,
    ScopeVerdict,
    SemanticScopeBatchResult,
)


def _compute_bidirectional_correction(
    initial_verdict: str | None,
    in_scope_count: int,
    out_of_scope_count: int,
) -> tuple[bool, Literal["none", "recovered_false_negative", "caught_false_positive", "both"]]:
    iv = (initial_verdict or "").strip().lower()
    if iv == "off_topic" and in_scope_count > 0:
        return True, "recovered_false_negative"
    if iv == "safe" and out_of_scope_count > 0:
        return True, "caught_false_positive"
    return False, "none"


class ScopeRecheckEngine:
    """Production-grade Requirement-Level Context-Aware Scope Revalidation Engine (Node 15)."""

    def __init__(
        self,
        *,
        registry: DomainScopeRegistry | None = None,
        validation_engine: PlanValidationEngine | None = None,
    ) -> None:
        self._registry = registry or get_default_domain_registry()
        self._validation_engine = validation_engine

    @property
    def registry(self) -> DomainScopeRegistry:
        return self._registry

    @profiled("scope_recheck")
    def recheck(self, inp: ScopeRecheckInput) -> ScopeRecheckResult:
        """Synchronously execute Stages 15.1–15.9 over immutable ScopeRecheckInput."""
        t_start = time.perf_counter()
        timings: dict[str, float] = {}
        notes: list[str] = []

        # Stage 15.2: Verify registry integrity
        t0 = time.perf_counter()
        if not self._registry.validate_integrity():
            raise RuntimeError("DomainScopeRegistry integrity verification failed.")
        timings["stage_15_2_registry_ms"] = (time.perf_counter() - t0) * 1000.0

        # Stage 15.1: Complete Requirement Inventory
        t0 = time.perf_counter()
        requirements = build_requirement_inventory(inp)
        timings["stage_15_1_inventory_ms"] = (time.perf_counter() - t0) * 1000.0

        cancelled = bool(inp.cancellation_check is not None and inp.cancellation_check())

        # Stage 15.3 & 15.4: Contextual Relevance + Deterministic Classification (0 LLM calls)
        t0 = time.perf_counter()
        det_map: dict[str, DeterministicScopeClassification] = {}
        unknown_reqs = []
        for req in requirements:
            rel = analyze_contextual_relevance(req, inp, registry=self._registry)
            det = classify_requirement_deterministic(req, rel)
            det_map[req.requirement_id] = det
            if (
                det.verdict == ScopeVerdict.UNKNOWN
                and not cancelled
                and not req.upstream_safety_blocked
                and not req.upstream_auth_blocked
                and not req.upstream_needs_clarification
                and not req.upstream_unsupported_capability
                and not req.upstream_validation_blocked
            ):
                unknown_reqs.append(req)
        timings["stage_15_3_4_deterministic_ms"] = (time.perf_counter() - t0) * 1000.0

        # Stage 15.5: Batched Semantic Adjudication (<= 1 LLM call for UNKNOWN only)
        t0 = time.perf_counter()
        if cancelled:
            batch_result = SemanticScopeBatchResult(invoked=False, llm_calls_used=0)
        else:
            batch_result = adjudicate_unknown_batch(tuple(unknown_reqs), inp, registry=self._registry)
        timings["stage_15_5_adjudication_ms"] = (time.perf_counter() - t0) * 1000.0

        # Re-check cancellation after potential LLM call
        if not cancelled and inp.cancellation_check is not None and inp.cancellation_check():
            cancelled = True

        # Trusted Reconciliation + Stage 15.6 Dependency Propagation + Stage 15.7 Partitioning
        t0 = time.perf_counter()
        decisions, parent_accounting, overall_status, exec_status = reconcile_and_propagate(
            requirements, det_map, batch_result, inp, cancelled=cancelled
        )
        timings["stage_15_6_7_reconcile_deps_ms"] = (time.perf_counter() - t0) * 1000.0

        # Partition requirement IDs into mutually exclusive disposition buckets
        buckets: dict[RequirementDisposition, list[str]] = {d: [] for d in RequirementDisposition}
        for dec in decisions:
            buckets[dec.disposition].append(dec.requirement_id)

        # Verify 100% Requirement Accounting Invariant
        orig_ids = {r.requirement_id for r in requirements}
        union_ids = [rid for ids in buckets.values() for rid in ids]
        accounting_ok = len(union_ids) == len(orig_ids) and set(union_ids) == orig_ids
        if not accounting_ok:
            notes.append("ACCOUNTING_INVARIANT_MISMATCH")

        # Stage 15.8: Execution Plan Projection & Node 13 Integrity Verification
        t0 = time.perf_counter()
        if cancelled:
            projection = ExecutionProjection(
                projected=False,
                approved_requirement_ids=(),
                excluded_requirement_ids=tuple(r.requirement_id for r in requirements),
                revalidation_passed=False,
                revalidation_reason="cancelled",
            )
        else:
            projection = project_execution_plan(
                inp,
                decisions,
                validation_engine=self._validation_engine,
            )
            if not projection.revalidation_passed and exec_status in (
                ExecutionReadinessStatus.EXECUTABLE,
                ExecutionReadinessStatus.PARTIALLY_EXECUTABLE,
            ):
                exec_status = ExecutionReadinessStatus.REQUIRES_NODE16_FALLBACK
                notes.append(f"projection_failed:{projection.revalidation_reason}")
        timings["stage_15_8_projection_ms"] = (time.perf_counter() - t0) * 1000.0

        # Stage 15.9: Response Directives (Node 17) & Fallback Handoff (Node 16)
        t0 = time.perf_counter()
        directives = build_response_directives(decisions, parent_accounting)
        node16_handoff = build_node16_handoff(inp, overall_status, decisions, projection)
        timings["stage_15_9_directives_ms"] = (time.perf_counter() - t0) * 1000.0

        # Collect approved standalone questions in original order (for downstream graph compatibility)
        req_by_id = {r.requirement_id: r for r in requirements}
        approved_questions: list[str] = []
        for dec in decisions:
            if dec.is_executable:
                r = req_by_id[dec.requirement_id]
                q_text = (r.resolved_text or r.original_text).strip()
                if q_text and q_text not in approved_questions:
                    approved_questions.append(q_text)

        in_scope_count = sum(1 for d in decisions if d.scope_verdict == ScopeVerdict.IN_SCOPE)
        out_of_scope_count = sum(1 for d in decisions if d.scope_verdict == ScopeVerdict.OUT_OF_SCOPE)
        unknown_count = sum(1 for d in decisions if d.scope_verdict == ScopeVerdict.UNKNOWN)
        overridden, bidir = _compute_bidirectional_correction(
            inp.initial_guardrail_verdict, in_scope_count, out_of_scope_count
        )

        all_reason_codes: list[str] = []
        for d in decisions:
            for c in d.reason_codes:
                if c not in all_reason_codes:
                    all_reason_codes.append(c)
        if bidir != "none":
            all_reason_codes.append(f"BIDIRECTIONAL_{bidir.upper()}")

        total_ms = (time.perf_counter() - t_start) * 1000.0
        diagnostics = ScopeDiagnostics(
            request_id=inp.request_id,
            policy_version=self._registry.version,
            policy_digest=self._registry.digest,
            total_requirements=len(requirements),
            in_scope_count=in_scope_count,
            out_of_scope_count=out_of_scope_count,
            unknown_count=unknown_count,
            approved_execution_count=len(buckets[RequirementDisposition.READY_FOR_EXECUTION]),
            delegated_count=len(buckets[RequirementDisposition.DELEGATED_SPECIALIZED]),
            deferred_count=len(buckets[RequirementDisposition.DEFERRED_DEPENDENCY]),
            blocked_dependency_count=len(buckets[RequirementDisposition.BLOCKED_DEPENDENCY]),
            blocked_security_count=(
                len(buckets[RequirementDisposition.BLOCKED_SAFETY])
                + len(buckets[RequirementDisposition.BLOCKED_AUTHORIZATION])
            ),
            initial_guardrail_verdict=inp.initial_guardrail_verdict,
            initial_verdict_overridden=overridden,
            bidirectional_correction=bidir,
            adjudication_invoked=batch_result.invoked,
            llm_calls_used=batch_result.llm_calls_used,
            accounting_invariant_verified=accounting_ok,
            latency_ms=total_ms,
            stage_timings_ms=timings,
            notes=tuple(notes),
        )

        return ScopeRecheckResult(
            request_id=inp.request_id,
            policy_version=self._registry.version,
            overall_status=overall_status,
            execution_status=exec_status,
            requirements=requirements,
            decisions=decisions,
            parent_question_accounting=parent_accounting,
            approved_requirement_ids=tuple(buckets[RequirementDisposition.READY_FOR_EXECUTION]),
            delegated_requirement_ids=tuple(buckets[RequirementDisposition.DELEGATED_SPECIALIZED]),
            deferred_requirement_ids=tuple(buckets[RequirementDisposition.DEFERRED_DEPENDENCY]),
            out_of_scope_requirement_ids=tuple(buckets[RequirementDisposition.OUT_OF_SCOPE]),
            unknown_requirement_ids=tuple(buckets[RequirementDisposition.UNKNOWN_SCOPE]),
            blocked_dependency_requirement_ids=tuple(buckets[RequirementDisposition.BLOCKED_DEPENDENCY]),
            blocked_safety_requirement_ids=tuple(buckets[RequirementDisposition.BLOCKED_SAFETY]),
            blocked_authorization_requirement_ids=tuple(buckets[RequirementDisposition.BLOCKED_AUTHORIZATION]),
            unsupported_capability_requirement_ids=tuple(buckets[RequirementDisposition.UNSUPPORTED_CAPABILITY]),
            clarification_requirement_ids=tuple(buckets[RequirementDisposition.NEEDS_CLARIFICATION]),
            blocked_validation_requirement_ids=tuple(buckets[RequirementDisposition.BLOCKED_VALIDATION]),
            cancelled_requirement_ids=tuple(buckets[RequirementDisposition.CANCELLED]),
            approved_questions=tuple(approved_questions),
            projection=projection,
            adjudication=batch_result,
            response_directives=directives,
            node16_handoff=node16_handoff,
            reason_codes=tuple(all_reason_codes),
            diagnostics=diagnostics,
        )

    async def arecheck(self, inp: ScopeRecheckInput) -> ScopeRecheckResult:
        """Async wrapper executing Node 15 without blocking the event loop."""
        return await asyncio.to_thread(self.recheck, inp)
