"""Stage 11.6: 10-Step Strict Precedence Resolution Decision Policy across all 8 strategies."""
from __future__ import annotations

from .schemas import (
    AmbiguityResolutionInput,
    AmbiguityType,
    AssumptionRecord,
    CandidateCoverage,
    CandidateSetAssessment,
    InventoryAmbiguityRecord,
    Materiality,
    PatchOperation,
    RankedCandidate,
    ResolutionDecision,
    ResolutionPatch,
    ResolutionRecord,
    ResolutionRisk,
    UnresolvedCondition,
)


def _make_patch(
    ambiguity: InventoryAmbiguityRecord,
    *,
    operation: PatchOperation,
    resolved_value: str | None = None,
    resolved_canonical_id: str | None = None,
    preserved_candidates: tuple[str, ...] = (),
    rationale: str = "",
) -> ResolutionPatch:
    target_kind = "reference" if ambiguity.reference_id else (
        "entity_mention" if ambiguity.entity_mention_id else "requirement"
    )
    target_id = (
        ambiguity.reference_id
        or ambiguity.entity_mention_id
        or (ambiguity.subquery_ids[0] if ambiguity.subquery_ids else ambiguity.parent_question_id)
    )
    return ResolutionPatch(
        patch_id=f"PATCH_{ambiguity.ambiguity_id}",
        ambiguity_id=ambiguity.ambiguity_id,
        operation=operation,
        target_kind=target_kind,
        target_id=target_id,
        parent_question_id=ambiguity.parent_question_id,
        subquery_ids=ambiguity.subquery_ids,
        previous_value=ambiguity.mention,
        resolved_value=resolved_value,
        resolved_canonical_id=resolved_canonical_id,
        preserved_candidates=preserved_candidates,
        rationale=rationale,
    )


def decide_single_ambiguity(
    ambiguity: InventoryAmbiguityRecord,
    assessment: CandidateSetAssessment,
    materiality: Materiality,
    risk: ResolutionRisk,
    inp: AmbiguityResolutionInput,
) -> ResolutionRecord:
    """10-step strict precedence decision policy for one ambiguity record.

    Hard invariants:
    - Never auto-resolve SECURITY_SENSITIVE or ACTION_SENSITIVE ambiguities.
    - Never auto-resolve INCOMPLETE_CANDIDATE_SET or SINGLE_KNOWN_CANDIDATE (open-world).
    - Never auto-resolve without sufficient evidence score and margin.
    - Never drop constraints or silently resolve conflicting context.
    """
    budget = inp.budget
    compat = assessment.compatible_candidates
    cov = assessment.coverage

    # ── Step 1: Security / Privacy / Invalid Upstream Structure ─────────────
    if risk == ResolutionRisk.SECURITY_SENSITIVE:
        return ResolutionRecord(
            ambiguity_id=ambiguity.ambiguity_id,
            ambiguity=ambiguity,
            assessment=assessment,
            materiality=materiality,
            risk=risk,
            decision=ResolutionDecision.ASK_CLARIFICATION,
            reason_codes=("SECURITY_SENSITIVE_FAIL_CLOSED",),
            rationale="Security or privacy sensitivity prohibits automatic resolution.",
        )

    if ambiguity.condition == UnresolvedCondition.INVALID_UPSTREAM_STRUCTURE:
        return ResolutionRecord(
            ambiguity_id=ambiguity.ambiguity_id,
            ambiguity=ambiguity,
            assessment=assessment,
            materiality=Materiality.MATERIAL,
            risk=max(risk, ResolutionRisk.HIGH, key=lambda r: list(ResolutionRisk).index(r)),
            decision=ResolutionDecision.ASK_CLARIFICATION,
            reason_codes=("INVALID_UPSTREAM_STRUCTURE",),
            rationale="Upstream semantic structure is invalid or failed; require explicit user clarification.",
        )

    # ── Step 2: Specialized Domain Delegation (Calendar / Campus Pulse) ───
    if inp.is_calendar_domain and (inp.has_action_intent or inp.has_pending_calendar_task or risk == ResolutionRisk.ACTION_SENSITIVE):
        return ResolutionRecord(
            ambiguity_id=ambiguity.ambiguity_id,
            ambiguity=ambiguity,
            assessment=assessment,
            materiality=materiality,
            risk=risk,
            decision=ResolutionDecision.DELEGATE_DOMAIN,
            delegated_domain="calendar_timetable",
            reason_codes=("DELEGATE_CALENDAR_DOMAIN",),
            rationale="Calendar/timetable action or confirmation belongs to the specialized calendar handler.",
        )

    if inp.is_pulse_domain and ambiguity.ambiguity_type in (
        AmbiguityType.COURSE_IDENTITY,
        AmbiguityType.COURSE_OFFERING,
        AmbiguityType.FACULTY_IDENTITY,
        AmbiguityType.MISSING_REQUIRED_FIELD,
    ):
        return ResolutionRecord(
            ambiguity_id=ambiguity.ambiguity_id,
            ambiguity=ambiguity,
            assessment=assessment,
            materiality=materiality,
            risk=risk,
            decision=ResolutionDecision.DELEGATE_DOMAIN,
            delegated_domain="campus_pulse",
            reason_codes=("DELEGATE_CAMPUS_PULSE_DOMAIN",),
            rationale="Campus Pulse review/issue target selection belongs to the specialized Campus Pulse handler.",
        )

    # ── Step 3: Deferred Retrieval Dependency / Unknown Entity / Missing Knowledge ──
    if ambiguity.condition == UnresolvedCondition.DEFERRED_RETRIEVAL_DEPENDENCY:
        return ResolutionRecord(
            ambiguity_id=ambiguity.ambiguity_id,
            ambiguity=ambiguity,
            assessment=assessment,
            materiality=Materiality.NON_MATERIAL,
            risk=ResolutionRisk.LOW,
            decision=ResolutionDecision.DEFER_TO_RETRIEVAL,
            reason_codes=("DEFERRED_MULTI_HOP_RETRIEVAL",),
            rationale="Value depends on upstream retrieval output; defer to retrieval execution.",
        )

    if ambiguity.condition in (
        UnresolvedCondition.UNKNOWN_ENTITY,
        UnresolvedCondition.MISSING_KNOWLEDGE_EVIDENCE,
    ) and cov == CandidateCoverage.NO_KNOWN_CANDIDATES:
        return ResolutionRecord(
            ambiguity_id=ambiguity.ambiguity_id,
            ambiguity=ambiguity,
            assessment=assessment,
            materiality=materiality,
            risk=risk,
            decision=ResolutionDecision.DEFER_TO_RETRIEVAL,
            reason_codes=("UNKNOWN_ENTITY_DEFER_TO_RETRIEVAL",),
            rationale="Not an intent ambiguity; entity is absent from index so defer to retrieval/abstention.",
        )

    # ── Step 4: Non-Material Ambiguity -> PROCEED_UNCHANGED ───────────────
    if materiality == Materiality.NON_MATERIAL and risk in (ResolutionRisk.LOW, ResolutionRisk.MODERATE):
        return ResolutionRecord(
            ambiguity_id=ambiguity.ambiguity_id,
            ambiguity=ambiguity,
            assessment=assessment,
            materiality=materiality,
            risk=risk,
            decision=ResolutionDecision.PROCEED_UNCHANGED,
            reason_codes=("NON_MATERIAL_AMBIGUITY",),
            rationale="Ambiguity does not materially affect the requested attribute or rule.",
        )

    # ── Step 5: Verified Unique Match with Strong Evidence & Margin -> AUTO_RESOLVE ──
    if (
        risk not in (ResolutionRisk.ACTION_SENSITIVE, ResolutionRisk.SECURITY_SENSITIVE)
        and ambiguity.condition != UnresolvedCondition.SOURCE_CONTRADICTION
        and ambiguity.ambiguity_type != AmbiguityType.CONFLICTING_CONTEXT
        and not assessment.truncated
        and compat
    ):
        top = compat[0]
        is_unique_verified = cov == CandidateCoverage.VERIFIED_UNIQUE_MATCH and len(compat) == 1
        is_dominant_margin = (
            cov == CandidateCoverage.MULTIPLE_CANDIDATES
            and top.score >= budget.auto_resolve_min_score
            and assessment.score_margin >= budget.auto_resolve_min_margin
            and top.evidence_tier <= 3  # explicit query, verified scope/joint constraint, or explicit prior-turn mention
            and risk != ResolutionRisk.HIGH
        )
        if is_unique_verified or is_dominant_margin:
            reason_code = (
                "VERIFIED_UNIQUE_MATCH"
                if is_unique_verified
                else "STRONG_EVIDENCE_DOMINANT_MARGIN"
            )
            patch = _make_patch(
                ambiguity,
                operation=PatchOperation.BIND_REFERENCE if ambiguity.reference_id else PatchOperation.SELECT_CANDIDATE,
                resolved_value=top.canonical_name,
                resolved_canonical_id=top.candidate_id,
                rationale=f"Auto-resolved '{ambiguity.mention}' to '{top.canonical_name}' ({reason_code}).",
            )
            return ResolutionRecord(
                ambiguity_id=ambiguity.ambiguity_id,
                ambiguity=ambiguity,
                assessment=assessment,
                materiality=materiality,
                risk=risk,
                decision=ResolutionDecision.AUTO_RESOLVE,
                selected_candidate=top,
                patches=(patch,),
                reason_codes=(reason_code,),
                rationale=patch.rationale,
            )

    # ── Step 6: Bounded Small Set (2-3) & Low/Moderate Risk -> PRESERVE_MULTIPLE ──
    # Only for non-identity-sensitive informational queries (e.g. course offerings or small course sets)
    # where showing all 2-3 alternatives in the answer is cleaner than asking a turn.
    if (
        cov == CandidateCoverage.MULTIPLE_CANDIDATES
        and 2 <= len(compat) <= budget.max_preserve_multiple
        and risk in (ResolutionRisk.LOW, ResolutionRisk.MODERATE)
        and ambiguity.ambiguity_type in (
            AmbiguityType.COURSE_OFFERING,
            AmbiguityType.POLICY_APPLICABILITY,
            AmbiguityType.ACADEMIC_YEAR,
            AmbiguityType.SEMESTER,
        )
        and ambiguity.condition != UnresolvedCondition.SOURCE_CONTRADICTION
    ):
        preserved = compat[: budget.max_preserve_multiple]
        patch = _make_patch(
            ambiguity,
            operation=PatchOperation.PRESERVE_CANDIDATES,
            preserved_candidates=tuple(c.candidate_id for c in preserved),
            rationale=f"Preserving {len(preserved)} bounded candidates for multi-option grounded retrieval.",
        )
        return ResolutionRecord(
            ambiguity_id=ambiguity.ambiguity_id,
            ambiguity=ambiguity,
            assessment=assessment,
            materiality=materiality,
            risk=risk,
            decision=ResolutionDecision.PRESERVE_MULTIPLE,
            preserved_candidates=preserved,
            patches=(patch,),
            reason_codes=("BOUNDED_ALTERNATIVES_PRESERVED",),
            rationale=patch.rationale,
        )

    # ── Step 7: Single Known Candidate (Open World) or Verified Scope Default -> ASSUME_WITH_DISCLOSURE ──
    if (
        risk in (ResolutionRisk.LOW, ResolutionRisk.MODERATE)
        and ambiguity.condition != UnresolvedCondition.SOURCE_CONTRADICTION
        and ambiguity.ambiguity_type not in (
            AmbiguityType.FACULTY_IDENTITY,
            AmbiguityType.CONFLICTING_CONTEXT,
            AmbiguityType.MISSING_REQUIRED_FIELD,
        )
        and not assessment.truncated
        and compat
    ):
        top = compat[0]
        if cov == CandidateCoverage.SINGLE_KNOWN_CANDIDATE and top.score >= 0.55:
            assumption = AssumptionRecord(
                assumption_id=f"ASM_{ambiguity.ambiguity_id}",
                ambiguity_id=ambiguity.ambiguity_id,
                parent_question_id=ambiguity.parent_question_id,
                subquery_ids=ambiguity.subquery_ids,
                assumed_value=top.canonical_name,
                assumed_canonical_id=top.candidate_id,
                disclosure_text=f"Assuming '{ambiguity.mention}' refers to {top.canonical_name} (the only matching entry in the current university index).",
                reason_codes=("OPEN_WORLD_SINGLE_KNOWN_CANDIDATE",),
            )
            patch = _make_patch(
                ambiguity,
                operation=PatchOperation.APPLY_ASSUMPTION,
                resolved_value=top.canonical_name,
                resolved_canonical_id=top.candidate_id,
                rationale=assumption.disclosure_text,
            )
            return ResolutionRecord(
                ambiguity_id=ambiguity.ambiguity_id,
                ambiguity=ambiguity,
                assessment=assessment,
                materiality=materiality,
                risk=risk,
                decision=ResolutionDecision.ASSUME_WITH_DISCLOSURE,
                selected_candidate=top,
                patches=(patch,),
                assumption=assumption,
                reason_codes=("OPEN_WORLD_SINGLE_KNOWN_CANDIDATE", "ASSUME_WITH_DISCLOSURE"),
                rationale=assumption.disclosure_text,
            )

        # Verified academic scope default when multiple candidates exist but one aligns with student's verified scope
        if (
            cov == CandidateCoverage.MULTIPLE_CANDIDATES
            and top.evidence_tier == 2
            and risk == ResolutionRisk.LOW
            and assessment.score_margin >= 0.10
        ):
            alts = tuple(c.canonical_name for c in compat[1 : budget.max_preserve_multiple + 1])
            assumption = AssumptionRecord(
                assumption_id=f"ASM_{ambiguity.ambiguity_id}",
                ambiguity_id=ambiguity.ambiguity_id,
                parent_question_id=ambiguity.parent_question_id,
                subquery_ids=ambiguity.subquery_ids,
                assumed_value=top.canonical_name,
                assumed_canonical_id=top.candidate_id,
                disclosure_text=f"Using your verified academic scope ({top.canonical_name}); let me know if you meant another option.",
                alternatives_noted=alts,
                reason_codes=("VERIFIED_SCOPE_DEFAULT",),
            )
            patch = _make_patch(
                ambiguity,
                operation=PatchOperation.APPLY_ASSUMPTION,
                resolved_value=top.canonical_name,
                resolved_canonical_id=top.candidate_id,
                rationale=assumption.disclosure_text,
            )
            return ResolutionRecord(
                ambiguity_id=ambiguity.ambiguity_id,
                ambiguity=ambiguity,
                assessment=assessment,
                materiality=materiality,
                risk=risk,
                decision=ResolutionDecision.ASSUME_WITH_DISCLOSURE,
                selected_candidate=top,
                patches=(patch,),
                assumption=assumption,
                reason_codes=("VERIFIED_SCOPE_DEFAULT", "ASSUME_WITH_DISCLOSURE"),
                rationale=assumption.disclosure_text,
            )

    # ── Step 8: High-Risk / Action-Sensitive / Conflicting / Incomplete / Unresolved -> ASK_CLARIFICATION ──
    reasons: list[str] = []
    if risk == ResolutionRisk.ACTION_SENSITIVE:
        reasons.append("ACTION_SENSITIVE_AMBIGUITY")
    elif risk == ResolutionRisk.HIGH:
        reasons.append("HIGH_RISK_AMBIGUITY")
    if ambiguity.condition == UnresolvedCondition.SOURCE_CONTRADICTION or ambiguity.ambiguity_type == AmbiguityType.CONFLICTING_CONTEXT:
        reasons.append("CONFLICTING_CONTEXT")
    if cov == CandidateCoverage.INCOMPLETE_CANDIDATE_SET:
        reasons.append("INCOMPLETE_CANDIDATE_SET")
    elif cov == CandidateCoverage.MULTIPLE_CANDIDATES:
        reasons.append("INSUFFICIENT_EVIDENCE_MARGIN")
    elif cov == CandidateCoverage.NO_KNOWN_CANDIDATES:
        reasons.append("UNRESOLVED_REFERENCE_NO_CANDIDATES")
    else:
        reasons.append("REQUIRES_USER_DISAMBIGUATION")

    return ResolutionRecord(
        ambiguity_id=ambiguity.ambiguity_id,
        ambiguity=ambiguity,
        assessment=assessment,
        materiality=materiality,
        risk=risk,
        decision=ResolutionDecision.ASK_CLARIFICATION,
        preserved_candidates=compat[: budget.max_clarification_options],
        reason_codes=tuple(reasons),
        rationale=f"Cannot safely resolve '{ambiguity.mention}' automatically ({', '.join(reasons)}).",
    )
