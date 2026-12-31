"""A slow or failing search service costs a question a few seconds, and is remembered as what it was."""
import socket
import threading
import time
from types import SimpleNamespace

import pytest

from pipeline import model_call_budget
from pipeline.model_call_budget import ModelBudgetExceeded
from pipeline.performance import admission
from pipeline.query_diagnostics import QueryDiagnostics, collect_diagnostics
from pipeline.retrieval import pinecone_client, planned_retrieval as pr, retriever


@pytest.fixture
def silent_server():
    """Takes connections and never answers. Yields its port."""
    server, taken = socket.create_server(("127.0.0.1", 0)), []

    def accept():
        while True:
            try:
                taken.append(server.accept()[0])
            except OSError:
                return
    threading.Thread(target=accept, daemon=True).start()
    yield server.getsockname()[1]
    server.close()
    for connection in taken:
        connection.close()


def test_a_silent_index_is_marked(silent_server, monkeypatch):
    monkeypatch.setenv("PINECONE_API_KEY", "test")
    monkeypatch.setenv("PINECONE_INDEX", "test")
    monkeypatch.setenv("PINECONE_INDEX_HOST", f"http://127.0.0.1:{silent_server}")
    monkeypatch.setenv("PINECONE_TIMEOUT_S", "0.1")
    index = pinecone_client.build_index_adapter()
    with collect_diagnostics(QueryDiagnostics()) as diagnostics:
        assert index.query([0.1, 0.2]) == {"matches": []}
    assert "retrieval.dense_unavailable" in diagnostics.snapshot()["degraded"]


@pytest.mark.parametrize("workers_busy", [False, True])
def test_keyword_results_do_not_wait_for_a_stalled_search(monkeypatch, workers_busy):
    monkeypatch.setattr(admission, "in_chat_request", lambda: True)
    monkeypatch.setattr(admission, "remaining_seconds", lambda: 50.0)
    monkeypatch.setattr(admission, "_DENSE_JOIN_S", 0.2)
    monkeypatch.setattr(admission, "_dense_executor", None)
    monkeypatch.setenv("AURA_DENSE_WORKERS", "1")
    stalled = threading.Event()
    if workers_busy:
        assert admission.submit_dense(stalled.wait, 5)
    found = [{"id": "a", "score": 1.0, "metadata": {"text": "Hostel"}}]
    searcher = retriever.Retriever.__new__(retriever.Retriever)
    searcher.index, searcher.bm25 = object(), SimpleNamespace(retrieve=lambda **_: found)
    searcher._dense_results = lambda *_: stalled.wait(5) and []
    started = time.monotonic()
    try:
        with collect_diagnostics(QueryDiagnostics()) as diagnostics:
            assert [hit["id"] for hit in searcher._retrieve("hostel")] == ["a"]
    finally:
        stalled.set()
    assert time.monotonic() - started < 2
    assert "retrieval.dense_deadline" in diagnostics.snapshot()["degraded"]


def test_a_missing_index_is_marked():
    pipeline = SimpleNamespace(retriever=SimpleNamespace(index=None))
    with collect_diagnostics(QueryDiagnostics()) as diagnostics:
        assert pr._planned_dense(pipeline, "q", None, None, False, {}) == ([], [])
    assert "retrieval.dense_unavailable" in diagnostics.snapshot()["degraded"]


@pytest.fixture
def lambda_mode(monkeypatch):
    monkeypatch.setenv("RERANKER_MODE", "lambda")
    monkeypatch.setenv("PINECONE_API_KEY", "test")
    for name, value in {"_rerank_retry_at": 0.0, "_lambda_retry_at": 0.0, "_lambda_failures": 0}.items():
        monkeypatch.setattr(pr, name, value)
    monkeypatch.setattr(pr, "hosted_rerank", lambda query, candidates: candidates)
    left = [50.0]
    monkeypatch.setattr(model_call_budget, "remaining_seconds", lambda: left[0])
    return left


CANDIDATES = [{"id": "a", "metadata": {"text": "Hostel fees"}, "multi_query_score": 1.0}]


def test_questions_that_are_nearly_out_of_time_do_not_pause_the_reranker(lambda_mode, monkeypatch):
    monkeypatch.setattr(pr, "lambda_rerank", lambda query, candidates: candidates)
    lambda_mode[0] = 8.6
    assert [pr.rank_candidates("q", CANDIDATES)[1] for _ in range(3)] == ["reranker_budget_skip"] * 3
    lambda_mode[0] = 50.0
    assert pr.rank_candidates("q", CANDIDATES)[1] is None


@pytest.mark.parametrize("error, given, counted", [
    (ModelBudgetExceeded("used up"), 8.0, False), (TimeoutError(), 2.0, False), (TimeoutError(), 8.0, True), (RuntimeError("502"), 2.0, True),
])
@pytest.mark.parametrize("mode, paused_until", [("lambda", "_lambda_retry_at"), ("pinecone", "_rerank_retry_at")])
def test_only_failures_of_the_provider_pause_it(lambda_mode, monkeypatch, mode, paused_until, error, given, counted):
    def fail(pool, *_, **__):
        if mode == "lambda" and pool is not pr._lambda_pool:
            return CANDIDATES
        raise error
    monkeypatch.setenv("RERANKER_MODE", mode)
    monkeypatch.setattr(pr, "_bounded_call", fail)
    monkeypatch.setattr(pr, "_rerank_http_timeout", lambda *_: given)
    for _ in range(2):
        pr.rank_candidates("q", CANDIDATES)
    assert (getattr(pr, paused_until) > 0) == counted


def test_a_search_that_finds_all_workers_busy_still_runs(monkeypatch):
    monkeypatch.setattr(admission, "in_chat_request", lambda: True)
    monkeypatch.setattr(admission, "remaining_seconds", lambda: 50.0)
    monkeypatch.setattr(admission, "_dense_executor", None)
    monkeypatch.setenv("AURA_DENSE_WORKERS", "1")
    assert admission.submit_dense(time.sleep, 0.2)
    with admission.overlap_dense(lambda: "found") as result:
        assert result() == "found"
