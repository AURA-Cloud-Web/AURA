"""Optional OpenTelemetry export of the timings AURA already collects.

Off until OTEL_EXPORTER_OTLP_ENDPOINT (or its _TRACES_ variant) is set: no
exporter, queue or thread exists before that. The SDK reads its own settings:
endpoint, headers, sampler and service name.

Spans carry route templates, stage names and outcomes only. The provider is
kept private instead of being set globally, so an instrumented library cannot
add spans that hold question text.
"""
from __future__ import annotations

import logging
import os
import time
from contextlib import contextmanager
from threading import Lock

logger = logging.getLogger(__name__)
_lock = Lock()
_provider = None
_tracer = None
_failed = False


def enabled() -> bool:
    return (bool(os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"))
            and os.getenv("OTEL_SDK_DISABLED", "").lower() != "true")


def _build_provider():
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    os.environ.setdefault("OTEL_SERVICE_NAME", "aura-backend")
    provider = TracerProvider(resource=Resource.create())
    # A small queue: spans are dropped, never blocked on, if the collector is down.
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(), max_queue_size=1024, max_export_batch_size=256))
    return provider


def get_tracer():
    global _provider, _tracer, _failed
    if _tracer is not None:
        return _tracer
    if _failed or not enabled():
        return None
    with _lock:
        if _tracer is None and not _failed:
            try:
                _provider = _build_provider()
                _tracer = _provider.get_tracer("aura")
            except Exception as exc:
                # Tracing must never take the API down with it.
                _failed = True
                logger.warning("OpenTelemetry is off: %s", type(exc).__name__)
    return _tracer


def flush() -> None:
    """Send the spans still queued; bounded, so a dead collector can't hold up a deploy."""
    if _provider is not None:
        _provider.force_flush(timeout_millis=3000)


class _Span:
    def __init__(self, span=None, method=""):
        self._span = span
        self._method = method

    def finish(self, route: str, status: int) -> None:
        if self._span is None:
            return
        self._span.update_name(f"{self._method} {route}")
        self._span.set_attribute("http.route", route)
        self._span.set_attribute("http.response.status_code", status)
        if status >= 500:
            from opentelemetry.trace import StatusCode
            self._span.set_status(StatusCode.ERROR)


@contextmanager
def server_span(method: str, headers: dict[bytes, bytes], enabled: bool = True):
    """The span for one HTTP request, continuing the caller's trace if it sent one."""
    tracer = get_tracer() if enabled else None
    if tracer is None:
        yield _Span()
        return
    from opentelemetry.trace import SpanKind
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

    carrier = {name: headers[name.encode()].decode("latin-1")
               for name in ("traceparent", "tracestate") if name.encode() in headers}
    with tracer.start_as_current_span(
        method, context=TraceContextTextMapPropagator().extract(carrier), kind=SpanKind.SERVER,
        attributes={"http.request.method": method},
        # An exception's message can quote a person's input.
        record_exception=False, set_status_on_exception=False,
    ) as span:
        yield _Span(span, method)


def current_context():
    """The active trace context, to parent spans that are exported later."""
    if _tracer is None:
        return None
    from opentelemetry.context import get_current
    return get_current()


def current_trace_id() -> str | None:
    if _tracer is None:
        return None
    from opentelemetry.trace import format_trace_id, get_current_span
    context = get_current_span().get_span_context()
    return format_trace_id(context.trace_id) if context.is_valid else None


def copy_trace_context(target) -> None:
    """Carry the active span into a worker thread's context."""
    if _tracer is None:
        return
    from opentelemetry.context import attach, get_current
    active = get_current()
    target.run(attach, active)


def export_stages(trace, status: str) -> None:
    """Turn a finished PerformanceTrace into child spans of its request."""
    tracer = get_tracer()
    if tracer is None:
        return
    try:
        from opentelemetry.trace import StatusCode, set_span_in_context

        snapshot = trace.snapshot()
        origin = time.time_ns() - int(snapshot["wall_ms"] * 1e6)

        def at(offset_ms):
            return origin + int(offset_ms * 1e6)

        attributes = {"aura.status": status}
        for name in ("first_safe_ms", "first_model_ms", "complexity"):
            if snapshot[name] is not None:
                attributes[f"aura.{name}"] = snapshot[name]
        root = tracer.start_span(f"aura.{snapshot['surface']}", context=trace.parent_context,
                                 start_time=origin, attributes=attributes)
        contexts = {None: set_span_in_context(root, trace.parent_context)}
        # A parent always has a lower id than its children.
        for stage in snapshot["spans"]:
            parent = contexts.get(stage["parent_id"], contexts[None])
            span = tracer.start_span(stage["operation"], context=parent, start_time=at(stage["start_ms"]))
            if stage["status"] != "completed":
                span.set_status(StatusCode.ERROR, stage["status"])
            contexts[stage["id"]] = set_span_in_context(span, parent)
            span.end(at(stage["end_ms"]))
        if status in {"failed", "interrupted"}:
            root.set_status(StatusCode.ERROR, status)
        root.end(at(snapshot["wall_ms"]))
    except Exception as exc:
        logger.warning("Could not export a trace: %s", type(exc).__name__)
