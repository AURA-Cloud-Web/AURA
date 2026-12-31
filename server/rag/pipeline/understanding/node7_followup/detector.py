"""Node 7: Multidimensional Follow-up Detector."""
from __future__ import annotations

import re

from ..semantic_schemas import (
    AmbiguityRecord,
    ContextDependency,
    ContextRelation,
    ConversationOperation,
    FollowupResult,
    InheritancePatch,
    ProvenanceRecord,
    QuestionFollowupAnalysis,
    SharedSemanticProposal,
    UnderstandingInput,
)
from ..signals import (
    COMPARE_RE,
    CORRECTION_RE,
    DEMONSTRATIVE_RE,
    ELLIPTICAL_RE,
    GROUP_REF_RE,
    ORDINAL_RE,
    PREV_ANSWER_REF_RE,
    REFINEMENT_RE,
    TRANSFORM_RE,
    ExtractedSignals,
    pronoun_references,
)
from .inheritance import (
    build_inheritance_patches,
    extract_turn_facets,
    is_attribute_only_followup,
)

_EXTEND_RE = re.compile(
    r"^\s*(?:and\s+|also\s+|plus\s+|what\s+else\b|tell\s+me\s+more\b|what\s+about\b|how\s+about\b|અને\s+|और\s+)",
    re.IGNORECASE,
)


def _question_signals(text: str) -> dict[str, bool]:
    t = text or ""
    return {
        "pronoun": bool(pronoun_references(t)),
        "demonstrative": bool(DEMONSTRATIVE_RE.search(t)),
        "ordinal": bool(ORDINAL_RE.search(t)),
        "group_ref": bool(GROUP_REF_RE.search(t)),
        "elliptical": bool(ELLIPTICAL_RE.search(t)),
        "correction": bool(CORRECTION_RE.search(t)),
        "refinement": bool(REFINEMENT_RE.search(t)),
        "transform": bool(TRANSFORM_RE.search(t)),
        "prev_answer": bool(PREV_ANSWER_REF_RE.search(t)),
        "compare": bool(COMPARE_RE.search(t)),
        "extend": bool(_EXTEND_RE.search(t)),
    }


class FollowupDetector:
    """Node 7 logical stage: reconciles deterministic signals and shared proposal."""

    def process(
        self,
        request: UnderstandingInput,
        signals: ExtractedSignals,
        proposal: SharedSemanticProposal | None = None,
    ) -> FollowupResult:
        has_context = bool(request.selected_history or request.thread_summary)
        parent_questions = request.compound_result.parent_questions
        if not parent_questions:
            from ..semantic_schemas import ParentQuestionRef
            parent_questions = (ParentQuestionRef(question_id="Q1", raw_text=request.original_query),)

        per_question: list[QuestionFollowupAnalysis] = []
        all_ops: list[ConversationOperation] = []
        all_deps: list[ContextDependency] = []
        all_patches: list[InheritancePatch] = []
        all_turn_ids: list[str] = []
        uncertainties: list[AmbiguityRecord] = []
        provenance: list[ProvenanceRecord] = []

        valid_turn_ids = {m.turn_id for m in request.selected_history}

        for pq in parent_questions:
            qs = _question_signals(pq.raw_text)
            if not has_context and re.search(r"\b(?:what|when|why|where|how|who|which|do i|can i|should i)\b", pq.raw_text, re.I):
                # A standalone question may contain negatives or filters.
                qs["correction"] = qs["refinement"] = False
            if has_context and is_attribute_only_followup(pq.raw_text):
                latest_user = next((turn.content for turn in reversed(request.selected_history)
                                    if turn.role == "user"), request.thread_summary or "")
                facets = extract_turn_facets(latest_user)
                if facets.programmes or facets.course_codes:
                    qs["elliptical"] = True
            # Intra-sentence multi-hop ("Who teaches X and what are their office hours?") uses
            # "their/his/her" as an intra-query deferred dependency, NOT a cross-turn follow-up cue.
            if re.search(r"\bwho\s+teaches?\b", pq.raw_text, re.IGNORECASE) and not has_context:
                qs["pronoun"] = False
                qs["group_ref"] = False
            q_has_ctx_cue = any((
                qs["pronoun"], qs["demonstrative"], qs["ordinal"], qs["group_ref"],
                qs["elliptical"], qs["correction"], qs["refinement"], qs["transform"], qs["prev_answer"],
            ))
            is_mixed_q = bool(
                qs["transform"]
                and re.search(
                    r"\b(?:and\s+(?:tell|give|show|what|who|when|where|list|find|check)|also\s+(?:tell|what|who|when))\b",
                    pq.raw_text,
                    re.IGNORECASE,
                )
            )

            # Determine context_relation (never contextual solely because history exists!)
            if is_mixed_q:
                relation = ContextRelation.MIXED
            elif q_has_ctx_cue:
                if has_context:
                    relation = ContextRelation.CONTEXTUAL
                else:
                    # Contextual cue with no selected history -> UNKNOWN (cannot invent context)
                    relation = ContextRelation.UNKNOWN
                    uncertainties.append(
                        AmbiguityRecord(
                            ambiguity_id=f"amb_n7_{pq.question_id}",
                            stage="node7_followup",
                            kind="unresolved_reference",
                            mention=pq.raw_text,
                            parent_question_id=pq.question_id,
                            reason="Contextual reference detected but no selected conversation history is available.",
                        )
                    )
            else:
                relation = ContextRelation.NEW

            # Determine conversational operations (multi-label!)
            ops: list[ConversationOperation] = []
            if qs["transform"]:
                ops.append(ConversationOperation.TRANSFORM)
            if qs["correction"]:
                ops.append(ConversationOperation.CORRECT)
            if qs["refinement"]:
                ops.append(ConversationOperation.REFINE)
            if qs["compare"]:
                ops.append(ConversationOperation.COMPARE)
            if qs["extend"] and relation != ContextRelation.NEW and ConversationOperation.CORRECT not in ops:
                ops.append(ConversationOperation.EXTEND)
            if (
                (is_mixed_q or not ops or (relation == ContextRelation.NEW and ConversationOperation.ASK not in ops))
                and ConversationOperation.ASK not in ops
                and not (qs["transform"] and not is_mixed_q and len(ops) == 1)
            ):
                ops.append(ConversationOperation.ASK)
            if not ops:
                ops.append(ConversationOperation.ASK)

            # Determine context dependencies
            deps: list[ContextDependency] = []
            if relation in {ContextRelation.CONTEXTUAL, ContextRelation.MIXED}:
                if qs["pronoun"] or qs["demonstrative"] or qs["elliptical"] or qs["correction"]:
                    deps.append(ContextDependency.ENTITY)
                if qs["elliptical"] or qs["extend"]:
                    deps.append(ContextDependency.ATTRIBUTE)
                if qs["refinement"] or qs["correction"] or qs["elliptical"]:
                    deps.append(ContextDependency.CONSTRAINT)
                if qs["transform"] or qs["prev_answer"] or qs["ordinal"]:
                    deps.append(ContextDependency.ANSWER)
                if qs["group_ref"] or qs["ordinal"] or (qs["refinement"] and not qs["transform"]):
                    deps.append(ContextDependency.RESULT_SET)
                if (
                    signals.relative_dates
                    or re.search(r"\b(?:20\d{2}|instead|semester|autumn|winter)\b", pq.raw_text, re.IGNORECASE)
                ) and (qs["elliptical"] or qs["correction"]):
                    deps.append(ContextDependency.TEMPORAL_SCOPE)

            # Deduplicate while preserving order
            deps = list(dict.fromkeys(deps))
            ops = list(dict.fromkeys(ops))

            # Context inheritance patches
            patches = build_inheritance_patches(
                request,
                signals,
                parent_question_id=pq.question_id,
                query_text=pq.raw_text,
                is_contextual=relation in {ContextRelation.CONTEXTUAL, ContextRelation.MIXED},
            )

            # Merge any valid proposal patches for this question (never trusting invalid turn IDs).
            # Explicit proposal patches (e.g., REMOVE) override deterministic KEEP patches for the same field.
            if proposal is not None and relation != ContextRelation.NEW:
                patch_by_field = {p.field_id: p for p in patches}
                for pp in proposal.inheritance_patches:
                    if pp.parent_question_id == pq.question_id and (
                        pp.source_turn_id is None or pp.source_turn_id in valid_turn_ids or pp.source_turn_id == "current"
                    ):
                        patch_by_field[pp.field_id] = pp
                patches = tuple(patch_by_field.values())

            ref_turns = tuple(
                dict.fromkeys(
                    p.source_turn_id
                    for p in patches
                    if p.source_turn_id and p.source_turn_id in valid_turn_ids
                )
            )
            if not ref_turns and relation in {ContextRelation.CONTEXTUAL, ContextRelation.MIXED} and request.selected_history:
                ref_turns = (request.selected_history[-1].turn_id,)

            prev_answer_req = bool(
                ConversationOperation.TRANSFORM in ops
                or ContextDependency.ANSWER in deps
                or qs["prev_answer"]
            )
            # Transformation-only does not require new external evidence; MIXED or ASK does.
            new_evidence_req = not (
                ConversationOperation.TRANSFORM in ops
                and len(ops) == 1
                and not is_mixed_q
            )

            q_notes: tuple[str, ...] = ()
            if relation == ContextRelation.UNKNOWN:
                q_notes = ("missing_selected_context_for_reference",)

            per_question.append(
                QuestionFollowupAnalysis(
                    parent_question_id=pq.question_id,
                    context_relation=relation,
                    operations=tuple(ops),
                    dependencies=tuple(deps),
                    inheritance_patches=patches,
                    referenced_turn_ids=ref_turns,
                    previous_answer_required=prev_answer_req,
                    new_evidence_required=new_evidence_req,
                    uncertainty_notes=q_notes,
                )
            )

            for op in ops:
                if op not in all_ops:
                    all_ops.append(op)
            for dep in deps:
                if dep not in all_deps:
                    all_deps.append(dep)
            all_patches.extend(patches)
            for tid in ref_turns:
                if tid not in all_turn_ids:
                    all_turn_ids.append(tid)

            provenance.append(
                ProvenanceRecord(
                    stage="node7_followup",
                    source_kind="deterministic_signals",
                    source_id=pq.question_id,
                    evidence_span=pq.raw_text[:120],
                    detail=f"relation={relation.value};ops={[o.value for o in ops]}",
                )
            )

        # Aggregate overall context_relation across parent questions
        relations = {q.context_relation for q in per_question}
        if ContextRelation.MIXED in relations or (
            ContextRelation.NEW in relations and ContextRelation.CONTEXTUAL in relations
        ):
            overall_relation = ContextRelation.MIXED
        elif ContextRelation.CONTEXTUAL in relations:
            overall_relation = ContextRelation.CONTEXTUAL
        elif ContextRelation.UNKNOWN in relations:
            overall_relation = ContextRelation.UNKNOWN
        else:
            overall_relation = ContextRelation.NEW

        # Only reconcile proposal operations/relations when proposal came from SEMANTIC mode
        # (never let deterministic default operations=(ASK,) clobber pure TRANSFORM).
        if (
            proposal is not None
            and proposal.failure is None
            and proposal.source.value == "semantic"
        ):
            if proposal.context_relation == ContextRelation.MIXED and overall_relation == ContextRelation.CONTEXTUAL:
                overall_relation = ContextRelation.MIXED
            for op in proposal.operations:
                if op not in all_ops and (overall_relation != ContextRelation.NEW or op in {ConversationOperation.ASK, ConversationOperation.COMPARE}):
                    all_ops.append(op)

        prev_answer_required = any(q.previous_answer_required for q in per_question)
        new_evidence_required = any(q.new_evidence_required for q in per_question)

        return FollowupResult(
            context_relation=overall_relation,
            operations=tuple(all_ops) or (ConversationOperation.ASK,),
            dependencies=tuple(all_deps),
            inheritance_patches=tuple(all_patches),
            referenced_turn_ids=tuple(all_turn_ids),
            previous_answer_required=prev_answer_required,
            new_evidence_required=new_evidence_required,
            per_question=tuple(per_question),
            uncertainties=tuple(uncertainties),
            provenance=tuple(provenance),
        )
