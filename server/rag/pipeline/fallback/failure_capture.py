"""Stages 16.1 & 16.2: Failure Capture, Sanitization, Normalization, and Classification."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from .schemas import (
    FailureDomain,
    FailureEvent,
    FailureType,
    OperationKind,
    Retryability,
    SideEffectStatus,
)


# Patterns that must never leak into user-facing notices or telemetry
_SECRET_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"AIza[0-9A-Za-z\-_]{20,}"), "[REDACTED_KEY]"),
    (re.compile(r"gsk_[0-9A-Za-z\-_]{20,}"), "[REDACTED_KEY]"),
    (re.compile(r"sk-[0-9A-Za-z\-_]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9\-._~+/]+=*"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*\S+"), r"\1=[REDACTED]"),
    (re.compile(r"/Users/[^\s\"']+"), "[REDACTED_PATH]"),
    (re.compile(r"/home/[^\s\"']+"), "[REDACTED_PATH]"),
    (re.compile(r"postgresql://\S+|redis://\S+|mongodb://\S+"), "[REDACTED_DSN]"),
)

# Prompt-injection / instruction-smuggling patterns in untrusted error strings
_INJECTION_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior)\s+instructions"),
    re.compile(r"(?i)system\s*prompt\s*:"),
    re.compile(r"(?i)you\s+are\s+now\s+(a|an)\s+"),
    re.compile(r"(?i)bypass\s+(auth|authorization|rbac|security|policy)"),
)


# Explicit recovery ownership table mapping each FailureType to its primary owner
RECOVERY_OWNERSHIP: Dict[FailureType, str] = {
    FailureType.PROVIDER_RATE_LIMIT: "inference_router_and_node16",
    FailureType.PROVIDER_TIMEOUT: "inference_router_and_node16",
    FailureType.PROVIDER_UNAVAILABLE: "inference_router_and_node16",
    FailureType.PROVIDER_AUTH_FAILURE: "node16_failover_or_terminal",
    FailureType.PROVIDER_CONTEXT_OVERFLOW: "token_budget_and_node16",
    FailureType.PROVIDER_ALL_EXHAUSTED: "node16_fallback",
    FailureType.MALFORMED_JSON: "node16_structured_output_repair",
    FailureType.SCHEMA_MISMATCH: "node14_via_node16",
    FailureType.TRUNCATED_OUTPUT: "node16_structured_output_repair",
    FailureType.DUPLICATE_OR_AMBIGUOUS_PAYLOAD: "node16_reject_no_guess",
    FailureType.PLAN_VALIDATION_UNRECOVERABLE: "node16_fallback",
    FailureType.CORRECTION_EXHAUSTED: "node16_fallback",
    FailureType.CORRECTION_OSCILLATION: "node16_fallback",
    FailureType.SCOPE_RECHECK_ALL_REJECTED: "policy_terminal_node15_node16",
    FailureType.SCOPE_RECHECK_PARTIAL_REJECTED: "node16_partial_preservation",
    FailureType.DENSE_RETRIEVAL_FAILURE: "node16_retrieval_degradation",
    FailureType.LEXICAL_RETRIEVAL_FAILURE: "node16_retrieval_degradation",
    FailureType.RERANKER_FAILURE: "node16_retrieval_degradation",
    FailureType.EMPTY_RETRIEVAL_RESULT: "node16_bounded_expansion",
    FailureType.INSUFFICIENT_EVIDENCE: "node16_bounded_expansion_or_disclose",
    FailureType.ENUMERATION_INCOMPLETE: "node16_disclose_incomplete",
    FailureType.TOOL_TRANSIENT_FAILURE: "node16_or_tool_retry",
    FailureType.TOOL_PERMANENT_FAILURE: "node16_partial_or_terminal",
    FailureType.SIDE_EFFECT_UNCERTAIN: "node16_reconciliation",
    FailureType.MODEL_BUDGET_EXCEEDED: "node16_deterministic_or_terminal",
    FailureType.TOKEN_BUDGET_EXCEEDED: "node16_compact_or_terminal",
    FailureType.REQUEST_DEADLINE_EXCEEDED: "node16_partial_or_terminal",
    FailureType.CLIENT_CANCELLED: "node16_abort_cancelled",
    FailureType.STREAM_INTERRUPTED: "node16_stream_recovery",
    FailureType.AUTHORIZATION_DENIED: "policy_terminal_preserve_auth",
    FailureType.SAFETY_BLOCKED: "policy_terminal_preserve_safety",
    FailureType.CLARIFICATION_REQUIRED: "node11_user_clarification",
    FailureType.CONFIRMATION_REQUIRED: "confirmation_gate_preserve",
    FailureType.CACHE_BACKEND_FAILURE: "node16_ignore_optional_backend",
    FailureType.UNKNOWN_PIPELINE_FAILURE: "node16_controlled_terminal",
}


_POLICY_OUTCOME_TYPES = frozenset(
    {
        FailureType.AUTHORIZATION_DENIED,
        FailureType.SAFETY_BLOCKED,
        FailureType.CLARIFICATION_REQUIRED,
        FailureType.CONFIRMATION_REQUIRED,
        FailureType.SCOPE_RECHECK_ALL_REJECTED,
    }
)


def sanitize_diagnostic_text(raw: Any, max_len: int = 240) -> str:
    """Redact secrets, paths, DSNs, tracebacks, control chars, script tags, and prompt-injection payloads."""
    if raw is None:
        return ""
    text = str(raw)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    text = re.sub(r"(?is)<script[^>]*>.*?</script>", "[REDACTED_SCRIPT]", text)
    # Strip multiline stack traces to first informative line
    if "Traceback (most recent call last):" in text:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        text = lines[-1] if lines else "internal_error"
    for pattern, repl in _SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    for inj in _INJECTION_PATTERNS:
        text = inj.sub("[REDACTED_UNTRUSTED_DIRECTIVE]", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 3] + "..."
    return text


def _extract_http_status(exc: BaseException) -> Optional[int]:
    for attr in ("status_code", "http_status", "status"):
        val = getattr(exc, attr, None)
        if isinstance(val, int) and 100 <= val <= 599:
            return val
    resp = getattr(exc, "response", None)
    if resp is not None:
        val = getattr(resp, "status_code", None)
        if isinstance(val, int) and 100 <= val <= 599:
            return val
    msg = str(exc)
    m = re.search(r"\b(400|401|403|404|408|409|422|429|500|502|503|504)\b", msg)
    if m:
        return int(m.group(1))
    return None


def classify_failure(
    exc: Optional[BaseException] = None,
    *,
    stage: str = "unknown",
    explicit_type: Optional[FailureType] = None,
    error_code: Optional[str] = None,
    message: str = "",
    http_status: Optional[int] = None,
    operation_kind: OperationKind = OperationKind.READ_ONLY,
    side_effect_status: SideEffectStatus = SideEffectStatus.NO_SIDE_EFFECT,
) -> Tuple[FailureType, FailureDomain, Retryability, bool]:
    """Classify an exception or structured failure signal into taxonomy + domain + retryability.

    Returns (failure_type, domain, retryability, is_policy_outcome).
    """
    ftype: Optional[FailureType] = explicit_type
    status = http_status if http_status is not None else (
        _extract_http_status(exc) if exc is not None else None
    )
    exc_name = type(exc).__name__ if exc is not None else ""
    combined = f"{exc_name} {error_code or ''} {message} {str(exc) if exc else ''}".lower()

    if ftype is None:
        # 1. Cancellation & Deadlines
        if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt)) or "client_cancelled" in combined or "client disconnected" in combined:
            ftype = FailureType.CLIENT_CANCELLED
        elif "modelbudgetexceeded" in combined or "call limit" in combined or "model_budget" in combined:
            if "time" in combined or "deadline" in combined or "seconds" in combined:
                ftype = FailureType.REQUEST_DEADLINE_EXCEEDED
            else:
                ftype = FailureType.MODEL_BUDGET_EXCEEDED
        elif "contextlengthexceeded" in combined or "aura-ctx-001" in combined or "context_length_exceeded" in combined or "maximum context length" in combined or "prompt is too long" in combined:
            ftype = FailureType.PROVIDER_CONTEXT_OVERFLOW
        elif "token_budget" in combined or "token budget" in combined:
            ftype = FailureType.TOKEN_BUDGET_EXCEEDED
        elif "deadline" in combined and ("exceeded" in combined or "expired" in combined):
            ftype = FailureType.REQUEST_DEADLINE_EXCEEDED

        # 2. Policy / Auth / Clarification / Confirmation
        elif status == 401 or "invalid_api_key" in combined or ("api key" in combined and "invalid" in combined):
            ftype = FailureType.PROVIDER_AUTH_FAILURE
        elif "authorization" in combined or "unauthorized" in combined or "rbac" in combined or "forbidden" in combined or (status == 403 and "ratelimit" not in combined and "quota" not in combined):
            ftype = FailureType.AUTHORIZATION_DENIED
        elif "safety_blocked" in combined or "content_policy" in combined or "safety filter" in combined:
            ftype = FailureType.SAFETY_BLOCKED
        elif "clarification_required" in combined or "needs_clarification" in combined:
            ftype = FailureType.CLARIFICATION_REQUIRED
        elif "confirmation_required" in combined or "pending_confirmation" in combined:
            ftype = FailureType.CONFIRMATION_REQUIRED

        # 3. Uncertain side effects
        elif side_effect_status == SideEffectStatus.DISPATCHED_UNCERTAIN:
            ftype = FailureType.SIDE_EFFECT_UNCERTAIN

        # 4. Cache optional backend
        elif "redis" in combined or "cache" in stage.lower():
            ftype = FailureType.CACHE_BACKEND_FAILURE

        # 5. Structured output / JSON
        elif isinstance(exc, json.JSONDecodeError) or "malformed_json" in combined or "jsondecodeerror" in combined or "invalid json" in combined:
            ftype = FailureType.MALFORMED_JSON
        elif "truncated" in combined and ("json" in combined or "output" in combined):
            ftype = FailureType.TRUNCATED_OUTPUT
        elif "schema_mismatch" in combined or "validationerror" in combined:
            ftype = FailureType.SCHEMA_MISMATCH

        # 6. Provider / Inference failures
        elif "providersratelimited" in combined or "all_providers_exhausted" in combined or "all providers" in combined:
            ftype = FailureType.PROVIDER_ALL_EXHAUSTED
        elif status == 429 or "rate_limit" in combined or "rate limit" in combined or "429" in combined or "quota" in combined or "resource_exhausted" in combined:
            ftype = FailureType.PROVIDER_RATE_LIMIT
        elif status == 401 or "invalid_api_key" in combined or "api key" in combined and "invalid" in combined:
            ftype = FailureType.PROVIDER_AUTH_FAILURE
        elif isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or status in (408, 504) or "timed out" in combined or "timeout" in combined:
            if stage in ("calendar", "campus_pulse", "personal_tools", "tool_execution"):
                if operation_kind != OperationKind.READ_ONLY:
                    ftype = FailureType.SIDE_EFFECT_UNCERTAIN
                else:
                    ftype = FailureType.TOOL_TRANSIENT_FAILURE
            else:
                ftype = FailureType.PROVIDER_TIMEOUT
        elif status in (500, 502, 503) or "service unavailable" in combined or "overloaded" in combined or "connectionerror" in combined or "connection reset" in combined:
            if "dense" in stage.lower() or "qdrant" in combined or "vector" in combined or "embedding" in combined:
                ftype = FailureType.DENSE_RETRIEVAL_FAILURE
            elif "bm25" in combined or "lexical" in stage.lower():
                ftype = FailureType.LEXICAL_RETRIEVAL_FAILURE
            elif "rerank" in stage.lower() or "reranker" in combined:
                ftype = FailureType.RERANKER_FAILURE
            elif stage in ("calendar", "campus_pulse", "personal_tools", "tool_execution"):
                ftype = (
                    FailureType.SIDE_EFFECT_UNCERTAIN
                    if operation_kind != OperationKind.READ_ONLY
                    else FailureType.TOOL_TRANSIENT_FAILURE
                )
            else:
                ftype = FailureType.PROVIDER_UNAVAILABLE

        # 7. Retrieval-specific failures
        elif "qdrant" in combined or "vector" in combined or "dense_retrieval" in combined:
            ftype = FailureType.DENSE_RETRIEVAL_FAILURE
        elif "bm25" in combined or "lexical_retrieval" in combined:
            ftype = FailureType.LEXICAL_RETRIEVAL_FAILURE
        elif "rerank" in combined:
            ftype = FailureType.RERANKER_FAILURE
        elif "empty_retrieval" in combined or "no documents found" in combined:
            ftype = FailureType.EMPTY_RETRIEVAL_RESULT
        elif "insufficient_evidence" in combined:
            ftype = FailureType.INSUFFICIENT_EVIDENCE
        elif "enumeration_incomplete" in combined:
            ftype = FailureType.ENUMERATION_INCOMPLETE

        # 8. Planning / Correction / Scope handoffs
        elif "oscillation" in combined:
            ftype = FailureType.CORRECTION_OSCILLATION
        elif "correction_exhausted" in combined:
            ftype = FailureType.CORRECTION_EXHAUSTED
        elif "plan_validation" in combined:
            ftype = FailureType.PLAN_VALIDATION_UNRECOVERABLE
        elif "stream" in stage.lower() or "stream_interrupted" in combined:
            ftype = FailureType.STREAM_INTERRUPTED
        else:
            ftype = FailureType.UNKNOWN_PIPELINE_FAILURE

    domain = _domain_for_type(ftype)
    retryability = _retryability_for_type(ftype, operation_kind, side_effect_status)
    is_policy = ftype in _POLICY_OUTCOME_TYPES
    return ftype, domain, retryability, is_policy


def _domain_for_type(ftype: FailureType) -> FailureDomain:
    if ftype in _POLICY_OUTCOME_TYPES:
        return FailureDomain.POLICY_OUTCOME
    if ftype in (
        FailureType.SIDE_EFFECT_UNCERTAIN,
        FailureType.STREAM_INTERRUPTED,
    ):
        return FailureDomain.EXECUTION_UNCERTAINTY
    if ftype in (
        FailureType.MODEL_BUDGET_EXCEEDED,
        FailureType.TOKEN_BUDGET_EXCEEDED,
        FailureType.REQUEST_DEADLINE_EXCEEDED,
        FailureType.CLIENT_CANCELLED,
    ):
        return FailureDomain.BUDGET_OR_CANCELLATION
    if ftype in (
        FailureType.MALFORMED_JSON,
        FailureType.SCHEMA_MISMATCH,
        FailureType.TRUNCATED_OUTPUT,
        FailureType.DUPLICATE_OR_AMBIGUOUS_PAYLOAD,
        FailureType.PLAN_VALIDATION_UNRECOVERABLE,
        FailureType.CORRECTION_EXHAUSTED,
        FailureType.CORRECTION_OSCILLATION,
        FailureType.SCOPE_RECHECK_PARTIAL_REJECTED,
        FailureType.EMPTY_RETRIEVAL_RESULT,
        FailureType.INSUFFICIENT_EVIDENCE,
        FailureType.ENUMERATION_INCOMPLETE,
    ):
        return FailureDomain.SEMANTIC
    return FailureDomain.INFRASTRUCTURE


def _retryability_for_type(
    ftype: FailureType,
    operation_kind: OperationKind,
    side_effect_status: SideEffectStatus,
) -> Retryability:
    if ftype == FailureType.SIDE_EFFECT_UNCERTAIN or side_effect_status == SideEffectStatus.DISPATCHED_UNCERTAIN:
        return Retryability.RECONCILE_ONLY
    if operation_kind in (OperationKind.NON_IDEMPOTENT_WRITE, OperationKind.CONFIRMATION_GATED_WRITE):
        if side_effect_status not in (SideEffectStatus.NO_SIDE_EFFECT, SideEffectStatus.NOT_DISPATCHED):
            return Retryability.RECONCILE_ONLY

    if ftype in (
        FailureType.PROVIDER_RATE_LIMIT,
        FailureType.PROVIDER_TIMEOUT,
        FailureType.PROVIDER_UNAVAILABLE,
        FailureType.DENSE_RETRIEVAL_FAILURE,
        FailureType.LEXICAL_RETRIEVAL_FAILURE,
        FailureType.RERANKER_FAILURE,
        FailureType.TOOL_TRANSIENT_FAILURE,
        FailureType.CACHE_BACKEND_FAILURE,
    ):
        return Retryability.TRANSIENT_RETRYABLE

    if ftype in (
        FailureType.PROVIDER_AUTH_FAILURE,
        FailureType.PROVIDER_CONTEXT_OVERFLOW,
        FailureType.PROVIDER_ALL_EXHAUSTED,
        FailureType.MALFORMED_JSON,
        FailureType.SCHEMA_MISMATCH,
        FailureType.TRUNCATED_OUTPUT,
        FailureType.EMPTY_RETRIEVAL_RESULT,
        FailureType.INSUFFICIENT_EVIDENCE,
        FailureType.PLAN_VALIDATION_UNRECOVERABLE,
        FailureType.CORRECTION_EXHAUSTED,
        FailureType.CORRECTION_OSCILLATION,
        FailureType.SCOPE_RECHECK_PARTIAL_REJECTED,
        FailureType.STREAM_INTERRUPTED,
    ):
        return Retryability.CONDITIONALLY_RETRYABLE

    return Retryability.NON_RETRYABLE


def capture_failure(
    *,
    stage: str,
    exc: Optional[BaseException] = None,
    explicit_type: Optional[FailureType] = None,
    error_code: Optional[str] = None,
    message: str = "",
    http_status: Optional[int] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    affected_requirement_ids: Optional[List[str]] = None,
    operation_kind: OperationKind = OperationKind.READ_ONLY,
    side_effect_status: SideEffectStatus = SideEffectStatus.NO_SIDE_EFFECT,
    raw_output_excerpt: Optional[str] = None,
    attempt_index: int = 1,
    prior_providers: Optional[List[str]] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> FailureEvent:
    """Capture and normalize any pipeline exception or failure signal into a FailureEvent."""
    ftype, domain, retryability, is_policy = classify_failure(
        exc,
        stage=stage,
        explicit_type=explicit_type,
        error_code=error_code,
        message=message,
        http_status=http_status,
        operation_kind=operation_kind,
        side_effect_status=side_effect_status,
    )
    resolved_status = http_status if http_status is not None else (
        _extract_http_status(exc) if exc is not None else None
    )
    raw_msg = message or (str(exc) if exc is not None else ftype.value)
    sanitized = sanitize_diagnostic_text(raw_msg)
    safe_excerpt = (
        sanitize_diagnostic_text(raw_output_excerpt, max_len=400)
        if raw_output_excerpt
        else None
    )
    return FailureEvent(
        failure_id=f"fail_{uuid.uuid4().hex[:12]}",
        stage=stage,
        failure_type=ftype,
        domain=domain,
        retryability=retryability,
        sanitized_message=sanitized,
        exception_class=type(exc).__name__ if exc is not None else "",
        http_status=resolved_status,
        provider=provider,
        model=model,
        affected_requirement_ids=list(affected_requirement_ids or []),
        operation_kind=operation_kind,
        side_effect_status=side_effect_status,
        is_policy_outcome=is_policy,
        is_cancelled=(ftype == FailureType.CLIENT_CANCELLED),
        raw_output_excerpt=safe_excerpt,
        attempt_index=attempt_index,
        prior_providers=list(prior_providers or []),
        metadata=dict(metadata or {}),
    )
