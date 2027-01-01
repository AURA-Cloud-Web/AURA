"""Unit tests for the Gemini/Groq InferenceRouter: candidate order, failover,
user-key isolation, key redaction and reasoning-parameter translation."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from openai import APIConnectionError, APIStatusError

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline.exceptions import RAGPipelineError
from pipeline.inference_router import GEMINI, GROQ, InferenceRouter, _reasoning_params
from pipeline.llm_context import (
    ContextThreadPoolExecutor,
    UserLLMKeys,
    bind_user_keys,
    current_user_keys,
    reset_user_keys,
)

PLATFORM_GEMINI = "platform-gemini-key-0123456789"
PLATFORM_GROQ = "platform-groq-key-0123456789"


def _status_err(status: int, message: str = "boom") -> APIStatusError:
    request = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
    response = httpx.Response(status, request=request, json={"error": {"message": message}})
    return APIStatusError(message, response=response, body=None)


def _conn_err() -> APIConnectionError:
    return APIConnectionError(request=httpx.Request("POST", "https://example.invalid/v1"))


@pytest.fixture(autouse=True)
def _fresh_router(monkeypatch):
    InferenceRouter._reset_for_tests()
    monkeypatch.setenv("GEMINI_API_KEY", PLATFORM_GEMINI)
    monkeypatch.setenv("GROQ_API_KEY", PLATFORM_GROQ)
    monkeypatch.setenv("GEMINI_API_KEYS", "")
    monkeypatch.setenv("GROQ_API_KEYS", "")
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **kw: False)
    for var in (
        "LLM_PROVIDER_ORDER",
        "LLM_USER_KEY_PLATFORM_FALLBACK",
        "GEMINI_MODEL",
        "GEMINI_UTILITY_MODEL",
        "GEMINI_FALLBACK_MODEL",
        "GROQ_MODEL",
        "GROQ_UTILITY_MODEL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "gemini,groq")
    # Real sleeps would make the exhaustion test crawl.
    # Replace only this module's clock; mutating stdlib time.sleep also
    # captures SDK/background-thread sleeps and makes failover assertions flaky.
    monkeypatch.setattr("pipeline.inference_router.time",
                        SimpleNamespace(monotonic=time.monotonic, sleep=lambda s: None))
    yield
    InferenceRouter._reset_for_tests()


def _labels() -> list[str]:
    return [c.label for c in InferenceRouter._candidates()]


# ── candidate ordering ───────────────────────────────────────────────────────

def test_gemini_is_preferred_over_groq_by_default():
    assert _labels() == ["gemini/platform", "groq/platform"]


def test_provider_order_can_be_flipped(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq,gemini")
    assert _labels() == ["groq/platform", "gemini/platform"]


def test_incomplete_provider_order_does_not_drop_a_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq")
    assert _labels() == ["groq/platform", "gemini/platform"]


def test_provider_without_a_key_is_skipped(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    assert _labels() == ["groq/platform"]


def test_user_keys_come_first_with_gemini_before_groq_and_exclude_platform():
    token = bind_user_keys(UserLLMKeys(gemini="user-gemini-key-0123456789", groq="user-groq-key-0123456789"))
    try:
        assert _labels() == ["gemini/user", "groq/user"]
    finally:
        reset_user_keys(token)


def test_user_with_only_groq_never_touches_platform_gemini():
    token = bind_user_keys(UserLLMKeys(groq="user-groq-key-0123456789"))
    try:
        assert _labels() == ["groq/user"]
    finally:
        reset_user_keys(token)


def test_platform_fallback_can_be_enabled_for_user_key_holders(monkeypatch):
    monkeypatch.setenv("LLM_USER_KEY_PLATFORM_FALLBACK", "true")
    token = bind_user_keys(UserLLMKeys(groq="user-groq-key-0123456789"))
    try:
        assert _labels() == ["groq/user", "gemini/platform", "groq/platform"]
    finally:
        reset_user_keys(token)


def test_no_providers_configured_raises_a_clear_error(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.delenv("GROQ_API_KEY")
    with pytest.raises(RAGPipelineError, match="No LLM providers configured"):
        InferenceRouter.call_with_rotation(lambda client: "never")
    assert InferenceRouter.is_configured() is False


# ── dispatch + failover ──────────────────────────────────────────────────────

def test_platform_call_prefers_groq_and_returns_result(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER_ORDER")
    seen = []

    def fn(client):
        seen.append((client.provider, client.base_url))
        return "ok"

    assert InferenceRouter.call_with_rotation(fn) == "ok"
    assert seen == [("groq", GROQ.base_url)]


def test_rate_limited_gemini_fails_over_to_groq_without_sleeping(monkeypatch):
    slept = []
    monkeypatch.setattr("pipeline.inference_router.time.sleep", lambda s: slept.append(s))
    calls = []

    def fn(client):
        calls.append(client.provider)
        if client.provider == "gemini":
            raise _status_err(429, "rate limited")
        return "from-groq"

    assert InferenceRouter.call_with_rotation(fn) == "from-groq"
    assert calls == ["gemini", "groq"]
    assert slept == []  # moving to another provider is immediate


def test_connection_error_fails_over():
    def fn(client):
        if client.provider == "gemini":
            raise _conn_err()
        return "from-groq"

    assert InferenceRouter.call_with_rotation(fn) == "from-groq"


@pytest.mark.parametrize("status,message", [
    (401, "API key not valid"),
    (400, "Please pass a valid API key."),
])
def test_rejected_platform_key_is_parked_so_the_next_call_skips_it(status, message):
    calls = []

    def fn(client):
        calls.append(client.provider)
        if client.provider == "gemini":
            raise _status_err(status, message)
        return "ok"

    InferenceRouter.call_with_rotation(fn)
    calls.clear()
    InferenceRouter.call_with_rotation(fn)
    assert calls == ["groq"]  # gemini parked for LLM_AUTH_COOLDOWN


def test_unretryable_status_raises_immediately_without_failover():
    calls = []

    def fn(client):
        calls.append(client.provider)
        raise _status_err(400, "invalid request")

    with pytest.raises(RAGPipelineError, match="unretryable status 400"):
        InferenceRouter.call_with_rotation(fn)
    assert calls == ["gemini"]


def test_gemini_400_auth_reason_in_response_body_rotates_to_groq():
    calls = []

    def fn(client):
        calls.append(client.provider)
        if client.provider == "gemini":
            exc = _status_err(400, "Error code: 400")
            exc.body = {"status": "INVALID_ARGUMENT", "message": "Please pass a valid API key."}
            raise exc
        return "ok"

    assert InferenceRouter.call_with_rotation(fn) == "ok"
    assert calls == ["gemini", "groq"]


def test_non_sdk_errors_propagate_untouched():
    def fn(client):
        raise KeyError("bug in caller")

    with pytest.raises(KeyError):
        InferenceRouter.call_with_rotation(fn)


def test_all_providers_exhausted_raises_pipeline_error():
    def fn(client):
        raise _status_err(503, "unavailable")

    with pytest.raises(RAGPipelineError, match="exhausted"):
        InferenceRouter.call_with_rotation(fn, max_retries=4)


def test_error_message_never_contains_an_api_key():
    secret = "user-gemini-SECRET-0123456789abcdef"

    def fn(client):
        raise _status_err(503, f"upstream failed for key {secret}")

    token = bind_user_keys(UserLLMKeys(gemini=secret))
    try:
        with pytest.raises(RAGPipelineError) as info:
            InferenceRouter.call_with_rotation(fn, max_retries=2)
    finally:
        reset_user_keys(token)
    assert secret not in str(info.value)
    assert "[redacted]" in str(info.value)


# ── user keys: breaker isolation + rejection notice ─────────────────────────

def test_user_key_failures_never_park_the_platform_providers():
    token = bind_user_keys(UserLLMKeys(gemini="user-gemini-key-0123456789"))
    try:
        def fn(client):
            raise _status_err(503, "down")

        with pytest.raises(RAGPipelineError):
            InferenceRouter.call_with_rotation(fn, max_retries=3)
    finally:
        reset_user_keys(token)
    stats = InferenceRouter.stats()
    assert stats["gemini"]["fail_streak"] == 0 and stats["gemini"]["cooling_down"] is False


@pytest.mark.parametrize("status,message", [
    (403, "permission denied"),
    (400, "Please pass a valid API key."),
])
def test_rejected_user_key_is_recorded_for_the_chat_route_to_report(status, message):
    keys = UserLLMKeys(gemini="user-gemini-key-0123456789")
    token = bind_user_keys(keys)
    try:
        def fn(client):
            raise _status_err(status, message)

        with pytest.raises(RAGPipelineError):
            InferenceRouter.call_with_rotation(fn, max_retries=2)
    finally:
        reset_user_keys(token)
    assert keys.rejected == ["gemini"]


def test_a_rejected_platform_key_is_not_reported_as_the_users_problem():
    keys = UserLLMKeys()  # bound but empty: user has no key
    token = bind_user_keys(keys)
    try:
        def fn(client):
            if client.provider == "gemini":
                raise _status_err(401, "bad key")
            return "ok"

        InferenceRouter.call_with_rotation(fn)
    finally:
        reset_user_keys(token)
    assert keys.rejected == []


# ── user keys across worker threads ─────────────────────────────────────────

def test_context_pool_propagates_user_keys_and_plain_pool_would_not():
    from concurrent.futures import ThreadPoolExecutor

    keys = UserLLMKeys(groq="user-groq-key-0123456789")
    token = bind_user_keys(keys)
    try:
        with ContextThreadPoolExecutor(max_workers=2) as pool:
            assert pool.submit(current_user_keys).result() is keys
            assert list(pool.map(lambda _: current_user_keys(), range(3))) == [keys] * 3
        with ThreadPoolExecutor(max_workers=1) as plain:
            assert plain.submit(current_user_keys).result() is None
    finally:
        reset_user_keys(token)


def test_context_pool_does_not_leak_keys_between_requests():
    with ContextThreadPoolExecutor(max_workers=1) as pool:
        token = bind_user_keys(UserLLMKeys(groq="user-a-key-0123456789"))
        try:
            assert pool.submit(current_user_keys).result() is not None
        finally:
            reset_user_keys(token)
        assert pool.submit(current_user_keys).result() is None


def test_user_keys_repr_and_str_hide_the_secrets():
    keys = UserLLMKeys(gemini="SECRETSECRET0123456789", groq="OTHERSECRET0123456789")
    for text in (repr(keys), str(keys), f"{keys}", f"{keys!r}"):
        assert "SECRET" not in text


# ── request shaping ──────────────────────────────────────────────────────────

class _FakeRaw:
    def __init__(self):
        self.kwargs = None
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="response"))])


def _client_for(provider_name: str):
    from pipeline.inference_router import _Candidate, _ProviderClient

    provider = GEMINI if provider_name == "gemini" else GROQ
    raw = _FakeRaw()
    return _ProviderClient(raw, _Candidate(provider, "k" * 20, "platform")), raw


def test_model_argument_is_replaced_with_the_active_providers_model(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test-model")
    client, raw = _client_for("gemini")
    client.chat.completions.create(model="Qwen/Qwen3-32B-AWQ", messages=[])
    assert raw.kwargs["model"] == "gemini-test-model"


def test_groq_free_key_defaults_use_separate_utility_and_answer_models(monkeypatch):
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    monkeypatch.delenv("GROQ_UTILITY_MODEL", raising=False)
    client, raw = _client_for("groq")
    client.chat.completions.create(messages=[], extra_body=InferenceRouter.minimal_reasoning())
    assert raw.kwargs["model"] == "openai/gpt-oss-20b"
    client.chat.completions.create(messages=[])
    assert raw.kwargs["model"] == "openai/gpt-oss-120b"


def test_reasoning_marker_is_translated_and_never_sent_raw(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.6-flash")
    client, raw = _client_for("gemini")
    client.chat.completions.create(model="x", messages=[], extra_body=InferenceRouter.minimal_reasoning())
    assert "aura_reasoning" not in raw.kwargs.get("extra_body", {})
    assert raw.kwargs["extra_body"]["reasoning_effort"] == "minimal"


@pytest.mark.parametrize("level", ["minimal", "low", "medium", "high"])
def test_launch_groq_model_override_and_reasoning_reach_provider(monkeypatch, level):
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq")
    client, raw = _client_for("groq")
    messages = [{"role": "user", "content": "Test question"}]
    assert InferenceRouter.model_name() == "openai/gpt-oss-120b"
    client.chat.completions.create(
        model="llama-3.3-70b-versatile", messages=messages,
        temperature=0, max_tokens=512, response_format={"type": "json_object"},
        extra_body={"aura_reasoning": level},
    )
    assert raw.kwargs == {
        "model": "openai/gpt-oss-120b", "messages": messages,
        "temperature": 0, "max_tokens": 512, "response_format": {"type": "json_object"},
        "extra_body": {"reasoning_effort": "low" if level == "minimal" else level},
    }


def test_other_extra_body_fields_survive_translation():
    client, raw = _client_for("groq")
    client.chat.completions.create(model="x", messages=[], extra_body={"custom": 1})
    assert raw.kwargs["extra_body"] == {"custom": 1}


@pytest.mark.parametrize(
    "provider,model,level,expected",
    [
        # Models documented to accept "minimal"
        (GEMINI, "gemini-3.6-flash", "minimal", {"reasoning_effort": "minimal"}),
        (GEMINI, "gemini-3.5-flash", "minimal", {"reasoning_effort": "minimal"}),
        (GEMINI, "gemini-3.1-flash-lite", "minimal", {"reasoning_effort": "minimal"}),
        # Newer / pro models reject "minimal" with a 400, so it becomes "low"
        (GEMINI, "gemini-3.7-flash", "minimal", {"reasoning_effort": "low"}),
        (GEMINI, "gemini-3.8-flash", "minimal", {"reasoning_effort": "low"}),
        (GEMINI, "gemini-3.1-pro", "minimal", {"reasoning_effort": "low"}),
        (GEMINI, "gemini-4-flash", "minimal", {"reasoning_effort": "low"}),  # unknown future model: safe floor
        # The other levels pass straight through on every model
        (GEMINI, "gemini-3.6-flash", "low", {"reasoning_effort": "low"}),
        (GEMINI, "gemini-3.8-flash", "medium", {"reasoning_effort": "medium"}),
        (GEMINI, "gemini-3.6-flash", "high", {"reasoning_effort": "high"}),
        # Groq: only gpt-oss takes a reasoning parameter; Llama takes none
        (GROQ, "openai/gpt-oss-20b", "minimal", {"reasoning_effort": "low"}),
        (GROQ, "openai/gpt-oss-20b", "high", {"reasoning_effort": "high"}),
        (GROQ, "llama-3.3-70b-versatile", "minimal", {}),
        (GROQ, "llama-3.3-70b-versatile", "high", {}),
    ],
)
def test_reasoning_params_per_provider_and_model(provider, model, level, expected):
    assert _reasoning_params(provider, model, level) == expected


@pytest.mark.parametrize("level", [None, "", "off", "bogus"])
def test_no_valid_level_means_provider_default(level):
    assert _reasoning_params(GEMINI, "gemini-3.6-flash", level) == {}


def test_answer_reasoning_level_is_configurable_and_defaults_to_low(monkeypatch):
    monkeypatch.delenv("AURA_ANSWER_THINKING_LEVEL", raising=False)
    assert InferenceRouter.answer_extra_body() == {"aura_reasoning": "low"}
    monkeypatch.setenv("AURA_ANSWER_THINKING_LEVEL", "HIGH")
    assert InferenceRouter.answer_extra_body() == {"aura_reasoning": "high"}
    monkeypatch.setenv("AURA_ANSWER_THINKING_LEVEL", "default")
    assert InferenceRouter.answer_extra_body() == {}
    monkeypatch.setenv("AURA_ANSWER_THINKING_LEVEL", "nonsense")
    assert InferenceRouter.answer_extra_body() == {"aura_reasoning": "low"}


def test_minimal_reasoning_is_the_lowest_level():
    assert InferenceRouter.minimal_reasoning() == {"aura_reasoning": "minimal", "aura_tier": "utility"}


# -- Gemini-specific request shaping ------------------------------------------

def test_gemini_does_not_receive_sampling_parameters(monkeypatch):
    monkeypatch.delenv("LLM_GEMINI_SAMPLING_PARAMS", raising=False)
    client, raw = _client_for("gemini")
    client.chat.completions.create(model="x", messages=[], temperature=0.0, top_p=0.9, top_k=40, max_tokens=10)
    for name in ("temperature", "top_p", "top_k"):
        assert name not in raw.kwargs


def test_groq_keeps_sampling_parameters():
    client, raw = _client_for("groq")
    client.chat.completions.create(model="x", messages=[], temperature=0.0, top_p=0.9, max_tokens=10)
    assert raw.kwargs["temperature"] == 0.0 and raw.kwargs["top_p"] == 0.9 and raw.kwargs["max_tokens"] == 10


def test_sampling_parameters_can_be_re_enabled_for_gemini(monkeypatch):
    monkeypatch.setenv("LLM_GEMINI_SAMPLING_PARAMS", "true")
    client, raw = _client_for("gemini")
    client.chat.completions.create(model="x", messages=[], temperature=0.2, max_tokens=10)
    assert raw.kwargs["temperature"] == 0.2


@pytest.mark.parametrize(
    "level,headroom",
    [("minimal", 512), ("low", 1536), ("medium", 4096), ("high", 8192), (None, 4096)],
)
def test_gemini_gets_thinking_headroom_on_top_of_the_requested_output(monkeypatch, level, headroom):
    monkeypatch.delenv("LLM_GEMINI_THINKING_HEADROOM", raising=False)
    client, raw = _client_for("gemini")
    extra = {"aura_reasoning": level} if level else None
    client.chat.completions.create(model="x", messages=[], max_tokens=1000, extra_body=extra)
    assert raw.kwargs["max_tokens"] == 1000 + headroom


def test_tiny_classifier_budgets_are_not_starved_by_thinking(monkeypatch):
    """The guardrails ask for 5 and 12 tokens. Gemini counts thinking inside that."""
    monkeypatch.delenv("LLM_GEMINI_THINKING_HEADROOM", raising=False)
    client, raw = _client_for("gemini")
    client.chat.completions.create(model="x", messages=[], max_tokens=5, extra_body=InferenceRouter.minimal_reasoning())
    assert raw.kwargs["max_tokens"] >= 5 + 512


def test_groq_output_budget_is_left_alone():
    client, raw = _client_for("groq")
    client.chat.completions.create(model="x", messages=[], max_tokens=5, extra_body=InferenceRouter.minimal_reasoning())
    assert raw.kwargs["max_tokens"] == 5


def test_headroom_override_and_the_model_output_ceiling(monkeypatch):
    monkeypatch.setenv("LLM_GEMINI_THINKING_HEADROOM", "100")
    client, raw = _client_for("gemini")
    client.chat.completions.create(model="x", messages=[], max_tokens=1000)
    assert raw.kwargs["max_tokens"] == 1100
    client.chat.completions.create(model="x", messages=[], max_tokens=70000)
    assert raw.kwargs["max_tokens"] == 65536


def test_a_call_without_a_token_limit_is_not_given_one():
    client, raw = _client_for("gemini")
    client.chat.completions.create(model="x", messages=[])
    assert "max_tokens" not in raw.kwargs


# -- empty reply at the token limit -------------------------------------------

def _resp(content, finish, tool_calls=None):
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish)])


class _SequenceRaw:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(dict(kwargs))
        return self.responses.pop(0)


def _gemini_client(raw):
    from pipeline.inference_router import _Candidate, _ProviderClient
    return _ProviderClient(raw, _Candidate(GEMINI, "k" * 20, "platform"))


def test_empty_reply_at_the_limit_is_retried_once_with_more_room(monkeypatch):
    monkeypatch.delenv("LLM_GEMINI_THINKING_HEADROOM", raising=False)
    raw = _SequenceRaw(_resp(None, "length"), _resp("SAFE", "stop"))
    out = _gemini_client(raw).chat.completions.create(
        model="x", messages=[], max_tokens=12, extra_body=InferenceRouter.minimal_reasoning())
    assert out.choices[0].message.content == "SAFE"
    assert len(raw.calls) == 2
    assert raw.calls[1]["max_tokens"] == raw.calls[0]["max_tokens"] * 2


@pytest.mark.parametrize(
    "first",
    [
        _resp("partial answer", "length"),                         # text exists: truncation, not starvation
        _resp(None, "stop"),                                       # empty for another reason
        _resp(None, "length", tool_calls=[SimpleNamespace()]),    # a tool call is output
    ],
)
def test_only_a_starved_empty_reply_is_retried(first):
    raw = _SequenceRaw(first)
    _gemini_client(raw).chat.completions.create(model="x", messages=[], max_tokens=12)
    assert len(raw.calls) == 1


def test_streams_are_never_retried():
    raw = _SequenceRaw(_resp(None, "length"))
    _gemini_client(raw).chat.completions.create(model="x", messages=[], max_tokens=12, stream=True)
    assert len(raw.calls) == 1


def test_retry_happens_at_most_once():
    raw = _SequenceRaw(_resp(None, "length"), _resp(None, "length"))
    out = _gemini_client(raw).chat.completions.create(model="x", messages=[], max_tokens=12)
    assert len(raw.calls) == 2 and out.choices[0].message.content is None


# ── key validation (Settings) ────────────────────────────────────────────────

@pytest.mark.parametrize(
    "status,expected",
    [(200, True), (401, False), (403, False), (400, False), (500, None), (429, None)],
)
def test_validate_key_maps_provider_status(monkeypatch, status, expected):
    monkeypatch.setattr(
        "pipeline.inference_router.httpx.get",
        lambda *a, **k: httpx.Response(status, request=httpx.Request("GET", "https://x")),
    )
    assert InferenceRouter.validate_key("gemini", "k" * 20)[0] is expected


def test_validate_key_reports_unknown_when_provider_unreachable(monkeypatch):
    def boom(*a, **k):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr("pipeline.inference_router.httpx.get", boom)
    assert InferenceRouter.validate_key("groq", "k" * 20)[0] is None


def test_validate_key_rejects_unknown_provider():
    assert InferenceRouter.validate_key("openai", "k" * 20)[0] is False


# ── wire format (real OpenAI SDK -> mocked HTTP transport) ───────────────────

def _completion_json(text="hi"):
    return {
        "id": "x", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}],
    }


def _install_transport(provider_name: str, handler):
    InferenceRouter._http[provider_name] = httpx.Client(transport=httpx.MockTransport(handler))


def test_stalled_platform_answer_uses_groq_then_retries_gemini_after_a_minute(monkeypatch):
    from pipeline.model_call_budget import model_call_budget
    from pipeline import inference_router as router

    now = [time.monotonic()]
    monkeypatch.setattr(router.time, "monotonic", lambda: now[0])
    monkeypatch.delenv("AURA_GEMINI_FALLBACK_TIMEOUT_S", raising=False)
    calls = []

    def reply(request):
        assert request.extensions["timeout"]["read"] == 6.0
        calls.append("gemini")
        if len(calls) == 1:
            raise httpx.ReadTimeout("no response", request=request)
        return stream()

    def stream():
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              text='data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')

    _install_transport("gemini", reply)
    _install_transport("groq", lambda request: calls.append("groq") or stream())
    for elapsed in (0, 30, 31):
        now[0] += elapsed
        with model_call_budget(3):
            output = InferenceRouter.call_with_rotation(
                lambda c: c.chat.completions.create(messages=[], stream=True), preferred="gemini")
            assert [part.choices[0].delta.content for part in output] == ["ok"]
    assert calls == ["gemini", "groq", "groq", "gemini"]


@pytest.mark.parametrize("backup,stream,utility,expected", [
    (False, True, False, 28.0), (True, False, False, 28.0),
    (True, True, True, 12.0), (True, True, False, 4.0),
])
def test_gemini_idle_limit_only_for_streaming_answers_with_backup(monkeypatch, backup, stream, utility, expected):
    from pipeline.model_call_budget import model_call_budget

    if not backup:
        monkeypatch.delenv("GROQ_API_KEY")
    monkeypatch.setenv("AURA_GEMINI_FALLBACK_TIMEOUT_S", "4")
    monkeypatch.setenv("LLM_READ_TIMEOUT", "28")
    monkeypatch.setenv("LLM_UTILITY_READ_TIMEOUT", "12")
    seen = []

    def reply(request):
        seen.append(request.extensions["timeout"]["read"])
        if stream:
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text='data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json=_completion_json())

    _install_transport("gemini", reply)
    _install_transport("groq", lambda request: pytest.fail("healthy Gemini should answer"))
    with model_call_budget(3):
        output = InferenceRouter.call_with_rotation(
            lambda c: c.chat.completions.create(
                messages=[], stream=stream, extra_body={"aura_tier": "utility"} if utility else {}),
            preferred="gemini")
        if stream:
            list(output)
    assert seen == [expected]


def test_gemini_request_hits_the_openai_compat_endpoint_with_bearer_auth_and_model(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.6-flash")
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = __import__("json").loads(request.content)
        return httpx.Response(200, json=_completion_json())

    _install_transport("gemini", handler)
    out = InferenceRouter.call_with_rotation(
        lambda c: c.chat.completions.create(
            model="Qwen/Qwen3-32B-AWQ", messages=[{"role": "user", "content": "q"}],
            temperature=0, max_tokens=50, extra_body=InferenceRouter.minimal_reasoning(),
        )
    )
    assert out.choices[0].message.content == "hi"
    assert seen["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert seen["auth"] == f"Bearer {PLATFORM_GEMINI}"
    assert seen["body"]["model"] == "gemini-3.5-flash-lite"            # call site's own model id replaced
    assert seen["body"]["reasoning_effort"] == "minimal"          # lowest level 3.5 Flash-Lite accepts
    assert "aura_reasoning" not in seen["body"] and "chat_template_kwargs" not in seen["body"]
    assert "temperature" not in seen["body"]                      # Google: leave sampling at its default
    assert seen["body"]["max_tokens"] == 50 + 512                 # thinking allowance added


def test_user_key_is_the_one_sent_on_the_wire_not_the_platform_key():
    seen = {}

    def handler(request: httpx.Request):
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json=_completion_json())

    _install_transport("groq", handler)
    token = bind_user_keys(UserLLMKeys(groq="user-groq-key-0123456789"))
    try:
        InferenceRouter.call_with_rotation(
            lambda c: c.chat.completions.create(model="x", messages=[{"role": "user", "content": "q"}])
        )
    finally:
        reset_user_keys(token)
    assert seen["auth"] == "Bearer user-groq-key-0123456789"


def test_real_429_from_gemini_fails_over_to_groq_over_the_wire():
    hits = []

    def gemini(request):
        hits.append("gemini")
        return httpx.Response(429, json={"error": {"message": "quota exceeded"}}, headers={"retry-after": "7"})

    def groq(request):
        hits.append("groq")
        assert request.url.host == "api.groq.com"
        return httpx.Response(200, json=_completion_json("from groq"))

    _install_transport("gemini", gemini)
    _install_transport("groq", groq)
    out = InferenceRouter.call_with_rotation(
        lambda c: c.chat.completions.create(model="x", messages=[{"role": "user", "content": "q"}])
    )
    assert out.choices[0].message.content == "from groq" and hits == ["gemini", "groq"]
    assert InferenceRouter.stats()["gemini"]["cooling_down"] is True  # honours retry-after


def test_two_own_keys_use_groq_for_utility_and_gemini_for_answers():
    keys = UserLLMKeys(groq="user-groq", gemini="user-gemini")
    token = bind_user_keys(keys)
    try:
        assert InferenceRouter.call_with_rotation(lambda c: c.provider, utility=True) == "groq"
        assert InferenceRouter.call_with_rotation(lambda c: c.provider) == "gemini"
    finally:
        reset_user_keys(token)


def test_public_request_can_fail_over_on_its_third_attempt(monkeypatch):
    from pipeline.model_call_budget import (
        ModelBudgetExceeded, chat_call_limit, consume_call, model_call_budget,
    )
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", "true")
    seen = []

    def groq(request):
        seen.append("groq")
        return httpx.Response(200, json=_completion_json("from groq"))

    def gemini(request):
        seen.append("gemini")
        return httpx.Response(429, json={"error": {"message": "quota exceeded"}})

    _install_transport("groq", groq)
    _install_transport("gemini", gemini)
    keys = UserLLMKeys(groq="user-groq", gemini="user-gemini")
    token = bind_user_keys(keys)
    try:
        with model_call_budget(chat_call_limit()):
            call = lambda c: c.chat.completions.create(messages=[])
            InferenceRouter.call_with_rotation(call, utility=True)
            answer = InferenceRouter.call_with_rotation(call)
            assert answer.choices[0].message.content == "from groq"
            consume_call()  # the call Gemini rejected with 429 was given back
            with pytest.raises(ModelBudgetExceeded):
                consume_call()
    finally:
        reset_user_keys(token)
    assert seen == ["groq", "gemini", "groq"]
    assert keys.rate_limited == ["gemini"]


def test_exhausted_user_key_is_skipped_for_rest_of_chat(monkeypatch):
    from pipeline.model_call_budget import model_call_budget
    monkeypatch.setenv("LLM_USER_KEY_PLATFORM_FALLBACK", "true")
    monkeypatch.setattr("pipeline.inference_router.time.sleep", lambda _: pytest.fail("Unexpected backoff"))
    keys = UserLLMKeys(groq="only-owned-key")
    token = bind_user_keys(keys)
    seen = []
    def reject(client):
        seen.append(client.provider)
        raise _status_err(429)
    try:
        with model_call_budget(2):
            for _ in range(2):
                with pytest.raises(RAGPipelineError):
                    InferenceRouter.call_with_rotation(reject)
    finally:
        reset_user_keys(token)
    assert seen == ["groq"]
    assert keys.rate_limited == ["groq"]


# ── rate limits (#116) ───────────────────────────────────────────────────────

def _call(c):
    return c.chat.completions.create(model="x", messages=[{"role": "user", "content": "q"}])


def test_after_a_429_the_question_still_has_calls_for_a_plan_and_an_answer():
    from pipeline.model_call_budget import model_call_budget, rate_limited
    hits = []

    def groq(request):
        hits.append("groq")
        return httpx.Response(429, json={"error": {"message": "rate limit reached"}})

    def gemini(request):
        hits.append("gemini")
        return httpx.Response(200, json=_completion_json("ok"))

    _install_transport("groq", groq)
    _install_transport("gemini", gemini)
    # Two calls: one for the plan and one for the answer. The rejected
    # call is given back, so the failover does not use up the answer's call.
    with model_call_budget(2):
        plan = InferenceRouter.call_with_rotation(_call, utility=True)
        answer = InferenceRouter.call_with_rotation(_call)
        assert rate_limited() is True
    assert plan.choices[0].message.content == "ok"
    assert answer.choices[0].message.content == "ok"
    assert hits == ["groq", "gemini", "gemini"]


def test_a_rejected_call_is_given_back_at_most_once_per_question():
    from pipeline.model_call_budget import (
        ModelBudgetExceeded, consume_call, model_call_budget, refund_call,
    )
    assert refund_call() is False  # no question in progress
    with model_call_budget(2):
        assert refund_call() is False  # nothing used yet
        consume_call()
        consume_call()
        assert refund_call() is True
        consume_call()
        assert refund_call() is False
        with pytest.raises(ModelBudgetExceeded):
            consume_call()


def test_a_full_per_minute_count_sends_the_next_call_to_the_fallback_without_trying_the_main(monkeypatch):
    monkeypatch.setenv("LLM_GROQ_CALLS_PER_MINUTE", "2")
    hits = []

    def groq(request):
        hits.append("groq")
        return httpx.Response(200, json=_completion_json("from groq"))

    def gemini(request):
        hits.append("gemini")
        return httpx.Response(200, json=_completion_json("from gemini"))

    _install_transport("groq", groq)
    _install_transport("gemini", gemini)
    for _ in range(3):
        out = InferenceRouter.call_with_rotation(_call, utility=True)
    assert hits == ["groq", "groq", "gemini"]
    assert out.choices[0].message.content == "from gemini"


def test_the_per_minute_count_only_covers_the_last_60_seconds(monkeypatch):
    monkeypatch.setenv("LLM_GROQ_CALLS_PER_MINUTE", "1")
    clock = [1000.0]
    monkeypatch.setattr("pipeline.inference_router.time",
                        SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda s: None))
    seen = []
    fn = lambda c: seen.append(c.provider) or "ok"
    InferenceRouter.call_with_rotation(fn, utility=True)
    InferenceRouter.call_with_rotation(fn, utility=True)
    clock[0] += 61
    InferenceRouter.call_with_rotation(fn, utility=True)
    assert seen == ["groq", "gemini", "groq"]


def test_a_full_count_still_uses_the_main_provider_when_there_is_no_fallback(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.setenv("LLM_GROQ_CALLS_PER_MINUTE", "1")
    seen = []
    fn = lambda c: seen.append(c.provider) or "ok"
    InferenceRouter.call_with_rotation(fn, utility=True)
    InferenceRouter.call_with_rotation(fn, utility=True)
    assert seen == ["groq", "groq"]


def test_per_minute_counting_is_off_unless_a_limit_is_set():
    seen = []
    fn = lambda c: seen.append(c.provider) or "ok"
    for _ in range(5):
        InferenceRouter.call_with_rotation(fn, utility=True)
    assert seen == ["groq"] * 5


def test_a_rate_limit_turns_the_stop_message_into_a_busy_reply():
    from pipeline.model_call_budget import (
        BUSY_MESSAGE, ModelBudgetExceeded, consume_call, model_call_budget, note_rate_limited,
    )
    assert BUSY_MESSAGE == "Lots of students are using AURA right now ☀️ Please try again in about a minute."
    with model_call_budget(1):
        consume_call()
        note_rate_limited()
        with pytest.raises(ModelBudgetExceeded, match="try again in about a minute"):
            consume_call()


def test_planning_gets_at_most_15_seconds_and_leaves_the_rest_for_the_answer(monkeypatch):
    import pipeline.model_call_budget as mcb
    clock = [100.0]
    monkeypatch.setattr(mcb, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    with mcb.model_call_budget(3, deadline=155.0):
        with pytest.raises(mcb.ModelBudgetExceeded):
            with mcb.planning_window():
                assert mcb.remaining_seconds() == pytest.approx(15)
                clock[0] += 16
                mcb.consume_call()
        # The planning stop does not end the question.
        assert mcb.remaining_seconds() == pytest.approx(39)
        mcb.consume_call()


class _FakeRedis:
    def __init__(self):
        self.store = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, ttl_seconds):
        self.store[key] = value
        return True


class _CountingPlanner:
    def __init__(self, intent="public_rag"):
        self.calls = 0
        self.intent = intent

    def plan_turn(self, query, history=None, summary=None):
        self.calls += 1
        return {"intent": self.intent, "safety": "safe",
                "sub_queries": [{"query": query, "folders": ["admissions"], "entities": {}}]}


@pytest.fixture
def plan_cache(monkeypatch):
    from pipeline.retrieval import plan_cache as module
    fake = _FakeRedis()
    monkeypatch.setattr("pipeline.redis_client.get_value", fake.get)
    monkeypatch.setattr("pipeline.redis_client.set_value", fake.set)
    monkeypatch.setenv("AURA_PLAN_CACHE_TTL_SECONDS", "3600")
    return module, fake


def test_a_repeated_public_question_reuses_its_validated_plan(plan_cache):
    module, fake = plan_cache
    planner = _CountingPlanner()
    first = module.cached_plan_turn(planner, "What is the B.Tech fee?", [], "")
    again = module.cached_plan_turn(planner, "  what is the b.tech fee ", [], "")
    assert planner.calls == 1
    assert again == first
    assert len(fake.store) == 1


def test_a_plan_with_chat_history_or_a_personal_question_is_never_cached(plan_cache):
    module, fake = plan_cache
    planner = _CountingPlanner()
    history = [{"role": "user", "content": "Tell me about B.Tech"}]
    for _ in range(2):
        module.cached_plan_turn(planner, "What is the fee?", history, "")
        module.cached_plan_turn(planner, "What is the fee?", [], "Earlier we talked about B.Tech.")
        module.cached_plan_turn(planner, "What is my fee?", [], "")
        module.cached_plan_turn(planner, "Which courses am I taking?", [], "")
    assert planner.calls == 8
    personal = _CountingPlanner(intent="personal")
    for _ in range(2):
        module.cached_plan_turn(personal, "Show the hostel timings", [], "")
    assert personal.calls == 2
    assert fake.store == {}


def test_the_plan_cache_key_changes_with_the_corpus_and_the_prompt(plan_cache, monkeypatch):
    module, _ = plan_cache
    monkeypatch.setenv("AURA_CORPUS_VERSION", "1")
    old = module.plan_cache_key("Hostel rules?")
    assert module.plan_cache_key("hostel   rules") == old
    monkeypatch.setenv("AURA_CORPUS_VERSION", "2")
    assert module.plan_cache_key("hostel rules") != old
    monkeypatch.setattr("pipeline.retrieval.folder_planner.PROMPT", "a different prompt")
    monkeypatch.setenv("AURA_CORPUS_VERSION", "1")
    assert module.plan_cache_key("hostel rules") != old


def test_the_plan_cache_is_off_unless_a_ttl_is_set(plan_cache, monkeypatch):
    module, fake = plan_cache
    monkeypatch.delenv("AURA_PLAN_CACHE_TTL_SECONDS")
    planner = _CountingPlanner()
    module.cached_plan_turn(planner, "What is the B.Tech fee?", [], "")
    module.cached_plan_turn(planner, "What is the B.Tech fee?", [], "")
    assert planner.calls == 2 and fake.store == {}


# ── Request-Scoped Latency Tracker ───────────────────────────────────────

import time as _latency_time
from pipeline.latency_tracker import _latency_data, init_tracker, reset_tracker, track_segment


def test_track_segment_accumulation():
    data, token = init_tracker()
    try:
        with track_segment("guardrail_time"):
            _latency_time.sleep(0.01)
        with track_segment("guardrail_time"):
            _latency_time.sleep(0.01)
        with track_segment("retrieval_time"):
            _latency_time.sleep(0.01)
        assert data["guardrail_time"] >= 0.015
        assert data["retrieval_time"] >= 0.008
        assert data["generation_time"] == 0.0
    finally:
        reset_tracker(token)
        assert _latency_data.get() is None


def test_uninitialized_tracking_fails_safely():
    with track_segment("guardrail_time"):
        _latency_time.sleep(0.01)


@pytest.mark.parametrize("tokens,status,expected", [
    (8000, 200, ["groq"]),
    (8001, 200, ["gemini"]),
    (7900, 429, ["groq", "gemini"]),
    (7900, 413, ["groq", "gemini"]),
    (8001, None, []),
])
def test_chat_groq_tpm_switch(monkeypatch, tokens, status, expected):
    from api.routes.chat_routes import _answer_feedback, _resolve_limit_info
    from pipeline.model_call_budget import model_call_budget
    from pipeline.query_diagnostics import QueryDiagnostics, collect_diagnostics

    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq,gemini")
    monkeypatch.setenv("AURA_GROQ_REQUEST_TPM", "8000")
    monkeypatch.setattr("pipeline.token_budget.TokenBudget.estimate_completion_input", lambda self, kw: tokens - 500)
    keys = UserLLMKeys(groq="user-groq-key-0123456789", gemini="user-gemini-key-0123456789" if status else None)
    hits = []

    def groq(request):
        hits.append("groq")
        if status == 200:
            return httpx.Response(200, json=_completion_json())
        msg = "Rate limit reached on tokens per minute (TPM): Limit 8000, Used 600, Requested 7900."
        return httpx.Response(status, json={"error": {"message": msg}})

    def gemini(request):
        hits.append("gemini")
        assert request.headers["authorization"] == f"Bearer {keys.gemini}"
        return httpx.Response(200, json=_completion_json())

    _install_transport("groq", groq)
    _install_transport("gemini", gemini)
    diagnostics = QueryDiagnostics()
    token = bind_user_keys(keys)
    try:
        with model_call_budget(3), collect_diagnostics(diagnostics):
            def ask():
                return InferenceRouter.call_with_rotation(
                    lambda c: c.chat.completions.create(model="x", messages=[], max_tokens=500),
                    max_retries=1,
                )
            if status is None:
                with pytest.raises(RAGPipelineError):
                    ask()
                detail = _resolve_limit_info(None, keys, diagnostics)
                assert "Add a Gemini API key" in detail.reason and detail.needs_key_action
            else:
                assert ask().choices[0].message.content == "hi"
                notice, detail = _answer_feedback(keys, diagnostics, _resolve_limit_info(None, keys, diagnostics))
                assert detail is None
                if "gemini" in expected:
                    assert "TPM" in notice and "used your Gemini key" in notice
                    assert "Add a Gemini" not in notice
                else:
                    assert not notice
    finally:
        reset_user_keys(token)
    assert hits == expected


@pytest.mark.parametrize("plan,multi,expected", [
    ({"intent": "overview"}, False, "groq"),
    ({"guidance": "procedure"}, False, "gemini"),
    ({"intent": "eligibility"}, False, "gemini"),
    ({"query_decomposition": ["a", "b"]}, False, "gemini"),
    ({}, True, "gemini"),
])
def test_answer_preference_uses_plan(plan, multi, expected):
    from pipeline.generation.answer_generator import _answer_provider

    assert _answer_provider(plan, multi) == expected
    assert InferenceRouter.call_with_rotation(lambda client: client.provider, preferred=expected) == expected


@pytest.mark.parametrize("files,expected", [
    ([], "groq"), (["a", "b"], "groq"), (["a", "b", "c"], "gemini"),
    (["a", "a", "b", "b"], "groq"),
    (["a", "b", "c", "d"], "gemini"),
    (["a", "b", "c", "d", "e"], "gemini"),
])
def test_answer_preference_counts_sources(files, expected):
    from pipeline.generation.answer_generator import _answer_provider

    context = "".join(f'<doc id="{i}" url="{file}.md">chunk</doc>' for i, file in enumerate(files))
    assert _answer_provider({}, False, context=context) == expected
    assert InferenceRouter.call_with_rotation(lambda client: client.provider, preferred=expected) == expected


@pytest.mark.parametrize("failure", [
    "missing", "timeout", "empty", "408", "503", "401", "403", "404", "429",
    "empty_stream", "stream_timeout", "bad_stream", "missing_message", "length",
])
def test_gemini_failover_before_output(monkeypatch, failure):
    import json
    from pipeline.model_call_budget import model_call_budget

    hits = []

    class Stalled(httpx.SyncByteStream):
        def __iter__(self):
            yield b'data: {"choices":[{"index":0,"delta":{"role":"assistant"}}]}\n\n'
            raise httpx.ReadTimeout("No content")

    def gemini(request):
        hits.append(json.loads(request.content)["model"])
        if failure == "timeout":
            raise httpx.ReadTimeout("Timed out", request=request)
        if failure == "missing_message":
            return httpx.Response(200, json={"choices": [{"index": 0}]})
        if failure == "length":
            return httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}]})
        if failure == "bad_stream":
            return httpx.Response(200, text="data: {broken\n\n", headers={"content-type": "text/event-stream"})
        if failure.isdigit():
            return httpx.Response(int(failure), json={"error": {"message": "busy"}})
        if failure == "stream_timeout":
            return httpx.Response(200, stream=Stalled(), headers={"content-type": "text/event-stream"})
        if failure == "empty_stream":
            return httpx.Response(200, text="data: [DONE]\n\n", headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=_completion_json(""))

    def groq(request):
        body = json.loads(request.content)
        hits.append(body["model"])
        assert request.headers["authorization"] == "Bearer user-groq-key-0123456789"
        if body.get("stream"):
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text='data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json=_completion_json("ok"))

    _install_transport("gemini", gemini)
    _install_transport("groq", groq)
    stream = "stream" in failure
    token = bind_user_keys(UserLLMKeys(groq="user-groq-key-0123456789",
                                      gemini=None if failure == "missing" else "user-gemini-key-0123456789"))
    try:
        with model_call_budget(3):
            result = InferenceRouter.call_with_rotation(
                lambda client: client.chat.completions.create(messages=[], max_tokens=200, stream=stream),
                preferred="gemini", max_retries=1,
            )
            if stream:
                assert [chunk.choices[0].delta.content for chunk in result] == ["ok"]
            else:
                assert result.choices[0].message.content == "ok"
    finally:
        reset_user_keys(token)
    expected = [] if failure == "missing" else ["gemini-3.6-flash"]
    if failure == "503":
        expected.append("gemini-3.5-flash-lite")
    assert hits == expected + ["openai/gpt-oss-120b"]


def test_gemini_stream_replays_first_chunk_and_never_restarts_after_output():
    class Partial(httpx.SyncByteStream):
        def __iter__(self):
            yield b'data: {"choices":[{"index":0,"delta":{"content":"first"}}]}\n\n'
            raise httpx.ReadTimeout("Disconnected")

    _install_transport("groq", lambda req: pytest.fail("Must not restart a visible answer"))
    _install_transport("gemini", lambda req: httpx.Response(
        200, stream=Partial(), headers={"content-type": "text/event-stream"}))
    stream = InferenceRouter.call_with_rotation(
        lambda c: c.chat.completions.create(messages=[], stream=True), preferred="gemini")
    assert next(stream).choices[0].delta.content == "first"
    with pytest.raises((httpx.ReadTimeout, APIConnectionError)):
        next(stream)


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("question,count", [
    ("What facilities are on campus?", 3),
    ("Give me a complete semester-wise breakdown of the BTech ICT curriculum from semester 1 to 8, "
     "including course codes, names, credits, electives and graduation requirements.", 1),
    ("I have a leaking pipe in my hostel. What should I do?", 1),
])
def test_gemini_first_routes_with_groq_backup(stream, fallback, question, count, monkeypatch):
    import json
    from pipeline.generation.answer_generator import AnswerGenerator
    from pipeline.model_call_budget import model_call_budget

    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq,gemini")
    monkeypatch.setenv("AURA_LONG_ANSWER_TOKENS", "3072")
    seen = []

    def handler(request):
        body = json.loads(request.content)
        gemini = body["model"].startswith("gemini")
        seen.append("gemini" if gemini else "groq")
        if gemini and fallback:
            raise httpx.ReadTimeout("timeout", request=request)
        if stream:
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text='data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json=_completion_json("ok"))

    for name in ("groq", "gemini"):
        _install_transport(name, handler)
    token = bind_user_keys(UserLLMKeys(groq="user-groq-key-0123456789", gemini="user-gemini-key-0123456789"))
    try:
        from pipeline.query_diagnostics import QueryDiagnostics, collect_diagnostics, safe_diagnostics
        diagnostics = QueryDiagnostics()
        with model_call_budget(3), collect_diagnostics(diagnostics):
            AnswerGenerator().generate(
                question,
                "".join(f'<doc id="{i}" url="{i}.md">Campus</doc>' for i in range(1, count + 1)),
                {"intent": "overview"}, on_delta=(lambda text: None) if stream else None)
    finally:
        reset_user_keys(token)
    assert seen == (["gemini", "groq"] if fallback else ["gemini"])
    assert diagnostics.answer_provider() == seen[-1]
    assert safe_diagnostics(diagnostics.snapshot())["answer_provider"] == seen[-1]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("tokens,expected", [(8000, "groq"), (8001, "gemini")])
def test_short_source_answer_routes_by_total_tokens(stream, tokens, expected, monkeypatch):
    import json
    from pipeline.generation.answer_generator import AnswerGenerator
    from pipeline.model_call_budget import model_call_budget

    monkeypatch.setattr(AnswerGenerator, "_budget_max_tokens", lambda *args, **kw: 500)
    monkeypatch.setenv("AURA_GROQ_REQUEST_TPM", "8000")
    monkeypatch.setattr("pipeline.token_budget.TokenBudget.estimate_completion_input",
                        lambda self, params: tokens - 500)
    seen = []

    def handler(request):
        model = json.loads(request.content)["model"]
        seen.append("gemini" if model.startswith("gemini") else "groq")
        if stream:
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text='data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json=_completion_json("ok"))

    for name in ("groq", "gemini"):
        _install_transport(name, handler)
    with model_call_budget(3):
        AnswerGenerator().generate("Where is the library?",
                                   '<doc id="1" url="campus.md">Campus</doc>',
                                   {"intent": "overview"},
                                   on_delta=(lambda text: None) if stream else None)
    assert seen == [expected]


def _tpm_window_full(wait):
    message = f"Rate limit reached on tokens per minute (TPM): Limit 8000, Used 7200, Requested 1200. Please try again in {wait}."
    return httpx.Response(429, json={"error": {"message": message}})


@pytest.mark.parametrize("own_keys", [False, True])
@pytest.mark.parametrize("wait, expected, waits", [
    ("2.5s", ["groq", "groq"], [2.6]), ("3.75s", ["groq", "gemini"], []), ("22s", ["groq", "gemini"], []),
])
def test_a_small_answer_waits_for_groq_or_goes_to_gemini(monkeypatch, own_keys, wait, expected, waits):
    from pipeline import model_call_budget as budget

    hits, waited = [], []

    def groq(request):
        hits.append("groq")
        return _tpm_window_full(wait) if len(hits) == 1 else httpx.Response(200, json=_completion_json("ok"))

    def gemini(request):
        hits.append("gemini")
        return httpx.Response(200, json=_completion_json("ok"))

    _install_transport("groq", groq)
    _install_transport("gemini", gemini)
    monkeypatch.setattr(budget, "wait_within_budget", waited.append)
    token = bind_user_keys(UserLLMKeys(groq="user-groq-key-0123456789", gemini="user-gemini-key-0123456789") if own_keys else None)
    try:
        with budget.model_call_budget(3):
            result = InferenceRouter.call_with_rotation(
                lambda client: client.chat.completions.create(messages=[], max_tokens=500), preferred="groq")
    finally:
        reset_user_keys(token)
    assert result.choices[0].message.content == "ok"
    assert (hits, waited) == (expected, pytest.approx(waits))


def test_groq_is_waited_for_only_once(monkeypatch):
    from pipeline import model_call_budget as budget

    hits, waited = [], []
    _install_transport("groq", lambda request: hits.append("groq") or _tpm_window_full("1s"))
    _install_transport("gemini", lambda request: hits.append("gemini") or httpx.Response(200, json=_completion_json("ok")))
    monkeypatch.setattr(budget, "wait_within_budget", waited.append)
    with budget.model_call_budget(3):
        InferenceRouter.call_with_rotation(
            lambda client: client.chat.completions.create(messages=[], max_tokens=500), preferred="groq")
    assert hits == ["groq", "groq", "gemini"] and len(waited) == 1


@pytest.mark.parametrize("field", ["path", "document_id"])
def test_policy_files_on_same_portal_count_once_per_path(field):
    from pipeline.generation.answer_generator import _answer_provider

    sources = [{field: f"{file}.md", "url": "https://portal.example/index", "start_line": i}
               for i, file in enumerate(("a", "b", "b", "c"))]
    assert _answer_provider({}, False, sources=sources[:-1]) == "groq"
    assert _answer_provider({}, False, sources=sources) == "gemini"


def test_long_answer_signals_do_not_require_multiple_queries():
    from pipeline.generation.answer_generator import _answer_provider

    assert _answer_provider({"requires_complete_list": True}, False) == "gemini"
    assert _answer_provider({}, False, "Give a comprehensive comparison of campus facilities") == "gemini"
    assert _answer_provider({}, False, "BTech MnC semesters III through VI") == "gemini"
    assert _answer_provider({}, False, "When does semester 5 start?") == "groq"


@pytest.mark.parametrize("plan,query", [
    ({"guidance": "emergency"}, "What should I do now?"),
    ({"guidance": "procedure"}, "How can I submit this form?"),
    ({"intent": "comparison"}, "Compare two options"),
    ({"multi_entity_query": True}, "What are the options?"),
    ({}, "Seniors are threatening me in the hostel. What should I do?"),
])
def test_situations_and_complex_questions_keep_gemini_with_one_file(plan, query):
    from pipeline.generation.answer_generator import _answer_provider
    assert _answer_provider(plan, False, query, sources=[{"path": "policy.md"}]) == "gemini"

@pytest.mark.parametrize("preferred", ["groq", "gemini"])
@pytest.mark.parametrize("field", ["max_tokens", "max_completion_tokens"])
def test_groq_backup_fits_output_without_cutting_input(monkeypatch, preferred, field):
    import json
    from pipeline.model_call_budget import model_call_budget

    monkeypatch.setenv("AURA_GROQ_REQUEST_TPM", "8000")
    monkeypatch.setenv("AURA_GROQ_MAX_ANSWER_TOKENS", "800")
    monkeypatch.setattr("pipeline.token_budget.TokenBudget.estimate_completion_input", lambda self, kw: 7000)
    hits = []
    messages = [{"role": "user", "content": "Full context and question"}]

    def handler(request):
        body = json.loads(request.content)
        hits.append(body["model"])
        if body["model"].startswith("gemini"):
            return httpx.Response(503, json={"error": {"message": "busy"}})
        assert body[field] == 1000
        assert body["messages"] == messages
        return httpx.Response(200, json=_completion_json("ok"))

    for name in ("groq", "gemini"):
        _install_transport(name, handler)
    with model_call_budget(3):
        result = InferenceRouter.call_with_rotation(
            lambda client: client.chat.completions.create(messages=messages, **{field: 3000}),
            preferred=preferred, max_retries=1,
        )
        assert result.choices[0].message.content == "ok"
    assert hits == ["gemini-3.6-flash", "gemini-3.5-flash-lite", "openai/gpt-oss-120b"]


@pytest.mark.parametrize("input_tokens", [7200, 7201, 8100])
def test_groq_backup_respects_cap_when_gemini_window_full(monkeypatch, input_tokens):
    import json
    from pipeline.model_call_budget import model_call_budget

    monkeypatch.setenv("AURA_GROQ_REQUEST_TPM", "8000")
    monkeypatch.setenv("AURA_GROQ_MAX_ANSWER_TOKENS", "800")
    monkeypatch.setattr("pipeline.token_budget.TokenBudget.estimate_completion_input", lambda self, kw: input_tokens)
    monkeypatch.setattr(InferenceRouter, "_window_full", staticmethod(lambda c: c.provider.name == "gemini"))
    hits = []

    def groq(request):
        hits.append(json.loads(request.content)["max_tokens"])
        return httpx.Response(200, json=_completion_json("ok"))

    _install_transport("groq", groq)
    _install_transport("gemini", lambda req: pytest.fail("Gemini unavailable"))

    def ask():
        return InferenceRouter.call_with_rotation(
            lambda client: client.chat.completions.create(messages=[], max_tokens=2000),
            preferred="groq", max_retries=1,
        )

    with model_call_budget(3):
        if input_tokens == 7200:
            assert ask().choices[0].message.content == "ok"
            assert hits == [800]
        else:
            with pytest.raises(RAGPipelineError):
                ask()
            assert not hits


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("lite_ok", [False, True])
@pytest.mark.parametrize("preferred", ["gemini", "groq"])
def test_answer_503_lite_then_compact_groq(monkeypatch, stream, lite_ok, preferred):
    import json
    from pipeline.model_call_budget import model_call_budget, consume_call, budget_snapshot
    from pipeline.query_diagnostics import QueryDiagnostics, collect_diagnostics
    from pipeline.token_budget import TokenBudget

    monkeypatch.setenv("AURA_GROQ_REQUEST_TPM", "8000")
    question = "How many courses are required for graduation?"
    context = "\n".join(
        f'<doc id="{i}" q="{i}">\n' + "Background material about the university.\n" * 500
        + f"Graduation requires {i} courses.\n</doc>" for i in (1, 2))
    messages = [{"role": "system", "content": "Preserve citations"},
                {"role": "user", "content": f"{context}\nQUESTION: {question}"}]
    seen = []
    diag = QueryDiagnostics()

    def handler(request):
        body = json.loads(request.content)
        seen.append(body["model"])
        assert "aura_evidence" not in body
        if body["model"].startswith("gemini"):
            assert body["messages"] == messages
            if len(seen) == 1:
                return httpx.Response(503, json={"error": {"message": "busy"}})
            if not lite_ok:
                raise httpx.ReadTimeout("timeout", request=request)
        else:
            assert body["messages"][0] == messages[0]
            rendered = body["messages"][-1]["content"]
            assert rendered.endswith(question)
            assert all(f'graduation requires {i} courses' in rendered.lower()
                       and f'<doc id="{i}" q="{i}">' in rendered for i in (1, 2))
            assert TokenBudget().estimate_completion_input(body) + body["max_tokens"] <= 8000
        if stream:
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text='data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json=_completion_json("ok"))

    for name in ("groq", "gemini"):
        _install_transport(name, handler)
    with model_call_budget(3), collect_diagnostics(diag):
        consume_call()  # Planning consumed the first call.
        result = InferenceRouter.call_with_rotation(
            lambda client: client.chat.completions.create(
                messages=messages, max_tokens=1800, stream=stream, aura_evidence=(question, context)),
            preferred=preferred,
        )
        if stream:
            assert [chunk.choices[0].delta.content for chunk in result] == ["ok"]
        else:
            assert result.choices[0].message.content == "ok"
        assert budget_snapshot()["provider_attempts"] == len(seen) + 1
    assert seen == ["gemini-3.6-flash", "gemini-3.5-flash-lite"] + ([] if lite_ok else ["openai/gpt-oss-120b"])
    assert diag.answer_provider() == ("gemini" if lite_ok else "groq")


def test_failed_gemini_and_uncompressible_groq_do_not_prompt_key_change(monkeypatch):
    from api.routes.chat_routes import _resolve_limit_info, _limit_sse_fields
    from pipeline.model_call_budget import model_call_budget
    from pipeline.query_diagnostics import QueryDiagnostics, collect_diagnostics

    diag = QueryDiagnostics()
    keys = UserLLMKeys(groq="user-groq-key-0123456789", gemini="user-gemini-key-0123456789")
    monkeypatch.setenv("AURA_GROQ_REQUEST_TPM", "8000")

    def handler(request):
        if b"flash-lite" in request.content:
            raise httpx.ReadTimeout("timeout", request=request)
        return httpx.Response(503, json={"error": {"message": "busy"}})

    _install_transport("gemini", handler)
    _install_transport("groq", lambda request: pytest.fail("must never truncate the question"))
    token = bind_user_keys(keys)
    try:
        with model_call_budget(3), collect_diagnostics(diag), pytest.raises(RAGPipelineError):
            InferenceRouter.call_with_rotation(
                lambda client: client.chat.completions.create(
                    messages=[{"role": "user", "content": "question " * 6000}],
                    max_tokens=1800, aura_evidence=("question", "")),
                preferred="gemini",
            )
        info = _resolve_limit_info(None, keys, diag)
        assert "503" in info.reason and "connect" in info.reason
        assert "key" not in info.reason and "action" not in _limit_sse_fields(info, None)
    finally:
        reset_user_keys(token)


def test_batch_compression_preserves_questions_ids_and_rules():
    import json
    from pipeline.fallback_evidence import fit_evidence
    from pipeline.token_budget import TokenBudget

    payload = {
        "original_query": "What are the deadlines?",
        "grounding_rules": ["Cite each requirement."],
        "requirements": [{"requirement_id": i} for i in ("A", "B")],
        "evidence": [{"requirement_id": i, "evidence_id": i + ":1",
                      "content": "Long university description.\n" * 800 + f"Deadlines for {i} are in May."}
                     for i in ("A", "B")],
    }
    params = {"messages": [{"role": "user", "content": json.dumps(payload)}]}
    messages, tokens = fit_evidence(params, (payload["original_query"], None), 6000,
                                    TokenBudget().estimate_completion_input)
    result = json.loads(messages[-1]["content"])
    assert tokens <= 6000
    for doc in result["evidence"]:
        assert f'Deadlines for {doc["requirement_id"]} are in May.' in doc["content"]
        doc["content"] = next(item["content"] for item in payload["evidence"]
                              if item["evidence_id"] == doc["evidence_id"])
    assert result == payload


@pytest.mark.parametrize("model", ["", "gemini-3.6-flash", "custom-flash-lite"])
def test_lite_override_and_missing_model(monkeypatch, model):
    import json
    from pipeline.model_call_budget import model_call_budget

    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", model)
    calls = []

    def handle(request):
        name = json.loads(request.content)["model"]
        calls.append(name)
        if name.startswith("openai"):
            return httpx.Response(200, json=_completion_json("ok"))
        return httpx.Response(404 if name == "custom-flash-lite" else 503, json={"error": {"message": "busy"}})

    for provider in ("gemini", "groq"):
        _install_transport(provider, handle)
    with model_call_budget(3):
        InferenceRouter.call_with_rotation(
            lambda client: client.chat.completions.create(messages=[], max_tokens=100), preferred="gemini")
    expected = ["gemini-3.6-flash"]
    if model == "custom-flash-lite":
        expected.append(model)
    assert calls == expected + ["openai/gpt-oss-120b"]


def test_gemini_stream_records_usage_without_model_profiles_env(monkeypatch):
    import json
    from pipeline.model_call_budget import model_call_budget

    monkeypatch.delenv("AURA_MODEL_PROFILES", raising=False)
    recorded = []
    monkeypatch.setattr("pipeline.user_llm_keys.record_key_usage", lambda *a: recorded.append(a))
    seen_bodies = []

    def gemini(request):
        body = json.loads(request.content)
        seen_bodies.append(body)
        chunks = [
            {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": body["model"],
             "choices": [{"index": 0, "delta": {"content": "Hello"}}]},
            {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": body["model"],
             "choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 35, "total_tokens": 155}},
            {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": body["model"],
             "choices": [], "usage": {}},
        ]
        sse = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    _install_transport("gemini", gemini)
    _install_transport("groq", lambda req: pytest.fail("healthy Gemini should answer"))
    token = bind_user_keys(UserLLMKeys(
        groq_keys=(("gk1", "user-groq-key-0123456789"),),
        gemini_keys=(("gem1", "user-gemini-key-0123456789"),),
    ))
    try:
        with model_call_budget(3):
            stream = InferenceRouter.call_with_rotation(
                lambda client: client.chat.completions.create(messages=[], max_tokens=200, stream=True),
                preferred="gemini",
            )
            assert [c.choices[0].delta.content for c in stream if c.choices] == ["Hello"]
    finally:
        reset_user_keys(token)

    assert len(seen_bodies) == 1
    assert seen_bodies[0]["stream_options"] == {"include_usage": True}
    assert recorded == [("gem1", 120, 35)]


def test_empty_gemini_stream_failover_does_not_record_usage_on_gemini_key(monkeypatch):
    import json
    from pipeline.model_call_budget import model_call_budget

    monkeypatch.delenv("AURA_MODEL_PROFILES", raising=False)
    recorded = []
    monkeypatch.setattr("pipeline.user_llm_keys.record_key_usage", lambda *a: recorded.append(a))

    def gemini(request):
        return httpx.Response(200, text="data: [DONE]\n\n", headers={"content-type": "text/event-stream"})

    def groq(request):
        body = json.loads(request.content)
        assert body["stream_options"] == {"include_usage": True}
        chunks = [
            {"id": "2", "object": "chat.completion.chunk", "created": 0, "model": body["model"],
             "choices": [{"index": 0, "delta": {"content": "ok"}}]},
            {"id": "2", "object": "chat.completion.chunk", "created": 0, "model": body["model"],
             "choices": [], "usage": {"prompt_tokens": 80, "completion_tokens": 20, "total_tokens": 100}},
        ]
        sse = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    _install_transport("gemini", gemini)
    _install_transport("groq", groq)
    token = bind_user_keys(UserLLMKeys(
        groq_keys=(("gk1", "user-groq-key-0123456789"),),
        gemini_keys=(("gem1", "user-gemini-key-0123456789"),),
    ))
    try:
        with model_call_budget(3):
            stream = InferenceRouter.call_with_rotation(
                lambda client: client.chat.completions.create(messages=[], max_tokens=200, stream=True),
                preferred="gemini",
            )
            assert [c.choices[0].delta.content for c in stream if c.choices] == ["ok"]
    finally:
        reset_user_keys(token)

    assert recorded == [("gk1", 80, 20)]


def test_stream_options_omitted_when_profile_disables_stream_usage(monkeypatch):
    import json
    from pipeline.model_call_budget import model_call_budget

    monkeypatch.setenv("AURA_MODEL_PROFILES", json.dumps({
        "version": "test",
        "models": [{
            "provider": "gemini",
            "model": "gemini-3.6-flash",
            "revision": "r1",
            "context_window": 32768,
            "max_output_tokens": 16384,
            "tasks": ["generation"],
            "data_classes": ["restricted"],
            "key_sources": ["platform"],
            "evaluated_languages": ["en"],
            "evaluated_complexity": 5,
            "supports_streaming": True,
            "supports_stream_usage": False,
        }],
    }))
    seen_bodies = []

    def gemini(request):
        seen_bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            text='data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n',
            headers={"content-type": "text/event-stream"},
        )

    _install_transport("gemini", gemini)
    _install_transport("groq", lambda req: pytest.fail("only Gemini profile is configured"))
    with model_call_budget(3):
        stream = InferenceRouter.call_with_rotation(
            lambda client: client.chat.completions.create(messages=[], max_tokens=200, stream=True),
            preferred="gemini",
        )
        assert [c.choices[0].delta.content for c in stream if c.choices] == ["ok"]

    assert len(seen_bodies) == 1
    assert "stream_options" not in seen_bodies[0]
