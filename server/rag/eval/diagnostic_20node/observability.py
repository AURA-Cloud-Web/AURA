"""Test-only non-invasive observability, span tracing, and secret redaction."""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


_SECRET_PATTERNS = [
    re.compile(r"(AIza[0-9A-Za-z\-_]{20,})"),
    re.compile(r"(gsk_[0-9A-Za-z]{20,})"),
    re.compile(r"(sk-[0-9A-Za-z\-_]{20,})"),
    re.compile(r"(Bearer\s+[A-Za-z0-9\-._~+/]+=*)", re.IGNORECASE),
    re.compile(r"(redis://[^@\s]+@[^\s]+)", re.IGNORECASE),
    re.compile(r"(postgres(?:ql)?://[^@\s]+@[^\s]+)", re.IGNORECASE),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
]

_SENSITIVE_KEY_SUBSTRINGS = (
    "api_key",
    "apikey",
    "secret",
    "password",
    "passwd",
    "token",
    "authorization",
    "credential",
    "private_key",
)


# The frozen dataset and test ID retain the synthetic input. Trace exports
# need neither free-form conversation text nor identity identifiers.
_PRIVATE_TRACE_FIELDS = {
    "query", "raw_query", "input_query", "original_query", "normalized_query",
    "standalone_query", "rewritten_query", "model_text", "history", "summary",
    "user_id", "erp_id", "student_id", "email", "phone", "phone_number",
}
_TOKEN_COUNTER_FIELDS = {
    "input_tokens", "output_tokens", "total_tokens", "prompt_tokens", "completion_tokens",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sanitize_value(value: Any, *, max_str_len: int = 1200, depth: int = 0) -> Any:
    """Recursively redact secrets/tokens and convert objects to JSON-safe structures."""
    if depth > 6:
        return "<truncated_depth>"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        out = value
        for pat in _SECRET_PATTERNS:
            out = pat.sub("[REDACTED]", out)
        if len(out) > max_str_len:
            out = out[:max_str_len] + f"...<truncated:{len(value)}>"
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        if len(items) > 50:
            return [sanitize_value(v, max_str_len=max_str_len, depth=depth + 1) for v in items[:50]] + [
                f"<truncated_items:{len(items)}>"
            ]
        return [sanitize_value(v, max_str_len=max_str_len, depth=depth + 1) for v in items]
    if isinstance(value, dict):
        result: Dict[str, Any] = {}
        for k, v in list(value.items())[:80]:
            ks = str(k)
            if ks in _TOKEN_COUNTER_FIELDS and (v is None or isinstance(v, int)):
                result[ks] = v
            elif ks.lower() in _PRIVATE_TRACE_FIELDS or any(s in ks.lower() for s in _SENSITIVE_KEY_SUBSTRINGS):
                result[ks] = "[REDACTED]"
            else:
                result[ks] = sanitize_value(v, max_str_len=max_str_len, depth=depth + 1)
        return result
    if hasattr(value, "model_dump"):
        try:
            return sanitize_value(value.model_dump(mode="json"), max_str_len=max_str_len, depth=depth + 1)
        except Exception:
            pass
    if hasattr(value, "to_dict"):
        try:
            return sanitize_value(value.to_dict(), max_str_len=max_str_len, depth=depth + 1)
        except Exception:
            pass
    if hasattr(value, "__dataclass_fields__"):
        return sanitize_value(
            {k: getattr(value, k, None) for k in value.__dataclass_fields__},
            max_str_len=max_str_len,
            depth=depth + 1,
        )
    if hasattr(value, "value"):
        return sanitize_value(value.value, max_str_len=max_str_len, depth=depth + 1)
    return sanitize_value(repr(value), max_str_len=max_str_len, depth=depth + 1)


@dataclass
class SpanRecord:
    run_id: str
    test_id: str
    conversation_id: str
    trace_id: str
    span_id: str
    parent_span_id: Optional[str]
    node_id: str
    execution_sequence: int
    attempt_number: int
    mode: str
    start_timestamp: str
    end_timestamp: str
    duration_ms: float
    status: str  # PASSED | FAILED | ERROR | SKIPPED | BLOCKED
    inputs: Dict[str, Any] = field(default_factory=dict)
    outputs: Dict[str, Any] = field(default_factory=dict)
    assertions: List[Dict[str, Any]] = field(default_factory=list)
    exception: Optional[Dict[str, Any]] = None
    llm_metrics: Dict[str, Any] = field(
        default_factory=lambda: {
            "llm_called": False,
            "llm_call_count": 0,
            "model": None,
            "input_tokens": None,
            "output_tokens": None,
            "live_llm": False,
        }
    )
    cache_metrics: Dict[str, Any] = field(
        default_factory=lambda: {
            "cache_lookup": False,
            "cache_hit": None,
            "cache_layer": None,
        }
    )
    skipped_reason: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "test_id": self.test_id,
            "conversation_id": self.conversation_id,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "node_id": self.node_id,
            "execution_sequence": self.execution_sequence,
            "attempt_number": self.attempt_number,
            "mode": self.mode,
            "start_timestamp": self.start_timestamp,
            "end_timestamp": self.end_timestamp,
            "duration_ms": round(self.duration_ms, 4),
            "status": self.status,
            "inputs": sanitize_value(self.inputs),
            "outputs": sanitize_value(self.outputs),
            "assertions": sanitize_value(self.assertions),
            "exception": sanitize_value(self.exception),
            "llm_metrics": sanitize_value(self.llm_metrics),
            "cache_metrics": sanitize_value(self.cache_metrics),
            "skipped_reason": self.skipped_reason,
            "metadata": sanitize_value(self.metadata),
        }


class TraceRecorder:
    """Collects spans for a single test execution."""

    def __init__(self, run_id: str, test_id: str, mode: str, conversation_id: Optional[str] = None) -> None:
        self.run_id = run_id
        self.test_id = test_id
        self.mode = mode
        self.conversation_id = conversation_id or f"conv-{test_id}"
        self.trace_id = uuid.uuid4().hex
        self.spans: List[SpanRecord] = []
        self._seq = 0
        self.start_timestamp = utc_now_iso()
        self._t0 = time.perf_counter()

    def record_span(
        self,
        *,
        node_id: str,
        status: str,
        duration_ms: float,
        inputs: Dict[str, Any],
        outputs: Dict[str, Any],
        assertions: List[Dict[str, Any]],
        parent_span_id: Optional[str] = None,
        attempt_number: int = 1,
        exception: Optional[Dict[str, Any]] = None,
        llm_metrics: Optional[Dict[str, Any]] = None,
        cache_metrics: Optional[Dict[str, Any]] = None,
        skipped_reason: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        start_ts: Optional[str] = None,
        end_ts: Optional[str] = None,
    ) -> SpanRecord:
        self._seq += 1
        now = utc_now_iso()
        span = SpanRecord(
            run_id=self.run_id,
            test_id=self.test_id,
            conversation_id=self.conversation_id,
            trace_id=self.trace_id,
            span_id=uuid.uuid4().hex[:16],
            parent_span_id=parent_span_id,
            node_id=node_id,
            execution_sequence=self._seq,
            attempt_number=attempt_number,
            mode=self.mode,
            start_timestamp=start_ts or now,
            end_timestamp=end_ts or now,
            duration_ms=duration_ms,
            status=status,
            inputs=inputs,
            outputs=outputs,
            assertions=assertions,
            exception=exception,
            llm_metrics=llm_metrics
            or {
                "llm_called": False,
                "llm_call_count": 0,
                "model": None,
                "input_tokens": None,
                "output_tokens": None,
                "live_llm": False,
            },
            cache_metrics=cache_metrics
            or {
                "cache_lookup": False,
                "cache_hit": None,
                "cache_layer": None,
            },
            skipped_reason=skipped_reason,
            metadata=metadata or {},
        )
        self.spans.append(span)
        return span

    def build_trace_document(
        self,
        *,
        node_id: str,
        category: str,
        overall_status: str,
        attribution: Optional[Dict[str, Any]] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        total_ms = (time.perf_counter() - self._t0) * 1000.0
        return {
            "schema_version": "1.0.0",
            "run_id": self.run_id,
            "test_id": self.test_id,
            "node_id": node_id,
            "category": category,
            "mode": self.mode,
            "conversation_id": self.conversation_id,
            "trace_id": self.trace_id,
            "start_timestamp": self.start_timestamp,
            "end_timestamp": utc_now_iso(),
            "total_duration_ms": round(total_ms, 4),
            "overall_status": overall_status,
            "attribution": sanitize_value(attribution),
            "spans": [s.to_dict() for s in self.spans],
            "extra": sanitize_value(extra or {}),
        }
