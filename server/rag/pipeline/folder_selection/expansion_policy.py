"""Bounded controlled scope expansion policy & runtime round executor for AURA Node 12.

Enforces:
- Maximum 2 expansion rounds (hard upper bound).
- Loop & progress guards: never repeats already-searched folders; terminates immediately
  if no new eligible folders remain or if explicit include_only restrictions bound the scope.
- Invariant preservation: NEVER relaxes authorization, explicit source restrictions,
  temporal constraints, or negations during expansion.
"""
from __future__ import annotations

from typing import Iterable

from .config import FolderSelectionConfig
from .folder_ranker import evaluate_hard_eligibility
from .registry import ancestor_folder_ids
from .schemas import (
    AuthorizedFolderView,
    ExpansionPolicy,
    ExpansionRoundResult,
    ExpansionStopReason,
    ExpansionTrigger,
    ExplicitSourceRestriction,
    FolderCandidateScore,
    RestrictionEnforceability,
)


def build_expansion_policy(
    *,
    primary_folders: tuple[str, ...],
    secondary_folders: tuple[str, ...],
    ranked_candidates: tuple[FolderCandidateScore, ...],
    view: AuthorizedFolderView,
    resolved_restrictions: tuple[ExplicitSourceRestriction, ...],
    config: FolderSelectionConfig,
) -> ExpansionPolicy:
    """Build a bounded ExpansionPolicy with deterministic fallback order."""
    has_hard_include = any(
        r.mode == "include_only"
        and r.enforceability in (
            RestrictionEnforceability.ENFORCEABLE,
            RestrictionEnforceability.CONTRADICTORY_UNAUTHORIZED,
        )
        for r in resolved_restrictions
    )

    primary_set = set(primary_folders)
    fallback_order: list[str] = []

    # Round 1 pool: secondary folders + immediate authorized parents of primary folders
    for fid in secondary_folders:
        if fid not in primary_set and fid not in fallback_order:
            elig = evaluate_hard_eligibility(fid, view, resolved_restrictions)
            if elig.eligible:
                fallback_order.append(fid)

    for fid in primary_folders:
        for anc in reversed(ancestor_folder_ids(fid)):
            if anc not in primary_set and anc not in fallback_order:
                elig = evaluate_hard_eligibility(anc, view, resolved_restrictions)
                if elig.eligible:
                    fallback_order.append(anc)

    # Round 2 pool: remaining ranked candidates + related co-occurring folders
    for cand in ranked_candidates:
        if cand.eligible and cand.folder_id not in primary_set and cand.folder_id not in fallback_order:
            fallback_order.append(cand.folder_id)

    for fid in primary_folders:
        prof = view.folders.get(fid)
        if prof is None:
            continue
        for rel in prof.related_folder_ids:
            if rel not in primary_set and rel not in fallback_order:
                elig = evaluate_hard_eligibility(rel, view, resolved_restrictions)
                if elig.eligible:
                    fallback_order.append(rel)

    return ExpansionPolicy(
        enabled=config.max_expansion_rounds > 0,
        max_rounds=min(2, config.max_expansion_rounds),
        low_score_threshold=config.expansion_low_score_threshold,
        fallback_order=tuple(fallback_order[:12]),
        allow_broad_authorized_final_round=not has_hard_include,
        preserve_authorization_invariant=True,
        preserve_explicit_restrictions_invariant=True,
        preserve_temporal_constraints_invariant=True,
        preserve_negations_invariant=True,
    )


def execute_expansion_round(
    *,
    policy: ExpansionPolicy,
    current_round: int,
    trigger: ExpansionTrigger,
    already_searched_folders: Iterable[str],
    view: AuthorizedFolderView,
    resolved_restrictions: tuple[ExplicitSourceRestriction, ...] = (),
    batch_size: int = 3,
) -> ExpansionRoundResult:
    """Execute one bounded expansion step with strict invariant and progress guards."""
    searched = tuple(dict.fromkeys(already_searched_folders))
    searched_set = set(searched)

    if not policy.enabled or current_round > policy.max_rounds or current_round < 1:
        return ExpansionRoundResult(
            round_number=current_round,
            trigger=trigger,
            active_folders=searched,
            stopped=True,
            stop_reason=ExpansionStopReason.MAX_ROUNDS_REACHED,
            diagnostics=("expansion_disabled_or_max_rounds_exceeded",),
        )

    if trigger not in policy.allowed_triggers:
        return ExpansionRoundResult(
            round_number=current_round,
            trigger=trigger,
            active_folders=searched,
            stopped=True,
            stop_reason=ExpansionStopReason.SUFFICIENCY_MET,
            diagnostics=(f"trigger_not_allowed:{trigger.value}",),
        )

    # Select next unseen eligible folders from fallback_order
    added: list[str] = []
    for fid in policy.fallback_order:
        if fid in searched_set or fid in added:
            continue
        elig = evaluate_hard_eligibility(fid, view, resolved_restrictions)
        if elig.eligible:
            added.append(fid)
            if len(added) >= batch_size:
                break

    if added:
        new_active = tuple(searched) + tuple(added)
        return ExpansionRoundResult(
            round_number=current_round,
            trigger=trigger,
            added_folders=tuple(added),
            expanded_to_broad_authorized=False,
            active_folders=new_active,
            stopped=False,
            diagnostics=(f"added_{len(added)}_authorized_folders",),
        )

    # Final round: allow broad authorized expansion ONLY if not bounded by explicit include_only restrictions
    if current_round == policy.max_rounds and policy.allow_broad_authorized_final_round:
        remaining_authorized = tuple(
            fid
            for fid in sorted(view.folders.keys())
            if fid not in searched_set
            and evaluate_hard_eligibility(fid, view, resolved_restrictions).eligible
        )
        if remaining_authorized:
            return ExpansionRoundResult(
                round_number=current_round,
                trigger=trigger,
                added_folders=remaining_authorized,
                expanded_to_broad_authorized=True,
                active_folders=tuple(searched) + remaining_authorized,
                stopped=True,
                stop_reason=ExpansionStopReason.ALL_AUTHORIZED_FOLDERS_EXHAUSTED,
                diagnostics=("final_round_broad_authorized_expansion",),
            )

    has_hard_include = any(
        r.mode == "include_only"
        and r.enforceability in (
            RestrictionEnforceability.ENFORCEABLE,
            RestrictionEnforceability.CONTRADICTORY_UNAUTHORIZED,
        )
        for r in resolved_restrictions
    )
    stop_reason = (
        ExpansionStopReason.EXPLICIT_RESTRICTION_BOUND
        if has_hard_include
        else ExpansionStopReason.NO_NEW_FOLDERS_AVAILABLE
    )
    return ExpansionRoundResult(
        round_number=current_round,
        trigger=trigger,
        active_folders=searched,
        stopped=True,
        stop_reason=stop_reason,
        diagnostics=(f"stopped:{stop_reason.value}",),
    )
