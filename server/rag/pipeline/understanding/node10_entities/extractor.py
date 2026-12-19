"""Node 10: Domain-aware Academic Entity, Attribute, Temporal, and Relationship Extractor."""
from __future__ import annotations

import re

from ..semantic_schemas import (
    DecompositionResult,
    EntityCandidate,
    EntityExtractionResult,
    EntityMention,
    ProvenanceRecord,
    RequestedAttribute,
    ResolutionStatus,
    RewriteResult,
    SemanticRelationship,
    SharedSemanticProposal,
    TemporalKind,
    TemporalScope,
    UnderstandingInput,
)
from ..signals import (
    ACADEMIC_YEAR_RE,
    ADMISSION_BATCH_RE,
    AMBIGUOUS_ABBREV_RE,
    COURSE_CODE_RE,
    NEGATION_RE,
    PROFESSOR_MENTION_RE,
    RELATIVE_DATE_RE,
    SEMESTER_RE,
    ExtractedSignals,
)
from .candidate_lookup import AuthorizedEntityIndex, _is_authorized
from .ontology import (
    ATTRIBUTE_EXTRACTION_PATTERNS,
    PROGRAMME_ALIASES,
    RESEARCH_AREA_PATTERNS,
)

_PROGRAMME_MENTION_RE = re.compile(
    r"\b(B\.?\s?Tech(?:\.?\s*\([^)]+\)|\s+(?:ICT(?:-CS)?|MnC|EVD|CS\s*(?:and|&)\s*AI|ECE-AI))?"
    r"|M\.?\s?Tech(?:\.?\s*\([^)]+\)|\s+(?:ICT|EC|CS&ML))?"
    r"|M\.?\s?Sc(?:\.?\s*\([^)]+\)|\s+(?:IT|Data\s+Science|DS|AA))?"
    r"|M\.?\s?Des(?:\.?\s*\([^)]+\)|\s+(?:CD|IUXD))?"
    r"|Ph\.?\s?D\.?"
    r"|(?-i:\bMnC\b)|\bICT-CS\b|\bEVD\b)\b",
    re.IGNORECASE,
)

_POLICY_VERSION_RE = re.compile(
    r"\b((?:20\d{2}(?:-\d{2,4})?\s+)?(?:grading|attendance|academic|hostel|anti[- ]ragging|consultancy|patent)\s+policy(?:\s+v\d+(?:\.\d+)?)?)\b",
    re.IGNORECASE,
)

_EVENT_MENTION_RE = re.compile(
    r"\b((?:Synapse|Concours|i\.Fest|FIRE|ACM\s+India\s+(?:Summer|Winter)\s+School)(?:\s+20\d{2})?)\b",
    re.IGNORECASE,
)

_TEACHES_REL_RE = re.compile(r"\b(?:teach(?:es|ing)?|instructor(?:s)?\s+(?:of|for))\b", re.IGNORECASE)
_RESEARCHES_REL_RE = re.compile(r"\b(?:work(?:s|ing)?\s+on|research(?:es|ing)?\s+(?:in|on)|research\s+interests?)\b", re.IGNORECASE)
_APPLIES_TO_REL_RE = re.compile(r"\b(?:applies?\s+to|for\s+.*?\s+admitted\s+in|admitted\s+in)\b", re.IGNORECASE)


def _norm_programme(surface: str) -> str:
    cleaned = re.sub(r"\s+", " ", surface.strip()).lower().replace(".", "")
    cleaned = re.sub(r"[()]", "", cleaned).strip()
    for alias, (pid, _canon) in PROGRAMME_ALIASES.items():
        if alias.replace(".", "") == cleaned:
            return pid
    return surface.strip()


class EntityExtractor:
    """Node 10 logical stage: hybrid deterministic + proposal-reconciled entity extraction."""

    def __init__(self, index: AuthorizedEntityIndex | None = None):
        self._index = index

    @property
    def index(self) -> AuthorizedEntityIndex:
        if self._index is None:
            self._index = AuthorizedEntityIndex.from_vector_store()
        return self._index

    def process(
        self,
        request: UnderstandingInput,
        signals: ExtractedSignals,
        rewrite: RewriteResult,
        decomposition: DecompositionResult,
        proposal: SharedSemanticProposal | None = None,
    ) -> tuple[EntityExtractionResult, float]:
        """Extract mentions, authorized candidates, attributes, temporals, relationships, and subquery maps."""
        total_lookup_ms = 0.0
        diagnostics: list[str] = []
        if self.index.load_error:
            diagnostics.append(f"entity_index_unavailable:{self.index.load_error}")

        mentions: list[EntityMention] = []
        all_candidates: dict[str, EntityCandidate] = {}
        attributes: list[RequestedAttribute] = []
        temporals: list[TemporalScope] = []
        relationships: list[SemanticRelationship] = []
        provenance: list[ProvenanceRecord] = []

        subquery_entity_map: dict[str, list[str]] = {}
        subquery_attr_map: dict[str, list[str]] = {}
        mention_by_key: dict[tuple[str, str], EntityMention] = {}

        m_counter = 0
        a_counter = 0
        t_counter = 0
        r_counter = 0

        reqs = decomposition.requirements
        if not reqs:
            from ..semantic_schemas import InformationRequirement
            reqs = (
                InformationRequirement(
                    id="q1",
                    parent_question_id="Q1",
                    query=rewrite.standalone_query or request.original_query,
                ),
            )

        def _add_or_update_mention(
            *,
            surface: str,
            normalized: str,
            entity_type: str,
            span_start: int | None,
            span_end: int | None,
            coord_sys: str,
            parent_qid: str,
            subq_id: str,
            lookup_types: tuple[str, ...] | None,
            force_ambiguous_if_multi: bool = True,
            source: str = "deterministic",
        ) -> EntityMention:
            nonlocal m_counter, total_lookup_ms
            key = (entity_type, normalized.casefold())
            if key in mention_by_key:
                existing = mention_by_key[key]
                subquery_entity_map.setdefault(subq_id, [])
                if existing.id not in subquery_entity_map[subq_id]:
                    subquery_entity_map[subq_id].append(existing.id)
                # Update refs immutably
                new_p = existing.parent_question_refs if parent_qid in existing.parent_question_refs else (*existing.parent_question_refs, parent_qid)
                new_s = existing.subquery_refs if subq_id in existing.subquery_refs else (*existing.subquery_refs, subq_id)
                updated = existing.model_copy(update={"parent_question_refs": new_p, "subquery_refs": new_s})
                mention_by_key[key] = updated
                for idx, item in enumerate(mentions):
                    if item.id == existing.id:
                        mentions[idx] = updated
                        break
                return updated

            m_counter += 1
            mid = f"ent_{m_counter}"
            cands, ms = self.index.lookup(
                normalized,
                authorization_scope=request.authorization_scope,
                entity_types=lookup_types,
            )
            total_lookup_ms += ms
            for c in cands:
                all_candidates[c.candidate_id] = c

            # Determine resolution status without ever fabricating canonical IDs
            exact_cands = [c for c in cands if c.matching_method in {"exact_id", "exact_name"}]
            course_cands = [c for c in cands if c.entity_type == "COURSE"]
            offering_cands = [c for c in cands if c.entity_type == "COURSE_OFFERING"]

            canonical_id: str | None = None
            res_status = ResolutionStatus.UNRESOLVED
            offering_ambiguous = False

            if entity_type == "COURSE":
                if len(course_cands) == 1 and course_cands[0].matching_method in {"exact_id", "exact_name"}:
                    canonical_id = course_cands[0].candidate_id
                    res_status = ResolutionStatus.RESOLVED
                    # Course identity is resolved, but offering may still be ambiguous!
                    if len(offering_cands) > 1 or course_cands[0].metadata.get("has_multiple_offerings"):
                        offering_ambiguous = True
                elif len(cands) > 1 and force_ambiguous_if_multi:
                    res_status = ResolutionStatus.AMBIGUOUS
                elif len(cands) == 1 and cands[0].matching_method in {"exact_id", "exact_name", "alias"}:
                    # Single alias/exact match for unambiguous entity; fuzzy stays AMBIGUOUS/UNRESOLVED
                    if cands[0].matching_method == "alias" and surface.upper() in {"ML", "AI", "DL", "NLP", "CV", "OS", "CN", "DBMS", "DSA", "VLSI"}:
                        res_status = ResolutionStatus.AMBIGUOUS
                    else:
                        canonical_id = cands[0].candidate_id
                        res_status = ResolutionStatus.RESOLVED
                elif cands:
                    # Fuzzy-only candidates NEVER auto-establish identity
                    res_status = ResolutionStatus.AMBIGUOUS
            else:
                if len(exact_cands) == 1:
                    canonical_id = exact_cands[0].candidate_id
                    res_status = ResolutionStatus.RESOLVED
                elif len(exact_cands) > 1:
                    res_status = ResolutionStatus.AMBIGUOUS
                elif len(cands) == 1 and cands[0].matching_method == "alias":
                    canonical_id = cands[0].candidate_id
                    res_status = ResolutionStatus.RESOLVED
                elif len(cands) >= 1:
                    # Multiple alias or fuzzy candidates -> AMBIGUOUS (never auto-pick)
                    res_status = ResolutionStatus.AMBIGUOUS
                else:
                    res_status = ResolutionStatus.UNRESOLVED

            mention = EntityMention(
                id=mid,
                surface_form=surface,
                normalized_form=normalized,
                entity_type=entity_type,
                source=source,
                span_start=span_start,
                span_end=span_end,
                coordinate_system=coord_sys,  # type: ignore[arg-type]
                candidate_ids=tuple(c.candidate_id for c in cands),
                canonical_id=canonical_id,
                resolution_status=res_status,
                parent_question_refs=(parent_qid,),
                subquery_refs=(subq_id,),
                offering_ambiguous=offering_ambiguous,
            )
            mention_by_key[key] = mention
            mentions.append(mention)
            subquery_entity_map.setdefault(subq_id, []).append(mid)
            provenance.append(
                ProvenanceRecord(
                    stage="node10_entities",
                    source_kind=source,
                    source_id=mid,
                    evidence_span=surface,
                    coordinate_system="original" if coord_sys == "original" else "normalized",
                    detail=f"type={entity_type};status={res_status.value};cands={len(cands)}",
                )
            )
            return mention

        # Process each InformationRequirement to preserve strict entity-to-subquery & attribute-to-subquery mapping
        for req in reqs:
            qtext = req.query
            pid = req.parent_question_id
            sid = req.id
            subquery_entity_map.setdefault(sid, [])
            subquery_attr_map.setdefault(sid, [])
            local_mentions: list[EntityMention] = []

            # 1. Exact course codes
            for m in COURSE_CODE_RE.finditer(qtext):
                if re.fullmatch(r"(?:19|20)\d{2}", m.group(2)):
                    continue
                code = f"{m.group(1).upper()}{m.group(2)}"
                ent = _add_or_update_mention(
                    surface=m.group(0),
                    normalized=code,
                    entity_type="COURSE",
                    span_start=m.start(),
                    span_end=m.end(),
                    coord_sys="normalized",
                    parent_qid=pid,
                    subq_id=sid,
                    lookup_types=("COURSE", "COURSE_OFFERING"),
                )
                local_mentions.append(ent)

            # 2. Professor / faculty mentions (titled mentions + authorized bare-name match)
            captured_faculty_names: set[str] = set()
            for m in PROFESSOR_MENTION_RE.finditer(qtext):
                prof_name = m.group(1).strip()
                captured_faculty_names.add(prof_name.casefold())
                ent = _add_or_update_mention(
                    surface=m.group(0).strip(),
                    normalized=prof_name,
                    entity_type="FACULTY",
                    span_start=m.start(),
                    span_end=m.end(),
                    coord_sys="normalized",
                    parent_qid=pid,
                    subq_id=sid,
                    lookup_types=("FACULTY", "PERSON", "ALUMNI"),
                )
                local_mentions.append(ent)

            # Authorized bare faculty name scan (ONLY checks records authorized for current user)
            qtext_low = qtext.casefold()
            for rec in self.index._records:
                if rec.entity_type != "FACULTY":
                    continue
                if not _is_authorized(rec.authorization_scope, request.authorization_scope):
                    continue
                cname = rec.canonical_name.strip()
                if len(cname.split()) < 2 or cname.casefold() in captured_faculty_names:
                    continue
                if cname.casefold() in qtext_low:
                    idx_pos = qtext_low.find(cname.casefold())
                    captured_faculty_names.add(cname.casefold())
                    ent = _add_or_update_mention(
                        surface=qtext[idx_pos:idx_pos + len(cname)],
                        normalized=cname,
                        entity_type="FACULTY",
                        span_start=idx_pos,
                        span_end=idx_pos + len(cname),
                        coord_sys="normalized",
                        parent_qid=pid,
                        subq_id=sid,
                        lookup_types=("FACULTY",),
                    )
                    local_mentions.append(ent)

            # 3. Programmes (pass surface form so AuthorizedEntityIndex matches canonical name/alias)
            for m in _PROGRAMME_MENTION_RE.finditer(qtext):
                surf = m.group(0).strip()
                ent = _add_or_update_mention(
                    surface=surf,
                    normalized=surf,
                    entity_type="PROGRAMME",
                    span_start=m.start(),
                    span_end=m.end(),
                    coord_sys="normalized",
                    parent_qid=pid,
                    subq_id=sid,
                    lookup_types=("PROGRAMME",),
                )
                local_mentions.append(ent)

            # 4. Ambiguous course abbreviations (e.g., ML, AI, NLP, OS)
            for m in AMBIGUOUS_ABBREV_RE.finditer(qtext):
                abbr = m.group(1)
                # Don't duplicate if already captured as part of a course code or programme
                if any(abbr.casefold() in lm.surface_form.casefold() for lm in local_mentions):
                    continue
                ent = _add_or_update_mention(
                    surface=abbr,
                    normalized=abbr,
                    entity_type="COURSE",
                    span_start=m.start(),
                    span_end=m.end(),
                    coord_sys="normalized",
                    parent_qid=pid,
                    subq_id=sid,
                    lookup_types=("COURSE",),
                    force_ambiguous_if_multi=True,
                )
                # Ensure bare ambiguous course abbreviation is NEVER silently resolved when multiple/uncertain
                if ent.resolution_status == ResolutionStatus.RESOLVED and not ent.canonical_id:
                    ent = ent.model_copy(update={"resolution_status": ResolutionStatus.AMBIGUOUS})
                local_mentions.append(ent)

            # 5. Research areas
            for area_name, pat in RESEARCH_AREA_PATTERNS:
                m = pat.search(qtext)
                if m:
                    ent = _add_or_update_mention(
                        surface=m.group(0).strip(),
                        normalized=area_name,
                        entity_type="RESEARCH_AREA",
                        span_start=m.start(),
                        span_end=m.end(),
                        coord_sys="normalized",
                        parent_qid=pid,
                        subq_id=sid,
                        lookup_types=("RESEARCH_AREA",),
                    )
                    local_mentions.append(ent)

            # 6. Events & Policies
            for m in _EVENT_MENTION_RE.finditer(qtext):
                ent = _add_or_update_mention(
                    surface=m.group(0).strip(),
                    normalized=m.group(0).strip(),
                    entity_type="EVENT",
                    span_start=m.start(),
                    span_end=m.end(),
                    coord_sys="normalized",
                    parent_qid=pid,
                    subq_id=sid,
                    lookup_types=("EVENT",),
                )
                local_mentions.append(ent)

            for m in _POLICY_VERSION_RE.finditer(qtext):
                # Only treat as POLICY entity if a version or specific institutional policy is named
                if re.search(r"(?:20\d{2}|v\d+|anti[- ]ragging|consultancy|patent)", m.group(0), re.IGNORECASE):
                    ent = _add_or_update_mention(
                        surface=m.group(0).strip(),
                        normalized=m.group(0).strip(),
                        entity_type="POLICY_VERSION" if re.search(r"(?:20\d{2}|v\d+)", m.group(0), re.IGNORECASE) else "POLICY",
                        span_start=m.start(),
                        span_end=m.end(),
                        coord_sys="normalized",
                        parent_qid=pid,
                        subq_id=sid,
                        lookup_types=("POLICY", "POLICY_VERSION"),
                    )
                    local_mentions.append(ent)

            # 7. Temporal scopes (STRICT distinction: ADMISSION_BATCH vs ACADEMIC_YEAR vs SEMESTER vs RELATIVE_DATE)
            for m in ADMISSION_BATCH_RE.finditer(qtext):
                batch_yr = m.group(1) or m.group(2)
                if batch_yr:
                    t_counter += 1
                    temporals.append(
                        TemporalScope(
                            temporal_id=f"temp_{t_counter}",
                            kind=TemporalKind.ADMISSION_BATCH,
                            raw_text=m.group(0).strip(),
                            normalized_value=batch_yr,
                            reference_date=request.reference_date,
                            subquery_refs=(sid,),
                            entity_refs=tuple(e.id for e in local_mentions),
                        )
                    )
            for m in ACADEMIC_YEAR_RE.finditer(qtext):
                ay_val = f"{m.group(1)}-{m.group(2)[-2:]}"
                t_counter += 1
                temporals.append(
                    TemporalScope(
                        temporal_id=f"temp_{t_counter}",
                        kind=TemporalKind.ACADEMIC_YEAR,
                        raw_text=m.group(0).strip(),
                        normalized_value=ay_val,
                        reference_date=request.reference_date,
                        subquery_refs=(sid,),
                        entity_refs=tuple(e.id for e in local_mentions),
                    )
                )
            for m in SEMESTER_RE.finditer(qtext):
                t_counter += 1
                temporals.append(
                    TemporalScope(
                        temporal_id=f"temp_{t_counter}",
                        kind=TemporalKind.SEMESTER,
                        raw_text=m.group(0).strip(),
                        normalized_value=m.group(0).strip(),
                        reference_date=request.reference_date,
                        subquery_refs=(sid,),
                        entity_refs=tuple(e.id for e in local_mentions),
                    )
                )
            for m in RELATIVE_DATE_RE.finditer(qtext):
                t_counter += 1
                temporals.append(
                    TemporalScope(
                        temporal_id=f"temp_{t_counter}",
                        kind=TemporalKind.RELATIVE_DATE,
                        raw_text=m.group(0).strip(),
                        normalized_value=m.group(0).strip().lower(),
                        reference_date=request.reference_date,
                        subquery_refs=(sid,),
                        entity_refs=tuple(e.id for e in local_mentions),
                    )
                )

            # 8. Requested attributes (strictly scoped to THIS subquery!)
            seen_local_attrs: set[str] = set()
            for attr_name in req.requested_attributes:
                if attr_name and attr_name not in seen_local_attrs:
                    seen_local_attrs.add(attr_name)
                    a_counter += 1
                    attributes.append(
                        RequestedAttribute(
                            attribute_id=f"attr_{a_counter}",
                            name=attr_name,
                            surface_form=attr_name.replace("_", " "),
                            target_entity_ids=tuple(e.id for e in local_mentions),
                            subquery_refs=(sid,),
                            parent_question_refs=(pid,),
                        )
                    )
                    subquery_attr_map[sid].append(attr_name)

            for attr_name, pat in ATTRIBUTE_EXTRACTION_PATTERNS:
                m = pat.search(qtext)
                if m and attr_name not in seen_local_attrs:
                    seen_local_attrs.add(attr_name)
                    a_counter += 1
                    attributes.append(
                        RequestedAttribute(
                            attribute_id=f"attr_{a_counter}",
                            name=attr_name,
                            surface_form=m.group(0).strip(),
                            target_entity_ids=tuple(e.id for e in local_mentions),
                            subquery_refs=(sid,),
                            parent_question_refs=(pid,),
                        )
                    )
                    subquery_attr_map[sid].append(attr_name)

            # 9. Typed semantic relationships (with positive/negative polarity)
            polarity = "negative" if NEGATION_RE.search(qtext) else "positive"
            courses_local = [e for e in local_mentions if e.entity_type == "COURSE"]
            profs_local = [e for e in local_mentions if e.entity_type == "FACULTY"]
            areas_local = [e for e in local_mentions if e.entity_type == "RESEARCH_AREA"]
            progs_local = [e for e in local_mentions if e.entity_type == "PROGRAMME"]

            if _TEACHES_REL_RE.search(qtext) and courses_local:
                subj = profs_local[0].id if profs_local else "referenced_person_group"
                r_counter += 1
                relationships.append(
                    SemanticRelationship(
                        relationship_id=f"rel_{r_counter}",
                        subject_ref=subj,
                        predicate="TEACHES",
                        object_ref=courses_local[0].id,
                        polarity=polarity,  # type: ignore[arg-type]
                        subquery_refs=(sid,),
                    )
                )
            if _RESEARCHES_REL_RE.search(qtext) and areas_local:
                subj = profs_local[0].id if profs_local else "referenced_person_group"
                r_counter += 1
                relationships.append(
                    SemanticRelationship(
                        relationship_id=f"rel_{r_counter}",
                        subject_ref=subj,
                        predicate="RESEARCHES",
                        object_ref=areas_local[0].id,
                        polarity=polarity,  # type: ignore[arg-type]
                        subquery_refs=(sid,),
                    )
                )
            if _APPLIES_TO_REL_RE.search(qtext) and progs_local and any(t.kind == TemporalKind.ADMISSION_BATCH for t in temporals if sid in t.subquery_refs):
                batch_t = next(t for t in temporals if t.kind == TemporalKind.ADMISSION_BATCH and sid in t.subquery_refs)
                r_counter += 1
                relationships.append(
                    SemanticRelationship(
                        relationship_id=f"rel_{r_counter}",
                        subject_ref=progs_local[0].id,
                        predicate="APPLIES_TO",
                        object_ref=batch_t.temporal_id,
                        polarity="positive",
                        subquery_refs=(sid,),
                    )
                )

        # Reconcile any additional proposal entity mentions (always re-running authorized lookup!)
        if proposal is not None and proposal.failure is None:
            for pm in proposal.entity_mentions:
                if (pm.entity_type, pm.normalized_form.casefold()) not in mention_by_key:
                    _add_or_update_mention(
                        surface=pm.surface_form,
                        normalized=pm.normalized_form,
                        entity_type=pm.entity_type,
                        span_start=pm.span_start,
                        span_end=pm.span_end,
                        coord_sys="semantic",
                        parent_qid=pm.parent_question_refs[0] if pm.parent_question_refs else "Q1",
                        subq_id=pm.subquery_refs[0] if pm.subquery_refs else reqs[0].id,
                        lookup_types=(pm.entity_type,) if pm.entity_type != "UNKNOWN" else None,
                        source="semantic_proposal",
                    )
            existing_rels = {(r.subject_ref, r.predicate, r.object_ref, r.polarity) for r in relationships}
            for pr in proposal.relationships:
                rkey = (pr.subject_ref, pr.predicate, pr.object_ref, pr.polarity)
                if rkey not in existing_rels:
                    relationships.append(pr)
                    existing_rels.add(rkey)

        unknown_ids = tuple(m.id for m in mentions if not m.candidate_ids and m.resolution_status == ResolutionStatus.UNRESOLVED)
        unresolved_ids = tuple(
            m.id for m in mentions
            if m.resolution_status in {ResolutionStatus.UNRESOLVED, ResolutionStatus.AMBIGUOUS} or m.offering_ambiguous
        )

        result = EntityExtractionResult(
            mentions=tuple(mentions),
            candidates=tuple(all_candidates.values()),
            requested_attributes=tuple(attributes),
            constraints=decomposition.constraints,
            relationships=tuple(relationships),
            temporal_scopes=tuple(temporals),
            subquery_entity_map={k: tuple(v) for k, v in subquery_entity_map.items()},
            subquery_attribute_map={k: tuple(v) for k, v in subquery_attr_map.items()},
            unknown_mention_ids=unknown_ids,
            unresolved_mention_ids=unresolved_ids,
            provenance=tuple(provenance),
            diagnostics=tuple(diagnostics),
        )
        return result, total_lookup_ms
