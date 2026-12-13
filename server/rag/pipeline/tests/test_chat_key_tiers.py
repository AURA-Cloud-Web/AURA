"""Chat route wiring for bring-your-own-key: daily-limit tier selection, key
binding for the request (including worker threads), and the rejected-key notice."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api.auth import Identity
from api.routes import chat_routes
from api.schemas import ChatRequest
from pipeline import rate_limiter
from pipeline.llm_context import ContextThreadPoolExecutor, UserLLMKeys, current_user_keys
from pipeline.rate_limiter import InMemoryQuotaStore, reset_store_for_tests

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


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    reset_store_for_tests(InMemoryQuotaStore())
    for var in ("AURA_QUOTA_NO_KEY", "AURA_QUOTA_OWN_KEY", "AURA_QUOTA_UNLIMITED_ROLES"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(chat_routes, "resolve_effective_role", lambda identity: identity.role)
    monkeypatch.setattr(chat_routes, "_scope_resolver", _ScopeStub())
    monkeypatch.setattr(chat_routes, "get_conversation_memory", lambda: _ConvMem())
    monkeypatch.setattr(chat_routes, "get_user_memory_store", lambda: _UserMem())
    monkeypatch.setattr(chat_routes, "chat_queue_lock", asyncio.Semaphore(4))
    yield
    reset_store_for_tests(InMemoryQuotaStore())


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


# -- tier selection ----------------------------------------------------------

def test_user_without_a_key_gets_the_3_per_day_tier(monkeypatch):
    monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: None)
    assert _asks(_student(), 1) == (2, 3)


def test_user_with_a_key_gets_the_20_per_day_tier(monkeypatch):
    monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: GEMINI_KEY)
    assert _asks(_student(), 1) == (19, 20)


def test_guests_get_the_low_tier_without_a_key_lookup(monkeypatch):
    def forbidden(erp_id):
        raise AssertionError("guests must not trigger a DB key lookup")

    monkeypatch.setattr(chat_routes, "load_keys", forbidden)
    assert _asks(_guest(), 1) == (2, 3)


def test_fourth_question_without_a_key_is_a_429_that_points_at_settings(monkeypatch):
    monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: None)
    _asks(_student(), 3)
    with pytest.raises(HTTPException) as info:
        _resolve(_student())
    assert info.value.status_code == 429
    assert "3/day" in info.value.detail and "Settings" in info.value.detail
    assert int(info.value.headers["Retry-After"]) >= 1


def test_guest_429_tells_them_to_sign_in_and_add_a_key(monkeypatch):
    _asks(_guest(), 3)
    with pytest.raises(HTTPException) as info:
        _resolve(_guest())
    assert "Sign in" in info.value.detail


def test_21st_question_with_a_key_is_blocked_and_does_not_suggest_adding_a_key(monkeypatch):
    monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: GEMINI_KEY)
    _asks(_student(), 20)
    with pytest.raises(HTTPException) as info:
        _resolve(_student())
    assert "20/day" in info.value.detail and "Settings" not in info.value.detail


def test_unreadable_keys_return_a_retryable_error(monkeypatch):
    monkeypatch.setattr(chat_routes, "load_keys", lambda _: UserLLMKeys(load_failed=True))
    with pytest.raises(HTTPException) as info:
        _resolve(_student())
    assert info.value.status_code == 503
    assert "saved API keys" in info.value.detail


def test_saving_a_key_mid_day_unblocks_without_resetting_the_count(monkeypatch):
    monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: None)
    _asks(_student(), 3)
    with pytest.raises(HTTPException):
        _resolve(_student())
    monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: GEMINI_KEY)
    assert _asks(_student(), 1) == (16, 20)  # 4 asked in total (3 + this one)


# -- key binding -------------------------------------------------------------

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


def test_user_keys_reach_the_pipeline_thread_and_its_worker_pools(monkeypatch):
    aura = _Aura()
    monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: GEMINI_KEY)
    monkeypatch.setattr(chat_routes, "get_aura", lambda: aura)
    _run_stream(_student(), aura)
    assert aura.seen_in_thread is GEMINI_KEY
    assert aura.seen_in_pool is GEMINI_KEY


def test_no_keys_are_bound_for_users_without_one_and_nothing_leaks_after(monkeypatch):
    aura = _Aura()
    monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: None)
    monkeypatch.setattr(chat_routes, "get_aura", lambda: aura)
    _run_stream(_student(), aura)
    assert aura.seen_in_thread is None and aura.seen_in_pool is None
    assert current_user_keys() is None


def test_stream_reports_remaining_and_limit_to_the_client(monkeypatch):
    monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: GEMINI_KEY)
    monkeypatch.setattr(chat_routes, "get_aura", lambda: _Aura())
    response, raw = _run_stream(_student(), None)
    quota = [e for e in _events(raw) if e.get("type") == "quota"]
    assert quota == [{"type": "quota", "remaining": 19, "limit": 20, "ownKey": True}]
    assert response.headers["X-Quota-Remaining"] == "19" and response.headers["X-Quota-Limit"] == "20"


def test_rejected_user_key_is_reported_in_the_streamed_answer(monkeypatch):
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


def test_no_notice_when_nothing_was_rejected():
    assert chat_routes._key_notice(None) == ""
    assert chat_routes._key_notice(UserLLMKeys(gemini="user-gemini-key-0123456789")) == ""
    both = UserLLMKeys(gemini="user-gemini-key-0123456789", groq="user-groq-key-0123456789")
    both.note_rejected("gemini")
    both.note_rejected("groq")
    assert "Gemini and Groq" in chat_routes._key_notice(both)


def test_buffered_cached_answer_excludes_request_specific_key_warning(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from api.request_context import RequestContext
    from pipeline.memory.response_cache import ResponseCache
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("AURA_INJECT_USER_MEMORY", "false")
    keys = UserLLMKeys(gemini="offline", rejected=["gemini"])
    monkeypatch.setattr(chat_routes, "load_keys", lambda erp: keys if erp == "one" else None)
    monkeypatch.setattr(chat_routes, "_scope_resolver", SimpleNamespace(resolve=lambda i, r: RequestContext(i, r, None)))
    cache = ResponseCache()
    rows = {}
    cache._r = SimpleNamespace(get=rows.get, set=lambda key, value, ex: rows.__setitem__(key, value))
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
def test_shared_limit_and_cache_at_zero(monkeypatch, stream):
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
def test_failed_chat_refunds_user_and_shared_quota(monkeypatch, stream, throws):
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
def test_deadline_returns_before_stalled_worker_releases_slot(monkeypatch, stream):
    import threading
    from types import SimpleNamespace
    release = threading.Event()
    entered = threading.Event()
    def stall(**kwargs):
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


def test_silent_stream_disconnect_stops_next_provider_call_and_refunds(monkeypatch):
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


def test_disconnect_after_the_answer_was_generated_still_uses_the_question(monkeypatch):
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
def test_failed_turn_trace_hides_signed_in_questions(monkeypatch, identity, private):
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
def test_stream_error_contains_only_public_code(monkeypatch, throws):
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


def test_planning_clarification_refunds_quota_and_skips_cache(monkeypatch):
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
