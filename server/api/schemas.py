# Shared request/response models for AURA API routes.
from typing import Annotated, List, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field, model_validator

from pipeline.text_gaps import limit_gaps, tidy_question

ALLOWED_AUDIO = {".wav", ".mp3", ".m4a", ".mp4", ".webm", ".ogg", ".flac"}
MAX_AUDIO_BYTES = 25 * 1024 * 1024

# Bug-report screenshot upload — mirrors the 5 MB limit enforced client-side
# in BugReportModal.tsx and the frontend proxy (app/api/bug-report/route.ts).
ALLOWED_IMAGE = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024

# Bug-report categories (see db/migrations/012_bug_reports_admin.sql CHECK
# constraint — keep this set in sync with that migration). Display labels
# live in the frontend; this is the canonical set of DB values.
BUG_CATEGORIES = {
    "chat_ai",
    "timetable",
    "calendar",
    "login_auth",
    "performance",
    "ui_ux",
    "other",
}

BUG_STATUSES = {"open", "in_progress", "resolved"}


class HistoryTurn(BaseModel):
    role: str = Field(..., max_length=32)
    content: Annotated[str, BeforeValidator(limit_gaps)] = Field(..., max_length=20_000)
    is_error: bool = False
    is_personal_data: bool = False


class UserProfile(BaseModel):
    # Display only — role/identity come from JWT via require_identity().
    name: Optional[str] = Field(None, max_length=200)
    branch: Optional[str] = Field(None, max_length=200)
    year: Optional[str] = Field(None, max_length=50)
    semester: Optional[str] = Field(None, max_length=50)
    interests: Optional[str] = Field(None, max_length=1000)
    subjects: Optional[List[Annotated[str, Field(max_length=100)]]] = Field(None, max_length=50)


class CalendarActionInput(BaseModel):
    taskId: Optional[str] = Field(None, min_length=1, max_length=128)
    planRevision: Optional[int] = Field(None, ge=0)
    planHash: Optional[str] = Field(None, max_length=128)
    decision: Literal["confirm", "cancel", "modify", "alternatives", "approve", "reject", "reschedule"]
    note: Optional[str] = Field(None, max_length=2000)
    slotIndex: Optional[int] = Field(None, ge=0)
    goalId: Optional[str] = Field(None, max_length=128)
    goalRevision: Optional[int] = Field(None, ge=0)
    bookingId: Optional[str] = Field(None, max_length=128)
    bookingRevision: Optional[int] = Field(None, ge=0)
    startAt: Optional[str] = Field(None, max_length=64)
    endAt: Optional[str] = Field(None, max_length=64)
    reason: Optional[str] = Field(None, max_length=500)

    @model_validator(mode="after")
    def _validate_target(self) -> "CalendarActionInput":
        # A card for a booking has no task once the booking exists.
        # The same rule as calendarActionSchema in aura/app/api/chat/route.ts.
        if self.bookingId and self.decision in ("confirm", "cancel", "reschedule"):
            return self
        if not self.taskId:
            raise ValueError("taskId is required for calendar actions.")
        if self.planRevision is None:
            raise ValueError("planRevision is required for calendar actions.")
        return self


class ChatRequest(BaseModel):
    question: Annotated[str, BeforeValidator(tidy_question)] = Field(..., min_length=1, max_length=2000)
    history: Optional[List[HistoryTurn]] = Field(None, max_length=20)
    # Client-owned rolling conversation memory (pipeline.memory). The server is
    # stateless: the client sends this digest plus the unsummarised tail each
    # turn and gets an updated digest back to persist.
    summary: Annotated[Optional[str], BeforeValidator(limit_gaps)] = Field(None, max_length=20_000)
    # Stable per-conversation id (client-owned thread id). Keys this chat's block
    # in the persistent per-user memory so every conversation — even a short one
    # that never compacts — is captured and updated in place across turns.
    threadId: Optional[str] = Field(None, max_length=64)
    userProfile: Optional[UserProfile] = None
    studentProfile: Optional[UserProfile] = None
    calendarAction: Optional[CalendarActionInput] = None

    def resolved_profile(self) -> Optional[UserProfile]:
        return self.studentProfile or self.userProfile
