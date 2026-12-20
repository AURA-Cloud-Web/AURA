"""Stage 12.4: Multi-Signal Folder Ranking with hard-vs-soft separation.

Principles enforced:
- Hard eligibility ONLY for: (1) authorization (present in AuthorizedFolderView),
  (2) explicit enforceable user source restrictions, (3) valid registry folder IDs.
  NEVER hard-exclude for missing metadata, low score, or filename-vs-metadata mismatch.
- Missing/unavailable signals are normalized out of the denominator (never treated as 0 penalty).
- Folder-size bias control: scoring NEVER rewards raw chunk/document count; applies gentle
  logarithmic smoothing only to avoid extreme tiny/huge distortion.
- Parent-child hierarchy awareness: prefers specific nested folders when supported, while
  avoiding duplicate parent+child inflation via canonical path-segment relationships.
- Deterministic ordering and tie-breaking: (-final_score, -depth, folder_id).
"""
from __future__ import annotations

import math

from .config import FolderSelectionConfig
from .registry import canonicalize_folder_path, folder_matches_or_descendant
from .schemas import (
    AuthorizedFolderView,
    EligibilityDecision,
    ExplicitSourceRestriction,
    FolderCandidateScore,
    FolderProfile,
    NormalizedRequirementInput,
    RestrictionEnforceability,
    SignalEvidence,
    SignalKind,
    SignalSupportState,
)


def resolve_restrictions_against_view(
    restrictions: tuple[ExplicitSourceRestriction, ...],
    view: AuthorizedFolderView,
) -> tuple[ExplicitSourceRestriction, ...]:
    """Resolve user-stated source restriction hints against the authorized view.

    If a user asks for `include_only` on a restricted/unauthorized folder (not in view),
    mark it CONTRADICTORY_UNAUTHORIZED without revealing whether the folder exists.
    """
    resolved: list[ExplicitSourceRestriction] = []
    auth_fids = sorted(view.folders.keys())
    for r in restrictions:
        matched_ids: list[str] = []
        for hint in r.target_folder_hints:
            canon = canonicalize_folder_path(hint)
            if not canon:
                continue
            for fid in auth_fids:
                if folder_matches_or_descendant(fid, canon):
                    if fid not in matched_ids:
                        matched_ids.append(fid)
        if r.mode == "include_only":
            if matched_ids:
                resolved.append(
                    r.model_copy(
                        update={
                            "resolved_folder_ids": tuple(sorted(matched_ids)),
                            "enforceability": RestrictionEnforceability.ENFORCEABLE,
                        }
                    )
                )
            elif r.target_folder_hints:
                # Could be unauthorized or nonexistent — fail closed without leaking existence
                resolved.append(
                    r.model_copy(
                        update={
                            "resolved_folder_ids": (),
                            "enforceability": RestrictionEnforceability.CONTRADICTORY_UNAUTHORIZED,
                            "reason": "requested_source_not_in_authorized_scope",
                        }
                    )
                )
            else:
                resolved.append(
                    r.model_copy(
                        update={
                            "resolved_folder_ids": (),
                            "enforceability": RestrictionEnforceability.NON_ENFORCEABLE,
                        }
                    )
                )
        else:  # exclude
            resolved.append(
                r.model_copy(
                    update={
                        "resolved_folder_ids": tuple(sorted(matched_ids)),
                        "enforceability": (
                            RestrictionEnforceability.ENFORCEABLE
                            if matched_ids
                            else RestrictionEnforceability.NON_ENFORCEABLE
                        ),
                    }
                )
            )
    return tuple(resolved)


def evaluate_hard_eligibility(
    folder_id: str,
    view: AuthorizedFolderView,
    resolved_restrictions: tuple[ExplicitSourceRestriction, ...],
) -> EligibilityDecision:
    """Apply ONLY hard eligibility rules: valid registry ID + authorization + explicit restrictions."""
    if folder_id not in view.folders:
        return EligibilityDecision(
            folder_id=folder_id,
            eligible=False,
            exclusion_reason="unauthorized_or_unknown_folder",
        )

    include_restrictions = [
        r for r in resolved_restrictions
        if r.mode == "include_only" and r.enforceability in (
            RestrictionEnforceability.ENFORCEABLE,
            RestrictionEnforceability.CONTRADICTORY_UNAUTHORIZED,
        )
    ]
    if include_restrictions:
        allowed_union: set[str] = set()
        for r in include_restrictions:
            allowed_union.update(r.resolved_folder_ids)
        if not allowed_union:
            return EligibilityDecision(
                folder_id=folder_id,
                eligible=False,
                exclusion_reason="explicit_include_restriction_unauthorized_or_empty",
                restriction_applied=True,
            )
        if not any(folder_matches_or_descendant(folder_id, target) for target in allowed_union):
            return EligibilityDecision(
                folder_id=folder_id,
                eligible=False,
                exclusion_reason="excluded_by_explicit_include_only_restriction",
                restriction_applied=True,
            )

    for r in resolved_restrictions:
        if r.mode == "exclude" and r.enforceability == RestrictionEnforceability.ENFORCEABLE:
            if any(folder_matches_or_descendant(folder_id, target) for target in r.resolved_folder_ids):
                return EligibilityDecision(
                    folder_id=folder_id,
                    eligible=False,
                    exclusion_reason=f"excluded_by_explicit_user_restriction:{r.raw_phrase}",
                    restriction_applied=True,
                )

    return EligibilityDecision(folder_id=folder_id, eligible=True)


def _assess_temporal_compatibility(
    req: NormalizedRequirementInput,
    profile: FolderProfile,
) -> SignalSupportState:
    """Soft temporal compatibility check.

    Missing metadata -> UNKNOWN (never hard-excluded).
    If folder has known filename-vs-metadata mismatches, never mark CONTRADICTED solely on metadata.
    """
    if not req.academic_years and not req.semesters:
        return SignalSupportState.NOT_APPLICABLE

    sem_state = SignalSupportState.UNKNOWN
    if req.semesters:
        if profile.semesters or "autumn" in profile.folder_id or "winter" in profile.folder_id:
            req_sems = {s.lower() for s in req.semesters}
            prof_sems = {s.lower() for s in profile.semesters}
            if "autumn" in profile.folder_id:
                prof_sems.add("autumn")
            if "winter" in profile.folder_id:
                prof_sems.add("winter")
            if req_sems.intersection(prof_sems):
                sem_state = SignalSupportState.SUPPORTED
            elif prof_sems and any(s in ("autumn", "winter") for s in req_sems) and any(s in ("autumn", "winter") for s in prof_sems):
                sem_state = SignalSupportState.CONTRADICTED

    ay_state = SignalSupportState.UNKNOWN
    if req.academic_years and profile.academic_years:
        req_ays = {y.replace(" ", "") for y in req.academic_years}
        prof_ays = {y.replace(" ", "") for y in profile.academic_years}
        if req_ays.intersection(prof_ays):
            ay_state = SignalSupportState.SUPPORTED
        elif not profile.metadata_mismatches:
            ay_state = SignalSupportState.CONTRADICTED

    if sem_state == SignalSupportState.CONTRADICTED or ay_state == SignalSupportState.CONTRADICTED:
        return SignalSupportState.CONTRADICTED
    if sem_state == SignalSupportState.SUPPORTED or ay_state == SignalSupportState.SUPPORTED:
        return SignalSupportState.SUPPORTED
    return SignalSupportState.UNKNOWN


def _size_bias_factor(profile: FolderProfile, median_chunks: float, alpha: float) -> float:
    """Control folder-size bias: never reward large folders; gently damp extreme size skew."""
    if profile.chunk_count <= 0 or median_chunks <= 0 or alpha <= 0.0:
        return 1.0
    ratio = profile.chunk_count / max(1.0, median_chunks)
    if ratio <= 1.0:
        return 1.0
    # Gentle penalty on overly broad mega-folders (> 5x median) so specific subfolders aren't drowned
    excess = math.log10(ratio)
    return round(max(0.85, 1.0 - alpha * min(1.0, excess * 0.5)), 4)


def rank_folder_candidates(
    req: NormalizedRequirementInput,
    candidate_signals: dict[str, dict[SignalKind, SignalEvidence]],
    view: AuthorizedFolderView,
    config: FolderSelectionConfig,
    resolved_restrictions: tuple[ExplicitSourceRestriction, ...],
) -> tuple[tuple[FolderCandidateScore, ...], tuple[str, ...]]:
    """Stage 12.4 entrypoint: score, deduplicate parent-child inflation, and deterministically rank folders."""
    weights = {
        SignalKind.ATTRIBUTE: config.weight_attribute,
        SignalKind.ENTITY: config.weight_entity,
        SignalKind.LEXICAL: config.weight_lexical,
        SignalKind.SEMANTIC: config.weight_semantic,
        SignalKind.RELATIONSHIP: config.weight_relationship,
    }

    # Include explicitly restricted include_only folders in evaluation even if signal match was weak
    eval_fids = set(candidate_signals.keys())
    for r in resolved_restrictions:
        if r.mode == "include_only" and r.enforceability == RestrictionEnforceability.ENFORCEABLE:
            eval_fids.update(r.resolved_folder_ids)

    chunk_counts = sorted(p.chunk_count for p in view.folders.values() if p.chunk_count > 0)
    median_chunks = float(chunk_counts[len(chunk_counts) // 2]) if chunk_counts else 1.0

    scored: list[FolderCandidateScore] = []
    excluded_fids: list[str] = []

    for fid in sorted(eval_fids):
        elig = evaluate_hard_eligibility(fid, view, resolved_restrictions)
        if not elig.eligible:
            if elig.restriction_applied:
                excluded_fids.append(fid)
            continue

        profile = view.folders[fid]
        sigs = candidate_signals.get(fid) or {
            sk: SignalEvidence(signal=sk, state=SignalSupportState.NOT_APPLICABLE)
            for sk in SignalKind
        }

        # Normalize over available & applicable signals only
        # (UNAVAILABLE signals are excluded from the denominator; SUPPORTED signals contribute)
        supported_weight = 0.0
        weighted_sum = 0.0
        available_weight = 0.0
        covered_attrs: set[str] = set()
        covered_ents: set[str] = set()
        prov_tags: list[str] = []

        for sk, w in weights.items():
            ev = sigs.get(sk)
            if ev is None or ev.state == SignalSupportState.UNAVAILABLE:
                continue
            available_weight += w
            if ev.state == SignalSupportState.SUPPORTED:
                supported_weight += w
                weighted_sum += w * ev.normalized_score
                covered_attrs.update(ev.matched_attributes)
                covered_ents.update(ev.matched_entities)
                prov_tags.append(f"{sk.value}:{ev.normalized_score:.2f}")

        if available_weight <= 0.0:
            base_score = 0.0
        elif supported_weight > 0.0:
            # Blend normalized support across supported signals and total available signals
            # so strong single-signal hits (e.g. exact course code) aren't crushed while multi-signal corroboration wins
            mean_supported = weighted_sum / supported_weight
            corroboration_ratio = weighted_sum / available_weight
            base_score = 0.60 * mean_supported + 0.40 * corroboration_ratio
        else:
            # Explicit include_only restriction with zero signal overlap gets a small floor
            base_score = 0.15 if any(
                r.mode == "include_only" and fid in r.resolved_folder_ids
                for r in resolved_restrictions
            ) else 0.0

        # Specificity bonus for nested folders that actually have direct signal support
        spec_bonus = (
            min(config.max_specificity_bonus, profile.depth * config.specificity_bonus_per_depth)
            if supported_weight > 0.0 and profile.depth > 0
            else 0.0
        )

        # Soft temporal compatibility adjustment
        temp_compat = _assess_temporal_compatibility(req, profile)
        temp_adj = 0.0
        if temp_compat == SignalSupportState.SUPPORTED:
            temp_adj = 0.06
        elif temp_compat == SignalSupportState.CONTRADICTED:
            temp_adj = -config.temporal_contradiction_penalty

        sb_factor = _size_bias_factor(profile, median_chunks, config.size_bias_smoothing_alpha)
        final = max(0.0, min(1.0, (base_score + spec_bonus + temp_adj) * sb_factor))

        scored.append(
            FolderCandidateScore(
                folder_id=fid,
                top_level_category=profile.top_level_category,
                parent_folder_id=profile.parent_folder_id,
                depth=profile.depth,
                eligible=True,
                final_score=round(final, 4),
                available_signal_weight=round(available_weight, 4),
                size_bias_factor=sb_factor,
                specificity_bonus=round(spec_bonus, 4),
                temporal_compatibility=temp_compat,
                signals=sigs,
                covered_attributes=tuple(sorted(covered_attrs)),
                covered_entities=tuple(sorted(covered_ents)),
                provenance_tags=tuple(prov_tags),
            )
        )

    # Parent-child overlap deduplication:
    # If a specific child folder scores at least as well as its ancestor (within 0.05),
    # damp the ancestor slightly so the specific subfolder ranks ahead without discarding the parent.
    score_by_fid = {c.folder_id: c.final_score for c in scored}
    adjusted: list[FolderCandidateScore] = []
    for c in scored:
        has_stronger_descendant = any(
            other_fid != c.folder_id
            and folder_matches_or_descendant(other_fid, c.folder_id)
            and other_score >= c.final_score - 0.05
            for other_fid, other_score in score_by_fid.items()
        )
        if has_stronger_descendant:
            damped = round(max(0.0, c.final_score * 0.88), 4)
            adjusted.append(c.model_copy(update={"final_score": damped}))
        else:
            adjusted.append(c)

    # Deterministic ordering & tie-breaking: highest score, deeper specificity, lexicographical folder_id
    adjusted.sort(key=lambda c: (-c.final_score, -c.depth, c.folder_id))
    ranked = tuple(
        c.model_copy(update={"rank": idx})
        for idx, c in enumerate(adjusted, start=1)
    )
    return ranked, tuple(sorted(set(excluded_fids)))
