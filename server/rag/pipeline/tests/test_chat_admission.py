"""Admission-control / load-shedding tests for the chat endpoints.

Verifies that when every concurrency slot is taken, a new request waits only up
to CHAT_QUEUE_WAIT_TIMEOUT and is then rejected with a retryable 503 — instead
of queueing unbounded — and that the slot is always released on exit.
"""

import asyncio
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api.routes import chat_routes


def test_acquire_chat_slot_sheds_load_with_retryable_503(monkeypatch):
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


def test_chat_slot_acquires_and_releases(monkeypatch):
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


def test_chat_slot_releases_even_when_body_raises(monkeypatch):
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
def test_cached_chat_uses_worker_threads_for_redis(monkeypatch, stream):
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
        await route(None, ChatRequest(question="example"), Identity(erp_id="guest", role="guest"))
        return threading.get_ident()

    loop_thread = asyncio.run(scenario())
    assert [name for name, _ in operations] == ["get", "remaining"]
    assert all(thread != loop_thread for _, thread in operations)


def test_cancelled_chat_refunds_after_pending_quota_reserve(monkeypatch):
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


class _Aura:
    def ask(self, **kwargs):
        return {"answer": "hi", "sources": []}


def _stub_stream_pipeline(monkeypatch):
    monkeypatch.setenv("AURA_QUOTA_NO_KEY", "100")
    monkeypatch.setattr(chat_routes, "load_keys", lambda erp_id: None)
    monkeypatch.setattr(chat_routes, "resolve_effective_role", lambda identity: identity.role)
    monkeypatch.setattr(chat_routes, "get_conversation_memory", lambda: _ConvMem())
    monkeypatch.setattr(chat_routes, "get_user_memory_store", lambda: _UserMem())
    monkeypatch.setattr(chat_routes, "get_aura", lambda: _Aura())


def test_chat_stream_releases_slot_after_completion(monkeypatch):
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
