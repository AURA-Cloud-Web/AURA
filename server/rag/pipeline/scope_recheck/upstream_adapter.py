"""Adapter converting AuraState or upstream Node 2–14 outputs into ScopeRecheckInput."""
from __future__ import annotations

from typing import Any, Callable, Iterable

from pipeline.ambiguity.schemas import AmbiguityResolutionResult
from pipeline.correction.schemas import CorrectionResult
from pipeline.folder_selection.schemas import AuthorizedFolderView, FolderSelectionResult
from pipeline.plan_validation.schemas import PlanValidationInput, PlanValidationResult
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    HistoryMessage,
    ProtectedSpan,
    SemanticUnderstandingResult,
    UpstreamPrecheckSnapshot,
)

from .schemas import ScopeRecheckConfig, ScopeRecheckInput


def _coerce_history(history: Iterable[Any] | None) -> tuple[HistoryMessage, ...]:
    out: list[HistoryMessage] = []
    for idx, item in enumerate(history or ()):
        if isinstance(item, HistoryMessage):
            out.append(item)
        elif isinstance(item, dict):
            role = str(item.get("role") or "user")
            content = str(item.get("content") or "")
            if content:
                out.append(
                    HistoryMessage(
                        turn_id=str(item.get("turn_id") or f"t{idx}"),
                        turn_index=int(item.get("turn_index", idx)),
                        role=role,
                        content=content,
                    )
                )
    return tuple(out)


def _has_prev_assistant_answer(history: Iterable[Any] | None) -> bool:
    for item in reversed(list(history or ())):
        role = item.role if isinstance(item, HistoryMessage) else (item.get("role") if isinstance(item, dict) else "")
        content = item.content if isinstance(item, HistoryMessage) else (item.get("content") if isinstance(item, dict) else "")
        if role == "assistant" and str(content or "").strip():
            return True
    return False


def build_scope_recheck_input(
    *,
    request_id: str,
    original_query: str,
    turn_id: str = "",
    initial_guardrail_verdict: Any = None,
    safety_blocked: bool = False,
    safety_reason: str | None = None,
    understanding_result: SemanticUnderstandingResult | None = None,
    ambiguity_result: AmbiguityResolutionResult | None = None,
    folder_selection: FolderSelectionResult | None = None,
    plan_validation: PlanValidationResult | None = None,
    plan_validation_input: PlanValidationInput | None = None,
    plan_correction: CorrectionResult | None = None,
    precheck_result: Any = None,
    authorization_scope: AuthorizationScope | None = None,
    academic_scope: AcademicScopeSnapshot | None = None,
    authorized_folder_view: AuthorizedFolderView | None = None,
    selected_history: Iterable[Any] | None = None,
    fallback_questions: Iterable[str] | None = None,
    followup_type: str = "new",
    language_hint: str = "en",
    detected_scripts: frozenset[str] = frozenset({"latin"}),
    protected_spans: tuple[ProtectedSpan, ...] = (),
    remaining_llm_budget: int = 1,
    config: ScopeRecheckConfig | None = None,
    semantic_adjudicator_fn: Callable[[dict[str, Any]], Any] | None = None,
    cancellation_check: Callable[[], bool] | None = None,
) -> ScopeRecheckInput:
    """Build an immutable ScopeRecheckInput from upstream Node 2–14 artifacts."""
    verdict_str: str | None = None
    if initial_guardrail_verdict is not None:
        raw_v = getattr(initial_guardrail_verdict, "value", initial_guardrail_verdict)
        verdict_str = str(raw_v).strip().lower() or None

    precheck_snap: UpstreamPrecheckSnapshot | None = None
    if isinstance(precheck_result, UpstreamPrecheckSnapshot):
        precheck_snap = precheck_result
    elif precheck_result is not None:
        precheck_snap = UpstreamPrecheckSnapshot(
            status=str(getattr(getattr(precheck_result, "status", None), "value", getattr(precheck_result, "status", "ok"))),
            reason_codes=tuple(getattr(precheck_result, "reason_codes", ()) or ()),
        )

    hist_msgs = _coerce_history(selected_history)
    has_prev_ans = _has_prev_assistant_answer(hist_msgs)

    return ScopeRecheckInput(
        request_id=str(request_id or "req"),
        turn_id=str(turn_id or ""),
        original_query=str(original_query or ""),
        initial_guardrail_verdict=verdict_str,
        safety_blocked=bool(safety_blocked or verdict_str == "unsafe"),
        safety_reason=safety_reason,
        understanding_result=understanding_result,
        ambiguity_result=ambiguity_result,
        folder_selection=folder_selection,
        plan_validation=plan_validation,
        plan_validation_input=plan_validation_input,
        plan_correction=plan_correction,
        precheck_result=precheck_snap,
        authorization_scope=authorization_scope or AuthorizationScope(),
        academic_scope=academic_scope,
        authorized_folder_view=authorized_folder_view,
        selected_history=hist_msgs,
        has_previous_assistant_answer=has_prev_ans,
        fallback_questions=tuple(str(q).strip() for q in (fallback_questions or ()) if str(q).strip()),
        followup_type=str(followup_type or "new"),
        language_hint=str(language_hint or "en"),
        detected_scripts=detected_scripts,
        protected_spans=protected_spans,
        remaining_llm_budget=max(0, int(remaining_llm_budget)),
        config=config or ScopeRecheckConfig(),
        semantic_adjudicator_fn=semantic_adjudicator_fn,
        cancellation_check=cancellation_check,
    )
