"""One shared completion budget and monotonic deadline per chat request."""
from pipeline.campus_pulse import unified_planning
import math
import os
import time
from concurrent.futures import Future, TimeoutError as FutureTimeout
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Event, Lock

from pipeline.performance.contracts import TokenUsage


class ModelBudgetExceeded(RuntimeError):
    pass


class OptionalWorkUnavailable(ModelBudgetExceeded):
    pass


class CostBudgetExceeded(OptionalWorkUnavailable):
    pass


@dataclass(frozen=True)
class CostLimit:
    currency: str
    amount: float

    @classmethod
    def from_env(cls):
        raw = os.getenv("AURA_RESOURCE_COST_LIMIT")
        if raw is None or raw == "":
            return None
        currency = os.getenv("AURA_RESOURCE_COST_CURRENCY", "")
        try:
            amount = float(raw)
        except ValueError:
            amount = math.nan
        if len(currency) != 3 or not currency.isascii() or not currency.isalpha() or not currency.isupper():
            raise ValueError("AURA_RESOURCE_COST_CURRENCY must be a three-letter currency code.")
        if not math.isfinite(amount) or amount < 0:
            raise ValueError("AURA_RESOURCE_COST_LIMIT must be a finite nonnegative number.")
        return cls(currency, amount)


def _limit(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


@dataclass(frozen=True)
class ResourceLimits:
    logical_calls: int = 6
    provider_attempts: int = 6
    input_tokens: int = 196608
    output_tokens: int = 65536
    total_tokens: int = 262144
    retrieval_operations: int = 48
    embedding_operations: int = 32
    reranking_operations: int = 16
    active_attempts: int = 4
    cost: CostLimit | None = None

    @classmethod
    def from_env(cls):
        limits = {
            name: _limit(f"AURA_RESOURCE_{name.upper()}", field.default)
            for name, field in cls.__dataclass_fields__.items()
            if isinstance(field.default, int)
        }
        return cls(**limits, cost=CostLimit.from_env())


BUSY_MESSAGE = "Lots of students are using AURA right now ☀️ Please try again in about a minute."
TIME_LIMIT_MESSAGE = "The request reached its time limit. Please try one question at a time."
CALL_LIMIT_MESSAGE = "Model-call budget exhausted. Please try one question at a time."


@dataclass
class _Budget:
    limit: int | None
    deadline: float
    cancelled: Event | None = None
    resources: ResourceLimits = field(default_factory=ResourceLimits)
    logical_calls: int = 0
    reserved_input: int = 0
    reserved_output: int = 0
    reserved_cost: float = 0.0
    charged_cost: float = 0.0
    estimated_input: int = 0  # Retained when usage is unknown.
    estimated_output: int = 0
    actual_input: int = 0
    actual_output: int = 0
    cached_input: int | None = None
    known_input_attempts: int = 0
    known_output_attempts: int = 0
    unknown_input_attempts: int = 0
    unknown_output_attempts: int = 0
    active_attempts: int = 0
    operations: dict[str, int] = field(default_factory=dict)
    query_embeddings: dict[tuple, Future] = field(default_factory=dict)

    attempts: int = 0  # Never refunded, even when a provider rejected an attempt.
    used: int = 0
    refunded: bool = False
    rotated_keys: set[str] = field(default_factory=set)
    rate_limited: bool = False
    lock: Lock = field(default_factory=Lock)

    @property
    def hard_limit(self):
        # A refused key did no work, so moving past it may not use up the question's
        # attempts. Each key counts once, which bounds this by the size of the pool.
        return self.resources.provider_attempts + len(self.rotated_keys)


_budget = ContextVar("aura_model_call_budget", default=None)
_answer_reserve = ContextVar("aura_answer_reserve", default=0)
_planning_deadline = ContextVar("aura_planning_deadline", default=None)
_rotation_depth = ContextVar("aura_rotation_depth", default=0)
CHAT_DEADLINE_SECONDS = float(os.getenv("AURA_CHAT_DEADLINE_SECONDS", "55"))


def _planning_seconds():
    try:
        return float(os.getenv("AURA_PLANNING_SECONDS") or 15)
    except ValueError:
        return 15.0


def budget_context(context):
    context.run(_budget.set, _budget.get())
    context.run(_answer_reserve.set, _answer_reserve.get())
    context.run(_planning_deadline.set, _planning_deadline.get())


def chat_call_limit():
    # Unified planning reserves a smaller initial window; other graph lanes
    # share the same six-call request ceiling.
    return 3 if unified_planning() else 6


@contextmanager
def model_call_budget(limit, deadline=None, cancelled=None, *, resources=None):
    if _budget.get() is not None:
        yield
        return
    resources = resources or ResourceLimits.from_env()
    bounded_limit = min(resources.provider_attempts, limit) if limit is not None else resources.provider_attempts
    expiry = deadline if deadline is not None else time.monotonic() + CHAT_DEADLINE_SECONDS
    token = _budget.set(_Budget(bounded_limit, expiry, cancelled, resources))
    try:
        yield
    finally:
        _budget.reset(token)


def allow_tool_workflow():
    budget = _budget.get()
    if budget is not None:
        with budget.lock:
            if budget.limit in (2, 3):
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
    window = _planning_deadline.get()
    deadline = min(budget.deadline, window) if window is not None else budget.deadline
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ModelBudgetExceeded(BUSY_MESSAGE if budget.rate_limited else TIME_LIMIT_MESSAGE)
    return remaining


def _charge_attempt(budget):
    available = min(budget.hard_limit - budget.attempts, budget.limit - budget.used)
    if available <= _answer_reserve.get():
        if _answer_reserve.get():
            raise ModelBudgetExceeded(CALL_LIMIT_MESSAGE)
        raise ModelBudgetExceeded(BUSY_MESSAGE if budget.rate_limited else CALL_LIMIT_MESSAGE)
    budget.attempts += 1
    budget.used += 1


def consume_call():
    budget = _budget.get()
    if budget is None:
        return None
    with budget.lock:
        seconds = remaining_seconds()
        _charge_attempt(budget)
        return seconds


def _charge_logical():
    budget = _budget.get()
    if budget is not None:
        with budget.lock:
            remaining_seconds()
            if budget.logical_calls >= budget.resources.logical_calls - _answer_reserve.get():
                raise ModelBudgetExceeded(CALL_LIMIT_MESSAGE)
            budget.logical_calls += 1


@contextmanager
def logical_call():
    _charge_logical()
    token = _rotation_depth.set(_rotation_depth.get() + 1)
    try:
        yield
    finally:
        _rotation_depth.reset(token)


def charge_direct_call():
    if not _rotation_depth.get():
        _charge_logical()


@dataclass
class AttemptReservation:
    budget: _Budget
    input_tokens: int
    output_tokens: int
    seconds: float
    cost: float = 0.0
    settled: bool = False

    def settle(self, usage=TokenUsage(), *, rejected=False, actual_cost=None):
        with self.budget.lock:
            if self.settled:
                return
            self.settled = True
            budget = self.budget
            budget.active_attempts -= 1
            budget.reserved_input -= self.input_tokens
            budget.reserved_output -= self.output_tokens
            budget.reserved_cost -= self.cost
            if not rejected and budget.resources.cost is not None:
                budget.charged_cost += self.cost if actual_cost is None else actual_cost
            if rejected:
                return
            if usage.input_tokens is None:
                budget.unknown_input_attempts += 1
                budget.estimated_input += self.input_tokens
            else:
                budget.actual_input += usage.input_tokens
                budget.known_input_attempts += 1
            if usage.output_tokens is None:
                budget.unknown_output_attempts += 1
                budget.estimated_output += self.output_tokens
            else:
                budget.actual_output += usage.output_tokens
                budget.known_output_attempts += 1
            if usage.cached_input_tokens is not None:
                budget.cached_input = (budget.cached_input or 0) + usage.cached_input_tokens


def reserve_attempt(
    input_tokens: int, output_tokens: int, *, cost: float | None = None, currency: str | None = None,
) -> AttemptReservation | None:
    budget = _budget.get()
    if budget is None:
        return None
    with budget.lock:
        remaining = remaining_seconds()
        limits = budget.resources
        inputs = budget.reserved_input + budget.actual_input + budget.estimated_input + input_tokens
        outputs = budget.reserved_output + budget.actual_output + budget.estimated_output + output_tokens
        if inputs > limits.input_tokens or outputs > limits.output_tokens or inputs + outputs > limits.total_tokens:
            raise OptionalWorkUnavailable("The request reached its token budget.")
        if budget.active_attempts >= limits.active_attempts:
            raise OptionalWorkUnavailable(BUSY_MESSAGE)
        reserved_cost = 0.0
        if limits.cost is not None:
            if cost is None or not math.isfinite(cost) or cost < 0 or currency != limits.cost.currency:
                raise CostBudgetExceeded("The provider must have pricing in the request budget currency.")
            if budget.charged_cost + budget.reserved_cost + cost > limits.cost.amount:
                raise CostBudgetExceeded("The request reached its inference cost budget.")
            reserved_cost = cost
        _charge_attempt(budget)
        budget.reserved_input += input_tokens
        budget.reserved_output += output_tokens
        budget.active_attempts += 1
        budget.reserved_cost += reserved_cost
        return AttemptReservation(budget, input_tokens, output_tokens, remaining, reserved_cost)


def charge_operation(operation: str) -> None:
    budget = _budget.get()
    if budget is None:
        return
    with budget.lock:
        remaining_seconds()
        count = budget.operations.get(operation, 0)
        if count >= getattr(budget.resources, f"{operation}_operations"):
            raise OptionalWorkUnavailable(f"The request reached its {operation} budget.")
        budget.operations[operation] = count + 1


def budget_snapshot():
    budget = _budget.get()
    if budget is None:
        return None
    with budget.lock:
        return {
            "logical_calls": budget.logical_calls,
            "provider_attempts": budget.attempts,
            "input_tokens": budget.actual_input if budget.known_input_attempts else None,
            "output_tokens": budget.actual_output if budget.known_output_attempts else None,
            "cached_input_tokens": budget.cached_input,
            "unknown_input_attempts": budget.unknown_input_attempts,
            "unknown_output_attempts": budget.unknown_output_attempts,
            "estimated_unknown_input": budget.estimated_input,
            "estimated_unknown_output": budget.estimated_output,
            "reserved_input": budget.reserved_input,
            "reserved_output": budget.reserved_output,
            "cost_currency": budget.resources.cost.currency if budget.resources.cost else None,
            "charged_cost": budget.charged_cost if budget.resources.cost else None,
            "reserved_cost": budget.reserved_cost if budget.resources.cost else None,
            "operations": dict(budget.operations),
        }


def refund_call():
    """Give back one rejected call (429, 413 or a model failover on 503).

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


def credit_key_rotation(key_fingerprint):
    """Give back the attempt spent on a key its provider refused, when another key
    for the same provider takes over. Once per key and question."""
    budget = _budget.get()
    if budget is None:
        return False
    with budget.lock:
        if key_fingerprint in budget.rotated_keys or budget.used <= 0:
            return False
        budget.used -= 1
        budget.rotated_keys.add(key_fingerprint)
        return True


def note_rate_limited():
    budget = _budget.get()
    if budget is not None:
        with budget.lock:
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
    parent = _planning_deadline.get()
    window = _planning_seconds() if seconds is None else seconds
    expiry = min(parent if parent is not None else budget.deadline, time.monotonic() + window)
    token = _planning_deadline.set(expiry)
    try:
        yield
    finally:
        _planning_deadline.reset(token)


def remaining_calls():
    """Calls left in this request, or None when unlimited."""
    budget = _budget.get()
    if budget is None or budget.limit is None:
        return None
    with budget.lock:
        return max(0, min(budget.limit - budget.used, budget.hard_limit - budget.attempts) - _answer_reserve.get())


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


@contextmanager
def reserve_answer_call():
    """Leave one provider attempt available to the final answer."""
    token = _answer_reserve.set(1)
    try:
        yield
    finally:
        _answer_reserve.reset(token)


def wait_within_budget(delay):
    budget = _budget.get()
    if budget is not None and budget.cancelled is not None:
        budget.cancelled.wait(delay)
    else:
        time.sleep(delay)
    remaining_seconds()


def reuse_query_embedding(key, compute):
    """Coalesce exact embedding work inside a single request."""
    budget = _budget.get()
    if budget is None:
        return compute()
    remaining_seconds()
    with budget.lock:
        pending = budget.query_embeddings.get(key)
        if pending is None and len(budget.query_embeddings) < budget.resources.embedding_operations:
            pending = budget.query_embeddings[key] = Future()
            leader = True
        else:
            leader = False
    if pending is None:
        return compute()
    if not leader:
        from pipeline.query_diagnostics import record_degraded
        record_degraded("performance.query_embedding_reused")
        while not pending.done():
            try:
                pending.result(timeout=min(0.05, remaining_seconds()))
            except FutureTimeout:
                continue
        remaining_seconds()
        values = pending.result()
        return list(values) if values is not None else None
    try:
        vector = compute()
        pending.set_result(tuple(vector) if vector is not None else None)
    except BaseException as exc:
        pending.set_exception(exc)
        with budget.lock:
            budget.query_embeddings.pop(key, None)
        raise
    if vector is None:
        with budget.lock:
            budget.query_embeddings.pop(key, None)
    return vector
