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
    # Providers whose key the provider rejected during THIS request (401/403).
    # Mutable on purpose: worker threads share this one object, and the chat
    # route reads it afterwards to tell the user which key to fix.
    rejected: list = field(default_factory=list, compare=False, repr=False)

    load_failed: bool = False
    rate_limited: list[str] = field(default_factory=list, compare=False, repr=False)
    # Provider -> ProviderLimitInfo captured during THIS request (rate/TPD/TPM/context).
    limit_details: dict[str, object] = field(default_factory=dict, compare=False, repr=False)

    def note_rejected(self, provider: str) -> None:
        if provider not in self.rejected:
            self.rejected.append(provider)

    def note_limit(self, provider: str, detail: object) -> None:
        if provider and detail is not None:
            self.limit_details[provider] = detail

    def __bool__(self) -> bool:
        return bool(self.gemini or self.groq)

    def __repr__(self) -> str:
        return (
            f"UserLLMKeys(gemini={'set' if self.gemini else 'unset'}, "
            f"groq={'set' if self.groq else 'unset'})"
        )

    __str__ = __repr__


_user_keys: contextvars.ContextVar[UserLLMKeys | None] = contextvars.ContextVar(
    "aura_user_llm_keys", default=None
)


def bind_user_keys(keys: UserLLMKeys | None) -> contextvars.Token:
    return _user_keys.set(keys)


def reset_user_keys(token: contextvars.Token) -> None:
    _user_keys.reset(token)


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
        from langsmith.run_helpers import get_tracing_context, tracing_context
        trace_context = get_tracing_context()

        def run():
            with tracing_context(**trace_context):
                return fn(*args, **kwargs)

        return super().submit(context.run, run)
