"""Typed DeferredFolderPlan builder and runtime binding resolver for multi-hop requirements."""
from __future__ import annotations

from typing import Mapping, Sequence

from .registry import AuthorizedFolderRegistry, canonicalize_folder_path
from .schemas import (
    AuthorizedFolderView,
    DeferredFolderPlan,
    ExplicitSourceRestriction,
    NormalizedRequirementInput,
    RestrictionEnforceability,
)
from .folder_ranker import evaluate_hard_eligibility


def build_deferred_folder_plan(
    req: NormalizedRequirementInput,
    provisional_folders: tuple[str, ...],
    fallback_folders: tuple[str, ...],
) -> DeferredFolderPlan | None:
    """Create a DeferredFolderPlan when a requirement depends on upstream hop outputs."""
    if not req.depends_on:
        return None
    expected_fields = tuple(
        str(b.get("target_field") or b.get("variable_name") or "")
        for b in req.dependency_bindings
        if b.get("target_field") or b.get("variable_name")
    )
    expected_types: list[str] = []
    q_low = (req.resolved_query or "").lower()
    if any(k in q_low for k in ("faculty", "professor", "instructor", "research", "office")):
        expected_types.append("FACULTY")
    if any(k in q_low for k in ("course", "syllabus", "prerequisite", "credit")):
        expected_types.append("COURSE")
    if any(k in q_low for k in ("programme", "program", "degree", "curriculum")):
        expected_types.append("PROGRAMME")

    return DeferredFolderPlan(
        requirement_id=req.requirement_id,
        depends_on_requirement_ids=req.depends_on,
        expected_binding_fields=expected_fields,
        expected_entity_types=tuple(expected_types),
        provisional_folders=provisional_folders,
        fallback_folders=fallback_folders,
        binding_resolved=False,
        replan_required_after_hop=True,
    )


def bind_deferred_folder_plan(
    deferred: DeferredFolderPlan,
    bound_entities: Mapping[str, Sequence[str]],
    view: AuthorizedFolderView,
    registry: AuthorizedFolderRegistry,
    resolved_restrictions: tuple[ExplicitSourceRestriction, ...] = (),
) -> DeferredFolderPlan:
    """Deterministically bind upstream hop outputs into concrete authorized folders at runtime.

    Validates every resolved folder against authorization and explicit source restrictions.
    """
    entity_assoc = registry.get_entity_folder_associations(view.allowed_roles)
    resolved_fids: list[str] = []
    clean_bound: dict[str, tuple[str, ...]] = {}

    for field, values in bound_entities.items():
        vals = tuple(str(v).strip() for v in values if str(v).strip())
        if not vals:
            continue
        clean_bound[field] = vals
        for val in vals:
            for fid in entity_assoc.get(val.lower(), ()):
                elig = evaluate_hard_eligibility(fid, view, resolved_restrictions)
                if elig.eligible and fid not in resolved_fids:
                    resolved_fids.append(fid)
            # Also allow direct canonical folder hint if bound value is a known folder
            canon = canonicalize_folder_path(val)
            if canon and canon in view.folders:
                elig = evaluate_hard_eligibility(canon, view, resolved_restrictions)
                if elig.eligible and canon not in resolved_fids:
                    resolved_fids.append(canon)

    # Fallback to provisional/fallback folders (filtered through hard eligibility) if bound entities had no direct folder hit
    if not resolved_fids:
        for fid in (*deferred.provisional_folders, *deferred.fallback_folders):
            elig = evaluate_hard_eligibility(fid, view, resolved_restrictions)
            if elig.eligible and fid not in resolved_fids:
                resolved_fids.append(fid)

    return deferred.model_copy(
        update={
            "binding_resolved": True,
            "bound_values": clean_bound,
            "resolved_folders": tuple(resolved_fids),
            "replan_required_after_hop": False,
        }
    )
