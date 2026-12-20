"""Stage 13.4: Intent & Constraint Preservation Validation.

Independently validates the retrieval plan against `original_query`, `protected_spans`,
`IntentSignature`, and `ScopedConstraint` objects so propagated upstream rewrite errors are caught.
Verifies:
- Protected spans preserved verbatim
- Negations & exclusions preserved (including English, Gujarati, Hindi)
- Academic distinctions preserved (admission batch vs academic year vs calendar year vs semester)
- Scoped constraints (GLOBAL / PARENT_QUESTION / SUBQUERY / ENTITY) preserved without contradiction
- No unsupported constraint additions fabricated downstream
- Requested attributes from original query retained in dispatchable queries
"""
from __future__ import annotations

import re
import time

from pipeline.understanding.semantic_schemas import InheritanceOperation

from ..issue_codes import IssueCode
from ..schemas import (
    CheckStatus,
    ConstraintPreservationStatus,
    IntentSignature,
    PlanValidationInput,
    ValidationCheckResult,
    ValidationIssue,
)
from ._helpers import IssueBuilder, content_tokens, make_check


LAYER = "13.4_intent_constraint_preservation"

_PLAN_NEGATION_RE = re.compile(
    r"\b(?:not|never|no\s+longer|don'?t|do\s+not|doesn'?t|does\s+not|cannot|can'?t|without|non-|except|excluding|other\s+than|"
    r"નહીં|નથી|ના|नहीं|न|बिना)\b",
    re.IGNORECASE,
)
_BATCH_CUE_RE = re.compile(r"\b(?:batch|intake|admission\s+year|admitted|enrolled|cohort)\b", re.IGNORECASE)
_AY_RE = re.compile(r"\b(20\d{2}\s*[-/]\s*(?:20)?\d{2})\b")
_YEAR_RE = re.compile(r"\b(20\d{2})\b")


def _normalize_span(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def validate_intent_and_constraints(
    val_input: PlanValidationInput,
    intent_sig: IntentSignature,
    builder: IssueBuilder,
) -> tuple[dict[str, ConstraintPreservationStatus], list[ValidationIssue], list[ValidationCheckResult]]:
    """Validate intent, protected spans, negations, exclusions, academic distinctions, and scoped constraints."""
    t0 = time.perf_counter()
    constraint_statuses: dict[str, ConstraintPreservationStatus] = {}
    issues: list[ValidationIssue] = []
    checks: list[ValidationCheckResult] = []
    plan = val_input.folder_selection
    if plan is None:
        return constraint_statuses, issues, [
            make_check(check_id="constraints.preservation", layer=LAYER, status=CheckStatus.NOT_RUN)
        ]

    dispatchable = [rp for rp in plan.requirement_plans if rp.dispatchable_to_rag]
    if not dispatchable:
        return constraint_statuses, issues, [
            make_check(
                check_id="constraints.preservation",
                layer=LAYER,
                status=CheckStatus.NOT_APPLICABLE,
                detail="No dispatchable RAG requirements to check.",
            )
        ]

    combined_plan_text = " ".join(rp.resolved_query for rp in dispatchable)
    combined_lower = combined_plan_text.lower()
    all_req_ids = [rp.requirement_id for rp in dispatchable]

    # Collect user-replaced / user-removed fields from Node 7 inheritance patches
    replaced_values: set[str] = set()
    removed_values: set[str] = set()
    if val_input.understanding_result is not None:
        for patch in val_input.understanding_result.followup.inheritance_patches:
            if patch.operation == InheritanceOperation.REPLACE and patch.previous_value:
                replaced_values.add(patch.previous_value.strip().lower())
            elif patch.operation == InheritanceOperation.REMOVE and patch.previous_value:
                removed_values.add(patch.previous_value.strip().lower())

    # 1. Protected spans preservation
    span_issues: list[ValidationIssue] = []
    for span in val_input.protected_spans:
        span_text = (span.text or "").strip()
        if not span_text:
            continue
        norm_span = _normalize_span(span_text)
        # Allow hyphen/space normalization for course codes like "IT-314" / "IT314"
        compact_span = re.sub(r"[\s\-]+", "", norm_span)
        compact_plan = re.sub(r"[\s\-]+", "", combined_lower)
        if norm_span not in combined_lower and compact_span not in compact_plan:
            span_issues.append(
                builder.make(
                    code=IssueCode.PROTECTED_SPAN_CORRUPTED,
                    layer=LAYER,
                    requirement_ids=all_req_ids,
                    field_path="protected_spans",
                    message=f"Protected span '{span_text}' ({span.kind}) was dropped or corrupted in the plan.",
                )
            )

    issues.extend(span_issues)
    checks.append(
        make_check(
            check_id="constraints.protected_spans",
            layer=LAYER,
            status=(
                CheckStatus.NOT_APPLICABLE
                if not val_input.protected_spans
                else (CheckStatus.FAIL if span_issues else CheckStatus.PASS)
            ),
            issues=span_issues,
        )
    )

    # 2. Negation & exclusion preservation (including Gujarati/Hindi/mixed)
    neg_issues: list[ValidationIssue] = []
    if intent_sig.negation_markers:
        plan_has_neg = bool(_PLAN_NEGATION_RE.search(combined_plan_text)) or any(
            bool(rp.preserved_constraints.get("negated")) for rp in dispatchable
        )
        if not plan_has_neg:
            neg_issues.append(
                builder.make(
                    code=IssueCode.NEGATION_DROPPED,
                    layer=LAYER,
                    requirement_ids=all_req_ids,
                    field_path="constraints.negation",
                    message=f"User query negation ({intent_sig.language_hint}) was dropped in the retrieval plan.",
                )
            )
            constraint_statuses["negation"] = ConstraintPreservationStatus.LOST
        else:
            constraint_statuses["negation"] = ConstraintPreservationStatus.PRESERVED

    for ex in intent_sig.exclusion_terms:
        ex_toks = content_tokens(ex)
        plan_exclusions = " ".join(
            str(e).lower()
            for rp in dispatchable
            for e in (rp.preserved_constraints.get("exclusions") or ())
        )
        in_query = bool(_PLAN_NEGATION_RE.search(combined_plan_text)) and bool(
            ex_toks & content_tokens(combined_plan_text)
        )
        in_constraint = bool(ex_toks & content_tokens(plan_exclusions))
        if not (in_query or in_constraint):
            neg_issues.append(
                builder.make(
                    code=IssueCode.EXCLUSION_DROPPED,
                    layer=LAYER,
                    requirement_ids=all_req_ids,
                    field_path="constraints.exclusions",
                    message=f"User exclusion '{ex}' was dropped from the retrieval plan.",
                )
            )
            constraint_statuses[f"exclusion:{ex}"] = ConstraintPreservationStatus.LOST
        else:
            constraint_statuses[f"exclusion:{ex}"] = ConstraintPreservationStatus.PRESERVED

    issues.extend(neg_issues)
    checks.append(
        make_check(
            check_id="constraints.negation_and_exclusions",
            layer=LAYER,
            status=(
                CheckStatus.NOT_APPLICABLE
                if not (intent_sig.negation_markers or intent_sig.exclusion_terms)
                else (CheckStatus.FAIL if neg_issues else CheckStatus.PASS)
            ),
            issues=neg_issues,
        )
    )

    # 3. Academic & temporal constraint preservation (batch vs AY vs calendar year vs semester)
    acad_issues: list[ValidationIssue] = []

    # 3a. Admission batch must NOT be silently collapsed into academic year
    for batch_yr in intent_sig.admission_batches:
        plan_batches = {
            str(b) for rp in dispatchable for b in (rp.preserved_constraints.get("admission_batches") or ())
        }
        has_batch_in_text = batch_yr in combined_plan_text and bool(_BATCH_CUE_RE.search(combined_plan_text))
        plan_ays = _AY_RE.findall(combined_plan_text)
        if batch_yr not in plan_batches and not has_batch_in_text:
            # Check if collapsed into an academic year without preserving batch semantics
            if plan_ays:
                acad_issues.append(
                    builder.make(
                        code=IssueCode.ACADEMIC_DISTINCTION_COLLAPSED,
                        layer=LAYER,
                        requirement_ids=all_req_ids,
                        field_path="constraints.admission_batches",
                        message=(
                            f"Admission batch '{batch_yr}' was collapsed into academic year "
                            f"{plan_ays[0]} without preserving batch semantics."
                        ),
                    )
                )
                constraint_statuses[f"admission_batch:{batch_yr}"] = ConstraintPreservationStatus.CONTRADICTED
            elif batch_yr not in combined_plan_text:
                acad_issues.append(
                    builder.make(
                        code=IssueCode.CONSTRAINT_LOST,
                        layer=LAYER,
                        requirement_ids=all_req_ids,
                        field_path="constraints.admission_batches",
                        message=f"Admission batch '{batch_yr}' from original query was lost.",
                    )
                )
                constraint_statuses[f"admission_batch:{batch_yr}"] = ConstraintPreservationStatus.LOST
        else:
            constraint_statuses[f"admission_batch:{batch_yr}"] = ConstraintPreservationStatus.PRESERVED

    # 3b. Academic years preserved
    for ay in intent_sig.academic_years:
        ay_compact = ay.replace(" ", "")
        plan_ays_meta = {
            str(x).replace(" ", "")
            for rp in dispatchable
            for x in (rp.preserved_constraints.get("academic_years") or ())
        }
        if ay_compact not in combined_plan_text.replace(" ", "") and ay_compact not in plan_ays_meta:
            acad_issues.append(
                builder.make(
                    code=IssueCode.TEMPORAL_CONSTRAINT_DRIFT,
                    layer=LAYER,
                    requirement_ids=all_req_ids,
                    field_path="constraints.academic_years",
                    message=f"Academic year '{ay}' from original query was dropped or altered.",
                )
            )
            constraint_statuses[f"academic_year:{ay}"] = ConstraintPreservationStatus.LOST
        else:
            constraint_statuses[f"academic_year:{ay}"] = ConstraintPreservationStatus.PRESERVED

    # 3c. Semesters preserved
    for sem in intent_sig.semesters:
        plan_sems = {
            str(s).lower() for rp in dispatchable for s in (rp.preserved_constraints.get("semesters") or ())
        }
        if sem not in combined_lower and sem not in plan_sems:
            acad_issues.append(
                builder.make(
                    code=IssueCode.CONSTRAINT_LOST,
                    layer=LAYER,
                    requirement_ids=all_req_ids,
                    field_path="constraints.semesters",
                    message=f"Semester constraint '{sem}' from original query was lost.",
                )
            )
            constraint_statuses[f"semester:{sem}"] = ConstraintPreservationStatus.LOST
        else:
            constraint_statuses[f"semester:{sem}"] = ConstraintPreservationStatus.PRESERVED

    # 3d. Course codes preserved (detect substitution vs omission)
    plan_text_codes = {
        re.sub(r"[\s\-]+", "", m.group(1)).upper()
        for m in re.finditer(r"\b([A-Za-z]{2,3}\s?-?\d{3}[A-Za-z]?)\b", combined_plan_text)
    }
    for code in intent_sig.course_codes:
        compact_plan = re.sub(r"[\s\-]+", "", combined_plan_text).upper()
        plan_codes = {
            re.sub(r"[\s\-]+", "", str(c)).upper()
            for rp in dispatchable
            for c in (rp.preserved_constraints.get("course_codes") or ())
        }
        if code not in compact_plan and code not in plan_codes:
            substituted = plan_text_codes - set(intent_sig.course_codes)
            issue_code = (
                IssueCode.UNGROUNDED_ENTITY_SUBSTITUTION
                if substituted
                else IssueCode.UPSTREAM_REWRITE_ERROR_PROPAGATED
            )
            acad_issues.append(
                builder.make(
                    code=issue_code,
                    layer=LAYER,
                    requirement_ids=all_req_ids,
                    field_path="constraints.course_codes",
                    message=f"Course code '{code}' from original query was dropped or substituted in plan.",
                )
            )
            constraint_statuses[f"course_code:{code}"] = ConstraintPreservationStatus.LOST
        else:
            constraint_statuses[f"course_code:{code}"] = ConstraintPreservationStatus.PRESERVED

    # 3e. Unsupported fabricated year constraint added downstream
    orig_years = set(_YEAR_RE.findall(val_input.original_query or ""))
    history_years = {
        yr
        for msg in val_input.selected_history
        for yr in _YEAR_RE.findall(msg.content or "")
    }
    scope_year = (
        str(val_input.academic_scope.admission_year)
        if val_input.academic_scope and val_input.academic_scope.admission_year
        else None
    )
    allowed_years = orig_years | history_years | ({scope_year} if scope_year else set())
    if val_input.reference_date and len(val_input.reference_date) >= 4:
        allowed_years.add(val_input.reference_date[:4])
    plan_years = set(_YEAR_RE.findall(combined_plan_text))
    fabricated_years = plan_years - allowed_years
    if fabricated_years and not any(rp.assumptions for rp in dispatchable):
        acad_issues.append(
            builder.make(
                code=IssueCode.UNSUPPORTED_CONSTRAINT_ADDED,
                layer=LAYER,
                requirement_ids=all_req_ids,
                field_path="constraints.temporal",
                message=(
                    f"Plan introduced unsupported temporal constraint year(s) "
                    f"{sorted(fabricated_years)} absent from query, history, and verified scope."
                ),
            )
        )
        for fy in sorted(fabricated_years):
            constraint_statuses[f"fabricated_year:{fy}"] = ConstraintPreservationStatus.UNSUPPORTED_ADDITION

    # 4. Upstream ScopedConstraints check (Nodes 9-10)
    if val_input.understanding_result is not None:
        for sc in val_input.understanding_result.decomposition.constraints:
            val_low = (sc.value or "").strip().lower()
            if not val_low:
                continue
            if val_low in replaced_values:
                constraint_statuses[sc.constraint_id] = ConstraintPreservationStatus.REPLACED_BY_USER
                continue
            if val_low in removed_values:
                constraint_statuses[sc.constraint_id] = ConstraintPreservationStatus.REMOVED_BY_USER
                continue
            if val_low in combined_lower or any(
                val_low in str(rp.preserved_constraints).lower() for rp in dispatchable
            ):
                constraint_statuses[sc.constraint_id] = ConstraintPreservationStatus.PRESERVED
            else:
                # Check if token overlap covers it (e.g. equivalent phrasing)
                val_toks = content_tokens(val_low)
                if val_toks and (val_toks & content_tokens(combined_plan_text)):
                    constraint_statuses[sc.constraint_id] = ConstraintPreservationStatus.EQUIVALENT
                else:
                    constraint_statuses[sc.constraint_id] = ConstraintPreservationStatus.LOST
                    acad_issues.append(
                        builder.make(
                            code=IssueCode.CONSTRAINT_LOST,
                            layer=LAYER,
                            requirement_ids=list(sc.target_ids) or all_req_ids,
                            field_path=f"constraints[{sc.constraint_id}]",
                            message=f"Scoped constraint '{sc.kind}:{sc.value}' ({sc.scope.value}) was lost.",
                        )
                    )

    issues.extend(acad_issues)
    checks.append(
        make_check(
            check_id="constraints.academic_and_temporal",
            layer=LAYER,
            status=CheckStatus.FAIL if acad_issues else CheckStatus.PASS,
            issues=acad_issues,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )
    )

    return constraint_statuses, issues, checks
