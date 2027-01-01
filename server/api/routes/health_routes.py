# Health probes — public /health; admin-only /health/detail.
import os
import re

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from api import deps
from api.auth import Identity
from api.routes.admin_routes import _require_admin

router = APIRouter(tags=["health"])


@router.get("/health")
async def health():
    # Public liveness only — no secrets or env detail.
    return {"status": "online", "service": "AURA API"}


@router.get("/health/ready")
def ready():
    """Whether this server can answer questions. Render sends no visitors to a new
    version until this says yes, and keeps the old one if it never does.

    It looks only at this process. A database or provider that is down would
    fail on the old version too, so it must not stop a deploy or cause restarts.
    """
    if deps.is_ready():
        revision = os.getenv("RENDER_GIT_COMMIT", "")
        headers = {"Cache-Control": "no-store"}
        if re.fullmatch(r"[0-9a-f]{40}", revision):
            headers["X-Aura-Revision"] = revision
        return JSONResponse({"status": "ready"}, headers=headers)
    return JSONResponse({"status": "starting"}, status_code=503, headers={"Retry-After": "10"})


@router.get("/health/detail")
async def health_detail(_identity: Identity = Depends(_require_admin)):
    return {
        "INTERNAL_JWT_SECRET": bool(os.getenv("INTERNAL_JWT_SECRET")),
        "AUTH_DB_URL": bool(os.getenv("AUTH_DB_URL")),
        "ERP_DB_HOST": bool(os.getenv("ERP_DB_HOST")),
    }
