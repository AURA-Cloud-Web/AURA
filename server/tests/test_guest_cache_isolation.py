import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from api.auth import Identity
from api.routes import chat_routes
from api.schemas import ChatRequest


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("context", [{"summary": "Prior context"}, {"userProfile": {"name": "Alice"}}, {"studentProfile": {"branch": "ICT"}}, {"history": [{"role": "user", "content": "Prior context"}]}])
def test_personalized_guests_bypass_cache_for_reads_and_writes(monkeypatch, streaming, context):
    from pipeline.rate_limiter import reset_store_for_tests
    reset_store_for_tests()
    body = ChatRequest(question="What are the fees?", **context)
    identity = Identity("GUEST", "guest")
    cache = MagicMock()
    cache.get.return_value = {"answer": "Other guest answer", "sources": [{"file": "public.md"}]}
    aura = SimpleNamespace(ask=lambda **kwargs: {"answer": "This guest answer", "sources": [{"file": "public.md"}]})
    memory = SimpleNamespace(summary_max_tokens=400, prepare=lambda summary, history: SimpleNamespace(
        summary=summary or "", history=history, summary_changed=False, folded_turns=0, should_fork=False,
    ))
    monkeypatch.setattr(chat_routes, "_resolve_request", lambda *args: ([turn.model_dump() for turn in body.history or []], None, None, identity.erp_id, 3, None))
    monkeypatch.setattr(chat_routes, "get_response_cache", lambda: cache)
    monkeypatch.setattr(chat_routes, "get_aura", lambda: aura)
    monkeypatch.setattr(chat_routes, "get_conversation_memory", lambda: memory)
    monkeypatch.setattr(chat_routes, "get_user_memory_store", lambda: SimpleNamespace(get=lambda *args, **kwargs: "", merge=lambda *args, **kwargs: None))
    monkeypatch.setattr(chat_routes, "record_query_trace_async", lambda **kwargs: None)

    async def run():
        monkeypatch.setattr(chat_routes, "chat_queue_lock", asyncio.Semaphore(1))
        if streaming:
            response = await chat_routes.chat_stream(None, body, identity)
            events = [event async for event in response.body_iterator]
            assert "This guest answer" in "".join(events)
        else:
            response = await chat_routes.chat(None, body, identity)
            assert response["answer"] == "This guest answer"
    asyncio.run(run())
    cache.get.assert_not_called()
    cache.set.assert_not_called()


def test_context_free_guest_requests_still_share_cache():
    assert chat_routes._is_shared_cache_request(ChatRequest(question="Fees?"), Identity("GUEST", "guest"))
    assert not chat_routes._is_shared_cache_request(ChatRequest(question="Fees?"), Identity("S1", "student"))
