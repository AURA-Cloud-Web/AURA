"""Stage 14.1: Validation Feedback Normalization, Deduplication, Grouping & Privacy Sanitization."""
from __future__ import annotations

import hashlib
import re
from typing import Iterable

from pipeline.plan_validation.issue_codes import ISSUE_SPECS, IssueCode
from pipeline.plan_validation.schemas import PlanValidationResult, ValidationIssue

from .repairability import classify_repairability
from .root_cause_analyzer import localize_root_cause
from .schemas import CorrectionInput, RepairTask


# Patterns for restricted folder names / private tokens that must never leak into repair prompts
_RESTRICTED_PATH_RE = re.compile(
    r"\b(?:faculty|admin|staff|confidential|private|internal|hr|payroll|salary)[/\w\-\.]*",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_STUDENT_ID_RE = re.compile(r"\b20\d{7}\b")

# Pairs of issue codes whose naive simultaneous application can conflict
_CONFLICTING_ISSUE_PAIRS: tuple[frozenset[IssueCode], ...] = (
    frozenset({IssueCode.EXPLICIT_RESTRICTION_VIOLATED, IssueCode.UNJUSTIFIED_HARD_FOLDER_RESTRICTION}),
    frozenset({IssueCode.BROAD_FALLBACK_DISALLOWED_BY_RESTRICTION, IssueCode.UNJUSTIFIED_HARD_FOLDER_RESTRICTION}),
    frozenset({IssueCode.MISSING_REQUIRED_REQUIREMENT, IssueCode.UNSUPPORTED_ADDITIONAL_REQUIREMENT}),
    frozenset({IssueCode.CONSTRAINT_LOST, IssueCode.UNSUPPORTED_CONSTRAINT_ADDED}),
)

_SEVERITY_RANK = {"critical": 4, "error": 3, "warning": 2, "info": 1}


def sanitize_feedback_text(
    text: str,
    *,
    allowed_roles: tuple[str, ...] = (),
    restricted_folder_ids: set[str] | frozenset[str] | None = None,
) -> str:
    """Redact restricted folder paths and PII when the user does not hold privileged roles."""
    if not text:
        return ""
    cleaned = text
    if restricted_folder_ids:
        for rf in sorted(restricted_folder_ids, key=len, reverse=True):
            if rf:
                cleaned = re.sub(re.escape(rf), "[REDACTED_RESTRICTED_FOLDER]", cleaned, flags=re.IGNORECASE)
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", cleaned)
    cleaned = _STUDENT_ID_RE.sub("[REDACTED_ID]", cleaned)
    roles_lower = {r.strip().lower() for r in allowed_roles}
    privileged = bool(roles_lower & {"admin", "faculty", "staff"})
    if not privileged:
        cleaned = _RESTRICTED_PATH_RE.sub("[REDACTED_RESTRICTED_SCOPE]", cleaned)
    return cleaned[:400]


def compute_issue_semantic_fingerprint(issue: ValidationIssue) -> str:
    """Compute a stable semantic fingerprint for a ValidationIssue.

    Independent of plan revision, timestamps, or volatile message wording.
    """
    req_part = ",".join(sorted(set(issue.requirement_ids)))
    field_part = (issue.field_path or "").strip()
    # Include stable normalized token from evidence_summary when present (strip numbers like rev=2)
    ev = re.sub(r"rev(?:ision)?\s*[=:]\s*\d+", "", issue.evidence_summary or "", flags=re.IGNORECASE)
    ev = re.sub(r"\s+", " ", ev).strip().lower()[:120]
    raw = f"{issue.code.value}|{issue.suggested_repair_type.value}|{req_part}|{field_part}|{ev}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def compute_validation_fingerprints(validation_result: PlanValidationResult) -> frozenset[str]:
    """Return the set of semantic fingerprints for all blocking issues in a validation result."""
    return frozenset(
        compute_issue_semantic_fingerprint(issue)
        for issue in validation_result.issues
        if issue.blocking
    )


def _issue_sort_key(issue: ValidationIssue) -> tuple[int, int, str, str]:
    spec = ISSUE_SPECS.get(issue.code)
    is_sec = 1 if (spec and spec.is_security) else 0
    sev_str = issue.severity.value if hasattr(issue.severity, "value") else str(issue.severity)
    sev = _SEVERITY_RANK.get(sev_str, 0)
    return (-is_sec, -sev, issue.code.value, ",".join(issue.requirement_ids))


def normalize_validation_feedback(corr_input: CorrectionInput) -> tuple[RepairTask, ...]:
    """Stage 14.1: Normalize Node 13 issues into deduplicated, grouped, sanitized RepairTasks."""
    issues: Iterable[ValidationIssue] = corr_input.validation_result.issues
    sorted_issues = sorted(issues, key=_issue_sort_key)
    allowed_roles = corr_input.authorization_scope.allowed_roles

    # Deduplicate by semantic fingerprint, merging affected reqs/fields if any duplicates exist
    by_fp: dict[str, list[ValidationIssue]] = {}
    order: list[str] = []
    for issue in sorted_issues:
        fp = compute_issue_semantic_fingerprint(issue)
        if fp not in by_fp:
            by_fp[fp] = []
            order.append(fp)
        by_fp[fp].append(issue)

    raw_tasks: list[RepairTask] = []
    for idx, fp in enumerate(order, start=1):
        group = by_fp[fp]
        primary = group[0]
        spec = ISSUE_SPECS.get(primary.code)
        all_reqs = tuple(
            sorted({r for i in group for r in i.requirement_ids if r})
        )
        all_fields = tuple(
            sorted({i.field_path for i in group if i.field_path})
        )
        all_codes = tuple(dict.fromkeys(i.code for i in group))
        repairability = classify_repairability(primary, corr_input)
        root_cause, provenance_stage = localize_root_cause(primary)

        evidence_summary = sanitize_feedback_text(
            primary.evidence_summary or primary.message,
            allowed_roles=allowed_roles,
        )
        recommended_action = sanitize_feedback_text(
            primary.suggested_repair_type.value,
            allowed_roles=allowed_roles,
        )

        sev_str = primary.severity.value if hasattr(primary.severity, "value") else str(primary.severity)
        raw_tasks.append(
            RepairTask(
                task_id=f"task_{idx:02d}_{primary.code.value.lower()}",
                semantic_fingerprint=fp,
                issue_code=primary.code,
                repair_category=primary.suggested_repair_type,
                severity=sev_str,
                blocking=any(i.blocking for i in group),
                repairability=repairability,
                root_cause=root_cause,
                provenance_stage=provenance_stage,
                affected_requirement_ids=all_reqs,
                affected_fields=all_fields,
                evidence_summary=evidence_summary,
                recommended_action=recommended_action,
                source_issue_codes=all_codes,
                is_security=bool(spec and spec.is_security),
                requires_clarification=bool(spec and spec.requires_clarification),
            )
        )

    # Detect pairwise conflicting repair tasks on overlapping requirements
    conflicts_map: dict[str, list[str]] = {t.task_id: [] for t in raw_tasks}
    for i in range(len(raw_tasks)):
        for j in range(i + 1, len(raw_tasks)):
            ti, tj = raw_tasks[i], raw_tasks[j]
            pair = frozenset({ti.issue_code, tj.issue_code})
            if pair in _CONFLICTING_ISSUE_PAIRS:
                reqs_i = set(ti.affected_requirement_ids)
                reqs_j = set(tj.affected_requirement_ids)
                if not reqs_i or not reqs_j or (reqs_i & reqs_j):
                    conflicts_map[ti.task_id].append(tj.task_id)
                    conflicts_map[tj.task_id].append(ti.task_id)

    final_tasks: list[RepairTask] = []
    for t in raw_tasks:
        c = tuple(conflicts_map[t.task_id])
        if c:
            final_tasks.append(t.model_copy(update={"conflicts_with": c}))
        else:
            final_tasks.append(t)

    return tuple(final_tasks)
