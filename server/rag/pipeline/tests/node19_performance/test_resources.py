from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Barrier, Event
import time
from types import SimpleNamespace

import pytest

from pipeline.model_call_budget import (
    ModelBudgetExceeded, OptionalWorkUnavailable, ResourceLimits, budget_snapshot,
    charge_operation, logical_call, model_call_budget, planning_window, remaining_seconds,
    reserve_attempt, reuse_query_embedding,
)
from pipeline.performance.contracts import TokenUsage
from pipeline.performance.profiling import request_trace, track
from pipeline.token_budget import TokenBudget


@pytest.mark.parametrize(("actual", "known", "unknown", "estimated"), [
    (None, None, 1, 45), (0, 0, 0, 0), (18, 18, 0, 0), (56, 56, 0, 0),
])
def test_actual_and_unknown_tokens_reconcile_independently(actual, known, unknown, estimated):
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
def test_concurrent_reservations_are_atomic(limits):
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
def test_each_operation_budget_is_shared_by_nested_callers(resource):
    limits = ResourceLimits(**{resource + "_operations": 1})
    with model_call_budget(6, resources=limits):
        charge_operation(resource)
        with model_call_budget(99):
            with pytest.raises(OptionalWorkUnavailable):
                charge_operation(resource)
        assert budget_snapshot()["operations"] == {resource: 1}


def test_rejected_attempt_keeps_its_attempt_charge_but_releases_tokens():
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


def test_unknown_usage_stays_charged_to_next_attempt():
    with model_call_budget(6, resources=ResourceLimits(total_tokens=30)):
        reserve_attempt(10, 15).settle()
        with pytest.raises(OptionalWorkUnavailable):
            reserve_attempt(2, 4)


def test_one_logical_call_can_have_multiple_attempts():
    with model_call_budget(6, resources=ResourceLimits(logical_calls=1)):
        with logical_call():
            reserve_attempt(10, 5).settle(TokenUsage(5, 2))
            reserve_attempt(10, 5).settle(TokenUsage(5, 2))
        with pytest.raises(ModelBudgetExceeded):
            with logical_call():
                pytest.fail("entered an exhausted budget")
        assert budget_snapshot()["logical_calls"] == 1
        assert budget_snapshot()["provider_attempts"] == 2


def test_planner_deadline_is_local_and_nested_window_cannot_extend_it():
    with model_call_budget(6) as _, ThreadPoolExecutor(max_workers=1) as pool:
        with planning_window(0):
            with planning_window(50):
                with pytest.raises(ModelBudgetExceeded):
                    remaining_seconds()
            assert pool.submit(copy_context().run, lambda: budget_snapshot()).result() is not None
            # The caller can still hand work to independent siblings with their original deadline.
        assert remaining_seconds() > 20


def test_cancellation_stops_new_provider_work():
    cancelled = Event()
    with model_call_budget(6, cancelled=cancelled):
        cancelled.set()
        with pytest.raises(ModelBudgetExceeded, match="disconnected"):
            reserve_attempt(1, 1)
        assert budget_snapshot()["provider_attempts"] == 0


@pytest.mark.parametrize("value", ["અભ્યાસક્રમ", "पाठ्यक्रम", "IE406 का पाठ्यक्रम", "🎓🎓"])
def test_multilingual_estimate_is_more_conservative_than_ascii(value):
    budget = TokenBudget()
    assert budget.estimate_tokens(value) > budget.estimate_tokens("a" * len(value))


def test_wire_estimate_includes_tools_and_structured_schema():
    budget = TokenBudget()
    bare = {"messages": [{"role": "user", "content": "lookup"}]}
    with_schema = {**bare, "response_format": {"type": "json_object"}, "tools": [{"type": "function"}]}
    assert budget.estimate_completion_input(with_schema) > budget.estimate_completion_input(bare)


@pytest.mark.parametrize("first", [None, RuntimeError("temporary")])
def test_embedding_failure_is_not_reused(first):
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


def test_embedding_reuse_is_request_local_and_result_isolation_is_preserved():
    with model_call_budget(6):
        first = reuse_query_embedding(("one",), lambda: [1.0])
        first[0] = 2.0
        assert reuse_query_embedding(("one",), lambda: [3.0]) == [1.0]
    with model_call_budget(6):
        assert reuse_query_embedding(("one",), lambda: [3.0]) == [3.0]


def test_parallel_spans_share_a_parent_and_preserve_wall_overlap():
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


def test_usage_contract_does_not_coerce_missing_or_invalid_usage():
    response = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=True, completion_tokens=-1))
    assert TokenUsage.from_response(response) == TokenUsage()
