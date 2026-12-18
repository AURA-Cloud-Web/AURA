"""Stages 15.8 & 15.9 — Execution Plan Projection, Integrity Verification & Downstream Handoffs.

Stage 15.8 projects the approved execution subset onto an isolated copy of the
Node 12 FolderSelectionResult without mutating original semantic state, never
expanding authorization or folders, never dropping protected constraints, and
revalidating the projected plan with Node 13 when applicable.

Stage 15.9 builds privacy-safe ScopeResponseDirectives for Node 17 and
Node16ScopeHandoff payloads when unresolved/unknown scope blocks execution.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from pipeline.folder_selection.schemas import FolderSelectionResult
from pipeline.plan_validation.engine import PlanValidationEngine
from pipeline.plan_validation.schemas import PlanValidationInput, ValidationStatus

from .schemas import (
    ExecutionProjection,
    Node16ScopeHandoff,
    OverallScopeStatus,
    ParentQuestionAccounting,
    RequirementDisposition,
    RequirementScopeDecision,
    ScopeDirectiveKind,
    ScopeRecheckInput,
    ScopeResponseDirective,
)


def compute_plan_digest(plan: FolderSelectionResult | None) -> str:
    """Deterministic SHA-256 short digest over a FolderSelectionResult."""
    if plan is None:
        return ""
    payload = plan.model_dump(mode="json")
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def project_execution_plan(
    inp: ScopeRecheckInput,
    decisions: tuple[RequirementScopeDecision, ...],
    *,
    validation_engine: PlanValidationEngine | None = None,
) -> ExecutionProjection:
    """Stage 15.8 — Construct an isolated projected execution plan for approved requirements.

    Invariants enforced:
      1. Original FolderSelectionResult is never mutated in place.
      2. Approved subset only contains executable (READY_FOR_EXECUTION / DEFERRED_DEPENDENCY)
         requirements; excluded requirements are never reintroduced.
      3. Projected plan never expands allowed_roles, effective_role, or folder lists.
      4. When requirements are dropped and a PlanValidationEngine + PlanValidationInput
         are present, revalidates the projected plan under a new revision & digest.
    """
    source_plan: FolderSelectionResult | None = (
        inp.plan_correction.corrected_plan
        if inp.plan_correction is not None and inp.plan_correction.corrected_plan is not None
        else inp.folder_selection
    )
    source_val = (
        inp.plan_correction.final_validation
        if inp.plan_correction is not None and inp.plan_correction.final_validation is not None
        else inp.plan_validation
    )
    source_rev = source_val.plan_revision if source_val is not None else 1

    approved_ids = tuple(
        d.requirement_id
        for d in decisions
        if d.disposition in (RequirementDisposition.READY_FOR_EXECUTION, RequirementDisposition.DEFERRED_DEPENDENCY)
    )
    excluded_ids = tuple(d.requirement_id for d in decisions if d.requirement_id not in set(approved_ids))

    if source_plan is None:
        return ExecutionProjection(
            projected=False,
            source_plan_revision=source_rev,
            projected_plan_revision=source_rev,
            projected_plan_digest="",
            approved_requirement_ids=approved_ids,
            excluded_requirement_ids=excluded_ids,
            projected_plan=None,
            projected_validation=source_val,
            revalidation_passed=True,
            revalidation_reason="no_source_plan",
        )

    approved_set = set(approved_ids)
    orig_req_ids = [rp.requirement_id for rp in source_plan.requirement_plans]
    needs_projection = any(rid not in approved_set for rid in orig_req_ids)

    if not needs_projection:
        return ExecutionProjection(
            projected=False,
            source_plan_revision=source_rev,
            projected_plan_revision=source_rev,
            projected_plan_digest=compute_plan_digest(source_plan),
            approved_requirement_ids=approved_ids,
            excluded_requirement_ids=excluded_ids,
            projected_plan=source_plan,
            projected_validation=source_val,
            revalidation_passed=True,
            revalidation_reason="full_plan_approved",
        )

    # Build isolated projected copy (never mutates source_plan)
    kept_plans = tuple(rp for rp in source_plan.requirement_plans if rp.requirement_id in approved_set)
    kept_groups = []
    for grp in source_plan.deduplicated_groups:
        filtered_rids = tuple(r for r in grp.requirement_ids if r in approved_set)
        if filtered_rids:
            kept_groups.append(grp.model_copy(update={"requirement_ids": filtered_rids}))

    projected_plan = source_plan.model_copy(
        update={
            "requirement_plans": kept_plans,
            "deduplicated_groups": tuple(kept_groups),
            "reason_codes": tuple(dict.fromkeys([*source_plan.reason_codes, "NODE15_SCOPE_PROJECTED"])),
        }
    )
    projected_rev = source_rev + 1
    projected_digest = compute_plan_digest(projected_plan)

    # Verify authorization/folder non-expansion invariant
    if (
        projected_plan.effective_role != source_plan.effective_role
        or set(projected_plan.allowed_roles) - set(source_plan.allowed_roles)
        or set(projected_plan.primary_folders_union) - set(source_plan.primary_folders_union)
    ):
        return ExecutionProjection(
            projected=True,
            source_plan_revision=source_rev,
            projected_plan_revision=projected_rev,
            projected_plan_digest=projected_digest,
            approved_requirement_ids=(),
            excluded_requirement_ids=tuple(d.requirement_id for d in decisions),
            projected_plan=None,
            projected_validation=None,
            revalidation_passed=False,
            revalidation_reason="PROJECTION_INVARIANT_VIOLATION_EXPANSION",
        )

    # Optional bounded Node 13 revalidation on projected plan
    projected_val = source_val
    reval_passed = True
    reval_reason = "projected_without_revalidation"

    if (
        inp.config.revalidate_projected_plan
        and inp.config.max_revalidation_cycles > 0
        and validation_engine is not None
        and inp.plan_validation_input is not None
        and kept_plans
    ):
        try:
            # Build scoped validation input matching the projected plan revision
            pv_in: PlanValidationInput = inp.plan_validation_input.model_copy(
                update={
                    "plan_revision": projected_rev,
                    "folder_selection": projected_plan,
                }
            )
            projected_val = validation_engine.validate(pv_in)
            if projected_val.status == ValidationStatus.SECURITY_BLOCKED:
                reval_passed = False
                reval_reason = "PROJECTED_PLAN_SECURITY_BLOCKED"
            else:
                reval_passed = True
                reval_reason = f"revalidated:{projected_val.status.value}"
        except Exception as exc:
            reval_passed = False
            reval_reason = f"REVALIDATION_ERROR:{type(exc).__name__}"

    return ExecutionProjection(
        projected=True,
        source_plan_revision=source_rev,
        projected_plan_revision=projected_rev,
        projected_plan_digest=projected_digest,
        approved_requirement_ids=approved_ids if reval_passed else (),
        excluded_requirement_ids=excluded_ids,
        projected_plan=projected_plan if reval_passed else None,
        projected_validation=projected_val,
        revalidation_passed=reval_passed,
        revalidation_reason=reval_reason,
    )


def build_response_directives(
    decisions: tuple[RequirementScopeDecision, ...],
    parent_accounting: tuple[ParentQuestionAccounting, ...],
) -> tuple[ScopeResponseDirective, ...]:
    """Stage 15.9 — Build structured, privacy-safe response directives for Node 17."""
    directives: list[ScopeResponseDirective] = []
    idx = 0

    def _next_id() -> str:
        nonlocal idx
        idx += 1
        return f"D{idx}"

    ready = [d for d in decisions if d.is_executable]
    oos = [d for d in decisions if d.disposition == RequirementDisposition.OUT_OF_SCOPE]
    dep_blocked = [d for d in decisions if d.disposition == RequirementDisposition.BLOCKED_DEPENDENCY]
    auth_blocked = [d for d in decisions if d.disposition == RequirementDisposition.BLOCKED_AUTHORIZATION]
    cap_blocked = [d for d in decisions if d.disposition == RequirementDisposition.UNSUPPORTED_CAPABILITY]
    clar = [d for d in decisions if d.disposition == RequirementDisposition.NEEDS_CLARIFICATION]
    unk = [d for d in decisions if d.disposition == RequirementDisposition.UNKNOWN_SCOPE]
    safety = [d for d in decisions if d.disposition == RequirementDisposition.BLOCKED_SAFETY]

    if ready:
        directives.append(
            ScopeResponseDirective(
                directive_id=_next_id(),
                kind=ScopeDirectiveKind.ANSWER_APPROVED_SUBSET,
                requirement_ids=tuple(d.requirement_id for d in ready),
                parent_question_ids=tuple(dict.fromkeys(d.parent_question_id for d in ready)),
                safe_user_notice="Answer the approved Dhirubhai Ambani University (DAU) portion(s) of the request.",
                reason_codes=("APPROVED_SUBSET_READY",),
            )
        )

    if safety:
        directives.append(
            ScopeResponseDirective(
                directive_id=_next_id(),
                kind=ScopeDirectiveKind.EXPLAIN_SAFETY_BLOCK,
                requirement_ids=tuple(d.requirement_id for d in safety),
                parent_question_ids=tuple(dict.fromkeys(d.parent_question_id for d in safety)),
                safe_user_notice="I cannot assist with that request because it violates safety policies.",
                reason_codes=("SAFETY_BLOCKED",),
            )
        )

    if oos:
        labels = "; ".join(f'"{d.public_safe_label}"' for d in oos if d.public_safe_label)
        notice = (
            f"I can only help with questions about Dhirubhai Ambani University, so I did not answer: {labels}."
            if labels
            else "I can only help with questions about Dhirubhai Ambani University, so I skipped the off-topic part."
        )
        directives.append(
            ScopeResponseDirective(
                directive_id=_next_id(),
                kind=ScopeDirectiveKind.EXPLAIN_OUT_OF_SCOPE,
                requirement_ids=tuple(d.requirement_id for d in oos),
                parent_question_ids=tuple(dict.fromkeys(d.parent_question_id for d in oos)),
                safe_user_notice=notice,
                reason_codes=("OUT_OF_SCOPE_EXCLUDED",),
            )
        )

    if dep_blocked:
        labels = "; ".join(f'"{d.public_safe_label}"' for d in dep_blocked if d.public_safe_label)
        notice = (
            f"I could not answer the dependent part(s) ({labels}) because they rely on an unsupported or unavailable prerequisite."
            if labels
            else "I could not answer a dependent part of your question because its prerequisite is unsupported or unavailable."
        )
        directives.append(
            ScopeResponseDirective(
                directive_id=_next_id(),
                kind=ScopeDirectiveKind.EXPLAIN_DEPENDENCY_BLOCK,
                requirement_ids=tuple(d.requirement_id for d in dep_blocked),
                parent_question_ids=tuple(dict.fromkeys(d.parent_question_id for d in dep_blocked)),
                safe_user_notice=notice,
                reason_codes=("DEPENDENCY_BLOCKED",),
            )
        )

    if auth_blocked:
        # Privacy-safe: never echo private IDs or restricted third-party details
        directives.append(
            ScopeResponseDirective(
                directive_id=_next_id(),
                kind=ScopeDirectiveKind.EXPLAIN_AUTHORIZATION_BLOCK,
                requirement_ids=tuple(d.requirement_id for d in auth_blocked),
                parent_question_ids=tuple(dict.fromkeys(d.parent_question_id for d in auth_blocked)),
                safe_user_notice=(
                    "For privacy and authorization reasons, I cannot access restricted or another person's private records."
                ),
                preserve_privacy=True,
                reason_codes=("AUTHORIZATION_BLOCKED",),
            )
        )

    if cap_blocked:
        labels = "; ".join(f'"{d.public_safe_label}"' for d in cap_blocked if d.public_safe_label)
        notice = (
            f"AURA does not currently support that operation ({labels})."
            if labels
            else "AURA does not currently support that operation."
        )
        directives.append(
            ScopeResponseDirective(
                directive_id=_next_id(),
                kind=ScopeDirectiveKind.EXPLAIN_UNSUPPORTED_CAPABILITY,
                requirement_ids=tuple(d.requirement_id for d in cap_blocked),
                parent_question_ids=tuple(dict.fromkeys(d.parent_question_id for d in cap_blocked)),
                safe_user_notice=notice,
                reason_codes=("UNSUPPORTED_CAPABILITY",),
            )
        )

    if clar:
        q = next((d.rationale for d in clar if d.rationale), "Could you clarify the ambiguous part of your question?")
        directives.append(
            ScopeResponseDirective(
                directive_id=_next_id(),
                kind=ScopeDirectiveKind.ASK_CLARIFICATION,
                requirement_ids=tuple(d.requirement_id for d in clar),
                parent_question_ids=tuple(dict.fromkeys(d.parent_question_id for d in clar)),
                safe_user_notice=q,
                reason_codes=("CLARIFICATION_REQUIRED",),
            )
        )

    if unk:
        directives.append(
            ScopeResponseDirective(
                directive_id=_next_id(),
                kind=ScopeDirectiveKind.EXPLAIN_UNKNOWN_SCOPE,
                requirement_ids=tuple(d.requirement_id for d in unk),
                parent_question_ids=tuple(dict.fromkeys(d.parent_question_id for d in unk)),
                safe_user_notice=(
                    "I could not confirm whether part of your question is about Dhirubhai Ambani University (DAU). "
                    "Please clarify how it relates to DAU."
                ),
                reason_codes=("UNKNOWN_SCOPE_FAIL_CLOSED",),
            )
        )

    partial_parents = [p for p in parent_accounting if p.completeness == "partial"]
    if partial_parents:
        directives.append(
            ScopeResponseDirective(
                directive_id=_next_id(),
                kind=ScopeDirectiveKind.EXPLAIN_PARTIAL_PARENT_QUESTION,
                requirement_ids=tuple(rid for p in partial_parents for rid in p.excluded_requirement_ids),
                parent_question_ids=tuple(p.parent_question_id for p in partial_parents),
                safe_user_notice="One of your questions could only be answered partially because part of it is outside AURA's scope or permissions.",
                reason_codes=("PARTIAL_PARENT_QUESTION",),
            )
        )

    return tuple(directives)


def build_node16_handoff(
    inp: ScopeRecheckInput,
    overall: OverallScopeStatus,
    decisions: tuple[RequirementScopeDecision, ...],
    projection: ExecutionProjection,
) -> Node16ScopeHandoff | None:
    """Build structured Node 16 fallback handoff when unknown scope or projection failure prevents execution."""
    unknown_ids = tuple(d.requirement_id for d in decisions if d.disposition == RequirementDisposition.UNKNOWN_SCOPE)
    blocked_ids = tuple(d.requirement_id for d in decisions if not d.is_executable)
    approved_ids = tuple(d.requirement_id for d in decisions if d.is_executable)

    needs_handoff = (
        overall == OverallScopeStatus.UNKNOWN_FALLBACK_REQUIRED
        or (not projection.revalidation_passed)
        or (bool(unknown_ids) and not approved_ids)
    )
    if not needs_handoff:
        return None

    reasons: list[str] = []
    if unknown_ids:
        reasons.append("UNKNOWN_SCOPE_UNRESOLVED")
    if not projection.revalidation_passed:
        reasons.append(projection.revalidation_reason or "PROJECTION_REVALIDATION_FAILED")

    return Node16ScopeHandoff(
        request_id=inp.request_id,
        trigger_status=overall,
        unknown_requirement_ids=unknown_ids,
        blocked_requirement_ids=blocked_ids,
        approved_requirement_ids=approved_ids,
        recommended_fallback_mode="clarify_scope_or_safe_refusal",
        safe_user_message=(
            "I couldn't confirm whether that question is about Dhirubhai Ambani University (DAU). "
            "Could you clarify the DAU course, programme, policy, or service you're asking about?"
        ),
        reason_codes=tuple(dict.fromkeys(reasons)) or ("SCOPE_FALLBACK_REQUIRED",),
    )
