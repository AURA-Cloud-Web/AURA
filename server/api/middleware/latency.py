# Logs per-stage timings for /chat and /chat/stream without blocking or buffering SSE.
import asyncio
import logging
import time

from fastapi import FastAPI
from starlette.types import ASGIApp, Receive, Scope, Send

from db.connection import execute
from pipeline.latency_tracker import init_tracker, reset_tracker

logger = logging.getLogger(__name__)


class LatencyLoggingMiddleware:
    """Pure ASGI middleware so /chat/stream SSE responses are never wrapped by BaseHTTPMiddleware."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") not in ("/chat", "/chat/stream"):
            await self.app(scope, receive, send)
            return

        data, token = init_tracker()
        t0 = time.time()
        try:
            await self.app(scope, receive, send)
        finally:
            total_time = time.time() - t0
            snapshot = (
                data.get("guardrail_time", 0.0),
                data.get("retrieval_time", 0.0),
                data.get("generation_time", 0.0),
                total_time,
            )
            reset_tracker(token)
            try:
                from api.metrics import STAGE_LATENCY
                STAGE_LATENCY.labels(stage="guardrail").observe(snapshot[0])
                STAGE_LATENCY.labels(stage="retrieval").observe(snapshot[1])
                STAGE_LATENCY.labels(stage="generation").observe(snapshot[2])
                STAGE_LATENCY.labels(stage="total").observe(snapshot[3])
            except Exception:
                pass

            def _write_log():
                try:
                    execute(
                        "INSERT INTO latency_logs "
                        "(guardrail_time, retrieval_time, generation_time, total_time) "
                        "VALUES (%s, %s, %s, %s)",
                        snapshot,
                    )
                except Exception as exc:
                    logger.warning("[latency_middleware] Failed to log latency: %s", exc)

            try:
                loop = asyncio.get_running_loop()
                loop.run_in_executor(None, _write_log)
            except RuntimeError:
                _write_log()


def register_latency_middleware(app: FastAPI) -> None:
    app.add_middleware(LatencyLoggingMiddleware)
