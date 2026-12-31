# GET  /admin/pulse                       Campus Pulse entries that students reported or that are hidden.
# POST /admin/pulse/{kind}/{id}/{action}  hide one, or show it again. Goes on the list of admin changes.
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from api import admin_log
from api.auth import Identity
from api.routes.admin_routes import _require_admin
from pipeline.campus_pulse import reports

router = APIRouter(prefix="/admin/pulse", tags=["campus-pulse"])


@router.get("")
def list_reported(_: Identity = Depends(_require_admin)):
    return {"entries": reports.listing()}


@router.post("/{kind}/{item_id}/{action}")
def decide(
    kind: Literal["review", "issue"], item_id: int, action: Literal["hide", "show"],
    admin: Identity = Depends(_require_admin),
):
    if not reports.decide(kind, item_id, show=action == "show"):
        raise HTTPException(status_code=404, detail="That entry doesn't exist.")
    name = "Campus Pulse review" if kind == "review" else "hostel problem"
    admin_log.record(admin.erp_id, "hid" if action == "hide" else "showed", f"{name} {item_id}")
    return {"entries": reports.listing()}
