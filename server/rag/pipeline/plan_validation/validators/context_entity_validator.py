"""Stage 13.5: Context & Entity Grounding Validation.

Verifies:
- Node 11 ambiguity decisions are preserved:
  - ASK_CLARIFICATION / BLOCKED_BY_AMBIGUITY requirements never silently executed
  - PRESERVE_MULTIPLE candidates retained in preserved_constraints
  - ASSUME_WITH_DISCLOSURE assumptions retained on RequirementFolderPlan
- Unresolved pronouns/references from Node 8 never silently executed without resolution
- Current-turn explicit overrides (REPLACE inheritance patches) are respected
- Course vs course-offering distinction preserved when offering_ambiguous=True
- Ungrounded entity substitutions detected
- Known corpus metadata mismatches flagged as non-blocking warnings when unacknowledged
"""
from __future__ import annotations

import re
import time

from pipeline.ambiguity.schemas import RequirementStatus, ResolutionDecision
from pipeline.folder_selection.upstream_adapter import is_false_alias_or_generic_block
from pipeline.understanding.semantic_schemas import InheritanceOperation, ResolutionStatus

from ..issue_codes import IssueCode
from ..schemas import (
    CheckStatus,
    PlanValidationInput,
    ValidationCheckResult,
    ValidationIssue,
)
from ._helpers import IssueBuilder, make_check


LAYER = "13.5_context_entity_grounding"

_UNRESOLVED_PRONOUN_RE = re.compile(
    r"^(?:what\s+about\s+(?:it|that|this|them|him|her)\b|and\s+(?:it|that|him|her)\b)",
    re.IGNORECASE,
)


def validate_context_and_entities(
    val_input: PlanValidationInput,
    builder: IssueBuilder,
) -> tuple[list[ValidationIssue], list[ValidationCheckResult]]:
    """Validate context provenance, entity grounding, and Node 11 ambiguity preservation."""
    t0 = time.perf_counter()
    issues: list[ValidationIssue] = []
    checks: list[ValidationCheckResult] = []
    plan = val_input.folder_selection
    if plan is None:
        return issues, [
            make_check(check_id="context.grounding", layer=LAYER, status=CheckStatus.NOT_RUN)
        ]

    plan_by_id = {rp.requirement_id: rp for rp in plan.requirement_plans}
    amb = val_input.ambiguity_result
    understanding = val_input.understanding_result

    # 1. Node 11 ambiguity decision preservation
    amb_issues: list[ValidationIssue] = []
    if amb is not None:
        if (
            amb.overall_decision == ResolutionDecision.ASK_CLARIFICATION
            and not amb.requirement_resolutions
        ):
            dispatched_ids = [rp.requirement_id for rp in plan.requirement_plans if rp.dispatchable_to_rag]
            if dispatched_ids:
                amb_issues.append(
                    builder.make(
                        code=IssueCode.UNRESOLVED_AMBIGUITY_EXECUTED,
                        layer=LAYER,
                        requirement_ids=dispatched_ids,
                        field_path="ambiguity_result.overall_decision",
                        message=(
                            "Node 11 overall_decision is ASK_CLARIFICATION, but plan marked "
                            "requirement(s) dispatchable_to_rag=True."
                        ),
                    )
                )

        if (
            amb.overall_decision == ResolutionDecision.ASSUME_WITH_DISCLOSURE
            and amb.assumptions
            and not amb.requirement_resolutions
        ):
            missing_disc = [
                rp.requirement_id
                for rp in plan.requirement_plans
                if rp.dispatchable_to_rag and not rp.assumptions
            ]
            if missing_disc:
                amb_issues.append(
                    builder.make(
                        code=IssueCode.ASSUMPTION_DISCLOSURE_DROPPED,
                        layer=LAYER,
                        requirement_ids=missing_disc,
                        field_path="ambiguity_result.assumptions",
                        message="Node 11 top-level assumption disclosure record was dropped from retrieval plan.",
                    )
                )

        for rr in amb.requirement_resolutions:
            rp = plan_by_id.get(rr.requirement_id)
            if rp is None:
                continue

            if (
                rr.status == RequirementStatus.BLOCKED_BY_AMBIGUITY
                or rr.decision == ResolutionDecision.ASK_CLARIFICATION
            ) and rp.dispatchable_to_rag and not is_false_alias_or_generic_block(rr, amb, rp.resolved_query):
                amb_issues.append(
                    builder.make(
                        code=IssueCode.UNRESOLVED_AMBIGUITY_EXECUTED,
                        layer=LAYER,
                        requirement_ids=[rp.requirement_id],
                        field_path=f"requirement_plans[{rp.requirement_id}].dispatchable_to_rag",
                        message=(
                            f"Requirement '{rp.requirement_id}' requires clarification per Node 11 "
                            "but was marked dispatchable_to_rag=True."
                        ),
                    )
                )

            if rr.decision == ResolutionDecision.PRESERVE_MULTIPLE and rr.preserved_candidate_ids:
                plan_cands = set(rp.preserved_constraints.get("preserved_candidate_ids") or ())
                missing_cands = [c for c in rr.preserved_candidate_ids if c not in plan_cands]
                if missing_cands:
                    amb_issues.append(
                        builder.make(
                            code=IssueCode.AMBIGUOUS_CANDIDATES_DROPPED,
                            layer=LAYER,
                            requirement_ids=[rp.requirement_id],
                            field_path=f"requirement_plans[{rp.requirement_id}].preserved_constraints",
                            message=(
                                f"Requirement '{rp.requirement_id}' dropped preserved ambiguity "
                                f"candidate(s): {', '.join(missing_cands)}."
                            ),
                        )
                    )

            if rr.decision == ResolutionDecision.ASSUME_WITH_DISCLOSURE and rr.assumptions:
                if not rp.assumptions:
                    amb_issues.append(
                        builder.make(
                            code=IssueCode.ASSUMPTION_DISCLOSURE_DROPPED,
                            layer=LAYER,
                            requirement_ids=[rp.requirement_id],
                            field_path=f"requirement_plans[{rp.requirement_id}].assumptions",
                            message=(
                                f"Requirement '{rp.requirement_id}' dropped Node 11 assumption "
                                "disclosure record."
                            ),
                        )
                    )

    issues.extend(amb_issues)
    checks.append(
        make_check(
            check_id="context.ambiguity_preservation",
            layer=LAYER,
            status=(
                CheckStatus.NOT_APPLICABLE
                if amb is None
                else (CheckStatus.FAIL if any(i.blocking for i in amb_issues) else CheckStatus.PASS)
            ),
            issues=amb_issues,
        )
    )

    # 2. Reference provenance, unresolved references, current-turn override, entity grounding
    ent_issues: list[ValidationIssue] = []
    if understanding is not None:
        resolved_by_node11: set[str] = set()
        if amb is not None:
            for patch in amb.patches:
                resolved_by_node11.add(patch.target_id)
                if patch.previous_value:
                    resolved_by_node11.add(patch.previous_value.strip().lower())

        for uref in understanding.rewrite.unresolved_references:
            if (
                uref.reference_id in resolved_by_node11
                or uref.mention.strip().lower() in resolved_by_node11
            ):
                continue
            affected = [
                rp.requirement_id
                for rp in plan.requirement_plans
                if rp.dispatchable_to_rag and rp.parent_question_id == uref.parent_question_id
            ]
            if affected:
                ent_issues.append(
                    builder.make(
                        code=IssueCode.UNRESOLVED_REFERENCE_SILENTLY_EXECUTED,
                        layer=LAYER,
                        requirement_ids=affected,
                        field_path=f"rewrite.unresolved_references[{uref.reference_id}]",
                        message=(
                            f"Unresolved reference '{uref.mention}' was silently passed to "
                            "dispatchable retrieval without clarification."
                        ),
                    )
                )

        for patch in understanding.followup.inheritance_patches:
            if patch.operation == InheritanceOperation.REPLACE and patch.proposed_value:
                prop_low = patch.proposed_value.strip().lower()
                prev_low = (patch.previous_value or "").strip().lower()
                parent_plans = [
                    rp
                    for rp in plan.requirement_plans
                    if rp.dispatchable_to_rag and rp.parent_question_id == patch.parent_question_id
                ]
                if parent_plans:
                    joined = " ".join(rp.resolved_query.lower() for rp in parent_plans)
                    if prop_low not in joined:
                        ent_issues.append(
                            builder.make(
                                code=IssueCode.CURRENT_TURN_OVERRIDE_LOST,
                                layer=LAYER,
                                requirement_ids=[rp.requirement_id for rp in parent_plans],
                                field_path=f"followup.inheritance_patches[{patch.field_id}]",
                                message=(
                                    f"Current-turn override '{patch.proposed_value}' was lost "
                                    f"(previous value '{prev_low}' may have persisted)."
                                ),
                            )
                        )

    # Explicit linguistic current-turn override ("X instead of Y")
    m_instead = re.search(
        r"\b(?:check|show|for|use|switch\s+to|make\s+it|want)?\s*([A-Za-z0-9.\- ]{2,35}?)\s+instead\s+of\s+([A-Za-z0-9.\- ]{2,35})",
        val_input.original_query or "",
        re.IGNORECASE,
    )
    if m_instead:
        new_val = re.sub(r"^(?:actually|no|wait|check|show|give|me|for|the)\s+", "", m_instead.group(1).strip(), flags=re.IGNORECASE).strip(" ,.?!").lower()
        old_val = m_instead.group(2).strip(" ,.?!").lower()
        dispatchable_rps = [rp for rp in plan.requirement_plans if rp.dispatchable_to_rag]
        if new_val and old_val and dispatchable_rps:
            joined_all = " ".join(rp.resolved_query.lower() for rp in dispatchable_rps)
            if new_val not in joined_all and old_val in joined_all:
                ent_issues.append(
                    builder.make(
                        code=IssueCode.CURRENT_TURN_OVERRIDE_LOST,
                        layer=LAYER,
                        requirement_ids=[rp.requirement_id for rp in dispatchable_rps],
                        field_path="original_query.override",
                        message=(
                            f"Current-turn override '{new_val}' (replacing '{old_val}') was lost "
                            "in the retrieval plan."
                        ),
                    )
                )

    if understanding is not None:
        for mention in understanding.extraction.mentions:
            if mention.offering_ambiguous and mention.resolution_status == ResolutionStatus.AMBIGUOUS:
                if amb is not None and any(p.target_id == mention.id for p in amb.patches):
                    continue
                affected = [
                    rp.requirement_id
                    for rp in plan.requirement_plans
                    if rp.dispatchable_to_rag
                    and (not mention.subquery_refs or rp.requirement_id in mention.subquery_refs)
                    and not rp.assumptions
                    and not rp.preserved_constraints.get("preserved_candidate_ids")
                ]
                if affected:
                    ent_issues.append(
                        builder.make(
                            code=IssueCode.COURSE_OFFERING_CONFLATED,
                            layer=LAYER,
                            requirement_ids=affected,
                            field_path=f"extraction.mentions[{mention.id}]",
                            message=(
                                f"Ambiguous course offering for '{mention.surface_form}' was "
                                "dispatched without preserving offering candidates or disclosure."
                            ),
                        )
                    )

        for mention in understanding.extraction.mentions:
            if mention.resolution_status == ResolutionStatus.RESOLVED and mention.canonical_id:
                target_rps = [
                    rp
                    for rp in plan.requirement_plans
                    if rp.dispatchable_to_rag
                    and (not mention.subquery_refs or rp.requirement_id in mention.subquery_refs)
                ]
                if not target_rps:
                    continue
                joined = " ".join(rp.resolved_query.lower() for rp in target_rps)
                surf = mention.surface_form.strip().lower()
                norm = mention.normalized_form.strip().lower()
                cand_names = [
                    c.canonical_name.strip().lower()
                    for c in understanding.extraction.candidates
                    if c.candidate_id == mention.canonical_id
                ]
                acceptable = {surf, norm, *cand_names} - {""}
                if acceptable and not any(a in joined for a in acceptable):
                    compact_joined = re.sub(r"[\s\-]+", "", joined)
                    if not any(re.sub(r"[\s\-]+", "", a) in compact_joined for a in acceptable):
                        ent_issues.append(
                            builder.make(
                                code=IssueCode.UNGROUNDED_ENTITY_SUBSTITUTION,
                                layer=LAYER,
                                requirement_ids=[rp.requirement_id for rp in target_rps],
                                field_path=f"extraction.mentions[{mention.id}]",
                                message=(
                                    f"Grounded entity '{mention.surface_form}' was dropped or "
                                    "substituted with an ungrounded term."
                                ),
                            )
                        )

    for rp in plan.requirement_plans:
        if rp.dispatchable_to_rag and _UNRESOLVED_PRONOUN_RE.match((rp.resolved_query or "").strip()):
            ent_issues.append(
                builder.make(
                    code=IssueCode.UNRESOLVED_REFERENCE_SILENTLY_EXECUTED,
                    layer=LAYER,
                    requirement_ids=[rp.requirement_id],
                    field_path=f"requirement_plans[{rp.requirement_id}].resolved_query",
                    message=f"Requirement '{rp.requirement_id}' still starts with an unresolved follow-up pronoun.",
                )
            )

    # 3. Corpus metadata mismatch awareness (non-blocking warning)
    view = val_input.authorized_folder_view
    if view is not None:
        for rp in plan.requirement_plans:
            if not rp.dispatchable_to_rag:
                continue
            for fid in rp.primary_folders:
                prof = view.folders.get(fid)
                if prof and prof.metadata_mismatches:
                    ent_issues.append(
                        builder.make(
                            code=IssueCode.METADATA_MISMATCH_UNACKNOWLEDGED,
                            layer=LAYER,
                            requirement_ids=[rp.requirement_id],
                            field_path=f"requirement_plans[{rp.requirement_id}].primary_folders",
                            message=(
                                f"Target folder '{fid}' has {len(prof.metadata_mismatches)} known "
                                "filename-vs-metadata temporal mismatch(es); verify dates during synthesis."
                            ),
                        )
                    )
                    break

    issues.extend(ent_issues)
    checks.append(
        make_check(
            check_id="context.entity_and_reference_grounding",
            layer=LAYER,
            status=CheckStatus.FAIL if any(i.blocking for i in ent_issues) else CheckStatus.PASS,
            issues=ent_issues,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )
    )

    return issues, checks
