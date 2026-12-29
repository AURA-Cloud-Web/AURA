# GET  /user/devices           where the person is signed in.
# POST /user/devices/sign-out  end one of those sessions, or all but the current one.
#
# Called by the Next.js proxy (aura/lib/api/devices-proxy.ts), which says which session is asking.
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api import devices
from api.auth import Identity
from api.routes.two_factor_routes import _member

router = APIRouter(prefix="/user/devices", tags=["devices"])


class SignOutBody(BaseModel):
    current: str = Field(..., min_length=1, max_length=64)
    id: Optional[str] = Field(None, min_length=1, max_length=64)    # none means every other device


@router.get("")
def read(current: str = Query("", max_length=64), identity: Identity = Depends(_member)):
    return {"devices": devices.listing(identity.erp_id, current)}


@router.post("/sign-out")
def sign_out(body: SignOutBody, identity: Identity = Depends(_member)):
    if body.id is None:
        devices.sign_out_others(identity.erp_id, body.current)
    elif not devices.sign_out(identity.erp_id, body.id):
        raise HTTPException(status_code=404, detail="That device is already signed out.")
    return {"devices": devices.listing(identity.erp_id, body.current)}
