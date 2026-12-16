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


class PlanningTimeoutExceeded(RuntimeError):
    """Raised when planning exceeds its dedicated slice of the request deadline."""


RATE_LIMIT_BUSY_MESSAGE = "AURA is busy, please try again in a minute."


@dataclass
class _Budget:
    limit: int | None
    deadline: float
    cancelled: Event | None = None
    used: int = 0
    stopped: str = ""
    refunded: bool = False
    rate_limited: bool = False
    sub_deadline: float | None = None
    lock: Lock = field(default_factory=Lock)


_budget = ContextVar("aura_model_call_budget", default=None)
CHAT_DEADLINE_SECONDS = float(os.getenv("AURA_CHAT_DEADLINE_SECONDS", "55"))
PLANNING_DEADLINE_SECONDS = float(os.getenv("AURA_PLANNING_DEADLINE_SECONDS", "15"))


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


@contextmanager
def planning_time_cap(seconds: float | None = None):
    """Cap planning to at most `seconds` (default 15s) without stopping the outer budget."""
    budget = _budget.get()
    if budget is None:
        yield
        return
    cap = PLANNING_DEADLINE_SECONDS if seconds is None else float(seconds)
    prev = budget.sub_deadline
    now = time.monotonic()
    new_sub = min(budget.deadline, now + max(0.0, cap))
    budget.sub_deadline = min(prev, new_sub) if prev is not None else new_sub
    try:
        yield
    finally:
        budget.sub_deadline = prev


def allow_tool_workflow():
    budget = _budget.get()
    if budget is not None and budget.limit in (2, 3):
        budget.limit = 10


def mark_rate_limited():
    budget = _budget.get()
    if budget is not None:
        with budget.lock:
            budget.rate_limited = True


def is_rate_limited() -> bool:
    budget = _budget.get()
    return bool(budget is not None and budget.rate_limited)


def refund_call() -> bool:
    """Refund one consumed model call on HTTP 429, at most once per request."""
    budget = _budget.get()
    if budget is None:
        return False
    with budget.lock:
        if budget.refunded or budget.used <= 0:
            return False
        budget.used -= 1
        budget.refunded = True
        return True


def check_client_connected():
    budget = _budget.get()
    if budget is not None and budget.cancelled is not None and budget.cancelled.is_set():
        raise ModelBudgetExceeded("The client disconnected.")


def remaining_seconds():
    check_client_connected()
    budget = _budget.get()
    if budget is None:
        return None
    now = time.monotonic()
    remaining = budget.deadline - now
    if remaining <= 0:
        budget.stopped = (
            RATE_LIMIT_BUSY_MESSAGE
            if budget.rate_limited
            else "The request reached its time limit. Please try one question at a time."
        )
    if budget.stopped:
        raise ModelBudgetExceeded(budget.stopped)
    if budget.sub_deadline is not None:
        sub_remaining = budget.sub_deadline - now
        if sub_remaining <= 0:
            raise PlanningTimeoutExceeded("Planning exceeded its time limit.")
        return min(remaining, sub_remaining)
    return remaining


def consume_call():
    budget = _budget.get()
    if budget is None:
        return None
    with budget.lock:
        seconds = remaining_seconds()
        if budget.limit is not None and budget.used >= budget.limit:
            budget.stopped = (
                RATE_LIMIT_BUSY_MESSAGE
                if budget.rate_limited
                else "Model-call budget exhausted. Please try one question at a time."
            )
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
