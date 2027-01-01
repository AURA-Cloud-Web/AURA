# POST /chat — quota-gated AURA ask via threadpool.
# POST /chat/stream — same pipeline, answer deltas streamed over SSE.
import asyncio
import dataclasses
import json
import logging
import os
import time
from threading import BoundedSemaphore, Event

import anyio
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse

from api.auth import Identity, require_identity
from api.observability import chat_admission
from api.request_context import AcademicScopeResolver, RequestContext
from api.deps import (
    chat_queue_lock,
    CHAT_QUEUE_WAIT_TIMEOUT,
    CHAT_RETRY_AFTER_SECONDS,
    get_aura,
)
from api.schemas import ChatRequest
from pipeline import feature_switches
from pipeline.exceptions import ContextLengthExceeded, RAGPipelineError
from pipeline.generation.answer_generator import name_given_by_user
from pipeline.memory.conversation_memory import get_conversation_memory, _truncate_tokens
from pipeline.memory.user_memory import get_user_memory_store
from pipeline.memory.history_hygiene import is_failed_reply, is_unverified_reply, session_tool_history
from pipeline.memory.response_cache import get_response_cache
from pipeline.caching.public_response import PublicCacheUnavailable, PublicResponseTurn
from pipeline.campus_pulse import author as pulse_author, nodes as pulse
from pipeline.memory.cache_scope import shared_cache_scope
from pipeline.query_diagnostics import QueryDiagnostics, collect_diagnostics
from pipeline.llm_context import UserLLMKeys, bind_user_keys, own_key_count, reset_user_keys
from pipeline.guardrails.wellness_guardrail import crisis_reply, with_support_line
from pipeline.model_call_budget import (
    BUSY_MESSAGE, CHAT_DEADLINE_SECONDS, budget_snapshot, chat_call_limit, check_client_connected,
    model_call_budget, remaining_seconds,
)
from pipeline.performance.profiling import current_trace, profile_http, track
from pipeline.rate_limiter import (
    CONTRIBUTION_LIMIT_DETAIL, CONTRIBUTION_PREFIX, GUEST_SOURCE_PREFIX, QuotaExceeded, daily_limit, own_key_ceiling,
    peek_remaining, question_reservation, _day_start,
)
from pipeline.user_llm_keys import load_keys
from pipeline.limit_errors import ProviderLimitInfo, classify_provider_error
from pipeline.token_budget import is_context_length_error
from pipeline.query_logger import record_query_trace_async, classify_query_outcome
from access_control import resolve_effective_role

router = APIRouter(tags=["chat"])
STREAM_HEARTBEAT_SECONDS = 10.0
_scope_resolver = AcademicScopeResolver()
logger = logging.getLogger(__name__)


def _is_shared_cache_request(body: ChatRequest, identity: Identity, request_context=None) -> bool:
    return shared_cache_scope(body, identity, request_context) is not None


def _env_int(name: str, default: int) -> int:
    try:
        return int((os.getenv(name) or "").strip() or default)
    except (TypeError, ValueError):
        return default


CONTEXT_LENGTH_DETAIL = (
    "This conversation is too long for AURA's context window. "
    "Try a shorter question or start a new chat."
)

PIPELINE_ERROR_DETAIL = (
    "AURA could not complete that request — please try again in a few moments."
)


def _pipeline_error_response(
    exc: Exception,
    notice: str = "",
    limit_info: ProviderLimitInfo | None = None,
    identity: Identity | None = None,
) -> JSONResponse:
    action = _error_action(limit_info, identity) if limit_info else None
    extra = _limit_sse_fields(limit_info, identity)
    if is_context_length_error(exc) or (limit_info and limit_info.limit_kind == "context_length"):
        logger.error(
            "chat_pipeline_error code=AURA-CTX-001 status=413 exc_type=%s: %s",
            type(exc).__name__,
            exc,
        )
        detail = limit_info.reason if (limit_info and limit_info.reason) else CONTEXT_LENGTH_DETAIL
        return JSONResponse(
            status_code=413,
            content={"detail": detail, "code": "AURA-CTX-001", **extra},
            headers={"Cache-Control": "no-store"},
        )

    logger.error(
        "chat_pipeline_error code=RAG_PIPELINE_ERROR status=503 exc_type=%s: %s",
        type(exc).__name__,
        exc,
        exc_info=exc,
    )
    detail = (limit_info.reason if (limit_info and limit_info.reason) else PIPELINE_ERROR_DETAIL) + notice
    return JSONResponse(
        status_code=503,
        content={
            "detail": detail,
            "code": "RAG_PIPELINE_ERROR",
            "retryAfter": CHAT_RETRY_AFTER_SECONDS,
            **({"action": action} if action else {}),
            **extra,
        },
        headers={
            "Retry-After": str(CHAT_RETRY_AFTER_SECONDS),
            "Cache-Control": "no-store",
        },
    )


async def _acquire_chat_slot(deadline=None) -> None:
    timeout = CHAT_QUEUE_WAIT_TIMEOUT
    if deadline is not None:
        timeout = min(timeout, deadline - time.monotonic())
        if timeout <= 0:
            raise HTTPException(504, "AURA reached its time limit. Please try again.")
    try:
        ticket = chat_admission.enter(max(1, _env_int("AURA_CHAT_MAX_WAITERS", 32)))
        if ticket is None:
            raise asyncio.TimeoutError
        try:
            with track("chat_admission_queue"):
                await asyncio.wait_for(chat_queue_lock.acquire(), timeout=timeout)
        finally:
            chat_admission.leave(ticket)
    except asyncio.TimeoutError:
        if deadline is not None and time.monotonic() >= deadline:
            raise HTTPException(504, "AURA reached its time limit. Please try again.") from None
        raise HTTPException(
            status_code=503,
            detail=BUSY_MESSAGE,
            # The site tells a full queue from a fault by the second header.
            headers={"Retry-After": str(CHAT_RETRY_AFTER_SECONDS), "X-Aura-Shed-By": "backend"},
        ) from None


@asynccontextmanager
async def _chat_slot():
    await _acquire_chat_slot()
    try:
        yield
    finally:
        chat_queue_lock.release()


def _observe_task_result(task):
    if not task.cancelled():
        task.exception()


def _worker_done(task):
    chat_queue_lock.release()
    _observe_task_result(task)


async def _quota_io(lock, operation, *args):
    # Reserve, settle and refund share a lock. Shield the operation so an
    # interrupted caller cannot refund before its pending reserve finishes.
    async def perform():
        async with lock:
            return await run_in_threadpool(operation, *args)

    task = asyncio.create_task(perform())
    task.add_done_callback(_observe_task_result)
    return await asyncio.shield(task)


def _finish_quota(reservation, successful, contributor=None, diagnostics=None):
    if contributor:
        reservation.contribute(contributor)
    return reservation.finish(successful, _model_used(diagnostics))


def _model_used(diagnostics) -> bool:
    return diagnostics is not None and diagnostics.model_was_used()


def _refund_quota(reservation, diagnostics):
    reservation.refund(_model_used(diagnostics))


def _contributor(result, identity, quota_key):
    """Who wrote a Campus Pulse post in this turn, which is not one of their questions."""
    if identity.role == "student" and isinstance(result, dict) and result.get("pulse_contribution"):
        return pulse_author(identity) or quota_key
    return None


async def _start_worker(fn, reservation, quota_lock, identity, user_keys, deadline, *args,
                        diagnostics=None, cancelled=None):
    await _acquire_chat_slot(deadline)
    try:
        remaining = await _quota_io(quota_lock, _reserve_question, reservation, identity, bool(user_keys))
        trace = current_trace()

        def run_worker():
            try:
                return fn(*args)
            finally:
                if trace is not None:
                    trace.resources = budget_snapshot()

        with model_call_budget(chat_call_limit(), deadline, cancelled), collect_diagnostics(diagnostics):
            task = asyncio.create_task(asyncio.to_thread(run_worker))
        task.add_done_callback(_worker_done)
        return task, remaining
    except BaseException:
        try:
            await _quota_io(quota_lock, reservation.refund)
        finally:
            chat_queue_lock.release()
        raise


def _resolve_request(body: ChatRequest, identity: Identity, req: Request):
    if identity.role == "guest" and not feature_switches.is_on("guest_chat"):
        raise feature_switches.paused("guest_chat")
    # No fixed truncation: ConversationMemory.prepare() budgets the full tail
    # against the model window and folds the overflow into the summary. Pydantic
    # already caps history at 20 turns (schemas.ChatRequest).
    history = [t.model_dump() for t in (body.history or [])]
    profile = body.resolved_profile()
    display_profile = profile.model_dump(exclude_none=True) if profile else None

    quota_key = identity.erp_id if identity.role == "guest" else identity.email or identity.erp_id
    user_keys = None if identity.role == "guest" else load_keys(identity.erp_id)
    if user_keys is not None and user_keys.load_failed and not user_keys:
        raise HTTPException(503, "AURA could not load your saved API keys. Please retry or update them in Settings.",
                            headers={"X-Error-Code": "KEY_LOAD_FAILED"})
    quota_limit = daily_limit(identity.role, own_key_count(user_keys))

    try:
        effective_role = resolve_effective_role(identity)
    except Exception as exc:
        logger.warning("Effective role resolution failed for %s: %s", identity.erp_id, exc)
        effective_role = identity.role

    try:
        request_context = _scope_resolver.resolve(identity, effective_role)
    except Exception as exc:
        logger.warning("Request context resolution failed for %s: %s", identity.erp_id, exc)
        request_context = RequestContext(
            identity=identity,
            effective_role=effective_role,
            academic_scope=None,
        )
    try:
        request_context = pulse.request_context(request_context, body.question, body.threadId, history)
    except Exception as exc:
        raise HTTPException(503, "Campus Pulse could not check your pending draft. Please retry.") from exc
    return history, display_profile, request_context, quota_key, quota_limit, user_keys


async def _prepare_request(body, identity, req, deadline):
    def resolve():
        resolved = _resolve_request(body, identity, req)
        scope = (
            None
            if getattr(body, "calendarAction", None) is not None
            else shared_cache_scope(body, identity, resolved[2])
        )
        return resolved, scope

    try:
        return await asyncio.wait_for(run_in_threadpool(resolve), max(0, deadline - time.monotonic()))
    except asyncio.TimeoutError as exc:
        raise HTTPException(504, "AURA reached its time limit. Please try again.") from exc


async def _lookup_response_cache(body, identity, scope, deadline):
    if scope is None:
        return None, None, None

    async def lookup():
        node18 = await run_in_threadpool(
            PublicResponseTurn.prepare, body.question, role=identity.role, scope=scope,
        )
        if node18 is not None:
            return None, node18, await node18.lookup()
        cache = get_response_cache()
        if cache is None:
            return None, None, None
        options = {"scope": scope} if scope else {}
        return cache, None, await run_in_threadpool(cache.get, body.question, **options)

    try:
        with track("response_cache_lookup"):
            return await asyncio.wait_for(lookup(), timeout=max(0, deadline - time.monotonic()))
    except (TimeoutError, PublicCacheUnavailable):
        return None, None, None


async def _store_response_cache(cache, node18, question, scope, result, payload, deadline, diagnostics=None):
    if result.get("pulse_category"):
        return
    eligibility = result.get("cache_eligibility")
    if eligibility == "do_not_cache" or (isinstance(eligibility, dict) and eligibility.get("eligible") is False):
        return

    async def store():
        if node18 is not None:
            await node18.store(result, payload)
        elif cache is not None:
            options = {"scope": scope} if scope else {}
            if diagnostics and any(step.startswith("retrieval.") for step in diagnostics.snapshot()["degraded"]):
                options["today_only"] = True  # part of the search was down, so try again tomorrow
            await run_in_threadpool(cache.set, question, payload, **options)

    if cache is not None or node18 is not None:
        try:
            with track("response_cache_store"):
                await asyncio.wait_for(store(), timeout=max(0, deadline - time.monotonic()))
        except TimeoutError:
            pass


def _chat_reservation(key, identity, user_keys, ctx):
    reservation = question_reservation(key, identity.role, own_key_count(user_keys), identity.guest_source)
    if ctx and (ctx.pulse_draft_id or (ctx.pulse_write_only and identity.role == "student")):
        if ctx.pulse_draft_id:
            # Publishing or discarding a draft calls no model.
            reservation.waive_identity()
            reservation.buckets.clear()
        else:
            reservation.contribute(pulse_author(identity) or key)
    return reservation


def _reserve_question(reservation, identity, has_own_key):
    try:
        return reservation.reserve()
    except QuotaExceeded as exc:
        now = time.time()
        seconds_to_reset = max(1, int(_day_start(now) + 86400 - now))
        if exc.bucket.startswith(CONTRIBUTION_PREFIX):
            raise HTTPException(429, CONTRIBUTION_LIMIT_DETAIL.format(limit=exc.limit),
                                headers={"Retry-After": str(seconds_to_reset), "X-Quota-Scope": "identity"}) from exc
        detail = f"Question limit reached ({exc.limit}/day)."
        if exc.platform:
            detail = f"AURA has reached its shared daily limit ({exc.limit}/day)."
        if exc.bucket.startswith(GUEST_SOURCE_PREFIX):
            detail = "Guests on your network have used their questions for today."
        if not has_own_key:
            detail += (
                " Sign in and add your own Gemini or Groq API key in Settings to ask more."
                if identity.role == "guest"
                else " Add your own Gemini or Groq API key in Settings to ask more."
            )
        elif exc.limit < own_key_ceiling():
            detail += " Each extra API key you add in Settings raises this limit."
        raise HTTPException(
            status_code=429,
            detail=detail,
            headers={"Retry-After": str(seconds_to_reset), "X-Quota-Scope": "platform" if exc.platform else "identity"},
        ) from exc


def _unclassified_is_private(identity: Identity) -> bool:
    # A failed or timed-out turn has no classification, and a signed-in
    # user's question may be personal, so its text is not stored.
    return identity.role != "guest"


def _successful_answer(result, role):
    if not isinstance(result, dict):
        return False
    answer = result.get("answer")
    return (
        isinstance(answer, str) and bool(answer.strip())
        and "error" not in result and result.get("status", "passed") == "passed"
        and not is_failed_reply(answer)
        and classify_query_outcome(result=result, user_role=role)[0] == "passed"
    )


def _groq_limit_message(detail):
    owner = "Your Groq key" if detail.source == "user" else "AURA’s shared Groq key"
    cap = f" of {detail.limit:,}" if detail.limit else ""
    if detail.status_code is None and detail.limit_kind == "tpm_request_too_large":
        return f"This request would exceed the Groq tokens-per-minute (TPM) limit{cap}."
    return f"{owner} reached its tokens-per-minute (TPM) limit{cap}."


def _answer_failure_reason(diagnostics, provider=None):
    """Explain only observed answer attempts, without exposing SDK error bodies."""
    attempts = (diagnostics.snapshot() if diagnostics else {}).get("attempts", [])
    messages = []
    for item in attempts:
        name = item["provider"]
        if item["tier"] != "answer" or name not in ("gemini", "groq") or (provider and name != provider):
            continue
        outcome = item["outcome"]
        if outcome in ("completed", "truncated", "stream_opened"):
            messages.clear()
            continue
        if outcome == "connection_or_client_error":
            message = f"{name.title()} could not connect or complete its request."
        elif outcome in ("http_500", "http_502", "http_503", "http_504", "http_408"):
            message = f"{name.title()} reported a temporary service error ({outcome[-3:]})."
        elif outcome == "http_429":
            message = f"{name.title()} reached a rate limit."
        else:
            continue
        if message not in messages:
            messages.append(message)
    return " ".join(messages)


def _resolve_limit_info(exc, user_keys, diagnostics=None) -> ProviderLimitInfo | None:
    detail = _provider_limit_info(exc, user_keys, diagnostics)
    if not detail or not detail.groq_tpm:
        return detail
    reason = _groq_limit_message(detail)
    if detail.requested:
        reason += f" This request needs about {detail.requested:,} tokens."
    if detail.used:
        reason += f" Tokens already used this minute: {detail.used:,}."
    if detail.limit_kind == "tpm":
        import math
        from pipeline.limit_errors import retry_after_seconds
        delay = retry_after_seconds(detail.retry_after)
        wait = f"{math.ceil(delay)} seconds" if delay else "about a minute"
        reason += f" Please ask again in {wait} when the TPM window resets."
        return dataclasses.replace(detail, category="token_limit", reason=reason)
    attempts = diagnostics.snapshot().get("attempts", []) if diagnostics else []
    outcomes = [item["outcome"] for item in attempts
                if item["provider"] == "gemini" and item["tier"] == "answer"]
    if outcomes or (user_keys and user_keys.keys_for("gemini")):
        gemini = (getattr(user_keys, "limit_details", None) or {}).get("gemini")
        if gemini and gemini.category == "auth_rejected":
            return gemini
        reason += " " + (_answer_failure_reason(diagnostics, "gemini") or "Gemini could not complete this request.")
        reason += " Please retry shortly or ask a shorter question."
        return dataclasses.replace(detail, category="token_limit", reason=reason)
    else:
        reason += " Add a Gemini API key in Settings → API keys, then retry your question."
    return dataclasses.replace(detail, category="key_limit", reason=reason)


def _answer_feedback(user_keys, diagnostics, limit_info):
    """Keep successful fallback notices out of cached answers and error actions."""
    if "provider.groq.tpm_to_gemini" in diagnostics.snapshot()["degraded"]:
        groq = (getattr(user_keys, "limit_details", None) or {}).get("groq") or limit_info
        reason = _groq_limit_message(groq) if groq and groq.groq_tpm else "Groq reached its TPM limit."
        gemini = "your Gemini key" if user_keys else "Gemini"
        notice = f"\n\n> {reason} AURA used {gemini} for this response."
        if limit_info and limit_info.groq_tpm:
            limit_info = None
        return notice + _key_notice(user_keys, skip_provider_reason=groq), limit_info
    if limit_info and limit_info.groq_tpm and not (user_keys and user_keys.keys_for("gemini")):
        return f"\n\n> {limit_info.reason}" + _key_notice(user_keys, skip_provider_reason=limit_info), limit_info
    return _key_notice(user_keys), limit_info


def _provider_limit_info(
    exc: BaseException | None,
    user_keys: "UserLLMKeys | None",
    diagnostics: QueryDiagnostics | None = None,
) -> ProviderLimitInfo | None:
    if diagnostics is not None:
        recorded = diagnostics.last_limit()
        if isinstance(recorded, ProviderLimitInfo):
            return recorded
    if exc is not None:
        classified = classify_provider_error(exc)
        if classified is not None:
            return classified
    if user_keys is not None:
        details = getattr(user_keys, "limit_details", None) or {}
        if details:
            for item in details.values():
                if isinstance(item, ProviderLimitInfo) and item.needs_key_action:
                    return item
            for item in details.values():
                if isinstance(item, ProviderLimitInfo):
                    return item
        rejected = list(getattr(user_keys, "rejected", None) or [])
        if rejected:
            names = " and ".join(p.capitalize() for p in rejected)
            return ProviderLimitInfo(
                category="auth_rejected",
                limit_kind="auth_rejected",
                provider=rejected[0],
                source="user",
                reason=(
                    f"Your saved {names} API key was rejected by the provider. "
                    "Update it in Settings \u2192 API keys."
                ),
            )
        limited = list(getattr(user_keys, "rate_limited", None) or [])
        if limited:
            names = " and ".join(p.capitalize() for p in limited)
            return ProviderLimitInfo(
                category="key_limit",
                limit_kind="rate_limit",
                provider=limited[0],
                source="user",
                reason=(
                    f"Your {names} key reached its provider rate limit. "
                    "Try later or add another provider in Settings."
                ),
            )
        if user_keys.load_failed:
            return ProviderLimitInfo(
                category="auth_rejected",
                limit_kind="load_failed",
                source="user",
                reason="A saved API key could not be read. Update it in Settings.",
            )
    return None


def _error_action(limit_info: ProviderLimitInfo | None, identity: Identity | None) -> str | None:
    if limit_info is None or not limit_info.needs_key_action:
        return None
    if identity is not None and identity.role == "guest":
        return "sign_in"
    return "add_api_key"


def _limit_sse_fields(limit_info: ProviderLimitInfo | None, identity: Identity | None) -> dict:
    if limit_info is None:
        return {}
    payload: dict = {
        "limitType": limit_info.category,
        "limitKind": limit_info.limit_kind,
        "reason": limit_info.reason,
    }
    if action := _error_action(limit_info, identity):
        payload["action"] = action
    return payload


def _key_notice(user_keys: "UserLLMKeys | None", *, skip_provider_reason: ProviderLimitInfo | None = None) -> str:
    """One-line pointer when the caller's own key was rejected or rate-limited
    during this request. Empty when nothing went wrong."""
    rejected = list(getattr(user_keys, "rejected", None) or [])
    notices = []
    if user_keys is not None and user_keys.load_failed:
        if not (skip_provider_reason and skip_provider_reason.limit_kind == "load_failed"):
            notices.append("A saved API key could not be read. Update it in Settings.")
    limited = list(getattr(user_keys, "rate_limited", None) or [])
    limit_details = getattr(user_keys, "limit_details", None) or {}
    unmatched_limited = []
    for provider in limited:
        detail = limit_details.get(provider)
        if isinstance(detail, ProviderLimitInfo):
            if skip_provider_reason is detail or (
                skip_provider_reason is not None and skip_provider_reason.provider == provider
            ):
                continue
            if detail.reason and detail.reason not in notices:
                notices.append(detail.reason)
        else:
            if skip_provider_reason is not None and skip_provider_reason.provider == provider:
                continue
            unmatched_limited.append(provider)
    if unmatched_limited:
        names = " and ".join(p.capitalize() for p in unmatched_limited)
        notices.append(f"Your {names} key reached its provider rate limit. Try later or add another provider in Settings.")
    remaining_rejected = [
        p for p in rejected
        if not (skip_provider_reason is not None and skip_provider_reason.provider == p and skip_provider_reason.category == "auth_rejected")
    ]
    if not remaining_rejected:
        return "".join(f"\n\n> {notice}" for notice in notices)
    names = " and ".join(p.capitalize() for p in remaining_rejected)
    return "".join(f"\n\n> {notice}" for notice in notices) + (
        f"\n\n> Your saved {names} API key was rejected by the provider. "
        "Update it in Settings \u2192 API keys."
    )


def _conversation_capture(thread_summary: str, history: "list[dict]", question: str) -> str:
    """A compact, embeddable memory of THIS conversation for the per-user store.

    Prefers the LLM thread digest when the conversation has compacted; otherwise
    records the user's actual questions so even a short chat that never compacts
    still leaves a durable, retrievable trace. No extra LLM call — the digest is
    reused when present and the short-thread path is purely extractive."""
    thread_summary = (thread_summary or "").strip()
    questions = [
        (t.get("content") or "").strip()
        for t in (history or [])
        if t.get("role") == "user" and (t.get("content") or "").strip()
    ]
    q = (question or "").strip()
    if q:
        questions.append(q)

    if thread_summary:
        base = thread_summary
        if questions:
            base = f"{thread_summary}\nLatest question: {questions[-1]}"
    elif questions:
        base = "Questions asked: " + " | ".join(questions[-6:])
    else:
        return ""
    return _truncate_tokens(base, _env_int("AURA_CONVERSATION_CAPTURE_TOKENS", 200))


def _summary_for_generation(user_memory: str, thread_summary: str) -> str:
    conversation_memory = get_conversation_memory()
    thread_summary = _truncate_tokens(thread_summary or "", conversation_memory.summary_max_tokens)
    user_memory_tokens = _env_int("AURA_USER_MEMORY_TOKENS", 400)

    parts = []
    if user_memory and _inject_user_memory():
        user_memory = _truncate_tokens(user_memory, user_memory_tokens)
        if user_memory:
            parts.append("Persistent User Memory\n" + user_memory)
    if thread_summary:
        parts.append("Current Thread Summary\n" + thread_summary)
    return "\n\n".join(parts)


def _inject_user_memory() -> bool:
    return os.getenv("AURA_INJECT_USER_MEMORY", "false").strip().lower() == "true"


def _capture_success(store, identity: dict, request, memory, result) -> None:
    # While nothing reads this memory, nothing is kept for it.
    if not _inject_user_memory():
        return
    if not _successful_answer(result, identity.get("role")) or result.get("is_personal_data"):
        return
    answer = str(result.get("answer") or "")
    if not answer.strip() or is_failed_reply(answer) or is_unverified_reply(answer):
        return
    capture = _conversation_capture(memory.summary, memory.history, request.question)
    if capture:
        store.merge(identity, capture, thread_id=request.threadId)


def _crisis_answer(body: ChatRequest, identity: Identity, started: float) -> dict | None:
    """The helplines, before limits, queues, saved keys or a database can refuse the message."""
    result = crisis_reply(body.question)
    if result:
        record_query_trace_async(
            query_text="", user_role=identity.role, status=result["status"],
            failure_stage=result["failure_stage"], failure_reason=result["failure_reason"],
            latency_total_ms=int((time.time() - started) * 1000), is_personal_data=True,
        )
    return result


async def _start_answer(question, *args, **kwargs):
    """Start the worker. A refusal, such as a used-up limit, still names the helplines where they may matter."""
    try:
        return await _start_worker(*args, **kwargs)
    except HTTPException as exc:
        exc.detail = with_support_line(question, exc.detail, error=True)
        raise


@router.post("/chat")
@profile_http("chat")
async def chat(
    req: Request,
    body: ChatRequest,
    identity: Identity = Depends(require_identity),
):
    deadline = time.monotonic() + CHAT_DEADLINE_SECONDS
    t0 = time.time()
    if crisis := _crisis_answer(body, identity, t0):
        return crisis
    with track("request_context_and_cache_eligibility"):
        resolved, cache_scope = await _prepare_request(body, identity, req, deadline)
    history, display_profile, request_context, quota_key, quota_limit, user_keys = resolved

    diagnostics = QueryDiagnostics()
    cache, node18, cached = await _lookup_response_cache(body, identity, cache_scope, deadline)
    if cached:
        remaining = await run_in_threadpool(peek_remaining, quota_key, identity.role, own_key_count(user_keys))
        cached["answer_provider"] = "cache"
        cached["quota_remaining"] = remaining
        cached["quota_limit"] = quota_limit
        record_query_trace_async(
            query_text=body.question,
            user_role=identity.role,
            erp_id=identity.erp_id,
            user_dept=getattr(identity, "dept", None),
            query_type="PUBLIC",
            status="passed",
            failure_stage="none",
            failure_reason=None,
            sources_fetched=cached.get("sources") or [],
            answer_preview=cached.get("answer"),
            latency_total_ms=int((time.time() - t0) * 1000),
            is_personal_data=False,
            diagnostics={"cache_hit": True},
        )
        return cached

    reservation = _chat_reservation(quota_key, identity, user_keys, request_context)
    quota_lock = asyncio.Lock()
    cancelled = Event()
    try:
        worker, _ = await _start_answer(
            body.question, _ask_with_memory, reservation, quota_lock, identity, user_keys, deadline,
            body, identity, history, display_profile, request_context, user_keys,
            diagnostics=diagnostics, cancelled=cancelled,
        )
        while req is not None and not worker.done():
            if await req.is_disconnected():
                if worker.done():
                    break
                return JSONResponse({"code": "CLIENT_DISCONNECTED"}, status_code=499)
            wait_time = min(0.1, deadline - time.monotonic())
            if wait_time <= 0:
                raise asyncio.TimeoutError
            await asyncio.wait((worker,), timeout=wait_time)
        result = await asyncio.wait_for(asyncio.shield(worker), max(0, deadline - time.monotonic()))
        contributor = _contributor(result, identity, quota_key)
        successful = _successful_answer(result, identity.role)
        disconnected = successful and req is not None and await req.is_disconnected()
        remaining = await _quota_io(quota_lock, _finish_quota, reservation, successful, contributor, diagnostics)
    except asyncio.TimeoutError:
        record_query_trace_async(
            query_text=body.question, user_role=identity.role, erp_id=identity.erp_id,
            status="failed", failure_stage="deadline", failure_reason="REQUEST_DEADLINE",
            latency_total_ms=int((time.time() - t0) * 1000), diagnostics=diagnostics.snapshot(),
            is_personal_data=_unclassified_is_private(identity),
        )
        detail = with_support_line(
            body.question, "AURA reached its time limit. Please try again.", error=True)
        return JSONResponse({"detail": detail}, status_code=504)
    except HTTPException:
        raise
    except Exception as exc:
        status, stage, reason = classify_query_outcome(exc=exc, user_role=identity.role)
        total_ms = int((time.time() - t0) * 1000)
        record_query_trace_async(
            query_text=body.question,
            user_role=identity.role,
            erp_id=identity.erp_id,
            user_dept=getattr(identity, "dept", None),
            query_type="PUBLIC",
            status=status,
            failure_stage=stage,
            failure_reason=reason,
            sources_fetched=[],
            answer_preview=str(exc),
            latency_total_ms=total_ms,
            is_personal_data=_unclassified_is_private(identity),
            diagnostics=diagnostics.snapshot(),
        )
        if isinstance(exc, RAGPipelineError):
            limit_info = _resolve_limit_info(exc, user_keys, diagnostics)
            notice = _key_notice(user_keys, skip_provider_reason=limit_info)
            return _pipeline_error_response(exc, notice, limit_info=limit_info, identity=identity)
        if not is_context_length_error(exc):
            raise
        limit_info = _resolve_limit_info(exc, user_keys, diagnostics)
        return _pipeline_error_response(exc, limit_info=limit_info, identity=identity)

    finally:
        cancelled.set()
        await _quota_io(quota_lock, _refund_quota, reservation, diagnostics)

    if isinstance(result, dict):
        if successful and (provider := diagnostics.answer_provider()):
            result["answer_provider"] = provider
        result["quota_remaining"] = remaining
        result["quota_limit"] = quota_limit
        status, stage, reason = classify_query_outcome(result=result, user_role=identity.role)
        total_ms = int((time.time() - t0) * 1000)
        record_query_trace_async(
            query_text=body.question,
            user_role=identity.role,
            erp_id=identity.erp_id,
            user_dept=getattr(identity, "dept", None),
            query_type=result.get("query_type") or "PUBLIC",
            status=status,
            failure_stage=stage,
            failure_reason=reason,
            sources_fetched=result.get("sources") or [],
            answer_preview=result.get("answer"),
            latency_total_ms=total_ms,
            is_personal_data=bool(result.get("is_personal_data") or getattr(request_context, "pulse_write_only", False)),
            diagnostics=diagnostics.snapshot(),
        )
        if disconnected:
            return JSONResponse({"code": "CLIENT_DISCONNECTED"}, status_code=499)
        if cache_scope is not None and _successful_answer(result, identity.role) and not result.get("is_personal_data"):
            ans = result["answer"]
            if not result.get("pulse_cache_skip") and not _is_cacheable_error_answer(ans):
                await _store_response_cache(
                    cache, node18, body.question, cache_scope, result,
                    {"answer": ans, "sources": result.get("sources") or []}, deadline, diagnostics,
                )
        limit_info = _resolve_limit_info(None, user_keys, diagnostics)
        if result.get("status") == "failed" and not limit_info and (failure := _answer_failure_reason(diagnostics)):
            result["answer"] = failure + " Please retry shortly."
            notice = _key_notice(user_keys)
        elif result.get("status") == "failed" and limit_info and limit_info.reason:
            result["answer"] = limit_info.reason
            notice = _key_notice(user_keys, skip_provider_reason=limit_info)
        else:
            notice, limit_info = _answer_feedback(user_keys, diagnostics, limit_info)
        if result.get("status") == "failed":
            result["answer"] = with_support_line(body.question, result.get("answer"))
        if notice and isinstance(result.get("answer"), str):
            result["answer"] += notice
        if limit_info:
            extra = _limit_sse_fields(limit_info, identity)
            result.update(extra)
    return result


def _ask_with_memory(request, identity, history, display_profile, request_context, user_keys=None) -> dict:
    # Bind the caller's own LLM keys for exactly this request. Worker pools the
    # pipeline fans out to inherit them via ContextThreadPoolExecutor.
    token = bind_user_keys(user_keys)
    try:
        with model_call_budget(chat_call_limit()):
            return _ask_with_memory_inner(request, identity, history, display_profile, request_context)
    finally:
        reset_user_keys(token)


def _ask_with_memory_inner(request, identity, history, display_profile, request_context) -> dict:
    # Compact older turns into the running summary before generating, then return
    # the updated summary + memory metadata so the (stateless) client can persist
    # the digest and advance its per-thread pointer.
    check_client_connected()
    mem_result = get_conversation_memory().prepare(request.summary, history)
    user_memory_store = get_user_memory_store()
    identity_dict = identity.as_dict()
    if request_context is not None and identity_dict.get("role") != "guest":
        request_context = dataclasses.replace(
            request_context,
            session_history=tuple(session_tool_history(history)),
        )
    user_memory = (user_memory_store.get(identity_dict, exclude_thread=request.threadId)
                   if _inject_user_memory() else "")
    check_client_connected()
    calendar_action = (
        request.calendarAction.model_dump(exclude_none=True)
        if getattr(request, "calendarAction", None) is not None
        else None
    )
    result = get_aura().ask(
        question=request.question,
        history=mem_result.history,
        identity=identity_dict,
        display_profile=display_profile,
        summary=_summary_for_generation(user_memory, mem_result.summary),
        request_context=request_context,
        thread_id=request.threadId,
        calendar_action=calendar_action,
    )
    check_client_connected()
    _capture_success(user_memory_store, identity_dict, request, mem_result, result)
    result = dict(result) if isinstance(result, dict) else {"answer": str(result)}
    result["memory"] = {
        "summary": mem_result.summary,
        "foldedTurns": mem_result.folded_turns,
        "summaryChanged": mem_result.summary_changed,
        "shouldFork": mem_result.should_fork,
    }
    return result


def _is_cacheable_error_answer(answer: str) -> bool:
    """True when a guest-cache write must be skipped (canned errors / abstentions)."""
    from pipeline.guardrails.query_guardrail import OFF_TOPIC_RESPONSE
    from pipeline.aura_chat import (
        GENERIC_DENIAL,
        ACADEMIC_SCOPE_UNAVAILABLE_RESPONSE,
        RETRIEVAL_FAILURE_RESPONSE,
    )

    if not answer:
        return True
    if answer in (
        GENERIC_DENIAL,
        OFF_TOPIC_RESPONSE,
        ACADEMIC_SCOPE_UNAVAILABLE_RESPONSE,
        RETRIEVAL_FAILURE_RESPONSE,
        "I am sorry, but I cannot fulfill this request as it violates safety, privacy, or security boundaries.",
        "Which programme, person or document are you asking about?",
    ):
        return True
    return (
        answer.startswith("I'm having trouble retrieving")
        or answer.startswith("Sorry, I encountered an error")
        or answer.startswith("I'm experiencing a temporary connection")
        or answer.startswith("I don't have your academic programme details")
    )


_PUBLIC_FAILURE_CODES = {
    "access_denied": "ACCESS_DENIED", "guest_gate": "SIGN_IN_REQUIRED",
    "safety_guardrail": "GUARDRAIL_BLOCKED", "strict_guardrail": "GUARDRAIL_BLOCKED",
    "wellness_guardrail": "WELLNESS_RESPONSE", "academic_scope_missing": "ACADEMIC_SCOPE_UNAVAILABLE",
    "retrieval_empty": "RETRIEVAL_EMPTY", "vllm_timeout": "VLLM_TIMEOUT",
    "planning": "PLANNING_CLARIFICATION", "model_budget": "MODEL_BUDGET_EXCEEDED",
    "rate_limit": "RATE_LIMITED",
}


class _ChatStream(StreamingResponse):
    """Listen while the worker is silent, including before its first token."""
    def __init__(self, *args, cancel_worker, **kwargs):
        super().__init__(*args, **kwargs)
        self.cancel_worker = cancel_worker

    async def __call__(self, scope, receive, send):
        try:
            async with anyio.create_task_group() as tasks:
                async def watch_disconnect():
                    await self.listen_for_disconnect(receive)
                    self.cancel_worker()
                    tasks.cancel_scope.cancel()

                tasks.start_soon(watch_disconnect)
                await self.stream_response(send)
                tasks.cancel_scope.cancel()
        finally:
            with anyio.CancelScope(shield=True):
                await asyncio.shield(self.cancel_worker())
                await self.body_iterator.aclose()
        if self.background is not None:
            await self.background()


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


@router.post("/chat/stream")
@profile_http("chat_stream")
async def chat_stream(
    req: Request,
    body: ChatRequest,
    identity: Identity = Depends(require_identity),
):
    deadline = time.monotonic() + CHAT_DEADLINE_SECONDS
    t0 = time.time()
    # Emits the SSE event shapes the Next.js client already parses
    # (text-delta / citations / personal-data-flag / [DONE]), so the frontend
    # proxy route can pipe the body through untouched. Quota and auth errors
    # are raised before streaming starts and reach the client as real HTTP
    # status codes.
    if crisis := _crisis_answer(body, identity, t0):
        async def crisis_stream():
            yield _sse({"type": "text-delta", "delta": crisis["answer"]})
            yield _sse({"type": "personal-data-flag"})
            yield "data: [DONE]\n\n"

        return StreamingResponse(crisis_stream(), media_type="text/event-stream", headers={
            "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no",
        })
    with track("request_context_and_cache_eligibility"):
        resolved, cache_scope = await _prepare_request(body, identity, req, deadline)
    history, display_profile, request_context, quota_key, quota_limit, user_keys = resolved

    diagnostics = QueryDiagnostics()
    cache, node18, cached = await _lookup_response_cache(body, identity, cache_scope, deadline)
    if cached:
        remaining = await run_in_threadpool(peek_remaining, quota_key, identity.role, own_key_count(user_keys))
        record_query_trace_async(
            query_text=body.question,
            user_role=identity.role,
            erp_id=identity.erp_id,
            user_dept=getattr(identity, "dept", None),
            query_type="PUBLIC",
            status="passed",
            failure_stage="none",
            failure_reason=None,
            sources_fetched=cached.get("sources") or [],
            answer_preview=cached.get("answer"),
            latency_total_ms=int((time.time() - t0) * 1000),
            is_personal_data=False,
            diagnostics={"cache_hit": True},
        )
        async def cached_stream():
            yield _sse({"type": "quota", "remaining": remaining, "limit": quota_limit, "ownKey": bool(user_keys)})
            yield _sse({"type": "answer-provider", "provider": "cache"})
            yield _sse({"type": "text-delta", "delta": cached["answer"]})
            if cached.get("sources"):
                yield _sse({"type": "citations", "citations": cached["sources"]})
            yield "data: [DONE]\n\n"

        headers = {
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        }
        if remaining is not None:
            headers["X-Quota-Remaining"] = str(remaining)
        if quota_limit is not None:
            headers["X-Quota-Limit"] = str(quota_limit)
        return StreamingResponse(
            cached_stream(),
            media_type="text/event-stream",
            headers=headers,
        )

    reservation = _chat_reservation(quota_key, identity, user_keys, request_context)
    quota_lock = asyncio.Lock()
    loop = asyncio.get_running_loop()
    capacity = max(1, _env_int("AURA_STREAM_PENDING_EVENTS", 64))
    events: asyncio.Queue = asyncio.Queue(maxsize=capacity)
    event_slots = BoundedSemaphore(capacity)
    cancelled = Event()
    outcome: dict = {}

    def publish(kind, payload):
        # Bound queued callbacks as well as the asyncio.Queue itself.
        while not event_slots.acquire(timeout=0.05):
            remaining_seconds()
        try:
            check_client_connected()
            loop.call_soon_threadsafe(events.put_nowait, (kind, payload))
        except BaseException:
            event_slots.release()
            raise

    def on_delta(text: str) -> None:
        check_client_connected()
        publish("delta", text)

    def on_profile_update(name: str) -> None:
        if name_given_by_user(name, body.question):
            publish("profile_update", name)

    def on_status(status_event: dict) -> None:
        check_client_connected()
        publish("calendar_status", status_event)

    calendar_action = (
        body.calendarAction.model_dump(exclude_none=True)
        if getattr(body, "calendarAction", None) is not None
        else None
    )

    def _run() -> None:
        token = bind_user_keys(user_keys)
        try:
            check_client_connected()
            mem_result = get_conversation_memory().prepare(body.summary, history)
            publish("summary", mem_result)
            user_memory_store = get_user_memory_store()
            identity_dict = identity.as_dict()
            effective_ctx = (
                dataclasses.replace(
                    request_context,
                    session_history=tuple(session_tool_history(history)),
                )
                if request_context is not None and identity_dict.get("role") != "guest"
                else request_context
            )
            user_memory = (user_memory_store.get(identity_dict, exclude_thread=body.threadId)
                           if _inject_user_memory() else "")
            check_client_connected()
            result = get_aura().ask(
                question=body.question,
                history=mem_result.history,
                identity=identity_dict,
                display_profile=display_profile,
                on_delta=on_delta,
                on_profile_update=on_profile_update,
                on_status=on_status,
                summary=_summary_for_generation(user_memory, mem_result.summary),
                request_context=effective_ctx,
                thread_id=body.threadId,
                calendar_action=calendar_action,
            )
            # The answer has already streamed, so a disconnect from here on
            # still uses the question.
            outcome["contributor"] = _contributor(result, identity, quota_key)
            outcome["successful"] = _successful_answer(result, identity.role)
            check_client_connected()
            _capture_success(user_memory_store, identity_dict, body, mem_result, result)
        except Exception as exc:  # e.g. AURA init failure — never kill the stream silently
            # The exception itself, not str(exc): the consumer needs the object
            # to attribute a context overflow, whose marker often lives on the
            # wrapped __cause__ rather than in the message.
            if not cancelled.is_set():
                publish("error", exc)
        else:
            publish("done", (result, mem_result))
        finally:
            reset_user_keys(token)

    async def event_source():
        try:
            streamed_any = False
            while True:
                try:
                    remaining = max(0, deadline - time.monotonic())
                    try:
                        kind, payload = await asyncio.wait_for(events.get(), min(STREAM_HEARTBEAT_SECONDS, remaining))
                    except asyncio.TimeoutError:
                        if time.monotonic() >= deadline:
                            raise
                        # Keep both HTTP legs alive while retrieval or inference is silent.
                        # Comments consume no event slot and never reset the turn budget.
                        yield ": keep-alive\n\n"
                        continue
                    event_slots.release()
                    if kind in ("done", "error"):
                        await asyncio.wait_for(asyncio.shield(worker), max(2.0, deadline - time.monotonic()))
                except asyncio.TimeoutError:
                    kind, payload = "error", TimeoutError("AURA reached its time limit. Please try again.")
                if kind == "delta":
                    streamed_any = True
                    yield _sse({"type": "text-delta", "delta": payload})
                    continue
                if kind == "summary":
                    # Compaction ran before generation. Tell the client the
                    # new digest and how many turns were folded so it can
                    # persist the summary and advance its history pointer.
                    if payload.summary_changed:
                        yield _sse({
                            "type": "summary-update",
                            "summary": payload.summary,
                            "foldedTurns": payload.folded_turns,
                        })
                    continue
                if kind == "profile_update":
                    yield _sse({
                        "type": "profile-update",
                        "profile": {"name": payload}
                    })
                    continue
                if kind == "calendar_status":
                    if isinstance(payload, dict):
                        status_payload = dict(payload)
                        status_payload.setdefault("type", "calendar-status")
                        yield _sse(status_payload)
                    continue
                if kind == "error":
                    exc = payload if isinstance(payload, BaseException) else None
                    err_str = str(payload or "")
                    logger.error("[chat_stream] Pipeline error: %s", err_str)

                    # Classify explicit error code for developer tracing & telemetry
                    if isinstance(exc, ContextLengthExceeded) or is_context_length_error(exc):
                        # Matches the 413 code the blocking path returns, so a
                        # context overflow is attributable on both surfaces.
                        error_code = "AURA-CTX-001"
                    elif isinstance(exc, TimeoutError):
                        error_code = "REQUEST_DEADLINE"
                    elif "Connection error" in err_str or "exhausted" in err_str or "Timeout" in err_str or "timeout" in err_str:
                        error_code = "VLLM_TIMEOUT"
                    elif "RETRIEVAL_EMPTY" in err_str or "No relevant documents" in err_str:
                        error_code = "RETRIEVAL_EMPTY"
                    elif "GUARDRAIL_BLOCKED" in err_str or "violates safety" in err_str:
                        error_code = "GUARDRAIL_BLOCKED"
                    else:
                        error_code = "RAG_PIPELINE_ERROR"

                    # A previous provider attempt can leave quota diagnostics even
                    # when the terminal failure was the overall request deadline.
                    limit_info = None if isinstance(exc, TimeoutError) else _resolve_limit_info(exc, user_keys, diagnostics)
                    if error_code != "AURA-CTX-001" and limit_info and limit_info.limit_kind == "context_length":
                        error_code = "AURA-CTX-001"

                    # Soft, polite user-facing message for the chat interface
                    if isinstance(exc, TimeoutError):
                        user_msg = "AURA reached its time limit. Please try again."
                    elif limit_info and limit_info.reason:
                        user_msg = limit_info.reason
                    elif error_code == "AURA-CTX-001":
                        user_msg = CONTEXT_LENGTH_DETAIL
                    elif failure := _answer_failure_reason(diagnostics):
                        user_msg = failure + " Please retry shortly."
                    else:
                        user_msg = "Sorry, I encountered an error while processing your request. Please try again in a few moments."

                    # Record query trace telemetry for streaming error
                    status, stage, reason = classify_query_outcome(exc=exc, user_role=identity.role)
                    if reason is None:
                        reason = err_str[:500] if err_str else error_code
                    record_query_trace_async(
                        query_text=body.question,
                        user_role=identity.role,
                        erp_id=identity.erp_id,
                        user_dept=getattr(identity, "dept", None),
                        query_type="PUBLIC",
                        status=status,
                        failure_stage=stage,
                        failure_reason=reason,
                        sources_fetched=[],
                        answer_preview=user_msg,
                        latency_total_ms=int((time.time() - t0) * 1000),
                        is_personal_data=_unclassified_is_private(identity),
                        diagnostics=diagnostics.snapshot(),
                    )

                    final_remaining = await _quota_io(quota_lock, _finish_quota, reservation, False, None, diagnostics)
                    user_msg = with_support_line(body.question, user_msg)
                    if not isinstance(exc, TimeoutError):
                        user_msg += _key_notice(user_keys, skip_provider_reason=limit_info)
                    yield _sse({"type": "quota", "remaining": final_remaining, "limit": quota_limit, "ownKey": bool(user_keys)})
                    yield _sse({"type": "error", "code": error_code, **_limit_sse_fields(limit_info, identity)})
                    if not streamed_any:
                        yield _sse({
                            "type": "text-delta",
                            "delta": user_msg,
                        })
                    yield "data: [DONE]\n\n"
                    break
                # done — canned/denial paths stream nothing, so emit the whole
                # answer as a single delta to match the non-streaming UX.
                result, mem_result = payload if payload else ({}, None)
                result = dict(result) if isinstance(result, dict) else {"answer": str(result)}
                successful = _successful_answer(result, identity.role)
                final_remaining = await _quota_io(
                    quota_lock, _finish_quota, reservation, successful, outcome.get("contributor"), diagnostics,
                )
                answer = result.get("answer", "")
                limit_info = _resolve_limit_info(None, user_keys, diagnostics)
                is_failed_result = result.get("status") == "failed"
                is_ctx_answer = (
                    limit_info is not None
                    and limit_info.category == "token_limit"
                    and answer.strip().startswith("Your question and the retrieved context together exceed")
                )
                replaced_with_limit = False
                if not streamed_any and (is_failed_result or is_ctx_answer) and limit_info and limit_info.reason:
                    answer = limit_info.reason
                    replaced_with_limit = True
                elif not streamed_any and is_failed_result and (failure := _answer_failure_reason(diagnostics)):
                    answer = failure + " Please retry shortly."
                if is_failed_result:
                    answer = with_support_line(body.question, answer)
                if not streamed_any and answer:
                    yield _sse({"type": "text-delta", "delta": answer})
                if is_failed_result or is_ctx_answer:
                    code = (
                        "AURA-CTX-001"
                        if is_ctx_answer or (limit_info and limit_info.limit_kind == "context_length")
                        else _PUBLIC_FAILURE_CODES.get(result.get("failure_stage"), "RAG_PIPELINE_ERROR")
                    )
                    yield _sse({"type": "error", "code": code, **_limit_sse_fields(limit_info, identity)})
                citations = []
                for source in result.get("sources") or []:
                    if isinstance(source, dict):
                        file = source.get("file") or source.get("url") or source.get("path") or ""
                        if file:
                            # Forward the full citation shape (not just
                            # file/title) so the frontend can render the
                            # clickable document side-drawer and auth badge
                            # for streamed answers, matching the blocking path.
                            citation_obj = {
                                "file": file,
                                "title": source.get("title"),
                                "path": source.get("path"),
                                "startLine": source.get("start_line"),
                                "endLine": source.get("end_line"),
                                "start_line": source.get("start_line"),
                                "end_line": source.get("end_line"),
                                "visibility": source.get("visibility"),
                                "authorization": source.get("authorization"),
                            }
                            citations.append({k: v for k, v in citation_obj.items() if v is not None})
                    elif source:
                        citations.append({"file": str(source)})
                if citations:
                    yield _sse({"type": "citations", "citations": citations})
                if result.get("is_personal_data"):
                    yield _sse({"type": "personal-data-flag"})
                if result.get("timetable_changed"):
                    yield _sse({"type": "timetable-changed"})
                # Inline connector prompt (e.g. "connect Google Calendar"):
                # the orchestrator sets action_required when a tool needs an
                # account the student hasn't linked yet. Rides the existing
                # calendar-action SSE channel the client already parses.
                action_required = result.get("action_required")
                if isinstance(action_required, dict):
                    yield _sse({"type": "calendar-action", "action": action_required})
                if mem_result is not None and mem_result.should_fork:
                    # Hard overflow: the digest itself is at capacity. Tell the
                    # client to continue in a fresh thread seeded with it.
                    yield _sse({
                        "type": "thread-continuation",
                        "summary": mem_result.summary,
                    })
                if is_failed_result or is_ctx_answer:
                    key_notice = _key_notice(user_keys, skip_provider_reason=limit_info if replaced_with_limit else None)
                else:
                    key_notice, limit_info = _answer_feedback(user_keys, diagnostics, limit_info)
                if key_notice:
                    yield _sse({"type": "text-delta", "delta": key_notice})
                    if not (is_failed_result or is_ctx_answer) and limit_info and limit_info.needs_key_action:
                        yield _sse({
                            "type": "key-notice",
                            **_limit_sse_fields(limit_info, identity),
                        })
                yield _sse({"type": "quota", "remaining": final_remaining, "limit": quota_limit, "ownKey": bool(user_keys)})

                if cache_scope is not None and successful and not result.get("is_personal_data"):
                    if not result.get("pulse_cache_skip") and not _is_cacheable_error_answer(answer):
                        await _store_response_cache(
                            cache, node18, body.question, cache_scope, result,
                            {"answer": answer, "sources": citations}, deadline, diagnostics,
                        )

                if successful and not is_ctx_answer and (provider := diagnostics.answer_provider()):
                    yield _sse({"type": "answer-provider", "provider": provider})

                # Record query trace telemetry for streaming success/early-exit
                status, stage, reason = classify_query_outcome(result=result, user_role=identity.role)
                record_query_trace_async(
                    query_text=body.question,
                    user_role=identity.role,
                    erp_id=identity.erp_id,
                    user_dept=getattr(identity, "dept", None),
                    query_type=result.get("query_type") or "PUBLIC",
                    status=status,
                    failure_stage=stage,
                    failure_reason=reason,
                    sources_fetched=result.get("sources") or citations or [],
                    answer_preview=answer,
                    latency_total_ms=int((time.time() - t0) * 1000),
                    is_personal_data=bool(result.get("is_personal_data") or getattr(request_context, "pulse_write_only", False)),
                    diagnostics=diagnostics.snapshot(),
                )

                yield "data: [DONE]\n\n"
                break
        finally:
            await asyncio.shield(cancel_worker())

    def settle_on_close(successful, contributor):
        if successful and reservation.pending:
            _finish_quota(reservation, True, contributor)
        else:
            _refund_quota(reservation, diagnostics)

    cleanup = None

    def cancel_worker():
        nonlocal cleanup
        cancelled.set()
        if cleanup is None:
            cleanup = asyncio.create_task(_quota_io(
                quota_lock, settle_on_close, outcome.get("successful", False), outcome.get("contributor"),
            ))
            cleanup.add_done_callback(_observe_task_result)
        return cleanup

    worker, remaining = await _start_answer(
        body.question, _run, reservation, quota_lock, identity, user_keys, deadline, diagnostics=diagnostics, cancelled=cancelled,
    )
    headers = {
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
    }
    # Set even though the body streams the same value as a "quota" event —
    # some proxies/clients read remaining-quota from headers before the
    # body is fully parsed. `remaining` is known upfront from the reservation. The final SSE event includes any refund.
    if remaining is not None:
        headers["X-Quota-Remaining"] = str(remaining)
    if quota_limit is not None:
        headers["X-Quota-Limit"] = str(quota_limit)

    return _ChatStream(
        event_source(), cancel_worker=cancel_worker,
        media_type="text/event-stream",
        headers=headers,
    )
