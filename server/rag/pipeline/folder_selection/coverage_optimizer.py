"""Stage 12.5: Requirement Coverage Optimization & Retrieval Group Deduplication.

Constructs a per-requirement folder compatibility matrix, runs greedy bounded weighted
set cover to maximize attribute + entity coverage across authorized folders, determines
PlanningCoverageStatus, and deduplicates identical folder-scope operations while
preserving per-requirement attribution.
"""
from __future__ import annotations

import math

from .config import FolderSelectionConfig
from .registry import folder_matches_or_descendant
from .schemas import (
    DeduplicatedRetrievalGroup,
    FolderCandidateScore,
    NormalizedRequirementInput,
    PlanningCoverageStatus,
    RequirementCoverageAssessment,
    RequirementFolderPlan,
)


def _compute_normalized_entropy(scores: list[float]) -> float:
    """Normalized Shannon entropy in [0, 1] over top candidate scores."""
    positive = [s for s in scores if s > 0.0]
    if len(positive) <= 1:
        return 0.0
    total = sum(positive)
    probs = [s / total for s in positive]
    h = -sum(p * math.log(p) for p in probs if p > 0.0)
    max_h = math.log(len(positive))
    return round(h / max_h, 4) if max_h > 0.0 else 0.0


def optimize_requirement_coverage(
    req: NormalizedRequirementInput,
    ranked_candidates: tuple[FolderCandidateScore, ...],
    config: FolderSelectionConfig,
) -> RequirementCoverageAssessment:
    """Stage 12.5: Greedy bounded weighted coverage over ranked authorized folders."""
    if not req.is_dispatchable_to_rag:
        return RequirementCoverageAssessment(
            requirement_id=req.requirement_id,
            status=PlanningCoverageStatus.BLOCKED,
            diagnostics=(req.non_dispatch_reason or "non_dispatchable",),
        )

    if req.depends_on and not ranked_candidates:
        return RequirementCoverageAssessment(
            requirement_id=req.requirement_id,
            status=PlanningCoverageStatus.DEFERRED,
            diagnostics=("waiting_for_upstream_dependency_binding",),
        )

    viable = [c for c in ranked_candidates if c.eligible and c.final_score >= config.min_candidate_score]
    if not viable:
        return RequirementCoverageAssessment(
            requirement_id=req.requirement_id,
            status=PlanningCoverageStatus.UNKNOWN,
            uncovered_attributes=req.requested_attributes,
            uncovered_entities=tuple(
                str(m.get("surface_form") or m.get("normalized_form") or "")
                for m in req.entity_mentions
                if m.get("surface_form") or m.get("normalized_form")
            ),
            fallback_to_broad=True,
            diagnostics=("no_viable_candidates_above_threshold",),
        )

    top_score = viable[0].final_score
    second_score = viable[1].final_score if len(viable) > 1 else 0.0
    margin = round(top_score - second_score, 4)
    entropy = _compute_normalized_entropy([c.final_score for c in viable[:6]])

    target_attrs = {a.lower() for a in req.requested_attributes}
    target_entities = {c.upper() for c in req.course_codes} | {
        str(m.get("surface_form") or "").lower()
        for m in req.entity_mentions
        if m.get("surface_form")
    }

    max_primary = (
        config.max_exhaustive_folders
        if req.completeness_required
        else config.max_primary_folders
    )

    # Greedy weighted coverage: pick folders that maximize (marginal attribute/entity gain + score)
    selected_primary: list[FolderCandidateScore] = []
    covered_attrs: set[str] = set()
    covered_ents: set[str] = set()
    remaining = list(viable)

    while remaining and len(selected_primary) < max_primary:
        best_idx = -1
        best_gain = -1.0
        for i, cand in enumerate(remaining):
            # Avoid selecting a redundant parent when a child is already selected (or vice versa)
            if any(
                folder_matches_or_descendant(cand.folder_id, s.folder_id)
                or folder_matches_or_descendant(s.folder_id, cand.folder_id)
                for s in selected_primary
            ):
                continue

            cand_attrs = {a.lower() for a in cand.covered_attributes}
            cand_ents = {e.lower() for e in cand.covered_entities} | {e.upper() for e in cand.covered_entities}
            new_attrs = len((cand_attrs & target_attrs) - covered_attrs) if target_attrs else 0
            new_ents = len((cand_ents & target_entities) - covered_ents) if target_entities else 0

            # Stop adding extra folders if no new coverage AND score is far below top_score
            if selected_primary and new_attrs == 0 and new_ents == 0:
                if not req.completeness_required and cand.final_score < top_score * config.multi_folder_score_ratio:
                    continue
                if req.completeness_required and cand.final_score < top_score * 0.45:
                    continue

            gain = cand.final_score + 0.25 * new_attrs + 0.30 * new_ents
            if gain > best_gain:
                best_gain = gain
                best_idx = i

        if best_idx < 0:
            break
        chosen = remaining.pop(best_idx)
        selected_primary.append(chosen)
        covered_attrs.update(a.lower() for a in chosen.covered_attributes)
        covered_ents.update(e.lower() for e in chosen.covered_entities)
        covered_ents.update(e.upper() for e in chosen.covered_entities)

    primary_ids = tuple(c.folder_id for c in selected_primary)
    primary_set = set(primary_ids)

    # Secondary folders: remaining viable folders for soft secondary boost / Round-1 expansion
    secondary_ids = tuple(
        c.folder_id
        for c in viable
        if c.folder_id not in primary_set
    )[: config.max_secondary_folders]

    uncovered_attrs = tuple(sorted(a for a in target_attrs if a not in covered_attrs))
    uncovered_ents = tuple(sorted(
        e for e in target_entities
        if e.lower() not in covered_ents and e.upper() not in covered_ents
    ))
    total_targets = len(target_attrs) + len(target_entities)
    covered_targets = (len(target_attrs) - len(uncovered_attrs)) + (len(target_entities) - len(uncovered_ents))
    coverage_ratio = round(covered_targets / total_targets, 4) if total_targets > 0 else (1.0 if primary_ids else 0.0)

    # Determine coverage status
    fallback_broad = False
    diagnostics: list[str] = []
    if req.depends_on:
        status = PlanningCoverageStatus.DEFERRED
        diagnostics.append("multi_hop_dependency_present")
    elif not primary_ids:
        status = PlanningCoverageStatus.UNKNOWN
        fallback_broad = True
        diagnostics.append("no_primary_folders_selected")
    elif top_score < config.focused_min_top_score and entropy >= config.broad_fallback_entropy_threshold:
        status = PlanningCoverageStatus.PARTIALLY_SUPPORTED
        fallback_broad = True
        diagnostics.append("high_entropy_low_top_score_broad_fallback")
    elif uncovered_attrs or uncovered_ents:
        status = PlanningCoverageStatus.PARTIALLY_SUPPORTED
        diagnostics.append("partial_attribute_or_entity_coverage")
    else:
        status = PlanningCoverageStatus.SUPPORTED

    return RequirementCoverageAssessment(
        requirement_id=req.requirement_id,
        status=status,
        selected_primary_folders=primary_ids,
        selected_secondary_folders=secondary_ids,
        covered_attributes=tuple(sorted(covered_attrs)),
        uncovered_attributes=uncovered_attrs,
        covered_entities=tuple(sorted({e for c in selected_primary for e in c.covered_entities})),
        uncovered_entities=uncovered_ents,
        coverage_ratio=coverage_ratio,
        top_score=top_score,
        score_entropy=entropy,
        score_margin=margin,
        fallback_to_broad=fallback_broad,
        diagnostics=tuple(diagnostics),
    )


def deduplicate_retrieval_groups(
    plans: tuple[RequirementFolderPlan, ...],
) -> tuple[DeduplicatedRetrievalGroup, ...]:
    """Deduplicate compatible retrieval scopes across requirements while preserving attribution.

    Requirements with identical strategy, primary folder set, exclusion set, and hard-restriction
    mode share a single deduplicated retrieval group; their secondary fallback folders are merged
    in deterministic first-seen order.
    """
    from .schemas import FolderScopeStrategy

    groups_map: dict[
        tuple[str, tuple[str, ...], tuple[str, ...], bool],
        dict[str, object],
    ] = {}
    order: list[tuple[str, tuple[str, ...], tuple[str, ...], bool]] = []

    for plan in plans:
        if not plan.dispatchable_to_rag:
            continue
        key = (
            plan.strategy.value,
            tuple(sorted(plan.primary_folders)),
            tuple(sorted(plan.excluded_folders)),
            plan.boost_config.hard_restrict_to_folders,
        )
        if key not in groups_map:
            groups_map[key] = {
                "req_ids": [],
                "primary": plan.primary_folders,
                "secondary": list(plan.secondary_folders),
            }
            order.append(key)
        else:
            existing_sec: list[str] = groups_map[key]["secondary"]  # type: ignore[assignment]
            primary_set = set(groups_map[key]["primary"])  # type: ignore[arg-type]
            for sf in plan.secondary_folders:
                if sf not in existing_sec and sf not in primary_set:
                    existing_sec.append(sf)
        groups_map[key]["req_ids"].append(plan.requirement_id)  # type: ignore[union-attr]

    result: list[DeduplicatedRetrievalGroup] = []
    for idx, key in enumerate(order, start=1):
        strategy_val = key[0]
        entry = groups_map[key]
        result.append(
            DeduplicatedRetrievalGroup(
                group_id=f"G{idx}",
                requirement_ids=tuple(entry["req_ids"]),  # type: ignore[arg-type]
                primary_folders=entry["primary"],  # type: ignore[arg-type]
                secondary_folders=tuple(entry["secondary"]),  # type: ignore[arg-type]
                strategy=FolderScopeStrategy(strategy_val),
            )
        )
    return tuple(result)
