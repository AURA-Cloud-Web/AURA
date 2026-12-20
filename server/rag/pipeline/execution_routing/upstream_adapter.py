"""Upstream & downstream adapters bridging AuraState (Nodes 1-16) and Node 17 ExecutionRoutingEngine."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional, Sequence

from .schemas import (
    AuthorizationScope,
    Citation,
    CompletenessStatus,
    ExecutionInput,
    ExecutionRoute,
    ExecutionSemantics,
    ExecutionStatus,
    ExecutionUnit,
    FinalResponse,
    RequestBudget,
    RequirementDisposition,
    ResponseStatus,
    TrustedPlanApproval,
)


def _stable_digest(obj: Any) -> str:
    try:
        raw = json.dumps(obj, sort_keys=True, default=str, separators=(",", ":"))
    except Exception:
        raw = str(obj)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def _infer_route_from_state(state: Dict[str, Any], q_text: str) -> ExecutionRoute:
    q_type = str(state.get("query_type") or "").upper()
    folder_plan = state.get("folder_plan") or {}
    intent = str(folder_plan.get("intent") or "").lower()
    if intent == "pulse_query" or state.get("pulse_lookup"):
        return ExecutionRoute.CAMPUS_PULSE
    if state.get("followup_type") == "transform":
        return ExecutionRoute.TRANSFORMATION
    if q_type == "PERSONAL" or state.get("is_personal"):
        low = q_text.lower()
        if any(k in low for k in ("timetable", "schedule", "classes", "lecture")):
            return ExecutionRoute.TIMETABLE
        if any(k in low for k in ("calendar", "event", "meeting", "remind")):
            return ExecutionRoute.CALENDAR
        return ExecutionRoute.PERSONAL_DATA
    return ExecutionRoute.PUBLIC_RAG


def build_execution_input_from_state(
    state: Dict[str, Any],
    *,
    request_id: Optional[str] = None,
) -> ExecutionInput:
    """Build an immutable ExecutionInput from AuraState (preserving Nodes 1-16 decisions)."""
    query = str(state.get("query") or state.get("question") or "")
    norm_query = str(state.get("standalone_query") or query)
    req_id = str(request_id or state.get("request_id") or state.get("handoff_turn_id") or "req_node17")
    thread_id = str(state.get("thread_id") or "thread_default")

    identity = state.get("identity")
    req_ctx = state.get("request_context")
    user_id = str(
        state.get("user_id")
        or (getattr(identity, "erp_id", None) if identity is not None else None)
        or "public_user"
    )
    role = str(
        state.get("user_role")
        or (getattr(req_ctx, "effective_role", None) if req_ctx is not None else None)
        or "student"
    )
    auth_folders = frozenset(state.get("authorized_folders") or ())
    auth_fp = str(
        state.get("auth_fingerprint")
        or _stable_digest({"user_id": user_id, "role": role, "folders": sorted(auth_folders)})
    )
    auth_scope = AuthorizationScope(
        user_id=user_id,
        role=role,
        auth_fingerprint=auth_fp,
        authorized_folders=auth_folders,
        allow_personal_data=(role != "public"),
        allow_calendar_write=(role != "public"),
        allow_campus_pulse_write=(role != "public"),
        verified_by_server=True,
    )

    plan_rev = int(state.get("plan_revision", 1))
    plan_digest = str(state.get("plan_digest") or _stable_digest({"query": norm_query, "rev": plan_rev}))

    questions = [str(q) for q in (state.get("questions") or []) if q]
    if not questions and norm_query:
        questions = [norm_query]

    selected_folders = tuple(state.get("selected_folders") or ())
    dispositions: List[RequirementDisposition] = []
    approved_ids: List[str] = []

    for idx, q in enumerate(questions):
        rid = f"req_{idx}"
        route = _infer_route_from_state(state, q)
        unit = ExecutionUnit(
            requirement_id=rid,
            parent_question_id=rid,
            text=q,
            route=route,
            operation="query",
            plan_revision=plan_rev,
            plan_digest=plan_digest,
            execution_semantics=(
                ExecutionSemantics.PURE_TRANSFORMATION
                if route == ExecutionRoute.TRANSFORMATION
                else ExecutionSemantics.READ_ONLY
            ),
            selected_folders=selected_folders,
        )
        dispositions.append(
            RequirementDisposition(
                requirement_id=rid,
                parent_question_id=rid,
                text=q,
                executable=True,
                initial_status=ExecutionStatus.SUCCESS,
                unit=unit,
            )
        )
        approved_ids.append(rid)

    approval = TrustedPlanApproval(
        request_id=req_id,
        thread_id=thread_id,
        user_id=user_id,
        plan_revision=plan_rev,
        plan_digest=plan_digest,
        approved_requirement_ids=frozenset(approved_ids),
        node13_approved=True,
        node15_approved_ids=frozenset(approved_ids),
        server_issued=True,
    )

    return ExecutionInput(
        request_id=req_id,
        thread_id=thread_id,
        original_query=query,
        normalized_query=norm_query,
        authorization_scope=auth_scope,
        request_budget=RequestBudget(),
        dispositions=tuple(dispositions),
        trusted_approval=approval,
        response_language=str(state.get("response_language") or "en"),
        output_format=str(state.get("output_format") or "prose"),
        prior_grounded_context=str(state.get("prior_grounded_context") or ""),
        prior_grounded_authorized=bool(state.get("prior_grounded_authorized", True)),
        recovery_result=state.get("recovery_result"),
    )


def format_citations_for_api(citations: Sequence[Citation]) -> List[Dict[str, Any]]:
    """Backward-compatible frontend citation list serialization (never fabricates URLs)."""
    out: List[Dict[str, Any]] = []
    for c in citations:
        item: Dict[str, Any] = {
            "citation_id": c.citation_id,
            "evidence_id": c.evidence_id,
            "title": c.title,
            "document_id": c.document_id,
            "claim_ids": list(c.claim_ids),
        }
        if c.academic_year:
            item["academic_year"] = c.academic_year
        if c.policy_version:
            item["policy_version"] = c.policy_version
        if c.source_url:
            item["url"] = c.source_url
        out.append(item)
    return out


def to_legacy_chat_result(
    final_response: FinalResponse,
    *,
    is_personal_data: bool = False,
) -> Dict[str, Any]:
    """Convert FinalResponse to backward-compatible AuraChatGraph / chat_routes.py dict."""
    passed_statuses = {ResponseStatus.SUCCESS, ResponseStatus.PARTIAL_SUCCESS}
    flagged_statuses = {
        ResponseStatus.CLARIFICATION_REQUIRED,
        ResponseStatus.OUT_OF_SCOPE,
        ResponseStatus.ACCESS_DENIED,
    }
    if final_response.status in passed_statuses:
        legacy_status = "passed"
        failure_stage = "none"
        failure_reason = None
    elif final_response.status in flagged_statuses:
        legacy_status = "flagged"
        failure_stage = "node17_execution_routing"
        failure_reason = final_response.status.value.upper()
    else:
        legacy_status = "failed"
        failure_stage = "node17_execution_routing"
        failure_reason = final_response.status.value.upper()

    return {
        "answer": final_response.answer,
        "sources": format_citations_for_api(final_response.citations),
        "is_personal_data": is_personal_data,
        "status": legacy_status,
        "failure_stage": failure_stage,
        "failure_reason": failure_reason,
        # Additive Node 17 / 18 / 19 fields (backward-compatible)
        "node17_status": final_response.status.value,
        "requirement_outcomes": [
            {
                "requirement_id": o.requirement_id,
                "parent_question_id": o.parent_question_id,
                "status": o.status.value,
                "route": o.route.value if o.route else None,
                "completeness": o.completeness.value,
                "side_effect_status": o.side_effect_status.value,
                "citation_ids": list(o.citation_ids),
            }
            for o in final_response.requirement_outcomes
        ],
        "cache_eligibility": {
            "eligible": final_response.cache_eligibility.eligible,
            "reason_codes": list(final_response.cache_eligibility.reason_codes),
            "contains_personal_data": final_response.cache_eligibility.contains_personal_data,
            "contains_side_effect_result": final_response.cache_eligibility.contains_side_effect_result,
            "time_sensitive": final_response.cache_eligibility.time_sensitive,
        },
        "needs_clarification": final_response.status == ResponseStatus.CLARIFICATION_REQUIRED,
        "is_guardrail": final_response.status in (ResponseStatus.ACCESS_DENIED, ResponseStatus.OUT_OF_SCOPE),
    }
