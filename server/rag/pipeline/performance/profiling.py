"""Monotonic request traces. A trace only retains bounded, content-free data."""
from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from functools import wraps
from threading import Lock
from time import monotonic

from . import tracing
from .contracts import InferenceTask, TaskType

logger = logging.getLogger(__name__)
_current = ContextVar("aura_performance_trace", default=None)
_parent = ContextVar("aura_performance_parent", default=None)
_task = ContextVar("aura_inference_task", default=None)


@dataclass(frozen=True)
class Span:
    id: int
    parent_id: int | None
    operation: str
    start_ms: float
    end_ms: float
    status: str


class PerformanceTrace:
    def __init__(self, surface: str):
        self.surface = surface
        self.parent_context = tracing.current_context()
        self.started = monotonic()
        self.first_safe_ms: float | None = None
        self.first_model_ms: float | None = None
        self.complexity: int | None = None
        self.resources: dict | None = None
        self._lock = Lock()
        self._next_id = 0
        self._spans: list[Span] = []
        self._finished = False

    def elapsed_ms(self):
        return (monotonic() - self.started) * 1000

    def mark_safe(self):
        with self._lock:
            if self.first_safe_ms is None:
                self.first_safe_ms = self.elapsed_ms()
                _observe("first_safe_content", self.first_safe_ms)

    def mark_model(self):
        with self._lock:
            if self.first_model_ms is None:
                self.first_model_ms = self.elapsed_ms()
                _observe("first_model_token", self.first_model_ms)

    def finish(self, status="completed"):
        with self._lock:
            if self._finished:
                return
            self._finished = True
        _observe("request_wall", self.elapsed_ms())
        tracing.export_stages(self, status)
        if os.getenv("AURA_PERFORMANCE_TRACE_LOG") == "true":
            from pipeline.model_call_budget import budget_snapshot
            logger.info("aura_performance %s", {
                **self.snapshot(), "status": status, "resources": budget_snapshot() or self.resources,
            })

    def snapshot(self):
        """Timeline offsets preserve overlap and uninstrumented wall time."""
        with self._lock:
            return {
                "surface": self.surface,
                "wall_ms": self.elapsed_ms(),
                "first_safe_ms": self.first_safe_ms,
                "first_model_ms": self.first_model_ms,
                "complexity": self.complexity,
                "spans": [asdict(span) for span in sorted(self._spans, key=lambda span: span.id)],
            }


def _observe(operation, elapsed_ms):
    try:
        from api.metrics import RAG_STAGE_LATENCY
        RAG_STAGE_LATENCY.labels(stage=operation).observe(elapsed_ms / 1000)
    except Exception:
        pass


def current_trace() -> PerformanceTrace | None:
    return _current.get()


def current_task() -> InferenceTask | None:
    task = _task.get()
    trace = _current.get()
    if task is None or trace is None or trace.complexity is None:
        return task
    if task.kind in {TaskType.GENERATION, TaskType.PLANNING, TaskType.UNDERSTANDING}:
        return replace(task, complexity=trace.complexity)
    return task


def copy_performance_context(context):
    for var in (_current, _parent, _task):
        context.run(var.set, var.get())


@contextmanager
def request_trace(surface):
    existing = _current.get()
    if existing is not None:
        yield existing, False
        return
    trace = PerformanceTrace(surface)
    token = _current.set(trace)
    try:
        yield trace, True
    finally:
        _current.reset(token)


@contextmanager
def track(operation):
    trace = _current.get()
    if trace is None:
        yield
        return
    with trace._lock:
        trace._next_id += 1
        span_id = trace._next_id
    parent_id = _parent.get()
    token = _parent.set(span_id)
    started = trace.elapsed_ms()
    status = "completed"
    try:
        yield
    except BaseException:
        status = "interrupted"
        raise
    finally:
        finished = trace.elapsed_ms()
        _parent.reset(token)
        with trace._lock:
            if span_id <= 256:
                trace._spans.append(Span(span_id, parent_id, operation, started, finished, status))
        _observe(operation, finished - started)


def profiled(operation, task=None):
    def decorate(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            token = _task.set(task) if task is not None else None
            try:
                with track(operation):
                    return fn(*args, **kwargs)
            finally:
                if token is not None:
                    _task.reset(token)
        return wrapper
    return decorate


def profile_graph(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        from pipeline.model_call_budget import chat_call_limit, model_call_budget

        with request_trace("graph") as (trace, owner), model_call_budget(chat_call_limit()):
            status = "interrupted"
            try:
                result = fn(*args, **kwargs)
                if owner and isinstance(result, dict) and result.get("answer"):
                    trace.mark_safe()
                status = result.get("status", "completed") if isinstance(result, dict) else "completed"
                return result
            finally:
                if owner:
                    trace.finish(status)
    return wrapper


def profile_http(surface):
    """Keep the HTTP timer open through SSE body delivery."""
    def decorate(fn):
        @wraps(fn)
        async def wrapper(*args, **kwargs):
            with request_trace(surface) as (trace, owner):
                try:
                    result = await fn(*args, **kwargs)
                except BaseException:
                    if owner:
                        trace.finish("interrupted")
                    raise
                iterator = getattr(result, "body_iterator", None)
                if not owner:
                    return result
                if iterator is None:
                    if isinstance(result, dict) and result.get("answer"):
                        trace.mark_safe()
                    failed = getattr(result, "status_code", 200) >= 400
                    status = result.get("status", "completed") if isinstance(result, dict) else "completed"
                    trace.finish("failed" if failed else status)
                    return result

                async def advance(iterator):
                    token = _current.set(trace)
                    try:
                        return await anext(iterator)
                    finally:
                        _current.reset(token)

                async def measured():
                    status = "interrupted"
                    try:
                        while True:
                            try:
                                event = await advance(iterator)
                            except StopAsyncIteration:
                                if status == "interrupted":
                                    status = "completed"
                                break
                            if isinstance(event, str):
                                if event.startswith('data: {"type": "text-delta",'):
                                    trace.mark_safe()
                                elif event.startswith('data: {"type": "error",'):
                                    status = "failed"
                            yield event
                    finally:
                        try:
                            await iterator.aclose()
                        finally:
                            trace.finish(status)

                result.body_iterator = measured()
                return result
        return wrapper
    return decorate
