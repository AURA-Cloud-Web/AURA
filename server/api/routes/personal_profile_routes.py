"""The profile someone fills in for AURA's answers, shared by all their devices."""
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints

from api.routes.history_routes import account_subject
from db import user_profiles

router = APIRouter(prefix="/profile/personal", tags=["profile"])
logger = logging.getLogger(__name__)


def _text(limit: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, max_length=limit)]


class PersonalProfile(BaseModel):
    # The same limits as the profile that /chat accepts.
    name: _text(200) = ""
    program: _text(200) = ""
    year: _text(50) = ""
    interests: _text(1000) = ""


class ProfileChange(BaseModel):
    profile: PersonalProfile
    # Sent by a device that has a profile from before profiles were shared.
    onlyFirst: bool = False


@router.get("")
def get_profile(subject: str = Depends(account_subject)):
    try:
        return {"profile": user_profiles.load(subject)}
    except Exception:
        logger.exception("Profile read failed")
        raise HTTPException(status_code=503, detail="Your profile is temporarily unavailable.")


@router.put("")
def save_profile(body: ProfileChange, subject: str = Depends(account_subject)):
    try:
        return {"profile": user_profiles.save(subject, body.profile.model_dump(), body.onlyFirst)}
    except Exception:
        logger.exception("Profile write failed")
        raise HTTPException(status_code=503, detail="Your profile could not be saved.")
