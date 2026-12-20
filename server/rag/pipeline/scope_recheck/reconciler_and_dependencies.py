"""Trusted Reconciliation, Stage 15.6 Dependency Propagation & Stage 15.7 Partitioning.

Enforces strict precedence:
  cancellation -> safety -> authorization -> clarification -> capability ->
  validation -> out_of_scope -> unknown -> dependency propagation ->
  delegated_specialized / deferred_dependency / ready_for_execution

Guarantees 100% requirement accounting:
  original requirement IDs == disjoint union of primary dispositions.
"""
from __future__ import annotations

from collections import deque

from .classifier import DeterministicScopeClassification
from .schemas import (
    DependencyEdgeType,
    ExecutionReadinessStatus,
    OverallScopeStatus,
    ParentQuestionAccounting,
    RequirementDisposition,
    RequirementScopeDecision,
    ScopeDecisionSource,
    ScopeDependencyStatus,
    ScopeRecheckInput,
    ScopeRequirement,
    ScopeVerdict,
    SemanticScopeBatchResult,
)


_NON_EXECUTABLE_PRODUCER_DISPOSITIONS = frozenset(
    {
        RequirementDisposition.OUT_OF_SCOPE,
        RequirementDisposition.UNKNOWN_SCOPE,
        RequirementDisposition.BLOCKED_DEPENDENCY,
        RequirementDisposition.BLOCKED_SAFETY,
        RequirementDisposition.BLOCKED_AUTHORIZATION,
        RequirementDisposition.UNSUPPORTED_CAPABILITY,
        RequirementDisposition.NEEDS_CLARIFICATION,
        RequirementDisposition.BLOCKED_VALIDATION,
        RequirementDisposition.CANCELLED,
    }
)

_PRIVACY_SAFE_FALLBACK_LABEL = "a restricted or private request"


def _make_public_safe_label(req: ScopeRequirement, max_len: int = 110) -> str:
    """Create a short, privacy-safe label for user-facing notices without leaking sensitive text."""
    if req.is_private_or_sensitive_text or req.upstream_auth_blocked:
        return _PRIVACY_SAFE_FALLBACK_LABEL
    text = " ".join((req.original_text or req.resolved_text or req.requirement_id).split())
    if len(text) <= max_len:
        return text
    return text[: max_len - 3].rstrip() + "..."


def _topological_order(requirements: tuple[ScopeRequirement, ...]) -> tuple[list[str], set[str]]:
    """Return (ordered_ids, cycle_ids) using Kahn's algorithm."""
    id_set = {r.requirement_id for r in requirements}
    in_deg: dict[str, int] = {r.requirement_id: 0 for r in requirements}
    adj: dict[str, list[str]] = {r.requirement_id: [] for r in requirements}

    for r in requirements:
        seen_parents: set[str] = set()
        for d in r.depends_on:
            if d in id_set and d != r.requirement_id and d not in seen_parents:
                seen_parents.add(d)
                adj[d].append(r.requirement_id)
                in_deg[r.requirement_id] += 1

    queue = deque([r.requirement_id for r in requirements if in_deg[r.requirement_id] == 0])
    ordered: list[str] = []
    while queue:
        node = queue.popleft()
        ordered.append(node)
        for nxt in adj[node]:
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                queue.append(nxt)

    cycle_ids = id_set - set(ordered)
    # Append cycle nodes deterministically so 100% accounting is preserved
    for r in requirements:
        if r.requirement_id in cycle_ids:
            ordered.append(r.requirement_id)
    return ordered, cycle_ids


def reconcile_and_propagate(
    requirements: tuple[ScopeRequirement, ...],
    det_map: dict[str, DeterministicScopeClassification],
    batch_result: SemanticScopeBatchResult,
    inp: ScopeRecheckInput,
    *,
    cancelled: bool = False,
) -> tuple[
    tuple[RequirementScopeDecision, ...],
    tuple[ParentQuestionAccounting, ...],
    OverallScopeStatus,
    ExecutionReadinessStatus,
]:
    """Run trusted precedence reconciliation + Stage 15.6 dependency propagation + Stage 15.7 partitioning."""
    req_by_id = {r.requirement_id: r for r in requirements}
    order, cycle_ids = _topological_order(requirements)

    # First pass: compute pre-dependency decision per requirement
    prelim: dict[str, RequirementScopeDecision] = {}

    for rid in order:
        req = req_by_id[rid]
        det = det_map[rid]
        verdict = det.verdict
        relation = det.relation
        source = det.decision_source
        matched_domain = det.matched_domain
        confidence = det.confidence
        codes = list(det.reason_codes)
        rationale = det.rationale

        # Merge Stage 15.5 batched adjudication ONLY if deterministic was UNKNOWN
        if verdict == ScopeVerdict.UNKNOWN and rid in batch_result.proposals:
            prop = batch_result.proposals[rid]
            verdict = prop.verdict
            relation = prop.relation
            source = ScopeDecisionSource.BATCHED_SEMANTIC_ADJUDICATOR
            matched_domain = prop.domain_id or matched_domain
            confidence = prop.confidence
            rationale = prop.rationale or rationale
            codes.append(f"ADJUDICATED_{verdict.value.upper()}")
        elif verdict == ScopeVerdict.UNKNOWN and batch_result.failure_reason is not None:
            codes.append(f"ADJUDICATION_{batch_result.failure_reason.value.upper()}")

        safe_label = _make_public_safe_label(req)

        # Strict precedence ladder (dimension isolation!)
        if cancelled:
            disposition = RequirementDisposition.CANCELLED
            codes.append("REQUEST_CANCELLED")
            prelim[rid] = RequirementScopeDecision(
                requirement_id=rid,
                parent_question_id=req.parent_question_id,
                scope_verdict=verdict,
                relation=relation,
                disposition=disposition,
                decision_source=ScopeDecisionSource.TRUSTED_UPSTREAM_POLICY,
                matched_domain=matched_domain,
                confidence=confidence,
                public_safe_label=safe_label,
                reason_codes=tuple(dict.fromkeys(codes)),
                rationale="Request cancelled before completion.",
                is_executable=False,
            )
            continue

        if req.upstream_safety_blocked:
            codes.append(req.upstream_safety_reason or "UNSAFE_QUERY")
            prelim[rid] = RequirementScopeDecision(
                requirement_id=rid,
                parent_question_id=req.parent_question_id,
                scope_verdict=verdict,
                relation=relation,
                disposition=RequirementDisposition.BLOCKED_SAFETY,
                decision_source=ScopeDecisionSource.TRUSTED_UPSTREAM_POLICY,
                matched_domain=matched_domain,
                confidence=1.0,
                public_safe_label=safe_label,
                reason_codes=tuple(dict.fromkeys(codes)),
                rationale="Blocked by trusted safety/wellness policy.",
                is_executable=False,
                is_safety_blocked=True,
            )
            continue

        if req.upstream_auth_blocked:
            codes.append(req.upstream_auth_reason or "AUTHORIZATION_BLOCKED")
            prelim[rid] = RequirementScopeDecision(
                requirement_id=rid,
                parent_question_id=req.parent_question_id,
                scope_verdict=verdict,
                relation=relation,
                disposition=RequirementDisposition.BLOCKED_AUTHORIZATION,
                decision_source=ScopeDecisionSource.TRUSTED_UPSTREAM_POLICY,
                matched_domain=matched_domain,
                confidence=1.0,
                public_safe_label=_PRIVACY_SAFE_FALLBACK_LABEL,
                reason_codes=tuple(dict.fromkeys(codes)),
                rationale="Blocked by authorization/privacy policy (distinct from domain scope).",
                is_executable=False,
                is_authorization_blocked=True,
            )
            continue

        pv = inp.plan_validation
        approved_by_node13 = bool(
            pv is not None
            and getattr(pv.status, "value", str(pv.status)) in ("valid", "valid_with_warnings")
            and rid in (pv.approved_execution_requirement_ids or ())
        )
        if req.upstream_needs_clarification and not approved_by_node13:
            codes.append("NEEDS_CLARIFICATION")
            prelim[rid] = RequirementScopeDecision(
                requirement_id=rid,
                parent_question_id=req.parent_question_id,
                scope_verdict=verdict,
                relation=relation,
                disposition=RequirementDisposition.NEEDS_CLARIFICATION,
                decision_source=ScopeDecisionSource.TRUSTED_UPSTREAM_POLICY,
                matched_domain=matched_domain,
                confidence=confidence,
                public_safe_label=safe_label,
                reason_codes=tuple(dict.fromkeys(codes)),
                rationale=req.upstream_clarification_question or "Requires user clarification before execution.",
                is_executable=False,
                requires_clarification=True,
            )
            continue

        if req.upstream_unsupported_capability:
            codes.append(req.upstream_capability_reason or "UNSUPPORTED_CAPABILITY")
            prelim[rid] = RequirementScopeDecision(
                requirement_id=rid,
                parent_question_id=req.parent_question_id,
                scope_verdict=verdict,
                relation=relation,
                disposition=RequirementDisposition.UNSUPPORTED_CAPABILITY,
                decision_source=ScopeDecisionSource.TRUSTED_UPSTREAM_POLICY,
                matched_domain=matched_domain,
                confidence=1.0,
                public_safe_label=safe_label,
                reason_codes=tuple(dict.fromkeys(codes)),
                rationale="In-domain or service request exceeds current executor capabilities.",
                is_executable=False,
                is_capability_blocked=True,
            )
            continue

        if req.upstream_validation_blocked:
            codes.append(req.upstream_validation_reason or "VALIDATION_BLOCKED")
            prelim[rid] = RequirementScopeDecision(
                requirement_id=rid,
                parent_question_id=req.parent_question_id,
                scope_verdict=verdict,
                relation=relation,
                disposition=RequirementDisposition.BLOCKED_VALIDATION,
                decision_source=ScopeDecisionSource.TRUSTED_UPSTREAM_POLICY,
                matched_domain=matched_domain,
                confidence=confidence,
                public_safe_label=safe_label,
                reason_codes=tuple(dict.fromkeys(codes)),
                rationale="Blocked by upstream plan validation.",
                is_executable=False,
            )
            continue

        # Domain scope verdicts
        if verdict == ScopeVerdict.OUT_OF_SCOPE:
            prelim[rid] = RequirementScopeDecision(
                requirement_id=rid,
                parent_question_id=req.parent_question_id,
                scope_verdict=ScopeVerdict.OUT_OF_SCOPE,
                relation=relation,
                disposition=RequirementDisposition.OUT_OF_SCOPE,
                decision_source=source,
                matched_domain=matched_domain,
                confidence=confidence,
                public_safe_label=safe_label,
                reason_codes=tuple(dict.fromkeys(codes)),
                rationale=rationale,
                is_executable=False,
            )
            continue

        if verdict == ScopeVerdict.UNKNOWN:
            codes.append("FAIL_CLOSED_UNKNOWN_SCOPE")
            prelim[rid] = RequirementScopeDecision(
                requirement_id=rid,
                parent_question_id=req.parent_question_id,
                scope_verdict=ScopeVerdict.UNKNOWN,
                relation=relation,
                disposition=RequirementDisposition.UNKNOWN_SCOPE,
                decision_source=source,
                matched_domain=matched_domain,
                confidence=confidence,
                public_safe_label=safe_label,
                reason_codes=tuple(dict.fromkeys(codes)),
                rationale=rationale,
                is_executable=False,
            )
            continue

        # IN_SCOPE requirement -> route to delegated_specialized, deferred_dependency, or ready_for_execution
        if req.upstream_delegated_domain and req.upstream_delegated_domain != "public_rag":
            codes.append(f"DELEGATED_{req.upstream_delegated_domain.upper()}")
            disp = RequirementDisposition.DELEGATED_SPECIALIZED
        elif req.upstream_deferred:
            codes.append("DEFERRED_MULTI_HOP")
            disp = RequirementDisposition.DEFERRED_DEPENDENCY
        else:
            disp = RequirementDisposition.READY_FOR_EXECUTION

        prelim[rid] = RequirementScopeDecision(
            requirement_id=rid,
            parent_question_id=req.parent_question_id,
            scope_verdict=ScopeVerdict.IN_SCOPE,
            relation=relation,
            disposition=disp,
            decision_source=source,
            matched_domain=matched_domain,
            confidence=confidence,
            public_safe_label=safe_label,
            reason_codes=tuple(dict.fromkeys(codes)),
            rationale=rationale,
            is_executable=True,
        )

    # Second pass: Stage 15.6 Dependency-Aware Scope Propagation (topological order)
    final_map: dict[str, RequirementScopeDecision] = {}

    for rid in order:
        req = req_by_id[rid]
        dec = prelim[rid]

        # If already non-executable or cancelled, keep its primary disposition
        if not dec.is_executable:
            final_map[rid] = dec
            continue

        if rid in cycle_ids:
            final_map[rid] = dec.model_copy(
                update={
                    "disposition": RequirementDisposition.BLOCKED_DEPENDENCY,
                    "dependency_status": ScopeDependencyStatus.CYCLE_BLOCKED,
                    "decision_source": ScopeDecisionSource.DEPENDENCY_PROPAGATION,
                    "is_executable": False,
                    "reason_codes": tuple(dict.fromkeys([*dec.reason_codes, "DEPENDENCY_CYCLE_BLOCKED"])),
                    "rationale": "Blocked because requirement participates in a dependency cycle.",
                }
            )
            continue

        links = req.dependency_links
        if not links:
            final_map[rid] = dec
            continue

        mandatory_blockers: list[str] = []
        optional_missing: list[str] = []
        deferred_producers: list[str] = []
        alternative_links = [lnk for lnk in links if lnk.edge_type == DependencyEdgeType.ALTERNATIVE]
        non_alt_links = [lnk for lnk in links if lnk.edge_type != DependencyEdgeType.ALTERNATIVE]

        for lnk in non_alt_links:
            src_id = lnk.source_requirement_id
            src_dec = final_map.get(src_id) or prelim.get(src_id)
            if src_dec is None:
                continue
            if src_dec.disposition in _NON_EXECUTABLE_PRODUCER_DISPOSITIONS:
                if lnk.edge_type in (DependencyEdgeType.MANDATORY, DependencyEdgeType.CONDITIONAL, DependencyEdgeType.SHARED):
                    mandatory_blockers.append(src_id)
                elif lnk.edge_type == DependencyEdgeType.OPTIONAL:
                    optional_missing.append(src_id)
            elif src_dec.disposition == RequirementDisposition.DEFERRED_DEPENDENCY:
                deferred_producers.append(src_id)

        alt_status = ScopeDependencyStatus.SATISFIED
        if alternative_links:
            any_alt_ok = any(
                (final_map.get(lnk.source_requirement_id) or prelim.get(lnk.source_requirement_id)) is not None
                and (final_map.get(lnk.source_requirement_id) or prelim.get(lnk.source_requirement_id)).disposition
                not in _NON_EXECUTABLE_PRODUCER_DISPOSITIONS
                for lnk in alternative_links
            )
            if not any_alt_ok:
                mandatory_blockers.extend(lnk.source_requirement_id for lnk in alternative_links)
            else:
                alt_status = ScopeDependencyStatus.ALTERNATIVE_SATISFIED

        if mandatory_blockers:
            blockers = tuple(dict.fromkeys(mandatory_blockers))
            final_map[rid] = dec.model_copy(
                update={
                    "disposition": RequirementDisposition.BLOCKED_DEPENDENCY,
                    "dependency_status": ScopeDependencyStatus.BLOCKED_BY_DEPENDENCY,
                    "decision_source": ScopeDecisionSource.DEPENDENCY_PROPAGATION,
                    "blocked_by_requirement_ids": blockers,
                    "is_executable": False,
                    "reason_codes": tuple(
                        dict.fromkeys([*dec.reason_codes, "MANDATORY_DEPENDENCY_BLOCKED"])
                    ),
                    "rationale": f"Blocked because mandatory producer(s) {', '.join(blockers)} cannot execute.",
                }
            )
        elif deferred_producers:
            final_map[rid] = dec.model_copy(
                update={
                    "disposition": RequirementDisposition.DEFERRED_DEPENDENCY,
                    "dependency_status": ScopeDependencyStatus.DEFERRED_ON_PRODUCER,
                    "reason_codes": tuple(dict.fromkeys([*dec.reason_codes, "WAITING_ON_DEFERRED_PRODUCER"])),
                }
            )
        elif optional_missing:
            final_map[rid] = dec.model_copy(
                update={
                    "dependency_status": ScopeDependencyStatus.DEGRADED_OPTIONAL,
                    "reason_codes": tuple(dict.fromkeys([*dec.reason_codes, "OPTIONAL_DEPENDENCY_OMITTED"])),
                }
            )
        elif alt_status == ScopeDependencyStatus.ALTERNATIVE_SATISFIED:
            final_map[rid] = dec.model_copy(
                update={
                    "dependency_status": ScopeDependencyStatus.ALTERNATIVE_SATISFIED,
                    "reason_codes": tuple(dict.fromkeys([*dec.reason_codes, "ALTERNATIVE_DEPENDENCY_USED"])),
                }
            )
        else:
            final_map[rid] = dec

    # Preserve original requirement order
    decisions = tuple(final_map[r.requirement_id] for r in requirements)

    # Parent-question completeness accounting (Stage 15.7)
    by_parent: dict[str, list[RequirementScopeDecision]] = {}
    for d in decisions:
        by_parent.setdefault(d.parent_question_id, []).append(d)

    parent_accounting: list[ParentQuestionAccounting] = []
    for pid, p_decs in by_parent.items():
        all_ids = tuple(d.requirement_id for d in p_decs)
        ready_ids = tuple(d.requirement_id for d in p_decs if d.is_executable)
        excl_ids = tuple(d.requirement_id for d in p_decs if not d.is_executable)
        if len(ready_ids) == len(all_ids) and all_ids:
            comp = "complete"
        elif ready_ids and excl_ids:
            comp = "partial"
        elif all(d.disposition == RequirementDisposition.OUT_OF_SCOPE for d in p_decs):
            comp = "excluded"
        else:
            comp = "blocked"
        parent_accounting.append(
            ParentQuestionAccounting(
                parent_question_id=pid,
                requirement_ids=all_ids,
                ready_requirement_ids=ready_ids,
                excluded_requirement_ids=excl_ids,
                completeness=comp,
            )
        )

    # Compute OverallScopeStatus and independent ExecutionReadinessStatus
    if cancelled:
        return decisions, tuple(parent_accounting), OverallScopeStatus.CANCELLED, ExecutionReadinessStatus.CANCELLED

    has_safety = any(d.disposition == RequirementDisposition.BLOCKED_SAFETY for d in decisions)
    if has_safety:
        return (
            decisions,
            tuple(parent_accounting),
            OverallScopeStatus.BLOCKED_SECURITY,
            ExecutionReadinessStatus.NOT_EXECUTABLE,
        )

    exec_count = sum(1 for d in decisions if d.is_executable)
    total = len(decisions)
    all_oos = total > 0 and all(d.disposition == RequirementDisposition.OUT_OF_SCOPE for d in decisions)
    has_unknown = any(d.disposition == RequirementDisposition.UNKNOWN_SCOPE for d in decisions)
    has_clar = any(d.disposition == RequirementDisposition.NEEDS_CLARIFICATION for d in decisions)
    has_auth = any(d.disposition == RequirementDisposition.BLOCKED_AUTHORIZATION for d in decisions)

    if exec_count == total and total > 0:
        overall = OverallScopeStatus.ALL_IN_SCOPE
        exec_status = ExecutionReadinessStatus.EXECUTABLE
    elif exec_count > 0:
        overall = OverallScopeStatus.PARTIAL_IN_SCOPE
        exec_status = (
            ExecutionReadinessStatus.PARTIALLY_EXECUTABLE
            if inp.config.allow_partial_execution
            else ExecutionReadinessStatus.NOT_EXECUTABLE
        )
    elif all_oos:
        overall = OverallScopeStatus.ALL_OUT_OF_SCOPE
        exec_status = ExecutionReadinessStatus.NOT_EXECUTABLE
    elif has_auth and not has_unknown:
        overall = OverallScopeStatus.BLOCKED_SECURITY
        exec_status = ExecutionReadinessStatus.NOT_EXECUTABLE
    elif has_clar:
        overall = OverallScopeStatus.CLARIFICATION_REQUIRED
        exec_status = ExecutionReadinessStatus.NOT_EXECUTABLE
    elif has_unknown:
        overall = OverallScopeStatus.UNKNOWN_FALLBACK_REQUIRED
        exec_status = ExecutionReadinessStatus.REQUIRES_NODE16_FALLBACK
    else:
        overall = OverallScopeStatus.UNKNOWN_FALLBACK_REQUIRED
        exec_status = ExecutionReadinessStatus.REQUIRES_NODE16_FALLBACK

    return decisions, tuple(parent_accounting), overall, exec_status
