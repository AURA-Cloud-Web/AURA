import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Barrier, Event
from types import SimpleNamespace

import pytest
from starlette.responses import StreamingResponse

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.model_call_budget import model_call_budget, reuse_query_embedding
from pipeline.performance.profiling import current_trace, profile_http
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.retriever import Retriever


def evidence(**overrides):
    return {
        "chunk_id": "ie406-grading", "title": "IE406 grading", "relative_path": "policy/ie406.md",
        "authorization": ["public"], "start_line": 5, "end_line": 10,
        "academic_year": "2026-27", "admission_batch": "2024", "semester": "Autumn",
        "text": "IE406 Autumn 2026–27 grading applies to the 2024 batch and excludes the lab.",
        **overrides,
    }


@pytest.mark.parametrize("change", [
    {"academic_year": "2025-26"}, {"admission_batch": "2025"}, {"semester": "Winter"},
    {"start_line": 50, "end_line": 55}, {"relative_path": "other/ie406.md"},
    {"text": "IE406 Autumn 2026–27 grading includes the lab."}, {"authorization": ["faculty"]},
])
def test_distinct_evidence_survives_deduplication(monkeypatch, change):
    monkeypatch.setenv("AURA_DEDUP_EVIDENCE", "true")
    chunks = [{"id": "same", "metadata": evidence()}, {"id": "same", "metadata": evidence(**change)}]
    result = ContextBuilder().build(chunks)
    assert result["included"] == [0, 1]
    assert "excludes the lab" in result["context"]
    assert set(result["evidence_texts"]) == {1, 2}


def test_deduplication_preserves_citations_and_requirement_assignments(monkeypatch):
    monkeypatch.setenv("AURA_DEDUP_EVIDENCE", "true")
    item = {"id": "same", "metadata": evidence(), "questions": [1]}
    result = ContextBuilder().build([item, dict(item), {**item, "questions": [2]}])
    assert result["included"] == [0, 2]
    assert result["citation_map"] == {1: 0, 2: 0}
    assert 'q="1"' in result["context"] and 'q="2"' in result["context"]
    assert result["sources"][0]["path"] == "policy/ie406.md"


def test_dense_and_lexical_overlap_and_keep_authorization_filters(monkeypatch):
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


def test_failed_dense_branch_preserves_the_lexical_answer(monkeypatch):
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


def test_parallel_embedding_consumers_share_one_computation():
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


def test_graph_emits_the_final_answer_and_discards_unvalidated_deltas():
    emitted = []

    def generate(**kwargs):
        kwargs["on_delta"]("Student 202401002 [99]")
        assert emitted == []
        return "Verified coursework [1]"

    result = AuraChatGraph._n_generate(
        SimpleNamespace(generator=SimpleNamespace(generate=generate)),
        {"query": "What coursework is required?", "query_type": "PUBLIC", "on_delta": emitted.append},
    )
    assert emitted == [result["result"]["answer"]]
    assert "202401002" not in emitted[0]


def test_sse_timer_ignores_non_content_events():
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


def test_prompt_rollout_changes_existing_response_cache_namespace(monkeypatch):
    from pipeline.memory.response_cache import _cache_version
    monkeypatch.setenv("AURA_COMPACT_PROMPT", "false")
    previous = _cache_version()
    monkeypatch.setenv("AURA_COMPACT_PROMPT", "true")
    assert _cache_version() != previous


def test_graph_uses_node17_credential_check_before_streaming():
    emitted = []

    def generate(**kwargs):
        kwargs["on_delta"]("Bearer fixture-credential-for-validation")
        return "Bearer fixture-credential-for-validation"

    out = AuraChatGraph._n_generate(
        SimpleNamespace(generator=SimpleNamespace(generate=generate)),
        {"query": "Summarize the public policy", "query_type": "PUBLIC", "on_delta": emitted.append},
    )["result"]
    assert not emitted
    assert out["status"] == "failed"
    assert out["cache_eligibility"]["eligible"] is False
    assert "fixture-credential" not in out["answer"]
