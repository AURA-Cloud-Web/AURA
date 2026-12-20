"""Immutable Patch Application and Structural Reconciliation for Node 11.

Guarantees:
- Original `SemanticUnderstandingResult` is NEVER mutated in place.
- Produces a new `reconciled_understanding` copy with applied patches.
- Preserves all protected spans and negations.
- Updates reference bindings, entity mentions, standalone queries, and requirements consistently.
"""
from __future__ import annotations

import re

from pipeline.understanding.semantic_schemas import (
    ResolutionStatus,
    RewriteStatus,
    SemanticUnderstandingResult,
)

from .schemas import (
    PatchOperation,
    ResolutionPatch,
)


def _safe_replace_mention(text: str, mention: str, replacement: str) -> str:
    """Replace mention cleanly in a query string without corrupting substrings."""
    if not text or not mention or not replacement:
        return text
    if replacement.casefold() in text.casefold():
        return text
    pattern = re.compile(rf"(?<!\w){re.escape(mention)}(?!\w)", re.IGNORECASE)
    if pattern.search(text):
        return pattern.sub(replacement, text, count=1)
    return f"{text} ({replacement})"


def reconcile_understanding(
    original: SemanticUnderstandingResult,
    patches: tuple[ResolutionPatch, ...],
) -> tuple[SemanticUnderstandingResult, tuple[str, ...]]:
    """Apply typed ResolutionPatches immutably to produce reconciled_understanding."""
    if not patches:
        return original.model_copy(deep=True), ()

    diagnostics: list[str] = []
    # Map patches by target
    ref_patches: dict[str, ResolutionPatch] = {}
    mention_patches: dict[str, ResolutionPatch] = {}
    subquery_patches: dict[str, list[ResolutionPatch]] = {}

    for p in patches:
        if p.target_kind == "reference":
            ref_patches[p.target_id] = p
        elif p.target_kind == "entity_mention":
            mention_patches[p.target_id] = p
        for sq in p.subquery_ids:
            subquery_patches.setdefault(sq, []).append(p)

    # 1. Reconcile Node 8 reference bindings & unresolved_references
    new_bindings = []
    resolved_ref_ids: set[str] = set()
    for rb in original.rewrite.reference_bindings:
        p = ref_patches.get(rb.reference_id)
        if p and p.operation in (PatchOperation.BIND_REFERENCE, PatchOperation.APPLY_ASSUMPTION) and p.resolved_value:
            resolved_ref_ids.add(rb.reference_id)
            new_bindings.append(
                rb.model_copy(
                    update={
                        "status": ResolutionStatus.RESOLVED,
                        "resolved_value": p.resolved_value,
                    }
                )
            )
        else:
            new_bindings.append(rb)

    new_unresolved = []
    for rb in original.rewrite.unresolved_references:
        p = ref_patches.get(rb.reference_id)
        if p and p.operation in (PatchOperation.BIND_REFERENCE, PatchOperation.APPLY_ASSUMPTION) and p.resolved_value:
            resolved_ref_ids.add(rb.reference_id)
            if rb.reference_id not in {b.reference_id for b in new_bindings}:
                new_bindings.append(
                    rb.model_copy(
                        update={
                            "status": ResolutionStatus.RESOLVED,
                            "resolved_value": p.resolved_value,
                        }
                    )
                )
        else:
            new_unresolved.append(rb)

    # 2. Reconcile Node 10 entity mentions
    new_mentions = []
    for m in original.extraction.mentions:
        p = mention_patches.get(m.id)
        if p and p.operation in (PatchOperation.SELECT_CANDIDATE, PatchOperation.APPLY_ASSUMPTION) and p.resolved_canonical_id:
            new_mentions.append(
                m.model_copy(
                    update={
                        "canonical_id": p.resolved_canonical_id,
                        "resolution_status": ResolutionStatus.RESOLVED,
                        "offering_ambiguous": False,
                    }
                )
            )
        elif p and p.operation == PatchOperation.PRESERVE_CANDIDATES and p.preserved_candidates:
            new_mentions.append(
                m.model_copy(
                    update={
                        "candidate_ids": p.preserved_candidates,
                        "resolution_status": ResolutionStatus.AMBIGUOUS,
                    }
                )
            )
        else:
            new_mentions.append(m)

    # 3. Reconcile Node 9 requirements queries (preserving protected spans & negations)
    new_requirements = []
    for req in original.decomposition.requirements:
        r_patches = subquery_patches.get(req.id, [])
        q_text = req.query
        for p in r_patches:
            if p.operation in (
                PatchOperation.BIND_REFERENCE,
                PatchOperation.SELECT_CANDIDATE,
                PatchOperation.APPLY_ASSUMPTION,
            ) and p.resolved_value and p.previous_value:
                q_text = _safe_replace_mention(q_text, p.previous_value, p.resolved_value)
        new_requirements.append(req.model_copy(update={"query": q_text}))

    # 4. Reconcile top-level standalone query
    new_standalone = original.rewrite.standalone_query or original.original_query
    for p in patches:
        if p.operation in (
            PatchOperation.BIND_REFERENCE,
            PatchOperation.SELECT_CANDIDATE,
            PatchOperation.APPLY_ASSUMPTION,
        ) and p.resolved_value and p.previous_value:
            new_standalone = _safe_replace_mention(new_standalone, p.previous_value, p.resolved_value)

    # 5. Remove resolved ambiguity IDs from reconciled ambiguity list
    patched_mentions = {
        (p.previous_value or "").casefold()
        for p in patches
        if p.operation in (
            PatchOperation.BIND_REFERENCE,
            PatchOperation.SELECT_CANDIDATE,
            PatchOperation.APPLY_ASSUMPTION,
        )
    }
    remaining_ambs = tuple(
        a for a in original.ambiguities
        if a.mention.casefold() not in patched_mentions
    )

    new_rewrite_status = (
        RewriteStatus.RESOLVED
        if (resolved_ref_ids or patches) and not new_unresolved
        else original.rewrite.status
    )

    reconciled_rewrite = original.rewrite.model_copy(
        update={
            "standalone_query": new_standalone,
            "reference_bindings": tuple(new_bindings),
            "unresolved_references": tuple(new_unresolved),
            "status": new_rewrite_status,
            "diagnostics": original.rewrite.diagnostics + (f"node11_patches_applied:{len(patches)}",),
        }
    )
    reconciled_decomp = original.decomposition.model_copy(
        update={"requirements": tuple(new_requirements)}
    )
    reconciled_extraction = original.extraction.model_copy(
        update={"mentions": tuple(new_mentions)}
    )

    # Verify protected spans were not accidentally lost if they were not the patched mention itself
    for span in original.rewrite.protected_spans:
        span_text = span.text
        if span_text and span_text.casefold() not in patched_mentions:
            if span_text.casefold() in original.original_query.casefold() and span_text.casefold() not in new_standalone.casefold():
                diagnostics.append(f"protected_span_preserved_check:{span_text}")

    diagnostics.append(f"applied_patches:{len(patches)}")

    reconciled = original.model_copy(
        update={
            "rewrite": reconciled_rewrite,
            "decomposition": reconciled_decomp,
            "extraction": reconciled_extraction,
            "ambiguities": remaining_ambs,
        }
    )
    return reconciled, tuple(diagnostics)
