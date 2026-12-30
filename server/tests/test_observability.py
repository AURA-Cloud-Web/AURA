"""Request ids, JSON logs, rolling p95 and the optional OpenTelemetry export."""
import json
import logging
import os
from pathlib import Path
import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import observability
from api.middleware.public_api import create_public_api
from api.observability import JsonFormatter, RouteLatency, percentile, route_latency
from helpers import DEFAULT_TEST_JWT_SECRET, make_auth_headers
from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.performance import tracing
from pipeline.performance.profiling import request_trace, track
from pipeline.request_context import bind_request_id, current_request_id


@pytest.fixture(autouse=True)
def clean_latency():
    route_latency.clear()
    yield
    route_latency.clear()


@pytest.fixture
def request_lines():
    records = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(json.loads(JsonFormatter().format(record)))

    logger, handler, level = observability.request_logger, Keep(), observability.request_logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield records
    logger.removeHandler(handler)
    logger.setLevel(level)


def make_app() -> FastAPI:
    app = create_public_api()

    @app.get("/people/{erp_id}")
    def person(erp_id: str):
        with ContextThreadPoolExecutor(max_workers=1) as pool:
            return {"worker": pool.submit(current_request_id).result()}

    @app.get("/broken")
    def broken():
        raise RuntimeError("test failure")

    @app.get("/health")
    def health():
        return {"ok": True}

    return app


def test_request_line_has_the_template_and_never_the_filled_in_url(request_lines):
    response = TestClient(make_app()).get("/people/202401999?search=private-words")
    line, = request_lines
    assert (line["method"], line["route"], line["status"]) == ("GET", "/people/{erp_id}", 200)
    assert line["duration_ms"] >= 0
    assert line["request_id"] == response.headers["X-Request-ID"] == response.json()["worker"]
    assert "202401999" not in json.dumps(line) and "private-words" not in json.dumps(line)


def test_caller_request_id_is_kept_only_when_it_is_safe():
    client = TestClient(make_app())
    assert client.get("/health", headers={"X-Request-ID": "abc-12345678"}).headers["X-Request-ID"] == "abc-12345678"
    for unsafe in ("short", 'x" injected {', "a" * 200):
        assert client.get("/health", headers={"X-Request-ID": unsafe}).headers["X-Request-ID"] != unsafe


def test_unhandled_error_is_logged_as_500_and_health_checks_stay_quiet(request_lines):
    client = TestClient(make_app(), raise_server_exceptions=False)
    assert client.get("/health").status_code == 200
    assert client.get("/broken").status_code == 500
    assert [(line["route"], line["status"]) for line in request_lines] == [("/broken", 500)]
    assert route_latency.snapshot()[0]["errors"] == 1


def test_unknown_paths_do_not_grow_the_route_table(request_lines):
    client = TestClient(make_app())
    for number in range(5):
        client.get(f"/no-such-{number}")
    assert {line["route"] for line in request_lines} == {"unmatched"}
    assert route_latency.snapshot() == []


def test_rate_limited_requests_are_logged(monkeypatch, request_lines):
    monkeypatch.setenv("AURA_IP_REQUESTS_PER_MINUTE", "1")
    client = TestClient(make_app())
    client.get("/people/1")
    assert client.get("/people/1").status_code == 429
    assert request_lines[-1]["status"] == 429


def test_json_formatter_keeps_errors_on_one_line():
    try:
        raise ValueError("bad\nvalue")
    except ValueError:
        record = logging.getLogger("x").makeRecord("x", logging.ERROR, "f", 1, "failed: %s", ("one\ntwo",),
                                                   sys.exc_info(), extra={"job": object})
    text = JsonFormatter().format(record)
    assert "\n" not in text
    entry = json.loads(text)
    assert entry["message"] == "failed: one\ntwo"
    assert "ValueError" in entry["exception"]


def test_production_process_logs_json_for_app_libraries_and_uvicorn():
    code = """
import logging
logging.getLogger("uvicorn.access").addHandler(logging.StreamHandler())
from api.observability import configure_logging
configure_logging(True)
configure_logging(True)
logging.getLogger("aura.request").info("request")
logging.getLogger("uvicorn.error").info("started")
logging.getLogger("pipeline.x").warning("kept")
logging.getLogger("pipeline.x").info("dropped")
logging.getLogger("uvicorn.access").info("GET /people/1?q=private")
"""
    server = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(server), str(server / "rag")))}
    env.pop("AURA_LOG_FORMAT", None)
    env.pop("AURA_LOG_LEVEL", None)
    done = subprocess.run([sys.executable, "-c", code], cwd=server, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    lines = [json.loads(line) for line in done.stdout.splitlines()]
    assert [line["message"] for line in lines] == ["request", "started", "kept"]
    assert done.stderr == ""


def test_percentile_is_nearest_rank():
    ordered = [float(n) for n in range(1, 101)]
    assert percentile(ordered, 0.95) == 95
    assert percentile([7.0], 0.95) == 7


def test_p95_warning_needs_enough_samples_and_is_not_repeated(monkeypatch):
    monkeypatch.setenv("AURA_P95_BUDGET_MS", "100")
    now = [0.0]
    latency = RouteLatency(clock=lambda: now[0])
    warnings = [latency.record("GET", "/slow", 500, False) for _ in range(RouteLatency.MIN_SAMPLES + 5)]
    assert [index for index, stats in enumerate(warnings) if stats] == [RouteLatency.MIN_SAMPLES - 1]
    now[0] += RouteLatency.WARN_EVERY_S
    assert latency.record("GET", "/slow", 500, False)["p95_ms"] == 500
    now[0] += RouteLatency.WINDOW_S + 1
    assert latency.snapshot() == []


def test_one_slow_request_in_a_hundred_does_not_warn(monkeypatch):
    monkeypatch.setenv("AURA_P95_BUDGET_MS", "100")
    latency = RouteLatency()
    for _ in range(99):
        assert latency.record("GET", "/fast", 10, False) is None
    assert latency.record("GET", "/fast", 5000, False) is None


def test_admin_route_latency_is_for_admins(monkeypatch):
    from api.routes import admin_routes
    monkeypatch.setenv("INTERNAL_JWT_SECRET", DEFAULT_TEST_JWT_SECRET)
    monkeypatch.setattr("api.auth.get_active_admin_binding", lambda *_a, **_k: True, raising=False)
    app = FastAPI()
    app.include_router(admin_routes.router)
    app.dependency_overrides[admin_routes._require_admin] = lambda: None
    route_latency.record("GET", "/calendar/bookings", 12, False)
    body = TestClient(app).get("/admin/latency/routes").json()
    assert body["routes"][0]["p95_ms"] == 12
    app.dependency_overrides.clear()
    assert TestClient(app).get("/admin/latency/routes").status_code in (401, 403)
    student = make_auth_headers(erp_id="202401001", role="student", secret=DEFAULT_TEST_JWT_SECRET)
    assert TestClient(app).get("/admin/latency/routes", headers=student).status_code == 403


def test_no_exporter_is_loaded_without_an_endpoint():
    code = """
import sys
from fastapi.testclient import TestClient
from api.middleware.public_api import create_public_api
app = create_public_api()
app.add_api_route("/x", lambda: 1)
assert TestClient(app).get("/x").status_code == 200
assert "opentelemetry.exporter.otlp" not in sys.modules
"""
    server = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(server), str(server / "rag")))}
    for name in list(env):
        if name.startswith("OTEL_"):
            del env[name]
    done = subprocess.run([sys.executable, "-c", code], cwd=server, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


@pytest.fixture
def spans(monkeypatch):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    exporter, provider = InMemorySpanExporter(), TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "_tracer", provider.get_tracer("aura"))
    return exporter


def test_chat_stages_become_children_of_the_callers_trace(spans, request_lines):
    app = create_public_api()

    @app.get("/ask/{topic}")
    def ask(topic: str):
        with request_trace("chat") as (trace, _owner):
            with track("retrieval"), track("rerank"):
                pass
            trace.finish("completed")
        return {}

    trace_id = "0af7651916cd43dd8448eb211c80319c"
    TestClient(app).get("/ask/private-topic", headers={"traceparent": f"00-{trace_id}-b7ad6b7169203331-01"})
    by_name = {span.name: span for span in spans.get_finished_spans()}
    assert set(by_name) == {"GET /ask/{topic}", "aura.chat", "retrieval", "rerank"}
    assert {format(span.context.trace_id, "032x") for span in by_name.values()} == {trace_id}
    assert by_name["aura.chat"].parent.span_id == by_name["GET /ask/{topic}"].context.span_id
    assert by_name["retrieval"].parent.span_id == by_name["aura.chat"].context.span_id
    assert by_name["rerank"].parent.span_id == by_name["retrieval"].context.span_id
    assert all(span.start_time <= span.end_time for span in by_name.values())
    assert "private-topic" not in "".join(span.to_json() for span in by_name.values())
    assert request_lines[0]["trace_id"] == trace_id


def test_trace_reaches_worker_threads(spans):
    with tracing.server_span("GET", {}) as span, ContextThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(tracing.current_trace_id).result() == tracing.current_trace_id() is not None
        span.finish("/x", 200)


def test_an_unusable_tracing_setup_never_breaks_requests(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setattr(tracing, "_tracer", None)
    monkeypatch.setattr(tracing, "_failed", False)
    monkeypatch.setattr(tracing, "_build_provider", lambda: (_ for _ in ()).throw(ImportError("missing")))
    assert TestClient(make_app()).get("/people/1").status_code == 200
    assert tracing._failed


def test_request_id_is_per_request():
    bind_request_id("outer-request")
    client = TestClient(make_app())
    first, second = (client.get("/people/1").json()["worker"] for _ in range(2))
    assert len({first, second, "outer-request"}) == 3


def test_shutdown_sends_the_spans_still_queued(monkeypatch):
    calls = []
    monkeypatch.setattr(tracing, "flush", lambda: calls.append("flushed"))
    with TestClient(make_app()):
        assert calls == []
    assert calls == ["flushed"]


def test_json_formatter_scrubs_credentials_without_mutating_the_log_record():
    from api.error_tracking import scrub, _scrub_stack

    creds = {"password": "private words", "headers": [{"X-Api-Key": "nestedvalue"}], "count": 2}
    try:
        raise ValueError("postgresql://alice:dbpass@localhost/test?token=urlvalue")
    except ValueError:
        record = logging.getLogger("x").makeRecord(
            "x", logging.ERROR, "f", 1, 'password="%s" Authorization: Bearer authvalue', ("two words",),
            sys.exc_info(), extra={"details": creds, "client_secret": "othersecret"})
    text = JsonFormatter().format(record)
    for value in ["private words", "nestedvalue", "dbpass", "urlvalue", "two words", "authvalue", "othersecret"]:
        assert value not in text
    assert creds["password"] == "private words" and json.loads(text)["details"]["count"] == 2
    assert "short" not in scrub("pwd=short")
    assert "private" not in _scrub_stack("Cookie: a=short; b=private")


def test_queue_capacity_age_and_expiry():
    now = [10]
    queue = observability.AdmissionQueue(clock=lambda: now[0])
    first = queue.enter(1)
    assert queue.enter(1) is None
    now[0] += 2
    assert queue.snapshot() == dict(waiting=1, oldest_ms=2000, p95_ms=None, samples=0)
    queue.leave(first)
    assert queue.snapshot() == dict(waiting=0, oldest_ms=0, p95_ms=2000, samples=1)
    now[0] += 3601
    assert queue.snapshot()["p95_ms"] is None
