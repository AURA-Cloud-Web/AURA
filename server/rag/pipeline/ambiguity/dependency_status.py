"""DAG Dependency-Aware Requirement Status Propagation and Overall Decision Aggregation."""
from __future__ import annotations

from pipeline.understanding.semantic_schemas import InformationRequirement, SemanticUnderstandingResult

from .schemas import (
    AmbiguityResolutionInput,
    AssumptionRecord,
    RequirementResolution,
    RequirementStatus,
    ResolutionDecision,
    ResolutionRecord,
    ResolutionRisk,
    UnresolvedCondition,
)


def compute_requirement_statuses(
    inp: AmbiguityResolutionInput,
    reconciled: SemanticUnderstandingResult,
    resolutions: tuple[ResolutionRecord, ...],
) -> tuple[tuple[RequirementResolution, ...], ResolutionDecision, str | None, tuple[str, ...]]:
    """Compute per-requirement status with DAG dependency propagation and overall decision.

    Invariants:
    - If requirement R1 is BLOCKED_BY_AMBIGUITY and R2 depends on R1, then R2 becomes
      BLOCKED_BY_DEPENDENCY.
    - If a compound query has both READY (or READY_WITH_ASSUMPTION / READY_WITH_ALTERNATIVES)
      requirements and BLOCKED requirements, overall_decision is PARTIAL_CONTINUE.
    - Never silently drop requirements.
    """
    orig_reqs: tuple[InformationRequirement, ...] = inp.understanding.decomposition.requirements
    rec_req_map = {r.id: r for r in reconciled.decomposition.requirements}

    # Synthesize a single default requirement if upstream produced none
    if not orig_reqs:
        orig_reqs = (
            InformationRequirement(
                id="R1",
                parent_question_id="Q1",
                query=inp.understanding.rewrite.standalone_query or inp.original_query,
            ),
        )

    # Group resolution records by requirement ID
    res_by_req: dict[str, list[ResolutionRecord]] = {r.id: [] for r in orig_reqs}
    for rec in resolutions:
        targets = rec.ambiguity.subquery_ids or tuple(
            r.id for r in orig_reqs if r.parent_question_id == rec.ambiguity.parent_question_id
        )
        if not targets:
            targets = (orig_reqs[0].id,)
        for rid in targets:
            if rid in res_by_req:
                res_by_req[rid].append(rec)

    # First pass: direct status per requirement
    direct_status: dict[str, RequirementStatus] = {}
    direct_decision: dict[str, ResolutionDecision] = {}
    direct_risk: dict[str, ResolutionRisk] = {}
    direct_blocking_ambs: dict[str, tuple[str, ...]] = {}
    direct_patches: dict[str, tuple[str, ...]] = {}
    direct_assumptions: dict[str, tuple[AssumptionRecord, ...]] = {}
    direct_preserved: dict[str, tuple[str, ...]] = {}
    direct_delegated: dict[str, str | None] = {}
    direct_reasons: dict[str, tuple[str, ...]] = {}

    risk_rank = {r: idx for idx, r in enumerate(ResolutionRisk)}

    for req in orig_reqs:
        recs = res_by_req.get(req.id, [])
        if not recs:
            direct_status[req.id] = RequirementStatus.READY
            direct_decision[req.id] = ResolutionDecision.PROCEED_UNCHANGED
            direct_risk[req.id] = ResolutionRisk.LOW
            direct_blocking_ambs[req.id] = ()
            direct_patches[req.id] = ()
            direct_assumptions[req.id] = ()
            direct_preserved[req.id] = ()
            direct_delegated[req.id] = None
            direct_reasons[req.id] = ("NO_AMBIGUITY",)
            continue

        max_risk = max((r.risk for r in recs), key=lambda x: risk_rank[x])
        direct_risk[req.id] = max_risk
        direct_patches[req.id] = tuple(p.patch_id for r in recs for p in r.patches)
        direct_assumptions[req.id] = tuple(r.assumption for r in recs if r.assumption is not None)
        direct_preserved[req.id] = tuple(c.candidate_id for r in recs for c in r.preserved_candidates)
        direct_reasons[req.id] = tuple(dict.fromkeys(rc for r in recs for rc in r.reason_codes))

        upstream_blocked = [r for r in recs if r.ambiguity.condition == UnresolvedCondition.INVALID_UPSTREAM_STRUCTURE]
        delegated = [r for r in recs if r.decision == ResolutionDecision.DELEGATE_DOMAIN]
        asking = [r for r in recs if r.decision == ResolutionDecision.ASK_CLARIFICATION]
        deferred = [r for r in recs if r.decision == ResolutionDecision.DEFER_TO_RETRIEVAL]
        preserved = [r for r in recs if r.decision == ResolutionDecision.PRESERVE_MULTIPLE]
        assumed = [r for r in recs if r.decision == ResolutionDecision.ASSUME_WITH_DISCLOSURE]
        auto_res = [r for r in recs if r.decision == ResolutionDecision.AUTO_RESOLVE]

        if upstream_blocked:
            direct_status[req.id] = RequirementStatus.UPSTREAM_BLOCKED
            direct_decision[req.id] = ResolutionDecision.ASK_CLARIFICATION
            direct_blocking_ambs[req.id] = tuple(r.ambiguity_id for r in upstream_blocked)
            direct_delegated[req.id] = None
        elif delegated:
            direct_status[req.id] = RequirementStatus.DELEGATED
            direct_decision[req.id] = ResolutionDecision.DELEGATE_DOMAIN
            direct_blocking_ambs[req.id] = ()
            direct_delegated[req.id] = delegated[0].delegated_domain
        elif asking:
            direct_status[req.id] = RequirementStatus.BLOCKED_BY_AMBIGUITY
            direct_decision[req.id] = ResolutionDecision.ASK_CLARIFICATION
            direct_blocking_ambs[req.id] = tuple(r.ambiguity_id for r in asking)
            direct_delegated[req.id] = None
        elif deferred:
            direct_status[req.id] = RequirementStatus.DEFERRED_TO_RETRIEVAL
            direct_decision[req.id] = ResolutionDecision.DEFER_TO_RETRIEVAL
            direct_blocking_ambs[req.id] = ()
            direct_delegated[req.id] = None
        elif preserved:
            direct_status[req.id] = RequirementStatus.READY_WITH_ALTERNATIVES
            direct_decision[req.id] = ResolutionDecision.PRESERVE_MULTIPLE
            direct_blocking_ambs[req.id] = ()
            direct_delegated[req.id] = None
        elif assumed:
            direct_status[req.id] = RequirementStatus.READY_WITH_ASSUMPTION
            direct_decision[req.id] = ResolutionDecision.ASSUME_WITH_DISCLOSURE
            direct_blocking_ambs[req.id] = ()
            direct_delegated[req.id] = None
        elif auto_res:
            direct_status[req.id] = RequirementStatus.READY
            direct_decision[req.id] = ResolutionDecision.AUTO_RESOLVE
            direct_blocking_ambs[req.id] = ()
            direct_delegated[req.id] = None
        else:
            direct_status[req.id] = RequirementStatus.READY
            direct_decision[req.id] = ResolutionDecision.PROCEED_UNCHANGED
            direct_blocking_ambs[req.id] = ()
            direct_delegated[req.id] = None

    # Second pass: DAG dependency propagation (fixed-point loop bounded by len(orig_reqs))
    blocking_states = {
        RequirementStatus.BLOCKED_BY_AMBIGUITY,
        RequirementStatus.BLOCKED_BY_DEPENDENCY,
        RequirementStatus.UPSTREAM_BLOCKED,
    }
    blocking_deps: dict[str, list[str]] = {r.id: [] for r in orig_reqs}
    for _ in range(len(orig_reqs)):
        changed = False
        for req in orig_reqs:
            if direct_status[req.id] in blocking_states:
                continue
            blocked_producers = [
                dep_id for dep_id in req.depends_on
                if direct_status.get(dep_id) in blocking_states
            ]
            if blocked_producers:
                direct_status[req.id] = RequirementStatus.BLOCKED_BY_DEPENDENCY
                direct_decision[req.id] = ResolutionDecision.ASK_CLARIFICATION
                blocking_deps[req.id] = blocked_producers
                direct_reasons[req.id] = direct_reasons[req.id] + ("BLOCKED_BY_UPSTREAM_DEPENDENCY",)
                changed = True
        if not changed:
            break

    # Build final RequirementResolution tuples
    req_resolutions: list[RequirementResolution] = []
    for req in orig_reqs:
        rec_q = rec_req_map.get(req.id)
        req_resolutions.append(
            RequirementResolution(
                requirement_id=req.id,
                parent_question_id=req.parent_question_id,
                original_query=req.query,
                resolved_query=rec_q.query if rec_q else req.query,
                status=direct_status[req.id],
                decision=direct_decision[req.id],
                risk=direct_risk[req.id],
                blocking_ambiguity_ids=direct_blocking_ambs[req.id],
                blocking_dependency_ids=tuple(blocking_deps[req.id]),
                applied_patch_ids=direct_patches[req.id],
                assumptions=direct_assumptions[req.id],
                preserved_candidate_ids=direct_preserved[req.id],
                delegated_domain=direct_delegated[req.id],
                reason_codes=direct_reasons[req.id],
            )
        )

    # Aggregate overall decision across all requirements
    ready_states = {
        RequirementStatus.READY,
        RequirementStatus.READY_WITH_ASSUMPTION,
        RequirementStatus.READY_WITH_ALTERNATIVES,
        RequirementStatus.DEFERRED_TO_RETRIEVAL,
    }
    ready_reqs = [r for r in req_resolutions if r.status in ready_states]
    blocked_reqs = [r for r in req_resolutions if r.status in blocking_states]
    delegated_reqs = [r for r in req_resolutions if r.status == RequirementStatus.DELEGATED]

    delegated_domain = delegated_reqs[0].delegated_domain if delegated_reqs else None
    all_reasons = tuple(dict.fromkeys(rc for r in req_resolutions for rc in r.reason_codes))

    if delegated_reqs and not ready_reqs and not blocked_reqs:
        overall = ResolutionDecision.DELEGATE_DOMAIN
    elif ready_reqs and blocked_reqs:
        overall = ResolutionDecision.PARTIAL_CONTINUE
        all_reasons = all_reasons + ("COMPOUND_PARTIAL_CONTINUE",)
    elif blocked_reqs:
        overall = ResolutionDecision.ASK_CLARIFICATION
    elif any(r.decision == ResolutionDecision.DEFER_TO_RETRIEVAL for r in req_resolutions):
        overall = ResolutionDecision.DEFER_TO_RETRIEVAL
    elif any(r.decision == ResolutionDecision.PRESERVE_MULTIPLE for r in req_resolutions):
        overall = ResolutionDecision.PRESERVE_MULTIPLE
    elif any(r.decision == ResolutionDecision.ASSUME_WITH_DISCLOSURE for r in req_resolutions):
        overall = ResolutionDecision.ASSUME_WITH_DISCLOSURE
    elif any(r.decision == ResolutionDecision.AUTO_RESOLVE for r in req_resolutions):
        overall = ResolutionDecision.AUTO_RESOLVE
    else:
        overall = ResolutionDecision.PROCEED_UNCHANGED

    return tuple(req_resolutions), overall, delegated_domain, all_reasons
