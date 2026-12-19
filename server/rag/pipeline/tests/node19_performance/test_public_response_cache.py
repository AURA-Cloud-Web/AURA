import asyncio
import time
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from api.auth import Identity
from api.routes import chat_routes
from api.schemas import ChatRequest
from pipeline.caching import public_response
from pipeline.caching.backend import InMemoryCacheBackend
from pipeline.caching.engine import CacheEngine
from pipeline.caching.schemas import CacheConfig, CacheDependencyVersions


@pytest.fixture
def cache(monkeypatch):
    engine = CacheEngine(config=CacheConfig(hmac_secret="fixture"), backend=InMemoryCacheBackend())
    options = CacheDependencyVersions(
        knowledge_base="fixture-v1", authorization_policy="verified", response_validator="checked",
    )
    monkeypatch.setenv("REDIS_URL", "redis://fixture.invalid")
    monkeypatch.setenv("AURA_NODE18_CACHE_SECRET", "fixture")
    monkeypatch.setattr(public_response, "public_cache_versions", lambda: options)
    monkeypatch.setattr(public_response, "_engine", lambda *args: engine)
    return engine, options


def result(**kwargs):
    return {"cache_eligibility": {"eligible": True}, **kwargs}


PAYLOAD = {"answer": "Library hours", "sources": [{"path": "data/library.md"}]}


@pytest.mark.parametrize("stream", [False, True])
def test_guest_routes_reuse_a_validated_node18_entry(cache, monkeypatch, stream):
    async def _run():
        query = "When does the library open?"
        turn = public_response.PublicResponseTurn.prepare(query, role="guest", scope={})
        assert await turn.store(result(), PAYLOAD)
        monkeypatch.setattr(chat_routes, "_prepare_request", AsyncMock(
            return_value=(([], None, None, "guest", 3, None), {}),
        ))
        monkeypatch.setattr(chat_routes, "peek_remaining", lambda *args: 3)
        monkeypatch.setattr(chat_routes, "record_query_trace_async", lambda **kwargs: None)
        monkeypatch.setattr(chat_routes, "get_response_cache", lambda: pytest.fail("used legacy Redis"))
        route = chat_routes.chat_stream if stream else chat_routes.chat
        response = await route(None, ChatRequest(question=query), Identity(erp_id="guest", role="guest"))
        if stream:
            events = [event async for event in response.body_iterator]
            assert any("Library hours" in event for event in events)
        else:
            assert response["answer"] == PAYLOAD["answer"]
            assert response["quota_remaining"] == 3
        assert cache[0].metrics.build_diagnostics(circuit_breaker_open=False).total_useful_hits == 1

    asyncio.run(_run())


@pytest.mark.parametrize(("role", "scope"), [
    ("student", {}), ("faculty", {}), ("guest", None), ("guest", {"campus_pulse": {"version": 1}}),
])
def test_node18_cache_does_not_admit_non_guest_or_scoped_traffic(cache, role, scope):
    assert public_response.PublicResponseTurn.prepare("Hours", role=role, scope=scope) is None


@pytest.mark.parametrize("turn_result", [
    {}, result(action_required={"type": "connect"}), result(is_personal_data=True),
    result(needs_clarification=True), {"cache_eligibility": {"eligible": True, "contains_side_effect_result": True}},
])
def test_node18_cache_rejects_nonpublic_or_unvalidated_outcomes(cache, turn_result):
    async def _run():
        turn = public_response.PublicResponseTurn.prepare("Hours", role="guest", scope={})
        assert not await turn.store(turn_result, PAYLOAD)
        assert await turn.lookup() is None

    asyncio.run(_run())


def test_version_change_prevents_stale_publication_and_replay(cache, monkeypatch):
    async def _run():
        _, versions = cache
        saved = public_response.PublicResponseTurn.prepare("Saved?", role="guest", scope={})
        racing = public_response.PublicResponseTurn.prepare("Racing?", role="guest", scope={})
        assert await saved.store(result(), PAYLOAD)
        monkeypatch.setattr(
            public_response, "public_cache_versions", lambda: replace(versions, knowledge_base="fixture-v2"),
        )
        assert not await racing.store(result(), PAYLOAD)
        refreshed = public_response.PublicResponseTurn.prepare("Saved?", role="guest", scope={})
        assert await refreshed.lookup() is None

    asyncio.run(_run())


def test_node18_cache_keeps_literal_queries_distinct(cache):
    async def _run():
        first = public_response.PublicResponseTurn.prepare("What are B.Tech. fees?", role="guest", scope={})
        second = public_response.PublicResponseTurn.prepare("what are B.Tech. fees?", role="guest", scope={})
        assert await first.store(result(), PAYLOAD)
        assert await second.lookup() is None

    asyncio.run(_run())


def test_bad_node18_version_skips_cache_without_entering_legacy_cache(cache, monkeypatch):
    async def _run():
        def unavailable():
            raise RuntimeError("invalid manifest")

        monkeypatch.setattr(public_response, "public_cache_versions", unavailable)
        monkeypatch.setattr(chat_routes, "get_response_cache", lambda: pytest.fail("used legacy Redis"))

        found = await chat_routes._lookup_response_cache(
            ChatRequest(question="Library hours?"), Identity(erp_id="guest", role="guest"), {}, time.monotonic() + 1,
        )
        assert found == (None, None, None)

    asyncio.run(_run())
