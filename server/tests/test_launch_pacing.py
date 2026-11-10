"""Evaluation pacing uses a fake clock and makes no HTTP requests."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rag/eval"))
from launch_pacing import EvaluationBudgetExceeded, ProviderPacer


def test_pacer_waits_for_minimum_interval_and_token_window():
    now, waits = [0.0], []
    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds
    pacer = ProviderPacer(tokens_per_minute=500, min_interval=3, clock=lambda: now[0], sleep=sleep)
    request = {"messages": [], "max_tokens": 50}  # 179 reserved tokens
    pacer.before_call(request)
    pacer.before_call(request)
    pacer.before_call(request)
    assert waits == [3, 57]
    assert pacer.reserved_tokens == 537
    assert [event[0] for event in pacer.events] == [3, 60]


def test_pacer_refuses_oversized_request_or_exhausted_batch_before_dispatch():
    pacer = ProviderPacer(tokens_per_minute=500, batch_tokens=200)
    with pytest.raises(EvaluationBudgetExceeded):
        pacer.before_call({"messages": [], "max_tokens": 500})
    assert pacer.reserved_tokens == 0
    pacer.before_call({"messages": [], "max_tokens": 50})
    with pytest.raises(EvaluationBudgetExceeded):
        pacer.before_call({"messages": [], "max_tokens": 50})
    assert pacer.reserved_tokens == 179


def test_pacer_counts_completion_allowance_and_never_stores_request_content():
    pacer = ProviderPacer()
    pacer.before_call({"messages": [{"content": "sensitive-placeholder"}], "max_completion_tokens": 100})
    assert pacer.reserved_tokens > 228
    assert "sensitive-placeholder" not in str(vars(pacer))
