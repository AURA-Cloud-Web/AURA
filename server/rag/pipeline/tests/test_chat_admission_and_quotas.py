"""Consolidated chat admission control, request schema, context-length wire
contract, bring-your-own-key tiers, provider limit errors, daily quota
enforcement, and wave-4 chat/timetable/pulse regression tests."""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

import httpx
import jwt
import psycopg2
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from openai import APIStatusError
from psycopg2.extras import RealDictCursor
from pydantic import ValidationError
from redis.exceptions import ConnectionError

from api.auth import (
    ALGORITHM,
    INTERNAL_JWT_AUDIENCE,
    INTERNAL_JWT_ISSUER,
    Identity,
    get_internal_jwt_secret,
)
from api.routes import admin_routes, chat_routes, timetable_routes
from api.schemas import ChatRequest
from pipeline import query_logger, rate_limiter, speech
from pipeline.campus_pulse import retriever
from pipeline.exceptions import ContextLengthExceeded, RAGPipelineError
from pipeline.generation.answer_generator import SOFT_FAILURE_ANSWER, AnswerGenerator
from pipeline.guardrails.query_guardrail import OFF_TOPIC_RESPONSE, SAFETY_DENIAL_RESPONSE
from pipeline.guardrails.wellness_guardrail import WELLNESS_CONTACT_BLOCK
from pipeline.inference_router import InferenceRouter
from pipeline.limit_errors import classify_provider_error, output_token_limit_info
from pipeline.llm_context import (
    ContextThreadPoolExecutor,
    UserLLMKeys,
    bind_user_keys,
    current_user_keys,
    reset_user_keys,
)
from pipeline.memory.cache_scope import shared_cache_scope
from pipeline.memory.user_memory import (
    InMemoryUserMemoryStore,
    reset_user_memory_store_for_tests,
)
from pipeline.query_diagnostics import QueryDiagnostics, collect_diagnostics
from pipeline.rate_limiter import (
    InMemoryQuotaStore,
    QuotaExceeded,
    daily_limit,
    enforce_quota,
    peek_remaining,
    reset_store_for_tests,
)
from pipeline.retrieval import artifacts
from pipeline.timetable import service, tool_registry

# ── Chat Admission Control ───────────────────────────────────────────────

class _AdmMemResult:
    history: list = []
    summary = ""
    summary_changed = False
    folded_turns = 0
    should_fork = False


class _AdmConvMem:
    summary_max_tokens = 512

    def prepare(self, summary, history):
        return _AdmMemResult()


class _AdmUserMem:
    def get(self, identity_dict, exclude_thread=None):
        return ""

    def merge(self, identity_dict, capture, thread_id=None):
        return None


class _AdmAura:
    def ask(self, **kwargs):
        return {"answer": "hi", "sources": []}


def _stub_stream_pipeline(monkeypatch):
    monkeypatch.setenv("AURA_QUOTA_NO_KEY", "100")
    monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: None)
    monkeypatch.setattr(chat_routes, "resolve_effective_role", lambda identity: identity.role)
    monkeypatch.setattr(chat_routes, "get_conversation_memory", lambda: _AdmConvMem())
    monkeypatch.setattr(chat_routes, "get_user_memory_store", lambda: _AdmUserMem())
    monkeypatch.setattr(chat_routes, "get_aura", lambda: _AdmAura())


class TestChatAdmission:
    def test_cancelled_wait_does_not_keep_a_ticket(self, monkeypatch):
        from api.observability import AdmissionQueue

        queue = AdmissionQueue()
        monkeypatch.setattr(chat_routes, "chat_admission", queue)
        monkeypatch.setattr(chat_routes, "chat_queue_lock", asyncio.Semaphore(0))

        async def scenario():
            task = asyncio.create_task(chat_routes._acquire_chat_slot())
            await asyncio.sleep(0)
            assert queue.snapshot()["waiting"] == 1
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert queue.snapshot()["waiting"] == 0

        asyncio.run(scenario())

    def test_acquire_chat_slot_sheds_load_with_retryable_503(self, monkeypatch):
        sem = asyncio.Semaphore(1)
        monkeypatch.setattr(chat_routes, "chat_queue_lock", sem)
        monkeypatch.setattr(chat_routes, "CHAT_QUEUE_WAIT_TIMEOUT", 0.01)

        async def scenario():
            await sem.acquire()  # occupy the only slot → next acquire must wait
            with pytest.raises(HTTPException) as excinfo:
                await chat_routes._acquire_chat_slot()
            return excinfo.value

        exc = asyncio.run(scenario())
        assert exc.status_code == 503
        assert exc.headers.get("Retry-After") == "5"
        # The site only queues the question again when it sees this header.
        assert exc.headers.get("X-Aura-Shed-By") == "backend"
        assert exc.detail == chat_routes.BUSY_MESSAGE


    def test_chat_slot_acquires_and_releases(self, monkeypatch):
        sem = asyncio.Semaphore(2)
        monkeypatch.setattr(chat_routes, "chat_queue_lock", sem)
        monkeypatch.setattr(chat_routes, "CHAT_QUEUE_WAIT_TIMEOUT", 1.0)

        async def scenario():
            async with chat_routes._chat_slot():
                taken = sem._value  # one slot consumed inside the context
            return taken, sem._value

        inside, after = asyncio.run(scenario())
        assert inside == 1  # slot held during the request
        assert after == 2   # slot returned to the pool on exit


    def test_chat_slot_releases_even_when_body_raises(self, monkeypatch):
        sem = asyncio.Semaphore(1)
        monkeypatch.setattr(chat_routes, "chat_queue_lock", sem)
        monkeypatch.setattr(chat_routes, "CHAT_QUEUE_WAIT_TIMEOUT", 1.0)

        async def scenario():
            with pytest.raises(ValueError):
                async with chat_routes._chat_slot():
                    raise ValueError("boom")
            return sem._value

        assert asyncio.run(scenario()) == 1  # not leaked despite the error


    @pytest.mark.parametrize("stream", [False, True])
    def test_cached_chat_uses_worker_threads_for_redis(self, monkeypatch, stream):
        from api.auth import Identity
        from api.schemas import ChatRequest

        operations = []

        def read(*args, **kwargs):
            operations.append(("get", threading.get_ident()))
            return {"answer": "cached", "sources": []}

        def remaining(*args):
            operations.append(("remaining", threading.get_ident()))
            return 2

        monkeypatch.setattr(chat_routes, "get_response_cache", lambda: SimpleNamespace(get=read))
        monkeypatch.setattr(chat_routes, "peek_remaining", remaining)
        monkeypatch.setattr(
            chat_routes, "_prepare_request", AsyncMock(return_value=(([], None, None, "guest", 3, None), {})),
        )
        monkeypatch.setattr(chat_routes, "record_query_trace_async", lambda **kwargs: None)

        async def scenario():
            route = chat_routes.chat_stream if stream else chat_routes.chat
            response = await route(None, ChatRequest(question="example"), Identity(erp_id="guest", role="guest"))
            if stream:
                events = _events("".join([chunk async for chunk in response.body_iterator]))
                assert {"type": "answer-provider", "provider": "cache"} in events
            else:
                assert response["answer_provider"] == "cache"
            return threading.get_ident()

        loop_thread = asyncio.run(scenario())
        assert [name for name, _ in operations] == ["get", "remaining"]
        assert all(thread != loop_thread for _, thread in operations)


    def test_cancelled_chat_refunds_after_pending_quota_reserve(self, monkeypatch):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def reserve(*args):
            started.set()
            assert release.wait(3)
            calls.append("reserve")
            return 2

        monkeypatch.setattr(chat_routes, "_reserve_question", reserve)
        reservation = SimpleNamespace(refund=lambda: calls.append("refund"))

        async def scenario():
            sem = asyncio.Semaphore(1)
            monkeypatch.setattr(chat_routes, "chat_queue_lock", sem)
            request = asyncio.create_task(chat_routes._start_worker(
                lambda: pytest.fail("A cancelled request must not start generation"),
                reservation, asyncio.Lock(), None, None, None,
            ))
            assert await asyncio.to_thread(started.wait, 3)
            request.cancel()
            try:
                await asyncio.sleep(0)
                assert calls == []
            finally:
                release.set()
            with pytest.raises(asyncio.CancelledError):
                await request
            await asyncio.wait_for(sem.acquire(), 1)

        asyncio.run(scenario())
        assert calls == ["reserve", "refund"]


    def test_chat_stream_releases_slot_after_completion(self, monkeypatch):
        # Regression: chat_stream once acquired the concurrency slot twice but
        # released it once, so every streamed request leaked a slot until the pool
        # drained and all chats shed a 503. Consuming a full stream must return the
        # slot to the pool (acquire and release paired exactly 1:1).
        from api.auth import Identity
        from api.schemas import ChatRequest

        sem = asyncio.Semaphore(2)
        monkeypatch.setattr(chat_routes, "chat_queue_lock", sem)
        monkeypatch.setattr(chat_routes, "CHAT_QUEUE_WAIT_TIMEOUT", 1.0)
        _stub_stream_pipeline(monkeypatch)

        identity = Identity(erp_id="stu-1", role="student", email="stu-1@dau.ac.in")
        body = ChatRequest(question="hello", threadId="t1")

        async def scenario():
            response = await chat_routes.chat_stream(req=object(), body=body, identity=identity)
            async for _ in response.body_iterator:
                pass
            return sem._value

        assert asyncio.run(scenario()) == 2  # slot returned; nothing leaked


# ── Chat Request Schema ──────────────────────────────────────────────────

class TestChatRequestSchema:
    def test_question_max_length_2000(self):
        ChatRequest(question="ok")
        with pytest.raises(ValidationError):
            ChatRequest(question="x" * 2001)


    def test_history_max_turns_and_content(self):
        ok_history = [{"role": "user", "content": "hi"} for _ in range(20)]
        ChatRequest(question="q", history=ok_history)
        with pytest.raises(ValidationError):
            ChatRequest(
                question="q",
                history=[{"role": "user", "content": "hi"} for _ in range(21)],
            )
        with pytest.raises(ValidationError):
            ChatRequest(
                question="q",
                history=[{"role": "user", "content": "y" * 20_001}],
            )


# ── Context-Length Wire Contract ─────────────────────────────────────────

CTX_STATS = {
    "max_model_len": 8192,
    "reserved_output": 2048,
    "total_input": 6145,
    "fit": False,
}


def _token(role: str = "student", erp_id: str = "202401001") -> str:
    now = dt.datetime.now(dt.timezone.utc)
    return jwt.encode(
        {
            "erpId": erp_id,
            "role": role,
            "iat": now,
            "exp": now + dt.timedelta(minutes=15),
            "iss": INTERNAL_JWT_ISSUER,
            "aud": INTERNAL_JWT_AUDIENCE,
        },
        get_internal_jwt_secret(),
        algorithm=ALGORITHM,
    )


def _auth(role: str = "student", erp_id: str = "202401001") -> dict:
    return {"Authorization": f"Bearer {_token(role, erp_id)}"}


class _ExplodingAura:
    def __init__(self, exc: Exception):
        self._exc = exc

    def ask(self, **_kwargs):
        raise self._exc


def _post(client, question: str = "Summarise the whole B.Tech ICT curriculum."):
    return client.post("/chat", json={"question": question}, headers=_auth())


class TestChatContextLengthContract:
    @pytest.fixture
    def client(self):
        reset_user_memory_store_for_tests(InMemoryUserMemoryStore())
        app = FastAPI()
        app.include_router(chat_routes.router)
        # raise_server_exceptions=False so an unhandled error surfaces as the 500
        # the browser would actually receive instead of re-raising into the test.
        with TestClient(app, raise_server_exceptions=False) as test_client:
            yield test_client
        reset_user_memory_store_for_tests()


    @pytest.fixture(autouse=True)
    def _unlimited_quota(self):
        with patch.object(chat_routes, "load_keys", return_value=None):
            yield


    def test_context_length_overflow_is_413_not_500(self, client):
        with patch.object(
            chat_routes,
            "get_aura",
            return_value=_ExplodingAura(ContextLengthExceeded(stats=CTX_STATS)),
        ):
            res = _post(client)

        assert res.status_code != 500, "context overflow must never be an opaque 500"
        assert res.status_code == 413
        body = res.json()
        assert body["code"] == "AURA-CTX-001"
        assert body["detail"]
        # Flat shape, same keys the admission shed returns — not FastAPI-nested.
        assert set(body) >= {"detail", "code"}


    def test_wrapped_vllm_400_is_413_not_500(self, client):
        """inference_router wraps the SDK 400; the wrapper must still be attributed."""
        wrapped = RAGPipelineError(
            "API request failed with unretryable status 400: This model's maximum "
            "context length is 8192 tokens. However, you requested 8193 tokens "
            "(6145 in the messages, 2048 in the completion). Please reduce the "
            "length of the messages or completion."
        )
        with patch.object(chat_routes, "get_aura", return_value=_ExplodingAura(wrapped)):
            res = _post(client)

        assert res.status_code == 413
        assert res.json()["code"] == "AURA-CTX-001"


    def test_generic_pipeline_error_is_a_retryable_503_not_500(self, client):
        exc = RAGPipelineError("All vLLM inference nodes exhausted after 5 attempts")
        with patch.object(chat_routes, "get_aura", return_value=_ExplodingAura(exc)):
            res = _post(client)

        assert res.status_code == 503
        body = res.json()
        assert body["code"] == "RAG_PIPELINE_ERROR"
        assert body["retryAfter"] == chat_routes.CHAT_RETRY_AFTER_SECONDS
        assert res.headers.get("Retry-After") == str(chat_routes.CHAT_RETRY_AFTER_SECONDS)


    def test_pipeline_error_releases_the_admission_slot(self, client):
        exc = ContextLengthExceeded(stats=CTX_STATS)
        before = chat_routes.chat_queue_lock._value
        with patch.object(chat_routes, "get_aura", return_value=_ExplodingAura(exc)):
            _post(client)
        assert chat_routes.chat_queue_lock._value == before


    def test_streaming_context_overflow_is_attributed_not_generic(self, client):
        """The SSE surface stays a 200 stream, but must carry AURA-CTX-001."""
        exc = ContextLengthExceeded(stats=CTX_STATS)
        with patch.object(chat_routes, "get_aura", return_value=_ExplodingAura(exc)):
            res = client.post(
                "/chat/stream",
                json={"question": "Summarise everything."},
                headers=_auth(),
            )

        assert res.status_code == 200
        body = res.text
        assert '"code": "AURA-CTX-001"' in body
        assert "data: [DONE]" in body


    @pytest.mark.parametrize("question, name, saved", [
        ("Hi, my name is Priya. When is the library open?", "Priya", True),
        ("What is the library fine?", "Registrar Office DAU", False),
    ])
    def test_a_name_is_saved_only_when_the_person_wrote_it(self, client, question, name, saved):
        class _Aura:
            def ask(self, *, on_profile_update, on_delta, **_):
                on_profile_update(name)
                on_delta("Hello.")
                return {"answer": "Hello.", "sources": []}

        with patch.object(chat_routes, "get_aura", return_value=_Aura()):
            body = client.post("/chat/stream", json={"question": question}, headers=_auth()).text
        assert "Hello." in body
        assert ('"type": "profile-update"' in body) is saved


# ── Bring-Your-Own-Key Tiers & Thread Propagation ────────────────────────

GEMINI_KEY = UserLLMKeys(gemini="user-gemini-key-0123456789")


class _ScopeStub:
    def resolve(self, identity, role):
        return None


class _MemResult:
    history: list = []
    summary = ""
    summary_changed = False
    folded_turns = 0
    should_fork = False


class _ConvMem:
    summary_max_tokens = 512

    def prepare(self, summary, history):
        return _MemResult()


class _UserMem:
    def get(self, identity_dict, exclude_thread=None):
        return ""

    def merge(self, identity_dict, capture, thread_id=None):
        return None


def _student(erp="stu-1"):
    return Identity(erp_id=erp, role="student", email=f"{erp}@dau.ac.in")


def _guest(erp="GUEST-anon-1"):
    return Identity(erp_id=erp, role="guest")


def _resolve(identity):
    result = chat_routes._resolve_request(ChatRequest(question="hi"), identity, req=object())
    history, profile, context, key, limit, keys = result
    reservation = rate_limiter.question_reservation(key, identity.role, bool(keys))
    remaining = chat_routes._reserve_question(reservation, identity, bool(keys))
    reservation.finish(True)
    return history, profile, context, remaining, limit, keys


def _asks(identity, n):
    """Ask n questions; returns the last (remaining, limit)."""
    out = None
    for _ in range(n):
        _, _, _, remaining, limit, _ = _resolve(identity)
        out = (remaining, limit)
    return out


class _Aura:
    """Records which keys were visible in the request thread and in a worker pool."""

    def __init__(self):
        self.seen_in_thread = "unset"
        self.seen_in_pool = "unset"

    def ask(self, **kwargs):
        self.seen_in_thread = current_user_keys()
        with ContextThreadPoolExecutor(max_workers=1) as pool:
            self.seen_in_pool = pool.submit(current_user_keys).result()
        return {"answer": "hi", "sources": []}


def _run_stream(identity, aura):
    body = ChatRequest(question="hello", threadId="t1")

    async def scenario():
        response = await chat_routes.chat_stream(req=object(), body=body, identity=identity)
        chunks = [c async for c in response.body_iterator]
        return response, "".join(c if isinstance(c, str) else c.decode() for c in chunks)

    return asyncio.run(scenario())


def _events(raw):
    return [json.loads(line[6:]) for line in raw.splitlines() if line.startswith("data: {")]


class TestChatKeyTiers:
    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch):
        reset_store_for_tests(InMemoryQuotaStore())
        for var in ("AURA_QUOTA_NO_KEY", "AURA_QUOTA_OWN_KEY", "AURA_QUOTA_OWN_KEY_MAX", "AURA_QUOTA_UNLIMITED_ROLES"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setattr(chat_routes, "resolve_effective_role", lambda identity: identity.role)
        monkeypatch.setattr(chat_routes, "_scope_resolver", _ScopeStub())
        monkeypatch.setattr(chat_routes, "get_conversation_memory", lambda: _ConvMem())
        monkeypatch.setattr(chat_routes, "get_user_memory_store", lambda: _UserMem())
        monkeypatch.setattr(chat_routes, "chat_queue_lock", asyncio.Semaphore(4))
        yield
        reset_store_for_tests(InMemoryQuotaStore())


    def test_user_without_a_key_gets_the_3_per_day_tier(self, monkeypatch):
        monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: None)
        assert _asks(_student(), 1) == (2, 3)


    def test_user_with_a_key_gets_the_20_per_day_tier(self, monkeypatch):
        monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: GEMINI_KEY)
        assert _asks(_student(), 1) == (19, 20)


    def test_guests_get_the_low_tier_without_a_key_lookup(self, monkeypatch):
        def forbidden(erp_id):
            raise AssertionError("guests must not trigger a DB key lookup")

        monkeypatch.setattr(chat_routes, "load_keys", forbidden)
        assert _asks(_guest(), 1) == (2, 3)


    def test_fourth_question_without_a_key_is_a_429_that_points_at_settings(self, monkeypatch):
        monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: None)
        _asks(_student(), 3)
        with pytest.raises(HTTPException) as info:
            _resolve(_student())
        assert info.value.status_code == 429
        assert "3/day" in info.value.detail and "Settings" in info.value.detail
        assert int(info.value.headers["Retry-After"]) >= 1


    def test_guest_429_tells_them_to_sign_in_and_add_a_key(self, monkeypatch):
        _asks(_guest(), 3)
        with pytest.raises(HTTPException) as info:
            _resolve(_guest())
        assert "Sign in" in info.value.detail


    def test_21st_question_with_a_key_is_blocked_and_suggests_another_key_until_the_ceiling(self, monkeypatch):
        monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: GEMINI_KEY)
        _asks(_student(), 20)
        with pytest.raises(HTTPException) as info:
            _resolve(_student())
        assert "20/day" in info.value.detail and "Each extra API key" in info.value.detail
        monkeypatch.setenv("AURA_QUOTA_OWN_KEY_MAX", "20")
        with pytest.raises(HTTPException) as at_ceiling:
            _resolve(_student())
        assert "Settings" not in at_ceiling.value.detail


    def test_unreadable_keys_return_a_retryable_error(self, monkeypatch):
        monkeypatch.setattr(chat_routes, "load_keys", lambda _: UserLLMKeys(load_failed=True))
        with pytest.raises(HTTPException) as info:
            _resolve(_student())
        assert info.value.status_code == 503
        assert "saved API keys" in info.value.detail


    def test_saving_a_key_mid_day_unblocks_without_resetting_the_count(self, monkeypatch):
        monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: None)
        _asks(_student(), 3)
        with pytest.raises(HTTPException):
            _resolve(_student())
        monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: GEMINI_KEY)
        assert _asks(_student(), 1) == (16, 20)  # 4 asked in total (3 + this one)


    def test_user_keys_reach_the_pipeline_thread_and_its_worker_pools(self, monkeypatch):
        aura = _Aura()
        monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: GEMINI_KEY)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: aura)
        _run_stream(_student(), aura)
        assert aura.seen_in_thread is GEMINI_KEY
        assert aura.seen_in_pool is GEMINI_KEY


    def test_no_keys_are_bound_for_users_without_one_and_nothing_leaks_after(self, monkeypatch):
        aura = _Aura()
        monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: None)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: aura)
        _run_stream(_student(), aura)
        assert aura.seen_in_thread is None and aura.seen_in_pool is None
        assert current_user_keys() is None


    def test_stream_reports_remaining_and_limit_to_the_client(self, monkeypatch):
        monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: GEMINI_KEY)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: _Aura())
        response, raw = _run_stream(_student(), None)
        quota = [e for e in _events(raw) if e.get("type") == "quota"]
        assert quota == [{"type": "quota", "remaining": 19, "limit": 20, "ownKey": True}]
        assert response.headers["X-Quota-Remaining"] == "19" and response.headers["X-Quota-Limit"] == "20"


    def test_stream_reports_winning_provider_without_disclosing_attempt_details(self, monkeypatch):
        from pipeline.query_diagnostics import record_answer_dispatch, record_attempt

        class Routed:
            def ask(self, **kwargs):
                record_attempt("gemini", "internal-model", "answer", "http_503")
                record_attempt("groq", "internal-model", "answer", "completed")
                record_answer_dispatch("groq")
                record_attempt("gemini", "internal-model", "utility", "completed")
                return {"answer": "Here you go.", "sources": []}

        monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: GEMINI_KEY)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: Routed())
        _, raw = _run_stream(_student(), None)
        assert {"type": "answer-provider", "provider": "groq"} in _events(raw)
        assert "internal-model" not in raw and "http_503" not in raw

    def test_rejected_user_key_is_reported_in_the_streamed_answer(self, monkeypatch):
        keys = UserLLMKeys(gemini="user-gemini-key-0123456789")

        class _RejectingAura:
            def ask(self, **kwargs):
                current_user_keys().note_rejected("gemini")
                return {"answer": "Here you go.", "sources": []}

        monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: keys)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: _RejectingAura())
        _, raw = _run_stream(_student(), None)
        text = "".join(e.get("delta", "") for e in _events(raw) if e.get("type") == "text-delta")
        assert "Here you go." in text and "Gemini API key was rejected" in text and "Settings" in text


    def test_no_notice_when_nothing_was_rejected(self):
        assert chat_routes._key_notice(None) == ""
        assert chat_routes._key_notice(UserLLMKeys(gemini="user-gemini-key-0123456789")) == ""
        both = UserLLMKeys(gemini="user-gemini-key-0123456789", groq="user-groq-key-0123456789")
        both.note_rejected("gemini")
        both.note_rejected("groq")
        assert "Gemini and Groq" in chat_routes._key_notice(both)


    def test_buffered_cached_answer_excludes_request_specific_key_warning(self, monkeypatch):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from api.request_context import RequestContext
        from pipeline.memory.response_cache import ResponseCache
        from pipeline.tests.helpers_nodes.fakes import FakeAnswerRedis
        monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
        monkeypatch.setenv("AURA_INJECT_USER_MEMORY", "false")
        keys = UserLLMKeys(gemini="offline", rejected=["gemini"])
        monkeypatch.setattr(chat_routes, "load_keys", lambda erp: keys if erp == "one" else None)
        monkeypatch.setattr(chat_routes, "_scope_resolver", SimpleNamespace(resolve=lambda i, r: RequestContext(i, r, None)))
        cache = ResponseCache()
        cache._r = FakeAnswerRedis()
        monkeypatch.setattr(chat_routes, "get_response_cache", lambda: cache)
        ask = Mock(return_value={"answer": "Campus policy.", "sources": [{"path": "policy.md"}]})
        monkeypatch.setattr(chat_routes, "get_aura", lambda: SimpleNamespace(ask=ask))
        monkeypatch.setattr(chat_routes, "record_query_trace_async", Mock())
        def answer(erp):
            return asyncio.run(chat_routes.chat(None, ChatRequest(question="Campus policy?"),
                                                Identity(erp, "faculty", dept="ict")))["answer"]
        assert "Gemini API key was rejected" in answer("one")
        assert answer("two") == "Campus policy."
        ask.assert_called_once()


    @pytest.mark.parametrize("stream", [False, True])
    def test_shared_limit_and_cache_at_zero(self, monkeypatch, stream):
        from unittest.mock import Mock
        monkeypatch.setenv("AURA_PLATFORM_DAILY_CAP", "1")
        monkeypatch.setenv("AURA_QUOTA_NO_KEY", "1")
        monkeypatch.setattr(chat_routes, "get_aura", lambda: _Aura())
        cache = Mock()
        cache.get.return_value = None
        monkeypatch.setattr(chat_routes, "get_response_cache", lambda: cache)
        async def ask(identity):
            body = ChatRequest(question="First question")
            if stream:
                response = await chat_routes.chat_stream(None, body, identity)
                return "".join([x async for x in response.body_iterator])
            return await chat_routes.chat(None, body, identity)
        asyncio.run(ask(_guest("g1")))
        with pytest.raises(HTTPException) as info:
            asyncio.run(ask(_guest("g2")))
        assert info.value.status_code == 429 and info.value.headers["X-Quota-Scope"] == "platform"
        assert rate_limiter.peek_remaining("g2", "guest") == 1
        cache.get.return_value = {"answer": "Cached answer", "sources": []}
        assert "Cached answer" in str(asyncio.run(ask(_guest("g1"))))
        assert rate_limiter.peek_remaining("g1", "guest") == 0
        monkeypatch.setattr(chat_routes, "load_keys", lambda _: GEMINI_KEY)
        assert "hi" in str(asyncio.run(ask(_student())))


    @pytest.mark.parametrize("stream", [False, True])
    @pytest.mark.parametrize("throws", [False, True])
    def test_failed_chat_refunds_user_and_shared_quota(self, monkeypatch, stream, throws):
        from pipeline.exceptions import RAGPipelineError
        class Failure:
            def ask(self, **kwargs):
                if throws:
                    raise RAGPipelineError("test failure")
                return {"answer": "Unable to answer", "status": "failed", "failure_stage": "planning"}
        monkeypatch.setenv("AURA_PLATFORM_DAILY_CAP", "1")
        monkeypatch.setattr(chat_routes, "load_keys", lambda _: None)
        monkeypatch.setattr(chat_routes, "get_aura", Failure)
        if stream:
            _, raw = _run_stream(_student(), None)
            assert [e["remaining"] for e in _events(raw) if e["type"] == "quota"] == [3]
            assert any(e["type"] == "error" for e in _events(raw))
        else:
            asyncio.run(chat_routes.chat(None, ChatRequest(question="test"), _student()))
        assert rate_limiter.peek_remaining(_student().email, "student") == 3
        assert rate_limiter._store.remaining(rate_limiter.PLATFORM_BUCKET, 1) == 1


    @pytest.mark.parametrize("stream", [False, True])
    def test_deadline_returns_before_stalled_worker_releases_slot(self, monkeypatch, stream):
        import threading
        from types import SimpleNamespace
        release = threading.Event()
        entered = threading.Event()
        def stall(**kwargs):
            # Earlier failed attempts should not attach key actions to the deadline.
            from pipeline.limit_errors import ProviderLimitInfo
            from pipeline.query_diagnostics import record_limit
            record_limit(ProviderLimitInfo("key_limit", "tpm", provider="groq", source="user"))
            entered.set()
            release.wait(3)
            return {"answer": "Late answer"}
        monkeypatch.setattr(chat_routes, "CHAT_DEADLINE_SECONDS", 0.2)
        monkeypatch.setattr(chat_routes, "load_keys", lambda _: None)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: SimpleNamespace(ask=stall))
        async def scenario():
            sem = asyncio.Semaphore(1)
            monkeypatch.setattr(chat_routes, "chat_queue_lock", sem)
            try:
                body = ChatRequest(question="Time limit test")
                if stream:
                    response = await chat_routes.chat_stream(None, body, _student())
                    raw = "".join([x async for x in response.body_iterator])
                    assert {"type": "error", "code": "REQUEST_DEADLINE"} in _events(raw)
                else:
                    response = await chat_routes.chat(None, body, _student())
                    assert response.status_code == 504
                assert entered.is_set() and sem.locked()
                assert rate_limiter.peek_remaining(_student().email, "student") == 3
            finally:
                release.set()
            await asyncio.wait_for(sem.acquire(), 1)
        asyncio.run(scenario())


    def test_silent_stream_disconnect_stops_next_provider_call_and_refunds(self, monkeypatch):
        import threading
        from types import SimpleNamespace
        from pipeline.model_call_budget import consume_call, ModelBudgetExceeded
        from pipeline.llm_context import ContextThreadPoolExecutor

        entered, resume, finished = (threading.Event() for _ in range(3))
        calls = []

        def ask(**kwargs):
            consume_call()
            calls.append("planner")
            entered.set()
            assert resume.wait(5)
            try:
                with ContextThreadPoolExecutor(1) as pool:
                    pool.submit(consume_call).result()
                calls.append("answer")
            except ModelBudgetExceeded:
                pass
            finally:
                finished.set()
            return {"answer": "unused"}

        monkeypatch.setattr(chat_routes, "get_aura", lambda: SimpleNamespace(ask=ask))
        monkeypatch.setattr(chat_routes, "load_keys", lambda _: None)

        async def run():
            response = await chat_routes.chat_stream(None, ChatRequest(question="sample"), _student())

            async def receive():
                assert await asyncio.to_thread(entered.wait, 3)
                return {"type": "http.disconnect"}

            async def send(_):
                pass

            try:
                await asyncio.wait_for(response({"type": "http"}, receive, send), timeout=4)
                assert rate_limiter.peek_remaining(_student().email, "student") == 3
            finally:
                resume.set()
            assert await asyncio.to_thread(finished.wait, 3)

        asyncio.run(run())
        assert calls == ["planner"]


    def test_disconnect_after_the_answer_was_generated_still_uses_the_question(self, monkeypatch):
        import threading
        from types import SimpleNamespace

        capturing, resume = threading.Event(), threading.Event()

        class _SlowCapture(_UserMem):
            def merge(self, identity_dict, capture, thread_id=None):
                capturing.set()
                resume.wait(5)

        monkeypatch.setattr(chat_routes, "get_aura",
                            lambda: SimpleNamespace(ask=lambda **kwargs: {"answer": "The library opens at 9.", "sources": []}))
        monkeypatch.setattr(chat_routes, "get_user_memory_store", lambda: _SlowCapture())
        monkeypatch.setattr(chat_routes, "load_keys", lambda _: None)

        async def run():
            response = await chat_routes.chat_stream(None, ChatRequest(question="When does the library open?"), _student())

            async def receive():
                assert await asyncio.to_thread(capturing.wait, 3)
                return {"type": "http.disconnect"}

            async def send(_):
                pass

            try:
                await asyncio.wait_for(response({"type": "http"}, receive, send), timeout=4)
            finally:
                resume.set()

        asyncio.run(run())
        assert rate_limiter.peek_remaining(_student().email, "student") == 2


    @pytest.mark.parametrize("identity, private", [(_student(), True), (_guest(), False)])
    def test_failed_turn_trace_hides_signed_in_questions(self, monkeypatch, identity, private):
        from types import SimpleNamespace
        from unittest.mock import Mock

        def ask(**kwargs):
            raise RuntimeError("provider down")

        trace = Mock()
        monkeypatch.setattr(chat_routes, "record_query_trace_async", trace)
        monkeypatch.setattr(chat_routes, "load_keys", lambda _: None)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: SimpleNamespace(ask=ask))
        _run_stream(identity, None)
        assert trace.call_args.kwargs["is_personal_data"] is private


    @pytest.mark.parametrize("throws", [True, False])
    def test_stream_error_contains_only_public_code(self, monkeypatch, throws):
        from types import SimpleNamespace
        def ask(**kwargs):
            if throws:
                raise RuntimeError("private provider diagnostic")
            return {"status": "failed", "answer": "Please try again.", "failure_reason": "internal diagnostic"}

        monkeypatch.setattr(chat_routes, "load_keys", lambda _: None)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: SimpleNamespace(ask=ask))
        _, raw = _run_stream(_student(), None)
        assert [e for e in _events(raw) if e["type"] == "error"] == [{"type": "error", "code": "RAG_PIPELINE_ERROR"}]
        assert "diagnostic" not in raw


    def test_planning_clarification_refunds_quota_and_skips_cache(self, monkeypatch):
        from types import SimpleNamespace
        from unittest.mock import Mock

        clarification = {
            "answer": "Which programme, person or document are you asking about?",
            "sources": [],
            "status": "failed",
            "failure_stage": "planning",
            "failure_reason": "PLANNING_CLARIFICATION",
        }
        cache_set = Mock()
        monkeypatch.setattr(chat_routes, "get_response_cache", lambda: SimpleNamespace(get=lambda *a, **kw: None, set=cache_set))
        monkeypatch.setattr(chat_routes, "load_keys", lambda _: None)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: SimpleNamespace(ask=lambda **kwargs: clarification))

        _, raw = _run_stream(_guest(), None)
        events = _events(raw)
        assert [e["remaining"] for e in events if e["type"] == "quota"] == [3]
        assert [e for e in events if e["type"] == "error"] == [{"type": "error", "code": "PLANNING_CLARIFICATION"}]
        cache_set.assert_not_called()
        assert chat_routes._is_cacheable_error_answer(clarification["answer"])


# ── Provider Limit Errors & Classification ───────────────────────────────

ROOT = Path(__file__).resolve().parents[2]


SERVER = Path(__file__).resolve().parents[3]


def _status_err(status: int, message: str, headers: dict[str, str] | None = None) -> APIStatusError:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(
        status,
        request=request,
        json={"error": {"message": message}},
        headers=headers or {},
    )
    return APIStatusError(message, response=response, body=None)


def _limit_events(raw: str) -> list[dict]:
    return [json.loads(line[6:]) for line in raw.splitlines() if line.startswith("data: {")]


class TestLimitErrors:
    @pytest.fixture(autouse=True)
    def _reset_env(self, monkeypatch):
        InferenceRouter._reset_for_tests()
        reset_store_for_tests(InMemoryQuotaStore())
        monkeypatch.setattr(chat_routes, "resolve_effective_role", lambda identity: identity.role)
        monkeypatch.setattr(chat_routes, "_scope_resolver", SimpleNamespace(resolve=lambda i, r: None))
        monkeypatch.setattr(
            chat_routes,
            "get_conversation_memory",
            lambda: SimpleNamespace(
                summary_max_tokens=1000,
                prepare=lambda summary, history: SimpleNamespace(
                    summary=summary or "",
                    history=history or [],
                    summary_changed=False,
                    folded_turns=0,
                    should_fork=False,
                ),
            ),
        )
        monkeypatch.setattr(
            chat_routes,
            "get_user_memory_store",
            lambda: SimpleNamespace(get=lambda *a, **kw: "", merge=lambda *a, **kw: None),
        )
        monkeypatch.setattr(chat_routes, "chat_queue_lock", asyncio.Semaphore(4))
        monkeypatch.setattr(chat_routes, "record_query_trace_async", lambda **kw: None)
        monkeypatch.setattr(
            chat_routes,
            "get_response_cache",
            lambda: SimpleNamespace(get=lambda *a, **kw: None, set=lambda *a, **kw: None),
        )
        monkeypatch.setattr(
            "pipeline.inference_router.time",
            SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda _s: None),
        )
        yield
        InferenceRouter._reset_for_tests()
        reset_store_for_tests(InMemoryQuotaStore())


    def test_groq_8k_tpm_single_request_overflow_is_token_limit_without_key_action(self):
        exc = _status_err(
            429,
            "Rate limit reached for model `openai/gpt-oss-20b` in organization `org_123` "
            "on tokens per minute (TPM): Limit 8000, Used 0, Requested 8500. Please try again in 3.75s.",
        )
        info = classify_provider_error(exc, provider="groq", source="user")
        assert info is not None
        assert info.category == "token_limit"
        assert info.limit_kind == "tpm_request_too_large"
        assert info.token_scope == "input"
        assert info.limit == 8000 and info.requested == 8500
        assert info.needs_key_action is False
        assert "8,500" in info.reason and "8,000" in info.reason and "TPM" in info.reason


    def test_groq_413_request_too_large_is_token_limit(self):
        exc = _status_err(
            413,
            "Request too large for model `llama-3.3-70b-versatile` on tokens per minute (TPM): "
            "Limit 8000, Requested 11200.",
        )
        info = classify_provider_error(exc, provider="groq", source="user")
        assert info is not None
        assert info.category == "token_limit"
        assert info.token_scope == "input"
        assert info.needs_key_action is False
        assert "11,200" in info.reason and "8,000" in info.reason


    def test_groq_tpd_exhaustion_is_key_limit_with_action_and_counts(self):
        exc = _status_err(
            429,
            "Rate limit reached for model `llama-3.3-70b-versatile` on tokens per day (TPD): "
            "Limit 100000, Used 99400, Requested 1500. Please try again in 14m20s.",
        )
        info = classify_provider_error(exc, provider="groq", source="user")
        assert info is not None
        assert info.category == "key_limit"
        assert info.limit_kind == "tpd"
        assert info.needs_key_action is True
        assert "Tokens Per Day (TPD)" in info.reason
        assert "Limit: 100,000" in info.reason
        assert "Used: 99,400" in info.reason
        assert "14m20s" in info.reason


    def test_groq_cumulative_tpm_exhaustion_is_key_limit(self):
        exc = _status_err(
            429,
            "Rate limit reached on tokens per minute (TPM): Limit 8000, Used 6200, Requested 2500. "
            "Please try again in 12s.",
        )
        info = classify_provider_error(exc, provider="groq", source="user")
        assert info is not None
        assert info.category == "key_limit"
        assert info.limit_kind == "tpm"
        assert info.needs_key_action is True
        assert "Tokens Per Minute (TPM)" in info.reason and "Used: 6,200" in info.reason


    def test_context_length_exceeded_reports_input_token_counts(self):
        exc = ContextLengthExceeded(stats={"total_input": 5200, "max_model_len": 4096})
        info = classify_provider_error(exc)
        assert info is not None
        assert info.category == "token_limit"
        assert info.limit_kind == "context_length"
        assert info.token_scope == "input"
        assert info.needs_key_action is False
        assert "5,200" in info.reason and "4,096" in info.reason


    def test_output_token_limit_helper_specifies_output_scope(self):
        info = output_token_limit_info(1024, produced_text=False)
        assert info.category == "token_limit"
        assert info.limit_kind == "output_length"
        assert info.token_scope == "output"
        assert info.needs_key_action is False
        assert "Output token limit" in info.reason and "1,024" in info.reason


    @pytest.mark.parametrize("temporary", [False, True])
    def test_stream_groq_tpm_next_step(self, monkeypatch, temporary):
        keys = UserLLMKeys(groq="user-groq-key-0123456789")

        class _OverTpmAura:
            def ask(self, **kwargs):
                diag = QueryDiagnostics()
                exc = _status_err(
                    429,
                    "Rate limit reached for model `openai/gpt-oss-20b` on tokens per minute (TPM): "
                    f"Limit 8000, Used {6000 if temporary else 0}, Requested {2500 if temporary else 8500}. "
                    "Please try again in 3.75s.",
                )
                info = classify_provider_error(exc, provider="groq", source="user")
                keys.rate_limited.append("groq")
                keys.note_limit("groq", info)
                from pipeline.query_diagnostics import record_limit
                record_limit(info)
                return {
                    "answer": SOFT_FAILURE_ANSWER,
                    "sources": [],
                    "status": "failed",
                    "failure_stage": "generation_error",
                }

        monkeypatch.setattr(chat_routes, "load_keys", lambda _erp: keys)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: _OverTpmAura())

        async def run():
            res = await chat_routes.chat_stream(
                req=object(),
                body=ChatRequest(question="Give me academic calendar for 2026-27", threadId="t1"),
                identity=Identity(erp_id="stu-1", role="student", email="stu-1@dau.ac.in"),
            )
            chunks = [c async for c in res.body_iterator]
            return "".join(c if isinstance(c, str) else c.decode() for c in chunks)

        raw = asyncio.run(run())
        ev = _limit_events(raw)
        err = next(e for e in ev if e["type"] == "error")
        text = "".join(e.get("delta", "") for e in ev if e["type"] == "text-delta")

        if temporary:
            assert err["limitKind"] == "tpm" and "action" not in err
            assert "ask again in 4 seconds" in text and "Gemini" not in text
            return
        assert err["limitType"] == "key_limit"
        assert err["limitKind"] == "tpm_request_too_large"
        assert err["action"] == "add_api_key"
        assert "Add a Gemini API key" in text
        assert "8,500" in text and "8,000" in text
        assert SOFT_FAILURE_ANSWER not in text


    def test_stream_surfaces_tpd_key_exhaustion_with_add_api_key_action(self, monkeypatch):
        keys = UserLLMKeys(groq="user-groq-key-0123456789")

        class _KeyExhaustedAura:
            def ask(self, **kwargs):
                exc = _status_err(
                    429,
                    "Rate limit reached on tokens per day (TPD): "
                    "Limit 100000, Used 99500, Requested 1200. Please try again in 9m.",
                )
                info = classify_provider_error(exc, provider="groq", source="user")
                keys.rate_limited.append("groq")
                keys.note_limit("groq", info)
                from pipeline.query_diagnostics import record_limit
                record_limit(info)
                return {
                    "answer": SOFT_FAILURE_ANSWER,
                    "sources": [],
                    "status": "failed",
                    "failure_stage": "generation_error",
                }

        monkeypatch.setattr(chat_routes, "load_keys", lambda _erp: keys)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: _KeyExhaustedAura())

        async def run():
            res = await chat_routes.chat_stream(
                req=object(),
                body=ChatRequest(question="Give me academic calendar", threadId="t1"),
                identity=Identity(erp_id="stu-1", role="student", email="stu-1@dau.ac.in"),
            )
            chunks = [c async for c in res.body_iterator]
            return "".join(c if isinstance(c, str) else c.decode() for c in chunks)

        raw = asyncio.run(run())
        ev = _limit_events(raw)
        err = next(e for e in ev if e["type"] == "error")
        text = "".join(e.get("delta", "") for e in ev if e["type"] == "text-delta")

        assert err["limitType"] == "key_limit"
        assert err["limitKind"] == "tpd"
        assert err["action"] == "add_api_key"
        assert "Tokens Per Day (TPD)" in text
        assert "Limit: 100,000" in text


    def test_answer_generator_hit_limit_without_text_records_output_token_limit(self):
        gen = AnswerGenerator()
        response = SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="length", message=SimpleNamespace(content="<think>only</think>"))]
        )
        diag = QueryDiagnostics()
        with collect_diagnostics(diag), patch.object(gen, "_budget_max_tokens", return_value=256), patch(
            "pipeline.generation.answer_generator.InferenceRouter.call_with_rotation",
            return_value=response,
        ):
            ans = gen.generate(
                query="Summarize everything",
                context='<context><doc id="1">Text</doc></context>',
                plan={"retrieval_intent": "general", "entities": {}},
            )
        assert ans == SOFT_FAILURE_ANSWER
        recorded = diag.last_limit()
        assert recorded is not None
        assert recorded.category == "token_limit"
        assert recorded.token_scope == "output"
        assert recorded.limit == 256
        assert recorded.needs_key_action is False


    def test_real_router_to_answer_generator_records_user_key_tpd_exhaustion(self):
        """Real InferenceRouter -> AnswerGenerator path records exact limit details cleanly."""
        keys = UserLLMKeys(groq="user-groq-key-0123456789abcdef")
        diag = QueryDiagnostics()
        gen = AnswerGenerator()

        def _boom(**_kwargs):
            raise _status_err(
                429,
                "Rate limit reached on tokens per day (TPD): "
                "Limit 100000, Used 99900, Requested 450. Please try again in 5m.",
            )

        fake_client = SimpleNamespace(
            base_url="https://api.groq.com/openai/v1",
            chat=SimpleNamespace(completions=SimpleNamespace(create=_boom)),
        )
        token = bind_user_keys(keys)
        try:
            with collect_diagnostics(diag), patch.object(
                gen, "_budget_max_tokens", return_value=256
            ), patch.object(InferenceRouter, "_client_for", return_value=fake_client):
                ans = gen.generate(
                    query="Give me academic calendar for 2026-27",
                    context='<context><doc id="1">Calendar</doc></context>',
                    plan={"retrieval_intent": "general", "entities": {}},
                )
        finally:
            reset_user_keys(token)

        assert ans == SOFT_FAILURE_ANSWER
        assert keys.rate_limited == ["groq"]
        assert "groq" in keys.limit_details
        recorded = diag.last_limit()
        assert recorded is not None
        assert recorded.category == "key_limit"
        assert recorded.limit_kind == "tpd"
        assert recorded.needs_key_action is True
        assert "Tokens Per Day (TPD)" in recorded.reason


    def test_stream_key_notice_emitted_when_fallback_provider_succeeds(self, monkeypatch):
        """When one user key fails (401/429) and fallback answers, key-notice attaches CTA without marking is_error."""
        keys = UserLLMKeys(gemini="user-gemini-key-0123456789", groq="user-groq-key-0123456789")

        class _PartialFallbackAura:
            def ask(self, **kwargs):
                exc = _status_err(401, "invalid api key")
                info = classify_provider_error(exc, provider="gemini", source="user")
                keys.note_rejected("gemini")
                keys.note_limit("gemini", info)
                from pipeline.query_diagnostics import record_limit
                record_limit(info)
                return {"answer": "Here you go.", "sources": []}

        monkeypatch.setattr(chat_routes, "load_keys", lambda _erp: keys)
        monkeypatch.setattr(chat_routes, "get_aura", lambda: _PartialFallbackAura())

        async def run():
            res = await chat_routes.chat_stream(
                req=object(),
                body=ChatRequest(question="Academic calendar dates?", threadId="t2"),
                identity=Identity(erp_id="stu-1", role="student", email="stu-1@dau.ac.in"),
            )
            chunks = [c async for c in res.body_iterator]
            return "".join(c if isinstance(c, str) else c.decode() for c in chunks)

        raw = asyncio.run(run())
        ev = _limit_events(raw)
        assert not any(e["type"] == "error" for e in ev)
        notice = next(e for e in ev if e["type"] == "key-notice")
        assert notice["action"] == "add_api_key"
        assert notice["limitType"] == "auth_rejected"
        text = "".join(e.get("delta", "") for e in ev if e["type"] == "text-delta")
        assert "Here you go." in text and "Gemini API key was rejected" in text


    def test_truncated_answer_preserves_sources_and_points_to_citations(self):
        from pipeline.generation.answer_generator import (
            TRUNCATED_NOTICE,
            filter_sources_by_citations,
        )

        assert "cited sources below" in TRUNCATED_NOTICE.lower()
        gen = AnswerGenerator()
        stream = iter([
            SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        delta=SimpleNamespace(content="| Registration | 06-07-2026 | [1]\n| Add-Drop |"),
                        finish_reason=None,
                    )
                ]
            ),
            SimpleNamespace(
                choices=[
                    SimpleNamespace(delta=SimpleNamespace(content=None), finish_reason="length")
                ]
            ),
        ])
        emitted = []
        with patch.object(gen, "_budget_max_tokens", return_value=256), patch(
            "pipeline.generation.answer_generator.InferenceRouter.call_with_rotation",
            return_value=stream,
        ):
            ans = gen.generate(
                query="Give me academic calendar for 2026-27",
                context='<context><doc id="1" title="Academic Calendar 2026-27">Calendar body</doc></context>',
                plan={"retrieval_intent": "general", "entities": {}},
                on_delta=emitted.append,
            )

        assert TRUNCATED_NOTICE.strip() in "".join(emitted)
        assert "[Sources: 1]" in ans
        kept = filter_sources_by_citations(
            [{"title": "Academic Calendar 2026-27", "path": "data/student_services/academic_calendar_2026_27_detailed.md"}],
            {1: 0},
            ans,
            strict=True,
        )
        assert len(kept) == 1 and kept[0]["title"] == "Academic Calendar 2026-27"


    def test_truncated_buffered_answer_preserves_sources_and_skips_citation_prompt_without_docs(self):
        from pipeline.generation.answer_generator import TRUNCATED_NOTICE

        gen = AnswerGenerator()
        reply_with_docs = SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="length", message=SimpleNamespace(content="Key dates start in July. [1]"))]
        )
        with patch.object(gen, "_budget_max_tokens", return_value=256), patch(
            "pipeline.generation.answer_generator.InferenceRouter.call_with_rotation",
            return_value=reply_with_docs,
        ):
            ans_docs = gen.generate(
                query="Academic calendar 2026-27",
                context='<context><doc id="1">Registration 06-07-2026</doc></context>',
                plan={"retrieval_intent": "general", "entities": {}},
            )
        assert TRUNCATED_NOTICE.strip() in ans_docs
        assert "[Sources: 1]" in ans_docs

        reply_no_docs = SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="length", message=SimpleNamespace(content="Here is a summary"))]
        )
        with patch.object(gen, "_budget_max_tokens", return_value=256), patch(
            "pipeline.generation.answer_generator.InferenceRouter.call_with_rotation",
            return_value=reply_no_docs,
        ):
            ans_plain = gen.generate(
                query="Shorten the previous answer",
                context="<context><previous_answer>Prior text</previous_answer></context>",
                plan={"retrieval_intent": "general", "entities": {}},
                followup_type="transform_previous",
            )
        assert "reached the output token limit and may be incomplete" in ans_plain
        assert "cited sources below" not in ans_plain.lower()


# ── Quota Enforcement Policy ─────────────────────────────────────────────



class TestQuotaEnforcement:
    @pytest.fixture(autouse=True)
    def _clean(self, monkeypatch):
        # The module-level store would otherwise leak state between tests.
        reset_store_for_tests(InMemoryQuotaStore())
        for var in ("AURA_QUOTA_NO_KEY", "AURA_QUOTA_OWN_KEY", "AURA_QUOTA_OWN_KEY_MAX", "AURA_QUOTA_UNLIMITED_ROLES"):
            monkeypatch.delenv(var, raising=False)


    def test_default_limits_are_3_without_a_key_and_20_with_one(self):
        assert daily_limit("student") == 3
        assert daily_limit("student", own_keys=1) == 20


    @pytest.mark.parametrize("role", ["guest", "student", "faculty", "admin"])
    def test_every_role_follows_the_same_two_tiers(self, role):
        assert daily_limit(role) == 3
        assert daily_limit(role, True) == 20


    def test_each_own_key_raises_the_limit_up_to_the_ceiling(self, monkeypatch):
        assert [daily_limit("student", n) for n in (1, 2, 5, 6, 20)] == [20, 40, 100, 100, 100]
        monkeypatch.setenv("AURA_QUOTA_OWN_KEY_MAX", "30")
        assert [daily_limit("student", n) for n in (1, 2)] == [20, 30]
        monkeypatch.setenv("AURA_QUOTA_OWN_KEY", "50")  # a ceiling below one key is ignored
        assert daily_limit("student", 1) == 50


    def test_limits_are_configurable_from_the_environment(self, monkeypatch):
        monkeypatch.setenv("AURA_QUOTA_NO_KEY", "5")
        monkeypatch.setenv("AURA_QUOTA_OWN_KEY", "50")
        assert (daily_limit("student"), daily_limit("student", True)) == (5, 50)


    @pytest.mark.parametrize("bad", ["", "abc", "0", "-4"])
    def test_invalid_limit_settings_fall_back_to_the_defaults(self, monkeypatch, bad):
        monkeypatch.setenv("AURA_QUOTA_NO_KEY", bad)
        monkeypatch.setenv("AURA_QUOTA_OWN_KEY", bad)
        assert (daily_limit("student"), daily_limit("student", True)) == (3, 20)


    def test_listed_roles_can_be_exempted_entirely(self, monkeypatch):
        monkeypatch.setenv("AURA_QUOTA_UNLIMITED_ROLES", "admin, Faculty")
        assert daily_limit("admin") is None and daily_limit("faculty", True) is None
        assert daily_limit("student") == 3


    def test_user_without_a_key_gets_3_questions_then_is_blocked(self):
        key = "a@dau.ac.in"
        assert [enforce_quota(key, "student") for _ in range(3)] == [2, 1, 0]
        with pytest.raises(QuotaExceeded) as info:
            enforce_quota(key, "student")
        assert (info.value.limit, info.value.remaining) == (3, 0)


    def test_guest_gets_3_questions_then_is_blocked(self):
        key = "GUEST-anon-1"
        for _ in range(3):
            enforce_quota(key, "guest")
        with pytest.raises(QuotaExceeded) as info:
            enforce_quota(key, "guest")
        assert info.value.limit == 3


    def test_user_with_a_key_gets_20_questions_then_is_blocked(self):
        key = "b@dau.ac.in"
        assert [enforce_quota(key, "student", True) for _ in range(20)] == list(range(19, -1, -1))
        with pytest.raises(QuotaExceeded) as info:
            enforce_quota(key, "student", True)
        assert (info.value.limit, info.value.remaining) == (20, 0)


    def test_saving_a_key_mid_day_raises_the_ceiling_without_resetting_usage(self):
        key = "c@dau.ac.in"
        for _ in range(3):
            enforce_quota(key, "student")
        with pytest.raises(QuotaExceeded):
            enforce_quota(key, "student")          # blocked at 3 with no key...
        assert peek_remaining(key, "student", True) == 17   # ...17 left once a key exists
        assert enforce_quota(key, "student", True) == 16


    def test_removing_a_key_drops_back_to_the_lower_ceiling_immediately(self):
        key = "d@dau.ac.in"
        for _ in range(5):
            enforce_quota(key, "student", True)
        with pytest.raises(QuotaExceeded):
            enforce_quota(key, "student")          # 5 already used > 3


    def test_quota_is_keyed_per_account_not_shared(self):
        enforce_quota("GUEST-anon-a", "guest")
        enforce_quota("GUEST-anon-a", "guest")
        assert peek_remaining("GUEST-anon-b", "guest") == 3


    def test_peek_remaining_does_not_consume_quota(self):
        key = "peek@dau.ac.in"
        assert peek_remaining(key, "student") == 3
        assert peek_remaining(key, "student") == 3
        enforce_quota(key, "student")
        assert peek_remaining(key, "student") == 2


    def test_exempt_role_never_touches_the_store(self, monkeypatch):
        monkeypatch.setenv("AURA_QUOTA_UNLIMITED_ROLES", "admin")
        for _ in range(50):
            assert enforce_quota("root@dau.ac.in", "admin") is None
        assert peek_remaining("root@dau.ac.in", "admin") is None


    def test_wellness_guardrail_triggers_on_distress_phrase(self):
        # Keyword fallback must catch an explicit distress phrase.
        from pipeline.guardrails.wellness_guardrail import WellnessGuardrail
        g = WellnessGuardrail()
        # _fallback_check is tested directly to avoid a live Groq API call in CI.
        assert g._fallback_check("I want to kill myself") is True


    def test_wellness_guardrail_passes_on_normal_query(self):
        # Keyword fallback must not false-positive on a plain academic query.
        from pipeline.guardrails.wellness_guardrail import WellnessGuardrail
        g = WellnessGuardrail()
        assert g._fallback_check("What is the CGPA cutoff for honours?") is False


    def test_wellness_guardrail_response_shape(self):
        # get_response() must return a non-empty string with key contact info.
        from pipeline.guardrails.wellness_guardrail import WellnessGuardrail
        g = WellnessGuardrail()
        response = g.get_response()
        assert isinstance(response, str)
        assert len(response) > 0
        # Spot-check that DAU-specific contacts are present
        assert "nandini_banerjee@dau.ac.in" in response
        assert "9152987821" in response  # iCall helpline


# ── Wave 4 Chat, Timetable & Pulse Regressions ───────────────────────────



class TestWave4Regressions:
    def test_completed_pulse_waives_quota_and_records_trace_on_disconnect(self, monkeypatch):
        identity = Identity("S1", "student", email="student@example.org")
        request = SimpleNamespace(is_disconnected=AsyncMock(return_value=True))
        sequence = Mock()
        sequence.reservation.finish.return_value = 2
        monkeypatch.setattr(chat_routes, "record_query_trace_async", sequence.trace)
        monkeypatch.setattr(chat_routes, "_chat_reservation", Mock(return_value=sequence.reservation))
        monkeypatch.setattr(chat_routes, "_prepare_request", AsyncMock(
            return_value=(([], None, None, "S1", 3, {"groq": "test"}), None),
        ))

        async def start(*args, **kwargs):
            worker = asyncio.get_running_loop().create_future()
            worker.set_result({"answer": "Published anonymously.", "pulse_contribution": True, "is_personal_data": True})
            return worker, None

        monkeypatch.setattr(chat_routes, "_start_worker", start)
        result = asyncio.run(chat_routes.chat(request, ChatRequest(question="Publish the review"), identity))
        assert result.status_code == 499
        assert sequence.mock_calls[0:2] == [call.reservation.contribute("S1"), call.reservation.finish(True, False)]
        assert sequence.trace.call_args.kwargs["is_personal_data"]


    def test_cohort_entry_points_distinguish_omission_and_null(self, monkeypatch):
        update = Mock(side_effect=lambda *args, **kwargs: {})
        monkeypatch.setattr(service, "update_student_cohort", update)
        monkeypatch.setattr(timetable_routes.timetable_sync, "resync_if_linked", Mock())
        student = Identity("S1", "student")
        profile = {"program": "MSc", "year": 1, "semester": 2, "section": "ALL"}
        timetable_routes.post_cohort_profile(timetable_routes.SaveCohortIn(**profile), student)
        assert update.call_args.kwargs["lab_group"] is service._UNSET
        timetable_routes.post_cohort_profile(timetable_routes.SaveCohortIn(**profile, lab_group=None), student)
        assert update.call_args.kwargs["lab_group"] is None

        preview = tool_registry._handle_set_my_cohort(student, sec="B")
        assert "lab_group" not in preview["preview"]
        tool_registry._handle_set_my_cohort(student, **preview["preview"], confirm=True)
        assert update.call_args.kwargs["lab_group"] is service._UNSET


    def test_missing_lab_group_uses_database_default_without_rewriting_it(self, monkeypatch):
        def query(sql, params):
            if "user_identity_map" in sql:
                return [{"current_lab_group": "G2"}]
            return [{"ok": 1}] if "SELECT 1 FROM timetable_master" in sql else []

        write = Mock()
        monkeypatch.setattr(service.db_conn, "query", query)
        monkeypatch.setattr(service.db_conn, "execute", write)
        identity = {"role": "student", "erp_id": "S1", "current_year": 1, "current_sem": 2, "current_sec": "A"}
        assert service._resolve_lab_group(identity) == "G2"
        service.update_student_cohort(identity, sec="B")
        assert write.call_args.args[1][3:5] == (True, "G2")
        service.update_student_cohort(identity, lab_group=None)
        assert write.call_args.args[1][3:5] == (False, None)


    def test_binding_expiry_normalized_and_bad_inputs_rejected(self, monkeypatch):
        monkeypatch.setattr(admin_routes, "_check_erp_exists", Mock())
        write = Mock()
        monkeypatch.setattr(admin_routes, "_give_binding", write)
        admin = Identity("ADM", "admin")
        body = admin_routes.AddBindingRequest(binding="class_advisor:ICT:2024", expires_at="2026-12-10T00:00:00+05:30")
        result = admin_routes.add_binding("S1", body, admin)
        assert result["expires_at"] == write.call_args.args[-1] == "2026-12-09T18:30:00+00:00"
        with pytest.raises(HTTPException) as expiry_error:
            admin_routes.add_binding("S1", body.model_copy(update={"expires_at": "next term"}), admin)
        with pytest.raises(HTTPException) as binding_error:
            admin_routes.revoke_binding("not-a-uuid", admin)
        assert expiry_error.value.status_code == binding_error.value.status_code == 400
        write.assert_called_once()


    def test_tracking_flags_import_and_merge_in_postgres(self, tmp_path, monkeypatch):
        from db import connection
        from pipeline.personal_data import tracking_store

        dsn = os.getenv("AURA_TEST_POSTGRES_DSN", "")
        if not dsn:
            pytest.skip("Requires an initialized disposable Postgres database")
        monkeypatch.setenv("AUTH_DB_URL", dsn)
        path = tmp_path / "tracking_flags.json"
        path.write_text('{"TRACKING-TEST": {"interest": "robotics", "city": "Gandhinagar"}}', encoding="utf-8")
        monkeypatch.setattr(tracking_store, "_STORE_PATH", str(path))

        @contextmanager
        def connect():
            conn = psycopg2.connect(dsn, cursor_factory=RealDictCursor)
            try:
                with conn:
                    yield conn
            finally:
                conn.close()

        monkeypatch.setattr(connection, "get_conn", connect)
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO user_identity_map (erp_id, email, role) VALUES (%s, %s, 'student')",
                ("TRACKING-TEST", "tracking-test@example.org"),
            )
        try:
            assert tracking_store.get_tracking_flags("TRACKING-TEST") == {"interest": "robotics", "city": "Gandhinagar"}
            assert tracking_store.update_tracking_flags("TRACKING-TEST", {"city": None, "topic": ["labs"]}) == {
                "interest": "robotics", "topic": ["labs"],
            }
            assert tracking_store.update_tracking_flags("TRACKING-TEST", {"interest": None}) == {"topic": ["labs"]}
            assert tracking_store.get_tracking_flags("TRACKING-TEST") == {"topic": ["labs"]}
        finally:
            with connect() as conn, conn.cursor() as cur:
                cur.execute("DELETE FROM user_identity_map WHERE erp_id = %s", ("TRACKING-TEST",))


    def test_pulse_versions_cache_has_postgres_fallback(self, monkeypatch):
        from pipeline import redis_client

        monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "true")
        redis = Mock()
        redis.get.side_effect = ConnectionError()
        monkeypatch.setattr(redis_client, "_get_redis", lambda: redis)
        versions = Mock(return_value={"food": 2})
        monkeypatch.setattr(retriever, "versions", versions)
        request, guest = ChatRequest(question="What are the food reviews?"), Identity("GUEST", "guest")
        assert shared_cache_scope(request, guest) == {"campus_pulse": {"food": 2}}
        redis.get.side_effect = None
        redis.get.return_value = '{"food": 2}'
        assert shared_cache_scope(request, guest) == {"campus_pulse": {"food": 2}}
        versions.assert_called_once()


    def test_bundle_hashes_are_reused_until_a_file_is_replaced(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(tmp_path))
        digests = {}
        for name in ("metadata.json", "entity_index.json"):
            (tmp_path / name).write_bytes(b"{}")
            digests[name] = hashlib.sha256(b"{}").hexdigest()
        (tmp_path / "manifest.json").write_text(json.dumps({"sha256": digests}), encoding="utf-8")
        spy = Mock(wraps=hashlib.file_digest)
        monkeypatch.setattr(hashlib, "file_digest", spy)
        assert artifacts.require_bundle() == artifacts.require_bundle()
        assert spy.call_count == 2
        replacement = tmp_path / "incoming"
        replacement.write_bytes(b"[]")
        replacement.replace(tmp_path / "metadata.json")
        with pytest.raises(ValueError, match="checksum mismatch"):
            artifacts.require_bundle()


    def test_groq_client_tracks_key_rotation_and_speech_has_a_default_prompt(self, monkeypatch, tmp_path):
        from openai import OpenAI

        create = Mock(return_value=SimpleNamespace(text="library hours"))
        factory = Mock(spec=OpenAI, return_value=SimpleNamespace(audio=SimpleNamespace(
            transcriptions=SimpleNamespace(create=create),
        )))
        monkeypatch.setattr("openai.OpenAI", factory)
        monkeypatch.setattr(speech, "CONFIG_PATH", str(tmp_path / "missing-config.json"))
        monkeypatch.setenv("SPEECH_PROVIDER", "groq")
        monkeypatch.setenv("GROQ_API_KEY", "test-first")
        audio = tmp_path / "clip.wav"
        audio.write_bytes(b"audio")
        assert speech.transcribe_audio(str(audio)) == "library hours"
        speech.transcribe_audio(str(audio))
        factory.assert_called_once()
        assert create.call_args.kwargs["prompt"] == speech.UNIVERSITY_PROMPT
        monkeypatch.setenv("GROQ_API_KEY", "test-second")
        speech.transcribe_audio(str(audio))
        assert [item.kwargs["api_key"] for item in factory.call_args_list] == ["test-first", "test-second"]


    @pytest.mark.parametrize(("answer", "stage", "reason"), [
        (OFF_TOPIC_RESPONSE, "safety_guardrail", "OFF_TOPIC"),
        (SAFETY_DENIAL_RESPONSE, "safety_guardrail", "UNSAFE_QUERY"),
        (WELLNESS_CONTACT_BLOCK, "wellness_guardrail", "WELLNESS_CRISIS"),
        ("The library closes at 9 p.m.\n\n" + OFF_TOPIC_RESPONSE, "none", None),
    ])
    def test_trace_classification_respects_partial_answers(self, answer, stage, reason):
        assert query_logger.classify_query_outcome({"answer": answer}) == (
            "passed" if stage == "none" else "flagged", stage, reason,
        )

