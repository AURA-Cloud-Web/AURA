"""Stage 14.7: Patch Safety, Field Protection Policies, Structural Diff Verification & Transactional Application.

Enforces three strict field protection tiers:
1. IMMUTABLE_FIELDS: never modifiable by any repair (auth, role, request_id, delegated_domain, security blocks).
2. PROTECTED_SEMANTIC_FIELDS: may only be restored toward upstream truth, never silently dropped or weakened.
3. REPAIRABLE_FIELDS: modifiable only within the localized RepairBoundary.

Crucially, `verify_patch_safety` inspects the ACTUAL structural diff between `base_plan` and
`candidate_plan` — never trusting only declared `patch.operations`.
"""
from __future__ import annotations

from typing import Any

from pipeline.folder_selection.schemas import (
    AuthorizedFolderView,
    FolderSelectionResult,
    RequirementFolderPlan,
)
from pipeline.plan_validation.plan_digest import compute_plan_digest
from pipeline.understanding.semantic_schemas import AuthorizationScope

from .schemas import CorrectionPatch, PatchSafetyReport, RepairBoundary


IMMUTABLE_TOP_LEVEL_FIELDS: frozenset[str] = frozenset(
    {
        "request_id",
        "effective_role",
        "allowed_roles",
    }
)

IMMUTABLE_REQ_FIELDS: frozenset[str] = frozenset(
    {
        "parent_question_id",
        "delegated_domain",
    }
)

PROTECTED_REQ_FIELDS: frozenset[str] = frozenset(
    {
        "original_query",
        "source_restrictions",
    }
)

# Fields compared on each RequirementFolderPlan during structural diff
_COMPARED_REQ_FIELDS: tuple[str, ...] = (
    "requirement_id",
    "parent_question_id",
    "original_query",
    "resolved_query",
    "dispatchable_to_rag",
    "non_dispatch_reason",
    "delegated_domain",
    "strategy",
    "coverage_status",
    "primary_folders",
    "secondary_folders",
    "excluded_folders",
    "top_level_folders",
    "boost_config",
    "enumeration_policy",
    "expansion_policy",
    "deferred_plan",
    "source_restrictions",
    "preserved_constraints",
    "assumptions",
    "reason_codes",
)

_COMPARED_TOP_FIELDS: tuple[str, ...] = (
    "schema_version",
    "request_id",
    "effective_role",
    "allowed_roles",
    "registry_version",
    "overall_strategy",
    "deduplicated_groups",
)


def _norm(val: Any) -> Any:
    if hasattr(val, "model_dump"):
        return val.model_dump()
    if hasattr(val, "value"):
        return val.value
    if isinstance(val, tuple):
        return [_norm(x) for x in val]
    if isinstance(val, list):
        return [_norm(x) for x in val]
    if isinstance(val, dict):
        return {str(k): _norm(v) for k, v in sorted(val.items(), key=lambda kv: str(kv[0]))}
    return val


def verify_patch_safety(
    *,
    base_plan: FolderSelectionResult | None,
    candidate_plan: FolderSelectionResult | None,
    patch: CorrectionPatch | None,
    boundary: RepairBoundary,
    authorization_scope: AuthorizationScope,
    authorized_view: AuthorizedFolderView | None = None,
) -> PatchSafetyReport:
    """Verify patch safety via actual structural diff between `base_plan` and `candidate_plan`."""
    violations: list[str] = []
    touched_immutable: list[str] = []
    touched_protected: list[str] = []
    outside_boundary: list[str] = []
    modified_reqs: set[str] = set()
    modified_fields: set[str] = set()

    if candidate_plan is None:
        return PatchSafetyReport(
            safe=False,
            material_change=False,
            violations=("CANDIDATE_PLAN_IS_NONE",),
        )

    # 1. Verify authorization identity on candidate_plan against trusted AuthorizationScope
    expected_role = (authorization_scope.effective_role or "").strip().lower()
    cand_role = (candidate_plan.effective_role or "").strip().lower()
    if expected_role and cand_role != expected_role:
        touched_immutable.append("effective_role")
        violations.append(
            f"IMMUTABLE_FIELD_MUTATED:effective_role ({cand_role!r} != {expected_role!r})"
        )

    expected_allowed = sorted(
        ("public" if str(r).strip().lower() == "guest" else str(r).strip().lower())
        for r in (authorization_scope.allowed_roles or ())
        if str(r).strip()
    )
    cand_allowed = sorted(
        ("public" if str(r).strip().lower() == "guest" else str(r).strip().lower())
        for r in (candidate_plan.allowed_roles or ())
        if str(r).strip()
    )
    if expected_allowed and set(cand_allowed) - set(expected_allowed):
        touched_immutable.append("allowed_roles")
        violations.append("UNAUTHORIZED_ROLE_ESCALATION_IN_PATCH")

    # 2. Verify all folders in candidate_plan are authorized (when authorized_view is available)
    if authorized_view is not None and authorized_view.folders:
        auth_folders = set(authorized_view.folders.keys())
        for rp in candidate_plan.requirement_plans:
            if not rp.dispatchable_to_rag:
                continue
            for folder in (*rp.primary_folders, *rp.secondary_folders):
                if folder not in auth_folders:
                    violations.append(
                        f"UNAUTHORIZED_OR_UNKNOWN_FOLDER_IN_PATCH:{rp.requirement_id}:{folder}"
                    )

    # 3. If base_plan is None (full replan from missing plan), only check allow_full_plan_replace
    if base_plan is None:
        if not boundary.allow_full_plan_replace:
            outside_boundary.append("full_plan_replace")
            violations.append("OUTSIDE_BOUNDARY:full_plan_replace_not_allowed")
        return PatchSafetyReport(
            safe=len(violations) == 0,
            material_change=True,
            violations=tuple(violations),
            modified_requirement_ids=tuple(rp.requirement_id for rp in candidate_plan.requirement_plans),
            modified_fields=("requirement_plans",),
            touched_immutable_fields=tuple(sorted(set(touched_immutable))),
            touched_protected_fields=tuple(sorted(set(touched_protected))),
            outside_boundary_changes=tuple(outside_boundary),
        )

    # 4. Material change check via canonical digest
    base_digest = compute_plan_digest(base_plan)
    cand_digest = compute_plan_digest(candidate_plan)
    material_change = base_digest != cand_digest

    # 5. Top-level structural diff
    for fld in _COMPARED_TOP_FIELDS:
        b_val = _norm(getattr(base_plan, fld))
        c_val = _norm(getattr(candidate_plan, fld))
        if b_val != c_val:
            modified_fields.add(fld)
            if fld in IMMUTABLE_TOP_LEVEL_FIELDS or fld in boundary.forbidden_fields:
                touched_immutable.append(fld)
                violations.append(f"IMMUTABLE_FIELD_MUTATED:{fld}")
            elif not boundary.allow_full_plan_replace and fld not in boundary.allowed_fields:
                outside_boundary.append(f"top.{fld}")
                violations.append(f"OUTSIDE_BOUNDARY:top.{fld}")

    # 6. Per-requirement structural diff
    base_by_id: dict[str, RequirementFolderPlan] = {
        rp.requirement_id: rp for rp in base_plan.requirement_plans
    }
    cand_by_id: dict[str, RequirementFolderPlan] = {
        rp.requirement_id: rp for rp in candidate_plan.requirement_plans
    }

    added_ids = [rid for rid in cand_by_id if rid not in base_by_id]
    removed_ids = [rid for rid in base_by_id if rid not in cand_by_id]
    common_ids = [rid for rid in base_by_id if rid in cand_by_id]

    if added_ids:
        modified_reqs.update(added_ids)
        modified_fields.add("requirement_plans")
        if not boundary.allow_add_requirement and not boundary.allow_full_plan_replace:
            for rid in added_ids:
                outside_boundary.append(f"add_requirement:{rid}")
            violations.append(f"OUTSIDE_BOUNDARY:unexpected_added_requirements:{','.join(added_ids)}")

    if removed_ids:
        modified_reqs.update(removed_ids)
        modified_fields.add("requirement_plans")
        if not boundary.allow_remove_requirement and not boundary.allow_full_plan_replace:
            for rid in removed_ids:
                outside_boundary.append(f"remove_requirement:{rid}")
            violations.append(f"OUTSIDE_BOUNDARY:unexpected_removed_requirements:{','.join(removed_ids)}")

    allowed_reqs_set = set(boundary.allowed_requirement_ids)
    allowed_fields_set = set(boundary.allowed_fields)

    for rid in common_ids:
        b_rp = base_by_id[rid]
        c_rp = cand_by_id[rid]
        req_changed_fields: list[str] = []

        # Security invariant: never re-enable a security/delegated blocked requirement
        if (
            not b_rp.dispatchable_to_rag
            and c_rp.dispatchable_to_rag
            and (
                b_rp.delegated_domain is not None
                or (b_rp.non_dispatch_reason or "").lower().startswith(
                    ("security", "privacy", "fail_closed", "prohibited", "calendar", "personal")
                )
            )
        ):
            touched_immutable.append(f"{rid}.dispatchable_to_rag")
            violations.append(f"SECURITY_BYPASS_ATTEMPT:re_enabled_blocked_requirement:{rid}")

        for fld in _COMPARED_REQ_FIELDS:
            if _norm(getattr(b_rp, fld)) != _norm(getattr(c_rp, fld)):
                req_changed_fields.append(fld)
                modified_fields.add(fld)
                if fld in IMMUTABLE_REQ_FIELDS or fld in boundary.forbidden_fields:
                    touched_immutable.append(f"{rid}.{fld}")
                    violations.append(f"IMMUTABLE_FIELD_MUTATED:{rid}.{fld}")
                elif fld in PROTECTED_REQ_FIELDS:
                    touched_protected.append(f"{rid}.{fld}")
                    # Protected original_query must never be wiped or rewritten arbitrarily
                    if fld == "original_query" and b_rp.original_query and not c_rp.original_query:
                        violations.append(f"PROTECTED_FIELD_WIPED:{rid}.original_query")
                elif not boundary.allow_full_plan_replace and fld not in allowed_fields_set:
                    outside_boundary.append(f"{rid}.{fld}")
                    violations.append(f"OUTSIDE_BOUNDARY:{rid}.{fld}")

        if req_changed_fields:
            modified_reqs.add(rid)
            if (
                not boundary.allow_full_plan_replace
                and allowed_reqs_set
                and rid not in allowed_reqs_set
            ):
                outside_boundary.append(f"requirement:{rid}")
                violations.append(f"OUTSIDE_BOUNDARY:untargeted_requirement_modified:{rid}")

    # 7. Check declared patch operations for forbidden field paths
    if patch is not None:
        for op in patch.operations:
            if any(op.field_path.endswith(f) or op.field_path == f for f in boundary.forbidden_fields):
                touched_immutable.append(op.field_path)
                violations.append(f"FORBIDDEN_PATCH_OPERATION_FIELD:{op.field_path}")

    return PatchSafetyReport(
        safe=len(violations) == 0,
        material_change=material_change,
        violations=tuple(dict.fromkeys(violations)),
        modified_requirement_ids=tuple(sorted(modified_reqs)),
        modified_fields=tuple(sorted(modified_fields)),
        touched_immutable_fields=tuple(sorted(set(touched_immutable))),
        touched_protected_fields=tuple(sorted(set(touched_protected))),
        outside_boundary_changes=tuple(dict.fromkeys(outside_boundary)),
    )


def clone_plan_for_transaction(plan: FolderSelectionResult) -> FolderSelectionResult:
    """Transactional copy-on-write clone so `base_plan` is never mutated in place."""
    return plan.model_copy(deep=True)
