"""Contract tests for the private BGE Lambda. No live credentials required."""
import io
import json
import math
from unittest.mock import Mock

import pytest

from pipeline.retrieval import lambda_reranker as provider, planned_retrieval as pr


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("RERANKER_MODE", "lambda")
    monkeypatch.setenv("PINECONE_API_KEY", "test")
    monkeypatch.setattr(pr, "_lambda_retry_at", 0)
    monkeypatch.setattr(pr, "_rerank_retry_at", 0)
    mock = Mock()
    monkeypatch.setattr(provider, "_get_client", lambda: mock)
    return mock


def response(rows):
    return {"StatusCode": 200, "Payload": io.BytesIO(json.dumps({"results": rows}).encode())}


def candidate(i):
    return {"id": str(i), "metadata": {"text": "intro " * 120 + "academic calendar dates",
                                      "title": "Calendar", "private_field": "unused"}}


def test_rerank_uses_excerpts_and_preserves_sources(client, monkeypatch):
    monkeypatch.setenv("BGE_LAMBDA_FUNCTION", "test-function")
    items = [candidate(i) for i in range(13)]
    reply = response([{"index": i, "relevance_score": i / 9} for i in range(10)])
    client.invoke.return_value = reply
    ranked, reason = pr.rank_candidates("academic dates", items)
    assert reason is None
    assert [c["id"] for c in ranked] == [str(i) for i in reversed(range(10))]
    assert all(math.isfinite(c["cross_score"]) for c in ranked)
    assert ranked[0]["metadata"] == items[9]["metadata"]
    assert "cross_score" not in items[9]
    args = client.invoke.call_args.kwargs
    assert args["FunctionName"] == "test-function"
    payload = json.loads(args["Payload"])
    assert set(payload) == {"query", "documents"}
    assert len(payload["documents"]) == 10
    assert all(len(d) <= 270 and "dates" in d and "unused" not in d for d in payload["documents"])
    assert reply["Payload"].closed


@pytest.mark.parametrize("rows", [
    [], [{"index": 0, "relevance_score": .8}] * 2,
    [{"index": 1, "relevance_score": .9}], [{"index": False, "relevance_score": .7}],
    *[[{"index": 0, "relevance_score": score}] for score in [True, "0.8", -1, 1.1, math.nan]],
])
def test_invalid_scores_use_pinecone_and_cool_down(client, monkeypatch, rows):
    items = [candidate(0)]
    client.invoke.return_value = response(rows)
    fallback = Mock(return_value=items)
    monkeypatch.setattr(pr, "hosted_rerank", fallback)
    for _ in range(2):
        assert pr.rank_candidates("dates", items) == (items, "lambda_fallback_pinecone")
    assert client.invoke.call_count == 1
    assert fallback.call_count == 2


def test_function_error_without_backup_preserves_fused_order(client, monkeypatch):
    monkeypatch.delenv("PINECONE_API_KEY")
    monkeypatch.setattr(pr, "quality_guards_enabled", lambda: False)
    client.invoke.return_value = dict(response([]), FunctionError="Unhandled")
    ranked, reason = pr.rank_candidates("dates", [candidate(0), candidate(1)])
    assert reason == "lambda_unavailable"
    assert [c["id"] for c in ranked] == ["0", "1"]
    assert client.invoke.return_value["Payload"].closed


def test_timeout_rechecks_chat_budget(client, monkeypatch):
    client.invoke.side_effect = TimeoutError
    monkeypatch.setattr(pr, "_rerank_http_timeout", Mock(side_effect=[1, None]))
    fallback = Mock()
    monkeypatch.setattr(pr, "hosted_rerank", fallback)
    assert pr.rank_candidates("dates", [candidate(0)])[1] == "lambda_unavailable"
    fallback.assert_not_called()


def test_expired_budget_skips_all_providers(client, monkeypatch):
    from pipeline import model_call_budget

    monkeypatch.setattr(model_call_budget, "remaining_seconds",
                        Mock(side_effect=model_call_budget.ModelBudgetExceeded("expired")))
    backup = Mock()
    monkeypatch.setattr(pr, "hosted_rerank", backup)
    assert pr.rank_candidates("dates", [candidate(0)])[1] == "reranker_budget_skip"
    client.invoke.assert_not_called()
    backup.assert_not_called()


def test_lambda_saturation_uses_separate_pinecone_workers(client, monkeypatch):
    slots = Mock()
    slots.acquire.return_value = False
    monkeypatch.setattr(pr, "_lambda_slots", slots)
    monkeypatch.setattr(pr, "hosted_rerank", Mock(return_value=[candidate(0)]))
    assert pr.rank_candidates("dates", [candidate(0)])[1] == "lambda_fallback_pinecone"
    client.invoke.assert_not_called()
    assert pr._lambda_retry_at == 0
