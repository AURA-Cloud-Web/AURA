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


BUSY_MESSAGE = "AURA is busy, please try again in a minute."
TIME_LIMIT_MESSAGE = "The request reached its time limit. Please try one question at a time."
CALL_LIMIT_MESSAGE = "Model-call budget exhausted. Please try one question at a time."


@dataclass
class _Budget:
    limit: int | None
    deadline: float
    cancelled: Event | None = None
    hard_limit: int = 6
    attempts: int = 0  # Never refunded, even when a provider rejected an attempt.
    used: int = 0
    stopped: str = ""
    stop_kind: str = ""
    refunded: bool = False
    rate_limited: bool = False
    lock: Lock = field(default_factory=Lock)


_budget = ContextVar("aura_model_call_budget", default=None)
CHAT_DEADLINE_SECONDS = float(os.getenv("AURA_CHAT_DEADLINE_SECONDS", "55"))


def _planning_seconds():
    try:
        return float(os.getenv("AURA_PLANNING_SECONDS") or 15)
    except ValueError:
        return 15.0


def budget_context(context):
    context.run(_budget.set, _budget.get())


def chat_call_limit():
    # Unified planning reserves a smaller initial window; other graph lanes
    # share the same six-call request ceiling.
    return 3 if unified_planning() else 6


@contextmanager
def model_call_budget(limit, deadline=None, cancelled=None):
    if _budget.get() is not None:
        yield
        return
    bounded_limit = min(6, limit) if limit is not None else 6
    token = _budget.set(_Budget(bounded_limit, deadline if deadline is not None else time.monotonic() + CHAT_DEADLINE_SECONDS, cancelled))
    try:
        yield
    finally:
        _budget.reset(token)


def allow_tool_workflow():
    budget = _budget.get()
    if budget is not None and budget.limit in (2, 3):
        budget.limit = min(6, budget.hard_limit)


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
    if remaining <= 0 and not budget.stopped:
        _stop(budget, "time")
    if budget.stopped:
        raise ModelBudgetExceeded(budget.stopped)
    return remaining


def consume_call():
    budget = _budget.get()
    if budget is None:
        return None
    with budget.lock:
        seconds = remaining_seconds()
        if budget.attempts >= budget.hard_limit or budget.used >= budget.limit:
            _stop(budget, "calls")
            raise ModelBudgetExceeded(budget.stopped)
        budget.attempts += 1
        budget.used += 1
        return seconds


def _stop(budget, kind):
    # A provider's rate limit is the usual reason a question runs out of calls
    # or time, and "try one question at a time" would not help then.
    budget.stop_kind = kind
    if budget.rate_limited:
        budget.stopped = BUSY_MESSAGE
    else:
        budget.stopped = TIME_LIMIT_MESSAGE if kind == "time" else CALL_LIMIT_MESSAGE


def refund_call():
    """Give back the call a provider rejected with HTTP 429.

    The rejected request did no work, so failing over to another provider
    should not cost the answer its call. At most one call is given back per
    question, so a provider that keeps rejecting cannot keep a question alive.
    """
    budget = _budget.get()
    if budget is None:
        return False
    with budget.lock:
        if budget.refunded or budget.used <= 0:
            return False
        budget.used -= 1
        budget.refunded = True
        return True


def note_rate_limited():
    budget = _budget.get()
    if budget is not None:
        budget.rate_limited = True


def rate_limited():
    budget = _budget.get()
    return budget is not None and budget.rate_limited


@contextmanager
def planning_window(seconds=None):
    """Let planning, including its provider fallback, use at most `seconds`
    (AURA_PLANNING_SECONDS, default 15) of the question's time.

    Running out of planning time stops the planner only; the rest of the
    question's time stays for retrieval and the answer.
    """
    budget = _budget.get()
    if budget is None:
        yield
        return
    full_deadline = budget.deadline
    window = _planning_seconds() if seconds is None else seconds
    budget.deadline = min(full_deadline, time.monotonic() + window)
    try:
        yield
    finally:
        with budget.lock:
            budget.deadline = full_deadline
            if budget.stop_kind == "time" and time.monotonic() < full_deadline:
                budget.stopped = ""
                budget.stop_kind = ""


def remaining_calls():
    """Calls left in this request, or None when unlimited."""
    budget = _budget.get()
    if budget is None or budget.limit is None:
        return None
    with budget.lock:
        return min(budget.limit - budget.used, budget.hard_limit - budget.attempts)


def calls_used():
    """Actual provider completion attempts charged to the shared request ledger."""
    budget = _budget.get()
    if budget is None:
        return 0
    with budget.lock:
        return budget.attempts


def in_chat_request():
    return _budget.get() is not None


def limited_public_request():
    budget = _budget.get()
    return budget is not None and budget.limit in (2, 3)
