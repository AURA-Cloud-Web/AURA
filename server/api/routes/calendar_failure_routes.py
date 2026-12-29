# GET  /admin/calendar-failures               classes that could not be put in someone's Google Calendar.
# POST /admin/calendar-failures/{id}/retry    hand one back to the retry queue.
# POST /admin/calendar-failures/{id}/dismiss  take one off the list for good.
from fastapi import APIRouter, Depends, HTTPException, Path

from api.auth import Identity
from api.routes.admin_routes import _require_admin
from pipeline.google_calendar import failed_syncs

router = APIRouter(prefix="/admin/calendar-failures", tags=["admin"])

_FailureId = Path(..., ge=1, le=2**63 - 1)


@router.get("")
def list_failures(_: Identity = Depends(_require_admin)):
    return failed_syncs.list_failed()


@router.post("/{failure_id}/retry")
def retry_failure(failure_id: int = _FailureId, _: Identity = Depends(_require_admin)):
    if not failed_syncs.retry_failed(failure_id):
        raise HTTPException(status_code=404, detail="This one is already off the list.")
    return {"queued": True}


@router.post("/{failure_id}/dismiss")
def dismiss_failure(failure_id: int = _FailureId, _: Identity = Depends(_require_admin)):
    if not failed_syncs.dismiss_failed(failure_id):
        raise HTTPException(status_code=404, detail="This one is already off the list.")
    return {"dismissed": True}
