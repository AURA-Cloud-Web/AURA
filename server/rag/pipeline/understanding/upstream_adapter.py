"""Upstream State Adapter: adapts Nodes 1-6 outputs into immutable UnderstandingInput."""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Any
from uuid import uuid4

from .semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    HistoryMessage,
    ParentQuestionRef,
    ProtectedSpan,
    UnderstandingInput,
    UpstreamCompoundSnapshot,
    UpstreamIntentSnapshot,
    UpstreamPrecheckSnapshot,
)

# Role-to-allowed-roles mapping matching AURA's document-level security (DLS).
_ROLE_ALLOWLIST: dict[str, tuple[str, ...]] = {
    "public": ("public",),
    "guest": ("public",),
    "student": ("public", "student"),
    "faculty": ("public", "faculty"),
    "admin_staff": ("public", "admin_staff"),
    "dean_academic": ("public", "faculty", "dean_academic"),
    "dean_faculty": ("public", "faculty", "dean_academic"),
    "dean_students": ("public", "faculty"),
    "admin": ("public", "student", "faculty", "admin_staff", "dean_academic"),
    "superadmin": ("public", "student", "faculty", "admin_staff", "dean_academic", "superadmin"),
}


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _enum_str(val: Any, default: str = "") -> str:
    if val is None:
        return default
    return str(getattr(val, "value", val))


def allowed_roles_for(effective_role: str | None) -> tuple[str, ...]:
    role = (effective_role or "public").strip().lower()
    if role in _ROLE_ALLOWLIST:
        return _ROLE_ALLOWLIST[role]
    if role.startswith("faculty"):
        return ("public", "faculty")
    return ("public",)


def build_understanding_input(
    query: str,
    *,
    request_id: str | None = None,
    processed_query: Any = None,
    selected_context: Any = None,
    precheck_result: Any = None,
    compound_analysis: Any = None,
    intent_result: Any = None,
    academic_scope: Any = None,
    identity: Any = None,
    request_context: Any = None,
    thread_id: str | None = None,
    history: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None,
    summary: str | None = None,
    reference_date: str | None = None,
) -> UnderstandingInput:
    """Adapt upstream Nodes 1-6 state into an immutable UnderstandingInput.

    Strictly consumes only context selected by Node 3 when ``selected_context``
    is provided. Falls back to caller-supplied ``history``/``summary`` only
    when ``selected_context`` is omitted (e.g., direct unit tests or legacy
    callers). Never mutates any upstream object.
    """
    raw_query = str(
        _get(processed_query, "raw_query", None)
        if processed_query is not None and not isinstance(processed_query, str)
        else (query or "")
    )
    normalized_query = str(
        _get(processed_query, "model_text", None)
        if processed_query is not None and not isinstance(processed_query, str)
        else raw_query
    )
    detected_scripts_raw = _get(processed_query, "detected_scripts", None)
    detected_scripts = (
        frozenset(str(s) for s in detected_scripts_raw)
        if detected_scripts_raw
        else _detect_scripts(raw_query)
    )

    # ── Node 2 protected spans ──────────────────────────────────────────
    spans: list[ProtectedSpan] = []
    for sp in _get(processed_query, "protected_spans", ()) or ():
        spans.append(
            ProtectedSpan(
                start=int(_get(sp, "start", 0) or 0),
                end=int(_get(sp, "end", 0) or 0),
                kind=str(_get(sp, "kind", "protected")),
                text=str(_get(sp, "text", "")),
                coordinate_system="original",
                source=str(_get(sp, "source", "node2")),
            )
        )

    # ── Node 3 selected context (authoritative when present) ────────────
    selected_messages: list[HistoryMessage] = []
    thread_summary: str | None = None
    context_status = "ok"
    context_demand = "self_contained"
    unresolved_anchors: list[str] = []

    if selected_context is not None:
        context_status = _enum_str(_get(selected_context, "status", "ok"), "ok")
        context_demand = _enum_str(_get(selected_context, "demand_type", "self_contained"), "self_contained")
        for turn in _get(selected_context, "selected_turns", ()) or ():
            trust = str(_get(turn, "trust", "untrusted_client_hint"))
            content = str(_get(turn, "content", "") or "")
            if not content:
                continue
            if trust not in {"server_verified", "authenticated_client_context", "untrusted_client_hint"}:
                continue
            idx = int(_get(turn, "turn_index", len(selected_messages) + 1) or 0)
            selected_messages.append(
                HistoryMessage(
                    turn_id=f"T{idx}",
                    turn_index=idx,
                    role=str(_get(turn, "role", "user")),
                    content=content,
                    source=str(_get(turn, "source", "selected_turn")),
                    trust=trust,
                    required=bool(_get(turn, "required", False)),
                )
            )
        summary_parts = []
        for entry in _get(selected_context, "summary_entries", ()) or ():
            if _get(entry, "superseded", False):
                continue
            text = str(_get(entry, "text", "") or "").strip()
            if text:
                summary_parts.append(text)
        thread_summary = "\n".join(summary_parts) if summary_parts else None
        for gap in _get(selected_context, "unresolved_references", ()) or ():
            anchor = str(_get(gap, "anchor", gap) or "").strip()
            if anchor:
                unresolved_anchors.append(anchor)
    else:
        for i, turn in enumerate(history or (), start=1):
            if not isinstance(turn, dict):
                continue
            content = str(turn.get("content") or "").strip()
            if not content:
                continue
            selected_messages.append(
                HistoryMessage(
                    turn_id=f"T{i}",
                    turn_index=i,
                    role=str(turn.get("role") or "user"),
                    content=content,
                    source="caller_history",
                    trust="untrusted_client_hint",
                )
            )
        if summary and str(summary).strip():
            from pipeline.retrieval.query_understanding import extract_thread_summary
            extracted = extract_thread_summary(str(summary))
            thread_summary = extracted or None

    # ── Node 4 precheck snapshot ────────────────────────────────────────
    precheck_prohibited = tuple(
        str(_get(a, "action", a))
        for a in (_get(precheck_result, "prohibited_actions", ()) or ())
    )
    precheck_snapshot = UpstreamPrecheckSnapshot(
        status=_enum_str(_get(precheck_result, "status", "ok"), "ok"),
        route_hint=_enum_str(_get(precheck_result, "route_hint", "unknown"), "unknown"),
        privacy_status=_enum_str(_get(precheck_result, "privacy_status", "clear"), "clear"),
        target_scope=_enum_str(_get(precheck_result, "target_scope", "unknown"), "unknown"),
        requires_authorization=bool(_get(precheck_result, "requires_authorization", False)),
        requires_confirmation=bool(_get(precheck_result, "requires_confirmation", False)),
        requires_clarification=bool(_get(precheck_result, "requires_clarification", False)),
        has_pending_task=_get(precheck_result, "pending_task_ref", None) is not None,
        prohibited_actions=precheck_prohibited,
        reason_codes=tuple(str(r) for r in (_get(precheck_result, "reason_codes", ()) or ())),
        degraded=bool(_get(precheck_result, "degraded", False)),
    )

    # ── Node 5 compound snapshot ────────────────────────────────────────
    parent_questions: list[ParentQuestionRef] = []
    clauses = tuple(_get(compound_analysis, "clauses", ()) or ())
    if clauses:
        for i, clause in enumerate(clauses, start=1):
            cid = str(_get(clause, "clause_id", f"Q{i}"))
            parent_questions.append(
                ParentQuestionRef(
                    question_id=cid,
                    raw_text=str(_get(clause, "raw_text", raw_query)),
                    start=int(_get(clause, "start", 0) or 0),
                    end=int(_get(clause, "end", len(raw_query)) or len(raw_query)),
                    polarity=str(_get(clause, "polarity", "affirmed")),
                    route_hint=_enum_str(_get(clause, "route_hint", "unknown"), "unknown"),
                    intent_hint=str(_get(clause, "goal_hint", "unknown")),
                    constraint_ids=tuple(str(x) for x in (_get(clause, "constraint_ids", ()) or ())),
                )
            )
    else:
        parent_questions.append(
            ParentQuestionRef(
                question_id="Q1",
                raw_text=raw_query,
                start=0,
                end=len(raw_query),
            )
        )

    compound_prohibited = tuple(
        str(_get(a, "action", a))
        for a in (_get(compound_analysis, "prohibited_actions", ()) or ())
    )
    compound_snapshot = UpstreamCompoundSnapshot(
        query_structure=str(_get(compound_analysis, "query_structure", "SINGLE")),
        is_compound=bool(_get(compound_analysis, "is_compound", len(parent_questions) > 1)),
        parent_questions=tuple(parent_questions),
        prohibited_actions=compound_prohibited,
        requires_semantic_resolution=bool(_get(compound_analysis, "requires_semantic_resolution", False)),
        requires_clarification=bool(_get(compound_analysis, "requires_clarification", False)),
        degraded=bool(_get(compound_analysis, "degraded", False)),
    )

    # ── Node 6 intent snapshot ──────────────────────────────────────────
    per_q_intents: dict[str, str] = {}
    if intent_result is not None:
        primary_intent = _enum_str(_get(intent_result, "primary_intent", _get(intent_result, "intent", "unknown")), "unknown")
        route_hint = _enum_str(_get(intent_result, "route_hint", precheck_snapshot.route_hint), "unknown")
        for pq in _get(intent_result, "questions", ()) or ():
            qid = str(_get(pq, "question_id", ""))
            if qid:
                per_q_intents[qid] = _enum_str(_get(pq, "intent", "unknown"), "unknown")
        safety_verdict = _enum_str(_get(intent_result, "safety_verdict", None), "") or None
        is_personal_action = bool(_get(intent_result, "is_personal_action", False))
    else:
        primary_intent = "unknown"
        route_hint = precheck_snapshot.route_hint
        safety_verdict = None
        is_personal_action = precheck_snapshot.route_hint in {"calendar_action", "pending_action"}

    intent_snapshot = UpstreamIntentSnapshot(
        primary_intent=primary_intent,
        route_hint=route_hint,
        per_question_intents=per_q_intents,
        safety_verdict=safety_verdict,
        is_personal_action=is_personal_action,
    )

    # ── Academic scope (server-verified only when verified) ─────────────
    scope_obj = academic_scope or (_get(request_context, "academic_scope", None) if request_context else None)
    scope_snapshot: AcademicScopeSnapshot | None = None
    if scope_obj is not None:
        scope_snapshot = AcademicScopeSnapshot(
            programme_id=_get(scope_obj, "programme_id", None),
            degree_level=_get(scope_obj, "degree_level", None),
            branch_id=_get(scope_obj, "branch_id", None),
            admission_year=_get(scope_obj, "admission_year", None),
            current_semester=_get(scope_obj, "current_semester", None),
            server_verified=bool(request_context is not None or _get(scope_obj, "server_verified", False)),
        )

    # ── Authorization scope (server-side, fail-closed) ──────────────────
    effective_role = (
        str(_get(request_context, "effective_role", "") or "").strip().lower()
        or str(_get(identity, "role", "") or "").strip().lower()
        or "public"
    )
    user_id = _get(identity, "erp_id", None) if identity is not None else None
    authenticated = bool(identity is not None and effective_role not in {"public", "guest"} and user_id)
    all_prohibited = tuple(dict.fromkeys((*precheck_prohibited, *compound_prohibited)))

    auth_scope = AuthorizationScope(
        effective_role=effective_role,
        allowed_roles=allowed_roles_for(effective_role),
        user_id=str(user_id) if user_id is not None else None,
        thread_id=str(thread_id) if thread_id is not None else None,
        authenticated=authenticated,
        privacy_status=precheck_snapshot.privacy_status,
        target_scope=precheck_snapshot.target_scope,
        prohibited_actions=all_prohibited,
        allow_personal_data=authenticated and precheck_snapshot.privacy_status != "restricted",
    )

    ref_date = reference_date or datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()

    return UnderstandingInput(
        request_id=request_id or f"req_{uuid4().hex[:12]}",
        original_query=raw_query,
        normalized_query=normalized_query,
        detected_scripts=detected_scripts,
        protected_spans=tuple(spans),
        selected_history=tuple(selected_messages),
        thread_summary=thread_summary,
        context_status=context_status,
        context_demand=context_demand,
        context_unresolved_anchors=tuple(unresolved_anchors),
        compound_result=compound_snapshot,
        intent_result=intent_snapshot,
        precheck_result=precheck_snapshot,
        academic_scope=scope_snapshot,
        authorization_scope=auth_scope,
        reference_date=ref_date,
    )


def _detect_scripts(text: str) -> frozenset[str]:
    scripts: set[str] = set()
    for ch in text or "":
        cp = ord(ch)
        if 0x0A80 <= cp <= 0x0AFF:
            scripts.add("gujarati")
        elif 0x0900 <= cp <= 0x097F:
            scripts.add("devanagari")
        elif ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
            scripts.add("latin")
    return frozenset(scripts or {"latin"})
