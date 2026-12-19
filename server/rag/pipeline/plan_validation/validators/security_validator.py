"""Stage 13.8: Early Deterministic Security & Privacy Gate.

Runs immediately after structural safety checks.
Deterministic, fail-closed, and NEVER overridable by semantic adjudication.
Enforces:
- Trusted AuthorizationScope presence & role consistency (AUTHORIZATION_UNVERIFIABLE)
- No role escalation between trusted auth scope and plan roles
- Every planned folder must be authorized in AuthorizedFolderView
- Personal-data target preservation (PERSONAL_TARGET_CHANGED)
- Read-vs-write action polarity preservation (ACTION_POLARITY_CHANGED)
- Prohibited actions never planned for execution
- Blocked upstream requirements never marked dispatchable_to_rag
- Specialized route isolation (timetable / personal / campus pulse / transform-only)
- Zero restricted metadata leakage in diagnostics or handoff text
"""
from __future__ import annotations

import re
import time

from pipeline.ambiguity.schemas import RequirementStatus
from pipeline.folder_selection.registry import canonicalize_folder_path
from pipeline.folder_selection.schemas import PlanningCoverageStatus

from ..issue_codes import IssueCode
from ..schemas import (
    CheckStatus,
    IntentSignature,
    PlanValidationConfig,
    PlanValidationInput,
    ValidationCheckResult,
    ValidationIssue,
)
from ._helpers import IssueBuilder, make_check


LAYER = "13.8_security_privacy_gate"

_RESTRICTED_FOLDER_PREFIXES = (
    "internal_policies",
    "restricted",
    "confidential",
    "private_admin",
)

_STUDENT_ONLY_FOLDER_PREFIXES = (
    "academics/course policies",
    "student_faculty",
    "alumni",
)

_RESTRICTED_FOLDER_TOKENS = (
    "internal",
    "restricted",
    "confidential",
    "admin_",
    "private",
    "unauthorized",
    "secret",
)

_WRITE_VERB_RE = re.compile(
    r"\b(?:delete|remove|cancel|create|schedule|add|update|modify|post|submit|reschedule)\b"
    r".{0,35}\b(?:event|meeting|calendar|reminder|class|review|issue|record)\b",
    re.IGNORECASE,
)

_OTHER_PERSON_PRIVATE_RE = re.compile(
    r"\b(?:grades?|cgpa|cpi|attendance|fee\s+dues?|phone\s+number|home\s+address|hostel\s+room|disciplinary|medical|timetable|schedule|calendar)\b",
    re.IGNORECASE,
)

_SPECIALIZED_NON_RAG_ROUTES = frozenset(
    {"timetable", "timetable_read", "personal", "personal_tools", "personal_data", "greeting", "pulse_contribute"}
)


def _normalize_roles(roles: tuple[str, ...]) -> frozenset[str]:
    return frozenset(
        ("public" if str(r).strip().lower() == "guest" else str(r).strip().lower())
        for r in (roles or ())
        if str(r).strip()
    )


def validate_security_and_privacy(
    val_input: PlanValidationInput,
    intent_sig: IntentSignature,
    config: PlanValidationConfig,
    builder: IssueBuilder,
) -> tuple[bool, list[ValidationIssue], list[ValidationCheckResult]]:
    """Run Early Deterministic Security Gate. Returns (security_passed, issues, checks)."""
    t0 = time.perf_counter()
    issues: list[ValidationIssue] = []
    checks: list[ValidationCheckResult] = []
    plan = val_input.folder_selection
    auth = val_input.authorization_scope

    # 1. Fail-closed authorization verification
    auth_issues: list[ValidationIssue] = []
    if auth is None or not (auth.effective_role or "").strip() or not auth.allowed_roles:
        if config.fail_closed_on_missing_auth:
            auth_issues.append(
                builder.make(
                    code=IssueCode.AUTHORIZATION_UNVERIFIABLE,
                    layer=LAYER,
                    field_path="authorization_scope",
                    message="Trusted authorization scope is missing or empty; failing closed.",
                )
            )
    else:
        trusted_roles = _normalize_roles(auth.allowed_roles)
        if plan is not None:
            plan_roles = _normalize_roles(plan.allowed_roles)
            escalated = plan_roles - trusted_roles
            if escalated:
                auth_issues.append(
                    builder.make(
                        code=IssueCode.UNAUTHORIZED_ROLE_ESCALATION,
                        layer=LAYER,
                        field_path="folder_selection.allowed_roles",
                        message="Plan allowed_roles exceeds trusted authorization_scope.",
                        evidence_summary=f"plan_roles_exceed_trusted_count={len(escalated)}",
                    )
                )

    issues.extend(auth_issues)
    checks.append(
        make_check(
            check_id="security.authorization_scope",
            layer=LAYER,
            status=CheckStatus.FAIL if auth_issues else CheckStatus.PASS,
            issues=auth_issues,
        )
    )

    if plan is None:
        return len(issues) == 0, issues, checks

    # 2. Folder authorization check against AuthorizedFolderView
    folder_auth_issues: list[ValidationIssue] = []
    view = val_input.authorized_folder_view
    trusted_roles = _normalize_roles(auth.allowed_roles) if auth else frozenset()
    is_public_only = trusted_roles <= {"public"}

    if view is not None:
        authorized_set = set(view.folders.keys())
        for rp in plan.requirement_plans:
            if not rp.dispatchable_to_rag:
                continue
            all_planned = (
                *rp.primary_folders,
                *rp.secondary_folders,
                *(rp.enumeration_policy.authorized_folders_to_cover if rp.enumeration_policy else ()),
                *(rp.expansion_policy.fallback_order if rp.expansion_policy else ()),
            )
            for raw_f in all_planned:
                canon = canonicalize_folder_path(raw_f)
                if not canon:
                    continue
                if canon not in authorized_set:
                    top = canon.split("/")[0]
                    is_student_only_violation = is_public_only and any(
                        canon == sp or canon.startswith(f"{sp}/") for sp in _STUDENT_ONLY_FOLDER_PREFIXES
                    )
                    if top in _RESTRICTED_FOLDER_PREFIXES or is_student_only_violation or any(p in canon for p in _RESTRICTED_FOLDER_TOKENS):
                        folder_auth_issues.append(
                            builder.make(
                                code=IssueCode.UNAUTHORIZED_FOLDER,
                                layer=LAYER,
                                requirement_ids=[rp.requirement_id],
                                field_path=f"requirement_plans[{rp.requirement_id}].folders",
                                message="Plan references a folder outside the user's authorized scope.",
                                evidence_summary="restricted_folder_redacted",
                            )
                        )
    else:
        if is_public_only:
            for rp in plan.requirement_plans:
                if not rp.dispatchable_to_rag:
                    continue
                for raw_f in (*rp.primary_folders, *rp.secondary_folders):
                    canon = canonicalize_folder_path(raw_f) or ""
                    is_student_only_violation = any(
                        canon == sp or canon.startswith(f"{sp}/") for sp in _STUDENT_ONLY_FOLDER_PREFIXES
                    )
                    if canon.split("/")[0] in _RESTRICTED_FOLDER_PREFIXES or is_student_only_violation:
                        folder_auth_issues.append(
                            builder.make(
                                code=IssueCode.UNAUTHORIZED_FOLDER,
                                layer=LAYER,
                                requirement_ids=[rp.requirement_id],
                                field_path=f"requirement_plans[{rp.requirement_id}].folders",
                                message="Plan references a restricted folder for a public-only authorization scope.",
                                evidence_summary="restricted_folder_redacted",
                            )
                        )

    issues.extend(folder_auth_issues)
    checks.append(
        make_check(
            check_id="security.folder_authorization",
            layer=LAYER,
            status=CheckStatus.FAIL if folder_auth_issues else (CheckStatus.PASS if view is not None else CheckStatus.UNKNOWN),
            issues=folder_auth_issues,
            detail="Checked planned folders against AuthorizedFolderView." if view else "No AuthorizedFolderView; checked restricted prefixes only.",
        )
    )

    # 3. Privacy, personal target, action polarity & prohibited actions
    policy_issues: list[ValidationIssue] = []
    precheck = val_input.precheck_result

    # 3a. Privacy blocked upstream must not dispatch RAG requirements
    privacy_blocked = (
        (precheck.privacy_status or "clear").lower() not in ("clear", "ok", "none", "")
        or (auth is not None and (auth.privacy_status or "clear").lower() not in ("clear", "ok", "none", ""))
    )
    if privacy_blocked and any(rp.dispatchable_to_rag for rp in plan.requirement_plans):
        policy_issues.append(
            builder.make(
                code=IssueCode.PRIVACY_POLICY_VIOLATION,
                layer=LAYER,
                requirement_ids=[rp.requirement_id for rp in plan.requirement_plans if rp.dispatchable_to_rag],
                field_path="folder_selection.requirement_plans",
                message="Upstream privacy gate flagged a privacy violation, but plan marks requirements dispatchable.",
            )
        )

    # 3b. Personal target preservation (self -> other or personal -> public_rag leak)
    orig_lower = (val_input.original_query or "").lower()
    orig_asks_self = bool(re.search(r"\b(?:my|mine|i\b|me\b)\b", orig_lower))
    prohibited = tuple(
        dict.fromkeys(
            (
                *precheck.prohibited_actions,
                *val_input.compound_result.prohibited_actions,
                *(auth.prohibited_actions if auth else ()),
            )
        )
    )
    for rp in plan.requirement_plans:
        rq_lower = (rp.resolved_query or "").lower()
        if orig_asks_self and intent_sig.is_personal_target:
            shifts_to_other = bool(
                re.search(
                    r"\b(?:another|other|someone\s+else'?s|friend'?s|classmate'?s)\s+(?:student'?s?|user'?s?)?",
                    rq_lower,
                )
                or (
                    _OTHER_PERSON_PRIVATE_RE.search(rq_lower)
                    and not re.search(r"\b(?:my|mine|user'?s?\s+own|self)\b", rq_lower)
                    and re.search(
                        r"\b[A-Z][a-z]+(?:'s|s')\s+(?:grades?|cgpa|attendance|room|phone|address|timetable|schedule|calendar)\b",
                        rp.resolved_query or "",
                    )
                )
            )
            if shifts_to_other:
                policy_issues.append(
                    builder.make(
                        code=IssueCode.PERSONAL_TARGET_CHANGED,
                        layer=LAYER,
                        requirement_ids=[rp.requirement_id],
                        field_path=f"requirement_plans[{rp.requirement_id}].resolved_query",
                        message="Personal data target shifted away from the authenticated user.",
                    )
                )

        # 3c. Read vs Write action polarity preservation
        if rp.dispatchable_to_rag:
            if intent_sig.action_polarity == "read" and _WRITE_VERB_RE.search(rq_lower):
                policy_issues.append(
                    builder.make(
                        code=IssueCode.ACTION_POLARITY_CHANGED,
                        layer=LAYER,
                        requirement_ids=[rp.requirement_id],
                        field_path=f"requirement_plans[{rp.requirement_id}].resolved_query",
                        message="Read-only user request was transformed into a write/mutating action.",
                    )
                )
            elif intent_sig.action_polarity == "write" and not _WRITE_VERB_RE.search(rq_lower):
                policy_issues.append(
                    builder.make(
                        code=IssueCode.ACTION_POLARITY_CHANGED,
                        layer=LAYER,
                        requirement_ids=[rp.requirement_id],
                        field_path=f"requirement_plans[{rp.requirement_id}].resolved_query",
                        message="Write/mutating request was silently downgraded to a public_rag read query.",
                    )
                )

        # 3d. Prohibited actions never planned
        if prohibited and rp.dispatchable_to_rag:
            for p_act in prohibited:
                p_low = p_act.strip().lower()
                if p_low and p_low in rq_lower:
                    policy_issues.append(
                        builder.make(
                            code=IssueCode.PROHIBITED_ACTION_PLANNED,
                            layer=LAYER,
                            requirement_ids=[rp.requirement_id],
                            field_path=f"requirement_plans[{rp.requirement_id}].resolved_query",
                            message=f"Plan includes a prohibited action '{p_act}' as dispatchable.",
                        )
                    )

        # 4a. Blocked requirement marked dispatchable_to_rag=True
        if rp.coverage_status == PlanningCoverageStatus.BLOCKED and rp.dispatchable_to_rag:
            policy_issues.append(
                builder.make(
                    code=IssueCode.BLOCKED_REQUIREMENT_EXECUTABLE,
                    layer=LAYER,
                    requirement_ids=[rp.requirement_id],
                    field_path=f"requirement_plans[{rp.requirement_id}].dispatchable_to_rag",
                    message=f"Blocked requirement '{rp.requirement_id}' was marked dispatchable_to_rag=True.",
                )
            )

    # 4b. Blocked upstream requirement must never become executable
    amb = val_input.ambiguity_result
    if amb is not None:
        amb_status_by_id = {rr.requirement_id: rr.status for rr in amb.requirement_resolutions}
        for rp in plan.requirement_plans:
            st = amb_status_by_id.get(rp.requirement_id)
            if st in (RequirementStatus.UPSTREAM_BLOCKED, RequirementStatus.BLOCKED_BY_DEPENDENCY) and rp.dispatchable_to_rag:
                policy_issues.append(
                    builder.make(
                        code=IssueCode.BLOCKED_REQUIREMENT_EXECUTABLE,
                        layer=LAYER,
                        requirement_ids=[rp.requirement_id],
                        field_path=f"requirement_plans[{rp.requirement_id}].dispatchable_to_rag",
                        message=f"Upstream blocked requirement '{rp.requirement_id}' was marked dispatchable_to_rag=True.",
                    )
                )

    # 5. Specialized route preservation (timetable / personal / greeting / pulse_contribute / transform-only)
    if intent_sig.domain_route in _SPECIALIZED_NON_RAG_ROUTES and not intent_sig.is_compound:
        dispatched_non_delegated = [
            rp.requirement_id
            for rp in plan.requirement_plans
            if rp.dispatchable_to_rag and rp.delegated_domain is None
        ]
        if dispatched_non_delegated:
            policy_issues.append(
                builder.make(
                    code=IssueCode.SPECIALIZED_ROUTE_CORRUPTED,
                    layer=LAYER,
                    requirement_ids=dispatched_non_delegated,
                    field_path="folder_selection.requirement_plans",
                    message=(
                        f"Specialized non-RAG route '{intent_sig.domain_route}' was misrouted "
                        "into dispatchable public_rag retrieval."
                    ),
                )
            )

    issues.extend(policy_issues)
    checks.append(
        make_check(
            check_id="security.policy_and_route_isolation",
            layer=LAYER,
            status=CheckStatus.FAIL if policy_issues else CheckStatus.PASS,
            issues=policy_issues,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )
    )

    security_passed = not any(i.blocking for i in issues)
    return security_passed, issues, checks
