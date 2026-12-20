"""Consolidated Node 19 public-response cache and integration tests."""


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
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Barrier, Event
from types import SimpleNamespace
from starlette.responses import StreamingResponse
from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.model_call_budget import model_call_budget, reuse_query_embedding
from pipeline.performance.profiling import PerformanceTrace, current_trace, profile_graph, profile_http
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.retriever import Retriever




# ── test_public_response_cache ──

def result(**kwargs):
    return {"cache_eligibility": {"eligible": True}, **kwargs}

PAYLOAD = {"answer": "Library hours", "sources": [{"path": "data/library.md"}]}


def test_graph_trace_records_degraded_outcome(monkeypatch):
    observed = []
    original = PerformanceTrace.finish

    def capture(self, status="completed"):
        observed.append(status)
        return original(self, status)

    monkeypatch.setattr(PerformanceTrace, "finish", capture)

    @profile_graph
    def run():
        return {"answer": "Limited evidence", "status": "degraded"}

    assert run()["status"] == "degraded"
    assert observed == ["degraded"]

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

class TestPublicResponseCache:
    @pytest.mark.parametrize("stream", [False, True])
    def test_guest_routes_reuse_a_validated_node18_entry(self, cache, monkeypatch, stream):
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
    def test_node18_cache_does_not_admit_non_guest_or_scoped_traffic(self, cache, role, scope):
        assert public_response.PublicResponseTurn.prepare("Hours", role=role, scope=scope) is None

    @pytest.mark.parametrize("turn_result", [
        {}, result(action_required={"type": "connect"}), result(is_personal_data=True),
        result(needs_clarification=True), {"cache_eligibility": {"eligible": True, "contains_side_effect_result": True}},
    ])
    def test_node18_cache_rejects_nonpublic_or_unvalidated_outcomes(self, cache, turn_result):
        async def _run():
            turn = public_response.PublicResponseTurn.prepare("Hours", role="guest", scope={})
            assert not await turn.store(turn_result, PAYLOAD)
            assert await turn.lookup() is None

        asyncio.run(_run())

    def test_version_change_prevents_stale_publication_and_replay(self, cache, monkeypatch):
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

    def test_node18_cache_keeps_literal_queries_distinct(self, cache):
        async def _run():
            first = public_response.PublicResponseTurn.prepare("What are B.Tech. fees?", role="guest", scope={})
            second = public_response.PublicResponseTurn.prepare("what are B.Tech. fees?", role="guest", scope={})
            assert await first.store(result(), PAYLOAD)
            assert await second.lookup() is None

        asyncio.run(_run())

    def test_bad_node18_version_skips_cache_without_entering_legacy_cache(self, cache, monkeypatch):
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


# ── test_integration ──

def evidence(**overrides):
    return {
        "chunk_id": "ie406-grading", "title": "IE406 grading", "relative_path": "policy/ie406.md",
        "authorization": ["public"], "start_line": 5, "end_line": 10,
        "academic_year": "2026-27", "admission_batch": "2024", "semester": "Autumn",
        "text": "IE406 Autumn 2026–27 grading applies to the 2024 batch and excludes the lab.",
        **overrides,
    }

class TestIntegration:
    @pytest.mark.parametrize("change", [
        {"academic_year": "2025-26"}, {"admission_batch": "2025"}, {"semester": "Winter"},
        {"start_line": 50, "end_line": 55}, {"relative_path": "other/ie406.md"},
        {"text": "IE406 Autumn 2026–27 grading includes the lab."}, {"authorization": ["faculty"]},
    ])
    def test_distinct_evidence_survives_deduplication(self, monkeypatch, change):
        monkeypatch.setenv("AURA_DEDUP_EVIDENCE", "true")
        chunks = [{"id": "same", "metadata": evidence()}, {"id": "same", "metadata": evidence(**change)}]
        result = ContextBuilder().build(chunks)
        assert result["included"] == [0, 1]
        assert "excludes the lab" in result["context"]
        assert set(result["evidence_texts"]) == {1, 2}

    def test_deduplication_preserves_citations_and_requirement_assignments(self, monkeypatch):
        monkeypatch.setenv("AURA_DEDUP_EVIDENCE", "true")
        item = {"id": "same", "metadata": evidence(), "questions": [1]}
        result = ContextBuilder().build([item, dict(item), {**item, "questions": [2]}])
        assert result["included"] == [0, 2]
        assert result["citation_map"] == {1: 0, 2: 0}
        assert 'q="1"' in result["context"] and 'q="2"' in result["context"]
        assert result["sources"][0]["path"] == "policy/ie406.md"

    def test_dense_and_lexical_overlap_and_keep_authorization_filters(self, monkeypatch):
        monkeypatch.setenv("AURA_PARALLEL_DENSE", "true")
        both = Barrier(2)
        filters = {"authorization": {"$in": ["student"]}, "academic_year": "2026-27"}
        seen = []

        def dense(**kwargs):
            both.wait(timeout=1)
            seen.append(kwargs["filter"])
            return {"matches": []}

        def lexical(**kwargs):
            both.wait(timeout=1)
            assert kwargs["allowed_roles"] == ["student"]
            seen.append(kwargs["metadata_filter"])
            return [{"id": "local", "score": 1.0, "metadata": evidence()}]

        retriever = object.__new__(Retriever)
        retriever.embed_query = lambda _: [1.0]
        retriever.index = SimpleNamespace(query=dense)
        retriever.bm25 = SimpleNamespace(retrieve=lexical)
        with model_call_budget(6):
            hits = retriever._retrieve("grading", metadata_filter=filters, allowed_roles=["student"])
        assert [hit["id"] for hit in hits] == ["local"]
        assert seen == [filters, filters]

    def test_failed_dense_branch_preserves_the_lexical_answer(self, monkeypatch):
        monkeypatch.setenv("AURA_PARALLEL_DENSE", "true")

        def dense(**_):
            raise ConnectionError("offline")

        retriever = object.__new__(Retriever)
        retriever.embed_query = lambda _: [1.0]
        retriever.index = SimpleNamespace(query=dense)
        retriever.bm25 = SimpleNamespace(retrieve=lambda **_: [{"id": "local", "score": 1, "metadata": evidence()}])
        with model_call_budget(6):
            hits = retriever._retrieve("grading", metadata_filter={"authorization": "public"}, allowed_roles=["public"])
        assert [hit["id"] for hit in hits] == ["local"]

    def test_parallel_embedding_consumers_share_one_computation(self):
        started = Event()
        finish = Event()
        calls = []

        def compute():
            calls.append(1)
            started.set()
            assert finish.wait(2)
            return [1.0]

        def lookup():
            return reuse_query_embedding(("model", "query"), compute)

        with model_call_budget(6), ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(copy_context().run, lookup)
            assert started.wait(2)
            second = pool.submit(copy_context().run, lookup)
            finish.set()
            assert first.result(timeout=2) == second.result(timeout=2) == [1.0]
        assert calls == [1]

    def test_graph_streams_the_answer_without_private_data(self):
        emitted = []

        def generate(**kwargs):
            for piece in ("Verified ", "coursework. ", "Student 2024", "01002"):
                kwargs["on_delta"](piece)
            assert emitted == ["Verified ", "coursework. "]  # visible before generation ends
            return "Verified coursework. Student 202401002"

        result = AuraChatGraph._n_generate(
            SimpleNamespace(generator=SimpleNamespace(generate=generate)),
            {"query": "What coursework is required?", "query_type": "PUBLIC", "on_delta": emitted.append},
        )
        assert "".join(emitted) == result["result"]["answer"]
        assert "202401002" not in "".join(emitted)

    def test_sse_timer_ignores_non_content_events(self):
        async def run():
            seen = {}

            @profile_http("chat_stream")
            async def handler():
                seen["trace"] = current_trace()

                async def events():
                    yield 'data: {"type": "quota", "remaining": 3}\n\n'
                    yield 'data: {"type": "text-delta", "delta": "answer"}\n\n'

                return StreamingResponse(events())

            response = await handler()
            iterator = response.body_iterator
            await anext(iterator)
            assert seen["trace"].first_safe_ms is None
            await anext(iterator)
            assert seen["trace"].first_safe_ms is not None
            await iterator.aclose()

        asyncio.run(run())

    def test_prompt_rollout_changes_existing_response_cache_namespace(self, monkeypatch):
        from pipeline.memory.response_cache import _cache_version
        monkeypatch.setenv("AURA_COMPACT_PROMPT", "false")
        previous = _cache_version()
        monkeypatch.setenv("AURA_COMPACT_PROMPT", "true")
        assert _cache_version() != previous

    def test_graph_uses_node17_credential_check_before_streaming(self):
        emitted = []

        def generate(**kwargs):
            for piece in ("Bea", "rer fixture-", "credential-for-validation", " and more"):
                kwargs["on_delta"](piece)
            return "Bearer fixture-credential-for-validation"

        out = AuraChatGraph._n_generate(
            SimpleNamespace(generator=SimpleNamespace(generate=generate)),
            {"query": "Summarize the public policy", "query_type": "PUBLIC", "on_delta": emitted.append},
        )["result"]
        assert not emitted
        assert out["status"] == "failed"
        assert out["cache_eligibility"]["eligible"] is False
        assert "fixture-credential" not in out["answer"]
