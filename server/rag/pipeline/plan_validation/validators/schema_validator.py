"""Stage 13.2: Structural Schema Validation.

Verifies required fields, schema versions, enums, unique requirement IDs, finite numeric ranges,
bounded expansion budgets, and valid status combinations.
Produces a `safe_to_inspect` gate so dependent layers never crash on malformed structures.
"""
from __future__ import annotations

import math
import time

from pipeline.folder_selection.schemas import (
    FolderScopeStrategy,
    FolderSelectionResult,
    NODE12_SCHEMA_VERSION,
    PlanningCoverageStatus,
)

from ..issue_codes import IssueCode
from ..schemas import (
    CheckStatus,
    PlanValidationConfig,
    PlanValidationInput,
    ValidationCheckResult,
    ValidationIssue,
)
from ._helpers import IssueBuilder, make_check


LAYER = "13.2_structural_schema"
_SUPPORTED_NODE12_VERSIONS = frozenset({NODE12_SCHEMA_VERSION, "1.0"})


def validate_structural_schema(
    val_input: PlanValidationInput,
    config: PlanValidationConfig,
    builder: IssueBuilder,
) -> tuple[bool, list[ValidationIssue], list[ValidationCheckResult]]:
    """Run strict structural validation. Returns (safe_to_inspect, issues, checks)."""
    t0 = time.perf_counter()
    issues: list[ValidationIssue] = []
    checks: list[ValidationCheckResult] = []
    plan = val_input.folder_selection

    # Check 1: Plan existence & type safety
    if plan is None or not isinstance(plan, FolderSelectionResult):
        iss = builder.make(
            code=IssueCode.PLAN_MISSING if plan is None else IssueCode.UNSAFE_PLAN_STRUCTURE,
            layer=LAYER,
            field_path="folder_selection",
            message="Retrieval plan is missing or not a valid FolderSelectionResult.",
        )
        issues.append(iss)
        checks.append(
            make_check(
                check_id="schema.plan_present",
                layer=LAYER,
                status=CheckStatus.FAIL,
                issues=[iss],
                detail="Plan missing or invalid type; dependent checks halted.",
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )
        )
        return False, issues, checks

    checks.append(
        make_check(
            check_id="schema.plan_present",
            layer=LAYER,
            status=CheckStatus.PASS,
            detail="FolderSelectionResult instance present.",
        )
    )

    # Check 2: Schema version & required top-level fields
    ver_issues: list[ValidationIssue] = []
    if plan.schema_version not in _SUPPORTED_NODE12_VERSIONS:
        ver_issues.append(
            builder.make(
                code=IssueCode.INVALID_SCHEMA_VERSION,
                layer=LAYER,
                field_path="folder_selection.schema_version",
                message=f"Unsupported Node 12 schema_version '{plan.schema_version}'.",
            )
        )
    if not (plan.request_id or "").strip():
        ver_issues.append(
            builder.make(
                code=IssueCode.MISSING_REQUIRED_FIELD,
                layer=LAYER,
                field_path="folder_selection.request_id",
                message="Plan request_id is empty.",
            )
        )
    if not isinstance(plan.overall_strategy, FolderScopeStrategy):
        ver_issues.append(
            builder.make(
                code=IssueCode.INVALID_ENUM_VALUE,
                layer=LAYER,
                field_path="folder_selection.overall_strategy",
                message="Invalid overall_strategy enum value.",
            )
        )
    issues.extend(ver_issues)
    checks.append(
        make_check(
            check_id="schema.top_level_fields",
            layer=LAYER,
            status=CheckStatus.FAIL if ver_issues else CheckStatus.PASS,
            issues=ver_issues,
        )
    )

    # Check 3: Requirement IDs unique, non-empty queries, numeric ranges, status combinations
    req_issues: list[ValidationIssue] = []
    seen_ids: set[str] = set()

    if not plan.requirement_plans:
        req_issues.append(
            builder.make(
                code=IssueCode.MISSING_REQUIRED_FIELD,
                layer=LAYER,
                field_path="folder_selection.requirement_plans",
                message="Plan contains zero requirement_plans.",
            )
        )

    for idx, rp in enumerate(plan.requirement_plans):
        fpath = f"requirement_plans[{idx}]"
        rid = (rp.requirement_id or "").strip()
        if not rid:
            req_issues.append(
                builder.make(
                    code=IssueCode.MISSING_REQUIRED_FIELD,
                    layer=LAYER,
                    field_path=f"{fpath}.requirement_id",
                    message="Requirement plan is missing requirement_id.",
                )
            )
        elif rid in seen_ids:
            req_issues.append(
                builder.make(
                    code=IssueCode.DUPLICATE_REQUIREMENT_ID,
                    layer=LAYER,
                    requirement_ids=[rid],
                    field_path=f"{fpath}.requirement_id",
                    message=f"Duplicate requirement_id '{rid}' in retrieval plan.",
                )
            )
        else:
            seen_ids.add(rid)

        if rp.dispatchable_to_rag and not (rp.resolved_query or "").strip():
            req_issues.append(
                builder.make(
                    code=IssueCode.EMPTY_REQUIREMENT_QUERY,
                    layer=LAYER,
                    requirement_ids=[rid] if rid else [],
                    field_path=f"{fpath}.resolved_query",
                    message=f"Dispatchable requirement '{rid}' has an empty resolved_query.",
                )
            )

        # Numeric range checks on boost_config
        bc = rp.boost_config
        numeric_fields = (
            ("primary_boost", bc.primary_boost, 1.0, config.max_primary_boost),
            ("secondary_boost", bc.secondary_boost, 1.0, config.max_secondary_boost),
            ("global_retention_ratio", bc.global_retention_ratio, 0.0, 1.0),
        )
        for fname, val, lo, hi in numeric_fields:
            if not isinstance(val, (int, float)) or not math.isfinite(val) or not (lo <= val <= hi):
                req_issues.append(
                    builder.make(
                        code=IssueCode.INVALID_NUMERIC_RANGE,
                        layer=LAYER,
                        requirement_ids=[rid] if rid else [],
                        field_path=f"{fpath}.boost_config.{fname}",
                        message=f"Field {fname}={val!r} outside valid finite range [{lo}, {hi}].",
                    )
                )

        # Expansion budget check
        ep = rp.expansion_policy
        if ep.max_rounds < 0 or ep.max_rounds > val_input.executor_capabilities.max_expansion_rounds:
            req_issues.append(
                builder.make(
                    code=IssueCode.UNBOUNDED_EXPANSION_BUDGET,
                    layer=LAYER,
                    requirement_ids=[rid] if rid else [],
                    field_path=f"{fpath}.expansion_policy.max_rounds",
                    message=(
                        f"Expansion max_rounds={ep.max_rounds} exceeds executor limit "
                        f"{val_input.executor_capabilities.max_expansion_rounds}."
                    ),
                )
            )

        # Status-combination invariants
        if rp.coverage_status == PlanningCoverageStatus.BLOCKED and rp.dispatchable_to_rag:
            req_issues.append(
                builder.make(
                    code=IssueCode.INVALID_STATUS_COMBINATION,
                    layer=LAYER,
                    requirement_ids=[rid] if rid else [],
                    field_path=f"{fpath}.coverage_status",
                    message=f"Requirement '{rid}' has coverage_status=BLOCKED but dispatchable_to_rag=True.",
                )
            )

        if rp.coverage_status == PlanningCoverageStatus.DEFERRED and rp.deferred_plan is None:
            req_issues.append(
                builder.make(
                    code=IssueCode.INVALID_STATUS_COMBINATION,
                    layer=LAYER,
                    requirement_ids=[rid] if rid else [],
                    field_path=f"{fpath}.deferred_plan",
                    message=f"Requirement '{rid}' is DEFERRED but has no deferred_plan.",
                )
            )

        if (
            rp.strategy == FolderScopeStrategy.EXHAUSTIVE_RELEVANT
            and rp.dispatchable_to_rag
            and not rp.enumeration_policy.completeness_required
        ):
            req_issues.append(
                builder.make(
                    code=IssueCode.MISSING_ENUMERATION_POLICY,
                    layer=LAYER,
                    requirement_ids=[rid] if rid else [],
                    field_path=f"{fpath}.enumeration_policy",
                    message=(
                        f"Requirement '{rid}' uses EXHAUSTIVE_RELEVANT strategy without "
                        "enumeration_policy.completeness_required=True."
                    ),
                )
            )

    issues.extend(req_issues)
    checks.append(
        make_check(
            check_id="schema.requirement_invariants",
            layer=LAYER,
            status=CheckStatus.FAIL if req_issues else CheckStatus.PASS,
            issues=req_issues,
            detail=f"Checked {len(plan.requirement_plans)} requirement plans.",
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )
    )

    # Safe to inspect only when plan is a FolderSelectionResult without duplicate requirement IDs
    has_duplicate_id = any(i.code == IssueCode.DUPLICATE_REQUIREMENT_ID for i in req_issues)
    safe_to_inspect = isinstance(plan, FolderSelectionResult) and not has_duplicate_id
    return safe_to_inspect, issues, checks
