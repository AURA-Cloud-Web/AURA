# Health probes — public /health; admin-only /health/detail.
import os

from fastapi import APIRouter, Depends

from api.auth import Identity
from api.routes.admin_routes import _require_admin

router = APIRouter(tags=["health"])


@router.get("/health")
async def health():
    # Public liveness only — no secrets or env detail.
    return {"status": "online", "service": "AURA API"}


@router.get("/health/detail")
async def health_detail(_identity: Identity = Depends(_require_admin)):
    return {
        "INTERNAL_JWT_SECRET": bool(os.getenv("INTERNAL_JWT_SECRET")),
        "AUTH_DB_URL": bool(os.getenv("AUTH_DB_URL")),
        "ERP_DB_HOST": bool(os.getenv("ERP_DB_HOST")),
    }
