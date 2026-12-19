"""Stage 15.1 — Complete Requirement Inventory & Missing-Requirement Detection.

Collects every original information requirement from upstream Nodes 7–14
(without duplicating compound detection or decomposition) so that 100% of
requirements — valid, invalid, off-topic, ambiguous, authorization-blocked,
deferred, unsupported-capability, specialized-route, and transformation-only —
are accounted for.
"""
from __future__ import annotations

import re
from typing import Any

from pipeline.ambiguity.schemas import AmbiguityResolutionResult, ResolutionDecision
from pipeline.correction.schemas import CorrectionResult
from pipeline.folder_selection.schemas import FolderSelectionResult, PlanningCoverageStatus
from pipeline.plan_validation.schemas import PlanValidationResult, RequirementCoverageStatus
from pipeline.understanding.semantic_schemas import (
    InformationRequirement,
    InheritanceOperation,
    SCHEMA_VERSION as UNDERSTANDING_SCHEMA_VERSION,
    SemanticUnderstandingResult,
)

from .schemas import (
    DependencyEdgeType,
    DependencyLink,
    NODE15_SCHEMA_VERSION,
    ScopeRecheckInput,
    ScopeRequirement,
)


SUPPORTED_UNDERSTANDING_SCHEMA_VERSIONS: frozenset[str] = frozenset({"2.0", "2.1", "2.2"})


class ScopeContractError(ValueError):
    """Typed contract violation raised at the Node 15 requirement-inventory boundary."""

    def __init__(
        self,
        message: str,
        *,
        contract_name: str = "InformationRequirement->ScopeRequirement",
        schema_version: str = NODE15_SCHEMA_VERSION,
        producer: str = "pipeline.understanding",
        consumer: str = "pipeline.scope_recheck.requirement_inventory",
        invalid_field: str = "",
        expected_type: str = "",
        actual_type: str = "",
        failure_code: str = "CONTRACT_VIOLATION",
        recoverable: bool = False,
        trace_id: str = "",
    ) -> None:
        super().__init__(message)
        self.contract_name = contract_name
        self.schema_version = schema_version
        self.producer = producer
        self.consumer = consumer
        self.invalid_field = invalid_field
        self.expected_type = expected_type
        self.actual_type = actual_type
        self.failure_code = failure_code
        self.recoverable = recoverable
        self.trace_id = trace_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract_name": self.contract_name,
            "schema_version": self.schema_version,
            "producer": self.producer,
            "consumer": self.consumer,
            "invalid_field": self.invalid_field,
            "expected_type": self.expected_type,
            "actual_type": self.actual_type,
            "failure_code": self.failure_code,
            "recoverable": self.recoverable,
            "trace_id": self.trace_id,
            "message": str(self),
        }


def _extract_requirement_id(req: Any, trace_id: str) -> str:
    """Extract and validate canonical requirement identity without silent fallback."""
    if isinstance(req, InformationRequirement):
        raw = req.id
        field_name = "id"
    elif hasattr(req, "id"):
        raw = getattr(req, "id")
        field_name = "id"
    elif hasattr(req, "requirement_id"):
        raw = getattr(req, "requirement_id")
        field_name = "requirement_id"
    else:
        raise ScopeContractError(
            f"Missing required requirement identity field ('id' or 'requirement_id') on {type(req).__name__}.",
            invalid_field="id",
            expected_type="non-empty str",
            actual_type=type(req).__name__,
            failure_code="MISSING_REQUIREMENT_IDENTITY",
            trace_id=trace_id,
        )
    if not isinstance(raw, str) or not raw.strip():
        raise ScopeContractError(
            f"Invalid requirement identity on {type(req).__name__}.{field_name}: expected non-empty str.",
            invalid_field=field_name,
            expected_type="non-empty str",
            actual_type=type(raw).__name__,
            failure_code="INVALID_REQUIREMENT_IDENTITY",
            trace_id=trace_id,
        )
    return raw.strip()


_TRANSFORM_HINT_RE = re.compile(
    r"^\s*(?:please\s+)?(?:summarize|summarise|shorten|simplify|rephrase|rewrite|translate|"
    r"convert\s+(?:it|that|this)\s+to|make\s+(?:it|that|this)\s+(?:shorter|simpler|bullet|table)|"
    r"put\s+(?:it|that|this)\s+in\s+(?:a\s+)?(?:table|bullets?)|explain\s+(?:that|it)\s+simply|"
    r"ગુજરાતીમાં|હિન્દીમાં|संक्षेप\s+में|अनुवाद\s+करो)\b",
    re.IGNORECASE,
)

_SENSITIVE_PRIVACY_TEXT_RE = re.compile(
    r"\b(?:20\d{7}|password|otp|secret|home\s+address|personal\s+phone|mobile\s+number|"
    r"another\s+student'?s|friend'?s\s+(?:grades?|cgpa|timetable|calendar|schedule)|"
    r"someone\s+else'?s)\b",
    re.IGNORECASE,
)


def _map_dep_type(raw: Any) -> DependencyEdgeType:
    val = str(getattr(raw, "value", raw) or "").strip().lower()
    if val in ("optional", "soft"):
        return DependencyEdgeType.OPTIONAL
    if val == "conditional":
        return DependencyEdgeType.CONDITIONAL
    if val == "alternative":
        return DependencyEdgeType.ALTERNATIVE
    if val == "shared":
        return DependencyEdgeType.SHARED
    return DependencyEdgeType.MANDATORY


def _extract_entity_fields(
    understanding: SemanticUnderstandingResult | None,
    req_id: str,
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Extract grounded entity mentions/IDs/types/inherited context for a requirement."""
    if understanding is None:
        return (), (), (), ()
    mentions: list[dict[str, Any]] = []
    resolved_ids: list[str] = []
    resolved_types: list[str] = []
    inherited: list[str] = []

    # Canonical SemanticUnderstandingResult uses `extraction` (EntityExtractionResult);
    # fall back to legacy duck-typed `entities` only when `extraction` is absent.
    entities_out = getattr(understanding, "extraction", None) or getattr(understanding, "entities", None)
    if entities_out is not None:
        subq_entity_map = getattr(entities_out, "subquery_entity_map", None) or {}
        mapped_mention_ids = set(subq_entity_map.get(req_id, ()) or ())
        candidates_by_id = {
            c.candidate_id: c
            for c in (getattr(entities_out, "candidates", ()) or ())
            if getattr(c, "candidate_id", None)
        }
        for m in getattr(entities_out, "mentions", ()) or ():
            m_req = getattr(m, "requirement_id", None)
            m_subq_refs = tuple(getattr(m, "subquery_refs", ()) or ())
            m_id = getattr(m, "id", None)
            if m_req is not None and m_req != req_id:
                continue
            if m_subq_refs and req_id not in m_subq_refs and (m_id not in mapped_mention_ids):
                continue
            resolved_id = getattr(m, "canonical_id", None) or getattr(m, "resolved_id", None)
            cand = candidates_by_id.get(resolved_id) if resolved_id else None
            canonical_name = (
                getattr(cand, "canonical_name", None)
                if cand is not None
                else getattr(m, "canonical_name", None)
            )
            surface = getattr(m, "surface_form", None) or getattr(m, "surface", "") or ""
            from_ctx = bool(
                getattr(m, "from_context", False)
                or str(getattr(m, "source", "")).lower() in ("context", "history", "inherited")
            )
            m_dict = {
                "surface": surface,
                "entity_type": str(getattr(getattr(m, "entity_type", None), "value", getattr(m, "entity_type", ""))),
                "resolved_id": resolved_id,
                "canonical_name": canonical_name,
                "from_context": from_ctx,
            }
            mentions.append(m_dict)
            if m_dict["resolved_id"]:
                resolved_ids.append(str(m_dict["resolved_id"]))
            if m_dict["entity_type"]:
                resolved_types.append(m_dict["entity_type"])
            if m_dict["from_context"] and (m_dict["canonical_name"] or m_dict["surface"]):
                inherited.append(str(m_dict["canonical_name"] or m_dict["surface"]))

    # Also inspect Node 7 inheritance patches (canonical `inheritance_patches` + legacy `inheritance_patch.kept`)
    followup = getattr(understanding, "followup", None)
    if followup is not None:
        for p in getattr(followup, "inheritance_patches", ()) or ():
            op = getattr(p, "operation", None)
            if op in (InheritanceOperation.KEEP, "keep", InheritanceOperation.ADD, "add"):
                val = str(getattr(p, "proposed_value", None) or getattr(p, "previous_value", None) or "").strip()
                if val and val not in inherited:
                    inherited.append(val)
        patch = getattr(followup, "inheritance_patch", None)
        if patch is not None:
            for item in getattr(patch, "kept", ()) or ():
                val = str(getattr(item, "value", item) or "").strip()
                if val and val not in inherited:
                    inherited.append(val)

    return tuple(mentions), tuple(dict.fromkeys(resolved_ids)), tuple(dict.fromkeys(resolved_types)), tuple(dict.fromkeys(inherited))


def _collect_ambiguity_flags(
    ambiguity: AmbiguityResolutionResult | None,
) -> dict[str, tuple[bool, str | None]]:
    """Map requirement_id -> (needs_clarification, clarification_question)."""
    out: dict[str, tuple[bool, str | None]] = {}
    if ambiguity is None:
        return out
    global_q = getattr(getattr(ambiguity, "clarification", None), "question", None)
    for item in getattr(ambiguity, "items", ()) or ():
        dec = getattr(item, "decision", None)
        req_ids = getattr(item, "requirement_ids", ()) or ()
        if not req_ids and getattr(item, "requirement_id", None):
            req_ids = (item.requirement_id,)
        if dec == ResolutionDecision.ASK_CLARIFICATION:
            q = getattr(item, "clarification_question", None) or global_q
            for rid in req_ids:
                out[str(rid)] = (True, q)
    if getattr(ambiguity, "overall_decision", None) == ResolutionDecision.ASK_CLARIFICATION and not out:
        out["*"] = (True, global_q)
    return out


def _collect_plan_validation_flags(
    validation: PlanValidationResult | None,
    correction: CorrectionResult | None,
) -> tuple[set[str], set[str], set[str], dict[str, str]]:
    """Return (auth_blocked_ids, capability_blocked_ids, validation_blocked_ids, reasons)."""
    auth_blocked: set[str] = set()
    cap_blocked: set[str] = set()
    val_blocked: set[str] = set()
    reasons: dict[str, str] = {}

    effective_val = (
        correction.final_validation
        if correction is not None and correction.final_validation is not None
        else validation
    )
    if effective_val is None:
        return auth_blocked, cap_blocked, val_blocked, reasons

    for issue in effective_val.issues:
        if not issue.blocking:
            continue
        code_str = str(getattr(issue.code, "value", issue.code))
        targets = issue.requirement_ids or ("*",)
        for rid in targets:
            if issue.is_security or "AUTH" in code_str or "PRIVACY" in code_str or "ROLE" in code_str:
                auth_blocked.add(rid)
                reasons.setdefault(rid, code_str)
            elif "CAPABILITY" in code_str or "UNSUPPORTED_EXECUTOR" in code_str:
                cap_blocked.add(rid)
                reasons.setdefault(rid, code_str)
            elif not issue.requires_clarification:
                val_blocked.add(rid)
                reasons.setdefault(rid, code_str)

    for trace in effective_val.requirement_traces:
        if trace.coverage_status == RequirementCoverageStatus.BLOCKED:
            val_blocked.add(trace.requirement_id)
            reasons.setdefault(trace.requirement_id, trace.provenance_note or "VALIDATION_BLOCKED")

    return auth_blocked, cap_blocked, val_blocked, reasons


def build_requirement_inventory(inp: ScopeRecheckInput) -> tuple[ScopeRequirement, ...]:
    """Stage 15.1 — Build a complete, ordered, deduplicated requirement inventory.

    Reuses Nodes 7–14 requirement objects without re-running decomposition.
    Detects any requirements present in Node 9/10 that were silently dropped
    from Node 12/13/14 plans and recovers them into the inventory.
    """
    understanding = inp.understanding_result
    if isinstance(understanding, SemanticUnderstandingResult):
        if understanding.schema_version not in SUPPORTED_UNDERSTANDING_SCHEMA_VERSIONS:
            raise ScopeContractError(
                f"Unsupported SemanticUnderstandingResult schema_version '{understanding.schema_version}'; "
                f"supported versions: {sorted(SUPPORTED_UNDERSTANDING_SCHEMA_VERSIONS)}.",
                contract_name="SemanticUnderstandingResult->ScopeRecheckInput",
                schema_version=str(understanding.schema_version),
                invalid_field="schema_version",
                expected_type=f"one of {sorted(SUPPORTED_UNDERSTANDING_SCHEMA_VERSIONS)}",
                actual_type=str(understanding.schema_version),
                failure_code="UNSUPPORTED_SCHEMA_VERSION",
                trace_id=inp.request_id,
            )

    folder_plan: FolderSelectionResult | None = (
        inp.plan_correction.corrected_plan
        if inp.plan_correction is not None and inp.plan_correction.corrected_plan is not None
        else inp.folder_selection
    )
    ambiguity = inp.ambiguity_result
    precheck = inp.precheck_result

    amb_flags = _collect_ambiguity_flags(ambiguity)
    auth_blocked, cap_blocked, val_blocked, val_reasons = _collect_plan_validation_flags(
        inp.plan_validation, inp.plan_correction
    )

    # Index Node 12 folder plans by requirement_id
    plan_by_id = {
        rp.requirement_id: rp
        for rp in (folder_plan.requirement_plans if folder_plan is not None else ())
    }

    # Global precheck safety / auth signals
    precheck_reasons = tuple(getattr(precheck, "reason_codes", ()) or ()) if precheck is not None else ()
    global_safety_blocked = bool(
        inp.safety_blocked
        or (inp.initial_guardrail_verdict or "").strip().lower() == "unsafe"
        or "UNSAFE_QUERY" in precheck_reasons
    )
    global_safety_reason = inp.safety_reason or ("UNSAFE_QUERY" if global_safety_blocked else None)
    global_auth_blocked = bool("PRIVACY_POLICY_BLOCK" in precheck_reasons)

    requirements: list[ScopeRequirement] = []
    seen_ids: set[str] = set()
    seen_decomp_ids: set[str] = set()

    # 1. Primary source: Node 9 DecompositionResult from SemanticUnderstandingResult
    decomp = getattr(understanding, "decomposition", None) if understanding is not None else None
    decomp_reqs = tuple(getattr(decomp, "requirements", ()) or ()) if decomp is not None else ()
    decomp_edges = tuple(
        (getattr(decomp, "dependency_edges", None) or getattr(decomp, "dependencies", None) or ())
    ) if decomp is not None else ()

    # Build dependency link lookup by target (consumer) requirement_id
    links_by_target: dict[str, list[DependencyLink]] = {}
    for edge in decomp_edges:
        src = str(
            getattr(edge, "source_id", None)
            or getattr(edge, "source_requirement_id", None)
            or getattr(edge, "producer_id", "")
            or ""
        )
        tgt = str(
            getattr(edge, "target_id", None)
            or getattr(edge, "target_requirement_id", None)
            or getattr(edge, "consumer_id", "")
            or ""
        )
        if not src or not tgt:
            continue
        etype = _map_dep_type(
            getattr(edge, "kind", None)
            or getattr(edge, "dependency_type", None)
            or getattr(edge, "edge_type", "mandatory")
        )
        link = DependencyLink(
            source_requirement_id=src,
            target_requirement_id=tgt,
            edge_type=etype,
            binding_field=str(getattr(edge, "binding_field", "") or ""),
            description=str(getattr(edge, "description", "") or ""),
        )
        links_by_target.setdefault(tgt, []).append(link)

    # Build rewritten text lookup from Node 8 (canonical `rewrite.semantic_frames` + legacy `rewriting`)
    rewritten_by_parent: dict[str, str] = {}
    rewrite_obj = getattr(understanding, "rewrite", None) if understanding is not None else None
    if rewrite_obj is not None:
        for frame in getattr(rewrite_obj, "semantic_frames", ()) or ():
            pid = str(getattr(frame, "parent_question_id", None) or "")
            text = str(getattr(frame, "standalone_query", None) or "").strip()
            if pid and text:
                rewritten_by_parent[pid] = text
    rewriting = getattr(understanding, "rewriting", None) if understanding is not None else None
    if rewriting is not None:
        for rq in getattr(rewriting, "rewritten_questions", ()) or ():
            pid = str(getattr(rq, "parent_question_id", None) or getattr(rq, "question_id", "") or "")
            text = str(getattr(rq, "standalone_query", None) or getattr(rq, "rewritten_text", "") or "").strip()
            if pid and text:
                rewritten_by_parent[pid] = text

    for req in decomp_reqs:
        rid = _extract_requirement_id(req, inp.request_id)
        if rid in seen_decomp_ids:
            raise ScopeContractError(
                f"Duplicate requirement identity '{rid}' detected within DecompositionResult.",
                contract_name="DecompositionResult.requirements",
                schema_version=str(getattr(understanding, "schema_version", UNDERSTANDING_SCHEMA_VERSION)),
                invalid_field="id",
                expected_type="unique str",
                actual_type=f"duplicate '{rid}'",
                failure_code="DUPLICATE_REQUIREMENT_IDENTITY",
                trace_id=inp.request_id,
            )
        seen_decomp_ids.add(rid)
        seen_ids.add(rid)
        pid = str(getattr(req, "parent_question_id", None) or "Q1")
        rp = plan_by_id.get(rid)
        orig_text = str(
            getattr(req, "query", None)
            or getattr(req, "original_text", None)
            or getattr(req, "text", None)
            or inp.original_query
        ).strip()
        resolved_text = str(
            (rp.resolved_query if rp is not None and rp.resolved_query else None)
            or getattr(req, "resolved_query", None)
            or getattr(req, "standalone_query", None)
            or (getattr(req, "query", None) if isinstance(req, InformationRequirement) else None)
            or rewritten_by_parent.get(pid)
            or orig_text
        ).strip()
        op = str(getattr(getattr(req, "operation", None), "value", getattr(req, "operation", "RETRIEVE")) or "RETRIEVE")
        is_transform = bool(
            inp.followup_type == "transform_previous"
            or op.upper() in ("TRANSFORM", "REWORK")
            or bool(_TRANSFORM_HINT_RE.search(orig_text))
        )

        dep_ids = list(getattr(req, "depends_on", ()) or ())
        links = list(links_by_target.get(rid, ()))
        # Ensure every depends_on ID has at least a MANDATORY link if not explicitly typed
        linked_srcs = {lnk.source_requirement_id for lnk in links}
        for d in dep_ids:
            if d not in linked_srcs:
                links.append(
                    DependencyLink(
                        source_requirement_id=str(d),
                        target_requirement_id=rid,
                        edge_type=DependencyEdgeType.MANDATORY,
                    )
                )
        for lnk in links:
            if lnk.source_requirement_id not in dep_ids:
                dep_ids.append(lnk.source_requirement_id)

        mentions, ent_ids, ent_types, inherited = _extract_entity_fields(understanding, rid)
        needs_clar, clar_q = amb_flags.get(rid, amb_flags.get("*", (False, None)))

        req_auth_blocked = bool(
            global_auth_blocked
            or rid in auth_blocked
            or "*" in auth_blocked
            or (rp is not None and rp.coverage_status == PlanningCoverageStatus.BLOCKED and "AUTH" in str(rp.non_dispatch_reason or "").upper())
        )
        req_cap_blocked = bool(
            rid in cap_blocked
            or "*" in cap_blocked
            or (rp is not None and rp.non_dispatch_reason and "UNSUPPORTED" in rp.non_dispatch_reason.upper())
        )
        req_val_blocked = bool(
            rid in val_blocked
            or (rp is not None and rp.coverage_status == PlanningCoverageStatus.BLOCKED and not req_auth_blocked and not req_cap_blocked)
        )
        req_deferred = bool(
            rp is not None
            and (rp.coverage_status == PlanningCoverageStatus.DEFERRED or rp.deferred_plan is not None)
        )
        delegated_domain = rp.delegated_domain if rp is not None else None
        route_hint = delegated_domain or ("transform_previous" if is_transform else "public_rag")
        recovered = folder_plan is not None and rp is None and not is_transform

        raw_produces = tuple(getattr(req, "produces", ()) or ())
        normalized_produces = tuple(
            str(getattr(p, "name", p)) for p in raw_produces if str(getattr(p, "name", p)).strip()
        )

        requirements.append(
            ScopeRequirement(
                requirement_id=rid,
                parent_question_id=pid,
                original_text=orig_text,
                resolved_text=resolved_text,
                operation=op,
                route_hint=route_hint,
                is_transformation_only=is_transform,
                has_grounded_previous_answer=inp.has_previous_assistant_answer,
                entity_mentions=mentions,
                resolved_entity_ids=ent_ids,
                resolved_entity_types=ent_types,
                inherited_context_entities=inherited,
                requested_attributes=tuple(getattr(req, "requested_attributes", ()) or ()),
                course_codes=tuple(getattr(req, "course_codes", ()) or ()),
                programmes=tuple(getattr(req, "programmes", ()) or ()),
                academic_years=tuple(getattr(req, "academic_years", ()) or ()),
                semesters=tuple(getattr(req, "semesters", ()) or ()),
                protected_spans=inp.protected_spans,
                depends_on=tuple(dep_ids),
                dependency_links=tuple(links),
                produces=normalized_produces,
                upstream_safety_blocked=global_safety_blocked,
                upstream_safety_reason=global_safety_reason,
                upstream_auth_blocked=req_auth_blocked,
                upstream_auth_reason=val_reasons.get(rid) or ("PRIVACY_POLICY_BLOCK" if global_auth_blocked else None),
                upstream_needs_clarification=needs_clar,
                upstream_clarification_question=clar_q,
                upstream_unsupported_capability=req_cap_blocked,
                upstream_capability_reason=val_reasons.get(rid) or (rp.non_dispatch_reason if rp and req_cap_blocked else None),
                upstream_validation_blocked=req_val_blocked,
                upstream_validation_reason=val_reasons.get(rid) or (rp.non_dispatch_reason if rp and req_val_blocked else None),
                upstream_deferred=req_deferred,
                upstream_delegated_domain=delegated_domain,
                recovered_from_missing_plan=recovered,
                language_hint=inp.language_hint,
                detected_scripts=inp.detected_scripts,
                is_private_or_sensitive_text=bool(_SENSITIVE_PRIVACY_TEXT_RE.search(orig_text) or _SENSITIVE_PRIVACY_TEXT_RE.search(resolved_text)),
            )
        )

    # 2. Secondary source: any RequirementFolderPlan not in decomposition (e.g. direct Node 12 input)
    if folder_plan is not None:
        for rp in folder_plan.requirement_plans:
            rid = rp.requirement_id
            if rid in seen_ids:
                continue
            seen_ids.add(rid)
            orig_text = rp.original_query.strip() or inp.original_query.strip()
            resolved_text = rp.resolved_query.strip() or orig_text
            is_transform = bool(inp.followup_type == "transform_previous" or _TRANSFORM_HINT_RE.search(orig_text))
            dep_ids = tuple(rp.deferred_plan.depends_on_requirement_ids) if rp.deferred_plan is not None else ()
            links = tuple(
                DependencyLink(
                    source_requirement_id=d,
                    target_requirement_id=rid,
                    edge_type=DependencyEdgeType.MANDATORY,
                )
                for d in dep_ids
            )
            needs_clar, clar_q = amb_flags.get(rid, amb_flags.get("*", (False, None)))
            req_auth_blocked = bool(
                global_auth_blocked
                or rid in auth_blocked
                or "*" in auth_blocked
                or (rp.coverage_status == PlanningCoverageStatus.BLOCKED and "AUTH" in str(rp.non_dispatch_reason or "").upper())
            )
            req_cap_blocked = bool(
                rid in cap_blocked
                or "*" in cap_blocked
                or (rp.non_dispatch_reason and "UNSUPPORTED" in rp.non_dispatch_reason.upper())
            )
            req_val_blocked = bool(
                rid in val_blocked
                or (rp.coverage_status == PlanningCoverageStatus.BLOCKED and not req_auth_blocked and not req_cap_blocked)
            )
            requirements.append(
                ScopeRequirement(
                    requirement_id=rid,
                    parent_question_id=rp.parent_question_id or "Q1",
                    original_text=orig_text,
                    resolved_text=resolved_text,
                    operation="TRANSFORM" if is_transform else "RETRIEVE",
                    route_hint=rp.delegated_domain or ("transform_previous" if is_transform else "public_rag"),
                    is_transformation_only=is_transform,
                    has_grounded_previous_answer=inp.has_previous_assistant_answer,
                    protected_spans=inp.protected_spans,
                    depends_on=dep_ids,
                    dependency_links=links,
                    upstream_safety_blocked=global_safety_blocked,
                    upstream_safety_reason=global_safety_reason,
                    upstream_auth_blocked=req_auth_blocked,
                    upstream_auth_reason=val_reasons.get(rid) or ("PRIVACY_POLICY_BLOCK" if global_auth_blocked else None),
                    upstream_needs_clarification=needs_clar,
                    upstream_clarification_question=clar_q,
                    upstream_unsupported_capability=req_cap_blocked,
                    upstream_capability_reason=val_reasons.get(rid),
                    upstream_validation_blocked=req_val_blocked,
                    upstream_validation_reason=val_reasons.get(rid) or rp.non_dispatch_reason,
                    upstream_deferred=bool(rp.coverage_status == PlanningCoverageStatus.DEFERRED or rp.deferred_plan is not None),
                    upstream_delegated_domain=rp.delegated_domain,
                    language_hint=inp.language_hint,
                    detected_scripts=inp.detected_scripts,
                    is_private_or_sensitive_text=bool(_SENSITIVE_PRIVACY_TEXT_RE.search(orig_text) or _SENSITIVE_PRIVACY_TEXT_RE.search(resolved_text)),
                )
            )

    # 3. Fallback: if no Node 9 or Node 12 requirements exist, wrap fallback_questions or original_query
    if not requirements:
        raw_qs = tuple(q.strip() for q in inp.fallback_questions if q and q.strip()) or (inp.original_query.strip(),)
        for idx, q in enumerate(raw_qs, start=1):
            rid = f"R{idx}"
            pid = f"Q{idx}"
            is_transform = bool(inp.followup_type == "transform_previous" or _TRANSFORM_HINT_RE.search(q))
            needs_clar, clar_q = amb_flags.get(rid, amb_flags.get("*", (False, None)))
            requirements.append(
                ScopeRequirement(
                    requirement_id=rid,
                    parent_question_id=pid,
                    original_text=q,
                    resolved_text=q,
                    operation="TRANSFORM" if is_transform else "RETRIEVE",
                    route_hint="transform_previous" if is_transform else "public_rag",
                    is_transformation_only=is_transform,
                    has_grounded_previous_answer=inp.has_previous_assistant_answer,
                    protected_spans=inp.protected_spans,
                    upstream_safety_blocked=global_safety_blocked,
                    upstream_safety_reason=global_safety_reason,
                    upstream_auth_blocked=global_auth_blocked or "*" in auth_blocked,
                    upstream_auth_reason="PRIVACY_POLICY_BLOCK" if global_auth_blocked else None,
                    upstream_needs_clarification=needs_clar,
                    upstream_clarification_question=clar_q,
                    upstream_unsupported_capability="*" in cap_blocked,
                    language_hint=inp.language_hint,
                    detected_scripts=inp.detected_scripts,
                    is_private_or_sensitive_text=bool(_SENSITIVE_PRIVACY_TEXT_RE.search(q)),
                )
            )

    return tuple(requirements)
