"""Request isolation and persistence use fake providers and database adapters."""
import json
from types import SimpleNamespace as NS
from unittest.mock import Mock

import httpx
import pytest
from openai import APIStatusError
from pipeline.inference_router import InferenceRouter
from pipeline.llm_context import (
    ContextThreadPoolExecutor,
    UserLLMKeys,
    bind_user_keys,
    reset_user_keys,
)
from pipeline.model_call_budget import model_call_budget
from pipeline.query_diagnostics import (
    QueryDiagnostics,
    collect_diagnostics,
    record_degraded,
    safe_diagnostics,
)


def test_trace_records_actual_utility_model_and_failed_provider_then_answer(monkeypatch):
    monkeypatch.setenv("GROQ_UTILITY_MODEL", "utility-test")
    monkeypatch.setenv("GROQ_MODEL", "groq-answer-test")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-answer-test")
    InferenceRouter._reset_for_tests()
    def raw_client(cls, candidate):
        def create(**kwargs):
            if candidate.provider.name == "gemini":
                raise APIStatusError("sentinel-private-error", response=httpx.Response(503,
                    request=httpx.Request("POST", "https://provider.invalid")), body=None)
            return NS(choices=[NS(message=NS(content="ok", tool_calls=None))])
        return NS(chat=NS(completions=NS(create=create)))
    monkeypatch.setattr(InferenceRouter, "_raw_client", classmethod(raw_client))
    token = bind_user_keys(UserLLMKeys(gemini="private-key-one", groq="private-key-two"))
    diagnostics = QueryDiagnostics()
    try:
        with collect_diagnostics(diagnostics), model_call_budget(3):
            InferenceRouter.call_with_rotation(lambda client: client.chat.completions.create(
                messages=[], extra_body={"aura_tier": "utility"}), utility=True)
            InferenceRouter.call_with_rotation(lambda client: client.chat.completions.create(messages=[]))
    finally:
        reset_user_keys(token)
        InferenceRouter._reset_for_tests()
    trace = diagnostics.snapshot()
    assert [a["model"] for a in trace["attempts"]] == ["utility-test", "gemini-answer-test", "groq-answer-test"]
    assert [a["outcome"] for a in trace["attempts"]] == ["completed", "http_503", "completed"]
    assert trace["degraded"] == ["provider.gemini.http_503"]
    assert "private" not in json.dumps(trace)


def test_worker_diagnostics_are_shared_within_request_and_isolated_between_requests():
    def request(label):
        collector = QueryDiagnostics()
        with collect_diagnostics(collector), ContextThreadPoolExecutor(max_workers=2) as nested:
            list(nested.map(record_degraded, [label] * 4))
        return collector.snapshot()
    with ContextThreadPoolExecutor(max_workers=2) as workers:
        first, second = list(workers.map(request, ["first_request", "second_request"]))
    assert first["degraded"] == ["first_request"]
    assert second["degraded"] == ["second_request"]
    record_degraded("outside_request")
    assert first["degraded"] == ["first_request"]


def test_async_trace_freezes_diagnostics_before_dispatch(monkeypatch):
    import db.connection as db_conn
    from pipeline import query_logger
    queued = []
    monkeypatch.setattr(query_logger.asyncio, "get_running_loop", lambda: NS(
        run_in_executor=lambda executor, fn: queued.append(fn)))
    execute = Mock()
    monkeypatch.setattr(db_conn, "execute", execute)
    original = {"attempts": [{"provider": "groq", "model": "answer", "tier": "answer", "outcome": "completed"}],
                "degraded": ["retrieval.reranker_unavailable"], "secret": "must-not-persist"}
    query_logger.record_query_trace_async("question", "guest", diagnostics=original)
    original["attempts"][0]["model"] = "mutated"
    original["degraded"].append("late_event")
    queued.pop()()
    sql, params = execute.call_args.args
    stored = json.loads(params[-1])
    assert "diagnostics" in sql
    assert sql.count("%s") == len(params)
    assert stored["attempts"][0]["model"] == "answer"
    assert stored["degraded"] == ["retrieval.reranker_unavailable"]
    assert "secret" not in stored


def test_diagnostics_are_bounded_and_accept_absent_or_malformed_rows():
    collector = QueryDiagnostics()
    for index in range(100):
        collector.attempt("groq", "model", "answer", "completed")
        collector.degrade(f"failure_{index}")
    trace = collector.snapshot()
    assert len(trace["attempts"]) == len(trace["degraded"]) == 64
    assert safe_diagnostics({"attempts": None, "degraded": 3})["attempts"] == []
    assert safe_diagnostics(None)["degraded"] == []


@pytest.mark.parametrize("flag,kind", [(True, "PUBLIC"), (False, "PERSONAL"), (False, "MIXED")])
def test_private_trace_excludes_content_at_database_boundary(monkeypatch, flag, kind):
    import db.connection as db_conn
    from pipeline import query_logger
    execute = Mock()
    monkeypatch.setattr(db_conn, "execute", execute)
    query_logger.record_query_trace_sync("private-fixture question", "student", query_type=kind,
        is_personal_data=flag, sources_fetched=["private-fixture source"], answer_preview="private-fixture answer",
        failure_reason="private-fixture failure", latency_total_ms=123)
    _, params = execute.call_args.args
    assert "private-fixture" not in str(params)
    assert params[11] == 123 and params[-2] is True


@pytest.mark.parametrize("streaming", [False, True])
def test_chat_routes_persist_worker_diagnostics_without_changing_answer(monkeypatch, streaming):
    import asyncio

    from api.auth import Identity
    from api.routes import chat_routes
    from api.schemas import ChatRequest
    from pipeline.query_diagnostics import record_attempt
    from pipeline.rate_limiter import reset_store_for_tests
    reset_store_for_tests()
    body = ChatRequest(question="Resource Centre capacity?")
    identity = Identity("guest-diagnostics", "guest")
    import threading
    release = threading.Event()
    monkeypatch.setattr(chat_routes, "STREAM_HEARTBEAT_SECONDS", .01)
    captured = []
    memory = NS(summary_max_tokens=400, prepare=lambda *a: NS(
        history=[], summary="", summary_changed=False, folded_turns=0, should_fork=False))
    def ask(**kwargs):
        if streaming:
            assert release.wait(5)
        with ContextThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(record_attempt, "groq", "actual-model", "answer", "completed").result()
        record_degraded("retrieval.reranker_unavailable")
        return {"answer": "Capacity: 450 users.", "sources": [{"path": "public.md"}]}
    monkeypatch.setattr(chat_routes, "_resolve_request", lambda *a: ([], None, None, identity.erp_id, 3, None))
    monkeypatch.setattr(chat_routes, "get_response_cache", lambda: NS(get=lambda *a, **kw: None, set=lambda *a, **kw: None))
    monkeypatch.setattr(chat_routes, "get_conversation_memory", lambda: memory)
    monkeypatch.setattr(chat_routes, "get_user_memory_store", lambda: Mock())
    monkeypatch.setattr(chat_routes, "get_aura", lambda: NS(ask=ask))
    monkeypatch.setattr(chat_routes, "record_query_trace_async", lambda **kwargs: captured.append(kwargs))
    async def run():
        monkeypatch.setattr(chat_routes, "chat_queue_lock", asyncio.Semaphore(1))
        if streaming:
            response = await chat_routes.chat_stream(None, body, identity)
            try:
                assert await anext(response.body_iterator) == ": keep-alive\n\n"
            finally:
                release.set()
            output = "".join([event async for event in response.body_iterator])
            assert "Capacity: 450 users." in output
            assert output.endswith("data: [DONE]\n\n")
        else:
            assert (await chat_routes.chat(None, body, identity))["answer"] == "Capacity: 450 users."
    asyncio.run(run())
    assert captured[-1]["diagnostics"]["attempts"][0]["model"] == "actual-model"
    assert captured[-1]["diagnostics"]["degraded"] == ["retrieval.reranker_unavailable"]


def test_slow_log_writes_do_not_occupy_the_chat_worker_pool():
    import asyncio
    import threading
    import time
    from pipeline import query_logger

    release = threading.Event()
    done = []

    async def scenario():
        for _ in range(100):
            query_logger.submit_log_write(lambda: (release.wait(5), done.append(1)))
        started = time.monotonic()
        await asyncio.to_thread(lambda: None)
        return time.monotonic() - started

    try:
        assert asyncio.run(scenario()) < 1
    finally:
        release.set()
    deadline = time.monotonic() + 5
    while len(done) < 100 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(done) == 100


def test_log_backlog_is_bounded_and_recovers(monkeypatch):
    import threading
    from pipeline import query_logger

    monkeypatch.setattr(query_logger, "_log_slots", threading.BoundedSemaphore(2))
    queued = []
    monkeypatch.setattr(query_logger, "_log_executor", NS(submit=queued.append))
    for _ in range(5):
        query_logger.submit_log_write(lambda: None)
    assert len(queued) == 2
    for run in queued:
        run()
    query_logger.submit_log_write(lambda: None)
    assert len(queued) == 3


def test_search_diagnostics_only_retain_bounded_counts():
    from pipeline.query_diagnostics import safe_diagnostics

    row = {"lexical": 20000, "selected": -1, "dense": "unknown", "question": "private",
           "path": "private.md", "original": True, "recovered": 1}
    saved = safe_diagnostics({"searches": [None] + [row] * 20})
    assert len(saved["searches"]) == 11
    assert saved["searches"][0] == {"lexical": 10000, "selected": 0, "recovered": 1}
