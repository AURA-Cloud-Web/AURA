# POST /internal/errors                     an error from the site or a browser, sent by Next.js.
# GET  /admin/errors                        what went wrong lately, newest first.
# POST /admin/errors/{fingerprint}/resolve  hide one until it happens again.
from typing import Literal

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field

from api import error_tracking
from api.auth import Identity
from api.routes.admin_routes import _require_admin
from api.routes.identity_routes import _validate_secret

router = APIRouter(tags=["errors"])


class ErrorIn(BaseModel):
    source: Literal["site", "browser"]
    kind: str = Field(..., min_length=1, max_length=200)
    message: str = Field("", max_length=2000)
    location: str = Field("", max_length=300)
    stack: str = Field("", max_length=8000)


@router.post("/internal/errors", status_code=202)
def report_error(body: ErrorIn, _: None = Depends(_validate_secret)):
    accepted = error_tracking.installed() and error_tracking.tracker.accept_post(
        body.source, body.kind, body.message, body.location, body.stack)
    return {"accepted": accepted}


@router.get("/admin/errors")
def list_errors(include_resolved: bool = False, _: Identity = Depends(_require_admin)):
    return {"collecting": error_tracking.installed(), "errors": error_tracking.recent(include_resolved)}


@router.post("/admin/errors/{fingerprint}/resolve")
def resolve_error(
    fingerprint: str = Path(..., pattern=r"^[0-9a-f]{24}$"), admin: Identity = Depends(_require_admin)
):
    error_tracking.resolve(fingerprint, admin.erp_id)
    return {"resolved": True}
