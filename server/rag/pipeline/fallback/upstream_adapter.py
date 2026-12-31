"""Upstream adapter translating AuraState, Node 14/15 handoffs, or raw exceptions into RecoveryInput."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional, Sequence, Set

from .failure_capture import capture_failure
from .schemas import (
    ExecutionRecord,
    FailureType,
    OperationKind,
    RecoveryBudgetView,
    RecoveryCheckpoint,
    RecoveryInput,
    RequirementSpec,
    SideEffectStatus,
)


def _stable_digest(obj: Any) -> str:
    if not obj:
        return ""
    try:
        raw = json.dumps(obj, sort_keys=True, default=str, separators=(",", ":"))
    except Exception:
        raw = str(obj)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _coerce_dict(obj: Any) -> Dict[str, Any]:
    """Coerce a dict or Pydantic model into a plain dict."""
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        try:
            return dict(obj.model_dump())
        except Exception:
            pass
    if hasattr(obj, "dict"):
        try:
            return dict(obj.dict())
        except Exception:
            pass
    return {}


def _extract_requirements_from_state(state: Dict[str, Any]) -> List[RequirementSpec]:
    """Extract normalized RequirementSpec objects from AuraState or Node 14/15 payloads."""
    specs: List[RequirementSpec] = []

    # Check structured requirements from Node 5/13/14/15 if present
    raw_reqs = state.get("requirements") or []
    if not raw_reqs:
        sub_qs = state.get("sub_questions") or state.get("questions")
        if isinstance(sub_qs, list) and sub_qs:
            for idx, sq in enumerate(sub_qs):
                if isinstance(sq, str):
                    specs.append(
                        RequirementSpec(
                            requirement_id=f"req_{idx}",
                            text=sq,
                        )
                    )
                elif isinstance(sq, dict):
                    specs.append(
                        RequirementSpec(
                            requirement_id=str(sq.get("id") or sq.get("requirement_id") or f"req_{idx}"),
                            text=str(sq.get("text") or sq.get("question") or ""),
                            parent_question_id=sq.get("parent_question_id"),
                            depends_on=list(sq.get("depends_on") or []),
                            authorized=bool(sq.get("authorized", True)),
                            in_scope=bool(sq.get("in_scope", True)),
                            explicit_entities=list(sq.get("explicit_entities") or []),
                            has_unresolved_pronoun=bool(sq.get("has_unresolved_pronoun", False)),
                        )
                    )
            return specs

    for idx, item in enumerate(raw_reqs):
        if isinstance(item, RequirementSpec):
            specs.append(item)
        elif isinstance(item, dict):
            specs.append(
                RequirementSpec(
                    requirement_id=str(item.get("requirement_id") or item.get("id") or f"req_{idx}"),
                    text=str(item.get("text") or ""),
                    parent_question_id=item.get("parent_question_id"),
                    depends_on=list(item.get("depends_on") or []),
                    authorized=bool(item.get("authorized", True)),
                    in_scope=bool(item.get("in_scope", True)),
                    explicit_entities=list(item.get("explicit_entities") or []),
                    has_unresolved_pronoun=bool(item.get("has_unresolved_pronoun", False)),
                )
            )

    query_text = state.get("question") or state.get("query")
    if not specs and query_text:
        specs.append(
            RequirementSpec(
                requirement_id="req_0",
                text=str(query_text),
            )
        )
    return specs


def _map_handoff_reason_to_failure_type(handoff: Dict[str, Any]) -> FailureType:
    reason = " ".join(str(item) for item in (
        handoff.get("reason"), handoff.get("error_code"), handoff.get("trigger_status"),
        *(handoff.get("reason_codes") or ()),
    ) if item).lower()
    if "oscillation" in reason:
        return FailureType.CORRECTION_OSCILLATION
    if "exhausted" in reason or "max_retry" in reason or "max_attempt" in reason:
        return FailureType.CORRECTION_EXHAUSTED
    if "clarif" in reason:
        return FailureType.CLARIFICATION_REQUIRED
    if "confirm" in reason:
        return FailureType.CONFIRMATION_REQUIRED
    if "auth" in reason or "unauthorized" in reason or "forbidden" in reason:
        return FailureType.AUTHORIZATION_DENIED
    if "safety" in reason:
        return FailureType.SAFETY_BLOCKED
    if "all_rejected" in reason or "out_of_scope" in reason or "off_topic" in reason:
        return FailureType.SCOPE_RECHECK_ALL_REJECTED
    if "partial" in reason and "scope" in reason:
        return FailureType.SCOPE_RECHECK_PARTIAL_REJECTED
    if "budget" in reason:
        return FailureType.MODEL_BUDGET_EXCEEDED
    if "validation" in reason:
        return FailureType.PLAN_VALIDATION_UNRECOVERABLE
    return FailureType.UNKNOWN_PIPELINE_FAILURE


def build_recovery_input(
    *,
    state: Optional[Dict[str, Any]] = None,
    exc: Optional[BaseException] = None,
    stage: str = "aura_chat_graph",
    handoff: Optional[Any] = None,
    explicit_type: Optional[FailureType] = None,
    operation_kind: OperationKind = OperationKind.READ_ONLY,
    side_effect_status: SideEffectStatus = SideEffectStatus.NO_SIDE_EFFECT,
    execution_records: Optional[Sequence[ExecutionRecord]] = None,
    budget_view: Optional[RecoveryBudgetView] = None,
) -> RecoveryInput:
    """Build a normalized RecoveryInput from AuraState, Node 14/15 handoff, or an exception."""
    st = state or {}
    raw_handoff = handoff if handoff is not None else st.get("node16_handoff")
    handoff_dict = _coerce_dict(raw_handoff)

    request_id = str(
        st.get("request_id")
        or st.get("handoff_turn_id")
        or st.get("turn_id")
        or "req_default"
    )
    thread_id = str(st.get("thread_id") or st.get("session_id") or "thread_default")
    identity = st.get("identity")
    user_id = str(
        st.get("user_id")
        or (getattr(identity, "erp_id", None) if identity is not None else None)
        or "anonymous"
    )
    req_ctx = st.get("request_context")
    user_role = (
        st.get("user_role")
        or (getattr(req_ctx, "effective_role", None) if req_ctx is not None else None)
        or "student"
    )
    auth_fp = str(
        st.get("auth_fingerprint")
        or _stable_digest({"user_id": user_id, "role": str(user_role)})
    )

    requirements = _extract_requirements_from_state(st)
    affected_ids = list(handoff_dict.get("affected_requirement_ids") or [])
    if not affected_ids:
        affected_ids = list(dict.fromkeys(
            rid for key in ("unresolved_requirement_ids", "unknown_requirement_ids", "blocked_requirement_ids")
            for rid in handoff_dict.get(key) or ()
        ))
    if not affected_ids and requirements:
        affected_ids = [r.requirement_id for r in requirements]

    resolved_type = explicit_type
    if resolved_type is None and handoff_dict and exc is None:
        resolved_type = _map_handoff_reason_to_failure_type(handoff_dict)

    failure_event = capture_failure(
        stage=str(handoff_dict.get("source_stage") or stage),
        exc=exc,
        explicit_type=resolved_type,
        error_code=handoff_dict.get("error_code"),
        message=str(handoff_dict.get("safe_user_message") or handoff_dict.get("message") or handoff_dict.get("reason") or ""),
        affected_requirement_ids=affected_ids,
        operation_kind=operation_kind,
        side_effect_status=side_effect_status,
        raw_output_excerpt=handoff_dict.get("raw_output_excerpt"),
        metadata={"handoff": handoff_dict} if handoff_dict else {},
    )

    query_text = str(st.get("question") or st.get("query") or "")
    plan_digest = _stable_digest(st.get("plan") or st.get("retrieval_plan") or {})
    semantic_digest = _stable_digest(
        {"question": query_text, "rewritten": st.get("rewritten_question", "")}
    )

    # Synthesize a checkpoint if prior completed prefix_parts or completed_results exist
    checkpoint: Optional[RecoveryCheckpoint] = st.get("recovery_checkpoint")
    if checkpoint is None and (st.get("completed_results") or st.get("prefix_parts")):
        completed_map: Dict[str, Any] = dict(st.get("completed_results") or {})
        if not completed_map and st.get("prefix_parts"):
            for idx, part in enumerate(st["prefix_parts"]):
                completed_map[f"prefix_{idx}"] = part
        checkpoint = RecoveryCheckpoint(
            checkpoint_id=f"ckpt_{request_id}",
            stage=stage,
            request_id=request_id,
            thread_id=thread_id,
            user_id=user_id,
            auth_fingerprint=auth_fp,
            plan_digest=plan_digest,
            semantic_digest=semantic_digest,
            scope_policy_version=str(st.get("scope_policy_version", "v1")),
            metadata_version=str(st.get("metadata_version", "v1")),
            capability_version=str(st.get("capability_version", "v1")),
            completed_requirement_ids=list(completed_map.keys()),
            completed_results=completed_map,
            retrieval_folders=list(st.get("selected_folders") or []),
        )

    auth_folders_raw = st.get("authorized_folders")
    auth_folders: Optional[Set[str]] = (
        set(auth_folders_raw) if auth_folders_raw is not None else None
    )

    return RecoveryInput(
        request_id=request_id,
        thread_id=thread_id,
        user_id=user_id,
        auth_fingerprint=auth_fp,
        failure_event=failure_event,
        requirements=requirements,
        checkpoint=checkpoint,
        execution_records=list(execution_records or st.get("execution_records") or []),
        current_plan_digest=plan_digest,
        current_semantic_digest=semantic_digest,
        scope_policy_version=str(st.get("scope_policy_version", "v1")),
        metadata_version=str(st.get("metadata_version", "v1")),
        capability_version=str(st.get("capability_version", "v1")),
        available_folders=list(st.get("available_folders") or []),
        selected_folders=list(st.get("selected_folders") or []),
        authorized_folders=auth_folders,
        prior_recovery_signatures=list(st.get("prior_recovery_signatures") or []),
        recovery_transitions_used=int(st.get("recovery_transitions_used", 0)),
        stream_started=bool(st.get("stream_started", False)),
        stream_tokens_emitted=int(st.get("stream_tokens_emitted", 0)),
        user_query=query_text,
        raw_model_output=st.get("raw_model_output"),
        budget_view=budget_view,
    )
