"""Stage 12.3: Hybrid Folder Candidate Generation (5 complementary signals).

Computes C(r) = Ca(r) ∪ Ce(r) ∪ Cl(r) ∪ Cs(r) ∪ Cg(r) strictly over the
authorization-filtered AuthorizedFolderView:
  1. Ca(r) Attribute-to-folder matching (grounded typed registry, nested paths)
  2. Ce(r) Entity-to-folder associations (reusing AuthorizedEntityIndex + registry metadata;
           never re-resolves ambiguous entities)
  3. Cl(r) Lexical folder matching (preserving course codes, acronyms, en/gu/hi/mixed)
  4. Cs(r) Semantic folder matching (optional embedding provider; degrades gracefully to UNAVAILABLE)
  5. Cg(r) Bounded relationship-based expansion (max depth 2 via folder co-occurrence / graph associations)
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any, Callable, Sequence

from .attribute_mapping import ATTRIBUTE_FOLDER_RULES
from .config import FolderSelectionConfig
from .registry import AuthorizedFolderRegistry, canonicalize_folder_path, folder_matches_or_descendant
from .schemas import (
    AuthorizedFolderView,
    NormalizedRequirementInput,
    SignalEvidence,
    SignalKind,
    SignalSupportState,
)


_LEX_TOKEN_RE = re.compile(r"[a-zA-Z0-9\u0900-\u097F\u0A80-\u0AFF]{2,}")
_STOPWORDS = frozenset({
    "what", "which", "where", "when", "who", "how", "does", "do", "is", "are",
    "was", "were", "the", "and", "for", "with", "from", "that", "this", "can",
    "tell", "give", "show", "about", "please", "list", "all", "every", "dau",
    "daiict", "university", "of", "in", "on", "to", "at", "by", "of", "an",
})

# Type alias for optional embedding function: list[str] -> list[list[float]]
EmbedFn = Callable[[Sequence[str]], Sequence[Sequence[float]]]


def _cosine_sim(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


def _match_hint_to_authorized_folders(
    hint: str,
    view: AuthorizedFolderView,
) -> tuple[str, ...]:
    """Match a hierarchical or top-level folder hint against authorized folders via canonical path segments."""
    canon = canonicalize_folder_path(hint)
    if not canon:
        return ()
    if canon in view.folders:
        return (canon,)
    # Check if any authorized folder is a descendant of the hint
    descendants = tuple(
        fid for fid in sorted(view.folders.keys())
        if folder_matches_or_descendant(fid, canon)
    )
    if descendants:
        return descendants
    # Check if an ancestor exists in the view
    parts = canon.split("/")
    for i in range(len(parts) - 1, 0, -1):
        anc = "/".join(parts[:i])
        if anc in view.folders:
            return (anc,)
    return ()


def _generate_attribute_signals(
    req: NormalizedRequirementInput,
    view: AuthorizedFolderView,
) -> dict[str, SignalEvidence]:
    """Ca(r): Grounded attribute & pattern matching to hierarchical folders."""
    query = req.resolved_query or req.original_query
    req_attr_set = {a.lower() for a in req.requested_attributes}
    acc_score: dict[str, float] = defaultdict(float)
    acc_attrs: dict[str, set[str]] = defaultdict(set)
    acc_rules: dict[str, set[str]] = defaultdict(set)

    for rule in ATTRIBUTE_FOLDER_RULES:
        attr_overlap = req_attr_set.intersection(a.lower() for a in rule.attribute_names)
        pat_matched = any(p.search(query) for p in rule.patterns)
        if not attr_overlap and not pat_matched:
            continue
        match_strength = rule.weight * (1.0 if (attr_overlap and pat_matched) else 0.90 if pat_matched else 0.85)
        matched_labels = attr_overlap or {rule.attribute_names[0]}

        for hint in rule.primary_folder_hints:
            for fid in _match_hint_to_authorized_folders(hint, view):
                acc_score[fid] = max(acc_score[fid], match_strength)
                acc_attrs[fid].update(matched_labels)
                acc_rules[fid].add(rule.rule_id)

        for hint in rule.secondary_folder_hints:
            for fid in _match_hint_to_authorized_folders(hint, view):
                acc_score[fid] = max(acc_score[fid], round(match_strength * 0.55, 4))
                acc_attrs[fid].update(matched_labels)
                acc_rules[fid].add(f"{rule.rule_id}:secondary")

    # Semester-specific boost for course policy subfolders
    if req.semesters:
        for sem in req.semesters:
            sem_low = sem.lower()
            if "autumn" in sem_low or "fall" in sem_low:
                for fid in _match_hint_to_authorized_folders("academics/course policies/autumn", view):
                    if fid in acc_score or req.course_codes:
                        acc_score[fid] = min(1.0, max(acc_score[fid], 0.70) + 0.15)
                        acc_attrs[fid].add("semester:autumn")
            elif "winter" in sem_low or "spring" in sem_low:
                for fid in _match_hint_to_authorized_folders("academics/course policies/winter", view):
                    if fid in acc_score or req.course_codes:
                        acc_score[fid] = min(1.0, max(acc_score[fid], 0.70) + 0.15)
                        acc_attrs[fid].add("semester:winter")

    out: dict[str, SignalEvidence] = {}
    for fid, raw in acc_score.items():
        clamped = min(1.0, max(0.0, raw))
        out[fid] = SignalEvidence(
            signal=SignalKind.ATTRIBUTE,
            state=SignalSupportState.SUPPORTED,
            raw_score=round(clamped, 4),
            normalized_score=round(clamped, 4),
            matched_attributes=tuple(sorted(acc_attrs[fid])),
            detail=",".join(sorted(acc_rules[fid])),
        )
    return out


def _generate_entity_signals(
    req: NormalizedRequirementInput,
    view: AuthorizedFolderView,
    registry: AuthorizedFolderRegistry,
    entity_index: Any = None,
) -> dict[str, SignalEvidence]:
    """Ce(r): Entity-to-folder associations from registry metadata and AuthorizedEntityIndex.

    Never re-resolves ambiguous entities; uses resolved canonical IDs, course codes,
    programmes, and Node 11 preserved alternatives strictly within authorized folders.
    """
    entity_assoc = registry.get_entity_folder_associations(view.allowed_roles)
    acc_score: dict[str, float] = defaultdict(float)
    acc_entities: dict[str, set[str]] = defaultdict(set)

    # 1. Exact course codes
    for code in req.course_codes:
        key = code.lower()
        matched_fids = entity_assoc.get(key, ())
        for fid in matched_fids:
            if fid in view.folders:
                acc_score[fid] = max(acc_score[fid], 0.95)
                acc_entities[fid].add(code)
        # Fallback to course policy / course description folders if code not yet in index
        if not matched_fids:
            for hint in ("academics/course policies/autumn", "academics/course policies/winter", "academics/course_descriptions"):
                for fid in _match_hint_to_authorized_folders(hint, view):
                    acc_score[fid] = max(acc_score[fid], 0.65)
                    acc_entities[fid].add(f"{code}:type_hint")

    # 2. Programmes
    for prog in req.programmes:
        p_low = prog.lower().strip()
        if not p_low:
            continue
        for assoc_key, fids in entity_assoc.items():
            if p_low == assoc_key or (len(p_low) >= 4 and p_low in assoc_key):
                for fid in fids:
                    if fid in view.folders:
                        acc_score[fid] = max(acc_score[fid], 0.85)
                        acc_entities[fid].add(prog)

    # 3. Resolved entities and Node 11 preserved candidate IDs via AuthorizedEntityIndex
    lookup_ids = list(req.resolved_entity_ids) + [
        cid for cid in req.preserved_candidate_ids if cid not in req.resolved_entity_ids
    ]
    if entity_index is not None and lookup_ids:
        records_by_id = getattr(entity_index, "_by_id", None) or {}
        role_set = frozenset(view.allowed_roles)
        for cid in lookup_ids:
            rec = records_by_id.get(cid)
            if rec is None:
                continue
            rec_auth = frozenset(
                ("public" if str(r).lower() == "guest" else str(r).lower())
                for r in (getattr(rec, "authorization_scope", ()) or ())
            )
            if rec_auth and not rec_auth.intersection(role_set):
                continue
            rec_paths = getattr(rec, "source_paths", ()) or ()
            if not rec_paths and getattr(rec, "metadata", None):
                p = rec.metadata.get("relative_path") or rec.metadata.get("source_file")
                if p:
                    rec_paths = (p,)
            for rp in rec_paths:
                fid = canonicalize_folder_path(str(rp), strip_filename=True)
                if fid and fid in view.folders:
                    acc_score[fid] = max(acc_score[fid], 0.92)
                    acc_entities[fid].add(getattr(rec, "canonical_name", cid))
            # Also match by entity_type -> canonical folder category
            etype = str(getattr(rec, "entity_type", "")).upper()
            type_hints = {
                "FACULTY": ("faculty/regular", "faculty"),
                "ALUMNI": ("alumni",),
                "COURSE": ("academics/course policies/autumn", "academics/course policies/winter", "academics/course_descriptions"),
                "COURSE_OFFERING": ("academics/course policies/autumn", "academics/course policies/winter", "academics/timetable"),
                "PROGRAMME": ("academics/programs_of_study", "academics/academic_requirements"),
                "EVENT": ("events", "announcements"),
            }.get(etype, ())
            for hint in type_hints:
                for fid in _match_hint_to_authorized_folders(hint, view):
                    acc_score[fid] = max(acc_score[fid], 0.70)
                    acc_entities[fid].add(getattr(rec, "canonical_name", cid))

    # 4. Entity mentions (resolved or ambiguous — for ambiguous mentions, map ONLY by entity_type/name match without collapsing ambiguity)
    for m in req.entity_mentions:
        norm_form = str(m.get("normalized_form") or m.get("surface_form") or "").strip().lower()
        if not norm_form:
            continue
        is_ambig = str(m.get("resolution_status", "")) in ("ambiguous", "unresolved")
        base_score = 0.72 if is_ambig else 0.88
        for fid in entity_assoc.get(norm_form, ()):
            if fid in view.folders:
                acc_score[fid] = max(acc_score[fid], base_score)
                acc_entities[fid].add(str(m.get("surface_form") or norm_form))
        etype = str(m.get("entity_type") or "").upper()
        if etype in ("FACULTY", "ALUMNI", "PROGRAMME", "EVENT"):
            hint_map = {
                "FACULTY": ("faculty/regular", "faculty"),
                "ALUMNI": ("alumni",),
                "PROGRAMME": ("academics/programs_of_study",),
                "EVENT": ("events",),
            }
            for hint in hint_map[etype]:
                for fid in _match_hint_to_authorized_folders(hint, view):
                    acc_score[fid] = max(acc_score[fid], 0.60)
                    acc_entities[fid].add(str(m.get("surface_form") or norm_form))

    out: dict[str, SignalEvidence] = {}
    for fid, raw in acc_score.items():
        clamped = min(1.0, max(0.0, raw))
        out[fid] = SignalEvidence(
            signal=SignalKind.ENTITY,
            state=SignalSupportState.SUPPORTED,
            raw_score=round(clamped, 4),
            normalized_score=round(clamped, 4),
            matched_entities=tuple(sorted(acc_entities[fid])),
            detail="entity_folder_association",
        )
    return out


def _generate_lexical_signals(
    req: NormalizedRequirementInput,
    view: AuthorizedFolderView,
) -> dict[str, SignalEvidence]:
    """Cl(r): Lexical token matching against folder paths, keywords, titles, and course codes."""
    query = req.resolved_query or req.original_query
    raw_tokens = [
        tok.lower() for tok in _LEX_TOKEN_RE.findall(query)
        if tok.lower() not in _STOPWORDS
    ]
    if not raw_tokens:
        return {}
    query_tokens = set(raw_tokens)
    # Preserve course codes & uppercase acronyms with higher weight
    acronyms = {tok.lower() for tok in re.findall(r"\b[A-Z]{2,6}\d{0,3}\b", query)}

    out: dict[str, SignalEvidence] = {}
    for fid, profile in view.folders.items():
        path_tokens = set(_LEX_TOKEN_RE.findall(fid.replace("/", " ").replace("_", " ").lower()))
        kw_tokens = set(profile.keywords)
        code_tokens = {c.lower() for c in profile.course_codes}
        title_tokens = set(_LEX_TOKEN_RE.findall(" ".join(profile.sample_titles).lower()))

        path_hits = query_tokens & path_tokens
        kw_hits = query_tokens & kw_tokens
        code_hits = query_tokens & code_tokens
        title_hits = query_tokens & title_tokens
        all_hits = path_hits | kw_hits | code_hits | title_hits
        if not all_hits:
            continue

        # Weighted Jaccard-like lexical score independent of folder doc count
        denom = max(1.0, math.sqrt(len(query_tokens)))
        weighted = (
            1.4 * len(path_hits)
            + 1.6 * len(code_hits)
            + 0.9 * len(kw_hits)
            + 0.7 * len(title_hits)
            + 0.5 * len(all_hits & acronyms)
        )
        score = min(1.0, weighted / (denom * 2.2))
        if score < 0.08:
            continue
        out[fid] = SignalEvidence(
            signal=SignalKind.LEXICAL,
            state=SignalSupportState.SUPPORTED,
            raw_score=round(score, 4),
            normalized_score=round(score, 4),
            matched_terms=tuple(sorted(all_hits)),
            detail=f"path={len(path_hits)},code={len(code_hits)},kw={len(kw_hits)}",
        )
    return out


def _generate_semantic_signals(
    req: NormalizedRequirementInput,
    view: AuthorizedFolderView,
    config: FolderSelectionConfig,
    embed_fn: EmbedFn | None,
) -> tuple[dict[str, SignalEvidence], int]:
    """Cs(r): Optional semantic similarity over authorized folder profiles.

    Degrades cleanly to empty / UNAVAILABLE when disabled or when no embedding provider is supplied.
    """
    if not config.enable_semantic_embeddings or embed_fn is None or not view.folders:
        return {}, 0
    query = req.resolved_query or req.original_query
    if not query.strip():
        return {}, 0

    fids = sorted(view.folders.keys())
    folder_texts = [
        f"{fid.replace('/', ' ')} {view.folders[fid].display_name} {' '.join(view.folders[fid].keywords[:15])}"
        for fid in fids
    ]
    try:
        vectors = embed_fn([query, *folder_texts])
        if not vectors or len(vectors) != len(fids) + 1:
            return {}, 1
    except Exception:
        return {}, 1

    q_vec = vectors[0]
    out: dict[str, SignalEvidence] = {}
    for fid, f_vec in zip(fids, vectors[1:]):
        sim = _cosine_sim(q_vec, f_vec)
        if sim >= 0.25:
            out[fid] = SignalEvidence(
                signal=SignalKind.SEMANTIC,
                state=SignalSupportState.SUPPORTED,
                raw_score=round(sim, 4),
                normalized_score=round(sim, 4),
                detail="cosine_embedding_similarity",
            )
    return out, 1


def _generate_relationship_signals(
    seed_scores: dict[str, float],
    view: AuthorizedFolderView,
    config: FolderSelectionConfig,
) -> dict[str, SignalEvidence]:
    """Cg(r): Bounded relationship-based expansion (max depth 2) over authorized folder co-occurrence."""
    if not seed_scores or config.max_relationship_hops <= 0:
        return {}
    # Take top 3 strongest seed folders for bounded graph expansion
    top_seeds = sorted(seed_scores.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    out: dict[str, SignalEvidence] = {}

    visited: set[str] = {fid for fid, _ in top_seeds}
    frontier: list[tuple[str, float, int]] = [(fid, sc, 0) for fid, sc in top_seeds]

    while frontier:
        curr_fid, curr_score, depth = frontier.pop(0)
        if depth >= config.max_relationship_hops:
            continue
        profile = view.folders.get(curr_fid)
        if profile is None:
            continue
        neighbors = list(profile.related_folder_ids[: config.max_relationship_neighbors])
        for n_fid in neighbors:
            if n_fid not in view.folders or n_fid in visited:
                continue
            visited.add(n_fid)
            hop = depth + 1
            decayed = round(min(1.0, curr_score * (0.55 if hop == 1 else 0.30)), 4)
            if decayed < 0.12:
                continue
            prev = out.get(n_fid)
            if prev is None or decayed > prev.raw_score:
                out[n_fid] = SignalEvidence(
                    signal=SignalKind.RELATIONSHIP,
                    state=SignalSupportState.SUPPORTED,
                    raw_score=decayed,
                    normalized_score=decayed,
                    hop_depth=hop,
                    detail=f"cooccurrence_from:{curr_fid}:hop={hop}",
                )
            if hop < config.max_relationship_hops:
                frontier.append((n_fid, decayed, hop))
    return out


def generate_folder_candidates(
    req: NormalizedRequirementInput,
    view: AuthorizedFolderView,
    registry: AuthorizedFolderRegistry,
    config: FolderSelectionConfig,
    *,
    entity_index: Any = None,
    embed_fn: EmbedFn | None = None,
) -> tuple[dict[str, dict[SignalKind, SignalEvidence]], int]:
    """Stage 12.3 entrypoint: compute union C(r) = Ca ∪ Ce ∪ Cl ∪ Cs ∪ Cg over authorized folders."""
    ca = _generate_attribute_signals(req, view)
    ce = _generate_entity_signals(req, view, registry, entity_index=entity_index)
    cl = _generate_lexical_signals(req, view)
    cs, emb_calls = _generate_semantic_signals(req, view, config, embed_fn)

    # Seed relationship expansion from strong primary signals
    seed_scores: dict[str, float] = {}
    for sig_map in (ca, ce, cl, cs):
        for fid, ev in sig_map.items():
            seed_scores[fid] = max(seed_scores.get(fid, 0.0), ev.normalized_score)
    cg = _generate_relationship_signals(seed_scores, view, config)

    all_candidate_fids = sorted(set(ca) | set(ce) | set(cl) | set(cs) | set(cg))
    semantic_available = bool(config.enable_semantic_embeddings and embed_fn is not None)

    combined: dict[str, dict[SignalKind, SignalEvidence]] = {}
    for fid in all_candidate_fids:
        combined[fid] = {
            SignalKind.ATTRIBUTE: ca.get(
                fid,
                SignalEvidence(signal=SignalKind.ATTRIBUTE, state=SignalSupportState.NOT_APPLICABLE),
            ),
            SignalKind.ENTITY: ce.get(
                fid,
                SignalEvidence(signal=SignalKind.ENTITY, state=SignalSupportState.NOT_APPLICABLE),
            ),
            SignalKind.LEXICAL: cl.get(
                fid,
                SignalEvidence(signal=SignalKind.LEXICAL, state=SignalSupportState.NOT_APPLICABLE),
            ),
            SignalKind.SEMANTIC: cs.get(
                fid,
                SignalEvidence(
                    signal=SignalKind.SEMANTIC,
                    state=SignalSupportState.NOT_APPLICABLE if semantic_available else SignalSupportState.UNAVAILABLE,
                ),
            ),
            SignalKind.RELATIONSHIP: cg.get(
                fid,
                SignalEvidence(signal=SignalKind.RELATIONSHIP, state=SignalSupportState.NOT_APPLICABLE),
            ),
        }
    return combined, emb_calls
