"""Consolidated Node 19 routing and resource-control tests."""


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
from contextvars import copy_context
from threading import Barrier, Event
import time
from types import SimpleNamespace
from pipeline.model_call_budget import (
    ModelBudgetExceeded, OptionalWorkUnavailable, ResourceLimits, budget_snapshot,
    charge_operation, logical_call, model_call_budget, planning_window, remaining_seconds,
    reserve_attempt, reuse_query_embedding,
)
from pipeline.performance.contracts import TokenUsage
from pipeline.performance.profiling import request_trace, track
from pipeline.token_budget import TokenBudget




# ── test_routing ──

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

class TestRouting:
    @pytest.mark.parametrize("change", [
        {"data_classes": ["public"]}, {"key_sources": ["user"]}, {"tasks": ["safety"]},
        {"evaluated_languages": []}, {"supports_structured": False}, {"context_window": 32},
        {"max_output_tokens": 4}, {"enabled": False}, {"evaluated_complexity": 1},
    ])
    def test_capability_or_policy_failure_never_reaches_wire(self, router, monkeypatch, change):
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

    def test_eligible_models_rank_by_configured_latency(self, router, monkeypatch):
        monkeypatch.setenv("AURA_MODEL_PROFILES", json.dumps({"version": "test", "models": [
            profile(evaluated_p95_ms=500), profile("gemini", evaluated_p95_ms=100),
        ]}))
        hits = []
        install(router, lambda request: hits.append(request.url.host) or completion())
        with model_call_budget(6):
            router.call_with_rotation(invoke)
        assert hits == ["generativelanguage.googleapis.com"]

    @pytest.mark.parametrize("value", ["{", '{"version":"test","models":[]}', '{"models":[]}'])
    def test_invalid_or_empty_explicit_policy_fails_closed(self, router, monkeypatch, value):
        monkeypatch.setenv("AURA_MODEL_PROFILES", value)
        install(router, lambda _: pytest.fail("configured policy failed open"))
        with model_call_budget(6), pytest.raises(RAGPipelineError):
            router.call_with_rotation(invoke)

    def test_two_concurrent_requests_cannot_claim_the_last_rpm_slot(self, router, monkeypatch):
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

    def test_rate_limit_and_fallback_are_one_logical_call(self, router):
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

    def test_midstream_close_settles_usage_and_does_not_leak_provider_slot(self, router, monkeypatch):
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
    def test_cost_uses_configured_cached_and_uncached_rates(self, usage, cost):
        pricing = Pricing(version="2026-01", currency="USD", effective_date="2026-01-01",
                          input_per_million=2, output_per_million=3, cached_input_per_million=1)
        assert pricing.cost(usage) == (pytest.approx(cost) if cost is not None else None)

    def test_price_and_model_profiles_reject_invalid_values(self):
        with pytest.raises(ValueError):
            ModelProfile.model_validate(profile(context_window=-1))

    def test_provider_tpm_claim_is_atomic_and_expires(self, router, monkeypatch):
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

    def test_retry_after_allows_a_single_probe_on_expiry(self, router, monkeypatch):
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

    def test_cost_cap_rotates_before_the_expensive_candidate_dispatches(self, router, monkeypatch):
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

    def test_waiting_provider_request_can_use_a_released_slot(self, router, monkeypatch):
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

    def test_profile_enabled_stream_usage_is_recorded_once_for_the_owner(self, router, monkeypatch):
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


# ── test_resources ──

class TestResources:
    @pytest.mark.parametrize(("actual", "known", "unknown", "estimated"), [
        (None, None, 1, 45), (0, 0, 0, 0), (18, 18, 0, 0), (56, 56, 0, 0),
    ])
    def test_actual_and_unknown_tokens_reconcile_independently(self, actual, known, unknown, estimated):
        with model_call_budget(6):
            with logical_call():
                reservation = reserve_attempt(45, 20)
                assert budget_snapshot()["reserved_input"] == 45
                reservation.settle(TokenUsage(actual, 3, 2))
                reservation.settle(TokenUsage(99, 99))
            report = budget_snapshot()
        assert report["logical_calls"] == report["provider_attempts"] == 1
        assert report["input_tokens"] == known
        assert report["unknown_input_attempts"] == unknown
        assert report["estimated_unknown_input"] == estimated
        assert report["output_tokens"] == 3
        assert report["cached_input_tokens"] == 2
        assert report["reserved_input"] == report["reserved_output"] == 0

    @pytest.mark.parametrize("limits", [
        ResourceLimits(input_tokens=79), ResourceLimits(output_tokens=39),
        ResourceLimits(total_tokens=119), ResourceLimits(active_attempts=1),
    ])
    def test_concurrent_reservations_are_atomic(self, limits):
        barrier = Barrier(2)

        def worker():
            barrier.wait(timeout=2)
            try:
                return reserve_attempt(40, 20)
            except OptionalWorkUnavailable:
                return None

        with model_call_budget(6, resources=limits), ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(copy_context().run, worker) for _ in range(2)]
            reservations = [task.result(timeout=2) for task in tasks]
            for reservation in reservations:
                if reservation:
                    reservation.settle(TokenUsage(12, 6))
            assert budget_snapshot()["provider_attempts"] == 1
            assert budget_snapshot()["input_tokens"] == 12

    @pytest.mark.parametrize("resource", ["retrieval", "embedding", "reranking"])
    def test_each_operation_budget_is_shared_by_nested_callers(self, resource):
        limits = ResourceLimits(**{resource + "_operations": 1})
        with model_call_budget(6, resources=limits):
            charge_operation(resource)
            with model_call_budget(99):
                with pytest.raises(OptionalWorkUnavailable):
                    charge_operation(resource)
            assert budget_snapshot()["operations"] == {resource: 1}

    def test_rejected_attempt_keeps_its_attempt_charge_but_releases_tokens(self):
        resources = ResourceLimits(input_tokens=20, output_tokens=20, provider_attempts=2)
        with model_call_budget(2, resources=resources):
            first = reserve_attempt(20, 20)
            first.settle(rejected=True)
            second = reserve_attempt(20, 20)
            second.settle()
            assert budget_snapshot()["unknown_input_attempts"] == 1
            assert budget_snapshot()["input_tokens"] is None
            with pytest.raises(ModelBudgetExceeded):
                reserve_attempt(0, 0)

    def test_unknown_usage_stays_charged_to_next_attempt(self):
        with model_call_budget(6, resources=ResourceLimits(total_tokens=30)):
            reserve_attempt(10, 15).settle()
            with pytest.raises(OptionalWorkUnavailable):
                reserve_attempt(2, 4)

    def test_one_logical_call_can_have_multiple_attempts(self):
        with model_call_budget(6, resources=ResourceLimits(logical_calls=1)):
            with logical_call():
                reserve_attempt(10, 5).settle(TokenUsage(5, 2))
                reserve_attempt(10, 5).settle(TokenUsage(5, 2))
            with pytest.raises(ModelBudgetExceeded):
                with logical_call():
                    pytest.fail("entered an exhausted budget")
            assert budget_snapshot()["logical_calls"] == 1
            assert budget_snapshot()["provider_attempts"] == 2

    def test_planner_deadline_is_local_and_nested_window_cannot_extend_it(self):
        with model_call_budget(6) as _, ThreadPoolExecutor(max_workers=1) as pool:
            with planning_window(0):
                with planning_window(50):
                    with pytest.raises(ModelBudgetExceeded):
                        remaining_seconds()
                assert pool.submit(copy_context().run, lambda: budget_snapshot()).result() is not None
                # The caller can still hand work to independent siblings with their original deadline.
            assert remaining_seconds() > 20

    def test_cancellation_stops_new_provider_work(self):
        cancelled = Event()
        with model_call_budget(6, cancelled=cancelled):
            cancelled.set()
            with pytest.raises(ModelBudgetExceeded, match="disconnected"):
                reserve_attempt(1, 1)
            assert budget_snapshot()["provider_attempts"] == 0

    @pytest.mark.parametrize("value", ["અભ્યાસક્રમ", "पाठ्यक्रम", "IE406 का पाठ्यक्रम", "🎓🎓"])
    def test_multilingual_estimate_is_more_conservative_than_ascii(self, value):
        budget = TokenBudget()
        assert budget.estimate_tokens(value) > budget.estimate_tokens("a" * len(value))

    def test_wire_estimate_includes_tools_and_structured_schema(self):
        budget = TokenBudget()
        bare = {"messages": [{"role": "user", "content": "lookup"}]}
        with_schema = {**bare, "response_format": {"type": "json_object"}, "tools": [{"type": "function"}]}
        assert budget.estimate_completion_input(with_schema) > budget.estimate_completion_input(bare)

    @pytest.mark.parametrize("first", [None, RuntimeError("temporary")])
    def test_embedding_failure_is_not_reused(self, first):
        def fail():
            if isinstance(first, Exception):
                raise first
            return first

        with model_call_budget(6):
            if first is None:
                assert reuse_query_embedding(("same",), fail) is None
            else:
                with pytest.raises(RuntimeError):
                    reuse_query_embedding(("same",), fail)
            assert reuse_query_embedding(("same",), lambda: [1.0]) == [1.0]

    def test_embedding_reuse_is_request_local_and_result_isolation_is_preserved(self):
        with model_call_budget(6):
            first = reuse_query_embedding(("one",), lambda: [1.0])
            first[0] = 2.0
            assert reuse_query_embedding(("one",), lambda: [3.0]) == [1.0]
        with model_call_budget(6):
            assert reuse_query_embedding(("one",), lambda: [3.0]) == [3.0]

    def test_parallel_spans_share_a_parent_and_preserve_wall_overlap(self):
        barrier = Barrier(2)

        def lane():
            with track("worker"):
                barrier.wait(timeout=2)
                time.sleep(.01)

        with request_trace("test") as (trace, _), track("root"):
            with ThreadPoolExecutor(max_workers=2) as pool:
                work = [pool.submit(copy_context().run, lane) for _ in range(2)]
                for task in work:
                    task.result(timeout=2)
            trace.mark_model()
            assert trace.first_safe_ms is None
            trace.mark_safe()
        spans = trace.snapshot()["spans"]
        _, first, second = spans
        assert first["parent_id"] == second["parent_id"] == spans[0]["id"]
        assert max(first["start_ms"], second["start_ms"]) < min(first["end_ms"], second["end_ms"])
        assert trace.first_safe_ms >= trace.first_model_ms

    def test_usage_contract_does_not_coerce_missing_or_invalid_usage(self):
        response = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=True, completion_tokens=-1))
        assert TokenUsage.from_response(response) == TokenUsage()
