from __future__ import annotations
# Inference router for hosted LLM APIs (Gemini + Groq).
#
# Replaces the self-hosted vLLM pool. Both providers expose an OpenAI-compatible
# chat.completions endpoint, so every call site keeps using the same
# `InferenceRouter.call_with_rotation(fn)` + `client.chat.completions.create(...)`
# shape it always had; only what sits behind the client changed.
#
# Utility calls prefer Groq. The answer generator supplies a task preference.
# LLM_PROVIDER_ORDER orders calls without an explicit preference. Budgeted chats with user keys use only those
# keys. The legacy platform-fallback option applies outside budgeted chats.
#
# The `model=` a call site passes is ignored on purpose: each provider has its own
# model id, and the provider is only known once failover has picked one. The
# provider's configured model (GEMINI_MODEL / GROQ_MODEL) is substituted per call.
#
# Gemini 3.x is a reasoning model and differs from a plain chat model in ways every
# call site would otherwise have to know about, so the Gemini client absorbs them
# in one place (see _Completions.create):
#   * thinking cannot be switched off, only lowered; "minimal" is not accepted by
#     every 3.x model, so the level is chosen per model;
#   * max_tokens also counts thinking tokens, so a thinking allowance is added to
#     whatever output budget the call site asks for, and an empty reply that hit
#     the limit is retried once with more room;
#   * temperature / top_p / top_k are not recommended and are not sent;
#   * a tool call carries a thought_signature that must be echoed back unchanged.
# (Google Gemini API docs: Thinking, "What's new in Gemini 3.5 Flash", OpenAI
# compatibility.)

import hashlib
import json
import logging
import os
import random
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field, replace
from email.utils import parsedate_to_datetime

import httpx
from openai import OpenAI, APIStatusError, APIConnectionError

from pipeline.exceptions import RAGPipelineError
from pipeline.llm_context import current_user_keys
from pipeline.performance.contracts import InferenceTask, TaskType, TokenUsage
from pipeline.performance.model_profiles import configured_registry
from pipeline.performance.profiling import current_task, track

logger = logging.getLogger(__name__)


class ProvidersRateLimited(RAGPipelineError):
    """Every provider failed and at least one of them rejected the call with
    HTTP 429, so the reply should say AURA is busy rather than broken."""


# A reported wait of up to this long is waited out. After a longer one another provider answers.
_SHORT_WAIT_S = 3.0


def _short_wait(seconds: float | None) -> float | None:
    """The time to wait for a limit that ends soon, if this question has it to spare."""
    from pipeline.model_call_budget import remaining_seconds

    if seconds is None or seconds > _SHORT_WAIT_S:
        return None
    left = remaining_seconds()
    return None if left is not None and seconds > left - 10.0 else seconds + 0.1


class _CandidateUnavailable(RAGPipelineError):
    pass


class _KeyUnavailable(_CandidateUnavailable):
    """This one key cannot be used now; another key for the provider may work."""


class _LocalRateLimit(_KeyUnavailable):
    pass


class _GroqTokenLimit(_LocalRateLimit):
    def __init__(self, limit, requested, *, can_fit=False):
        self.can_fit = can_fit
        self.limit = limit
        self.requested = requested
        super().__init__("Groq token budget exceeded.")


@dataclass
class _TokenWindow:
    entries: deque = field(default_factory=deque)
    total: int = 0

    def admits(self, now: float, tokens: int, limit: int) -> bool:
        while self.entries and now - self.entries[0][0] >= 60:
            _, expired = self.entries.popleft()
            self.total -= expired
        return self.total + tokens <= limit

    def charge(self, now: float, tokens: int):
        self.entries.append((now, tokens))
        self.total += tokens


def _env_float(name: str, default: float) -> float:
    try:
        return float((os.getenv(name) or "").strip() or default)
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int((os.getenv(name) or "").strip() or default)
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    val = (os.getenv(name) or "").strip().lower()
    if not val:
        return default
    return val in ("1", "true", "yes", "on")


# Call sites pass the wanted reasoning level inside `extra_body` under this key;
# the provider client translates it to whatever that provider's API understands
# (see _reasoning_params) and never sends the key itself.
_REASONING_KEY = "aura_reasoning"
_LEVELS = ("minimal", "low", "medium", "high")

# Gemini models documented to accept thinking level "minimal". Google lists 3.7 and
# 3.8 Flash (and the 3.1 / 3 Pro models) as rejecting it with a 400, and later
# releases have followed that pattern, so an unlisted model gets "low" instead,
# which every Gemini 3.x model accepts.
_GEMINI_MINIMAL_PREFIXES = (
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-3-flash",
)

# Thinking tokens count against max_tokens. This is added on top of the output
# budget the call site asked for so reasoning cannot starve the visible answer; it
# is only a ceiling, so unused headroom costs nothing. Per level, since a deeper
# level can legitimately think much longer.
_GEMINI_THINKING_HEADROOM = {"minimal": 512, "low": 1536, "medium": 4096, "high": 8192}
_GEMINI_MAX_OUTPUT = 65536  # model output limit (Google model page)

# Placeholder Google accepts for a tool call that has no real signature, e.g. a
# conversation that started on another provider. It skips the check and costs some
# reasoning continuity, which beats a 400 on the whole request.
_GEMINI_SKIP_SIGNATURE = "skip_thought_signature_validator"


@dataclass(frozen=True)
class _Provider:
    name: str
    base_url: str
    key_env: str
    model_env: str
    default_model: str


# Google retires Gemini model ids on a schedule (2.5 Flash is slated for
# 2026-10-16), so the default tracks the id Google's current OpenAI-compat docs
# use. Always overridable with GEMINI_MODEL without a code change.
GEMINI = _Provider(
    name="gemini",
    base_url="https://generativelanguage.googleapis.com/v1beta/openai",
    key_env="GEMINI_API_KEY",
    model_env="GEMINI_MODEL",
    default_model="gemini-3.6-flash",
)
GROQ = _Provider(
    name="groq",
    base_url="https://api.groq.com/openai/v1",
    key_env="GROQ_API_KEY",
    model_env="GROQ_MODEL",
    default_model="openai/gpt-oss-120b",
)
_PROVIDERS = {GEMINI.name: GEMINI, GROQ.name: GROQ}


def _model_for(provider: _Provider) -> str:
    return (os.getenv(provider.model_env) or "").strip() or provider.default_model


def _provider_order() -> list[_Provider]:
    raw = (os.getenv("LLM_PROVIDER_ORDER") or "gemini,groq").lower()
    order = [_PROVIDERS[n.strip()] for n in raw.split(",") if n.strip() in _PROVIDERS]
    for p in (GEMINI, GROQ):  # an incomplete override must not drop a provider
        if p not in order:
            order.append(p)
    return order


@dataclass(frozen=True)
class _Candidate:
    provider: _Provider
    api_key: str
    source: str  # "user" | "platform"
    key_id: str | None = None
    alternate_model: str = ""

    @property
    def label(self) -> str:
        return f"{self.provider.name}/{self.source}"

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(self.api_key.encode()).hexdigest()[:16]

    @property
    def model(self) -> str:
        return self.alternate_model or _model_for(self.provider)


def _gemini_supports_minimal(model: str) -> bool:
    return model.lower().startswith(_GEMINI_MINIMAL_PREFIXES)


def _reasoning_params(provider: _Provider, model: str, level: str | None) -> dict:
    """Translate a reasoning level into the provider's own parameter.

    Gemini 3.x cannot disable thinking; the lowest level is the closest to "off".
    Without a level, the provider's default applies.
    """
    if level not in _LEVELS:
        return {}
    if provider.name == "gemini":
        if level == "minimal" and not _gemini_supports_minimal(model):
            level = "low"
        return {"reasoning_effort": level}
    if provider.name == "groq" and "gpt-oss" in model.lower():
        return {"reasoning_effort": "low" if level == "minimal" else level}
    return {}


def _thinking_headroom(level: str | None) -> int:
    override = (os.getenv("LLM_GEMINI_THINKING_HEADROOM") or "").strip()
    if override.isdigit():
        return int(override)
    # No explicit level: Gemini 3.x defaults to "medium".
    return _GEMINI_THINKING_HEADROOM.get(level or "medium", _GEMINI_THINKING_HEADROOM["medium"])


def _prepare_tool_calls(provider: _Provider, messages):
    """Make replayed assistant tool calls acceptable to the target provider.

    Gemini 3.x returns `extra_content.google.thought_signature` on a tool call and
    rejects the next request (400) if it is missing from the replayed assistant
    message. Only the first call of a parallel batch carries one, and the first is
    where Gemini checks. Groq does not know `extra_content` and may reject it.
    Messages are copied, never mutated.
    """
    if not isinstance(messages, list):
        return messages
    out = []
    for msg in messages:
        calls = msg.get("tool_calls") if isinstance(msg, dict) else None
        if not calls:
            out.append(msg)
            continue
        fixed = []
        for i, call in enumerate(calls):
            call = dict(call)
            if provider.name == "gemini":
                google = dict((call.get("extra_content") or {}).get("google") or {})
                if i == 0 and not google.get("thought_signature"):
                    google["thought_signature"] = _GEMINI_SKIP_SIGNATURE
                    call["extra_content"] = {**(call.get("extra_content") or {}), "google": google}
            else:
                call.pop("extra_content", None)
            fixed.append(call)
        out.append({**msg, "tool_calls": fixed})
    return out


def _hit_limit_without_output(response) -> bool:
    """True for a reply that stopped at the token limit before saying anything, i.e.
    reasoning used up the whole allowance."""
    try:
        choice = response.choices[0]
        message = choice.message
        return (
            choice.finish_reason == "length"
            and not (message.content or "").strip()
            and not getattr(message, "tool_calls", None)
        )
    except (AttributeError, IndexError, TypeError):
        return False


class _Completions:
    def __init__(self, raw: OpenAI, cand: _Candidate):
        self._raw = raw
        self._cand = cand
        self.reserve_fallback_time = False
        self.groq_fallback = False

    def model_for(self, extra_body=None):
        if (extra_body or {}).get("aura_tier") == "utility":
            provider = self._cand.provider.name
            default = "openai/gpt-oss-20b" if provider == "groq" else "gemini-3.5-flash-lite"
            return os.getenv(f"{provider.upper()}_UTILITY_MODEL") or default
        return self._cand.model

    def create(self, **kwargs):
        evidence = kwargs.pop("aura_evidence", None)
        is_utility = ((kwargs.get("extra_body") or {}).get("aura_tier") == "utility")
        cand = self._cand
        provider = cand.provider
        requested_model = kwargs.get("model")
        model = self.model_for(kwargs.get("extra_body"))
        tier = "utility" if (kwargs.get("extra_body") or {}).get("aura_tier") == "utility" else "answer"
        extra = dict(kwargs.pop("extra_body", None) or {})
        extra.pop("aura_tier", None)
        single_attempt = extra.pop("aura_single_attempt", False)
        kwargs["model"] = model
        level = extra.pop(_REASONING_KEY, None)
        extra.update(_reasoning_params(provider, model, level))
        if extra:
            kwargs["extra_body"] = extra
        if "messages" in kwargs:
            kwargs["messages"] = _prepare_tool_calls(provider, kwargs["messages"])

        from pipeline.model_call_budget import (
            CostBudgetExceeded, charge_direct_call, in_chat_request, limited_public_request,
            remaining_seconds,
        )
        from pipeline.performance.admission import provider_slot
        from pipeline.performance.provider_stream import MeteredStream
        from pipeline.query_diagnostics import record_attempt, record_degraded, record_dispatch
        from pipeline.token_budget import TokenBudget

        charge_direct_call()
        registry = configured_registry()
        task = current_task() or InferenceTask(TaskType.UTILITY if is_utility else TaskType.GENERATION)
        profile = registry.profile(provider.name, model) if registry is not None else None
        if registry is not None and (profile is None or not profile.accepts_task(task, cand.source)):
            raise _CandidateUnavailable("No approved model profile for this inference task.")
        if kwargs.get("stream") and profile is not None and profile.supports_stream_usage:
            kwargs.setdefault("stream_options", {"include_usage": True})
        budgeted = in_chat_request()
        input_tokens = TokenBudget().estimate_completion_input(kwargs) if budgeted or profile else 0
        pricing = profile.pricing if profile is not None else None
        if (budgeted or profile) and not (kwargs.get("max_completion_tokens") or kwargs.get("max_tokens")):
            kwargs["max_tokens"] = max(1, _env_int("AURA_DEFAULT_COMPLETION_TOKENS", 4096))

        def wire_create():
            nonlocal input_tokens
            output_tokens = (kwargs.get("max_completion_tokens") or kwargs.get("max_tokens") or 0)
            if budgeted and provider.name == "groq":
                # Include tools, retrieved context, history and the requested output.
                cap = _env_int("AURA_GROQ_REQUEST_TPM", 8000)
                total = input_tokens + output_tokens * (kwargs.get("n") or 1)
                if cap > 0 and total > cap:
                    # Keep the complete prompt. Only shrink the output reservation
                    # on fallback, and leave enough room for a useful answer.
                    room = (cap - input_tokens) // (kwargs.get("n") or 1)
                    reserve = min(output_tokens, max(1, _env_int("AURA_GROQ_MAX_ANSWER_TOKENS", 800)))
                    if self.groq_fallback and evidence and room < reserve:
                        from pipeline.fallback_evidence import fit_evidence
                        fitted = fit_evidence(
                            kwargs, evidence, cap - reserve * (kwargs.get("n") or 1),
                            TokenBudget().estimate_completion_input,
                        )
                        if fitted:
                            kwargs["messages"], input_tokens = fitted
                            room = (cap - input_tokens) // (kwargs.get("n") or 1)
                            record_degraded("provider.groq.compacted_evidence")
                    can_fit = room >= reserve
                    if not self.groq_fallback or not can_fit:
                        raise _GroqTokenLimit(cap, total, can_fit=can_fit or bool(evidence))
                    field = "max_completion_tokens" if kwargs.get("max_completion_tokens") else "max_tokens"
                    kwargs[field] = output_tokens = min(room, output_tokens)
                    record_degraded("provider.groq.reduced_output_budget")
            remaining = remaining_seconds()
            if profile is not None and not profile.accepts_wire(kwargs, input_tokens, output_tokens, remaining):
                raise _CandidateUnavailable("The approved model cannot meet the inference requirements.")
            choices = kwargs.get("n") or 1
            reserved_output = output_tokens * choices
            cost = pricing.upper_cost(input_tokens, reserved_output) if pricing is not None else None
            currency = pricing.currency if pricing is not None else None
            with track("provider_admission"):
                slot = provider_slot(provider.name)
                if slot is None:
                    record_degraded(f"provider.{provider.name}.saturated")
                    raise _CandidateUnavailable("Provider concurrency limit reached.")
                try:
                    reservation = InferenceRouter._reserve_dispatch(
                        cand, input_tokens, reserved_output, cost=cost, currency=currency,
                    )
                except CostBudgetExceeded as exc:
                    slot.release()
                    raise _CandidateUnavailable(str(exc)) from exc
                except BaseException:
                    slot.release()
                    raise

            if reservation is not None:
                configured = InferenceRouter._read_timeout(utility=is_utility)
                caller_timeout = kwargs.get("timeout")
                if isinstance(caller_timeout, (float, int)):
                    configured = min(configured, caller_timeout)
                if self.reserve_fallback_time:
                    configured = min(configured, reservation.seconds * 0.6)
                    # Only bound idle reads on shared Gemini answer streams with
                    # a usable Groq backup. A stream can run longer while active.
                    if cand.source == "platform" and not is_utility and kwargs.get("stream"):
                        idle = _env_float("AURA_GEMINI_FALLBACK_TIMEOUT_S", 6.0)
                        if idle > 0:
                            configured = min(configured, idle)
                kwargs["timeout"] = min(configured, reservation.seconds)

            def settle(usage, *, rejected=False):
                actual_cost = pricing.cost(usage) if pricing is not None else None
                if reservation is not None:
                    charged = actual_cost
                    if charged is None and pricing is not None:
                        charged = pricing.upper_cost(
                            input_tokens if usage.input_tokens is None else usage.input_tokens,
                            reserved_output if usage.output_tokens is None else usage.output_tokens,
                        )
                    reservation.settle(usage, rejected=rejected, actual_cost=charged)
                if pricing is not None and not rejected:
                    logger.debug(
                        "inference_price provider=%s model=%s version=%s currency=%s usage_cost=%s reservation_cost=%s",
                        provider.name, model, pricing.version, pricing.currency, actual_cost, cost,
                    )

            release = True
            try:
                record_dispatch()
                with track("provider_create"):
                    result = self._raw.chat.completions.create(**kwargs)
                if kwargs.get("stream"):
                    InferenceRouter._record_model_identity(
                        provider=provider.name,
                        requested_model=requested_model,
                        selected_model=model,
                        dispatched_model=kwargs["model"],
                        reported_model=None,
                    )
                    stream = MeteredStream(result, slot.release, settle)
                    release = False
                    record_attempt(provider.name, model, tier, "stream_opened")
                    return stream
                choices = getattr(result, "choices", None)
                if not isinstance(choices, (list, tuple)) or not choices:
                    if self.reserve_fallback_time:
                        raise _CandidateUnavailable("Gemini returned no choices.")
                    raise RAGPipelineError("Malformed non-streaming LLM response: missing or empty choices sequence.")
                for choice in choices:
                    message = getattr(choice, "message", None)
                    if message is None or not (hasattr(message, "content") or hasattr(message, "tool_calls")):
                        if self.reserve_fallback_time and getattr(choice, "finish_reason", None) != "content_filter":
                            raise _CandidateUnavailable("Gemini returned no choice message.")
                        raise RAGPipelineError("Malformed non-streaming LLM response: missing choice message.")
                InferenceRouter._record_model_identity(
                    provider=provider.name,
                    requested_model=requested_model,
                    selected_model=model,
                    dispatched_model=kwargs["model"],
                    reported_model=getattr(result, "model", None),
                )
                settle(TokenUsage.from_response(result))
                finish = getattr(choices[0], "finish_reason", None)
                record_attempt(provider.name, model, tier, "truncated" if finish == "length" else "completed")
                return result
            except BaseException as exc:
                status = getattr(exc, "status_code", None)
                settle(TokenUsage.from_response(exc), rejected=status == 429 and getattr(exc, "usage", None) is None)
                outcome = f"http_{status}" if isinstance(status, int) else "connection_or_client_error"
                record_attempt(provider.name, model, tier, outcome)
                record_degraded(f"provider.{provider.name}.{outcome}")
                raise
            finally:
                if release:
                    slot.release()

        if provider.name != "gemini":
            return wire_create()

        # Google recommends leaving sampling at its defaults for Gemini 3.x and
        # getting determinism from the prompt instead.
        if not limited_public_request() and not _env_bool("LLM_GEMINI_SAMPLING_PARAMS", False):
            for name in ("temperature", "top_p", "top_k"):
                kwargs.pop(name, None)

        headroom = _thinking_headroom(level)
        for name in ("max_tokens", "max_completion_tokens"):
            if kwargs.get(name):
                kwargs[name] = min(kwargs[name] + headroom, _GEMINI_MAX_OUTPUT)

        response = wire_create()
        if self.reserve_fallback_time or single_attempt or kwargs.get("stream") or not _hit_limit_without_output(response):
            return response

        # Reasoning consumed the whole allowance. Give it room once rather than
        # hand the caller an empty answer.
        for name in ("max_tokens", "max_completion_tokens"):
            if kwargs.get(name):
                kwargs[name] = min(kwargs[name] * 2, _GEMINI_MAX_OUTPUT)
        logger.warning(
            "[InferenceRouter] %s reply was empty at the token limit (level=%s); retrying with %s tokens. "
            "Raise LLM_GEMINI_THINKING_HEADROOM if this repeats.",
            cand.label, level or "default", kwargs.get("max_tokens") or kwargs.get("max_completion_tokens"),
        )
        from pipeline.query_diagnostics import record_degraded
        record_degraded("provider.gemini.empty_output_retry")
        return wire_create()


class _Chat:
    def __init__(self, raw: OpenAI, cand: _Candidate):
        self.completions = _Completions(raw, cand)


class _ProviderClient:
    """OpenAI-client lookalike pinned to one provider + key.

    Only `.chat.completions.create` is intercepted; everything else is delegated.
    `base_url` is the provider endpoint (never the key) so call sites that log it
    for attribution stay safe.
    """

    def __init__(self, raw: OpenAI, cand: _Candidate):
        self._raw = raw
        self.provider = cand.provider.name
        self.source = cand.source
        self.base_url = cand.provider.base_url
        self.chat = _Chat(raw, cand)

    def __getattr__(self, name: str):
        return getattr(self._raw, name)


class InferenceRouter:
    # Re-entrant: _raw_client() builds a client (which takes the lock again via
    # _http_for) while already holding it.
    _lock = threading.RLock()
    _http: dict[str, httpx.Client] = {}                  # shared keep-alive pool per provider
    _platform_clients: dict[tuple[str, str], OpenAI] = {}

    # Circuit-breaker state exists for PLATFORM keys only. User keys are per-request
    # and per-person; persisting state for them would grow without bound and let one
    # person's bad key park a candidate for everyone else.
    _fail_streak: dict[str, int] = {}
    _cooldown_until: dict[str, float] = {}
    _rate_cooldowns: set[str] = set()
    _half_open: set[str] = set()
    _last_model_identity: dict[str, str | None] | None = None
    # Recent request times per platform key, for LLM_<PROVIDER>_CALLS_PER_MINUTE.
    _recent_calls: dict[str, deque] = {}
    _recent_tokens: dict[str, _TokenWindow] = {}
    # (key fingerprint, model) -> when a key that hit its limit has quota again. Only
    # reorders candidates, so a wrong estimate costs one refused call and one person's
    # limit never affects anyone else. Expired entries are dropped as it grows.
    _resting: dict[tuple[str, str], float] = {}
    _MAX_RESTING = 4096
    _MAX_REST_SECONDS = 86400.0  # daily limits: Google resets once a day

    _RETRYABLE_STATUS = (408, 429, 500, 502, 503, 504)
    _HEALTH_FAIL_STATUS = (500, 502, 503, 504)
    # Key rejected / model retired: not transient, but another provider may work.
    _ROTATE_STATUS = (401, 403, 404, 413)

    # ── Tunables (read lazily: .env is often loaded after import) ────────────
    @staticmethod
    def _connect_timeout() -> float:
        return _env_float("LLM_CONNECT_TIMEOUT", 5.0)

    @staticmethod
    def _read_timeout(utility: bool = False) -> float:
        if utility:
            return _env_float("LLM_UTILITY_READ_TIMEOUT", 12.0)
        return _env_float("LLM_READ_TIMEOUT", 28.0)

    # ── Candidate discovery ──────────────────────────────────────────────────
    @staticmethod
    def _managed_keys(provider: _Provider):
        """Keys admins added in the dashboard (pipeline/platform_llm_keys.py)."""
        if not (os.getenv("LLM_KEY_VAULT_KEY") or "").strip():
            return ()
        try:
            from pipeline.platform_llm_keys import platform_keys
        except ImportError:  # evaluation scripts run without the db package
            return ()
        return platform_keys(provider.name)

    @staticmethod
    def _environment_keys(provider: _Provider) -> list[str]:
        raw = f"{os.getenv(provider.key_env) or ''},{os.getenv(f'{provider.key_env}S') or ''}"
        return list(dict.fromkeys(k.strip() for k in raw.split(",") if k.strip()))

    @classmethod
    def _platform_pool(cls, provider: _Provider) -> list[tuple[str | None, str]]:
        """Deduplicated (key_id, key) pairs: dashboard keys, then <KEY_ENV> and <KEY_ENV>S."""
        pool: dict[str, str | None] = {}
        spent = set()
        for key in cls._managed_keys(provider):
            if key.over_budget:
                spent.add(key.api_key)
            else:
                pool.setdefault(key.api_key, key.key_id)
        for api_key in cls._environment_keys(provider):
            if api_key not in spent:
                pool.setdefault(api_key, None)
        return [(key_id, api_key) for api_key, key_id in pool.items()]

    @classmethod
    def _platform_keys(cls, provider: _Provider) -> list[str]:
        return [api_key for _, api_key in cls._platform_pool(provider)]

    @classmethod
    def platform_api_keys(cls, provider_name: str) -> list[str]:
        """Shared keys for callers outside chat completions, such as speech."""
        return cls._platform_keys(_PROVIDERS[provider_name])

    @classmethod
    def environment_key_count(cls, provider_name: str) -> int:
        """Shared keys that exist only in the server environment."""
        provider = _PROVIDERS[provider_name]
        managed = {key.api_key for key in cls._managed_keys(provider)}
        return len([k for k in cls._environment_keys(provider) if k not in managed])

    @classmethod
    def platform_key_count(cls) -> int:
        """Size of the largest shared pool, counting keys that reached the daily
        budget an admin set: the pool must not look smaller as the day goes on."""
        return max(
            len({key.api_key for key in cls._managed_keys(p)} | set(cls._environment_keys(p)))
            for p in _PROVIDERS.values()
        )

    @classmethod
    def _candidates(cls) -> list[_Candidate]:
        order = _provider_order()
        out: list[_Candidate] = []
        keys = current_user_keys()
        if keys:
            for p in order:
                for kid, k in keys.keys_for(p.name):
                    if k:
                        out.append(_Candidate(p, k, "user", key_id=kid))
        # Someone who brought their own key is spending their own quota with the
        # provider and gets the higher daily limit for it. Falling back to the
        # shared platform key would quietly bill the platform for that traffic,
        # so it is off unless LLM_USER_KEY_PLATFORM_FALLBACK=true.
        from pipeline.model_call_budget import in_chat_request
        if out and (in_chat_request() or not _env_bool("LLM_USER_KEY_PLATFORM_FALLBACK", False)):
            return out
        for p in order:
            for kid, k in cls._platform_pool(p):
                out.append(_Candidate(p, k, "platform", key_id=kid))
        return out

    @classmethod
    def is_configured(cls) -> bool:
        """True when a platform key exists (i.e. users need not bring their own)."""
        return cls.platform_key_count() > 0

    @classmethod
    def is_groq_only(cls) -> bool:
        """True when all active inference candidates are Groq (free-tier 8k TPM)."""
        cands = cls._candidates()
        return bool(cands) and all(c.provider.name == "groq" for c in cands)

    @classmethod
    def model_name(cls, env_var: str | None = None, default: str | None = None) -> str:
        """Primary model id for this request. Kept for call sites that build a
        `model=` argument; the provider client overrides it per attempt anyway."""
        primary = _model_for(_provider_order()[0])
        if env_var:
            return os.getenv(env_var, default or primary)
        cands = cls._candidates()
        return cands[0].model if cands else primary

    # ── Reasoning control ────────────────────────────────────────────────────
    @classmethod
    def minimal_reasoning(cls) -> dict:
        """Lowest reasoning level, for short structured calls (guardrails,
        classifier, planner, rewriter, tool selection). Translated per provider and
        per model in _Completions.create."""
        return {_REASONING_KEY: "minimal", "aura_tier": "utility"}

    @classmethod
    def answer_extra_body(cls) -> dict:
        """Reasoning level for the final answer: AURA_ANSWER_THINKING_LEVEL
        (minimal | low | medium | high), default "low". "default" leaves the
        provider's own default in place."""
        level = (os.getenv("AURA_ANSWER_THINKING_LEVEL") or "low").strip().lower()
        if level in ("default", "provider", "auto"):
            return {}
        return {_REASONING_KEY: level if level in _LEVELS else "low"}

    # ── Clients ──────────────────────────────────────────────────────────────
    @classmethod
    def _http_for(cls, provider: _Provider) -> httpx.Client:
        client = cls._http.get(provider.name)
        if client is not None:
            return client
        with cls._lock:
            client = cls._http.get(provider.name)
            if client is None:
                client = httpx.Client(
                    timeout=httpx.Timeout(cls._read_timeout(), connect=cls._connect_timeout()),
                    limits=httpx.Limits(
                        max_connections=_env_int("LLM_MAX_CONNECTIONS", 256),
                        max_keepalive_connections=_env_int("LLM_MAX_KEEPALIVE", 64),
                    ),
                )
                cls._http[provider.name] = client
            return client

    @classmethod
    def _raw_client(cls, cand: _Candidate) -> OpenAI:
        def build() -> OpenAI:
            return OpenAI(
                base_url=cand.provider.base_url,
                api_key=cand.api_key,
                # We own retry/failover across providers; the SDK's own silent
                # retries would re-hit the same rate-limited key first.
                max_retries=0,
                http_client=cls._http_for(cand.provider),
            )

        if cand.source == "user":
            return build()  # cheap: shares the pooled httpx client
        key = (cand.provider.name, hashlib.sha256(cand.api_key.encode()).hexdigest()[:16])
        client = cls._platform_clients.get(key)
        if client is None:
            with cls._lock:
                client = cls._platform_clients.get(key)
                if client is None:
                    client = build()
                    cls._platform_clients[key] = client
        return client

    @classmethod
    def _client_for(cls, cand: _Candidate) -> _ProviderClient:
        return _ProviderClient(cls._raw_client(cand), cand)

    @classmethod
    def get_client(cls) -> _ProviderClient:
        """Client for the highest-priority candidate. Prefer call_with_rotation on
        request paths so failover applies per call."""
        cands = cls._candidates()
        if not cands:
            raise RAGPipelineError(cls._no_provider_message())
        return cls._client_for(cands[0])

    # ── Platform-key health (circuit breaker) ────────────────────────────────
    @classmethod
    def _breaker_key(cls, cand: _Candidate) -> str:
        pkeys = cls._platform_keys(cand.provider)
        if len(pkeys) <= 1:
            return cand.provider.name
        digest = hashlib.sha256(cand.api_key.encode()).hexdigest()[:12]
        return f"{cand.provider.name}:{digest}"

    @classmethod
    def _is_parked(cls, cand: _Candidate) -> bool:
        if cand.source != "platform":
            return False
        return cls._cooldown_until.get(cls._breaker_key(cand), 0.0) > time.monotonic()

    @classmethod
    def _claim_probe(cls, cand: _Candidate) -> str | None:
        if cand.source != "platform":
            return None
        with cls._lock:
            key = cls._breaker_key(cand)
            if key in cls._half_open:
                raise _KeyUnavailable("Provider recovery probe already in progress.")
            expiry = cls._cooldown_until.get(key)
            if expiry is None:
                return None
            if expiry > time.monotonic():
                if key in cls._rate_cooldowns:
                    raise _LocalRateLimit("Provider is cooling down after a rate limit.")
                raise _KeyUnavailable("Provider is cooling down after a failure.")
            cls._half_open.add(key)
            return key

    @classmethod
    def _park(cls, cand: _Candidate, seconds: float, *, rate_limited=False) -> None:
        if cand.source != "platform":
            return
        with cls._lock:
            until = time.monotonic() + max(0.0, seconds)
            bkey = cls._breaker_key(cand)
            if until >= cls._cooldown_until.get(bkey, 0.0):
                cls._cooldown_until[bkey] = until
                if rate_limited:
                    cls._rate_cooldowns.add(bkey)
                else:
                    cls._rate_cooldowns.discard(bkey)

    @classmethod
    def _mark_success(cls, cand: _Candidate) -> None:
        if cand.source != "platform":
            return
        with cls._lock:
            bkey = cls._breaker_key(cand)
            cls._fail_streak[bkey] = 0
            if cls._cooldown_until.get(bkey, 0.0) <= time.monotonic():
                cls._cooldown_until.pop(bkey, None)
                cls._rate_cooldowns.discard(bkey)

    @classmethod
    def _mark_health_failure(cls, cand: _Candidate, *, in_half_open: bool = False) -> None:
        if cand.source != "platform":
            return
        threshold = _env_int("LLM_BREAKER_THRESHOLD", 2)
        base = _env_float("LLM_BREAKER_COOLDOWN", 5.0)
        cap = _env_float("LLM_BREAKER_COOLDOWN_MAX", 60.0)
        with cls._lock:
            bkey = cls._breaker_key(cand)
            streak = cls._fail_streak.get(bkey, 0) + 1
            cls._fail_streak[bkey] = streak
            if in_half_open or streak >= threshold:
                backoff = min(base * (2 ** min(max(0, streak - threshold), 16)), cap)
                cls._park(cand, backoff)

    # ── Keys waiting for their limit to reset ────────────────────────────────
    @classmethod
    def _rest(cls, cand: _Candidate, model: str, seconds: float) -> None:
        now = time.monotonic()
        with cls._lock:
            if len(cls._resting) >= cls._MAX_RESTING:
                cls._resting = {k: until for k, until in cls._resting.items() if until > now}
            if len(cls._resting) < cls._MAX_RESTING:
                cls._resting[cand.fingerprint, model] = now + min(seconds, cls._MAX_REST_SECONDS)

    @classmethod
    def _is_resting(cls, cand: _Candidate, model: str) -> bool:
        return cls._resting.get((cand.fingerprint, model), 0.0) > time.monotonic()

    @classmethod
    def _has_untried_sibling(cls, cands: list[_Candidate], idx: int, tried: set[int]) -> bool:
        """True when another key for the same provider can still take this call."""
        cand = cands[idx]
        return any(
            i != idx and i not in tried and c.provider == cand.provider and c.source == cand.source
            and not cls._is_parked(c)
            for i, c in enumerate(cands)
        )

    # ── Per-minute call count (platform keys) ────────────────────────────────
    # Providers such as Groq allow a fixed number of requests per minute for a
    # whole organisation. Counting our own calls lets a request move to the
    # fallback provider before the limit is hit, instead of spending a call and
    # a retry on a 429. The count is kept per worker process, so set the limit
    # to the provider's limit divided by the number of workers. Unset or 0
    # turns counting off.
    _WINDOW_SECONDS = 60.0

    @staticmethod
    def _calls_per_minute(provider: _Provider) -> int:
        return max(0, _env_int(f"LLM_{provider.name.upper()}_CALLS_PER_MINUTE", 0))

    @classmethod
    def _recent(cls, cand: _Candidate, now: float) -> deque:
        calls = cls._recent_calls.setdefault(cls._breaker_key(cand), deque())
        while calls and now - calls[0] >= cls._WINDOW_SECONDS:
            calls.popleft()
        return calls

    @classmethod
    def _note_call(cls, cand: _Candidate) -> None:
        if cand.source != "platform" or not cls._calls_per_minute(cand.provider):
            return
        with cls._lock:
            now = time.monotonic()
            cls._recent(cand, now).append(now)

    @classmethod
    def _window_full(cls, cand: _Candidate) -> bool:
        limit = cls._calls_per_minute(cand.provider)
        if cand.source != "platform" or not limit:
            return False
        with cls._lock:
            return len(cls._recent(cand, time.monotonic())) >= limit

    @classmethod
    def _reserve_dispatch(cls, cand, input_tokens, output_tokens, *, cost, currency):
        from pipeline.model_call_budget import in_chat_request, reserve_attempt

        kwargs = {"cost": cost, "currency": currency}
        if cand.source != "platform" or not in_chat_request():
            return reserve_attempt(input_tokens, output_tokens, **kwargs)
        rpm = cls._calls_per_minute(cand.provider)
        tpm = max(0, _env_int(f"LLM_{cand.provider.name.upper()}_TOKENS_PER_MINUTE", 0))
        if not rpm and not tpm:
            return reserve_attempt(input_tokens, output_tokens, **kwargs)
        with cls._lock:
            now = time.monotonic()
            calls = cls._recent(cand, now) if rpm else None
            if calls is not None and len(calls) >= rpm:
                raise _LocalRateLimit("Provider request rate limit reached.")
            tokens = max(1, input_tokens + output_tokens)
            window = cls._recent_tokens.setdefault(cls._breaker_key(cand), _TokenWindow()) if tpm else None
            if window is not None and not window.admits(now, tokens, tpm):
                if cand.provider.name == "groq":
                    raise _GroqTokenLimit(tpm, tokens)
                raise _LocalRateLimit("Provider token rate limit reached.")
            reservation = reserve_attempt(input_tokens, output_tokens, **kwargs)
            if calls is not None:
                calls.append(now)
            if window is not None:
                window.charge(now, tokens)
            return reservation

    # ── Metrics ──────────────────────────────────────────────────────────────
    @staticmethod
    def _record_dispatch(cand: _Candidate) -> None:
        try:
            from api.metrics import INFERENCE_NODE_REQUESTS
            INFERENCE_NODE_REQUESTS.labels(node=cand.label).inc()
        except Exception:
            pass

    @staticmethod
    def _record_rate_limited(cand: _Candidate) -> None:
        try:
            from api.metrics import LLM_RATE_LIMITED
            LLM_RATE_LIMITED.labels(provider=cand.provider.name, source=cand.source).inc()
        except Exception:
            pass

    @staticmethod
    def _record_failure(cand: _Candidate) -> None:
        try:
            from api.metrics import INFERENCE_NODE_FAILURES
            INFERENCE_NODE_FAILURES.labels(node=cand.label).inc()
        except Exception:
            pass

    # ── Helpers ──────────────────────────────────────────────────────────────
    @staticmethod
    def _no_provider_message() -> str:
        return (
            "No LLM providers configured: set GEMINI_API_KEY and/or GROQ_API_KEY on "
            "the server, or save your own key in Settings."
        )

    @classmethod
    def _redact(cls, text: str, cands: list[_Candidate]) -> str:
        for c in cands:
            if c.api_key and len(c.api_key) >= 8:
                text = text.replace(c.api_key, "[redacted]")
        return text

    @staticmethod
    def _retry_after(exc: Exception) -> float | None:
        try:
            raw = exc.response.headers.get("retry-after")  # type: ignore[attr-defined]
            if not raw:
                return None
            try:
                seconds = float(raw)
            except ValueError:
                from datetime import datetime, timezone
                retry_at = parsedate_to_datetime(raw)
                seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()
            return max(0.0, min(seconds, 60.0))
        except (AttributeError, TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _backoff_delay(base_delay: float, error_msg: str) -> float:
        # Honour an explicit "try again in Xs" hint; otherwise exponential base with
        # equal jitter so simultaneously failed requests don't retry in lockstep.
        match = re.search(r"try again in (\d+(?:\.\d+)?)s", error_msg.lower())
        if match:
            return min(float(match.group(1)) + 1.0, 30.0)
        capped = min(base_delay, 30.0)
        return capped / 2.0 + random.uniform(0.0, capped / 2.0)

    # ── Core: call with provider failover ────────────────────────────────────
    @classmethod
    def call_with_rotation(cls, fn, max_retries=5, initial_retry_delay=2.0, *, utility=False, preferred=None):
        """Run fn(client) against the best available provider, failing over on
        retryable errors.

        Moving to another key or provider is immediate. A key refused for its own
        limit or credentials does not use up a retry while another key for that
        provider is untried, so every saved key gets its turn. Backoff sleeps only happen
        once every candidate has failed in the current round, so a rate-limited
        Gemini key costs one fast hop to Groq, not a multi-second wait.

        fn should CREATE the request (return a response or an open stream). A
        failure after the first streamed token cannot be retried elsewhere.
        """
        from pipeline.model_call_budget import logical_call

        with logical_call(), track("logical_inference"):
            return cls._rotate(fn, max_retries, initial_retry_delay, utility, preferred)

    @classmethod
    def _rotate(cls, fn, max_retries, initial_retry_delay, utility, preferred=None):
        from pipeline.model_call_budget import (
            credit_key_rotation, in_chat_request, note_rate_limited, remaining_calls, wait_within_budget,
        )
        from pipeline.performance.provider_stream import MeteredStream

        budgeted = in_chat_request()
        cands = cls._candidates()
        if not cands:
            if cls.is_configured():
                note_rate_limited()
                raise ProvidersRateLimited("Every shared key reached its daily token limit.")
            raise RAGPipelineError(cls._no_provider_message())

        if utility or (not current_user_keys() and not os.getenv("LLM_PROVIDER_ORDER")):
            cands.sort(key=lambda c: (c.source != "user", c.provider.name != "groq"))
        keys = current_user_keys()
        if keys:
            def _user_cand_usable(c: _Candidate) -> bool:
                if c.source != "user":
                    return True
                if c.key_id:
                    return c.key_id not in keys.rejected_key_ids and c.key_id not in keys.rate_limited_key_ids
                return c.provider.name not in (*keys.rejected, *keys.rate_limited)
            cands = [c for c in cands if _user_cand_usable(c)]
            if not cands:
                raise RAGPipelineError("Saved provider keys unavailable for this request")
        registry = configured_registry()
        if registry is not None:
            task = current_task() or InferenceTask(TaskType.UTILITY if utility else TaskType.GENERATION)
            ranked = []
            tier = {"aura_tier": "utility"} if utility else None
            for cand in cands:
                model = _Completions(None, cand).model_for(tier)
                profile = registry.profile(cand.provider.name, model)
                if profile is not None and profile.accepts_task(task, cand.source):
                    ranked.append((profile.rank(), cand))
            cands = [cand for _, cand in sorted(ranked, key=lambda item: item[0])]
            if not cands:
                raise RAGPipelineError("No approved provider meets the inference requirements.")

        if preferred and not utility:
            cands.sort(key=lambda c: (c.source != "user", c.provider.name != preferred))

        def model_of(c: _Candidate) -> str:
            return _Completions(None, c).model_for({"aura_tier": "utility"} if utility else None)

        # Start with a key that still has quota instead of rediscovering, on every
        # call, that the first ones are used up.
        cands.sort(key=lambda c: cls._is_resting(c, model_of(c)))
        from pipeline.query_diagnostics import record_degraded
        unavailable = set()
        spared: set[int] = set()         # refused keys whose attempt was given back
        failing_providers: set[str] = set()
        round_tried: set[int] = set()
        retry_delay = initial_retry_delay
        last_exc: Exception | None = None
        saw_rate_limit = False
        groq_tpm = False
        groq_fallback = preferred == "gemini"

        waited_for_groq = False

        def try_gemini(idx, *, oversized):
            if (preferred == "groq" and not utility and not oversized
                    and cls._has_untried_sibling(cands, idx, unavailable | round_tried)):
                # A small answer fits Groq on its own, so another Groq key goes
                # first. Gemini requests are for when no Groq key can take it.
                failing_providers.discard("groq")
                return False
            # Stay inside the approved candidate pool and the request's call budget.
            # A refused Groq call must not consume the only retry for Gemini.
            return any(c.provider.name == "gemini" and i not in unavailable | round_tried
                       and not cls._is_parked(c) for i, c in enumerate(cands))

        lite_pending = None
        lite_tried = False
        attempt = 0
        while attempt < max_retries:
            attempt += 1
            usable = [
                i for i, c in enumerate(cands)
                if i not in unavailable and i not in round_tried and not cls._is_parked(c)
            ]
            if len(usable) > 1 or (usable and budgeted):
                # Move to the fallback before the main key's per-minute limit
                # is reached; with no fallback the main key is still tried.
                open_now = [i for i in usable if not cls._window_full(cands[i])]
                if open_now:
                    usable = open_now
                elif usable:
                    record_degraded("provider.per_minute_limit_reached")
                    if budgeted:
                        note_rate_limited()
                        raise ProvidersRateLimited("Provider request rate limit reached.")
            if not usable:
                if len(unavailable) == len(cands):
                    break
                if budgeted and (not remaining_calls() or all(
                    i in unavailable or cls._is_parked(c) for i, c in enumerate(cands)
                )):
                    with cls._lock:
                        saw_rate_limit |= any(
                            cls._is_parked(c) and cls._breaker_key(c) in cls._rate_cooldowns
                            for c in cands
                        )
                    if saw_rate_limit:
                        note_rate_limited()
                    break
                if round_tried and len(round_tried | unavailable) == len(cands):
                    from pipeline.model_call_budget import remaining_seconds
                    delay = cls._backoff_delay(retry_delay, str(last_exc or ""))
                    remaining = remaining_seconds()
                    if remaining is not None:
                        if delay > max(0.0, remaining - 6.0):
                            break
                        delay = min(delay, 3.0)
                    if budgeted:
                        wait_within_budget(delay)
                    else:
                        time.sleep(delay)
                    remaining_seconds()
                    retry_delay *= 2
                    round_tried.clear()
                # Everything parked: probe in priority order (the half-open case).
                usable = [i for i, c in enumerate(cands) if i not in unavailable and i not in round_tried and not cls._is_parked(c)] \
                    or [i for i in range(len(cands)) if i not in round_tried and i not in unavailable]
            if not usable:
                break
            # An outage or an oversized request fails on every key of a provider, so
            # try another provider before its remaining keys.
            idx = next((i for i in usable if cands[i].provider.name not in failing_providers), usable[0])
            if lite_pending is not None:
                if lite_pending in usable:
                    idx = lite_pending
                lite_pending = None
            cand = cands[idx]
            groq_backup = cand.provider.name == "gemini" and any(
                cands[i].provider.name == "groq" for i in usable
            )

            probe = None
            try:
                probe = cls._claim_probe(cand)
                if not budgeted:
                    cls._note_call(cand)
                from pipeline.langchain_runtime import invoke_provider
                client = cls._client_for(cand)
                if isinstance(client, _ProviderClient):
                    client.chat.completions.reserve_fallback_time = groq_backup
                    client.chat.completions.groq_fallback = groq_fallback
                if cand.provider.name == "gemini":
                    groq_fallback = True
                    if groq_tpm:
                        failing_providers.discard("groq")
                result = invoke_provider(fn, client)
                usage = getattr(result, "usage", None)
                if isinstance(result, MeteredStream):
                    if cand.key_id:
                        result.on_usage(lambda tokens, key=cand.key_id: cls._save_stream_usage(key, tokens))
                elif usage and isinstance(getattr(usage, "total_tokens", None), int):
                    log_usage = logger.info if os.getenv("ENV") == "production" else logger.debug
                    log_usage(
                        "llm_usage provider=%s model=%s input=%d output=%d total=%d",
                        cand.provider.name, getattr(result, "model", None) or cand.model,
                        usage.prompt_tokens, usage.completion_tokens, usage.total_tokens,
                    )
                    if cand.key_id:
                        from pipeline.user_llm_keys import record_key_usage
                        record_key_usage(
                            cand.key_id,
                            getattr(usage, "prompt_tokens", 0) or 0,
                            getattr(usage, "completion_tokens", 0) or 0,
                            usage.total_tokens,
                        )
                elif cand.key_id:
                    from pipeline.user_llm_keys import record_key_usage
                    record_key_usage(cand.key_id, 0, 0, 0)
                if groq_backup:
                    if isinstance(result, MeteredStream):
                        try:
                            ready = result.prime()
                        except json.JSONDecodeError as exc:
                            raise _CandidateUnavailable("Malformed Gemini stream.") from exc
                        if not ready:
                            raise _CandidateUnavailable("Gemini ended the stream without output.")
                    elif hasattr(result, "choices") and not any(
                        (getattr(choice.message, "content", None) or "").strip() or getattr(choice.message, "tool_calls", None)
                        or getattr(choice.message, "refusal", None) or getattr(choice, "finish_reason", None) == "content_filter"
                        for choice in result.choices
                    ):
                        raise _CandidateUnavailable("Gemini returned no output.")
            except _CandidateUnavailable as exc:
                last_exc = exc
                unavailable.add(idx)
                if groq_backup:
                    failing_providers.add("gemini")
                    attempt -= 1
                elif isinstance(exc, _GroqTokenLimit):
                    from pipeline.limit_errors import ProviderLimitInfo
                    from pipeline.query_diagnostics import record_limit
                    oversized = exc.requested > exc.limit
                    if exc.can_fit and not groq_fallback:
                        # This was a local preflight, no Groq call was sent. Keep
                        # Groq available if Gemini fails before producing output.
                        groq_fallback = True
                        unavailable.discard(idx)
                        failing_providers.add("groq")
                        groq_tpm = True
                        attempt -= 1
                        continue
                    detail = ProviderLimitInfo(
                        category="token_limit" if oversized else "key_limit",
                        limit_kind="tpm_request_too_large" if oversized else "tpm",
                        provider="groq", source=cand.source, limit=exc.limit, requested=exc.requested,
                        reason=f"Groq TPM limit of {exc.limit:,} exceeded.",
                    )
                    record_limit(detail)
                    if keys and cand.source == "user":
                        keys.note_limit("groq", detail)
                    groq_tpm = True
                    failing_providers.add("groq")
                    if oversized:
                        unavailable.update(i for i, c in enumerate(cands) if c.provider.name == "groq")
                    if try_gemini(idx, oversized=oversized):
                        attempt -= 1
                elif (
                    isinstance(exc, _KeyUnavailable) and idx not in spared
                    and cls._has_untried_sibling(cands, idx, unavailable | round_tried)
                ):
                    spared.add(idx)
                    attempt -= 1
                if isinstance(exc, _LocalRateLimit):
                    saw_rate_limit = True
                    note_rate_limited()
                continue
            except (APIStatusError, APIConnectionError, httpx.TransportError, TimeoutError) as e:
                # Raw transport failures can escape while priming a Gemini stream.
                if isinstance(e, (httpx.TransportError, TimeoutError)) and not groq_backup:
                    raise
                last_exc = e
                round_tried.add(idx)
                status = getattr(e, "status_code", None)
                is_conn = isinstance(e, (APIConnectionError, httpx.TransportError, TimeoutError))
                cls._record_failure(cand)

                from pipeline.limit_errors import classify_provider_error, retry_after_seconds
                from pipeline.query_diagnostics import record_limit

                limit_detail = classify_provider_error(
                    e, provider=cand.provider.name, source=cand.source
                )
                key_refused = limit_detail is not None and limit_detail.needs_key_action
                to_gemini = False
                if limit_detail and limit_detail.groq_tpm:
                    groq_tpm = True
                    failing_providers.add("groq")
                    if status == 413:
                        from pipeline.model_call_budget import refund_call
                        refund_call()
                    oversized = limit_detail.limit_kind == "tpm_request_too_large"
                    if preferred == "groq" and not utility and not oversized and not waited_for_groq:
                        wait = _short_wait(retry_after_seconds(limit_detail.retry_after))
                        if wait is not None:
                            # The window opens in a moment. Waiting saves a Gemini request.
                            from pipeline.model_call_budget import refund_call, wait_within_budget
                            waited_for_groq = True
                            refund_call()
                            record_degraded("provider.groq.tpm_waited")
                            wait_within_budget(wait)
                            round_tried.discard(idx)
                            failing_providers.discard("groq")
                            attempt -= 1
                            continue
                    to_gemini = try_gemini(idx, oversized=oversized)
                    if to_gemini:
                        attempt -= 1
                elif not key_refused:
                    failing_providers.add(cand.provider.name)
                moving_to_sibling = (
                    key_refused and not to_gemini and idx not in spared
                    and cls._has_untried_sibling(cands, idx, unavailable | round_tried)
                )
                if moving_to_sibling:
                    spared.add(idx)
                    attempt -= 1
                    credit_key_rotation(cand.fingerprint)
                    record_degraded(f"provider.{cand.provider.name}.key_rotated")
                if status == 429:
                    from pipeline.model_call_budget import refund_call
                    saw_rate_limit = True
                    note_rate_limited()
                    cls._record_rate_limited(cand)
                    if not moving_to_sibling and refund_call():
                        record_degraded("provider.rate_limit_call_refunded")
                    if key_refused:
                        wait = retry_after_seconds(limit_detail.retry_after)
                        cls._rest(
                            cand, model_of(cand),
                            _env_float("LLM_RATE_LIMIT_COOLDOWN", 10.0) if wait is None else wait,
                        )
                auth_rejected = limit_detail is not None and limit_detail.category == "auth_rejected"
                if limit_detail is not None:
                    record_limit(limit_detail)
                    if cand.source == "user" and keys is not None:
                        keys.note_limit(cand.provider.name, limit_detail)

                if auth_rejected or status in (429, 413):
                    if cand.key_id:
                        from pipeline.user_llm_keys import record_key_error
                        if status != 429:
                            err_label = f"Rejected (HTTP {status})"
                        elif limit_detail is not None and limit_detail.limit_kind in ("rpd", "tpd"):
                            err_label = "Daily limit reached"
                        else:
                            err_label = "Rate limited (429)"
                        record_key_error(cand.key_id, err_label)
                    if cand.source == "user":
                        unavailable.add(idx)
                        if keys and status == 429:
                            keys.note_rate_limited(cand.provider.name, cand.key_id)

                # A 503 can be model-specific. Use the same authorized key once
                # with Flash-Lite before moving to Groq. The regular admission
                # checks still charge the attempt and enforce model capabilities.
                if (status == 503 and cand.provider.name == "gemini" and preferred
                        and not utility and not lite_tried):
                    lite = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite").strip()
                    if lite and lite != cand.model and not cls._is_resting(cand, lite):
                        from pipeline.model_call_budget import refund_call
                        # One planner + Flash + Lite otherwise consumes the
                        # unified budget before Groq. Hard attempt limits remain.
                        if refund_call():
                            record_degraded("provider.gemini.503_call_refunded")
                        lite_tried = True
                        lite_pending = idx
                        cands[idx] = replace(cand, alternate_model=lite)
                        round_tried.discard(idx)
                        record_degraded("provider.gemini.flash_lite_fallback")
                        attempt -= 1
                        continue
                if cand.alternate_model:
                    unavailable.add(idx)
                    # A model-specific rejection must not park the primary key.
                    if status in (400, 404) and not auth_rejected:
                        if groq_backup:
                            attempt -= 1
                        continue
                if is_conn and groq_backup and preferred == "gemini" and not utility and cand.source == "platform":
                    # Prefer an alternative briefly. The key remains usable if
                    # Groq is unavailable, and the utility model stays independent.
                    cls._rest(cand, model_of(cand), 60.0)
                if is_conn or status in cls._HEALTH_FAIL_STATUS:
                    cls._mark_health_failure(cand, in_half_open=(probe is not None))
                elif status == 429:
                    cooldown = cls._retry_after(e)
                    cls._park(
                        cand, _env_float("LLM_RATE_LIMIT_COOLDOWN", 10.0) if cooldown is None else cooldown,
                        rate_limited=True,
                    )
                elif auth_rejected or status == 404:
                    cls._park(cand, _env_float("LLM_AUTH_COOLDOWN", 300.0))
                    if cand.source == "user" and auth_rejected:
                        keys = current_user_keys()
                        if keys is not None:
                            keys.note_rejected(cand.provider.name, cand.key_id)
                    logger.error(
                        "[InferenceRouter] %s rejected the request (HTTP %s); rotating. "
                        "Check the key / model id (%s).", cand.label, status, cand.model,
                    )

                retryable = is_conn or auth_rejected or status in cls._RETRYABLE_STATUS or status in cls._ROTATE_STATUS
                if not retryable:
                    raise RAGPipelineError(
                        cls._redact(f"Inference request failed with unretryable status {status}: {e}", cands)
                    ) from e
                if groq_backup and not moving_to_sibling and attempt >= max_retries:
                    # Even single-attempt utility calls can try the other provider once.
                    failing_providers.add("gemini")
                    unavailable.add(idx)
                    attempt -= 1
                logger.warning("[InferenceRouter] %s failed (%s); tried %d of %d keys",
                               cand.label, status or "connection", len(round_tried | unavailable), len(cands))
                continue
            except Exception:
                cls._record_failure(cand)
                raise
            else:
                if groq_tpm and cand.provider.name == "gemini":
                    record_degraded("provider.groq.tpm_to_gemini")
                cls._mark_success(cand)
                cls._record_dispatch(cand)
                # Only answer generation supplies a preference. Background
                # planning or memory calls must never replace the answer label.
                if preferred and not utility:
                    from pipeline.query_diagnostics import record_answer_dispatch
                    record_answer_dispatch(cand.provider.name)
                return result
            finally:
                if probe is not None:
                    with cls._lock:
                        cls._half_open.discard(probe)

        error = ProvidersRateLimited if saw_rate_limit else RAGPipelineError
        raise error(
            cls._redact(f"All LLM providers exhausted after {max_retries} attempts: {last_exc}", cands)
        ) from last_exc

    @staticmethod
    def _save_stream_usage(key_id, usage):
        from pipeline.user_llm_keys import record_key_usage

        record_key_usage(key_id, usage.input_tokens or 0, usage.output_tokens or 0)

    # ── Key validation (used by the Settings endpoint) ───────────────────────
    @classmethod
    def validate_key(cls, provider_name: str, api_key: str, timeout: float = 8.0) -> tuple[bool | None, str]:
        """Cheap authenticated probe (GET /models). Returns (ok, detail):
        True = accepted, False = rejected by the provider, None = couldn't tell."""
        provider = _PROVIDERS.get(provider_name)
        if provider is None:
            return False, "Unknown provider."
        try:
            resp = httpx.get(
                f"{provider.base_url}/models",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=timeout,
            )
        except httpx.HTTPError:
            return None, "Could not reach the provider to verify the key."
        if resp.status_code == 200:
            return True, "Key accepted."
        if resp.status_code in (400, 401, 403):
            return False, "The provider rejected this key."
        return None, f"Provider returned HTTP {resp.status_code}; key not verified."

    # ── Introspection ────────────────────────────────────────────────────────
    @classmethod
    def _record_model_identity(
        cls,
        *,
        provider: str,
        requested_model: str | None,
        selected_model: str,
        dispatched_model: str,
        reported_model: str | None,
    ) -> None:
        with cls._lock:
            cls._last_model_identity = {
                "provider": provider,
                "requested_model": requested_model,
                "selected_model": selected_model,
                "dispatched_model": dispatched_model,
                "reported_model": reported_model,
            }

    @classmethod
    def last_model_identity(cls) -> dict[str, str | None] | None:
        with cls._lock:
            return dict(cls._last_model_identity) if cls._last_model_identity is not None else None

    @classmethod
    def stats(cls) -> dict[str, dict]:
        now = time.monotonic()
        with cls._lock:
            out: dict[str, dict] = {}
            for p in _provider_order():
                pkeys = cls._platform_keys(p)
                if len(pkeys) <= 1:
                    bkeys = [p.name]
                    fail_streak = cls._fail_streak.get(p.name, 0)
                    cooling = cls._cooldown_until.get(p.name, 0.0) > now
                else:
                    bkeys = [f"{p.name}:{hashlib.sha256(k.encode()).hexdigest()[:12]}" for k in pkeys]
                    fail_streak = max((cls._fail_streak.get(bk, 0) for bk in bkeys), default=0)
                    cooling = all(cls._cooldown_until.get(bk, 0.0) > now for bk in bkeys)
                in_half_open = any(bk in cls._half_open for bk in bkeys)
                rate_limited_cd = any(
                    bk in cls._rate_cooldowns and cls._cooldown_until.get(bk, 0.0) > now
                    for bk in bkeys
                )
                state = "HALF_OPEN" if in_half_open else ("OPEN" if cooling else "CLOSED")
                out[p.name] = {
                    "configured": bool(pkeys),
                    "key_count": len(pkeys),
                    "model": _model_for(p),
                    "fail_streak": fail_streak,
                    "cooling_down": cooling,
                    "rate_limited_cooldown": rate_limited_cd,
                    "state": state,
                }
            return out

    @classmethod
    def _reset_for_tests(cls) -> None:
        with cls._lock:
            for client in cls._http.values():
                try:
                    client.close()
                except Exception:
                    pass
            cls._http = {}
            cls._platform_clients = {}
            cls._fail_streak = {}
            cls._cooldown_until = {}
            cls._rate_cooldowns = set()
            cls._half_open = set()
            cls._last_model_identity = None
            cls._recent_calls = {}
            cls._recent_tokens = {}
            cls._resting = {}
