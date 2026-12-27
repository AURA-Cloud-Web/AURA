# GET  /user/two-factor           whether the person uses an authenticator app.
# POST /user/two-factor/setup     a new secret to add to the app; nothing changes yet.
# POST /user/two-factor/enable    a first code from the app turns it on, returns recovery codes.
# POST /user/two-factor/verify    the second step of signing in.
# POST /user/two-factor/disable   needs a code, so an unlocked laptop is not enough.
#
# Called by the Next.js proxy (aura/lib/api/two-factor-proxy.ts).
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api import two_factor
from api.auth import Identity, require_identity
from pipeline.user_llm_keys import VaultNotConfigured

router = APIRouter(prefix="/user/two-factor", tags=["two-factor"])


class CodeBody(BaseModel):
    code: str = Field(..., min_length=6, max_length=32)


def _member(identity: Identity = Depends(require_identity)) -> Identity:
    if identity.role == "guest":
        raise HTTPException(status_code=403, detail="Sign in to use two-factor login.")
    return identity


def _unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail="Two-factor login is not available on this server right now.")


def _accept(identity: Identity, body: CodeBody, *, enrolling: bool = False) -> str:
    """The enrolment the code belongs to, or the reason it was turned down."""
    try:
        checked = two_factor.check(identity.erp_id, body.code, enrolling=enrolling)
    except VaultNotConfigured as exc:
        raise _unavailable() from exc
    if checked.outcome == "ok" and checked.enrolment:
        return checked.enrolment
    if checked.outcome == "locked":
        raise HTTPException(
            status_code=429,
            detail=f"Too many wrong codes. Try again in {two_factor.LOCK_MINUTES} minutes.",
            headers={"Retry-After": str(two_factor.LOCK_MINUTES * 60)},
        )
    if checked.outcome == "off":
        raise HTTPException(status_code=409, detail="Start setting up two-factor login again.")
    raise HTTPException(status_code=400, detail="That code didn't work. Enter the newest one from your app.")


@router.get("")
def read(identity: Identity = Depends(_member)):
    return two_factor.status(identity.erp_id)


@router.post("/setup")
def setup(identity: Identity = Depends(_member)):
    if not two_factor.available():
        raise _unavailable()
    started = two_factor.start(identity.erp_id, identity.email or identity.erp_id)
    if started is None:
        raise HTTPException(status_code=409, detail="Two-factor login is already on.")
    return started


@router.post("/enable")
def enable(body: CodeBody, identity: Identity = Depends(_member)):
    if not two_factor.available():
        raise _unavailable()
    enrolment = _accept(identity, body, enrolling=True)
    return {"enrolment": enrolment, "recovery_codes": two_factor.new_recovery_codes(identity.erp_id)}


@router.post("/verify")
def verify(body: CodeBody, identity: Identity = Depends(_member)):
    return {"enrolment": _accept(identity, body)}


@router.post("/disable")
def disable(body: CodeBody, identity: Identity = Depends(_member)):
    _accept(identity, body)
    two_factor.turn_off(identity.erp_id)
    return {"enabled": False}
