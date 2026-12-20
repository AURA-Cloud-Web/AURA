"""Stage 13.10: Validation Decision Engine & Structured Node 14 Feedback Builder.

Strict precedence order:
1. Security / unverifiable authorization -> SECURITY_BLOCKED
2. Nonrecoverable capability / infrastructure failure -> FALLBACK_REQUIRED
3. Genuine unresolved user ambiguity -> CLARIFICATION_REQUIRED
4. Repairable structural/semantic/scope/dependency defect -> REPAIR_REQUIRED
5. Non-blocking warnings only -> VALID_WITH_WARNINGS
6. All checks clean -> VALID

Computes safe partial-continuation `approved_execution_requirement_ids` (never approving any
requirement when a global security failure exists, or any requirement that depends on a blocked requirement).
Sanitizes all diagnostics/handoff text so zero restricted folder names or internal metadata leak.
"""
from __future__ import annotations

import re

from pipeline.folder_selection.schemas import PlanningCoverageStatus

from .issue_codes import RepairCategory
from .schemas import (
    Node14RepairHandoff,
    PlanValidationConfig,
    PlanValidationInput,
    ValidationIssue,
    ValidationSeverity,
    ValidationStatus,
)


_RESTRICTED_LEAK_RE = re.compile(
    r"(?:(?:faculty|admin|staff|hr|private)/)?(?:internal_[a-z0-9_./-]+|restricted/[a-z0-9_./-]+|"
    r"confidential/[a-z0-9_./-]+|private_admin[a-z0-9_./-]*|admin_confidential[a-z0-9_./-]*|"
    r"faculty_private[a-z0-9_./-]*)",
    re.IGNORECASE,
)


def sanitize_feedback_text(text: str) -> str:
    """Redact any restricted folder path or confidential marker from user/Node-14 feedback."""
    return _RESTRICTED_LEAK_RE.sub("[restricted]", text or "")


def decide_validation_outcome(
    *,
    val_input: PlanValidationInput,
    issues: list[ValidationIssue],
    config: PlanValidationConfig,
) -> tuple[ValidationStatus, tuple[str, ...], tuple[str, ...], Node14RepairHandoff]:
    """Compute final ValidationStatus, approved subset, blocked subset, and Node 14 handoff."""
    blocking = [i for i in issues if i.blocking]
    warnings = [i for i in issues if not i.blocking and i.severity == ValidationSeverity.WARNING]

    has_security = any(i.is_security for i in blocking)
    has_fallback = any(i.requires_fallback for i in blocking)
    has_clarification = any(i.requires_clarification for i in blocking)
    has_repairable = any(i.repairable for i in blocking)

    # Strict precedence order
    if has_security:
        status = ValidationStatus.SECURITY_BLOCKED
    elif has_fallback:
        status = ValidationStatus.FALLBACK_REQUIRED
    elif has_clarification:
        status = ValidationStatus.CLARIFICATION_REQUIRED
    elif has_repairable:
        status = ValidationStatus.REPAIR_REQUIRED
    elif blocking:
        status = ValidationStatus.REPAIR_REQUIRED
    elif warnings:
        status = ValidationStatus.VALID_WITH_WARNINGS
    else:
        status = ValidationStatus.VALID

    plan = val_input.folder_selection
    if plan is None or status in (ValidationStatus.SECURITY_BLOCKED, ValidationStatus.FALLBACK_REQUIRED):
        all_ids = tuple(rp.requirement_id for rp in (plan.requirement_plans if plan else ()))
        handoff = _build_repair_handoff(
            status=status,
            issues=issues,
            approved_ids=(),
            blocked_ids=all_ids,
        )
        return status, (), all_ids, handoff

    # Determine per-requirement blocking sets
    global_blocking = any(not i.requirement_ids for i in blocking)
    blocked_set: set[str] = set()
    for iss in blocking:
        if iss.requirement_ids:
            blocked_set.update(iss.requirement_ids)

    # Also mark non-dispatchable / explicitly blocked requirements as blocked from RAG execution
    for rp in plan.requirement_plans:
        if not rp.dispatchable_to_rag or rp.coverage_status == PlanningCoverageStatus.BLOCKED:
            blocked_set.add(rp.requirement_id)

    # Propagate blocked status across deferred dependencies
    changed = True
    while changed:
        changed = False
        for rp in plan.requirement_plans:
            if rp.requirement_id in blocked_set:
                continue
            if rp.deferred_plan is not None:
                if any(dep in blocked_set for dep in rp.deferred_plan.depends_on_requirement_ids):
                    blocked_set.add(rp.requirement_id)
                    changed = True

    if global_blocking or not config.allow_partial_continuation:
        if status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS):
            approved_ids = tuple(
                rp.requirement_id
                for rp in plan.requirement_plans
                if rp.dispatchable_to_rag and rp.requirement_id not in blocked_set
            )
            blocked_ids = tuple(
                rp.requirement_id for rp in plan.requirement_plans if rp.requirement_id not in approved_ids
            )
        else:
            approved_ids = ()
            blocked_ids = tuple(rp.requirement_id for rp in plan.requirement_plans)
    else:
        approved_ids = tuple(
            rp.requirement_id
            for rp in plan.requirement_plans
            if rp.dispatchable_to_rag and rp.requirement_id not in blocked_set
        )
        blocked_ids = tuple(
            rp.requirement_id for rp in plan.requirement_plans if rp.requirement_id not in approved_ids
        )

    handoff = _build_repair_handoff(
        status=status,
        issues=issues,
        approved_ids=approved_ids,
        blocked_ids=blocked_ids,
    )
    return status, approved_ids, blocked_ids, handoff


def _build_repair_handoff(
    *,
    status: ValidationStatus,
    issues: list[ValidationIssue],
    approved_ids: tuple[str, ...],
    blocked_ids: tuple[str, ...],
) -> Node14RepairHandoff:
    blocking = [i for i in issues if i.blocking]
    categories: list[RepairCategory] = []
    guidance: list[str] = []
    affected: list[str] = []

    for iss in blocking:
        if iss.suggested_repair_type != RepairCategory.NONE and iss.suggested_repair_type not in categories:
            categories.append(iss.suggested_repair_type)
        for rid in iss.requirement_ids:
            if rid not in affected:
                affected.append(rid)
        guidance.append(sanitize_feedback_text(f"[{iss.code.value}] {iss.message}"))

    return Node14RepairHandoff(
        repair_required=(status == ValidationStatus.REPAIR_REQUIRED),
        priority_categories=tuple(categories),
        affected_requirement_ids=tuple(affected or blocked_ids),
        approved_subset_ids=approved_ids,
        blocking_issue_codes=tuple(dict.fromkeys(i.code.value for i in blocking)),
        sanitized_guidance=tuple(guidance[:12]),
    )
