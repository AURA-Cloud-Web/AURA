"""Public API configuration for both ASGI entry points."""
import math
import os
import time

from fastapi import FastAPI
from starlette.responses import JSONResponse


def is_production() -> bool:
    return any(os.getenv(name, "").lower() in {"prod", "production"} for name in ("ENV", "AURA_ENV"))


def create_public_api(**kwargs) -> FastAPI:
    app = FastAPI(title="AURA API", openapi_url=None if is_production() else "/openapi.json", **kwargs)
    limit = int(os.getenv("AURA_IP_REQUESTS_PER_MINUTE", "240" if is_production() else "0"))
    if limit > 0:
        app.add_middleware(PeerRateLimit, limit=limit)
    return app


class PeerRateLimit:
    """A bounded, process-local burst limit for the single-worker launch server."""

    def __init__(self, app, limit):
        self.app = app
        self.limit = limit
        self.reset_at = 0.0
        self.counts = {}

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] != "/health":
            # Use the ASGI server's trusted peer. Client-supplied forwarding
            # headers must not create extra buckets.
            peer = (scope.get("client") or ("unknown",))[0]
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
