import json
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from pipeline.inference_router import InferenceRouter, ProvidersRateLimited
from pipeline.exceptions import RAGPipelineError
from pipeline.model_call_budget import model_call_budget, budget_snapshot
from pipeline.performance.contracts import DataClass, InferenceTask, TaskType, TokenUsage
from pipeline.performance.model_profiles import ModelProfile, Pricing
from pipeline.performance.profiling import profiled, request_trace


@pytest.fixture
def router(monkeypatch):
    InferenceRouter._reset_for_tests()
    monkeypatch.setenv("GROQ_API_KEY", "mock-groq")
    monkeypatch.setenv("GEMINI_API_KEY", "mock-gemini")
    monkeypatch.setenv("GROQ_API_KEYS", "")
    monkeypatch.setenv("GEMINI_API_KEYS", "")
    monkeypatch.setenv("GROQ_MODEL", "chat-groq")
    monkeypatch.setenv("GEMINI_MODEL", "chat-gemini")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq,gemini")
    monkeypatch.delenv("AURA_MODEL_PROFILES", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)
    yield InferenceRouter
    InferenceRouter._reset_for_tests()


def profile(provider="groq", **changes):
    return {
        "provider": provider, "model": f"chat-{provider}", "revision": "fixture-1",
        "context_window": 12000, "max_output_tokens": 6000,
        "tasks": ["generation"], "data_classes": ["restricted"],
        "key_sources": ["platform"], "evaluated_languages": ["gu", "hi"],
        "evaluated_complexity": 3, "supports_structured": True,
        "supports_tools": True, "supports_streaming": True, **changes,
    }


def install(router, handler):
    for provider in ("groq", "gemini"):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        router._http[provider] = client


def completion():
    return httpx.Response(200, json={
        "id": "fixture", "object": "chat.completion", "created": 0, "model": "fixture",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "yes"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 17, "completion_tokens": 5, "total_tokens": 22},
    })


def invoke(client, **kwargs):
    return client.chat.completions.create(
        max_tokens=32, messages=[{"role": "user", "content": "IE406 ગુજરાતીમાં"}], **kwargs,
    )


@pytest.mark.parametrize("change", [
    {"data_classes": ["public"]}, {"key_sources": ["user"]}, {"tasks": ["safety"]},
    {"evaluated_languages": []}, {"supports_structured": False}, {"context_window": 32},
    {"max_output_tokens": 4}, {"enabled": False}, {"evaluated_complexity": 1},
])
def test_capability_or_policy_failure_never_reaches_wire(router, monkeypatch, change):
    monkeypatch.setenv("AURA_MODEL_PROFILES", json.dumps({"version": "test", "models": [
        profile(**change), profile("gemini"),
    ]}))
    hits = []
    install(router, lambda request: hits.append(request.url.host) or completion())

    @profiled("generation", InferenceTask(TaskType.GENERATION, DataClass.RESTRICTED, 2))
    def run():
        return router.call_with_rotation(
            lambda client: invoke(client, response_format={"type": "json_object"}),
        )

    with model_call_budget(6):
        assert run().choices[0].message.content == "yes"
        assert budget_snapshot()["provider_attempts"] == 1
    assert hits == ["generativelanguage.googleapis.com"]


def test_eligible_models_rank_by_configured_latency(router, monkeypatch):
    monkeypatch.setenv("AURA_MODEL_PROFILES", json.dumps({"version": "test", "models": [
        profile(evaluated_p95_ms=500), profile("gemini", evaluated_p95_ms=100),
    ]}))
    hits = []
    install(router, lambda request: hits.append(request.url.host) or completion())
    with model_call_budget(6):
        router.call_with_rotation(invoke)
    assert hits == ["generativelanguage.googleapis.com"]


@pytest.mark.parametrize("value", ["{", '{"version":"test","models":[]}', '{"models":[]}'])
def test_invalid_or_empty_explicit_policy_fails_closed(router, monkeypatch, value):
    monkeypatch.setenv("AURA_MODEL_PROFILES", value)
    install(router, lambda _: pytest.fail("configured policy failed open"))
    with model_call_budget(6), pytest.raises(RAGPipelineError):
        router.call_with_rotation(invoke)


def test_two_concurrent_requests_cannot_claim_the_last_rpm_slot(router, monkeypatch):
    monkeypatch.setenv("LLM_GROQ_CALLS_PER_MINUTE", "1")
    monkeypatch.delenv("GEMINI_API_KEY")
    barrier = Barrier(2)
    hits = []
    install(router, lambda request: hits.append(request.url.host) or completion())

    def run():
        with model_call_budget(6):
            barrier.wait(timeout=2)
            try:
                router.call_with_rotation(invoke)
            except ProvidersRateLimited:
                return "busy"
            return "ok"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(lambda _: run(), range(2)))
    assert sorted(outcomes) == ["busy", "ok"]
    assert hits == ["api.groq.com"]


def test_rate_limit_and_fallback_are_one_logical_call(router):
    hits = []

    def transport(request):
        hits.append(request.url.host)
        if request.url.host == "api.groq.com":
            return httpx.Response(429, json={"error": {"message": "cool down"}}, headers={"Retry-After": "5"})
        return completion()

    install(router, transport)
    with model_call_budget(2):
        assert router.call_with_rotation(invoke).choices[0].message.content == "yes"
        summary = budget_snapshot()
        assert summary["logical_calls"] == 1 and summary["provider_attempts"] == 2
        assert summary["input_tokens"] == 17
    assert hits == ["api.groq.com", "generativelanguage.googleapis.com"]


def test_midstream_close_settles_usage_and_does_not_leak_provider_slot(router, monkeypatch):
    from pipeline.performance import admission

    monkeypatch.setenv("LLM_GROQ_MAX_ACTIVE", "1")
    monkeypatch.setattr(admission, "_provider_slots", {})
    monkeypatch.delenv("GEMINI_API_KEY")
    data = (
        'data: {"id":"x","object":"chat.completion.chunk","created":0,"model":"mock",'
        '"choices":[{"index":0,"delta":{"content":"sent"}}]}\n\n'
    )
    install(router, lambda _: httpx.Response(200, text=data, headers={"Content-Type": "text/event-stream"}))
    with request_trace("test") as (trace, _), model_call_budget(6):
        stream = router.call_with_rotation(lambda client: invoke(client, stream=True))
        assert next(stream).choices[0].delta.content == "sent"
        assert trace.first_model_ms is not None and trace.first_safe_ms is None
        with pytest.raises(RAGPipelineError):
            router.call_with_rotation(invoke)
        stream.close()
        assert budget_snapshot()["reserved_output"] == 0
        assert budget_snapshot()["unknown_output_attempts"] == 1
        with router.call_with_rotation(lambda client: invoke(client, stream=True)):
            pass


@pytest.mark.parametrize(("usage", "cost"), [
    (TokenUsage(1000, 500, 200), .0033),
    (TokenUsage(1000, 500), None),
    (TokenUsage(None, 500), None),
])
def test_cost_uses_configured_cached_and_uncached_rates(usage, cost):
    pricing = Pricing(version="2026-01", currency="USD", effective_date="2026-01-01",
                      input_per_million=2, output_per_million=3, cached_input_per_million=1)
    assert pricing.cost(usage) == (pytest.approx(cost) if cost is not None else None)


def test_price_and_model_profiles_reject_invalid_values():
    with pytest.raises(ValueError):
        ModelProfile.model_validate(profile(context_window=-1))


def test_provider_tpm_claim_is_atomic_and_expires(router, monkeypatch):
    from types import SimpleNamespace

    clock = [1000.0]
    monkeypatch.setattr("pipeline.inference_router.time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setenv("LLM_GROQ_TOKENS_PER_MINUTE", "100")
    monkeypatch.delenv("GEMINI_API_KEY")
    hits = []
    install(router, lambda request: hits.append(request.url.host) or completion())
    barrier = Barrier(2)

    def run():
        with model_call_budget(6):
            barrier.wait(timeout=2)
            try:
                router.call_with_rotation(invoke)
            except ProvidersRateLimited:
                assert budget_snapshot()["provider_attempts"] == 0
                return "busy"
            return "ok"

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(lambda _: run(), range(2))) == ["busy", "ok"]
    assert len(hits) == 1
    clock[0] += 60
    with model_call_budget(6):
        router.call_with_rotation(invoke)
    assert len(hits) == 2


def test_retry_after_allows_a_single_probe_on_expiry(router, monkeypatch):
    from threading import Event
    from types import SimpleNamespace

    clock = [1000.0]
    monkeypatch.setattr("pipeline.inference_router.time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.delenv("GEMINI_API_KEY")
    started, release = Event(), Event()
    hits = []

    def transport(request):
        hits.append(request.url.host)
        if len(hits) == 1:
            return httpx.Response(429, json={"error": {"message": "quota"}}, headers={"Retry-After": "5"})
        if len(hits) == 2:
            started.set()
            assert release.wait(3)
        return completion()

    install(router, transport)

    def run():
        with model_call_budget(6):
            return router.call_with_rotation(invoke)

    with pytest.raises(ProvidersRateLimited):
        run()
    clock[0] += 4
    with pytest.raises(ProvidersRateLimited):
        run()
    clock[0] += 1
    with ThreadPoolExecutor(max_workers=1) as executor:
        probe = executor.submit(run)
        assert started.wait(3)
        try:
            with pytest.raises(RAGPipelineError, match="probe already"):
                run()
            assert len(hits) == 2
        finally:
            release.set()
        assert probe.result(3).choices[0].message.content == "yes"
    assert run().choices[0].message.content == "yes"
    assert len(hits) == 3


def test_cost_cap_rotates_before_the_expensive_candidate_dispatches(router, monkeypatch):
    from pipeline.model_call_budget import CostLimit, ResourceLimits

    fixture_price = {
        "version": "fixture", "currency": "USD", "effective_date": "2026-01-01",
        "input_per_million": 1, "output_per_million": 1,
    }
    monkeypatch.setenv("AURA_MODEL_PROFILES", json.dumps({"version": "test", "models": [
        profile(pricing={**fixture_price, "input_per_million": 1000}),
        profile("gemini", pricing=fixture_price),
    ]}))
    hits = []
    install(router, lambda request: hits.append(request.url.host) or completion())
    with model_call_budget(6, resources=ResourceLimits(cost=CostLimit("USD", .009))):
        assert router.call_with_rotation(invoke).choices[0].message.content == "yes"
        assert budget_snapshot()["charged_cost"] == pytest.approx(.000022)
        assert budget_snapshot()["reserved_cost"] == 0
        assert budget_snapshot()["provider_attempts"] == 1
    assert hits == ["generativelanguage.googleapis.com"]


def test_waiting_provider_request_can_use_a_released_slot(router, monkeypatch):
    from threading import Event
    from pipeline.performance import admission

    monkeypatch.setattr(admission, "_provider_slots", {})
    monkeypatch.setenv("LLM_GROQ_MAX_ACTIVE", "1")
    monkeypatch.setenv("AURA_PROVIDER_WAIT_MS", "500")
    monkeypatch.delenv("GEMINI_API_KEY")
    first_has_slot, release_first = Event(), Event()
    hits = []

    def transport(request):
        hits.append(request.url.host)
        if len(hits) == 1:
            first_has_slot.set()
            assert release_first.wait(2)
        return completion()

    install(router, transport)

    def run():
        with model_call_budget(6):
            return router.call_with_rotation(invoke)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(run)
        assert first_has_slot.wait(2)
        second = executor.submit(run)
        import time
        limit = time.monotonic() + 1
        try:
            while not admission._provider_waiters.get("groq") and time.monotonic() < limit:
                time.sleep(.001)
            assert admission._provider_waiters["groq"] == 1
        finally:
            release_first.set()
        assert first.result(2).choices[0].message.content == "yes"
        assert second.result(2).choices[0].message.content == "yes"
    assert len(hits) == 2
    assert admission._provider_waiters["groq"] == 0


def test_profile_enabled_stream_usage_is_recorded_once_for_the_owner(router, monkeypatch):
    from pipeline.llm_context import UserLLMKeys, bind_user_keys, reset_user_keys

    monkeypatch.setenv("AURA_MODEL_PROFILES", json.dumps({"version": "test", "models": [
        profile(key_sources=["user"], supports_stream_usage=True),
    ]}))
    recorded = []
    monkeypatch.setattr("pipeline.user_llm_keys.record_key_usage", lambda key, p, c: recorded.append((key, p, c)))

    def transport(request):
        assert json.loads(request.content)["stream_options"] == {"include_usage": True}
        event = {
            "id": "fixture", "object": "chat.completion.chunk", "created": 0, "model": "mock",
            "choices": [], "usage": {"prompt_tokens": 17, "completion_tokens": 5, "total_tokens": 22},
        }
        return httpx.Response(
            200, text=f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n",
            headers={"Content-Type": "text/event-stream"},
        )

    install(router, transport)
    key_context = bind_user_keys(UserLLMKeys(groq_keys=(("owner-key", "mock-owner"),)))
    try:
        with model_call_budget(6):
            with router.call_with_rotation(lambda client: invoke(client, stream=True)) as stream:
                assert recorded == []
                assert list(stream)[0].usage.total_tokens == 22
            assert budget_snapshot()["input_tokens"] == 17
    finally:
        reset_user_keys(key_context)
    assert recorded == [("owner-key", 17, 5)]
