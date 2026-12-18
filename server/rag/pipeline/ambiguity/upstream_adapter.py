"""Upstream adapter building AmbiguityResolutionInput from Nodes 1-10 and AuraState without mutating inputs."""
from __future__ import annotations

import re
from typing import Any

from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    HistoryMessage,
    ProtectedSpan,
    SemanticUnderstandingResult,
)

from .schemas import AmbiguityResolutionInput, ResolutionBudget

_GUJARATI_RE = re.compile(r"[\u0A80-\u0AFF]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_HINGLISH_MARKERS_RE = re.compile(
    r"\b(?:kya|hai|hain|kaun|kiska|kiski|batao|bataiye|kab|kahan|kaunsa|kaunsi|konsa|konsi|mera|meri|chahiye|karna|karo)\b",
    re.IGNORECASE,
)
_GUJ_LATIN_MARKERS_RE = re.compile(
    r"\b(?:shu|che|chhe|kone|kyare|kyaare|kai|kayu|tamne|maru|mari|aapsho|batavo)\b",
    re.IGNORECASE,
)

_CALENDAR_DOMAIN_RE = re.compile(
    r"\b(?:google\s+calendar|sync\s+(?:my\s+)?timetable|unsync|connect\s+(?:my\s+)?calendar|"
    r"disconnect\s+(?:my\s+)?calendar|reschedule\s+(?:my\s+)?class|book\s+(?:an?\s+)?appointment|"
    r"office\s+hours?\s+slot|cancel\s+(?:my\s+)?(?:booking|appointment|event)|add\s+to\s+(?:my\s+)?calendar)\b",
    re.IGNORECASE,
)
_PULSE_DOMAIN_RE = re.compile(
    r"\b(?:campus\s+pulse|student\s+reviews?|course\s+reviews?|professor\s+reviews?|"
    r"hostel\s+issue|report\s+(?:a\s+)?(?:wifi|water|electricity|hygiene)\s+issue|"
    r"submit\s+(?:a\s+)?review|rate\s+(?:this\s+)?(?:course|prof))\b",
    re.IGNORECASE,
)


def detect_language_hint(query: str, detected_scripts: frozenset[str] = frozenset({"latin"})) -> str:
    """Detect user language for clarification phrasing: 'gu', 'hi', 'hinglish', 'gujlish', or 'en'."""
    text = (query or "").strip()
    if "gujarati" in detected_scripts or _GUJARATI_RE.search(text):
        return "gu"
    if "devanagari" in detected_scripts or _DEVANAGARI_RE.search(text):
        return "hi"
    if _GUJ_LATIN_MARKERS_RE.search(text):
        return "gujlish"
    if _HINGLISH_MARKERS_RE.search(text):
        return "hinglish"
    return "en"


def _normalize_initials_map(raw_map: Any) -> dict[str, tuple[str, ...]]:
    if not isinstance(raw_map, dict):
        return {}
    out: dict[str, tuple[str, ...]] = {}
    for key, val in raw_map.items():
        if not isinstance(key, str) or not key.strip():
            continue
        code = key.strip().upper()
        if isinstance(val, (list, tuple, set)):
            names = tuple(str(v).strip() for v in val if isinstance(v, str) and v.strip())
        elif isinstance(val, str) and val.strip():
            names = (val.strip(),)
        else:
            names = ()
        if names:
            out[code] = names
    return out


def _coerce_academic_scope(scope: Any) -> AcademicScopeSnapshot | None:
    if scope is None:
        return None
    if isinstance(scope, AcademicScopeSnapshot):
        return scope
    return AcademicScopeSnapshot(
        programme_id=getattr(scope, "programme_id", None),
        degree_level=getattr(scope, "degree_level", None),
        branch_id=getattr(scope, "branch_id", None),
        admission_year=getattr(scope, "admission_year", None),
        current_semester=getattr(scope, "current_semester", None),
        server_verified=bool(getattr(scope, "server_verified", True)),
    )


def _coerce_auth_scope(
    *,
    identity: Any = None,
    request_context: Any = None,
    thread_id: str | None = None,
    precheck_result: Any = None,
    authorization_scope: AuthorizationScope | None = None,
) -> AuthorizationScope:
    if authorization_scope is not None:
        return authorization_scope
    effective_role = "public"
    allowed: list[str] = ["public"]
    authenticated = False
    user_id: str | None = None

    if request_context is not None:
        effective_role = str(getattr(request_context, "effective_role", None) or "public").lower()
        roles = getattr(request_context, "allowed_roles", None)
        if roles:
            allowed = list(dict.fromkeys(str(r).lower() for r in roles))
        elif effective_role != "public":
            allowed = list(dict.fromkeys(["public", effective_role]))
        if effective_role not in ("public", "guest"):
            authenticated = True

    if identity is not None:
        erp = getattr(identity, "erp_id", None) if not isinstance(identity, dict) else identity.get("erp_id")
        role = getattr(identity, "role", None) if not isinstance(identity, dict) else identity.get("role")
        if erp:
            user_id = str(erp)
        if role and str(role).lower() not in ("guest", "public"):
            authenticated = True
            r_low = str(role).lower()
            if effective_role == "public":
                effective_role = r_low
            if r_low not in allowed:
                allowed.append(r_low)

    privacy_status = "clear"
    target_scope = "unknown"
    prohibited: tuple[str, ...] = ()
    if precheck_result is not None:
        ps = getattr(precheck_result, "privacy_status", None)
        privacy_status = str(getattr(ps, "value", ps) or "clear").lower()
        ts = getattr(precheck_result, "target_scope", None)
        target_scope = str(getattr(ts, "value", ts) or "unknown").lower()
        prohibited = tuple(str(x) for x in (getattr(precheck_result, "prohibited_actions", ()) or ()))

    return AuthorizationScope(
        effective_role=effective_role,
        allowed_roles=tuple(allowed),
        user_id=user_id,
        thread_id=str(thread_id) if thread_id else None,
        authenticated=authenticated,
        privacy_status=privacy_status,
        target_scope=target_scope,
        prohibited_actions=prohibited,
        allow_personal_data=authenticated and target_scope == "self",
    )


def _coerce_history(history: Any) -> tuple[HistoryMessage, ...]:
    if not history:
        return ()
    out: list[HistoryMessage] = []
    for idx, item in enumerate(history):
        if isinstance(item, HistoryMessage):
            out.append(item)
        elif isinstance(item, dict):
            out.append(
                HistoryMessage(
                    turn_id=str(item.get("turn_id") or f"T{idx + 1}"),
                    turn_index=int(item.get("turn_index", idx)),
                    role=str(item.get("role") or "user"),
                    content=str(item.get("content") or ""),
                    source=str(item.get("source") or "selected_turn"),
                    trust=str(item.get("trust") or "untrusted_client_hint"),
                    required=bool(item.get("required", False)),
                )
            )
    return tuple(out)


def build_ambiguity_input(
    understanding: SemanticUnderstandingResult,
    *,
    turn_id: str = "",
    detected_scripts: frozenset[str] | set[str] | None = None,
    protected_spans: tuple[ProtectedSpan, ...] = (),
    selected_history: Any = None,
    thread_summary: str | None = None,
    academic_scope: Any = None,
    identity: Any = None,
    request_context: Any = None,
    thread_id: str | None = None,
    precheck_result: Any = None,
    authorization_scope: AuthorizationScope | None = None,
    folder_plan: dict[str, Any] | None = None,
    faculty_initials_choices: dict[str, Any] | None = None,
    reference_date: str | None = None,
    budget: ResolutionBudget | None = None,
) -> AmbiguityResolutionInput:
    """Build an immutable AmbiguityResolutionInput from upstream Node 1-10 outputs."""
    scripts = frozenset(detected_scripts) if detected_scripts else frozenset({"latin"})
    lang = detect_language_hint(understanding.original_query, scripts)
    auth = _coerce_auth_scope(
        identity=identity,
        request_context=request_context,
        thread_id=thread_id,
        precheck_result=precheck_result,
        authorization_scope=authorization_scope,
    )
    precheck_reasons: tuple[str, ...] = ()
    has_pending_cal = False
    has_action = False
    route_hint = "public_rag"
    if precheck_result is not None:
        precheck_reasons = tuple(str(r) for r in (getattr(precheck_result, "reason_codes", ()) or ()))
        has_pending_cal = getattr(precheck_result, "pending_task_ref", None) is not None
        has_action = bool(
            getattr(precheck_result, "action_candidates", None)
            or getattr(precheck_result, "requires_confirmation", False)
        )
        rh = getattr(precheck_result, "route_hint", None)
        if rh is not None:
            route_hint = str(getattr(rh, "value", rh) or "public_rag").lower()

    fp_intent = str((folder_plan or {}).get("intent") or "").lower()
    if fp_intent:
        route_hint = fp_intent

    q_text = understanding.original_query or ""
    is_cal_domain = bool(
        has_pending_cal
        or fp_intent in {"timetable", "calendar"}
        or route_hint in {"timetable", "personal_tools", "calendar"}
        or _CALENDAR_DOMAIN_RE.search(q_text)
    )
    is_pulse_domain = bool(
        fp_intent in {"pulse_query", "pulse_contribute", "hybrid_rag_pulse"}
        or _PULSE_DOMAIN_RE.search(q_text)
    )

    return AmbiguityResolutionInput(
        request_id=understanding.request_id,
        turn_id=turn_id,
        original_query=understanding.original_query,
        normalized_query=understanding.normalized_query,
        understanding=understanding,
        detected_scripts=scripts,
        language_hint=lang,
        protected_spans=protected_spans or understanding.rewrite.protected_spans,
        selected_history=_coerce_history(selected_history),
        thread_summary=thread_summary,
        academic_scope=_coerce_academic_scope(academic_scope),
        authorization_scope=auth,
        domain_route_hint=route_hint,
        is_calendar_domain=is_cal_domain,
        is_pulse_domain=is_pulse_domain,
        has_pending_calendar_task=has_pending_cal,
        has_action_intent=has_action,
        privacy_status=auth.privacy_status,
        prohibited_actions=auth.prohibited_actions,
        precheck_reason_codes=precheck_reasons,
        reference_date=reference_date,
        faculty_initials_choices=_normalize_initials_map(faculty_initials_choices),
        budget=budget or ResolutionBudget(),
    )
