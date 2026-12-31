"""The Campus Pulse page. For DAU students only, and nobody's name is stored or shown."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.auth import Identity, require_identity
from pipeline.campus_pulse import author, board, enabled, reports
from pipeline.inference_router import InferenceRouter
from pipeline.query_diagnostics import QueryDiagnostics, collect_diagnostics
from pipeline.rate_limiter import CONTRIBUTION_LIMIT_DETAIL, QuotaExceeded, contribution_reservation

router = APIRouter(prefix="/pulse", tags=["campus-pulse"])


def _student(identity: Identity = Depends(require_identity)) -> str:
    if not enabled():
        raise HTTPException(404, "Campus Pulse is switched off right now.")
    actor = author(identity)
    if not actor:
        raise HTTPException(403, "Campus Pulse is for DAU students.")
    return actor


def _run(work, *args, **kwargs):
    try:
        return work(*args, **kwargs)
    except board.PulseError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


class DraftIn(BaseModel):
    subject: str = Field(max_length=64)
    text: str = Field(min_length=10, max_length=1000)
    rating: int | None = Field(None, ge=1, le=5)
    dish: str = Field("", max_length=60)
    issue_type: str = Field("", max_length=32)
    location: str = Field("", max_length=128)


class ReportIn(BaseModel):
    kind: Literal["review", "issue"]
    id: int = Field(ge=1, le=2**62)
    reason: Literal["person", "rude", "untrue"]


class VoteIn(BaseModel):
    vote: Literal["confirm", "resolve"]


@router.get("")
def read_board(actor: str = Depends(_student)):
    return board.board(actor)


@router.get("/subjects")
def find_subjects(
    q: str = Query("", max_length=80),
    category: Literal["course", "professor", "food", "hostel"] | None = None,
    _: str = Depends(_student),
):
    return {"subjects": board.subjects(category, q)}


@router.get("/subject")
def read_subject(id: str = Query(max_length=64), _: str = Depends(_student)):
    return _run(board.subject, id)


@router.post("/drafts")
def write_draft(body: DraftIn, actor: str = Depends(_student)):
    # Each check is a call to the shared model keys, so it counts like one.
    reservation = contribution_reservation(actor)
    try:
        reservation.reserve()
    except QuotaExceeded as exc:
        detail = (f"AURA has reached its shared daily limit ({exc.limit}/day)." if exc.platform
                  else CONTRIBUTION_LIMIT_DETAIL.format(limit=exc.limit))
        raise HTTPException(429, detail) from exc
    diagnostics = QueryDiagnostics()
    done = False
    try:
        with collect_diagnostics(diagnostics):
            draft = _run(board.draft, actor, InferenceRouter.model_name(), body.subject, body.text.strip(),
                         rating=body.rating, dish=body.dish.strip(), issue_type=body.issue_type, location=body.location)
        done = True
        return draft
    finally:
        if not done and not diagnostics.model_was_used():
            reservation.refund()


@router.post("/drafts/{draft_id}/publish")
def publish_draft(draft_id: UUID, actor: str = Depends(_student)):
    return {"message": _run(board.finish, actor, str(draft_id), False)}


@router.delete("/drafts/{draft_id}")
def discard_draft(draft_id: UUID, actor: str = Depends(_student)):
    return {"message": _run(board.finish, actor, str(draft_id), True)}


@router.post("/issues/{issue_id}/votes")
def vote_on_issue(issue_id: int, body: VoteIn, actor: str = Depends(_student)):
    return _run(board.vote, actor, issue_id, body.vote + "_issue")


@router.post("/reports")
def report_entry(body: ReportIn, actor: str = Depends(_student)):
    if not reports.report(actor, body.kind, body.id, body.reason):
        raise HTTPException(404, "This isn't shown any more.")
    return {"message": "Thanks. An admin will look at it."}
