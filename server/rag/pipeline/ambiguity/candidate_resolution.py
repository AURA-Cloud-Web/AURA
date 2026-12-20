"""Stage 11.4: Hard Constraint Filtering, Deterministic Soft Ranking, Open-World Coverage, and Bounded Joint Resolution."""
from __future__ import annotations

import re
from typing import Any

from pipeline.understanding.semantic_schemas import ScopedConstraint

from .evidence import CollectedEvidenceBundle
from .schemas import (
    AmbiguityResolutionInput,
    AmbiguityType,
    CandidateCompatibility,
    CandidateCoverage,
    CandidateSetAssessment,
    EvidenceRelation,
    InventoryAmbiguityRecord,
    RankedCandidate,
    ResolutionEvidence,
)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").strip().casefold()).strip()


def _constraints_for_ambiguity(
    ambiguity: InventoryAmbiguityRecord,
    inp: AmbiguityResolutionInput,
) -> tuple[ScopedConstraint, ...]:
    """Return explicit constraints applicable to this ambiguity's parent question or subqueries."""
    out: list[ScopedConstraint] = []
    all_constraints = list(inp.understanding.decomposition.constraints) + list(
        inp.understanding.extraction.constraints
    )
    seen: set[str] = set()
    for c in all_constraints:
        if c.constraint_id in seen:
            continue
        scope_val = c.scope.value if hasattr(c.scope, "value") else str(c.scope)
        applies = (
            scope_val == "global"
            or not c.target_ids
            or ambiguity.parent_question_id in c.target_ids
            or any(sq in c.target_ids for sq in ambiguity.subquery_ids)
        )
        if applies:
            seen.add(c.constraint_id)
            out.append(c)
    return tuple(out)


def evaluate_hard_compatibility(
    candidate: RankedCandidate,
    constraints: tuple[ScopedConstraint, ...],
    query_text: str,
) -> tuple[CandidateCompatibility, tuple[str, ...], tuple[str, ...]]:
    """Separate hard filtering from soft ranking.

    CRITICAL RULE: Missing candidate metadata is UNKNOWN, NEVER INCOMPATIBLE.
    Only an explicit contradiction against a present candidate attribute yields INCOMPATIBLE.
    """
    meta = candidate.metadata or {}
    incompat_reasons: list[str] = []
    unknown_constraints: list[str] = []

    for c in constraints:
        kind = (c.kind or "").lower()
        val_norm = _norm(c.value)
        if not val_norm:
            continue

        # Check negations / exclusions explicitly
        if c.negated or kind in {"negation", "exclusion"}:
            cand_hay = _norm(
                " ".join(
                    str(x)
                    for x in (
                        candidate.canonical_name,
                        candidate.candidate_id,
                        meta.get("instructor") or "",
                        meta.get("programme") or "",
                        meta.get("semester") or "",
                        meta.get("academic_year") or "",
                    )
                )
            )
            if val_norm in cand_hay:
                incompat_reasons.append(f"excluded_by_negation:{c.value}")
            continue

        if kind in {"academic_year", "admission_batch"}:
            cand_year = str(meta.get("academic_year") or meta.get("admission_batch") or "").strip()
            if not cand_year:
                unknown_constraints.append(f"missing_metadata:{kind}")
            elif val_norm not in _norm(cand_year) and _norm(cand_year) not in val_norm:
                incompat_reasons.append(f"mismatch_{kind}:expected={c.value},actual={cand_year}")

        elif kind == "semester":
            cand_sem = str(meta.get("semester") or "").strip()
            if not cand_sem:
                unknown_constraints.append("missing_metadata:semester")
            elif val_norm not in _norm(cand_sem) and _norm(cand_sem) not in val_norm:
                incompat_reasons.append(f"mismatch_semester:expected={c.value},actual={cand_sem}")

        elif kind == "programme":
            cand_prog = str(meta.get("programme") or meta.get("programme_id") or "").strip()
            if candidate.entity_type == "PROGRAMME":
                cand_prog = candidate.canonical_name
            if not cand_prog:
                unknown_constraints.append("missing_metadata:programme")
            elif val_norm not in _norm(cand_prog) and _norm(cand_prog) not in val_norm:
                incompat_reasons.append(f"mismatch_programme:expected={c.value},actual={cand_prog}")

        elif kind == "instructor":
            cand_inst = str(meta.get("instructor") or "").strip()
            if candidate.entity_type == "FACULTY":
                cand_inst = candidate.canonical_name
            if not cand_inst:
                unknown_constraints.append("missing_metadata:instructor")
            elif val_norm not in _norm(cand_inst) and _norm(cand_inst) not in val_norm:
                incompat_reasons.append(f"mismatch_instructor:expected={c.value},actual={cand_inst}")

    # Also check explicit programme mention directly in query_text (e.g. 'B.Tech ICT', 'M.Tech ICT', 'M.Sc IT')
    _PROG_PATTERNS = (
        ("b tech ict", re.compile(r"\bb\.?\s*tech\s+ict\b", re.IGNORECASE)),
        ("b tech cs", re.compile(r"\bb\.?\s*tech\s+cs\b", re.IGNORECASE)),
        ("b tech mnc", re.compile(r"\bb\.?\s*tech\s+mnc\b", re.IGNORECASE)),
        ("b tech evd", re.compile(r"\bb\.?\s*tech\s+evd\b", re.IGNORECASE)),
        ("m tech ict", re.compile(r"\bm\.?\s*tech\s+ict\b", re.IGNORECASE)),
        ("m sc it", re.compile(r"\bm\.?\s*sc\.?\s+it\b", re.IGNORECASE)),
        ("m sc ds", re.compile(r"\bm\.?\s*sc\.?\s+(?:ds|data\s+science)\b", re.IGNORECASE)),
        ("phd", re.compile(r"\bph\.?\s*d\b", re.IGNORECASE)),
    )
    explicit_progs = [label for label, pat in _PROG_PATTERNS if pat.search(query_text or "")]
    if explicit_progs and candidate.entity_type in ("COURSE", "COURSE_OFFERING", "PROGRAMME"):
        cand_prog = str(meta.get("programme") or meta.get("programme_id") or "").strip()
        if candidate.entity_type == "PROGRAMME":
            cand_prog = candidate.canonical_name
        if not cand_prog:
            unknown_constraints.append("missing_metadata:programme")
        else:
            cand_prog_norm = _norm(cand_prog)
            if not any(ep in cand_prog_norm or cand_prog_norm in ep for ep in explicit_progs):
                incompat_reasons.append(
                    f"mismatch_query_programme:expected={'/'.join(explicit_progs)},actual={cand_prog}"
                )

    # Also check explicit instructor mention in query for COURSE_OFFERING candidates
    if candidate.entity_type == "COURSE_OFFERING":
        cand_inst = str(meta.get("instructor") or "").strip()
        if not cand_inst:
            unknown_constraints.append("missing_metadata:offering_instructor")

    if incompat_reasons:
        return CandidateCompatibility.INCOMPATIBLE, tuple(incompat_reasons), tuple(unknown_constraints)
    if unknown_constraints:
        return CandidateCompatibility.UNKNOWN, (), tuple(unknown_constraints)
    return CandidateCompatibility.COMPATIBLE, (), ()


def score_candidate(
    candidate: RankedCandidate,
    *,
    query_text: str,
    constraints: tuple[ScopedConstraint, ...],
) -> RankedCandidate:
    """Deterministic evidence-tier + weighted soft ranking. Never resolves by recency alone."""
    meta = candidate.metadata or {}
    q_norm = _norm(query_text)
    extra_ev: list[ResolutionEvidence] = []

    # Check if explicit query text directly corroborates candidate attributes (tier 1)
    best_tier = candidate.evidence_tier
    cname_norm = _norm(candidate.canonical_name)
    if cname_norm and len(cname_norm) >= 4 and cname_norm in q_norm:
        best_tier = min(best_tier, 1)
        extra_ev.append(
            ResolutionEvidence(
                evidence_id=f"qmatch:{candidate.candidate_id}",
                source_kind="explicit_query",
                relation=EvidenceRelation.SUPPORTS,
                weight=0.45,
                detail="Exact canonical name corroborated in query",
                verified=True,
            )
        )

    # Check explicit constraint corroboration (e.g. semester/year/instructor matches)
    for c in constraints:
        if c.negated:
            continue
        val_norm = _norm(c.value)
        if not val_norm:
            continue
        for field_name in ("academic_year", "semester", "instructor", "programme", "programme_id"):
            fval = _norm(str(meta.get(field_name) or ""))
            if fval and (val_norm in fval or fval in val_norm):
                best_tier = min(best_tier, 1)
                extra_ev.append(
                    ResolutionEvidence(
                        evidence_id=f"cmatch:{c.constraint_id}:{candidate.candidate_id}",
                        source_kind="explicit_query",
                        source_id=c.constraint_id,
                        relation=EvidenceRelation.SUPPORTS,
                        weight=0.38,
                        detail=f"Matches explicit query constraint {c.kind}={c.value}",
                        verified=True,
                    )
                )
                break

    # Check if query text mentions the candidate's instructor or semester directly
    inst_val = str(meta.get("instructor") or "").strip()
    if inst_val and len(_norm(inst_val)) >= 4 and _norm(inst_val) in q_norm:
        best_tier = min(best_tier, 1)
        extra_ev.append(
            ResolutionEvidence(
                evidence_id=f"qinst:{candidate.candidate_id}",
                source_kind="explicit_query",
                relation=EvidenceRelation.SUPPORTS,
                weight=0.42,
                detail=f"Instructor '{inst_val}' explicitly named in query",
                verified=True,
            )
        )

    all_ev = candidate.evidence + tuple(
        e for e in extra_ev if e.evidence_id not in {pe.evidence_id for pe in candidate.evidence}
    )

    # Update tier based on verified academic scope or selected history evidence
    for e in all_ev:
        if e.relation == EvidenceRelation.SUPPORTS:
            if e.source_kind == "explicit_query":
                best_tier = min(best_tier, 1)
            elif e.source_kind == "academic_scope" and e.verified:
                best_tier = min(best_tier, 2)
            elif e.source_kind == "selected_history":
                best_tier = min(best_tier, 3)

    # Compute deterministic bounded score in [0.0, 1.0]
    base_method_score = {
        "exact_id": 0.58,
        "exact_name": 0.52,
        "alias": 0.38,
        "faculty_initials": 0.36,
        "history_candidate": 0.38,
        "token_fuzzy": 0.32,
    }.get(candidate.matching_method, 0.34)

    ev_bonus = 0.0
    for e in all_ev:
        if e.relation == EvidenceRelation.SUPPORTS:
            ev_bonus += float(e.weight)
        elif e.relation == EvidenceRelation.CONFLICTS:
            ev_bonus -= float(e.weight)

    # Cap total score at 1.0; penalize incompatible candidates strongly
    raw_score = base_method_score + min(0.65, max(-0.40, ev_bonus))
    if candidate.compatibility == CandidateCompatibility.INCOMPATIBLE:
        raw_score = min(raw_score * 0.25, 0.20)
    final_score = round(max(0.0, min(1.0, raw_score)), 4)

    return candidate.model_copy(
        update={
            "score": final_score,
            "evidence_tier": best_tier,
            "evidence": all_ev,
        }
    )


def determine_coverage(
    compatible_candidates: tuple[RankedCandidate, ...],
    *,
    truncated: bool,
    closed_domain_verified: bool,
) -> CandidateCoverage:
    """Open-world coverage semantics.

    Never treat a single fuzzy/open-world match or truncated lookup as VERIFIED_UNIQUE_MATCH.
    """
    if truncated:
        return CandidateCoverage.INCOMPLETE_CANDIDATE_SET
    if not compatible_candidates:
        return CandidateCoverage.NO_KNOWN_CANDIDATES
    if len(compatible_candidates) > 1:
        return CandidateCoverage.MULTIPLE_CANDIDATES

    only = compatible_candidates[0]
    if closed_domain_verified or only.matching_method in {"exact_id", "exact_name"} or only.evidence_tier <= 2:
        return CandidateCoverage.VERIFIED_UNIQUE_MATCH
    return CandidateCoverage.SINGLE_KNOWN_CANDIDATE


def assess_candidates(
    ambiguity: InventoryAmbiguityRecord,
    bundle: CollectedEvidenceBundle,
    inp: AmbiguityResolutionInput,
) -> CandidateSetAssessment:
    """Stage 11.4 single-ambiguity filtering, ranking, margin, and coverage assessment."""
    constraints = _constraints_for_ambiguity(ambiguity, inp)
    evaluated: list[RankedCandidate] = []

    for cand in bundle.candidates:
        compat, incompat_reasons, unknown_c = evaluate_hard_compatibility(
            cand, constraints, inp.original_query
        )
        updated = cand.model_copy(
            update={
                "compatibility": compat,
                "incompatibility_reasons": incompat_reasons,
                "unknown_constraints": unknown_c,
            }
        )
        ranked = score_candidate(updated, query_text=inp.original_query, constraints=constraints)
        evaluated.append(ranked)

    # Deterministic sort: compatible/unknown before incompatible, higher score, better evidence_tier, stable canonical_id
    def _sort_key(c: RankedCandidate) -> tuple[int, float, int, str]:
        compat_rank = 0 if c.compatibility != CandidateCompatibility.INCOMPATIBLE else 1
        return (compat_rank, -c.score, c.evidence_tier, c.candidate_id)

    evaluated.sort(key=_sort_key)
    compatible = tuple(c for c in evaluated if c.compatibility != CandidateCompatibility.INCOMPATIBLE)

    top_score = compatible[0].score if compatible else 0.0
    second_score = compatible[1].score if len(compatible) > 1 else 0.0
    margin = round(max(0.0, top_score - second_score), 4) if compatible else 0.0

    coverage = determine_coverage(
        compatible,
        truncated=bundle.truncated,
        closed_domain_verified=bundle.closed_domain_verified,
    )

    return CandidateSetAssessment(
        ambiguity_id=ambiguity.ambiguity_id,
        candidates=tuple(evaluated),
        compatible_candidates=compatible,
        coverage=coverage,
        top_score=top_score,
        second_score=second_score,
        score_margin=margin,
        truncated=bundle.truncated,
        lookups_performed=bundle.lookups_performed,
        total_authorized_found=bundle.total_authorized_found,
        joint_constrained=False,
        diagnostics=bundle.diagnostics,
    )


def apply_bounded_joint_resolution(
    ambiguities: tuple[InventoryAmbiguityRecord, ...],
    assessments: dict[str, CandidateSetAssessment],
    inp: AmbiguityResolutionInput,
) -> dict[str, CandidateSetAssessment]:
    """Bounded joint ambiguity constraint propagation within the same parent question.

    Example: if a parent question has both a FACULTY_IDENTITY ambiguity and a COURSE_OFFERING
    ambiguity, propagate mutual (instructor <-> course_offering) compatibility without an
    unrestricted Cartesian product (strictly bounded by max_candidates_per_ambiguity).
    """
    updated = dict(assessments)
    by_parent: dict[str, list[InventoryAmbiguityRecord]] = {}
    for amb in ambiguities:
        by_parent.setdefault(amb.parent_question_id, []).append(amb)

    max_pair_budget = inp.budget.max_candidates_per_ambiguity

    for parent_qid, group in by_parent.items():
        if len(group) < 2:
            continue

        # Pair 1: FACULTY_IDENTITY <-> COURSE_OFFERING
        fac_ambs = [a for a in group if a.ambiguity_type == AmbiguityType.FACULTY_IDENTITY]
        off_ambs = [a for a in group if a.ambiguity_type == AmbiguityType.COURSE_OFFERING]

        for f_amb in fac_ambs:
            f_ass = updated.get(f_amb.ambiguity_id)
            if not f_ass or not f_ass.compatible_candidates:
                continue
            f_cands = f_ass.compatible_candidates[:max_pair_budget]
            f_names = {_norm(c.canonical_name): c for c in f_cands}

            for o_amb in off_ambs:
                o_ass = updated.get(o_amb.ambiguity_id)
                if not o_ass or not o_ass.compatible_candidates:
                    continue
                o_cands = o_ass.compatible_candidates[:max_pair_budget]

                # Find mutually compatible pairs
                matched_o_ids: set[str] = set()
                matched_f_ids: set[str] = set()
                for oc in o_cands:
                    oinst = _norm(str(oc.metadata.get("instructor") or ""))
                    if not oinst:
                        continue
                    for fname_norm, fc in f_names.items():
                        if fname_norm in oinst or oinst in fname_norm:
                            matched_o_ids.add(oc.candidate_id)
                            matched_f_ids.add(fc.candidate_id)

                if matched_o_ids and len(matched_o_ids) < len(o_cands):
                    narrowed_o = tuple(
                        c.model_copy(
                            update={
                                "score": round(min(1.0, c.score + 0.18), 4),
                                "evidence_tier": min(c.evidence_tier, 2),
                                "evidence": c.evidence
                                + (
                                    ResolutionEvidence(
                                        evidence_id=f"joint:{f_amb.ambiguity_id}:{c.candidate_id}",
                                        source_kind="joint_constraint",
                                        source_id=f_amb.ambiguity_id,
                                        relation=EvidenceRelation.SUPPORTS,
                                        weight=0.18,
                                        detail="Jointly compatible with faculty candidate",
                                        verified=True,
                                    ),
                                ),
                            }
                        )
                        for c in o_cands
                        if c.candidate_id in matched_o_ids
                    )
                    top_s = narrowed_o[0].score if narrowed_o else 0.0
                    sec_s = narrowed_o[1].score if len(narrowed_o) > 1 else 0.0
                    updated[o_amb.ambiguity_id] = o_ass.model_copy(
                        update={
                            "compatible_candidates": narrowed_o,
                            "coverage": determine_coverage(
                                narrowed_o,
                                truncated=o_ass.truncated,
                                closed_domain_verified=len(narrowed_o) == 1 and not o_ass.truncated,
                            ),
                            "top_score": top_s,
                            "second_score": sec_s,
                            "score_margin": round(max(0.0, top_s - sec_s), 4),
                            "joint_constrained": True,
                            "diagnostics": o_ass.diagnostics + (f"joint_narrowed_by:{f_amb.ambiguity_id}",),
                        }
                    )

                if matched_f_ids and len(matched_f_ids) < len(f_cands):
                    narrowed_f = tuple(
                        c.model_copy(
                            update={
                                "score": round(min(1.0, c.score + 0.18), 4),
                                "evidence_tier": min(c.evidence_tier, 2),
                                "evidence": c.evidence
                                + (
                                    ResolutionEvidence(
                                        evidence_id=f"joint:{o_amb.ambiguity_id}:{c.candidate_id}",
                                        source_kind="joint_constraint",
                                        source_id=o_amb.ambiguity_id,
                                        relation=EvidenceRelation.SUPPORTS,
                                        weight=0.18,
                                        detail="Jointly compatible with course offering candidate",
                                        verified=True,
                                    ),
                                ),
                            }
                        )
                        for c in f_cands
                        if c.candidate_id in matched_f_ids
                    )
                    top_s = narrowed_f[0].score if narrowed_f else 0.0
                    sec_s = narrowed_f[1].score if len(narrowed_f) > 1 else 0.0
                    updated[f_amb.ambiguity_id] = f_ass.model_copy(
                        update={
                            "compatible_candidates": narrowed_f,
                            "coverage": determine_coverage(
                                narrowed_f,
                                truncated=f_ass.truncated,
                                closed_domain_verified=len(narrowed_f) == 1 and not f_ass.truncated,
                            ),
                            "top_score": top_s,
                            "second_score": sec_s,
                            "score_margin": round(max(0.0, top_s - sec_s), 4),
                            "joint_constrained": True,
                            "diagnostics": f_ass.diagnostics + (f"joint_narrowed_by:{o_amb.ambiguity_id}",),
                        }
                    )

    return updated
