"""Stages 11.1 & 11.2: Ambiguity Inventory and Domain-Specific Ambiguity Classification."""
from __future__ import annotations

import re

from pipeline.understanding.semantic_schemas import (
    AmbiguityRecord,
    EntityMention,
    ReferenceBinding,
    ResolutionStatus,
    SemanticUnderstandingStatus,
)

from .schemas import (
    AmbiguityResolutionInput,
    AmbiguityType,
    InventoryAmbiguityRecord,
    UnresolvedCondition,
)

_FACULTY_INITIALS_PATTERN = re.compile(
    r"(?:\b(?:prof\.?|dr\.?)\s+(?P<after>[A-Z]{2,3})\b|\b(?P<before>[A-Z]{2,3})\s+(?:sir|ma['’]?am|prof\.?)\b)"
)
_TEMPORAL_AMBIG_RE = re.compile(
    r"\b(?:last\s+year|this\s+year|next\s+year|recent|latest|current|old|new|previous\s+semester|this\s+semester|next\s+semester)\b",
    re.IGNORECASE,
)
_BATCH_RE = re.compile(r"\b(?:batch|intake|admission\s+year|20\d{2}\s+batch)\b", re.IGNORECASE)
_POLICY_VERSION_RE = re.compile(r"\b(?:new\s+policy|old\s+policy|revised\s+policy|updated\s+rule|latest\s+policy)\b", re.IGNORECASE)
_PROGRAMME_BROAD_RE = re.compile(r"\b(?:b\.?\s*tech|m\.?\s*tech|m\.?\s*sc|phd|ph\.?\s*d)\b", re.IGNORECASE)
_SPECIALIZATION_RE = re.compile(r"\b(?:ict|cs|evd|mnc|ds|data\s+science|vlsi|ml|ai)\b", re.IGNORECASE)


def _norm_mention(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().casefold())


def classify_ambiguity_type(
    kind: str,
    mention: str,
    *,
    entity_type: str | None = None,
    reason: str = "",
) -> AmbiguityType:
    """Stage 11.2 deterministic domain-specific ambiguity classification."""
    k = (kind or "").strip().lower()
    et = (entity_type or "").strip().upper()
    m_low = (mention or "").strip().lower()
    r_low = (reason or "").strip().lower()

    if k in {"pronoun", "unresolved_reference", "reference"}:
        if any(w in m_low for w in ("they", "them", "these", "those", "both", "all of them")):
            return AmbiguityType.RESULT_SET
        return AmbiguityType.REFERENTIAL
    if k in {"faculty_initials", "faculty_identity"} or et == "FACULTY":
        return AmbiguityType.FACULTY_IDENTITY
    if k == "course_offering" or et == "COURSE_OFFERING" or "offering" in r_low:
        return AmbiguityType.COURSE_OFFERING
    if k in {"entity_abbreviation", "course_identity"} or et == "COURSE":
        return AmbiguityType.COURSE_IDENTITY
    if k == "programme" or et == "PROGRAMME":
        return AmbiguityType.PROGRAMME
    if k == "specialization" or et == "SPECIALIZATION":
        return AmbiguityType.SPECIALIZATION
    if k == "academic_year" or et == "ACADEMIC_YEAR":
        return AmbiguityType.ACADEMIC_YEAR
    if k == "admission_batch" or et == "ADMISSION_BATCH" or _BATCH_RE.search(m_low):
        return AmbiguityType.ADMISSION_BATCH
    if k == "semester" or et == "SEMESTER":
        return AmbiguityType.SEMESTER
    if k == "temporal" or _TEMPORAL_AMBIG_RE.search(m_low):
        return AmbiguityType.TEMPORAL
    if k == "policy_version" or _POLICY_VERSION_RE.search(m_low):
        return AmbiguityType.POLICY_VERSION
    if k == "policy_applicability":
        return AmbiguityType.POLICY_APPLICABILITY
    if k == "scope":
        if "batch" in r_low or "programme" in r_low or "policy" in r_low:
            return AmbiguityType.POLICY_APPLICABILITY
        return AmbiguityType.CONSTRAINT_SCOPE
    if k == "attribute":
        return AmbiguityType.ATTRIBUTE
    if k == "relationship":
        return AmbiguityType.RELATIONSHIP
    if k == "constraint_scope":
        return AmbiguityType.CONSTRAINT_SCOPE
    if k == "result_set":
        return AmbiguityType.RESULT_SET
    if k == "comparison_target":
        return AmbiguityType.COMPARISON_TARGET
    if k == "output_target":
        return AmbiguityType.OUTPUT_TARGET
    if k in {"missing_required_field", "missing_field"}:
        return AmbiguityType.MISSING_REQUIRED_FIELD
    if k in {"conflicting_context", "contradiction", "conflict"}:
        return AmbiguityType.CONFLICTING_CONTEXT
    if _FACULTY_INITIALS_PATTERN.search(mention or ""):
        return AmbiguityType.FACULTY_IDENTITY
    return AmbiguityType.UNKNOWN


def classify_unresolved_condition(
    *,
    kind: str,
    reason: str = "",
    status: ResolutionStatus | None = None,
    has_candidates: bool = False,
    is_deferred: bool = False,
    is_invalid_structure: bool = False,
    is_unknown_entity: bool = False,
) -> UnresolvedCondition:
    """Stage 11.1 classification distinguishing intent ambiguity from non-ambiguity conditions."""
    r_low = (reason or "").lower()
    k_low = (kind or "").lower()

    if is_invalid_structure or "invalid" in r_low or "cycle" in r_low or "dangling" in r_low:
        return UnresolvedCondition.INVALID_UPSTREAM_STRUCTURE
    if is_deferred or status == ResolutionStatus.DEFERRED or "deferred" in r_low or "multi_hop" in r_low:
        return UnresolvedCondition.DEFERRED_RETRIEVAL_DEPENDENCY
    if "contradict" in r_low or "conflict" in k_low:
        return UnresolvedCondition.SOURCE_CONTRADICTION
    if k_low in {"missing_required_field", "missing_field"} or "missing_required" in r_low:
        return UnresolvedCondition.MISSING_REQUIRED_USER_INFORMATION
    if is_unknown_entity and not has_candidates:
        return UnresolvedCondition.UNKNOWN_ENTITY
    if "missing_knowledge" in r_low or "no_evidence" in r_low:
        return UnresolvedCondition.MISSING_KNOWLEDGE_EVIDENCE
    return UnresolvedCondition.USER_INTENT_AMBIGUITY


def _subquery_ids_for_parent(inp: AmbiguityResolutionInput, parent_qid: str) -> tuple[str, ...]:
    reqs = inp.understanding.decomposition.requirements
    matched = tuple(r.id for r in reqs if r.parent_question_id == parent_qid)
    if matched:
        return matched
    return tuple(r.id for r in reqs[:1]) if reqs else ("R1",)


def _requested_attributes_for(inp: AmbiguityResolutionInput, parent_qid: str, subquery_ids: tuple[str, ...]) -> tuple[str, ...]:
    attrs: list[str] = []
    for req in inp.understanding.decomposition.requirements:
        if req.id in subquery_ids or req.parent_question_id == parent_qid:
            for a in req.requested_attributes:
                if a not in attrs:
                    attrs.append(a)
    for ra in inp.understanding.extraction.requested_attributes:
        if parent_qid in ra.parent_question_refs or any(sq in ra.subquery_refs for sq in subquery_ids):
            if ra.name not in attrs:
                attrs.append(ra.name)
    return tuple(attrs)


def build_ambiguity_inventory(inp: AmbiguityResolutionInput) -> tuple[InventoryAmbiguityRecord, ...]:
    """Stages 11.1 + 11.2: Collect, deduplicate, and classify all ambiguities from Nodes 7-10."""
    und = inp.understanding
    records: list[InventoryAmbiguityRecord] = []
    seen_exact: dict[tuple[str, str, AmbiguityType], int] = {}
    seen_mention: dict[tuple[str, str, UnresolvedCondition], int] = {}
    counter = 0

    def _next_id() -> str:
        nonlocal counter
        counter += 1
        return f"AMB_{counter}"

    def _add(
        *,
        source_stage: str,
        condition: UnresolvedCondition,
        ambiguity_type: AmbiguityType,
        mention: str,
        parent_question_id: str = "Q1",
        subquery_ids: tuple[str, ...] = (),
        entity_mention_id: str | None = None,
        reference_id: str | None = None,
        upstream_candidates: tuple[str, ...] = (),
        reason: str = "",
        is_blocking_candidate: bool = True,
    ) -> None:
        norm_m = _norm_mention(mention)
        exact_key = (norm_m, parent_question_id, ambiguity_type)
        mention_key = (norm_m, parent_question_id, condition)
        existing_idx = seen_exact.get(exact_key)
        if existing_idx is None and condition == UnresolvedCondition.USER_INTENT_AMBIGUITY:
            prev_idx = seen_mention.get(mention_key)
            if prev_idx is not None:
                prev_rec = records[prev_idx]
                # Allow distinct COURSE_OFFERING alongside COURSE_IDENTITY for the same course code
                if {prev_rec.ambiguity_type, ambiguity_type} != {
                    AmbiguityType.COURSE_IDENTITY,
                    AmbiguityType.COURSE_OFFERING,
                }:
                    existing_idx = prev_idx

        if existing_idx is not None:
            prev = records[existing_idx]
            merged_cands = tuple(dict.fromkeys((*prev.upstream_candidates, *(c for c in upstream_candidates if c))))
            merged_sq = tuple(dict.fromkeys((*prev.subquery_ids, *subquery_ids))) or prev.subquery_ids
            # Upgrade generic rewrite type (UNKNOWN / COURSE_IDENTITY) when Node 10 provides a specific entity type
            new_type = prev.ambiguity_type
            if (
                source_stage == "node10_entities"
                and prev.ambiguity_type in (AmbiguityType.UNKNOWN, AmbiguityType.COURSE_IDENTITY)
                and ambiguity_type != AmbiguityType.UNKNOWN
            ):
                new_type = ambiguity_type
            records[existing_idx] = prev.model_copy(
                update={
                    "ambiguity_type": new_type,
                    "entity_mention_id": prev.entity_mention_id or entity_mention_id,
                    "reference_id": prev.reference_id or reference_id,
                    "upstream_candidates": merged_cands,
                    "subquery_ids": merged_sq,
                }
            )
            seen_exact[(norm_m, parent_question_id, new_type)] = existing_idx
            return

        sq_ids = subquery_ids or _subquery_ids_for_parent(inp, parent_question_id)
        idx = len(records)
        records.append(
            InventoryAmbiguityRecord(
                ambiguity_id=_next_id(),
                source_stage=source_stage,
                condition=condition,
                ambiguity_type=ambiguity_type,
                mention=mention.strip(),
                normalized_mention=norm_m,
                parent_question_id=parent_question_id,
                subquery_ids=sq_ids,
                entity_mention_id=entity_mention_id,
                reference_id=reference_id,
                upstream_candidates=tuple(dict.fromkeys(c for c in upstream_candidates if c)),
                requested_attributes=_requested_attributes_for(inp, parent_question_id, sq_ids),
                reason=reason,
                is_blocking_candidate=is_blocking_candidate,
            )
        )
        seen_exact[exact_key] = idx
        seen_mention.setdefault(mention_key, idx)

    # 1. Invalid upstream structure / failure from Nodes 7-10
    if und.is_failed or not und.decomposition.structural_valid:
        reason = und.failure.code.value if und.failure else "decomposition_structural_invalid"
        _add(
            source_stage="upstream",
            condition=UnresolvedCondition.INVALID_UPSTREAM_STRUCTURE,
            ambiguity_type=AmbiguityType.UNKNOWN,
            mention=und.original_query[:80],
            parent_question_id="Q1",
            reason=reason,
            is_blocking_candidate=True,
        )

    # 2. Explicit AmbiguityRecords from Nodes 7-10 (unified + followup uncertainties)
    all_upstream_ambs: list[AmbiguityRecord] = list(und.ambiguities) + list(und.followup.uncertainties)
    for amb in all_upstream_ambs:
        pqid = amb.parent_question_id or "Q1"
        sq_ids = (amb.subquery_id,) if amb.subquery_id else _subquery_ids_for_parent(inp, pqid)
        atype = classify_ambiguity_type(amb.kind, amb.mention, reason=amb.reason)
        cond = classify_unresolved_condition(
            kind=amb.kind,
            reason=amb.reason,
            has_candidates=bool(amb.candidates),
        )
        _add(
            source_stage=amb.stage or "understanding",
            condition=cond,
            ambiguity_type=atype,
            mention=amb.mention,
            parent_question_id=pqid,
            subquery_ids=sq_ids,
            upstream_candidates=amb.candidates,
            reason=amb.reason,
        )

    # 3. Node 8 unresolved references
    for ref in und.rewrite.unresolved_references:
        if not isinstance(ref, ReferenceBinding):
            continue
        is_def = ref.status == ResolutionStatus.DEFERRED
        atype = classify_ambiguity_type(
            ref.reference_kind,
            ref.mention,
            entity_type=ref.expected_entity_type,
        )
        cond = classify_unresolved_condition(
            kind=ref.reference_kind,
            status=ref.status,
            has_candidates=bool(ref.candidate_ids),
            is_deferred=is_def,
        )
        _add(
            source_stage="node8_rewriting",
            condition=cond,
            ambiguity_type=atype,
            mention=ref.mention,
            parent_question_id=ref.parent_question_id or "Q1",
            reference_id=ref.reference_id,
            upstream_candidates=ref.candidate_ids,
            reason=f"unresolved_reference:{ref.status.value}",
            is_blocking_candidate=not is_def,
        )

    # 4. Node 10 entity mentions (ambiguous, unresolved, offering_ambiguous, unknown)
    unknown_ids = set(und.extraction.unknown_mention_ids)
    for mention in und.extraction.mentions:
        if not isinstance(mention, EntityMention):
            continue
        pqid = mention.parent_question_refs[0] if mention.parent_question_refs else "Q1"
        sq_ids = mention.subquery_refs or _subquery_ids_for_parent(inp, pqid)

        if mention.offering_ambiguous:
            _add(
                source_stage="node10_entities",
                condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
                ambiguity_type=AmbiguityType.COURSE_OFFERING,
                mention=mention.surface_form,
                parent_question_id=pqid,
                subquery_ids=sq_ids,
                entity_mention_id=mention.id,
                upstream_candidates=mention.candidate_ids,
                reason="multiple_course_offerings",
            )

        if mention.resolution_status == ResolutionStatus.AMBIGUOUS:
            atype = classify_ambiguity_type(
                mention.entity_type.lower(),
                mention.surface_form,
                entity_type=mention.entity_type,
            )
            _add(
                source_stage="node10_entities",
                condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
                ambiguity_type=atype,
                mention=mention.surface_form,
                parent_question_id=pqid,
                subquery_ids=sq_ids,
                entity_mention_id=mention.id,
                upstream_candidates=mention.candidate_ids,
                reason="multiple_entity_candidates",
            )
        elif mention.resolution_status == ResolutionStatus.DEFERRED:
            atype = classify_ambiguity_type(
                mention.entity_type.lower(),
                mention.surface_form,
                entity_type=mention.entity_type,
            )
            _add(
                source_stage="node10_entities",
                condition=UnresolvedCondition.DEFERRED_RETRIEVAL_DEPENDENCY,
                ambiguity_type=atype,
                mention=mention.surface_form,
                parent_question_id=pqid,
                subquery_ids=sq_ids,
                entity_mention_id=mention.id,
                reason="deferred_multi_hop_entity",
                is_blocking_candidate=False,
            )
        elif mention.id in unknown_ids or (
            mention.resolution_status == ResolutionStatus.UNRESOLVED and not mention.candidate_ids
        ):
            atype = classify_ambiguity_type(
                mention.entity_type.lower(),
                mention.surface_form,
                entity_type=mention.entity_type,
            )
            _add(
                source_stage="node10_entities",
                condition=UnresolvedCondition.UNKNOWN_ENTITY,
                ambiguity_type=atype,
                mention=mention.surface_form,
                parent_question_id=pqid,
                subquery_ids=sq_ids,
                entity_mention_id=mention.id,
                reason="unknown_entity_not_in_index",
                is_blocking_candidate=False,
            )

    # 5. Direct faculty initials scan (reusing folder_planner's initials pattern so Node 11 catches e.g. "Prof. AR" even if Node 10 didn't emit a mention)
    if inp.faculty_initials_choices:
        for match in _FACULTY_INITIALS_PATTERN.finditer(inp.original_query or ""):
            code = (match.group("after") or match.group("before") or "").upper()
            if not code:
                continue
            numbered = re.compile(rf"^{re.escape(code)}\d*$")
            cands: list[str] = []
            for k, vals in inp.faculty_initials_choices.items():
                if numbered.match(k.upper()):
                    for v in vals:
                        if v not in cands:
                            cands.append(v)
            if len(cands) > 1:
                _add(
                    source_stage="node11_initials_scan",
                    condition=UnresolvedCondition.USER_INTENT_AMBIGUITY,
                    ambiguity_type=AmbiguityType.FACULTY_IDENTITY,
                    mention=match.group(0),
                    parent_question_id="Q1",
                    upstream_candidates=tuple(cands),
                    reason=f"ambiguous_faculty_initials:{code}",
                )

    # 6. Multi-hop deferred retrieval bindings from Node 9 (if a requirement depends on an upstream producer output)
    for req in und.decomposition.requirements:
        if req.depends_on and req.bindings:
            for binding in req.bindings:
                _add(
                    source_stage="node9_decomposition",
                    condition=UnresolvedCondition.DEFERRED_RETRIEVAL_DEPENDENCY,
                    ambiguity_type=AmbiguityType.REFERENTIAL,
                    mention=binding.reference_expr,
                    parent_question_id=req.parent_question_id,
                    subquery_ids=(req.id,),
                    reason=f"depends_on:{binding.producer_requirement_id}",
                    is_blocking_candidate=False,
                )

    return tuple(records)
