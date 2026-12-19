"""Node 8: Semantic Frame builder, resolve-then-render standalone rewriter, and preservation checks."""
from __future__ import annotations

import re

from ..node7_followup.inheritance import extract_turn_facets, is_attribute_only_followup
from ..semantic_schemas import (
    ContextRelation,
    ConversationOperation,
    FollowupResult,
    FrameSubject,
    InheritanceOperation,
    InheritancePatch,
    ProvenanceRecord,
    ReferenceBinding,
    ResolutionStatus,
    RewriteResult,
    RewriteStatus,
    SemanticFrame,
    SharedSemanticProposal,
    UnderstandingInput,
)
from ..signals import (
    COMPARE_RE,
    NEGATION_RE,
    ExtractedSignals,
)
from .resolver import resolve_references

_WRITE_ACTION_RE = re.compile(
    r"\b(?:delete|remove|drop|sync|unsync|create|book|schedule|update|modify|cancel|send\s+email)\b",
    re.IGNORECASE,
)
_EXCLUSION_RE = re.compile(r"\b(?:except|excluding|without|other\s+than|not\s+including)\s+([^,.;?]+)", re.IGNORECASE)
_QUANTIFIER_RE = re.compile(r"\b(?:all|every|each|any|none|no|at\s+least\s+\d+|at\s+most\s+\d+|fewer\s+than\s+\d+|more\s+than\s+\d+|less\s+than\s+\d+|top\s+\d+)\b", re.IGNORECASE)
_OUTPUT_FORMAT_RE = re.compile(
    r"\b(?:in\s+a\s+table|into\s+a\s+table|as\s+a\s+table|bullet\s+points?|shorter|simpler|brief|concise|in\s+gujarati|into\s+gujarati|in\s+hindi|into\s+hindi|json)\b",
    re.IGNORECASE,
)


def _check_protected_preservation(original: str, rewritten: str, request: UnderstandingInput) -> list[str]:
    """Verify Node 8 invariants: protected spans, negation, and read-only safety."""
    violations: list[str] = []
    rew_low = (rewritten or "").casefold()
    orig_low = (original or "").casefold()

    # 1. Protected spans from Node 2 must survive unless explicitly replaced by user correction
    for sp in request.protected_spans:
        if sp.text and sp.text.casefold() in orig_low and sp.text.casefold() not in rew_low:
            violations.append(f"protected_span_lost:{sp.text}")

    # 2. Explicit negation must NEVER be removed
    if NEGATION_RE.search(original or "") and not NEGATION_RE.search(rewritten or ""):
        violations.append("negation_dropped")

    # 3. Never convert a read-only request into a write action
    if not _WRITE_ACTION_RE.search(original or "") and _WRITE_ACTION_RE.search(rewritten or ""):
        violations.append("read_converted_to_write")

    return violations


def _apply_bindings_to_text(
    text: str,
    bindings: tuple[ReferenceBinding, ...],
    patches: tuple[InheritancePatch, ...],
) -> str:
    """Resolve-then-render: substitute ONLY uniquely RESOLVED bindings and KEEP/REPLACE patches."""
    rendered = text

    # Substitute uniquely resolved references (longest mention first to avoid partial clobber)
    resolved_bindings = [
        b for b in bindings
        if b.status == ResolutionStatus.RESOLVED and b.resolved_value
        and b.reference_kind not in {"previous_answer", "deferred_retrieval_ref"}
    ]
    for b in sorted(resolved_bindings, key=lambda x: len(x.mention), reverse=True):
        if b.reference_kind == "academic_profile":
            # Keep user's phrasing and append verified scope cleanly
            rendered = re.sub(
                re.escape(b.mention),
                f"{b.mention} ({b.resolved_value})",
                rendered,
                count=1,
                flags=re.IGNORECASE,
            )
        elif b.reference_kind == "temporal":
            rendered = re.sub(
                re.escape(b.mention),
                f"{b.resolved_value}",
                rendered,
                count=1,
                flags=re.IGNORECASE,
            )
        else:
            # Handle possessive pronouns ("his email" -> "Professor X's email")
            if b.mention.casefold() in {"his", "her", "its", "their"}:
                replacement = f"{b.resolved_value}'s"
            elif b.mention.casefold() in {"which of them", "who among them"}:
                replacement = f"which of ({b.resolved_value})"
            else:
                replacement = b.resolved_value
            rendered = re.sub(
                rf"\b{re.escape(b.mention)}\b",
                lambda _m, r=replacement: r,
                rendered,
                count=1,
                flags=re.IGNORECASE,
            )

    # Apply elliptical inheritance patches when the query is short/elliptical
    # e.g. "What about IT582?" with KEEP grading_policy, Autumn, 2026-27 ->
    # "What is the grading policy of IT582 in Autumn 2026-27?"
    if patches:
        kept_attr = next((p.proposed_value for p in patches if p.field_id == "requested_attribute" and p.operation in {InheritanceOperation.KEEP, InheritanceOperation.ADD, InheritanceOperation.REPLACE}), None)
        replaced_course = next((p.proposed_value for p in patches if p.field_id == "course_code" and p.operation in {InheritanceOperation.REPLACE, InheritanceOperation.ADD}), None)
        kept_course = next((p.proposed_value for p in patches if p.field_id == "course_code" and p.operation == InheritanceOperation.KEEP), None)
        replaced_prog = next((p.proposed_value for p in patches if p.field_id == "programme" and p.operation in {InheritanceOperation.REPLACE, InheritanceOperation.ADD}), None)
        kept_prog = next((p.proposed_value for p in patches if p.field_id == "programme" and p.operation == InheritanceOperation.KEEP), None)
        kept_sem = next((p.proposed_value for p in patches if p.field_id == "semester" and p.operation in {InheritanceOperation.KEEP, InheritanceOperation.REPLACE}), None)
        kept_ay = next((p.proposed_value for p in patches if p.field_id == "academic_year" and p.operation in {InheritanceOperation.KEEP, InheritanceOperation.REPLACE}), None)
        kept_batch = next((p.proposed_value for p in patches if p.field_id == "admission_batch" and p.operation in {InheritanceOperation.KEEP, InheritanceOperation.REPLACE}), None)

        target_entity = replaced_course or replaced_prog or kept_course or kept_prog
        if is_attribute_only_followup(text) or re.match(
            r"^\s*(?:and\s+)?(?:what|how)\s+about\b"
            r"|^\s*for\s+20\d{2}\b"
            r"|^\s*not\s+\w+,?\s*i\s+meant\b"
            r"|^\s*(?:no|nope|nah),?\s+(?!(?:thank|thanks|worries|problem)\b)\S+"
            r"|^\s*actually,?\s+"
            r"|^\s*only\s+(?:for|in)\b"
            r"|^\s*and\s+(?:the\s+)?\w+",
            rendered,
            re.IGNORECASE,
        ):
            if target_entity and (kept_attr or kept_ay or kept_sem or kept_batch):
                attr_label = kept_attr.replace("_", " ") if kept_attr else "details"
                parts = [f"What is the {attr_label} of {target_entity}"]
                if kept_sem:
                    semester = f"semester {kept_sem}" if re.fullmatch(r"[1-8IVX]+", kept_sem, re.IGNORECASE) else kept_sem
                    parts.append(f"in {semester}")
                if kept_ay:
                    parts.append(kept_ay)
                if kept_batch:
                    parts.append(f"for {kept_batch} admission batch")
                rendered = " ".join(parts) + "?"
            else:
                # Append missing inherited temporal constraints if not already present
                suffix: list[str] = []
                if kept_sem and kept_sem.casefold() not in rendered.casefold():
                    semester = f"semester {kept_sem}" if re.fullmatch(r"[1-8IVX]+", kept_sem, re.IGNORECASE) else kept_sem
                    suffix.append(f"in {semester}")
                if kept_ay and kept_ay.casefold() not in rendered.casefold():
                    suffix.append(f"({kept_ay})")
                if kept_batch and kept_batch.casefold() not in rendered.casefold():
                    suffix.append(f"for {kept_batch} admission batch")
                if suffix:
                    rendered = rendered.rstrip(" ?.") + " " + " ".join(suffix) + ("?" if text.rstrip().endswith("?") else "")

    return " ".join(rendered.split()).strip()


class StandaloneRewriter:
    """Node 8 logical stage: resolves references, builds SemanticFrames, renders standalone queries."""

    def process(
        self,
        request: UnderstandingInput,
        signals: ExtractedSignals,
        followup: FollowupResult,
        proposal: SharedSemanticProposal | None = None,
    ) -> RewriteResult:
        parent_questions = request.compound_result.parent_questions
        if not parent_questions:
            from ..semantic_schemas import ParentQuestionRef
            parent_questions = (ParentQuestionRef(question_id="Q1", raw_text=request.original_query),)

        # Pure transformation-only request: preserve target & operation, no new retrieval
        if (
            followup.previous_answer_required
            and not followup.new_evidence_required
            and followup.operations == (ConversationOperation.TRANSFORM,)
        ):
            bindings = resolve_references(
                request,
                query_text=request.original_query,
                parent_question_id=parent_questions[0].question_id,
                proposal=proposal,
            )
            out_reqs = tuple(dict.fromkeys(m.group(0).strip() for m in _OUTPUT_FORMAT_RE.finditer(request.original_query)))
            prev_turn = next((t.turn_id for t in reversed(request.selected_history) if t.role == "assistant"), None)
            frame = SemanticFrame(
                frame_id="frame_Q1",
                parent_question_id=parent_questions[0].question_id,
                subject=FrameSubject(entity_type="ANSWER", value=prev_turn or "previous_answer"),
                operation=ConversationOperation.TRANSFORM,
                output_requirements=out_reqs,
                transformation_target=prev_turn or "previous_answer",
                reference_binding_ids=tuple(b.reference_id for b in bindings),
                standalone_query=request.original_query.strip(),
            )
            return RewriteResult(
                original_query=request.original_query,
                standalone_query=request.original_query.strip(),
                semantic_frames=(frame,),
                reference_bindings=bindings,
                applied_patches=followup.inheritance_patches,
                unresolved_references=tuple(b for b in bindings if b.status in {ResolutionStatus.AMBIGUOUS, ResolutionStatus.UNRESOLVED}),
                protected_spans=request.protected_spans,
                provenance=(
                    ProvenanceRecord(
                        stage="node8_rewriting",
                        source_kind="transformation_only",
                        source_id=prev_turn,
                        evidence_span=request.original_query[:120],
                    ),
                ),
                status=RewriteStatus.TRANSFORMATION_ONLY,
            )

        all_bindings: list[ReferenceBinding] = []
        all_frames: list[SemanticFrame] = []
        all_provenance: list[ProvenanceRecord] = []
        diagnostics: list[str] = []
        rendered_parts: list[str] = []

        for pq in parent_questions:
            q_followup = next((x for x in followup.per_question if x.parent_question_id == pq.question_id), None)
            q_relation = q_followup.context_relation if q_followup else followup.context_relation
            q_patches = q_followup.inheritance_patches if q_followup else tuple(
                p for p in followup.inheritance_patches if p.parent_question_id == pq.question_id
            )
            q_op = q_followup.operations[0] if (q_followup and q_followup.operations) else ConversationOperation.ASK

            # For NEW self-contained questions, do NOT resolve against unrelated history,
            # but preserve verified academic_profile, temporal, and DEFERRED intra-query bindings.
            if q_relation == ContextRelation.NEW:
                bindings = tuple(
                    b for b in resolve_references(request, query_text=pq.raw_text, parent_question_id=pq.question_id, proposal=proposal)
                    if b.reference_kind in {"academic_profile", "temporal", "deferred_retrieval_ref", "deferred"}
                    or b.status == ResolutionStatus.DEFERRED
                )
            else:
                bindings = resolve_references(
                    request,
                    query_text=pq.raw_text,
                    parent_question_id=pq.question_id,
                    proposal=proposal,
                )
            all_bindings.extend(bindings)

            # Determine standalone query via resolve-then-render
            candidate_standalone = _apply_bindings_to_text(pq.raw_text, bindings, q_patches)

            # If semantic proposal provided a frame/standalone query for this question and there are no ambiguous/unresolved bindings, validate before adopting
            has_unresolved = any(b.status in {ResolutionStatus.AMBIGUOUS, ResolutionStatus.UNRESOLVED} for b in bindings)
            if (
                proposal is not None
                and proposal.failure is None
                and not has_unresolved
                and proposal.semantic_frames
            ):
                pframe = next((f for f in proposal.semantic_frames if f.parent_question_id == pq.question_id), None)
                if pframe and pframe.standalone_query.strip():
                    violations = _check_protected_preservation(pq.raw_text, pframe.standalone_query, request)
                    if not violations:
                        candidate_standalone = pframe.standalone_query.strip()
                    else:
                        diagnostics.extend(f"proposal_rejected:{v}" for v in violations)

            # Final protected-information invariant check
            final_violations = _check_protected_preservation(pq.raw_text, candidate_standalone, request)
            if final_violations:
                diagnostics.extend(f"rewrite_reverted:{v}" for v in final_violations)
                candidate_standalone = pq.raw_text

            # Build authoritative SemanticFrame
            facets = extract_turn_facets(candidate_standalone, pq.question_id)
            temporal_constraints: dict[str, str] = {}
            if facets.academic_years:
                temporal_constraints["academic_year"] = facets.academic_years[0]
            if facets.admission_batches:
                temporal_constraints["admission_batch"] = facets.admission_batches[0]
            if facets.semesters:
                temporal_constraints["semester"] = facets.semesters[0]
            for b in bindings:
                if b.reference_kind == "temporal" and b.resolved_value:
                    temporal_constraints.setdefault("resolved_relative_date", b.resolved_value)

            academic_constraints: dict[str, str] = {}
            if facets.programmes:
                academic_constraints["programme"] = facets.programmes[0]

            subject: FrameSubject | None = None
            if facets.course_codes:
                subject = FrameSubject(entity_type="COURSE", value=facets.course_codes[0])
            elif facets.professors:
                subject = FrameSubject(entity_type="PERSON", value=facets.professors[0])
            elif facets.programmes:
                subject = FrameSubject(entity_type="PROGRAMME", value=facets.programmes[0])
            elif any(b.status == ResolutionStatus.DEFERRED for b in bindings):
                subject = FrameSubject(entity_type="PERSON_GROUP", value="deferred_instructors", is_group=True, is_deferred=True)

            exclusions = tuple(m.group(1).strip() for m in _EXCLUSION_RE.finditer(candidate_standalone))
            quantifiers = tuple(dict.fromkeys(m.group(0).strip() for m in _QUANTIFIER_RE.finditer(candidate_standalone)))
            out_reqs = tuple(dict.fromkeys(m.group(0).strip() for m in _OUTPUT_FORMAT_RE.finditer(pq.raw_text)))
            negated = bool(NEGATION_RE.search(candidate_standalone))
            unresolved_deps = tuple(
                b.mention for b in bindings if b.status in {ResolutionStatus.AMBIGUOUS, ResolutionStatus.UNRESOLVED}
            )

            frame = SemanticFrame(
                frame_id=f"frame_{pq.question_id}",
                parent_question_id=pq.question_id,
                subject=subject,
                requested_attributes=facets.attributes,
                operation=q_op,
                referenced_entities=tuple(dict.fromkeys((*facets.course_codes, *facets.professors, *facets.programmes))),
                temporal_constraints=temporal_constraints,
                academic_constraints=academic_constraints,
                exclusions=exclusions,
                negated=negated,
                quantifiers=quantifiers,
                comparison_targets=facets.course_codes if (COMPARE_RE.search(candidate_standalone) and len(facets.course_codes) >= 2) else facets.programmes if (COMPARE_RE.search(candidate_standalone) and len(facets.programmes) >= 2) else (),
                output_requirements=out_reqs,
                transformation_target="previous_answer" if (q_followup and q_followup.previous_answer_required) else None,
                reference_binding_ids=tuple(b.reference_id for b in bindings),
                unresolved_dependencies=unresolved_deps,
                standalone_query=candidate_standalone,
            )
            all_frames.append(frame)
            rendered_parts.append(candidate_standalone)
            all_provenance.append(
                ProvenanceRecord(
                    stage="node8_rewriting",
                    source_kind="resolve_then_render",
                    source_id=pq.question_id,
                    evidence_span=candidate_standalone[:120],
                )
            )

        unresolved_refs = tuple(
            b for b in all_bindings if b.status in {ResolutionStatus.AMBIGUOUS, ResolutionStatus.UNRESOLVED}
        )
        combined_standalone = " ".join(p for p in rendered_parts if p).strip() or request.original_query

        if unresolved_refs or followup.context_relation == ContextRelation.UNKNOWN:
            status = RewriteStatus.PARTIAL
        elif combined_standalone.strip() == request.original_query.strip() and not followup.inheritance_patches:
            status = RewriteStatus.UNCHANGED
        else:
            status = RewriteStatus.RESOLVED

        return RewriteResult(
            original_query=request.original_query,
            standalone_query=combined_standalone,
            semantic_frames=tuple(all_frames),
            reference_bindings=tuple(all_bindings),
            applied_patches=followup.inheritance_patches,
            unresolved_references=unresolved_refs,
            protected_spans=request.protected_spans,
            provenance=tuple(all_provenance),
            status=status,
            diagnostics=tuple(diagnostics),
        )
