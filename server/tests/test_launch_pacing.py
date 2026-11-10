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
    pacer = ProviderPacer(tokens_per_minute=500, batch_tokens=200, max_request_tokens=500)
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


def test_large_request_uses_an_isolated_window_below_provider_ceiling():
    now, waits = [0.0], []
    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds
    pacer = ProviderPacer(clock=lambda: now[0], sleep=sleep)
    small = {"messages": [], "max_tokens": 50}
    large = {"messages": [], "max_tokens": 6500}
    pacer.before_call(small)
    assert pacer.before_call(large) == 6629
    pacer.before_call(small)
    assert waits == [60, 60]
    assert now[0] == 120


def test_oversized_refusal_reports_numbers_without_request_content():
    pacer = ProviderPacer()
    with pytest.raises(EvaluationBudgetExceeded) as caught:
        pacer.before_call({"messages": [], "max_tokens": 8000})
    assert caught.value.estimated_tokens == 8129 and caught.value.limit == 7500
    assert caught.value.reason == "request_ceiling" and pacer.reserved_tokens == 0


def test_captured_smoke_context_can_reach_buffered_generation_offline(monkeypatch):
    import json
    from types import SimpleNamespace
    from pipeline.generation.answer_generator import AnswerGenerator
    from pipeline.inference_router import InferenceRouter

    root = Path(__file__).resolve().parents[2]
    report = json.loads((root / "reports/phase2/smoke-v2-result.json").read_text(encoding="utf-8"))
    entry = report["records"][0]["evidence"]["generation_contexts"][0]
    reservations = []
    pacer = ProviderPacer()
    def create(**kwargs):
        reservations.append(pacer.before_call(kwargs))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Test fact[1]", tool_calls=None), finish_reason="stop")])
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)), base_url="https://example.invalid")
    monkeypatch.setattr(InferenceRouter, "call_with_rotation", staticmethod(lambda fn, **kwargs: fn(client)))
    generator = AnswerGenerator.__new__(AnswerGenerator)
    generator.model = "openai/gpt-oss-120b"
    monkeypatch.setattr(generator, "_budget_max_tokens", lambda messages, **kwargs: 1024)
    answer = generator.generate(entry["query"], entry["context"], plan={}, profile={"role": "guest"})
    assert len(reservations) == 1 and 6000 < reservations[0] <= 7500
    assert "Test fact" in answer and "[Sources: 1]" in answer
