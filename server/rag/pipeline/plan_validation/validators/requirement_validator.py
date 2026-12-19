"""Stage 13.3: Semantic Requirement Coverage Validation.

Builds a per-requirement RequirementTrace matrix verifying:
- Every mandatory parent question / upstream requirement is covered (never averaged away)
- Comparison queries cover every side AND requested attributes symmetrically
- Unsupported additional requirements (hallucinated subqueries) are rejected while
  legitimate provenance-linked supporting retrievals (e.g., multi-hop dependencies) are permitted.
"""
from __future__ import annotations

import time

from pipeline.ambiguity.schemas import RequirementStatus
from pipeline.folder_selection.schemas import PlanningCoverageStatus

from ..issue_codes import IssueCode
from ..schemas import (
    CheckStatus,
    IntentSignature,
    PlanValidationInput,
    RequirementCoverageStatus,
    RequirementTrace,
    ValidationCheckResult,
    ValidationIssue,
)
from ..upstream_adapter import _ATTRIBUTE_PATTERNS
from ._helpers import IssueBuilder, content_tokens, lexical_overlap_ratio, make_check


LAYER = "13.3_requirement_coverage"

_ATTR_PATTERN_MAP = dict(_ATTRIBUTE_PATTERNS)


def _query_mentions_term(query: str, term: str) -> bool:
    if not term:
        return True
    q_low = (query or "").lower()
    t_low = term.strip().lower()
    if t_low in q_low:
        return True
    t_toks = content_tokens(t_low)
    if not t_toks:
        return True
    q_toks = content_tokens(q_low)
    return len(t_toks & q_toks) >= max(1, len(t_toks) // 2 + (len(t_toks) % 2))


def _query_mentions_attribute(query: str, attr: str) -> bool:
    pat = _ATTR_PATTERN_MAP.get((attr or "").strip().lower())
    if pat is not None and pat.search(query or ""):
        return True
    return _query_mentions_term(query, attr)


def validate_requirement_coverage(
    val_input: PlanValidationInput,
    intent_sig: IntentSignature,
    builder: IssueBuilder,
) -> tuple[list[RequirementTrace], list[ValidationIssue], list[ValidationCheckResult]]:
    """Verify per-requirement semantic coverage and comparison symmetry."""
    t0 = time.perf_counter()
    traces: list[RequirementTrace] = []
    issues: list[ValidationIssue] = []
    checks: list[ValidationCheckResult] = []
    plan = val_input.folder_selection
    if plan is None:
        return traces, issues, [
            make_check(check_id="coverage.matrix", layer=LAYER, status=CheckStatus.NOT_RUN)
        ]

    plan_by_id = {rp.requirement_id: rp for rp in plan.requirement_plans}
    plan_by_parent: dict[str, list[str]] = {}
    for rp in plan.requirement_plans:
        plan_by_parent.setdefault(rp.parent_question_id, []).append(rp.requirement_id)

    # Determine expected upstream requirements
    understanding = val_input.understanding_result
    amb = val_input.ambiguity_result
    expected_reqs = (
        understanding.decomposition.requirements
        if understanding is not None and understanding.decomposition.requirements
        else ()
    )
    amb_by_id = (
        {rr.requirement_id: rr for rr in amb.requirement_resolutions}
        if amb is not None
        else {}
    )

    matched_plan_ids: set[str] = set()
    cov_issues: list[ValidationIssue] = []

    # 1. Check every expected upstream requirement
    if expected_reqs:
        for req in expected_reqs:
            rp = plan_by_id.get(req.id)
            amb_rr = amb_by_id.get(req.id)

            if rp is None:
                cov_issues.append(
                    builder.make(
                        code=IssueCode.MISSING_REQUIRED_REQUIREMENT,
                        layer=LAYER,
                        requirement_ids=[req.id],
                        field_path=f"requirement_plans[{req.id}]",
                        message=f"Mandatory upstream requirement '{req.id}' is missing from the retrieval plan.",
                    )
                )
                traces.append(
                    RequirementTrace(
                        requirement_id=req.id,
                        parent_question_id=req.parent_question_id,
                        coverage_status=RequirementCoverageStatus.MISSING,
                        is_mandatory=True,
                        missing_attributes=req.requested_attributes,
                        provenance_note="missing_from_node12_plan",
                    )
                )
                continue

            matched_plan_ids.add(rp.requirement_id)

            # Delegated or blocked or deferred statuses
            if rp.delegated_domain is not None or (
                amb_rr is not None and amb_rr.status == RequirementStatus.DELEGATED
            ):
                traces.append(
                    RequirementTrace(
                        requirement_id=req.id,
                        parent_question_id=req.parent_question_id,
                        coverage_status=RequirementCoverageStatus.DELEGATED,
                        mapped_plan_requirement_ids=(rp.requirement_id,),
                        provenance_note=f"delegated:{rp.delegated_domain or 'domain'}",
                    )
                )
                continue

            if rp.coverage_status == PlanningCoverageStatus.BLOCKED or not rp.dispatchable_to_rag:
                traces.append(
                    RequirementTrace(
                        requirement_id=req.id,
                        parent_question_id=req.parent_question_id,
                        coverage_status=RequirementCoverageStatus.BLOCKED,
                        mapped_plan_requirement_ids=(rp.requirement_id,),
                        provenance_note=rp.non_dispatch_reason or "blocked",
                    )
                )
                continue

            if rp.coverage_status == PlanningCoverageStatus.DEFERRED or rp.deferred_plan is not None:
                traces.append(
                    RequirementTrace(
                        requirement_id=req.id,
                        parent_question_id=req.parent_question_id,
                        coverage_status=RequirementCoverageStatus.DEFERRED,
                        mapped_plan_requirement_ids=(rp.requirement_id,),
                        provenance_note="deferred_dependency",
                    )
                )
                continue

            # Check requested attributes on this requirement
            covered_attrs: list[str] = []
            missing_attrs: list[str] = []
            for attr in req.requested_attributes:
                if _query_mentions_attribute(rp.resolved_query, attr) or (
                    rp.coverage is not None and attr in rp.coverage.covered_attributes
                ):
                    covered_attrs.append(attr)
                else:
                    missing_attrs.append(attr)

            if missing_attrs:
                cov_issues.append(
                    builder.make(
                        code=IssueCode.MISSING_REQUESTED_ATTRIBUTE,
                        layer=LAYER,
                        requirement_ids=[req.id],
                        field_path=f"requirement_plans[{req.id}].resolved_query",
                        message=(
                            f"Requirement '{req.id}' dropped requested attribute(s): "
                            f"{', '.join(missing_attrs)}."
                        ),
                    )
                )

            status = (
                RequirementCoverageStatus.PARTIALLY_COVERED
                if missing_attrs
                else RequirementCoverageStatus.COVERED
            )
            traces.append(
                RequirementTrace(
                    requirement_id=req.id,
                    parent_question_id=req.parent_question_id,
                    coverage_status=status,
                    mapped_plan_requirement_ids=(rp.requirement_id,),
                    covered_attributes=tuple(covered_attrs),
                    missing_attributes=tuple(missing_attrs),
                    provenance_note="matched_upstream_requirement",
                )
            )
    else:
        # No upstream decomposition provided: trace directly from plan requirements
        for rp in plan.requirement_plans:
            matched_plan_ids.add(rp.requirement_id)
            if rp.delegated_domain:
                st = RequirementCoverageStatus.DELEGATED
            elif not rp.dispatchable_to_rag:
                st = RequirementCoverageStatus.BLOCKED
            elif rp.deferred_plan is not None:
                st = RequirementCoverageStatus.DEFERRED
            else:
                st = RequirementCoverageStatus.COVERED
            traces.append(
                RequirementTrace(
                    requirement_id=rp.requirement_id,
                    parent_question_id=rp.parent_question_id,
                    coverage_status=st,
                    mapped_plan_requirement_ids=(rp.requirement_id,),
                    provenance_note="direct_plan_trace",
                )
            )

    # 2. Compound parent-question coverage check
    for pq in val_input.compound_result.parent_questions:
        if pq.question_id not in plan_by_parent:
            cov_issues.append(
                builder.make(
                    code=IssueCode.COMPOUND_QUESTION_DROPPED,
                    layer=LAYER,
                    requirement_ids=[pq.question_id],
                    field_path=f"compound.parent_questions[{pq.question_id}]",
                    message=f"Compound parent question '{pq.question_id}' has no corresponding plan requirement.",
                )
            )

    # 3. Comparison side & attribute symmetry check
    comp_issues: list[ValidationIssue] = []
    dispatchable_rps = [rp for rp in plan.requirement_plans if rp.dispatchable_to_rag]
    dispatchable_queries = [rp.resolved_query for rp in dispatchable_rps]
    combined_dispatch_text = " ".join(dispatchable_queries)

    def _query_matches_target(query: str, target: str) -> bool:
        q_low = (query or "").lower()
        t_low = target.strip().lower()
        if not t_low:
            return True
        if t_low in q_low:
            return True
        t_toks = content_tokens(t_low)
        if not t_toks:
            return True
        q_toks = content_tokens(q_low)
        return t_toks.issubset(q_toks)

    if intent_sig.is_comparison and len(intent_sig.comparison_targets) >= 2 and dispatchable_queries:
        for side in intent_sig.comparison_targets:
            if not _query_matches_target(combined_dispatch_text, side):
                comp_issues.append(
                    builder.make(
                        code=IssueCode.COMPARISON_SIDE_MISSING,
                        layer=LAYER,
                        requirement_ids=[rp.requirement_id for rp in dispatchable_rps],
                        field_path="folder_selection.requirement_plans",
                        message=f"Comparison target '{side}' is missing from the retrieval plan.",
                    )
                )

        # Check attribute symmetry across split comparison subqueries
        if len(dispatchable_queries) >= 2 and intent_sig.requested_attributes:
            for attr in intent_sig.requested_attributes:
                present_in = [q for q in dispatchable_queries if _query_mentions_attribute(q, attr)]
                if 0 < len(present_in) < len(dispatchable_queries):
                    for rp in dispatchable_rps:
                        if any(_query_matches_target(rp.resolved_query, side) for side in intent_sig.comparison_targets):
                            if not _query_mentions_attribute(rp.resolved_query, attr):
                                comp_issues.append(
                                    builder.make(
                                        code=IssueCode.COMPARISON_ATTRIBUTE_ASYMMETRY,
                                        layer=LAYER,
                                        requirement_ids=[rp.requirement_id],
                                        field_path=f"requirement_plans[{rp.requirement_id}].resolved_query",
                                        message=(
                                            f"Comparison subquery '{rp.requirement_id}' omits requested "
                                            f"attribute '{attr}' present on sibling comparison side."
                                        ),
                                    )
                                )

    # 3b. Independent requested-attribute check against original query signature
    if not expected_reqs and intent_sig.requested_attributes and dispatchable_rps:
        missing_global_attrs = [
            attr
            for attr in intent_sig.requested_attributes
            if not _query_mentions_attribute(combined_dispatch_text, attr)
        ]
        if missing_global_attrs:
            cov_issues.append(
                builder.make(
                    code=IssueCode.MISSING_REQUESTED_ATTRIBUTE,
                    layer=LAYER,
                    requirement_ids=[rp.requirement_id for rp in dispatchable_rps],
                    field_path="folder_selection.requirement_plans",
                    message=(
                        f"Retrieval plan dropped requested attribute(s) from original query: "
                        f"{', '.join(missing_global_attrs)}."
                    ),
                )
            )

    # 4. Unsupported additional requirements vs legitimate supporting retrievals
    extra_issues: list[ValidationIssue] = []
    if expected_reqs:
        all_expected_parents = {r.parent_question_id for r in expected_reqs}
        for rp in plan.requirement_plans:
            if rp.requirement_id in matched_plan_ids:
                continue
            is_supporting = (
                rp.deferred_plan is not None
                or "supporting_retrieval" in rp.reason_codes
                or (
                    rp.parent_question_id in all_expected_parents
                    and lexical_overlap_ratio(rp.resolved_query, val_input.original_query) >= 0.25
                )
            )
            if is_supporting:
                traces.append(
                    RequirementTrace(
                        requirement_id=rp.requirement_id,
                        parent_question_id=rp.parent_question_id,
                        coverage_status=RequirementCoverageStatus.COVERED,
                        is_mandatory=False,
                        is_supporting_retrieval=True,
                        mapped_plan_requirement_ids=(rp.requirement_id,),
                        provenance_note="legitimate_supporting_retrieval",
                    )
                )
            else:
                extra_issues.append(
                    builder.make(
                        code=IssueCode.UNSUPPORTED_ADDITIONAL_REQUIREMENT,
                        layer=LAYER,
                        requirement_ids=[rp.requirement_id],
                        field_path=f"requirement_plans[{rp.requirement_id}]",
                        message=(
                            f"Requirement '{rp.requirement_id}' has no provenance in original query "
                            "or upstream decomposition."
                        ),
                    )
                )
    elif len(dispatchable_rps) > 1 and not intent_sig.is_compound:
        expected_parent_ids = {pq.question_id for pq in val_input.compound_result.parent_questions}
        for rp in dispatchable_rps:
            is_supporting = (
                rp.deferred_plan is not None
                or "supporting_retrieval" in rp.reason_codes
                or (expected_parent_ids and rp.parent_question_id in expected_parent_ids)
                or lexical_overlap_ratio(rp.resolved_query, val_input.original_query) >= 0.15
            )
            if not is_supporting:
                extra_issues.append(
                    builder.make(
                        code=IssueCode.UNSUPPORTED_ADDITIONAL_REQUIREMENT,
                        layer=LAYER,
                        requirement_ids=[rp.requirement_id],
                        field_path=f"requirement_plans[{rp.requirement_id}]",
                        message=(
                            f"Requirement '{rp.requirement_id}' is unsupported by the original query "
                            "and has no supporting-retrieval provenance."
                        ),
                    )
                )

    issues.extend(cov_issues)
    issues.extend(comp_issues)
    issues.extend(extra_issues)

    checks.append(
        make_check(
            check_id="coverage.mandatory_requirements",
            layer=LAYER,
            status=CheckStatus.FAIL if cov_issues else CheckStatus.PASS,
            issues=cov_issues,
            detail=f"Traced {len(traces)} requirements.",
        )
    )
    checks.append(
        make_check(
            check_id="coverage.comparison_symmetry",
            layer=LAYER,
            status=(
                CheckStatus.NOT_APPLICABLE
                if not intent_sig.is_comparison
                else (CheckStatus.FAIL if comp_issues else CheckStatus.PASS)
            ),
            issues=comp_issues,
        )
    )
    checks.append(
        make_check(
            check_id="coverage.unsupported_additions",
            layer=LAYER,
            status=CheckStatus.FAIL if extra_issues else CheckStatus.PASS,
            issues=extra_issues,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )
    )

    return traces, issues, checks
