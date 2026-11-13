"""Request-local cap on actual chat-completion attempts (not embedding/rerank calls)."""
from contextlib import contextmanager
from contextvars import ContextVar

_budget = ContextVar('aura_model_call_budget', default=None)


@contextmanager
def model_call_budget(limit):
    token = _budget.set({'limit': limit, 'used': 0})
    try:
        yield
    finally:
        _budget.reset(token)


def allow_tool_workflow():
    budget = _budget.get()
    if budget is not None:
        budget['limit'] = None


def consume_call():
    budget = _budget.get()
    if budget is None or budget['limit'] is None:
        return
    if budget['used'] >= budget['limit']:
        raise RuntimeError('Public RAG model-call budget exhausted')
    budget['used'] += 1


def limited_public_request():
    budget = _budget.get()
    return budget is not None and budget['limit'] is not None
