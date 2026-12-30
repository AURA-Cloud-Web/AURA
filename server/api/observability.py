"""Request ids, structured logs and rolling p95 for both ASGI entry points.

Nothing here records what a person asked or who they are: a request line holds
the route template, never the filled-in path or the query string.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import sys
import time
import uuid
from collections import deque
from threading import Lock

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api import error_tracking
from api.log_redaction import redact_fields
from pipeline.performance import tracing
from pipeline.request_context import bind_request_id, current_request_id

request_logger = logging.getLogger("aura.request")
_STANDARD_FIELDS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "color_message"}
_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{8,128}\Z")


class JsonFormatter(logging.Formatter):
    """One JSON object per line, so a host's log search can filter on fields."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        request_id = current_request_id()
        if request_id:
            entry["request_id"] = request_id
        trace_id = tracing.current_trace_id()
        if trace_id:
            entry["trace_id"] = trace_id
        for key, value in vars(record).items():
            if key not in _STANDARD_FIELDS and key not in entry and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        if record.stack_info:
            entry["stack"] = self.formatStack(record.stack_info)
        return json.dumps(redact_fields(entry), ensure_ascii=False)


def json_logs_enabled(production: bool) -> bool:
    chosen = os.getenv("AURA_LOG_FORMAT", "").strip().lower()
    return chosen == "json" if chosen else production


def configure_logging(production: bool) -> None:
    """Send every logger, uvicorn's included, through one JSON handler.

    Other libraries stay at WARNING unless AURA_LOG_LEVEL says otherwise, which
    is what reached the log before. Repeated calls replace the same handler.
    """
    if not json_logs_enabled(production):
        return
    root = logging.getLogger()
    for handler in list(root.handlers):
        if isinstance(handler.formatter, JsonFormatter):
            root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    level = os.getenv("AURA_LOG_LEVEL", "WARNING").strip().upper()
    root.setLevel(level if level in logging.getLevelNamesMapping() else "WARNING")
    for name in ("uvicorn", "uvicorn.error", "aura.request", "aura.startup"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
        logger.setLevel(logging.INFO)
    # aura.request replaces uvicorn's access line, which repeats the full URL
    # and with it any id or search text in the query string.
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False


def percentile(ordered: list[float], fraction: float) -> float:
    """Nearest-rank percentile of a sorted, non-empty list."""
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


class RouteLatency:
    """The last SAMPLES durations of each route in this process, up to WINDOW_S old."""

    WINDOW_S = 3600
    SAMPLES = 200
    MIN_SAMPLES = 20
    WARN_EVERY_S = 600

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._lock = Lock()
        self._routes: dict[tuple[str, str], deque] = {}
        self._warned: dict[tuple[str, str], float] = {}

    @staticmethod
    def budget_ms(path: str) -> float:
        name, default = (("AURA_CHAT_P95_BUDGET_MS", 30_000) if path.startswith("/chat")
                         else ("AURA_P95_BUDGET_MS", 3_000))
        try:
            return float(os.getenv(name, default))
        except ValueError:
            return float(default)

    def record(self, method: str, path: str, duration_ms: float, failed: bool) -> dict | None:
        """Store one request. Returns the route's stats when a warning is due."""
        key = (method, path)
        now = self._clock()
        with self._lock:
            samples = self._routes.setdefault(key, deque(maxlen=self.SAMPLES))
            samples.append((now, duration_ms, failed))
            budget = self.budget_ms(path)
            # Only a slow request can push p95 over the budget, so a fast one
            # never pays for the sort.
            if budget <= 0 or duration_ms <= budget or now < self._warned.get(key, -math.inf) + self.WARN_EVERY_S:
                return None
            stats = self._stats(key, now)
            if stats is None or stats["count"] < self.MIN_SAMPLES or stats["p95_ms"] <= budget:
                return None
            self._warned[key] = now
            return stats

    def _stats(self, key, now) -> dict | None:
        recent = [sample for sample in self._routes[key] if now - sample[0] <= self.WINDOW_S]
        if not recent:
            return None
        durations = sorted(sample[1] for sample in recent)
        return {
            "method": key[0], "route": key[1], "count": len(durations),
            "p50_ms": round(percentile(durations, 0.50), 1),
            "p95_ms": round(percentile(durations, 0.95), 1),
            "max_ms": round(durations[-1], 1),
            "errors": sum(sample[2] for sample in recent),
            "budget_ms": self.budget_ms(key[1]),
        }

    def snapshot(self) -> list[dict]:
        now = self._clock()
        with self._lock:
            rows = [self._stats(key, now) for key in self._routes]
        return sorted((row for row in rows if row), key=lambda row: -row["p95_ms"])

    def clear(self) -> None:
        with self._lock:
            self._routes.clear()
            self._warned.clear()


class AdmissionQueue:
    """One worker's waiting requests and last 200 completed waits. No identifiers."""
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = Lock()
        self._waiting = {}
        self._samples = deque(maxlen=RouteLatency.SAMPLES)

    def enter(self, limit):
        with self._lock:
            if len(self._waiting) >= limit:
                return None
            ticket = object()
            self._waiting[ticket] = self._clock()
            return ticket

    def leave(self, ticket):
        with self._lock:
            started = self._waiting.pop(ticket)
            now = self._clock()
            self._samples.append((now, (now - started) * 1000))

    def snapshot(self):
        with self._lock:
            now = self._clock()
            oldest = min(self._waiting.values(), default=now)
            waits = sorted(ms for end, ms in self._samples if now - end <= RouteLatency.WINDOW_S)
            return {
                "waiting": len(self._waiting),
                "oldest_ms": round((now - oldest) * 1000),
                "p95_ms": round(percentile(waits, 0.95)) if waits else None,
                "samples": len(waits),
            }


chat_admission = AdmissionQueue()
route_latency = RouteLatency()


def _request_id(headers: dict[bytes, bytes]) -> str:
    supplied = headers.get(b"x-request-id", b"").decode("latin-1")
    return supplied if _REQUEST_ID.match(supplied) else uuid.uuid4().hex


class RequestObservability:
    """Pure ASGI, so server-sent events are never buffered."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, self._flush_before_shutdown(send))
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        request_id = _request_id(headers)
        # Each request runs in its own context, so nothing needs resetting. The
        # id must outlive this call: uvicorn logs an unhandled error after it.
        bind_request_id(request_id)
        method = scope["method"]
        quiet = scope["path"] == "/metrics" or scope["path"].startswith("/health")
        status = 500
        started = time.perf_counter()

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        with tracing.server_span(method, headers, enabled=not quiet) as span:
            try:
                await self.app(scope, receive, send_with_id)
            finally:
                duration_ms = (time.perf_counter() - started) * 1000
                route = getattr(scope.get("route"), "path", "unmatched")
                span.finish(route, status)
                if not (quiet and status < 400):
                    self._report(method, route, status, duration_ms)

    @staticmethod
    def _flush_before_shutdown(send: Send) -> Send:
        async def flush_then_send(message: Message) -> None:
            if message["type"] == "lifespan.shutdown.complete":
                # Uvicorn ends the process by signal, which skips atexit hooks.
                await run_in_threadpool(tracing.flush)
                await run_in_threadpool(error_tracking.tracker.write)
            await send(message)
        return flush_then_send

    @staticmethod
    def _report(method: str, route: str, status: int, duration_ms: float) -> None:
        request_logger.info("%s %s %s", method, route, status, extra={
            "method": method, "route": route, "status": status, "duration_ms": round(duration_ms, 1),
        })
        if route == "unmatched":
            return
        slow = route_latency.record(method, route, duration_ms, status >= 500)
        if slow:
            request_logger.warning("p95 over budget: %s %s", method, route, extra=slow)
