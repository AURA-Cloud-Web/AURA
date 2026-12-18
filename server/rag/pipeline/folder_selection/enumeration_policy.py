"""Complete-list & exhaustive enumeration policy builder for AURA Node 12."""
from __future__ import annotations

from typing import Any

from .registry import folder_matches_or_descendant
from .schemas import (
    AuthorizedFolderView,
    CompletenessStatus,
    EnumerationPolicy,
    FolderCandidateScore,
    NormalizedRequirementInput,
)


_ENTITY_TYPE_FOLDER_ROOTS: dict[str, tuple[str, ...]] = {
    "FACULTY": ("faculty/regular", "faculty/adjunct", "faculty/visiting", "faculty/distinguished", "faculty"),
    "COURSE": ("academics/course policies/autumn", "academics/course policies/winter", "academics/course_descriptions", "academics/academic_requirements"),
    "PROGRAMME": (
        "academics/programs_of_study",
        "academics/programs_of_study/undergraduate_programs",
        "academics/programs_of_study/postgraduate_programs",
        "academics/programs_of_study/doctoral_programs",
    ),
    "EVENT": ("events", "announcements"),
    "ALUMNI": ("alumni",),
}


def _count_authorized_entities(
    entity_index: Any,
    target_entity_type: str | None,
    allowed_roles: tuple[str, ...],
) -> int | None:
    if entity_index is None or not target_entity_type:
        return None
    records = getattr(entity_index, "_records", None) or getattr(entity_index, "records", None)
    if not records:
        return None
    role_set = frozenset(allowed_roles)
    target_upper = target_entity_type.upper()
    count = 0
    for rec in records:
        if str(getattr(rec, "entity_type", "")).upper() != target_upper:
            continue
        rec_auth = frozenset(
            ("public" if str(r).lower() == "guest" else str(r).lower())
            for r in (getattr(rec, "authorization_scope", ()) or ())
        )
        if not rec_auth or rec_auth.intersection(role_set):
            count += 1
    return count if count > 0 else None


def build_enumeration_policy(
    req: NormalizedRequirementInput,
    view: AuthorizedFolderView,
    ranked_candidates: tuple[FolderCandidateScore, ...],
    selected_primary: tuple[str, ...],
    *,
    entity_index: Any = None,
) -> EnumerationPolicy:
    """Build an independent EnumerationPolicy for complete-list / count queries."""
    if not req.completeness_required:
        return EnumerationPolicy(
            completeness_required=False,
            status=CompletenessStatus.NOT_REQUIRED,
        )

    target_type = req.enumeration_target_type
    canonical_count = _count_authorized_entities(entity_index, target_type, view.allowed_roles)

    folders_to_cover: list[str] = list(selected_primary)
    if target_type and target_type in _ENTITY_TYPE_FOLDER_ROOTS:
        for hint in _ENTITY_TYPE_FOLDER_ROOTS[target_type]:
            for fid in sorted(view.folders.keys()):
                if folder_matches_or_descendant(fid, hint) and fid not in folders_to_cover:
                    # Prefer leaf/specific authorized folders to avoid duplicating ancestor + child
                    if not view.folders[fid].child_folder_ids or fid == hint:
                        folders_to_cover.append(fid)

    # Also include any ranked candidate with solid score
    for c in ranked_candidates[:6]:
        if c.eligible and c.final_score >= 0.30 and c.folder_id not in folders_to_cover:
            folders_to_cover.append(c.folder_id)

    notes: list[str] = []
    if not folders_to_cover:
        status = CompletenessStatus.UNVERIFIED
        notes.append("no_authorized_enumeration_folders_found")
    elif canonical_count is not None:
        status = CompletenessStatus.COMPLETE_ENUMERABLE
        notes.append(f"canonical_authorized_entity_count={canonical_count}")
    else:
        status = CompletenessStatus.BOUNDED_PARTIAL
        notes.append("entity_index_count_unavailable_bounded_by_authorized_folders")

    return EnumerationPolicy(
        completeness_required=True,
        target_entity_type=target_type,
        canonical_entity_count=canonical_count,
        authorized_folders_to_cover=tuple(folders_to_cover),
        min_per_folder_recall_budget=15 if canonical_count and canonical_count > 10 else 10,
        status=status,
        notes=tuple(notes),
    )
