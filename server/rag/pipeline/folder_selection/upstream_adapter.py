"""Stage 12.1: Requirement Adapter consuming Node 11 AmbiguityResolutionResult & Nodes 7-10 output."""
from __future__ import annotations

import re
from typing import Any

from pipeline.ambiguity.schemas import (
    AmbiguityResolutionResult,
    AssumptionRecord,
    RequirementResolution,
    RequirementStatus,
    ResolutionDecision,
)
from pipeline.retrieval.rbac import get_allowed_roles
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    InformationRequirement,
    ProtectedSpan,
    ResolutionStatus,
    SemanticUnderstandingResult,
    TemporalKind,
)

from .attribute_mapping import SOURCE_RESTRICTION_ALIASES
from .schemas import (
    ExplicitSourceRestriction,
    FolderSelectionInput,
    NormalizedRequirementInput,
    RestrictionEnforceability,
)


_COURSE_CODE_RE = re.compile(r"\b([A-Za-z]{2,4}\d{3})\b")
_ACADEMIC_YEAR_RE = re.compile(r"\b(20\d{2}\s*[-–/]\s*(?:20)?\d{2})\b")
_BATCH_RE = re.compile(r"\b(?:batch\s+(?:of\s+)?|admitted\s+in\s+|intake\s+)(20\d{2})\b", re.IGNORECASE)
_SEMESTER_RE = re.compile(r"\b(autumn|winter|summer|spring|sem(?:ester)?\s*[1-8])\b", re.IGNORECASE)
_COMPLETE_LIST_RE = re.compile(
    r"\b(?:all|every|complete\s+list|full\s+list|list\s+all|list\s+every|enumerate|how\s+many|total\s+number\s+of)\b",
    re.IGNORECASE,
)

# Explicit source restriction patterns
_ONLY_FROM_RE = re.compile(
    r"\b(?:only\s+(?:from|in|within|using)|exclusively\s+(?:from|in)|restrict(?:ed)?\s+to|search\s+only\s+(?:in|within))\s+"
    r"(?:the\s+)?([a-zA-Z0-9_/\- ]{2,55}?)(?=(?:\s+(?:folder|documents?|docs?|section|pages?))?(?:[.,;?!]|$|\s+(?:and|but|for|about|regarding)\b))",
    re.IGNORECASE,
)
_EXCLUDE_SOURCE_RE = re.compile(
    r"\b(?:exclude|excluding|ignore|not\s+from|do\s+not\s+(?:use|search|include)\s+(?:from\s+)?)\s+"
    r"(?:the\s+)?([a-zA-Z0-9_/\- ]{2,55}?)(?=(?:\s+(?:folder|documents?|docs?|section|pages?))?(?:[.,;?!]|$|\s+(?:and|but|for|about)\b))",
    re.IGNORECASE,
)

_NON_RAG_DELEGATED_DOMAINS = frozenset({
    "calendar",
    "personal_timetable",
    "personal_tools",
    "personal_data",
    "campus_pulse",
    "pulse_contribute",
    "pulse_query",
    "timetable",
})

_NON_DISPATCH_STATUSES = frozenset({
    RequirementStatus.BLOCKED_BY_AMBIGUITY,
    RequirementStatus.DELEGATED,
    RequirementStatus.UPSTREAM_BLOCKED,
})


def _resolve_restriction_hints(raw_phrase: str) -> tuple[str, ...]:
    """Map a user-stated source phrase to canonical folder path hints."""
    cleaned = re.sub(r"\b(?:the|folder|folders|documents?|docs?|section|pages?)\b", "", raw_phrase, flags=re.I)
    cleaned = " ".join(cleaned.strip(" '\"`.,;:").split()).lower()
    if not cleaned:
        return ()
    # Direct path-like hint (e.g., "academics/course policies/autumn")
    if "/" in cleaned:
        return (cleaned,)
    if cleaned in SOURCE_RESTRICTION_ALIASES:
        return SOURCE_RESTRICTION_ALIASES[cleaned]
    # Try longest alias match inside cleaned phrase
    for alias in sorted(SOURCE_RESTRICTION_ALIASES.keys(), key=len, reverse=True):
        if re.search(rf"\b{re.escape(alias)}\b", cleaned):
            return SOURCE_RESTRICTION_ALIASES[alias]
    return ()


def extract_explicit_source_restrictions(query: str) -> tuple[ExplicitSourceRestriction, ...]:
    """Deterministically detect explicit user source/folder include_only or exclude restrictions."""
    if not query:
        return ()
    restrictions: list[ExplicitSourceRestriction] = []
    idx = 0
    for m in _ONLY_FROM_RE.finditer(query):
        phrase = m.group(1).strip()
        hints = _resolve_restriction_hints(phrase)
        if hints or "/" in phrase:
            idx += 1
            restrictions.append(
                ExplicitSourceRestriction(
                    restriction_id=f"restr_{idx}",
                    mode="include_only",
                    raw_phrase=phrase,
                    target_folder_hints=hints,
                    enforceability=(
                        RestrictionEnforceability.ENFORCEABLE
                        if hints
                        else RestrictionEnforceability.NON_ENFORCEABLE
                    ),
                    reason="explicit_user_include_only" if hints else "unmapped_source_phrase",
                )
            )
    for m in _EXCLUDE_SOURCE_RE.finditer(query):
        phrase = m.group(1).strip()
        hints = _resolve_restriction_hints(phrase)
        if hints:
            idx += 1
            restrictions.append(
                ExplicitSourceRestriction(
                    restriction_id=f"restr_{idx}",
                    mode="exclude",
                    raw_phrase=phrase,
                    target_folder_hints=hints,
                    enforceability=RestrictionEnforceability.ENFORCEABLE,
                    reason="explicit_user_exclude",
                )
            )
    return tuple(restrictions)


def _infer_enumeration_target_type(query: str) -> str | None:
    q = (query or "").lower()
    if re.search(r"\b(?:faculty|professors?|instructors?|teachers?)\b", q):
        return "FACULTY"
    if re.search(r"\b(?:courses?|electives?|subjects?)\b", q):
        return "COURSE"
    if re.search(r"\b(?:program(?:me)?s?|degrees?)\b", q):
        return "PROGRAMME"
    if re.search(r"\b(?:events?|workshops?|conferences?|seminars?)\b", q):
        return "EVENT"
    if re.search(r"\b(?:alumni|graduates?)\b", q):
        return "ALUMNI"
    return None


def build_folder_selection_input(
    *,
    request_id: str,
    original_query: str,
    ambiguity_result: AmbiguityResolutionResult | None = None,
    understanding_result: SemanticUnderstandingResult | None = None,
    authorization_scope: AuthorizationScope | None = None,
    request_context: Any = None,
    identity: Any = None,
    academic_scope: AcademicScopeSnapshot | Any = None,
    domain_route_hint: str = "public_rag",
    turn_id: str = "",
    language_hint: str = "en",
    detected_scripts: frozenset[str] = frozenset({"latin"}),
    reference_date: str | None = None,
) -> FolderSelectionInput:
    """Build an immutable FolderSelectionInput from runtime state and Node 11 / Nodes 7-10 outputs."""
    if authorization_scope is None:
        effective_role = "public"
        user_id = None
        authenticated = False
        if request_context is not None:
            effective_role = str(getattr(request_context, "effective_role", None) or "public").strip().lower()
            ident = getattr(request_context, "identity", None) or identity
            if ident is not None:
                user_id = str(getattr(ident, "erp_id", None) or "") or None
                authenticated = str(getattr(ident, "role", "guest") or "guest").lower() not in ("", "guest", "public")
        elif identity is not None:
            role_val = str(getattr(identity, "role", None) or "public").strip().lower()
            effective_role = "public" if role_val in ("", "guest") else role_val
            user_id = str(getattr(identity, "erp_id", None) or "") or None
            authenticated = effective_role not in ("public", "guest")
        allowed_roles = tuple(sorted(set(get_allowed_roles(effective_role))))
        authorization_scope = AuthorizationScope(
            effective_role=effective_role,
            allowed_roles=allowed_roles,
            user_id=user_id,
            authenticated=authenticated,
        )

    acad_snap: AcademicScopeSnapshot | None = None
    if isinstance(academic_scope, AcademicScopeSnapshot):
        acad_snap = academic_scope
    elif academic_scope is not None:
        acad_snap = AcademicScopeSnapshot(
            programme_id=getattr(academic_scope, "programme_id", None),
            degree_level=getattr(academic_scope, "degree_level", None),
            branch_id=getattr(academic_scope, "branch_id", None),
            admission_year=getattr(academic_scope, "admission_year", None),
            current_semester=getattr(academic_scope, "current_semester", None),
            server_verified=True,
        )

    restrictions = extract_explicit_source_restrictions(original_query)

    return FolderSelectionInput(
        request_id=request_id,
        turn_id=turn_id,
        original_query=original_query,
        ambiguity_result=ambiguity_result,
        understanding_result=understanding_result,
        authorization_scope=authorization_scope,
        academic_scope=acad_snap,
        domain_route_hint=domain_route_hint,
        language_hint=language_hint,
        detected_scripts=detected_scripts,
        explicit_source_restrictions=restrictions,
        reference_date=reference_date,
    )


_ENTITY_PREFIX_RE = re.compile(
    r"^(?:prog|programme|program|course|dept|department|fac|faculty|prof|club|hostel|entity|org|loc):",
    re.IGNORECASE,
)
_GENUINE_UNRESOLVED_REF_RE = re.compile(
    r"\b(?:he|she|his|her|him|"
    r"that\s+(?:course|prof(?:essor)?|one|subject|policy)|"
    r"this\s+(?:course|prof(?:essor)?|one|subject|policy)|"
    r"prof\.?\s+[A-Z](?:\.|$|\s))\b",
    re.IGNORECASE,
)
_PLURAL_PRONOUN_RE = re.compile(r"\b(?:they|them|their)\b", re.IGNORECASE)
_PLURAL_ANTECEDENT_RE = re.compile(
    r"\b(?:professors|faculty|instructors|teachers|courses|electives|programs|programmes|"
    r"students|hostels|clubs|committees|departments|scholarships|events|workshops|labs|centers|centres)\b",
    re.IGNORECASE,
)


def _canonical_entity_key(candidate_id: str) -> str:
    """Normalize namespace-prefixed candidate IDs to detect duplicate aliases of the same entity."""
    cleaned = _ENTITY_PREFIX_RE.sub("", (candidate_id or "").strip().lower())
    return re.sub(r"[\s_\-./]+", "", cleaned)


def is_false_alias_or_generic_block(
    rr: RequirementResolution | None,
    amb: AmbiguityResolutionResult | None,
    resolved_query: str,
) -> bool:
    """Return True only when Node 11 blocked due to duplicate entity-alias ties or a generic
    standalone institutional query with no unresolved deictic/person-initial reference."""
    if rr is None or rr.status != RequirementStatus.BLOCKED_BY_AMBIGUITY:
        return False
    # Case 1: All preserved candidates collapse to a single canonical entity (e.g. btech-ict vs prog:b_tech_ict)
    if len(rr.preserved_candidate_ids) >= 2:
        canonical_keys = {_canonical_entity_key(c) for c in rr.preserved_candidate_ids if _canonical_entity_key(c)}
        if len(canonical_keys) == 1:
            return True
    # Case 2: No candidates and blocked solely by UNRESOLVED_REFERENCE_NO_CANDIDATES on a standalone query
    if not rr.preserved_candidate_ids:
        all_reasons = set(rr.reason_codes)
        if amb is not None:
            all_reasons.update(amb.reason_codes)
        if "UNRESOLVED_REFERENCE_NO_CANDIDATES" in all_reasons or "UNRESOLVED_ENTITY_NO_CANDIDATES" in all_reasons:
            q = resolved_query or ""
            if _GENUINE_UNRESOLVED_REF_RE.search(q):
                return False
            if _PLURAL_PRONOUN_RE.search(q) and not _PLURAL_ANTECEDENT_RE.search(q):
                return False
            return True
    return False


_is_false_alias_or_generic_block = is_false_alias_or_generic_block


def adapt_requirements(fs_input: FolderSelectionInput) -> tuple[NormalizedRequirementInput, ...]:
    """Stage 12.1: Adapt Node 11 / Nodes 7-10 outputs into per-requirement planning inputs."""
    amb = fs_input.ambiguity_result
    und: SemanticUnderstandingResult | None = (
        amb.reconciled_understanding if amb is not None else fs_input.understanding_result
    )

    # Check top-level domain delegation (never dispatch non-RAG domains into general RAG)
    top_delegated_domain: str | None = None
    if amb is not None and amb.delegated_domain and amb.delegated_domain in _NON_RAG_DELEGATED_DOMAINS:
        top_delegated_domain = amb.delegated_domain
    elif fs_input.domain_route_hint in _NON_RAG_DELEGATED_DOMAINS:
        top_delegated_domain = fs_input.domain_route_hint

    # Map Node 11 per-requirement resolutions by requirement_id
    req_res_by_id: dict[str, RequirementResolution] = {}
    if amb is not None:
        for rr in amb.requirement_resolutions:
            req_res_by_id[rr.requirement_id] = rr

    # If neither Node 11 nor Nodes 7-10 produced requirements, synthesize a single atomic requirement
    raw_reqs: tuple[InformationRequirement, ...] = (
        und.decomposition.requirements if (und is not None and und.decomposition.requirements) else ()
    )
    if not raw_reqs:
        fallback_query = (
            und.rewrite.standalone_query
            if (und is not None and und.rewrite.standalone_query)
            else fs_input.original_query
        )
        raw_reqs = (
            InformationRequirement(
                id="R1",
                parent_question_id="Q1",
                query=fallback_query,
                operation="RETRIEVE",
                completeness_required=bool(_COMPLETE_LIST_RE.search(fallback_query)),
            ),
        )

    # Index Node 10 extraction details for fast lookup
    mentions_by_id = {m.id: m for m in (und.extraction.mentions if und else ())}
    attrs_by_subq = und.extraction.subquery_attribute_map if und else {}
    attr_by_id = {a.attribute_id: a for a in (und.extraction.requested_attributes if und else ())}
    constraints_by_id = {c.constraint_id: c for c in (und.decomposition.constraints if und else ())}
    if und:
        for c in und.extraction.constraints:
            constraints_by_id.setdefault(c.constraint_id, c)
    temporal_scopes = und.extraction.temporal_scopes if und else ()
    protected_spans: tuple[ProtectedSpan, ...] = und.rewrite.protected_spans if und else ()

    # Node 11 overall blocked check
    overall_blocked = bool(
        amb is not None
        and amb.overall_decision == ResolutionDecision.ASK_CLARIFICATION
        and not amb.ready_requirement_ids
    )

    normalized_list: list[NormalizedRequirementInput] = []
    for req in raw_reqs:
        rr = req_res_by_id.get(req.id)
        resolved_query = (rr.resolved_query if (rr and rr.resolved_query) else req.query) or fs_input.original_query

        # Determine RAG dispatch eligibility
        dispatchable = True
        non_dispatch_reason: str | None = None
        delegated_domain: str | None = top_delegated_domain
        false_alias_block = _is_false_alias_or_generic_block(rr, amb, resolved_query)

        if top_delegated_domain is not None:
            dispatchable = False
            non_dispatch_reason = f"delegated_domain:{top_delegated_domain}"
        elif overall_blocked and not false_alias_block:
            dispatchable = False
            non_dispatch_reason = "blocked_by_node11_clarification"
        elif rr is not None:
            if rr.delegated_domain and rr.delegated_domain in _NON_RAG_DELEGATED_DOMAINS:
                dispatchable = False
                delegated_domain = rr.delegated_domain
                non_dispatch_reason = f"delegated_domain:{rr.delegated_domain}"
            elif rr.status in _NON_DISPATCH_STATUSES and not false_alias_block:
                dispatchable = False
                non_dispatch_reason = f"node11_status:{rr.status.value}"
        elif req.operation == "TRANSFORM":
            dispatchable = False
            non_dispatch_reason = "transformation_only_no_retrieval"

        # Gather entities for this requirement (preserving ambiguous mentions without re-resolving them)
        req_entity_dicts: list[dict[str, Any]] = []
        resolved_entity_ids: list[str] = []
        ambiguous_mentions: list[str] = []
        course_codes: list[str] = []
        programmes: list[str] = []

        subq_mention_ids = set(req.entity_refs)
        if und:
            subq_mention_ids.update(und.extraction.subquery_entity_map.get(req.id, ()))
        for mid in sorted(subq_mention_ids):
            m = mentions_by_id.get(mid)
            if m is None:
                continue
            req_entity_dicts.append({
                "id": m.id,
                "surface_form": m.surface_form,
                "normalized_form": m.normalized_form,
                "entity_type": m.entity_type,
                "canonical_id": m.canonical_id,
                "candidate_ids": list(m.candidate_ids),
                "resolution_status": m.resolution_status.value,
            })
            if m.canonical_id and m.resolution_status == ResolutionStatus.RESOLVED:
                resolved_entity_ids.append(m.canonical_id)
            elif m.resolution_status in (ResolutionStatus.AMBIGUOUS, ResolutionStatus.UNRESOLVED):
                ambiguous_mentions.append(m.surface_form)
            if m.entity_type in ("COURSE", "COURSE_OFFERING"):
                for code in _COURSE_CODE_RE.findall(m.surface_form):
                    if code.upper() not in course_codes:
                        course_codes.append(code.upper())
            if m.entity_type == "PROGRAMME":
                if m.normalized_form not in programmes:
                    programmes.append(m.normalized_form)

        # Also extract course codes directly from resolved_query
        for code in _COURSE_CODE_RE.findall(resolved_query):
            if code.upper() not in course_codes:
                course_codes.append(code.upper())

        # Requested attributes
        req_attrs: list[str] = list(req.requested_attributes)
        for aid in attrs_by_subq.get(req.id, ()):
            aobj = attr_by_id.get(aid)
            if aobj and aobj.name not in req_attrs:
                req_attrs.append(aobj.name)

        # Temporal & academic constraints + exclusions
        academic_years: list[str] = []
        admission_batches: list[str] = []
        semesters: list[str] = []
        exclusions: list[str] = []

        for cid in req.constraint_refs:
            cobj = constraints_by_id.get(cid)
            if cobj is None:
                continue
            if cobj.negated or cobj.kind in ("negation", "exclusion"):
                if cobj.value not in exclusions:
                    exclusions.append(cobj.value)
            elif cobj.kind == "academic_year":
                if cobj.value not in academic_years:
                    academic_years.append(cobj.value)
            elif cobj.kind == "admission_batch":
                if cobj.value not in admission_batches:
                    admission_batches.append(cobj.value)
            elif cobj.kind == "semester":
                if cobj.value not in semesters:
                    semesters.append(cobj.value)
            elif cobj.kind == "programme":
                if cobj.value not in programmes:
                    programmes.append(cobj.value)

        for ts in temporal_scopes:
            if ts.subquery_refs and req.id not in ts.subquery_refs:
                continue
            if ts.kind == TemporalKind.ACADEMIC_YEAR and ts.normalized_value not in academic_years:
                academic_years.append(ts.normalized_value)
            elif ts.kind == TemporalKind.ADMISSION_BATCH and ts.normalized_value not in admission_batches:
                admission_batches.append(ts.normalized_value)
            elif ts.kind in (TemporalKind.SEMESTER, TemporalKind.COURSE_OFFERING_PERIOD):
                if ts.normalized_value not in semesters:
                    semesters.append(ts.normalized_value)

        # Regex fallback for academic years, batches, semesters in resolved_query
        for yr in _ACADEMIC_YEAR_RE.findall(resolved_query):
            norm_yr = re.sub(r"\s*[–/]\s*", "-", yr.strip())
            if norm_yr not in academic_years:
                academic_years.append(norm_yr)
        for batch in _BATCH_RE.findall(resolved_query):
            if batch not in admission_batches:
                admission_batches.append(batch)
        for sem in _SEMESTER_RE.findall(resolved_query):
            norm_sem = sem.strip().lower()
            if norm_sem not in semesters:
                semesters.append(norm_sem)

        # Incorporate verified academic_scope when user did not explicitly override it
        if fs_input.academic_scope is not None:
            if not programmes and fs_input.academic_scope.programme_id:
                programmes.append(fs_input.academic_scope.programme_id)
            if not admission_batches and fs_input.academic_scope.admission_year:
                admission_batches.append(str(fs_input.academic_scope.admission_year))

        # Source restrictions (combine global + requirement-specific)
        req_restrictions = list(fs_input.explicit_source_restrictions)
        for extra_r in extract_explicit_source_restrictions(resolved_query):
            if not any(r.raw_phrase.lower() == extra_r.raw_phrase.lower() and r.mode == extra_r.mode for r in req_restrictions):
                req_restrictions.append(extra_r)

        completeness_req = bool(req.completeness_required or _COMPLETE_LIST_RE.search(resolved_query))
        enum_target = _infer_enumeration_target_type(resolved_query) if completeness_req else None

        assumptions: tuple[AssumptionRecord, ...] = rr.assumptions if rr is not None else ()
        preserved_cands: tuple[str, ...] = rr.preserved_candidate_ids if rr is not None else ()
        reason_codes: tuple[str, ...] = rr.reason_codes if rr is not None else ()

        normalized_list.append(
            NormalizedRequirementInput(
                requirement_id=req.id,
                parent_question_id=req.parent_question_id,
                original_query=fs_input.original_query,
                resolved_query=resolved_query,
                operation=req.operation,
                is_dispatchable_to_rag=dispatchable,
                non_dispatch_reason=non_dispatch_reason,
                delegated_domain=delegated_domain,
                requested_attributes=tuple(req_attrs),
                entity_mentions=tuple(req_entity_dicts),
                resolved_entity_ids=tuple(resolved_entity_ids),
                ambiguous_entity_mentions=tuple(ambiguous_mentions),
                preserved_candidate_ids=preserved_cands,
                academic_years=tuple(academic_years),
                admission_batches=tuple(admission_batches),
                semesters=tuple(semesters),
                programmes=tuple(programmes),
                course_codes=tuple(course_codes),
                exclusions=tuple(exclusions),
                negated=bool(req.negated),
                protected_spans=protected_spans,
                depends_on=req.depends_on,
                dependency_bindings=tuple(
                    {
                        "target_field": b.target_field,
                        "producer_requirement_id": b.producer_requirement_id,
                        "variable_name": b.variable_name,
                    }
                    for b in req.bindings
                ),
                produces=tuple(v.name for v in req.produces),
                completeness_required=completeness_req,
                enumeration_target_type=enum_target,
                assumptions=assumptions,
                source_restrictions=tuple(req_restrictions),
                language_hint=fs_input.language_hint,
                detected_scripts=fs_input.detected_scripts,
                reason_codes=reason_codes,
            )
        )

    return tuple(normalized_list)
