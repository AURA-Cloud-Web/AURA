"""One shared completion budget and monotonic deadline per chat request."""
from pipeline.campus_pulse import unified_planning
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Event, Lock


class ModelBudgetExceeded(RuntimeError):
    pass


@dataclass
class _Budget:
    limit: int | None
    deadline: float
    cancelled: Event | None = None
    used: int = 0
    stopped: str = ""
    lock: Lock = field(default_factory=Lock)


_budget = ContextVar("aura_model_call_budget", default=None)
CHAT_DEADLINE_SECONDS = float(os.getenv("AURA_CHAT_DEADLINE_SECONDS", "55"))


def budget_context(context):
    context.run(_budget.set, _budget.get())


def chat_call_limit():
    # Legacy routing runs separate guards and classifiers during the rollout.
    # Public turns normally use two attempts. The third permits provider failover.
    return 3 if unified_planning() else 12


@contextmanager
def model_call_budget(limit, deadline=None, cancelled=None):
    if _budget.get() is not None:
        yield
        return
    token = _budget.set(_Budget(limit, deadline if deadline is not None else time.monotonic() + CHAT_DEADLINE_SECONDS, cancelled))
    try:
        yield
    finally:
        _budget.reset(token)


def allow_tool_workflow():
    budget = _budget.get()
    if budget is not None and budget.limit in (2, 3):
        budget.limit = 10


def check_client_connected():
    budget = _budget.get()
    if budget is not None and budget.cancelled is not None and budget.cancelled.is_set():
        raise ModelBudgetExceeded("The client disconnected.")


def remaining_seconds():
    check_client_connected()
    budget = _budget.get()
    if budget is None:
        return None
    remaining = budget.deadline - time.monotonic()
    if remaining <= 0:
        budget.stopped = "The request reached its time limit. Please try one question at a time."
    if budget.stopped:
        raise ModelBudgetExceeded(budget.stopped)
    return remaining


def consume_call():
    budget = _budget.get()
    if budget is None:
        return None
    with budget.lock:
        seconds = remaining_seconds()
        if budget.limit is not None and budget.used >= budget.limit:
            budget.stopped = "Model-call budget exhausted. Please try one question at a time."
            raise ModelBudgetExceeded(budget.stopped)
        budget.used += 1
        return seconds


def remaining_calls():
    """Calls left in this request, or None when unlimited."""
    budget = _budget.get()
    if budget is None or budget.limit is None:
        return None
    with budget.lock:
        return budget.limit - budget.used


def in_chat_request():
    return _budget.get() is not None


def limited_public_request():
    budget = _budget.get()
    return budget is not None and budget.limit in (2, 3)
