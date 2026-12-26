"""Public API configuration for both ASGI entry points."""
import hmac
import logging
import math
import os
import time
from contextvars import ContextVar

import jwt
from fastapi import FastAPI
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api import observability
from api.auth import ALGORITHM, INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER, get_internal_jwt_secret
from api.middleware.idempotency import IdempotencyKeys

# Probed every few seconds by the host, so never rate limited.
HEALTH_PATHS = {"/health", "/health/ready"}
_logging_render_probe = ContextVar("logging_render_probe", default=False)


def _include_access_record(_record: logging.LogRecord) -> bool:
    return not _logging_render_probe.get()


def is_production() -> bool:
    return any(os.getenv(name, "").lower() in {"prod", "production"} for name in ("ENV", "AURA_ENV"))


def create_public_api(**kwargs) -> FastAPI:
    observability.configure_logging(is_production())
    app = FastAPI(title="AURA API", openapi_url=None if is_production() else "/openapi.json", **kwargs)
    app.add_middleware(IdempotencyKeys, identify=_verified_erp_id)
    limit = int(os.getenv("AURA_IP_REQUESTS_PER_MINUTE", "240" if is_production() else "0"))
    if limit > 0:
        app.add_middleware(PeerRateLimit, limit=limit)
    # Outside the limiter, so rejected requests are counted and logged too.
    app.add_middleware(observability.RequestObservability)
    if os.getenv("RENDER") == "true":
        app.add_middleware(RenderHealthAccessLog)
    return app


class RenderHealthAccessLog:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        logging.getLogger("uvicorn.access").addFilter(_include_access_record)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] == "GET" and scope["path"] in HEALTH_PATHS:
            headers = dict(scope["headers"])
            # Public requests (including the cron) pass through Render's proxy.
            if b"rndr-id" not in headers and headers.get(b"user-agent", b"").startswith(b"kube-probe/"):
                async def send_probe_response(message: Message) -> None:
                    if message["type"] == "http.response.start" and message["status"] == 200:
                        # Uvicorn writes the access entry while sending the response start.
                        token = _logging_render_probe.set(True)
                        try:
                            await send(message)
                        finally:
                            _logging_render_probe.reset(token)
                    else:
                        await send(message)

                await self.app(scope, receive, send_probe_response)
                return
        await self.app(scope, receive, send)


def _verified_erp_id(token: str):
    secret = get_internal_jwt_secret()
    if not secret:
        return None
    try:
        claims = jwt.decode(token, secret, algorithms=[ALGORITHM], audience=INTERNAL_JWT_AUDIENCE,
                            issuer=INTERNAL_JWT_ISSUER, options={"require": ["exp"]})
    except jwt.InvalidTokenError:
        return None
    erp_id = claims.get("erpId")
    return erp_id if isinstance(erp_id, str) and 0 < len(erp_id) <= 64 else None


def _bucket(scope):
    """Rate-limit bucket for a request, or None when it is exempt.

    Every request reaches the backend from the frontend server through the
    host's proxy, so the ASGI peer is shared by all users. Signed requests are
    limited per verified identity instead. The frontend's sign-in identity
    lookups carry the resolve secret and are exempt.
    """
    headers = dict(scope.get("headers") or [])
    resolve_secret = os.getenv("INTERNAL_RESOLVE_SECRET", "").encode()
    supplied = headers.get(b"x-internal-secret")
    if resolve_secret and supplied and hmac.compare_digest(supplied, resolve_secret):
        return None
    authorization = headers.get(b"authorization", b"").decode("latin-1")
    if authorization[:7].lower() == "bearer ":
        erp_id = _verified_erp_id(authorization[7:].strip())
        if erp_id:
            return "id:" + erp_id
    # Unsigned requests use the ASGI server's trusted peer. Client-supplied
    # forwarding headers must not create extra buckets.
    return "peer:" + (scope.get("client") or ("unknown",))[0]


class PeerRateLimit:
    """A bounded, process-local burst limit for the single-worker launch server."""

    def __init__(self, app, limit):
        self.app = app
        self.limit = limit
        self.reset_at = 0.0
        self.counts = {}

    async def __call__(self, scope, receive, send):
        peer = _bucket(scope) if scope["type"] == "http" and scope["path"] not in HEALTH_PATHS else None
        if peer is not None:
            now = time.monotonic()
            if now >= self.reset_at:
                self.counts.clear()
                self.reset_at = now + 60
            if peer not in self.counts and len(self.counts) >= 8192:
                peer = "overflow"
            count = self.counts.get(peer, 0)
            if count >= self.limit:
                retry = str(math.ceil(self.reset_at - now))
                response = JSONResponse(
                    {"code": "IP_RATE_LIMITED", "detail": "Too many requests. Please try again shortly."},
                    status_code=429, headers={"Retry-After": retry, "X-Aura-Shed-By": "backend"},
                )
                await response(scope, receive, send)
                return
            self.counts[peer] = count + 1
        await self.app(scope, receive, send)
