"""Account-owned history; data and stale-write watermark commit together."""
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, FiniteFloat

from api.auth import Identity, require_identity
from db import chat_history

router = APIRouter(prefix="/history", tags=["history"])
logger = logging.getLogger(__name__)


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20_000)
    timestamp: FiniteFloat | None = None
    is_personal_data: bool = False
    answer_provider: Literal["groq", "gemini", "mixed", "cache", "local"] | None = None
    is_error: bool = False
    error_code: str | None = Field(default=None, max_length=64)
    error_action: str | None = Field(default=None, max_length=32)
    limit_type: str | None = Field(default=None, max_length=32)
    citations: list[dict] | None = Field(default=None, max_length=50)
    calendar_action: dict | None = None


class HistoryThread(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    title: str = Field(max_length=500)
    messages: list[HistoryMessage] = Field(max_length=100)
    updatedAt: FiniteFloat | None = None
    summary: str | None = Field(default=None, max_length=20_000)
    summaryTurnCount: int | None = Field(default=None, ge=0)
    continuedFromId: str | None = Field(default=None, max_length=128)


class HistorySnapshot(BaseModel):
    threads: list[HistoryThread] = Field(max_length=10)
    clientSyncAt: FiniteFloat | None = Field(default=None, ge=0)


class HistoryDeletions(BaseModel):
    deletedIds: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(default_factory=list, max_length=500)
    restoredIds: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(default_factory=list, max_length=500)
    clearedAt: FiniteFloat | None = Field(default=None, ge=0)


def account_subject(identity: Identity = Depends(require_identity)) -> str:
    if identity.role == "guest" or not identity.email:
        raise HTTPException(status_code=403, detail="Sign in to save chat history.")
    return identity.email.lower()


@router.get("")
def get_history(subject: str = Depends(account_subject)):
    try:
        state = chat_history.load_state(subject)
        return {"threads": state["threads"], "deletedIds": state["deleted_ids"], "clearedAt": state["cleared_at"]}
    except Exception:
        logger.exception("History read failed")
        raise HTTPException(status_code=503, detail="Chat history is temporarily unavailable.")


@router.post("")
def save_history(body: HistorySnapshot, subject: str = Depends(account_subject)):
    try:
        accepted = chat_history.save(
            subject, [t.model_dump(exclude_none=True) for t in body.threads], body.clientSyncAt,
        )
    except Exception:
        logger.exception("History write failed")
        raise HTTPException(status_code=503, detail="Chat history could not be saved.")
    if not accepted:
        raise HTTPException(status_code=409, detail="stale")
    return {"ok": True}


@router.patch("")
def change_deleted(body: HistoryDeletions, subject: str = Depends(account_subject)):
    try:
        chat_history.change_deleted(subject, body.deletedIds, body.restoredIds, body.clearedAt)
    except Exception:
        logger.exception("Chat deletion failed")
        raise HTTPException(status_code=503, detail="Your chats could not be deleted.")
    return {"ok": True}
