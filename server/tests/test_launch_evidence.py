"""Capture real pipeline boundaries without a graph, credentials or network."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rag/eval"))
from launch_evidence import capture_turn, source_records
from launch_pacing import EvaluationBudgetExceeded, ProviderPacer
from pipeline.generation.answer_generator import AnswerGenerator
from pipeline.inference_router import GEMINI, GROQ, _Candidate, _Completions
from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.retrieval.context_builder import ContextBuilder


def test_capture_keeps_context_sources_and_usage_but_not_request_or_reasoning(monkeypatch):
    def build(self, chunks):
        return {"context": "<context>Public fact</context>", "sources": [{"url": "https://example.org", "key": "secret"}],
                "citation_map": {1: 0}, "included": [0]}
    def generate(self, query, context, **kwargs):
        return "Answer"
    monkeypatch.setattr(ContextBuilder, "build", build)
    monkeypatch.setattr(AnswerGenerator, "generate", generate)
    usage = SimpleNamespace(prompt_tokens=10, completion_tokens=2, total_tokens=12)
    raw = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kwargs: SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="Answer", tool_calls=None))],
        usage=usage,
        reasoning="private reasoning",
    ))))
    client = _Completions(raw, _Candidate(GROQ, "synthetic-secret", "platform"))
    builder, generator = ContextBuilder.__new__(ContextBuilder), AnswerGenerator.__new__(AnswerGenerator)
    with capture_turn() as evidence:
        with ContextThreadPoolExecutor(max_workers=1) as pool:
            built = pool.submit(builder.build, [{"id": "public-1"}]).result()
        generator.generate("Question", built["context"], profile={"key": "secret"})
        client.create(model="ignored", messages=[{"content": "sensitive-placeholder"}])
    assert evidence["retrieval_contexts"][0]["included_chunk_ids"] == ["public-1"]
    assert evidence["retrieval_contexts"][0]["sources"] == [{"url": "https://example.org"}]
    assert evidence["generation_contexts"] == [{"query": "Question", "context": built["context"]}]
    assert evidence["provider_calls"][0]["usage"]["total_tokens"] == 12
    assert "secret" not in str(evidence) and "reasoning" not in str(evidence) and "sensitive-placeholder" not in str(evidence)
    assert ContextBuilder.build is build and AnswerGenerator.generate is generate


def test_capture_restores_hooks_and_records_only_safe_error_fields(monkeypatch):
    original = ContextBuilder.build
    def fail(self, **kwargs):
        error = RuntimeError("sensitive-placeholder")
        error.status_code = 429
        raise error
    monkeypatch.setattr(_Completions, "create", fail)
    client = _Completions(None, _Candidate(GROQ, "synthetic-secret", "platform"))
    with pytest.raises(RuntimeError), capture_turn() as evidence:
        client.create(messages=[])
    assert ContextBuilder.build is original and _Completions.create is fail
    assert evidence["provider_calls"][0].pop("elapsed_seconds") >= 0
    assert evidence["provider_calls"] == [{"provider": "groq", "model": GROQ.default_model,
                                           "error_type": "RuntimeError", "status": 429}]


def test_source_projection_ignores_unknown_fields():
    assert source_records([{"url": "https://example.org", "path": "data/public.md", "api_key": "secret"}]) == [
        {"url": "https://example.org", "path": "data/public.md"}]


def test_capture_keeps_candidate_stages_and_restores_hook(monkeypatch):
    from pipeline.retrieval import planned_retrieval
    stages = {"queries": [{"dense": [{"id": "one", "rank": 1, "score": .8}]}], "selected": []}
    def retrieve(*args, **kwargs):
        return {"retrieval_stages": stages, "degraded": ["reranker_unavailable"],
                "abstention_reason": "reranker_unavailable", "api_key": "do-not-record"}
    monkeypatch.setattr(planned_retrieval, "retrieve_planned", retrieve)
    with capture_turn() as evidence:
        planned_retrieval.retrieve_planned(None, {})
    assert evidence["retrieval_stages"] == [{"candidates": stages, "queries": [], "degraded": ["reranker_unavailable"],
                                             "abstention_reason": "reranker_unavailable"}]
    assert "do-not-record" not in str(evidence)
    assert planned_retrieval.retrieve_planned is retrieve


@pytest.mark.parametrize("provider", [GROQ, GEMINI])
@pytest.mark.parametrize("tier", ["utility", "answer", None])
def test_evidence_matches_selected_wire_model(monkeypatch, provider, tier):
    monkeypatch.setenv(f"{provider.name.upper()}_MODEL", "answer-test")
    monkeypatch.setenv(f"{provider.name.upper()}_UTILITY_MODEL", "utility-test")
    requests = []
    def create(**kwargs):
        requests.append(kwargs)
        return SimpleNamespace(
            usage=None,
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok", tool_calls=None))],
        )
    raw = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    client = _Completions(raw, _Candidate(provider, "synthetic-test-key", "user"))
    with capture_turn() as evidence:
        client.create(model="ignored", messages=[], extra_body={"aura_tier": tier, "aura_single_attempt": True})
    assert requests[0]["model"] == ("utility-test" if tier == "utility" else "answer-test")
    assert evidence["provider_calls"][0]["model"] == requests[0]["model"]


def test_pacing_rejection_is_recorded_before_any_provider_dispatch(monkeypatch):
    def should_not_run(self, **kwargs):
        pytest.fail("Provider dispatch must not run")
    monkeypatch.setattr(_Completions, "create", should_not_run)
    client = _Completions(None, _Candidate(GROQ, "synthetic-secret", "platform"))
    pacer = ProviderPacer(tokens_per_minute=100, max_request_tokens=100)
    with pytest.raises(EvaluationBudgetExceeded), capture_turn(pacer) as evidence:
        client.create(messages=[], max_tokens=100)
    assert evidence["provider_calls"][0]["error_type"] == "EvaluationBudgetExceeded"
    assert evidence["provider_calls"][0]["reservation_refusal"] == {
        "estimated_tokens": 229, "limit": 100, "reason": "request_ceiling"}
    assert evidence["pacing"]["reserved_tokens_total"] == 0
