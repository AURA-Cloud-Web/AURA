"""Stage 12.6: Adaptive Retrieval Scope Policy Engine.

Selects one of the 5 primary FolderScopeStrategy values:
  - focused_soft_boost
  - multi_folder
  - broad_authorized
  - exhaustive_relevant
  - dependency_aware
while attaching independent policies for SoftBoostConfig, EnumerationPolicy,
ExpansionPolicy, DeferredFolderPlan, and ExplicitSourceRestriction enforcement.
"""
from __future__ import annotations

from typing import Any

from .config import FolderSelectionConfig
from .dependency_planner import build_deferred_folder_plan
from .enumeration_policy import build_enumeration_policy
from .expansion_policy import build_expansion_policy
from .schemas import (
    AuthorizedFolderView,
    ExplicitSourceRestriction,
    FolderCandidateScore,
    FolderScopeStrategy,
    NormalizedRequirementInput,
    PlanningCoverageStatus,
    RegistryHealthStatus,
    RequirementCoverageAssessment,
    RestrictionEnforceability,
    SoftBoostConfig,
)


def select_scope_policy(
    *,
    req: NormalizedRequirementInput,
    coverage: RequirementCoverageAssessment,
    ranked_candidates: tuple[FolderCandidateScore, ...],
    view: AuthorizedFolderView,
    resolved_restrictions: tuple[ExplicitSourceRestriction, ...],
    config: FolderSelectionConfig,
    entity_index: Any = None,
) -> tuple[
    FolderScopeStrategy,
    tuple[str, ...],
    tuple[str, ...],
    SoftBoostConfig,
    object,  # EnumerationPolicy
    object,  # ExpansionPolicy
    object,  # DeferredFolderPlan | None
    tuple[str, ...],
]:
    """Stage 12.6: Determine strategy, final primary/secondary folders, and independent policies."""
    reason_codes: list[str] = []

    has_enforceable_include = any(
        r.mode == "include_only" and r.enforceability == RestrictionEnforceability.ENFORCEABLE
        for r in resolved_restrictions
    )
    has_contradictory_include = any(
        r.mode == "include_only"
        and r.enforceability == RestrictionEnforceability.CONTRADICTORY_UNAUTHORIZED
        for r in resolved_restrictions
    )

    primary = list(coverage.selected_primary_folders)
    secondary = list(coverage.selected_secondary_folders)

    # 1. Registry unavailable or empty authorized view -> broad_authorized degraded fallback
    if view.health == RegistryHealthStatus.UNAVAILABLE or not view.folders:
        reason_codes.append("registry_unavailable_broad_fallback")
        strategy = FolderScopeStrategy.BROAD_AUTHORIZED
        boost_cfg = SoftBoostConfig(
            primary_boost=1.0,
            secondary_boost=1.0,
            global_retention_ratio=1.0,
            min_global_candidates=config.default_min_global_candidates,
            hard_restrict_to_folders=False,
        )
        enum_pol = build_enumeration_policy(req, view, ranked_candidates, (), entity_index=entity_index)
        exp_pol = build_expansion_policy(
            primary_folders=(),
            secondary_folders=(),
            ranked_candidates=ranked_candidates,
            view=view,
            resolved_restrictions=resolved_restrictions,
            config=config,
        )
        def_plan = build_deferred_folder_plan(req, (), ())
        return strategy, (), (), boost_cfg, enum_pol, exp_pol, def_plan, tuple(reason_codes)

    # 2. Contradictory/unauthorized explicit include_only restriction -> fail closed (0 folders, hard restrict)
    if has_contradictory_include and not has_enforceable_include:
        reason_codes.append("explicit_source_restriction_unauthorized_or_empty")
        strategy = FolderScopeStrategy.FOCUSED_SOFT_BOOST
        boost_cfg = SoftBoostConfig(
            primary_boost=1.0,
            secondary_boost=1.0,
            global_retention_ratio=0.0,
            min_global_candidates=0,
            hard_restrict_to_folders=True,
        )
        enum_pol = build_enumeration_policy(req, view, (), (), entity_index=entity_index)
        exp_pol = build_expansion_policy(
            primary_folders=(),
            secondary_folders=(),
            ranked_candidates=(),
            view=view,
            resolved_restrictions=resolved_restrictions,
            config=config,
        )
        def_plan = build_deferred_folder_plan(req, (), ())
        return strategy, (), (), boost_cfg, enum_pol, exp_pol, def_plan, tuple(reason_codes)

    # 3. Determine primary FolderScopeStrategy
    if req.depends_on:
        strategy = FolderScopeStrategy.DEPENDENCY_AWARE
        reason_codes.append("dependency_aware_multi_hop")
    elif req.completeness_required:
        strategy = FolderScopeStrategy.EXHAUSTIVE_RELEVANT
        reason_codes.append("exhaustive_enumeration_required")
    elif coverage.fallback_to_broad or not primary:
        strategy = FolderScopeStrategy.BROAD_AUTHORIZED
        reason_codes.append("broad_authorized_low_confidence_or_high_entropy")
    elif len(primary) == 1 and (
        coverage.top_score >= config.focused_min_top_score
        and (coverage.score_margin >= config.focused_min_margin or not secondary)
    ):
        strategy = FolderScopeStrategy.FOCUSED_SOFT_BOOST
        reason_codes.append("focused_high_confidence_single_folder")
    else:
        strategy = FolderScopeStrategy.MULTI_FOLDER
        reason_codes.append("multi_folder_cross_domain_or_close_scores")

    # Independent EnumerationPolicy
    enum_pol = build_enumeration_policy(
        req, view, ranked_candidates, tuple(primary), entity_index=entity_index
    )
    if strategy == FolderScopeStrategy.EXHAUSTIVE_RELEVANT and enum_pol.authorized_folders_to_cover:
        # Ensure all required enumeration folders are covered in primary
        for fid in enum_pol.authorized_folders_to_cover:
            if fid not in primary and len(primary) < config.max_exhaustive_folders:
                primary.append(fid)
        secondary = [f for f in secondary if f not in set(primary)]

    # Independent SoftBoostConfig (NEVER hard-restrict unless explicit enforceable user restriction)
    if has_enforceable_include:
        reason_codes.append("explicit_user_include_only_enforced")
        boost_cfg = SoftBoostConfig(
            primary_boost=config.default_primary_boost,
            secondary_boost=config.default_secondary_boost,
            global_retention_ratio=0.0,
            min_global_candidates=0,
            hard_restrict_to_folders=True,
        )
    elif strategy == FolderScopeStrategy.BROAD_AUTHORIZED:
        boost_cfg = SoftBoostConfig(
            primary_boost=1.15 if primary else 1.0,
            secondary_boost=1.05 if secondary else 1.0,
            global_retention_ratio=1.0,
            min_global_candidates=max(10, config.default_min_global_candidates),
            hard_restrict_to_folders=False,
        )
    elif strategy == FolderScopeStrategy.EXHAUSTIVE_RELEVANT:
        boost_cfg = SoftBoostConfig(
            primary_boost=1.25,
            secondary_boost=1.10,
            global_retention_ratio=0.35,
            min_global_candidates=max(8, config.default_min_global_candidates),
            hard_restrict_to_folders=False,
        )
    else:
        boost_cfg = SoftBoostConfig(
            primary_boost=config.default_primary_boost,
            secondary_boost=config.default_secondary_boost,
            global_retention_ratio=config.default_global_retention_ratio,
            min_global_candidates=config.default_min_global_candidates,
            hard_restrict_to_folders=False,
        )

    # Independent ExpansionPolicy
    exp_pol = build_expansion_policy(
        primary_folders=tuple(primary),
        secondary_folders=tuple(secondary),
        ranked_candidates=ranked_candidates,
        view=view,
        resolved_restrictions=resolved_restrictions,
        config=config,
    )

    # Independent DeferredFolderPlan (for multi-hop dependencies)
    def_plan = build_deferred_folder_plan(
        req,
        provisional_folders=tuple(primary),
        fallback_folders=exp_pol.fallback_order[:4],
    )

    return (
        strategy,
        tuple(primary),
        tuple(secondary),
        boost_cfg,
        enum_pol,
        exp_pol,
        def_plan,
        tuple(reason_codes),
    )
