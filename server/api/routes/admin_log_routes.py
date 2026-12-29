# GET /admin/changes  what admins changed, newest first, and whether the record was tampered with.
from typing import Optional

from fastapi import APIRouter, Depends, Query

from api import admin_log
from api.auth import Identity
from api.routes.admin_routes import _require_admin

router = APIRouter(prefix="/admin/changes", tags=["admin"])


@router.get("")
def list_changes(
    before: Optional[int] = Query(None, ge=1), limit: int = Query(30, ge=1, le=100),
    _: Identity = Depends(_require_admin),
):
    return {"changes": admin_log.recent(before, limit), "check": admin_log.check()}
