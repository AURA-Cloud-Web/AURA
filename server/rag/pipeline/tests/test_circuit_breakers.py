"""Breakers for Pinecone and Google Calendar: open on outages only, then recover."""
import threading
from types import SimpleNamespace

import pytest
import requests

from pipeline.circuit_breaker import CircuitBreaker
from pipeline.google_calendar import retry, retry_queue
from pipeline.retrieval import pinecone_client


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def test_opens_after_failures_in_a_row_and_closes_on_a_good_trial(clock):
    breaker = CircuitBreaker("x", threshold=2, cooldown=30, clock=clock)
    breaker.failure()
    breaker.success()  # a success in between starts the count again
    breaker.failure()
    assert breaker.allow() and breaker.state == "closed"
    breaker.failure()
    assert breaker.state == "open" and not breaker.allow()

    clock.now = 31
    assert breaker.state == "half-open"
    assert breaker.allow() and not breaker.allow(), "only one trial call goes through"
    breaker.success()
    assert breaker.state == "closed" and breaker.allow()


def test_a_failed_trial_opens_it_again_at_once(clock):
    breaker = CircuitBreaker("x", threshold=3, cooldown=30, clock=clock)
    for _ in range(3):
        breaker.failure()
    clock.now = 31
    assert breaker.allow()
    breaker.failure()
    assert breaker.state == "open"
    clock.now = 60
    assert not breaker.allow()
    clock.now = 62
    assert breaker.allow()


def test_an_abandoned_trial_does_not_block_recovery(clock):
    breaker = CircuitBreaker("x", threshold=1, cooldown=30, clock=clock)
    breaker.failure()
    clock.now = 31
    assert breaker.allow()  # this caller never reports back
    clock.now = 62
    assert breaker.allow()


def test_only_one_thread_gets_the_trial(clock):
    breaker = CircuitBreaker("x", threshold=1, cooldown=1, clock=clock)
    breaker.failure()
    clock.now = 2
    start, results = threading.Barrier(8), []

    def call():
        start.wait()
        results.append(breaker.allow())

    threads = [threading.Thread(target=call) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(results) == 1


# ── Pinecone ────────────────────────────────────────────────────────────────

class ApiFailure(Exception):
    def __init__(self, status_code=None):
        super().__init__("failed")
        self.status_code = status_code


class Index:
    def __init__(self, error=None):
        self.error, self.calls = error, 0

    def query(self, **_kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return {"matches": [{"id": "a", "score": 1.0, "metadata": {}}]}


def _query(index, times=1):
    adapter = pinecone_client.PineconeIndexAdapter(index)
    return [adapter.query(vector=[0.1]) for _ in range(times)][-1]


def test_search_stops_calling_a_failing_pinecone(monkeypatch):
    monkeypatch.setenv("AURA_PINECONE_BREAKER", "true")
    index = Index(ApiFailure(503))
    assert _query(index, times=6) == {"matches": []}
    assert index.calls == 3


def test_search_recovers_after_the_cooldown(monkeypatch, clock):
    monkeypatch.setenv("AURA_PINECONE_BREAKER", "true")
    monkeypatch.setattr(pinecone_client.search_breaker, "_clock", clock)
    index = Index(TimeoutError())
    _query(index, times=5)
    index.error = None
    clock.now = 31
    assert _query(index)["matches"][0]["id"] == "a"
    assert pinecone_client.search_breaker.state == "closed"


def test_a_refused_request_is_not_an_outage(monkeypatch):
    monkeypatch.setenv("AURA_PINECONE_BREAKER", "true")
    index = Index(ApiFailure(400))
    _query(index, times=6)
    assert index.calls == 6


def test_running_out_of_request_time_is_not_an_outage(monkeypatch):
    monkeypatch.setenv("AURA_PINECONE_BREAKER", "true")
    monkeypatch.setattr(pinecone_client, "remaining_seconds", lambda: 0.4)
    index = Index(TimeoutError())
    _query(index, times=6)
    assert index.calls == 6


def test_without_the_flag_every_search_is_tried(monkeypatch):
    monkeypatch.delenv("AURA_PINECONE_BREAKER", raising=False)
    index = Index(ApiFailure(503))
    _query(index, times=6)
    assert index.calls == 6


def test_embeddings_pause_for_questions_but_never_for_ingestion(monkeypatch):
    monkeypatch.setenv("AURA_PINECONE_BREAKER", "true")
    calls = []

    def embed(**kwargs):
        calls.append(kwargs["parameters"]["input_type"])
        raise ApiFailure(500)

    monkeypatch.setattr(pinecone_client, "_inference_client",
                        SimpleNamespace(inference=SimpleNamespace(embed=embed)))
    for _ in range(3):
        with pytest.raises(ApiFailure):
            pinecone_client.embed_texts(["q"], "query")
    with pytest.raises(pinecone_client.PineconePaused):
        pinecone_client.embed_texts(["q"], "query")
    with pytest.raises(ApiFailure):
        pinecone_client.embed_texts(["p"], "passage")
    assert calls == ["query"] * 3 + ["passage"]


def test_question_embeddings_do_not_wait_for_the_sdk_defaults(monkeypatch):
    built = []
    monkeypatch.setattr(pinecone_client, "_inference_client", None)
    monkeypatch.setattr(pinecone_client, "_client", lambda **options: built.append(options) or object())
    pinecone_client._embedding_client("query")
    assert built[0]["timeout"] == 10 and built[0]["retry_config"].max_retries == 1


# ── Google Calendar ─────────────────────────────────────────────────────────

def _response(status):
    response = requests.Response()
    response.status_code = status
    response._content = b"{}"
    return response


def _call(status, attempts=2):
    calls = []

    def send():
        calls.append(1)
        if status is None:
            raise requests.ConnectTimeout()
        return _response(status)

    try:
        retry.with_backoff(send, max_attempts=attempts, base_delay=0)
    except (retry.MaxRetriesExceeded, requests.HTTPError) as exc:
        return len(calls), exc
    return len(calls), None


@pytest.mark.parametrize("status", [None, 503])
def test_google_calls_stop_during_an_outage(status):
    for _ in range(3):
        assert _call(status)[0] == 2
    calls, exc = _call(status)
    assert calls == 0
    assert isinstance(exc, retry.MaxRetriesExceeded)
    assert isinstance(exc.last_exc, requests.RequestException), "callers treat it as a network failure"


@pytest.mark.parametrize("status", [429, 401, 404])
def test_one_persons_errors_never_pause_google_for_everyone(status):
    for _ in range(6):
        assert _call(status)[0] >= 1
    assert retry.google_breaker.state == "closed"


def test_the_retry_queue_keeps_its_attempts_during_an_outage(monkeypatch):
    for _ in range(3):
        retry.google_breaker.failure()
    monkeypatch.setattr(retry_queue, "_claim_due_retry",
                        lambda: pytest.fail("a row was claimed while Google is paused"))
    retry_queue._process_due_retries()
