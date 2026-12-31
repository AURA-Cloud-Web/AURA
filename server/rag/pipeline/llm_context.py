"""Request-scoped carrier for a user's own Gemini / Groq API keys.

The chat pipeline fans work out across several ``ThreadPoolExecutor`` pools
(guardrails, planner, per-question retrieval). A plain ``ContextVar`` does not
cross ``executor.submit()``, so a key bound in the request thread would silently
vanish in a worker and that call would be billed to the platform key instead of
the user's. ``ContextThreadPoolExecutor`` closes that gap: use it everywhere the
pipeline submits work that may call an LLM.

Keys live only in this ContextVar for the duration of one request. They are never
logged: ``UserLLMKeys.__repr__`` redacts them so a stray ``%r`` or traceback
cannot leak a secret.
"""
from __future__ import annotations

import contextvars
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field


@dataclass(frozen=True)
class UserLLMKeys:
    gemini: str | None = None
    groq: str | None = None
    # Ordered (key_id, api_key) tuples per provider for multi-key failover & token tracking.
    gemini_keys: tuple[tuple[str | None, str], ...] = ()
    groq_keys: tuple[tuple[str | None, str], ...] = ()
    # Providers whose key the provider rejected during THIS request (401/403).
    # Mutable on purpose: worker threads share this one object, and the chat
    # route reads it afterwards to tell the user which key to fix.
    rejected: list = field(default_factory=list, compare=False, repr=False)

    load_failed: bool = False
    spent_keys: int = 0  # active, but at the daily token limit the user set
    rate_limited: list[str] = field(default_factory=list, compare=False, repr=False)
    # Per-key-id tracking so one rate-limited/rejected key rotates to the user's
    # next key for the same provider before falling over to another provider.
    rejected_key_ids: list[str] = field(default_factory=list, compare=False, repr=False)
    rate_limited_key_ids: list[str] = field(default_factory=list, compare=False, repr=False)
    # Provider -> ProviderLimitInfo captured during THIS request (rate/TPD/TPM/context).
    limit_details: dict[str, object] = field(default_factory=dict, compare=False, repr=False)

    def keys_for(self, provider: str) -> list[tuple[str | None, str]]:
        """Return ordered (key_id, plaintext_key) pairs for a provider."""
        multi = self.gemini_keys if provider == "gemini" else self.groq_keys if provider == "groq" else ()
        if multi:
            return list(multi)
        single = self.gemini if provider == "gemini" else self.groq if provider == "groq" else None
        return [(None, single)] if single else []

    @property
    def count(self) -> int:
        """Active keys for the daily question limit, spent ones included: the limit
        must not drop during the day because a key reached its token budget."""
        return len(self.keys_for("gemini")) + len(self.keys_for("groq")) + self.spent_keys

    def note_rejected(self, provider: str, key_id: str | None = None) -> None:
        if key_id:
            if key_id not in self.rejected_key_ids:
                self.rejected_key_ids.append(key_id)
            all_ids = [kid for kid, _ in self.keys_for(provider) if kid]
            if all_ids and all(kid in self.rejected_key_ids for kid in all_ids):
                if provider not in self.rejected:
                    self.rejected.append(provider)
        elif provider not in self.rejected:
            self.rejected.append(provider)

    def note_rate_limited(self, provider: str, key_id: str | None = None) -> None:
        if key_id:
            if key_id not in self.rate_limited_key_ids:
                self.rate_limited_key_ids.append(key_id)
            all_ids = [kid for kid, _ in self.keys_for(provider) if kid]
            if all_ids and all(kid in self.rate_limited_key_ids for kid in all_ids):
                if provider not in self.rate_limited:
                    self.rate_limited.append(provider)
        elif provider not in self.rate_limited:
            self.rate_limited.append(provider)

    def note_limit(self, provider: str, detail: object) -> None:
        if provider and detail is not None:
            self.limit_details[provider] = detail

    def __bool__(self) -> bool:
        return bool(self.gemini or self.groq or self.gemini_keys or self.groq_keys)

    def __repr__(self) -> str:
        g_count = len(self.gemini_keys) or (1 if self.gemini else 0)
        q_count = len(self.groq_keys) or (1 if self.groq else 0)
        return (
            f"UserLLMKeys(gemini={'set' if g_count else 'unset'}[{g_count}], "
            f"groq={'set' if q_count else 'unset'}[{q_count}])"
        )

    __str__ = __repr__


_user_keys: contextvars.ContextVar[UserLLMKeys | None] = contextvars.ContextVar(
    "aura_user_llm_keys", default=None
)


def bind_user_keys(keys: UserLLMKeys | None) -> contextvars.Token:
    return _user_keys.set(keys)


def reset_user_keys(token: contextvars.Token) -> None:
    _user_keys.reset(token)


def own_key_count(keys: UserLLMKeys | None) -> int:
    return keys.count if keys is not None else 0


def current_user_keys() -> UserLLMKeys | None:
    return _user_keys.get()


class ContextThreadPoolExecutor(ThreadPoolExecutor):
    """ThreadPoolExecutor whose tasks inherit the submitter's user keys.

    The shared budget and deadline follow every submission alongside user keys.
    """

    def submit(self, fn, /, *args, **kwargs):
        # Propagate the shared budget without changing unrelated ContextVars.
        from pipeline.model_call_budget import budget_context
        context = contextvars.Context()
        context.run(_user_keys.set, current_user_keys())
        budget_context(context)
        from pipeline.query_diagnostics import diagnostics_context
        diagnostics_context(context)
        from pipeline.performance.profiling import copy_performance_context
        copy_performance_context(context)
        from pipeline.performance.tracing import copy_trace_context
        copy_trace_context(context)
        from pipeline.request_context import copy_request_context
        copy_request_context(context)
        from langsmith.run_helpers import get_tracing_context, tracing_context
        trace_context = get_tracing_context()

        def run():
            with tracing_context(**trace_context):
                return fn(*args, **kwargs)

        return super().submit(context.run, run)
