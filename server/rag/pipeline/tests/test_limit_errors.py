"""Tests for structured provider limit & token limit classification and SSE surfacing."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from openai import APIStatusError

ROOT = Path(__file__).resolve().parents[2]
SERVER = Path(__file__).resolve().parents[3]
for p in (str(SERVER), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from api.auth import Identity
from api.routes import chat_routes
from api.schemas import ChatRequest
from pipeline.exceptions import ContextLengthExceeded, RAGPipelineError
from pipeline.generation.answer_generator import AnswerGenerator, SOFT_FAILURE_ANSWER
from pipeline.inference_router import InferenceRouter
from pipeline.limit_errors import classify_provider_error, output_token_limit_info
from pipeline.llm_context import UserLLMKeys, bind_user_keys, reset_user_keys
from pipeline.query_diagnostics import QueryDiagnostics, collect_diagnostics
from pipeline.rate_limiter import InMemoryQuotaStore, reset_store_for_tests


def _status_err(status: int, message: str, headers: dict[str, str] | None = None) -> APIStatusError:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    response = httpx.Response(
        status,
        request=request,
        json={"error": {"message": message}},
        headers=headers or {},
    )
    return APIStatusError(message, response=response, body=None)


@pytest.fixture(autouse=True)
def _reset_env(monkeypatch):
    InferenceRouter._reset_for_tests()
    reset_store_for_tests(InMemoryQuotaStore())
    monkeypatch.setattr(chat_routes, "resolve_effective_role", lambda identity: identity.role)
    monkeypatch.setattr(chat_routes, "_scope_resolver", SimpleNamespace(resolve=lambda i, r: None))
    monkeypatch.setattr(
        chat_routes,
        "get_conversation_memory",
        lambda: SimpleNamespace(
            summary_max_tokens=1000,
            prepare=lambda summary, history: SimpleNamespace(
                summary=summary or "",
                history=history or [],
                summary_changed=False,
                folded_turns=0,
                should_fork=False,
            ),
        ),
    )
    monkeypatch.setattr(
        chat_routes,
        "get_user_memory_store",
        lambda: SimpleNamespace(get=lambda *a, **kw: "", merge=lambda *a, **kw: None),
    )
    monkeypatch.setattr(chat_routes, "chat_queue_lock", asyncio.Semaphore(4))
    monkeypatch.setattr(chat_routes, "record_query_trace_async", lambda **kw: None)
    monkeypatch.setattr(
        chat_routes,
        "get_response_cache",
        lambda: SimpleNamespace(get=lambda *a, **kw: None, set=lambda *a, **kw: None),
    )
    monkeypatch.setattr(
        "pipeline.inference_router.time",
        SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda _s: None),
    )
    yield
    InferenceRouter._reset_for_tests()
    reset_store_for_tests(InMemoryQuotaStore())


def _events(raw: str) -> list[dict]:
    return [json.loads(line[6:]) for line in raw.splitlines() if line.startswith("data: {")]


# ── classifier accuracy tests ────────────────────────────────────────────────

def test_groq_8k_tpm_single_request_overflow_is_token_limit_without_key_action():
    exc = _status_err(
        429,
        "Rate limit reached for model `openai/gpt-oss-20b` in organization `org_123` "
        "on tokens per minute (TPM): Limit 8000, Used 0, Requested 8500. Please try again in 3.75s.",
    )
    info = classify_provider_error(exc, provider="groq", source="user")
    assert info is not None
    assert info.category == "token_limit"
    assert info.limit_kind == "tpm_request_too_large"
    assert info.token_scope == "input"
    assert info.limit == 8000 and info.requested == 8500
    assert info.needs_key_action is False
    assert "8,500" in info.reason and "8,000" in info.reason and "TPM" in info.reason


def test_groq_413_request_too_large_is_token_limit():
    exc = _status_err(
        413,
        "Request too large for model `llama-3.3-70b-versatile` on tokens per minute (TPM): "
        "Limit 8000, Requested 11200.",
    )
    info = classify_provider_error(exc, provider="groq", source="user")
    assert info is not None
    assert info.category == "token_limit"
    assert info.token_scope == "input"
    assert info.needs_key_action is False
    assert "11,200" in info.reason and "8,000" in info.reason


def test_groq_tpd_exhaustion_is_key_limit_with_action_and_counts():
    exc = _status_err(
        429,
        "Rate limit reached for model `llama-3.3-70b-versatile` on tokens per day (TPD): "
        "Limit 100000, Used 99400, Requested 1500. Please try again in 14m20s.",
    )
    info = classify_provider_error(exc, provider="groq", source="user")
    assert info is not None
    assert info.category == "key_limit"
    assert info.limit_kind == "tpd"
    assert info.needs_key_action is True
    assert "Tokens Per Day (TPD)" in info.reason
    assert "Limit: 100,000" in info.reason
    assert "Used: 99,400" in info.reason
    assert "14m20s" in info.reason


def test_groq_cumulative_tpm_exhaustion_is_key_limit():
    exc = _status_err(
        429,
        "Rate limit reached on tokens per minute (TPM): Limit 8000, Used 6200, Requested 2500. "
        "Please try again in 12s.",
    )
    info = classify_provider_error(exc, provider="groq", source="user")
    assert info is not None
    assert info.category == "key_limit"
    assert info.limit_kind == "tpm"
    assert info.needs_key_action is True
    assert "Tokens Per Minute (TPM)" in info.reason and "Used: 6,200" in info.reason


def test_context_length_exceeded_reports_input_token_counts():
    exc = ContextLengthExceeded(stats={"total_input": 5200, "max_model_len": 4096})
    info = classify_provider_error(exc)
    assert info is not None
    assert info.category == "token_limit"
    assert info.limit_kind == "context_length"
    assert info.token_scope == "input"
    assert info.needs_key_action is False
    assert "5,200" in info.reason and "4,096" in info.reason


def test_output_token_limit_helper_specifies_output_scope():
    info = output_token_limit_info(1024, produced_text=False)
    assert info.category == "token_limit"
    assert info.limit_kind == "output_length"
    assert info.token_scope == "output"
    assert info.needs_key_action is False
    assert "Output token limit" in info.reason and "1,024" in info.reason


# ── end-to-end SSE surfacing tests ───────────────────────────────────────────

def test_stream_surfaces_exact_8k_tpm_reason_without_add_key_button(monkeypatch):
    keys = UserLLMKeys(groq="user-groq-key-0123456789")

    class _OverTpmAura:
        def ask(self, **kwargs):
            diag = QueryDiagnostics()
            exc = _status_err(
                429,
                "Rate limit reached for model `openai/gpt-oss-20b` on tokens per minute (TPM): "
                "Limit 8000, Used 0, Requested 8500. Please try again in 3.75s.",
            )
            info = classify_provider_error(exc, provider="groq", source="user")
            keys.rate_limited.append("groq")
            keys.note_limit("groq", info)
            from pipeline.query_diagnostics import record_limit
            record_limit(info)
            return {
                "answer": SOFT_FAILURE_ANSWER,
                "sources": [],
                "status": "failed",
                "failure_stage": "generation_error",
            }

    monkeypatch.setattr(chat_routes, "load_keys", lambda _erp: keys)
    monkeypatch.setattr(chat_routes, "get_aura", lambda: _OverTpmAura())

    async def run():
        res = await chat_routes.chat_stream(
            req=object(),
            body=ChatRequest(question="Give me academic calendar for 2026-27", threadId="t1"),
            identity=Identity(erp_id="stu-1", role="student", email="stu-1@dau.ac.in"),
        )
        chunks = [c async for c in res.body_iterator]
        return "".join(c if isinstance(c, str) else c.decode() for c in chunks)

    raw = asyncio.run(run())
    ev = _events(raw)
    err = next(e for e in ev if e["type"] == "error")
    text = "".join(e.get("delta", "") for e in ev if e["type"] == "text-delta")

    assert err["limitType"] == "token_limit"
    assert err["limitKind"] == "tpm_request_too_large"
    assert "action" not in err
    assert "8,500" in text and "8,000" in text
    assert SOFT_FAILURE_ANSWER not in text


def test_stream_surfaces_tpd_key_exhaustion_with_add_api_key_action(monkeypatch):
    keys = UserLLMKeys(groq="user-groq-key-0123456789")

    class _KeyExhaustedAura:
        def ask(self, **kwargs):
            exc = _status_err(
                429,
                "Rate limit reached on tokens per day (TPD): "
                "Limit 100000, Used 99500, Requested 1200. Please try again in 9m.",
            )
            info = classify_provider_error(exc, provider="groq", source="user")
            keys.rate_limited.append("groq")
            keys.note_limit("groq", info)
            from pipeline.query_diagnostics import record_limit
            record_limit(info)
            return {
                "answer": SOFT_FAILURE_ANSWER,
                "sources": [],
                "status": "failed",
                "failure_stage": "generation_error",
            }

    monkeypatch.setattr(chat_routes, "load_keys", lambda _erp: keys)
    monkeypatch.setattr(chat_routes, "get_aura", lambda: _KeyExhaustedAura())

    async def run():
        res = await chat_routes.chat_stream(
            req=object(),
            body=ChatRequest(question="Give me academic calendar", threadId="t1"),
            identity=Identity(erp_id="stu-1", role="student", email="stu-1@dau.ac.in"),
        )
        chunks = [c async for c in res.body_iterator]
        return "".join(c if isinstance(c, str) else c.decode() for c in chunks)

    raw = asyncio.run(run())
    ev = _events(raw)
    err = next(e for e in ev if e["type"] == "error")
    text = "".join(e.get("delta", "") for e in ev if e["type"] == "text-delta")

    assert err["limitType"] == "key_limit"
    assert err["limitKind"] == "tpd"
    assert err["action"] == "add_api_key"
    assert "Tokens Per Day (TPD)" in text
    assert "Limit: 100,000" in text


def test_answer_generator_hit_limit_without_text_records_output_token_limit():
    gen = AnswerGenerator()
    response = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="length", message=SimpleNamespace(content="<think>only</think>"))]
    )
    diag = QueryDiagnostics()
    with collect_diagnostics(diag), patch.object(gen, "_budget_max_tokens", return_value=256), patch(
        "pipeline.generation.answer_generator.InferenceRouter.call_with_rotation",
        return_value=response,
    ):
        ans = gen.generate(
            query="Summarize everything",
            context='<context><doc id="1">Text</doc></context>',
            plan={"retrieval_intent": "general", "entities": {}},
        )
    assert ans == SOFT_FAILURE_ANSWER
    recorded = diag.last_limit()
    assert recorded is not None
    assert recorded.category == "token_limit"
    assert recorded.token_scope == "output"
    assert recorded.limit == 256
    assert recorded.needs_key_action is False


def test_real_router_to_answer_generator_records_user_key_tpd_exhaustion():
    """Real InferenceRouter -> AnswerGenerator path records exact limit details cleanly."""
    keys = UserLLMKeys(groq="user-groq-key-0123456789abcdef")
    diag = QueryDiagnostics()
    gen = AnswerGenerator()

    def _boom(**_kwargs):
        raise _status_err(
            429,
            "Rate limit reached on tokens per day (TPD): "
            "Limit 100000, Used 99900, Requested 450. Please try again in 5m.",
        )

    fake_client = SimpleNamespace(
        base_url="https://api.groq.com/openai/v1",
        chat=SimpleNamespace(completions=SimpleNamespace(create=_boom)),
    )
    token = bind_user_keys(keys)
    try:
        with collect_diagnostics(diag), patch.object(
            gen, "_budget_max_tokens", return_value=256
        ), patch.object(InferenceRouter, "_client_for", return_value=fake_client):
            ans = gen.generate(
                query="Give me academic calendar for 2026-27",
                context='<context><doc id="1">Calendar</doc></context>',
                plan={"retrieval_intent": "general", "entities": {}},
            )
    finally:
        reset_user_keys(token)

    assert ans == SOFT_FAILURE_ANSWER
    assert keys.rate_limited == ["groq"]
    assert "groq" in keys.limit_details
    recorded = diag.last_limit()
    assert recorded is not None
    assert recorded.category == "key_limit"
    assert recorded.limit_kind == "tpd"
    assert recorded.needs_key_action is True
    assert "Tokens Per Day (TPD)" in recorded.reason


def test_stream_key_notice_emitted_when_fallback_provider_succeeds(monkeypatch):
    """When one user key fails (401/429) and fallback answers, key-notice attaches CTA without marking is_error."""
    keys = UserLLMKeys(gemini="user-gemini-key-0123456789", groq="user-groq-key-0123456789")

    class _PartialFallbackAura:
        def ask(self, **kwargs):
            exc = _status_err(401, "invalid api key")
            info = classify_provider_error(exc, provider="gemini", source="user")
            keys.note_rejected("gemini")
            keys.note_limit("gemini", info)
            from pipeline.query_diagnostics import record_limit
            record_limit(info)
            return {"answer": "Here you go.", "sources": []}

    monkeypatch.setattr(chat_routes, "load_keys", lambda _erp: keys)
    monkeypatch.setattr(chat_routes, "get_aura", lambda: _PartialFallbackAura())

    async def run():
        res = await chat_routes.chat_stream(
            req=object(),
            body=ChatRequest(question="Academic calendar dates?", threadId="t2"),
            identity=Identity(erp_id="stu-1", role="student", email="stu-1@dau.ac.in"),
        )
        chunks = [c async for c in res.body_iterator]
        return "".join(c if isinstance(c, str) else c.decode() for c in chunks)

    raw = asyncio.run(run())
    ev = _events(raw)
    assert not any(e["type"] == "error" for e in ev)
    notice = next(e for e in ev if e["type"] == "key-notice")
    assert notice["action"] == "add_api_key"
    assert notice["limitType"] == "auth_rejected"
    text = "".join(e.get("delta", "") for e in ev if e["type"] == "text-delta")
    assert "Here you go." in text and "Gemini API key was rejected" in text


def test_truncated_answer_preserves_sources_and_points_to_citations():
    from pipeline.generation.answer_generator import (
        TRUNCATED_NOTICE,
        filter_sources_by_citations,
    )

    assert "cited sources below" in TRUNCATED_NOTICE.lower()
    gen = AnswerGenerator()
    stream = iter([
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(content="| Registration | 06-07-2026 |\n| Add-Drop |"),
                    finish_reason=None,
                )
            ]
        ),
        SimpleNamespace(
            choices=[
                SimpleNamespace(delta=SimpleNamespace(content=None), finish_reason="length")
            ]
        ),
    ])
    emitted = []
    with patch.object(gen, "_budget_max_tokens", return_value=256), patch(
        "pipeline.generation.answer_generator.InferenceRouter.call_with_rotation",
        return_value=stream,
    ):
        ans = gen.generate(
            query="Give me academic calendar for 2026-27",
            context='<context><doc id="1" title="Academic Calendar 2026-27">Calendar body</doc></context>',
            plan={"retrieval_intent": "general", "entities": {}},
            on_delta=emitted.append,
        )

    assert TRUNCATED_NOTICE.strip() in "".join(emitted)
    assert "[Sources: 1]" in ans
    kept = filter_sources_by_citations(
        [{"title": "Academic Calendar 2026-27", "path": "data/student_services/academic_calendar_2026_27_detailed.md"}],
        {1: 0},
        ans,
        strict=True,
    )
    assert len(kept) == 1 and kept[0]["title"] == "Academic Calendar 2026-27"


def test_truncated_buffered_answer_preserves_sources_and_skips_citation_prompt_without_docs():
    from pipeline.generation.answer_generator import TRUNCATED_NOTICE

    gen = AnswerGenerator()
    reply_with_docs = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="length", message=SimpleNamespace(content="Key dates start in July"))]
    )
    with patch.object(gen, "_budget_max_tokens", return_value=256), patch(
        "pipeline.generation.answer_generator.InferenceRouter.call_with_rotation",
        return_value=reply_with_docs,
    ):
        ans_docs = gen.generate(
            query="Academic calendar 2026-27",
            context='<context><doc id="1">Registration 06-07-2026</doc></context>',
            plan={"retrieval_intent": "general", "entities": {}},
        )
    assert TRUNCATED_NOTICE.strip() in ans_docs
    assert "[Sources: 1]" in ans_docs

    reply_no_docs = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="length", message=SimpleNamespace(content="Here is a summary"))]
    )
    with patch.object(gen, "_budget_max_tokens", return_value=256), patch(
        "pipeline.generation.answer_generator.InferenceRouter.call_with_rotation",
        return_value=reply_no_docs,
    ):
        ans_plain = gen.generate(
            query="Shorten the previous answer",
            context="<context><previous_answer>Prior text</previous_answer></context>",
            plan={"retrieval_intent": "general", "entities": {}},
            followup_type="transform_previous",
        )
    assert "reached the output token limit and may be incomplete" in ans_plain
    assert "cited sources below" not in ans_plain.lower()



