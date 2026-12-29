# GET /admin/features         every feature that has a switch, and who changed it last.
# PUT /admin/features/{name}  switch one on or off for everybody.
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from api import admin_log
from api.auth import Identity
from api.routes.admin_routes import _require_admin
from pipeline import feature_switches

router = APIRouter(prefix="/admin/features", tags=["features"])


class SwitchBody(BaseModel):
    on: bool


@router.get("")
def list_features(_: Identity = Depends(_require_admin)):
    return {"features": feature_switches.listing()}


@router.put("/{name}")
def switch_feature(name: str, body: SwitchBody, admin: Identity = Depends(_require_admin)):
    if name not in feature_switches.FEATURES:
        raise HTTPException(status_code=404, detail="Unknown feature.")
    feature_switches.switch(name, body.on, admin.erp_id)
    admin_log.record(admin.erp_id, "switched on" if body.on else "switched off", feature_switches.FEATURES[name].label)
    return {"features": feature_switches.listing()}
