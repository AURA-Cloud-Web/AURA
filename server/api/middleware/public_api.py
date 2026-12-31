"""Public API configuration for both ASGI entry points."""
import hashlib
import hmac
import logging
import ipaddress
import math
import os
import time
from contextvars import ContextVar
from urllib.parse import urlsplit

import jwt
from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api import error_tracking, observability
from api.auth import ALGORITHM, INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER, get_internal_jwt_secret
from api.middleware.body_limit import RequestSizeLimit
from api.middleware.idempotency import IdempotencyKeys

# Probed every few seconds by the host, so never rate limited.
HEALTH_PATHS = {"/health", "/health/ready"}
_logging_render_probe = ContextVar("logging_render_probe", default=False)


def _include_access_record(_record: logging.LogRecord) -> bool:
    return not _logging_render_probe.get()


def is_production() -> bool:
    return any(os.getenv(name, "").lower() in {"prod", "production"} for name in ("ENV", "AURA_ENV"))


def _site_origin(value: str, production: bool) -> str:
    origin = value.strip().removesuffix("/")
    try:
        url = urlsplit(origin)
        host, port = url.hostname, url.port
    except ValueError:
        raise RuntimeError("Invalid CORS origin.") from None
    if (not host or url.scheme not in ("http", "https") or url.username is not None
            or any(c in origin for c in "*?#,\\") or any(c.isspace() for c in origin)
            or origin != f"{url.scheme}://{url.netloc}" or url.netloc.endswith(":") or port == 0):
        raise RuntimeError("Use exact CORS origins without paths, credentials or wildcards.")
    if production:
        try:
            local = ipaddress.ip_address(host).is_loopback
        except ValueError:
            local = host.rstrip(".") == "localhost" or host.rstrip(".").endswith(".localhost")
        if local or url.scheme != "https":
            raise RuntimeError("Production CORS requires non-local HTTPS origins.")
    return origin


def cors_origins() -> list[str]:
    """Keep the calendar redirect origin singular and opt into extra sites explicitly."""
    production = is_production()
    allowed = [] if production else ["http://localhost:3000", "http://127.0.0.1:3000"]
    configured = os.getenv("PROD_FRONTEND_ORIGIN", "").strip()
    if not configured and production:
        raise RuntimeError("PROD_FRONTEND_ORIGIN must be set when ENV/AURA_ENV=production.")
    if configured:
        allowed.append(_site_origin(configured, production))
    extra = os.getenv("AURA_EXTRA_CORS_ORIGINS", "").strip()
    if extra:
        allowed.extend(_site_origin(item, production) for item in extra.split(","))
    return list(dict.fromkeys(allowed))


def create_public_api(**kwargs) -> FastAPI:
    observability.configure_logging(is_production())
    error_tracking.install(is_production())
    app = FastAPI(title="AURA API", openapi_url=None if is_production() else "/openapi.json", **kwargs)
    app.add_middleware(IdempotencyKeys, identify=_verified_erp_id)
    app.add_middleware(RequestSizeLimit, identify=_verified_erp_id)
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


def _shared_count(bucket: str, minute: int) -> int | None:
    """This minute's requests of a bucket across every process, or None without Redis."""
    from pipeline import redis_client

    # Hashed, so Redis holds no account ids or addresses.
    name = hashlib.sha256(bucket.encode()).hexdigest()[:32]
    return redis_client.increment(f"aura:burst:{minute}:{name}", ttl_seconds=120)


class PeerRateLimit:
    """A bounded burst limit.

    Each process counts by itself, which is exact for one process and costs no
    network call. With AURA_SHARED_RATE_LIMIT=true the processes also share one
    count in Redis, so several servers do not each allow the full limit. If
    Redis is down, the local count still holds.
    """

    def __init__(self, app, limit):
        self.app = app
        self.limit = limit
        self.shared = os.getenv("AURA_SHARED_RATE_LIMIT", "").lower() == "true"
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
            allowed = count < self.limit
            retry_after = self.reset_at - now
            if allowed and self.shared:
                minute, elapsed = divmod(time.time(), 60)
                total = await run_in_threadpool(_shared_count, peer, int(minute))
                if total is not None and total > self.limit:
                    allowed, retry_after = False, 60 - elapsed
            if not allowed:
                retry = str(math.ceil(retry_after))
                response = JSONResponse(
                    {"code": "IP_RATE_LIMITED", "detail": "Too many requests. Please try again shortly."},
                    status_code=429, headers={"Retry-After": retry, "X-Aura-Shed-By": "backend"},
                )
                await response(scope, receive, send)
                return
            self.counts[peer] = count + 1
        await self.app(scope, receive, send)
