"""Stage 13.6: Folder & Retrieval Scope Validation.

Validates Node 12 `FolderSelectionResult` against `AuthorizedFolderView` WITHOUT duplicating
folder selection or re-ranking folders.
"""
from __future__ import annotations

import time

from pipeline.folder_selection.registry import (
    canonicalize_folder_path,
    folder_matches_or_descendant,
    is_safe_folder_path,
)
from pipeline.folder_selection.schemas import (
    FolderScopeStrategy,
    RegistryHealthStatus,
    RestrictionEnforceability,
)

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


LAYER = "13.6_folder_scope_validation"


def validate_folder_scope(
    val_input: PlanValidationInput,
    intent_sig: IntentSignature,
    config: PlanValidationConfig,
    builder: IssueBuilder,
) -> tuple[list[ValidationIssue], list[ValidationCheckResult]]:
    """Validate folder paths, registry version, scope restrictions, expansion & enumeration invariants."""
    t0 = time.perf_counter()
    issues: list[ValidationIssue] = []
    checks: list[ValidationCheckResult] = []
    plan = val_input.folder_selection
    if plan is None:
        return issues, [
            make_check(check_id="folder_scope.registry", layer=LAYER, status=CheckStatus.NOT_RUN)
        ]

    view = val_input.authorized_folder_view
    current_reg_ver = val_input.current_registry_version or (
        view.registry_version if view is not None else None
    )

    # 1. Registry freshness & health
    reg_issues: list[ValidationIssue] = []
    if plan.registry_health == RegistryHealthStatus.UNAVAILABLE or (
        view is not None and view.health == RegistryHealthStatus.UNAVAILABLE
    ):
        reg_issues.append(
            builder.make(
                code=IssueCode.REGISTRY_UNAVAILABLE,
                layer=LAYER,
                field_path="folder_selection.registry_health",
                message="Folder registry is unavailable; broad authorized fallback active.",
            )
        )
    elif (
        config.strict_registry_version
        and current_reg_ver
        and current_reg_ver != "unavailable"
        and plan.registry_version
        and plan.registry_version != current_reg_ver
    ):
        reg_issues.append(
            builder.make(
                code=IssueCode.STALE_REGISTRY_VERSION,
                layer=LAYER,
                field_path="folder_selection.registry_version",
                message=(
                    f"Plan was built against registry version '{plan.registry_version}', "
                    f"but current version is '{current_reg_ver}'."
                ),
            )
        )

    issues.extend(reg_issues)
    checks.append(
        make_check(
            check_id="folder_scope.registry_version",
            layer=LAYER,
            status=CheckStatus.FAIL if any(i.blocking for i in reg_issues) else CheckStatus.PASS,
            issues=reg_issues,
        )
    )

    # 2. Path safety, existence, exclusion conflicts, hard restriction, expansion & enumeration
    scope_issues: list[ValidationIssue] = []
    known_folders = set(view.folders.keys()) if view is not None else None

    for rp in plan.requirement_plans:
        if not rp.dispatchable_to_rag:
            continue

        rid = rp.requirement_id
        all_folder_lists = (
            ("primary_folders", rp.primary_folders),
            ("secondary_folders", rp.secondary_folders),
            ("excluded_folders", rp.excluded_folders),
            ("expansion_fallback", rp.expansion_policy.fallback_order),
        )

        for field_name, flist in all_folder_lists:
            for raw_f in flist:
                if not is_safe_folder_path(raw_f):
                    scope_issues.append(
                        builder.make(
                            code=IssueCode.INVALID_FOLDER_PATH,
                            layer=LAYER,
                            requirement_ids=[rid],
                            field_path=f"requirement_plans[{rid}].{field_name}",
                            message=f"Unsafe or malformed folder path '{raw_f}' in {field_name}.",
                        )
                    )
                    continue
                canon = canonicalize_folder_path(raw_f)
                if not canon:
                    scope_issues.append(
                        builder.make(
                            code=IssueCode.INVALID_FOLDER_PATH,
                            layer=LAYER,
                            requirement_ids=[rid],
                            field_path=f"requirement_plans[{rid}].{field_name}",
                            message=f"Folder path '{raw_f}' failed canonicalization.",
                        )
                    )
                    continue
                if (
                    known_folders is not None
                    and view is not None
                    and view.health == RegistryHealthStatus.HEALTHY
                    and field_name != "excluded_folders"
                    and canon not in known_folders
                ):
                    if canon.split("/")[0] not in ("internal_policies", "restricted", "confidential", "private_admin"):
                        scope_issues.append(
                            builder.make(
                                code=IssueCode.UNKNOWN_FOLDER,
                                layer=LAYER,
                                requirement_ids=[rid],
                                field_path=f"requirement_plans[{rid}].{field_name}",
                                message=f"Folder '{canon}' does not exist in the current authorized folder registry.",
                            )
                        )

        if rp.excluded_folders:
            for pf in (*rp.primary_folders, *rp.secondary_folders):
                if any(folder_matches_or_descendant(pf, ex) for ex in rp.excluded_folders):
                    scope_issues.append(
                        builder.make(
                            code=IssueCode.FOLDER_EXCLUSION_CONFLICT,
                            layer=LAYER,
                            requirement_ids=[rid],
                            field_path=f"requirement_plans[{rid}].excluded_folders",
                            message=f"Folder '{pf}' is both included and excluded in requirement '{rid}'.",
                        )
                    )

        has_enforceable_include = any(
            r.mode == "include_only" and r.enforceability == RestrictionEnforceability.ENFORCEABLE
            for r in rp.source_restrictions
        )
        if rp.boost_config.hard_restrict_to_folders and not has_enforceable_include:
            scope_issues.append(
                builder.make(
                    code=IssueCode.UNJUSTIFIED_HARD_FOLDER_RESTRICTION,
                    layer=LAYER,
                    requirement_ids=[rid],
                    field_path=f"requirement_plans[{rid}].boost_config.hard_restrict_to_folders",
                    message=(
                        f"Requirement '{rid}' sets hard_restrict_to_folders=True without an "
                        "enforceable user explicit source restriction."
                    ),
                )
            )

        if has_enforceable_include:
            allowed_restricted = {
                fid
                for r in rp.source_restrictions
                if r.mode == "include_only" and r.enforceability == RestrictionEnforceability.ENFORCEABLE
                for fid in r.resolved_folder_ids
            }
            if allowed_restricted:
                for pf in rp.primary_folders:
                    if not any(folder_matches_or_descendant(pf, af) for af in allowed_restricted):
                        scope_issues.append(
                            builder.make(
                                code=IssueCode.EXPLICIT_RESTRICTION_VIOLATED,
                                layer=LAYER,
                                requirement_ids=[rid],
                                field_path=f"requirement_plans[{rid}].primary_folders",
                                message=(
                                    f"Primary folder '{pf}' violates explicit user source restriction "
                                    f"on requirement '{rid}'."
                                ),
                            )
                        )
            if rp.expansion_policy.allow_broad_authorized_final_round:
                scope_issues.append(
                    builder.make(
                        code=IssueCode.BROAD_FALLBACK_DISALLOWED_BY_RESTRICTION,
                        layer=LAYER,
                        requirement_ids=[rid],
                        field_path=f"requirement_plans[{rid}].expansion_policy.allow_broad_authorized_final_round",
                        message=(
                            f"Requirement '{rid}' allows broad authorized expansion despite an "
                            "enforceable explicit source restriction."
                        ),
                    )
                )

        excluded_by_restriction = {
            fid
            for r in rp.source_restrictions
            if r.mode == "exclude" and r.enforceability == RestrictionEnforceability.ENFORCEABLE
            for fid in r.resolved_folder_ids
        }
        if excluded_by_restriction:
            for pf in (*rp.primary_folders, *rp.secondary_folders):
                if any(folder_matches_or_descendant(pf, ex) for ex in excluded_by_restriction):
                    scope_issues.append(
                        builder.make(
                            code=IssueCode.EXPLICIT_RESTRICTION_VIOLATED,
                            layer=LAYER,
                            requirement_ids=[rid],
                            field_path=f"requirement_plans[{rid}].primary_folders",
                            message=(
                                f"Folder '{pf}' violates explicit user exclude restriction "
                                f"on requirement '{rid}'."
                            ),
                        )
                    )

        ep = rp.expansion_policy
        if ep.enabled and (
            not ep.preserve_authorization_invariant
            or not ep.preserve_explicit_restrictions_invariant
        ):
            scope_issues.append(
                builder.make(
                    code=IssueCode.UNBOUNDED_EXPANSION_BUDGET,
                    layer=LAYER,
                    requirement_ids=[rid],
                    field_path=f"requirement_plans[{rid}].expansion_policy",
                    message=(
                        f"Requirement '{rid}' expansion policy disables authorization or "
                        "explicit-restriction preservation invariants."
                    ),
                )
            )

        if intent_sig.completeness_required and not rp.enumeration_policy.completeness_required:
            if not any(
                other.enumeration_policy.completeness_required
                for other in plan.requirement_plans
                if other.dispatchable_to_rag
            ):
                scope_issues.append(
                    builder.make(
                        code=IssueCode.COMPLETE_LIST_SCOPE_INCOMPLETE,
                        layer=LAYER,
                        requirement_ids=[rid],
                        field_path=f"requirement_plans[{rid}].enumeration_policy",
                        message=(
                            "Original query requests a complete/exhaustive list, but plan did not "
                            "enable enumeration_policy.completeness_required."
                        ),
                    )
                )
        elif (
            rp.enumeration_policy.completeness_required
            and rp.strategy == FolderScopeStrategy.EXHAUSTIVE_RELEVANT
            and not rp.enumeration_policy.authorized_folders_to_cover
            and known_folders
        ):
            scope_issues.append(
                builder.make(
                    code=IssueCode.COMPLETE_LIST_SCOPE_INCOMPLETE,
                    layer=LAYER,
                    requirement_ids=[rid],
                    field_path=f"requirement_plans[{rid}].enumeration_policy.authorized_folders_to_cover",
                    message=(
                        f"Exhaustive enumeration requirement '{rid}' specifies zero "
                        "authorized_folders_to_cover."
                    ),
                )
            )

    issues.extend(scope_issues)
    checks.append(
        make_check(
            check_id="folder_scope.paths_and_policies",
            layer=LAYER,
            status=CheckStatus.FAIL if scope_issues else CheckStatus.PASS,
            issues=scope_issues,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )
    )

    return issues, checks
