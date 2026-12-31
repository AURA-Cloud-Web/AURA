from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import BoundedSemaphore
from typing import Any, Optional

from pipeline.exceptions import ContextLengthExceeded
from pipeline.guardrails.query_guardrail import OFF_TOPIC_RESPONSE, SAFETY_DENIAL_RESPONSE
from pipeline.guardrails.wellness_guardrail import WELLNESS_CONTACT_BLOCK
from pipeline.token_budget import is_context_length_error
from pipeline.latency_tracker import get_tracker_data
from pipeline.query_diagnostics import safe_diagnostics

logger = logging.getLogger(__name__)

# Log rows have their own thread. On the event loop's default pool, which also
# runs the chat workers, a slow database left every question waiting behind log
# writes until its deadline. One thread also leaves most of the small database
# pool to requests, and the backlog is capped so an outage cannot fill memory.
_LOG_BACKLOG = 2000
_log_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aura-log-writes")
_log_slots = BoundedSemaphore(_LOG_BACKLOG)
_next_drop_warning = 0.0

# Known sentinel response strings for classification
_GENERIC_DENIAL = "I'm not able to retrieve that information."
_ACADEMIC_SCOPE = "I don't have your academic programme details on file yet"
_RETRIEVAL_FAILURE = "I could not find specific information about that in the university's knowledge base."
_SOFT_FAILURE = "Sorry, I encountered an error while generating a response"


def classify_query_outcome(
    result: Optional[dict] = None,
    exc: Optional[Exception] = None,
    user_role: Optional[str] = None,
) -> tuple[str, str, Optional[str]]:
    """Determine (status, failure_stage, failure_reason) deterministically.

    Status semantics:
      - 'passed': successfully generated intended answer
      - 'failed': application, pipeline, or access failure
      - 'flagged': intentionally intercepted by safety or wellness guardrail
      - 'fallback': fallback response returned
    """
    if exc is not None:
        exc_str = str(exc)
        if isinstance(exc, ContextLengthExceeded) or is_context_length_error(exc):
            return "failed", "context_length_exceeded", "AURA-CTX-001"
        if any(kw in exc_str.lower() for kw in ["timeout", "timed out", "connection error", "exhausted"]):
            return "failed", "vllm_timeout", "VLLM_TIMEOUT"
        if "RETRIEVAL_EMPTY" in exc_str:
            return "failed", "retrieval_empty", "RETRIEVAL_EMPTY"
        if "GUARDRAIL_BLOCKED" in exc_str:
            return "flagged", "safety_guardrail", "GUARDRAIL_BLOCKED"
        return "failed", "generation_error", type(exc).__name__

    if not result or not isinstance(result, dict):
        return "failed", "generation_error", "EMPTY_RESULT"

    # Direct explicit classification attached to result dict
    if result.get("status") and result.get("failure_stage"):
        return result["status"], result["failure_stage"], result.get("failure_reason")

    answer = (result.get("answer") or "").strip()
    sources = result.get("sources") or []

    if answer.startswith(SAFETY_DENIAL_RESPONSE):
        return "flagged", "safety_guardrail", "UNSAFE_QUERY"

    if answer.startswith(OFF_TOPIC_RESPONSE):
        return "flagged", "safety_guardrail", "OFF_TOPIC"

    if WELLNESS_CONTACT_BLOCK.strip() in answer:
        return "flagged", "wellness_guardrail", "WELLNESS_CRISIS"

    if answer.startswith(_GENERIC_DENIAL):
        if user_role == "guest":
            return "failed", "guest_gate", "GUEST_PERSONAL_ACCESS_DENIED"
        return "failed", "access_denied", "ACCESS_CONTROL_DENIED"

    if answer.startswith(_ACADEMIC_SCOPE):
        return "failed", "academic_scope_missing", "ACADEMIC_SCOPE_UNAVAILABLE"

    if answer.startswith(_RETRIEVAL_FAILURE) or (not sources and not result.get("is_personal_data") and not result.get("is_guardrail") and "could not find specific information" in answer):
        return "failed", "retrieval_empty", "RETRIEVAL_EMPTY"

    if answer.startswith(_SOFT_FAILURE) or "error while generating a response" in answer:
        return "failed", "generation_error", "SOFT_FAILURE_ANSWER"

    if answer.startswith("I'm experiencing a temporary connection issue") or "vllm" in answer.lower():
        return "failed", "vllm_timeout", "VLLM_TIMEOUT"

    return "passed", "none", None


def normalize_sources_for_trace(raw_sources: Optional[list]) -> tuple[list[dict], int]:
    """Extract standard source representation for query trace logs.
    [{"file": ..., "title": ..., "score": ..., "start_line": ..., "end_line": ...}]
    """
    if not raw_sources:
        return [], 0

    clean_sources: list[dict] = []
    for s in raw_sources:
        if isinstance(s, dict):
            file_path = s.get("file") or s.get("url") or s.get("path") or ""
            title = s.get("title")
            score = s.get("score") if s.get("score") is not None else s.get("rerank_score")
            start_line = s.get("start_line") or s.get("startLine")
            end_line = s.get("end_line") or s.get("endLine")
            clean_sources.append({
                "file": str(file_path),
                "title": str(title) if title is not None else None,
                "score": float(score) if isinstance(score, (int, float)) else None,
                "start_line": int(start_line) if isinstance(start_line, (int, str)) and str(start_line).isdigit() else None,
                "end_line": int(end_line) if isinstance(end_line, (int, str)) and str(end_line).isdigit() else None,
                "visibility": s.get("visibility"),
            })
        elif s:
            clean_sources.append({
                "file": str(s),
                "title": None,
                "score": None,
                "start_line": None,
                "end_line": None,
            })

    return clean_sources, len(clean_sources)


def _to_ms(seconds_val: Any) -> Optional[int]:
    if seconds_val is None:
        return None
    try:
        val = float(seconds_val)
        return max(0, int(round(val * 1000.0)))
    except (TypeError, ValueError):
        return None


def record_query_trace_sync(
    query_text: str,
    user_role: str,
    erp_id: Optional[str] = None,
    user_dept: Optional[str] = None,
    query_type: Optional[str] = None,
    status: str = "passed",
    failure_stage: Optional[str] = None,
    failure_reason: Optional[str] = None,
    sources_fetched: Optional[list] = None,
    answer_preview: Optional[str] = None,
    latency_total_ms: Optional[int] = None,
    latency_guardrail_ms: Optional[int] = None,
    latency_retrieval_ms: Optional[int] = None,
    latency_generation_ms: Optional[int] = None,
    is_personal_data: bool = False,
    diagnostics: Optional[dict] = None,
) -> None:
    """Execute raw DB insert synchronously. Catches all exceptions to ensure
    the calling chat request is never disrupted.
    """
    try:
        import db.connection as db_conn
    except Exception as e:
        logger.warning("[query_logger] Could not import db.connection: %s", e)
        return

    try:
        if failure_stage == "wellness_guardrail":
            # Counted, but nobody can see from the log which person needed help.
            is_personal_data, erp_id, user_dept = True, None, None
        private = is_personal_data or query_type in {"PERSONAL", "MIXED"}
        clean_sources, sources_count = normalize_sources_for_trace([] if private else sources_fetched)
        sources_json = json.dumps(clean_sources)

        # Auto-extract timings from ContextVar tracker if not explicitly passed
        tracker_data = get_tracker_data() or {}
        if latency_guardrail_ms is None and "guardrail_time" in tracker_data:
            latency_guardrail_ms = _to_ms(tracker_data["guardrail_time"])
        if latency_retrieval_ms is None and "retrieval_time" in tracker_data:
            latency_retrieval_ms = _to_ms(tracker_data["retrieval_time"])
        if latency_generation_ms is None and "generation_time" in tracker_data:
            latency_generation_ms = _to_ms(tracker_data["generation_time"])
        if latency_total_ms is None and "total_time" in tracker_data:
            latency_total_ms = _to_ms(tracker_data["total_time"])

        # Cap text fields safely to avoid unbounded memory / database bloat
        safe_query = (query_text or "").strip()[:5000]
        safe_answer = (answer_preview or "").strip()[:10000] if answer_preview else None
        safe_failure_reason = (failure_reason or "").strip()[:500] if failure_reason else None
        if private:
            safe_query = "[Personal data — not stored]"
            safe_answer = None
            safe_failure_reason = None

        sql = """
            INSERT INTO query_trace_logs (
                erp_id, user_role, user_dept,
                query_text, query_type, status,
                failure_stage, failure_reason,
                sources_fetched, sources_count,
                answer_preview,
                latency_total_ms, latency_guardrail_ms,
                latency_retrieval_ms, latency_generation_ms,
                is_personal_data, diagnostics
            ) VALUES (
                %s, %s, %s,
                %s, %s, %s,
                %s, %s,
                %s::jsonb, %s,
                %s,
                %s, %s,
                %s, %s,
                %s, %s::jsonb
            )
        """
        params = (
            erp_id,
            user_role or "guest",
            user_dept,
            safe_query,
            query_type or "PUBLIC",
            status,
            failure_stage or "none",
            safe_failure_reason,
            sources_json,
            sources_count,
            safe_answer,
            latency_total_ms,
            latency_guardrail_ms,
            latency_retrieval_ms,
            latency_generation_ms,
            bool(private),
            json.dumps(safe_diagnostics(diagnostics)),
        )

        db_conn.execute(sql, params)
    except Exception as exc:
        # Non-blocking: log warning only, never raise
        logger.warning("[query_logger] Failed to write query trace log: %s", exc)


def submit_log_write(write) -> None:
    """Queue one log insert, or drop it when the backlog is full."""
    global _next_drop_warning
    if not _log_slots.acquire(blocking=False):
        now = time.monotonic()
        if now >= _next_drop_warning:
            _next_drop_warning = now + 60
            logger.warning("[query_logger] Log backlog is full; dropping log rows.")
        return

    def run():
        try:
            write()
        finally:
            _log_slots.release()

    try:
        asyncio.get_running_loop().run_in_executor(_log_executor, run)
    except RuntimeError:
        _log_executor.submit(run)


def record_query_trace_async(
    query_text: str,
    user_role: str,
    erp_id: Optional[str] = None,
    user_dept: Optional[str] = None,
    query_type: Optional[str] = None,
    status: str = "passed",
    failure_stage: Optional[str] = None,
    failure_reason: Optional[str] = None,
    sources_fetched: Optional[list] = None,
    answer_preview: Optional[str] = None,
    latency_total_ms: Optional[int] = None,
    latency_guardrail_ms: Optional[int] = None,
    latency_retrieval_ms: Optional[int] = None,
    latency_generation_ms: Optional[int] = None,
    is_personal_data: bool = False,
    diagnostics: Optional[dict] = None,
) -> None:
    """Non-blocking asynchronous query trace dispatch."""
    snapshot = safe_diagnostics(diagnostics)
    # Read the request's stage timings here. The executor thread below does
    # not inherit the request context, so it would find no timings and the
    # trace would show 0 ms for guardrail, retrieval and generation.
    tracker_data = get_tracker_data() or {}
    if latency_guardrail_ms is None and "guardrail_time" in tracker_data:
        latency_guardrail_ms = _to_ms(tracker_data["guardrail_time"])
    if latency_retrieval_ms is None and "retrieval_time" in tracker_data:
        latency_retrieval_ms = _to_ms(tracker_data["retrieval_time"])
    if latency_generation_ms is None and "generation_time" in tracker_data:
        latency_generation_ms = _to_ms(tracker_data["generation_time"])

    def _worker():
        record_query_trace_sync(
            query_text=query_text,
            user_role=user_role,
            erp_id=erp_id,
            user_dept=user_dept,
            query_type=query_type,
            status=status,
            failure_stage=failure_stage,
            failure_reason=failure_reason,
            sources_fetched=sources_fetched,
            answer_preview=answer_preview,
            latency_total_ms=latency_total_ms,
            latency_guardrail_ms=latency_guardrail_ms,
            latency_retrieval_ms=latency_retrieval_ms,
            latency_generation_ms=latency_generation_ms,
            is_personal_data=is_personal_data,
            diagnostics=snapshot,
        )

    submit_log_write(_worker)
