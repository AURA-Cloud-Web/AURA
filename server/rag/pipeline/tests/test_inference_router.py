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


def test_rejected_platform_key_is_parked_so_the_next_call_skips_it():
    calls = []

    def fn(client):
        calls.append(client.provider)
        if client.provider == "gemini":
            raise _status_err(401, "API key not valid")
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


def test_rejected_user_key_is_recorded_for_the_chat_route_to_report():
    keys = UserLLMKeys(gemini="user-gemini-key-0123456789")
    token = bind_user_keys(keys)
    try:
        def fn(client):
            raise _status_err(403, "permission denied")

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
        return "response"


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
    assert seen["body"]["model"] == "gemini-3.6-flash"            # call site's own model id replaced
    assert seen["body"]["reasoning_effort"] == "minimal"          # lowest level 3.6 Flash accepts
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
            consume_call()  # 429 refunded one call, so one call remains in the 3-call budget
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


# ── Fix 4: 429 refund, per-key RPM skip, plan caching, 15s planning cap, busy message ─

def test_429_refunds_one_call_so_question_still_plans_and_answers(monkeypatch):
    from pipeline.model_call_budget import (
        ModelBudgetExceeded, consume_call, model_call_budget, refund_call, remaining_calls,
    )
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq,gemini")
    hits = []

    def groq(request):
        hits.append("groq")
        return httpx.Response(429, json={"error": {"message": "rate limit exceeded"}})

    def gemini(request):
        hits.append("gemini")
        return httpx.Response(200, json=_completion_json("ok"))

    _install_transport("groq", groq)
    _install_transport("gemini", gemini)

    with model_call_budget(3):
        call = lambda c: c.chat.completions.create(messages=[])
        # Plan call: groq 429 (refunded once) -> gemini 200 (1 net call used)
        assert InferenceRouter.call_with_rotation(call, utility=True).choices[0].message.content == "ok"
        assert remaining_calls() == 2
        # Answer call: gemini 200 (groq is parked; 2 net calls used)
        assert InferenceRouter.call_with_rotation(call).choices[0].message.content == "ok"
        assert remaining_calls() == 1
        # A second 429 in the same request is NOT refunded again
        assert refund_call() is False
        consume_call()
        with pytest.raises(ModelBudgetExceeded):
            consume_call()
    assert hits == ["groq", "gemini", "gemini"]


def test_per_minute_rpm_limit_parks_groq_and_routes_directly_to_gemini(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq,gemini")
    monkeypatch.setenv("LLM_GROQ_RPM_LIMIT", "2")
    seen = []

    def fn(client):
        seen.append(client.provider)
        return "ok"

    assert InferenceRouter.call_with_rotation(fn, utility=True) == "ok"
    assert InferenceRouter.call_with_rotation(fn, utility=True) == "ok"
    # Third call within 60s must skip Groq completely and go straight to Gemini
    assert InferenceRouter.call_with_rotation(fn, utility=True) == "ok"
    assert seen == ["groq", "groq", "gemini"]


def test_plan_cache_reuses_standalone_public_plan_and_never_caches_history_or_personal(monkeypatch):
    import json
    from pipeline.retrieval import folder_planner
    from pipeline.retrieval.query_planner import QueryPlanner

    monkeypatch.setattr(folder_planner, "pulse_enabled", lambda: False)
    monkeypatch.setenv("AURA_CORPUS_VERSION", "v42")
    store = {}

    class _FakeRedis:
        def get(self, key):
            return store.get(key)

        def set(self, key, value, ex=None):
            store[key] = value
            return True

    monkeypatch.setattr("pipeline.redis_client._get_redis", lambda: _FakeRedis())
    calls = []

    def fake_call(fn, **kwargs):
        calls.append(kwargs)
        plan_obj = getattr(fake_call, "next_plan")
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
            create=lambda **kw: SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(plan_obj)))]
            )
        )))
        return fn(client)

    monkeypatch.setattr(InferenceRouter, "call_with_rotation", fake_call)
    planner = QueryPlanner()

    public_plan = {
        "intent": "public_rag", "safety": "safe",
        "sub_queries": [{"query": "BTech ICT fee structure at DAU", "folders": ["admissions"], "entities": {}}],
    }
    fake_call.next_plan = public_plan
    p1 = planner.plan_turn("What is the BTech ICT fee?")
    p2 = planner.plan_turn("  what is the btech ict fee?! ")
    assert p1 == p2 == public_plan
    assert len(calls) == 1
    assert len(store) == 1
    cache_key = next(iter(store))
    assert "v42" in cache_key

    # With chat history: never cached
    store.clear()
    calls.clear()
    history = [{"role": "user", "content": "Tell me about BTech ICT"}]
    planner.plan_turn("What is the BTech ICT fee?", history=history)
    assert len(store) == 0

    # Personal intent: never cached
    fake_call.next_plan = {"intent": "personal", "safety": "safe", "sub_queries": []}
    planner.plan_turn("Show my timetable today")
    assert len(store) == 0


def test_planning_budget_capped_at_15s_and_rate_limit_uses_busy_message(monkeypatch):
    from pipeline.model_call_budget import (
        ModelBudgetExceeded,
        PlanningTimeoutExceeded,
        consume_call,
        mark_rate_limited,
        model_call_budget,
        planning_time_cap,
        remaining_seconds,
    )

    clock = [100.0]
    monkeypatch.setattr("pipeline.model_call_budget.time.monotonic", lambda: clock[0])

    with model_call_budget(3):
        with planning_time_cap(15.0):
            # Inside planning cap, remaining seconds is capped at 15s (not 55s)
            assert remaining_seconds() == pytest.approx(15.0)
            clock[0] = 116.0
            with pytest.raises(PlanningTimeoutExceeded):
                remaining_seconds()
        # Outer 55s request budget is still alive with 39s left for the answer
        assert remaining_seconds() == pytest.approx(39.0)

        # Rate-limit exhaustion uses the busy message instead of "try one question at a time"
        mark_rate_limited()
        consume_call()
        consume_call()
        consume_call()
        with pytest.raises(ModelBudgetExceeded, match="AURA is busy, please try again in a minute"):
            consume_call()
