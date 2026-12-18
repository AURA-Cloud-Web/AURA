"""Stage 11.3: Bounded Authorized Evidence Collection for Node 11."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pipeline.understanding.node10_entities.candidate_lookup import (
    AuthorizedEntityIndex,
    _is_authorized,
)
from pipeline.understanding.semantic_schemas import EntityCandidate

from .schemas import (
    AmbiguityResolutionInput,
    AmbiguityType,
    EvidenceRelation,
    InventoryAmbiguityRecord,
    RankedCandidate,
    ResolutionEvidence,
)

_FACULTY_INITIALS_EXTRACT_RE = re.compile(
    r"(?:\b(?:prof\.?|dr\.?)\s+(?P<after>[A-Z]{2,3})\b|\b(?P<before>[A-Z]{2,3})\s+(?:sir|ma['’]?am|prof\.?)\b)"
)


@dataclass(frozen=True)
class CollectedEvidenceBundle:
    ambiguity_id: str
    candidates: tuple[RankedCandidate, ...]
    truncated: bool
    lookups_performed: int
    total_authorized_found: int
    closed_domain_verified: bool
    diagnostics: tuple[str, ...] = ()


def _entity_types_for_ambiguity(atype: AmbiguityType) -> tuple[str, ...] | None:
    mapping: dict[AmbiguityType, tuple[str, ...]] = {
        AmbiguityType.FACULTY_IDENTITY: ("FACULTY",),
        AmbiguityType.COURSE_IDENTITY: ("COURSE",),
        AmbiguityType.COURSE_OFFERING: ("COURSE_OFFERING",),
        AmbiguityType.PROGRAMME: ("PROGRAMME",),
        AmbiguityType.SPECIALIZATION: ("PROGRAMME", "SPECIALIZATION"),
    }
    return mapping.get(atype)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").strip().casefold()).strip()


def _extract_initials_code(mention: str) -> str | None:
    m = _FACULTY_INITIALS_EXTRACT_RE.search(mention or "")
    if m:
        return (m.group("after") or m.group("before") or "").upper()
    cleaned = (mention or "").strip()
    if re.fullmatch(r"[A-Z]{2,3}", cleaned):
        return cleaned
    return None


def _evidence_from_history(
    candidate_name: str,
    candidate_id: str,
    inp: AmbiguityResolutionInput,
) -> tuple[ResolutionEvidence, ...]:
    """Check Node 3 selected history and thread summary for supporting mentions."""
    ev: list[ResolutionEvidence] = []
    name_norm = _norm(candidate_name)
    cid_norm = _norm(candidate_id)
    if not name_norm and not cid_norm:
        return ()

    for msg in inp.selected_history:
        content_norm = _norm(msg.content)
        if not content_norm:
            continue
        if (name_norm and len(name_norm) >= 3 and name_norm in content_norm) or (
            cid_norm and len(cid_norm) >= 4 and cid_norm in content_norm
        ):
            ev.append(
                ResolutionEvidence(
                    evidence_id=f"hist:{msg.turn_id}:{candidate_id}",
                    source_kind="selected_history",
                    source_id=msg.turn_id,
                    relation=EvidenceRelation.SUPPORTS,
                    weight=0.26 if msg.role == "user" else 0.18,
                    detail=f"Mentioned in selected turn {msg.turn_id} ({msg.role})",
                    verified=msg.trust == "server_verified",
                )
            )
            break

    if inp.thread_summary:
        sum_norm = _norm(inp.thread_summary)
        if (name_norm and len(name_norm) >= 3 and name_norm in sum_norm) or (
            cid_norm and len(cid_norm) >= 4 and cid_norm in sum_norm
        ):
            ev.append(
                ResolutionEvidence(
                    evidence_id=f"sum:{candidate_id}",
                    source_kind="thread_summary",
                    source_id="summary",
                    relation=EvidenceRelation.SUPPORTS,
                    weight=0.14,
                    detail="Mentioned in thread summary",
                    verified=False,
                )
            )
    return tuple(ev)


def _evidence_from_academic_scope(
    candidate: RankedCandidate,
    inp: AmbiguityResolutionInput,
) -> tuple[ResolutionEvidence, ...]:
    """Check verified AcademicScopeSnapshot for programme/branch/semester/year support."""
    scope = inp.academic_scope
    if scope is None:
        return ()

    ev: list[ResolutionEvidence] = []
    meta = candidate.metadata or {}
    cname_norm = _norm(candidate.canonical_name)
    cid_norm = _norm(candidate.candidate_id)

    if scope.programme_id:
        prog_norm = _norm(scope.programme_id)
        if prog_norm and (
            prog_norm in cname_norm
            or prog_norm in cid_norm
            or prog_norm == _norm(str(meta.get("programme_id") or meta.get("programme") or ""))
        ):
            ev.append(
                ResolutionEvidence(
                    evidence_id=f"scope:prog:{candidate.candidate_id}",
                    source_kind="academic_scope",
                    source_id=scope.programme_id,
                    relation=EvidenceRelation.SUPPORTS,
                    weight=0.35 if scope.server_verified else 0.18,
                    detail=f"Matches academic scope programme {scope.programme_id}",
                    verified=scope.server_verified,
                )
            )

    if scope.branch_id:
        br_norm = _norm(scope.branch_id)
        if br_norm and (
            br_norm in cname_norm
            or br_norm == _norm(str(meta.get("branch_id") or meta.get("department") or ""))
        ):
            ev.append(
                ResolutionEvidence(
                    evidence_id=f"scope:branch:{candidate.candidate_id}",
                    source_kind="academic_scope",
                    source_id=scope.branch_id,
                    relation=EvidenceRelation.SUPPORTS,
                    weight=0.25 if scope.server_verified else 0.12,
                    detail=f"Matches academic scope branch {scope.branch_id}",
                    verified=scope.server_verified,
                )
            )

    if scope.current_semester is not None:
        cand_sem = str(meta.get("semester") or "").lower()
        if cand_sem and str(scope.current_semester) in cand_sem:
            ev.append(
                ResolutionEvidence(
                    evidence_id=f"scope:sem:{candidate.candidate_id}",
                    source_kind="academic_scope",
                    source_id=f"sem_{scope.current_semester}",
                    relation=EvidenceRelation.SUPPORTS,
                    weight=0.20 if scope.server_verified else 0.10,
                    detail=f"Matches current semester {scope.current_semester}",
                    verified=scope.server_verified,
                )
            )

    if scope.admission_year is not None:
        ay = str(meta.get("academic_year") or meta.get("admission_batch") or "")
        if ay and str(scope.admission_year) in ay:
            ev.append(
                ResolutionEvidence(
                    evidence_id=f"scope:batch:{candidate.candidate_id}",
                    source_kind="academic_scope",
                    source_id=str(scope.admission_year),
                    relation=EvidenceRelation.SUPPORTS,
                    weight=0.25 if scope.server_verified else 0.12,
                    detail=f"Matches admission batch {scope.admission_year}",
                    verified=scope.server_verified,
                )
            )

    return tuple(ev)


def _from_entity_candidate(ec: EntityCandidate) -> RankedCandidate:
    tier_map = {
        "exact_id": 1,
        "exact_name": 4,
        "alias": 4,
        "token_fuzzy": 5,
    }
    tier = tier_map.get(ec.matching_method, 5)
    ev = ResolutionEvidence(
        evidence_id=f"idx:{ec.candidate_id}",
        source_kind="entity_index",
        source_id=ec.candidate_id,
        relation=EvidenceRelation.SUPPORTS,
        weight=round(float(ec.score) * 0.20, 4),
        detail=f"Authorized entity index ({ec.matching_method}: {ec.matching_evidence})",
        verified=(ec.matching_method in {"exact_id", "exact_name"}),
    )
    return RankedCandidate(
        candidate_id=ec.candidate_id,
        entity_type=ec.entity_type,
        canonical_name=ec.canonical_name,
        display_label=ec.canonical_name,
        score=float(ec.score),
        evidence_tier=tier,
        matching_method=ec.matching_method,
        authorization_scope=ec.authorization_scope,
        metadata=dict(ec.metadata),
        evidence=(ev,),
    )


def collect_authorized_evidence(
    ambiguity: InventoryAmbiguityRecord,
    inp: AmbiguityResolutionInput,
    *,
    entity_index: AuthorizedEntityIndex | None = None,
    remaining_total_budget: int | None = None,
) -> CollectedEvidenceBundle:
    """Stage 11.3: Collect authorized candidates & evidence within strict budget bounds.

    Security invariant: unauthorized records are filtered BEFORE candidates enter
    ranking, clarification, diagnostics, or output.
    """
    budget = inp.budget
    max_per_amb = budget.max_candidates_per_ambiguity
    if remaining_total_budget is not None:
        max_per_amb = max(0, min(max_per_amb, remaining_total_budget))

    lookups = 0
    truncated = False
    closed_domain_verified = False
    diagnostics: list[str] = []
    by_id: dict[str, RankedCandidate] = {}
    auth_scope = inp.authorization_scope

    def _add_candidate(cand: RankedCandidate) -> None:
        nonlocal truncated
        # CRITICAL RBAC gate before candidate visibility
        if not _is_authorized(cand.authorization_scope, auth_scope):
            return
        if cand.candidate_id in by_id:
            # Merge evidence
            prev = by_id[cand.candidate_id]
            merged_ev = prev.evidence + tuple(
                e for e in cand.evidence if e.evidence_id not in {pe.evidence_id for pe in prev.evidence}
            )
            by_id[cand.candidate_id] = prev.model_copy(
                update={
                    "evidence": merged_ev,
                    "score": max(prev.score, cand.score),
                    "evidence_tier": min(prev.evidence_tier, cand.evidence_tier),
                }
            )
            return
        if len(by_id) >= max_per_amb:
            truncated = True
            return
        by_id[cand.candidate_id] = cand

    # 1. Reuse already-authorized candidates from Node 10 EntityExtractionResult
    node10_cand_map: dict[str, EntityCandidate] = {
        c.candidate_id: c for c in inp.understanding.extraction.candidates
    }
    for cid in ambiguity.upstream_candidates:
        if cid in node10_cand_map:
            _add_candidate(_from_entity_candidate(node10_cand_map[cid]))
        elif ambiguity.ambiguity_type == AmbiguityType.FACULTY_IDENTITY:
            # Could be a raw faculty name from initials map
            safe_id = f"faculty:{_norm(cid).replace(' ', '_')}"
            _add_candidate(
                RankedCandidate(
                    candidate_id=safe_id,
                    entity_type="FACULTY",
                    canonical_name=cid,
                    display_label=cid,
                    score=0.75,
                    evidence_tier=4,
                    matching_method="faculty_initials",
                    authorization_scope=("public",),
                    evidence=(
                        ResolutionEvidence(
                            evidence_id=f"init:{safe_id}",
                            source_kind="faculty_initials",
                            source_id=ambiguity.mention,
                            relation=EvidenceRelation.SUPPORTS,
                            weight=0.16,
                            detail=f"Matched faculty initials for '{ambiguity.mention}'",
                            verified=True,
                        ),
                    ),
                )
            )
        elif ambiguity.ambiguity_type in (
            AmbiguityType.REFERENTIAL,
            AmbiguityType.RESULT_SET,
            AmbiguityType.COMPARISON_TARGET,
        ):
            # Referential candidate from conversation history
            safe_id = f"ref:{_norm(cid).replace(' ', '_') or cid}"
            _add_candidate(
                RankedCandidate(
                    candidate_id=safe_id,
                    entity_type="ENTITY",
                    canonical_name=cid,
                    display_label=cid,
                    score=0.70,
                    evidence_tier=3,
                    matching_method="history_candidate",
                    authorization_scope=("public",),
                    evidence=(
                        ResolutionEvidence(
                            evidence_id=f"refcand:{safe_id}",
                            source_kind="selected_history",
                            source_id="node8",
                            relation=EvidenceRelation.SUPPORTS,
                            weight=0.35,
                            detail=f"Upstream candidate '{cid}' for reference '{ambiguity.mention}'",
                            verified=False,
                        ),
                    ),
                )
            )

    # 2. Faculty initials lookup from pipeline map (closed verified set for official initials)
    if ambiguity.ambiguity_type == AmbiguityType.FACULTY_IDENTITY and inp.faculty_initials_choices:
        code = _extract_initials_code(ambiguity.mention)
        if code and lookups < budget.max_lookups_per_ambiguity:
            lookups += 1
            numbered = re.compile(rf"^{re.escape(code)}\d*$")
            matched_names: list[str] = []
            for k, vals in inp.faculty_initials_choices.items():
                if numbered.match(k.upper()):
                    for v in vals:
                        if v not in matched_names:
                            matched_names.append(v)
            if matched_names:
                closed_domain_verified = True
                for name in matched_names:
                    safe_id = f"faculty:{_norm(name).replace(' ', '_')}"
                    _add_candidate(
                        RankedCandidate(
                            candidate_id=safe_id,
                            entity_type="FACULTY",
                            canonical_name=name,
                            display_label=name,
                            score=0.80,
                            evidence_tier=4,
                            matching_method="faculty_initials",
                            authorization_scope=("public",),
                            evidence=(
                                ResolutionEvidence(
                                    evidence_id=f"initmap:{code}:{safe_id}",
                                    source_kind="faculty_initials",
                                    source_id=code,
                                    relation=EvidenceRelation.SUPPORTS,
                                    weight=0.18,
                                    detail=f"Faculty initials '{code}' maps to {name}",
                                    verified=True,
                                ),
                            ),
                        )
                    )

    # 3. AuthorizedEntityIndex lookup (bounded by max_lookups_per_ambiguity & max_candidates_per_ambiguity)
    if entity_index is not None and entity_index.is_available and lookups < budget.max_lookups_per_ambiguity:
        lookup_types = _entity_types_for_ambiguity(ambiguity.ambiguity_type)
        if lookup_types is not None and ambiguity.mention:
            lookups += 1
            # Ask for max_per_amb + 1 to detect truncation explicitly without silent loss
            probe_limit = max(1, max_per_amb + 1)
            found, _ = entity_index.lookup(
                ambiguity.mention,
                authorization_scope=auth_scope,
                entity_types=lookup_types,
                max_candidates=probe_limit,
            )
            if len(found) > max_per_amb:
                truncated = True
                diagnostics.append(f"entity_index_truncated:limit={max_per_amb}")
            for ec in found[:max_per_amb]:
                if ec.matching_method == "exact_id":
                    closed_domain_verified = True
                _add_candidate(_from_entity_candidate(ec))

            # For COURSE_OFFERING, fall back to COURSE only if zero COURSE_OFFERING records were found
            if (
                ambiguity.ambiguity_type == AmbiguityType.COURSE_OFFERING
                and not found
                and lookups < budget.max_lookups_per_ambiguity
            ):
                lookups += 1
                fallback_courses, _ = entity_index.lookup(
                    ambiguity.mention,
                    authorization_scope=auth_scope,
                    entity_types=("COURSE",),
                    max_candidates=probe_limit,
                )
                if len(fallback_courses) > max_per_amb:
                    truncated = True
                    diagnostics.append(f"course_offerings_fallback_truncated:limit={max_per_amb}")
                for ec in fallback_courses[:max_per_amb]:
                    _add_candidate(_from_entity_candidate(ec))
    elif entity_index is not None and not entity_index.is_available:
        diagnostics.append(f"entity_index_unavailable:{entity_index.load_error or 'empty'}")

    # 4. Enrich every authorized candidate with verified academic scope & Node 3 selected history evidence
    enriched: list[RankedCandidate] = []
    for cand in by_id.values():
        extra_ev = _evidence_from_academic_scope(cand, inp) + _evidence_from_history(
            cand.canonical_name, cand.candidate_id, inp
        )
        if extra_ev:
            seen_eids = {e.evidence_id for e in cand.evidence}
            merged = cand.evidence + tuple(e for e in extra_ev if e.evidence_id not in seen_eids)
            cand = cand.model_copy(update={"evidence": merged})
        enriched.append(cand)

    return CollectedEvidenceBundle(
        ambiguity_id=ambiguity.ambiguity_id,
        candidates=tuple(enriched),
        truncated=truncated,
        lookups_performed=lookups,
        total_authorized_found=len(enriched) + (1 if truncated else 0),
        closed_domain_verified=closed_domain_verified,
        diagnostics=tuple(diagnostics),
    )
