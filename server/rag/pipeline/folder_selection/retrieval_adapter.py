"""Stage 12.7: Structured Retrieval Plan Assembly & Downstream Planned-Retrieval Adapter.

Converts FolderSelectionResult into:
1. Structured RequirementFolderPlan / FolderSelectionResult ready for Node 13 validation.
2. Backward-compatible `folder_plan` dict consumed by `pipeline.retrieval.planned_retrieval.retrieve_planned(...)`,
   preserving hierarchical primary/secondary folders, soft boost weights, explicit source restrictions,
   enumeration budgets, and expansion policies without breaking legacy callers.
"""
from __future__ import annotations

from typing import Any

from .schemas import (
    FolderScopeStrategy,
    FolderSelectionResult,
    RequirementFolderPlan,
)


def top_level_categories_for_folders(folder_ids: tuple[str, ...]) -> tuple[str, ...]:
    seen: list[str] = []
    for fid in folder_ids:
        top = fid.split("/", 1)[0]
        if top and top not in seen:
            seen.append(top)
    return tuple(seen)


def _entities_dict_for_plan(plan: RequirementFolderPlan) -> dict[str, Any]:
    entities: dict[str, Any] = {}
    preserved = plan.preserved_constraints or {}
    codes = preserved.get("course_codes") or ()
    if codes:
        entities["course_code"] = codes[0]
    progs = preserved.get("programmes") or ()
    if progs:
        entities["program_name"] = progs[0]
    years = preserved.get("academic_years") or ()
    if years:
        entities["academic_year"] = years[0]
    return entities


def to_planned_retrieval_plan(
    result: FolderSelectionResult,
    *,
    intent: str = "public_rag",
) -> dict[str, Any]:
    """Convert a FolderSelectionResult into the `folder_plan` dict expected by `retrieve_planned`.

    Preserves full hierarchical `primary_folders`, `secondary_folders`, `excluded_folders`,
    `boost_config`, `strategy`, `enumeration_policy`, and `expansion_policy` on each sub_query
    while keeping legacy `folders` (top-level) populated for backward compatibility.
    """
    sub_queries: list[dict[str, Any]] = []
    for plan in result.dispatchable_plans:
        # Legacy top-level folders (empty when broad_authorized with no primary boost)
        legacy_folders = list(plan.top_level_folders)
        sub_queries.append({
            "requirement_id": plan.requirement_id,
            "parent_question_id": plan.parent_question_id,
            "query": plan.resolved_query or plan.original_query,
            "folders": legacy_folders,
            "hierarchical_folders": list(plan.primary_folders),
            "secondary_folders": list(plan.secondary_folders),
            "excluded_folders": list(plan.excluded_folders),
            "strategy": plan.strategy.value,
            "primary_boost": plan.boost_config.primary_boost,
            "secondary_boost": plan.boost_config.secondary_boost,
            "global_retention_ratio": plan.boost_config.global_retention_ratio,
            "hard_restrict_to_folders": plan.boost_config.hard_restrict_to_folders,
            "completeness_required": plan.enumeration_policy.completeness_required,
            "expansion_policy": plan.expansion_policy.model_dump(),
            "entities": _entities_dict_for_plan(plan),
        })

    return {
        "intent": intent,
        "safety": "safe",
        "source": "node12_ahrsp",
        "registry_version": result.registry_version,
        "overall_strategy": result.overall_strategy.value,
        "sub_queries": sub_queries,
    }


def summarize_overall_strategy(plans: tuple[RequirementFolderPlan, ...]) -> FolderScopeStrategy:
    """Choose a representative overall strategy across dispatchable requirements."""
    dispatchable = [p for p in plans if p.dispatchable_to_rag]
    if not dispatchable:
        return FolderScopeStrategy.BROAD_AUTHORIZED
    strategies = {p.strategy for p in dispatchable}
    if FolderScopeStrategy.DEPENDENCY_AWARE in strategies:
        return FolderScopeStrategy.DEPENDENCY_AWARE
    if FolderScopeStrategy.EXHAUSTIVE_RELEVANT in strategies:
        return FolderScopeStrategy.EXHAUSTIVE_RELEVANT
    if FolderScopeStrategy.BROAD_AUTHORIZED in strategies:
        return FolderScopeStrategy.BROAD_AUTHORIZED
    if FolderScopeStrategy.MULTI_FOLDER in strategies or len(dispatchable) > 1:
        return FolderScopeStrategy.MULTI_FOLDER
    return FolderScopeStrategy.FOCUSED_SOFT_BOOST
