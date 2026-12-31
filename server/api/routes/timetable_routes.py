"""
timetable_routes.py — direct (non-chat) endpoints for the dashboard.

The dashboard's timetable card calls GET /timetable/me directly (not through
the chat pipeline) so it renders instantly on login.

Editing the timetable can happen two ways, both funneling into the exact
same service.apply_change / service.clear_change functions so there is one
place that decides what a valid edit looks like and one place that writes
the override row:
  - Conversationally, through the agent tools in pipeline.timetable.tool_registry
    (update_my_timetable / undo_timetable_change), which use a confirm=false
    preview step before confirm=true actually writes -- appropriate for a
    multi-turn chat where the model needs to check its own understanding of
    a free-text request against the student before acting.
  - Directly, through POST/DELETE /me/changes below, used by the dashboard's
    inline edit form. There's no confirm-preview step here: filling out a
    form and pressing "Save" (or "Remove") already *is* the confirmation --
    the same way any other web form submit is -- so gating it behind a
    second round-trip would just be friction with no safety benefit.

Both paths also refresh the student's Google Calendar afterwards (best
effort, only if already linked with write access) via
pipeline.google_calendar.timetable_sync.resync_if_linked, so a change made
in the dashboard shows up on Google Calendar without a separate manual sync.

Also exposes the Web Push subscribe/unsubscribe endpoints used by the "class
in 10 minutes" reminder feature.
"""

import os
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import db.connection as db_conn
from api.auth import require_identity, Identity
from pipeline.timetable import notifier, service
from pipeline.timetable.service import TimetableError
from pipeline.google_calendar import timetable_sync

router = APIRouter(prefix="/timetable", tags=["timetable"])
push_router = APIRouter(prefix="/push", tags=["push"])


@router.get("/me")
def get_my_timetable(identity: Identity = Depends(require_identity)):
    """The caller's own timetable, used by the dashboard's timetable card.

    Students get their cohort master merged with their personal overrides
    (service.get_effective_timetable). Faculty get their full teaching
    schedule aggregated across every batch/section they appear in
    (service.get_faculty_timetable) — read-only, no personal overrides,
    since a faculty schedule isn't student-editable the way a cohort
    timetable is.
    """
    if identity.role == "student":
        try:
            return service.with_course_names(service.get_effective_timetable(identity))
        except TimetableError as e:
            raise HTTPException(status_code=e.status_code, detail=str(e))
    elif identity.role == "faculty":
        try:
            return service.with_course_names(service.get_faculty_timetable(identity))
        except TimetableError as e:
            raise HTTPException(status_code=e.status_code, detail=str(e))
    else:
        raise HTTPException(status_code=403, detail="Only students and faculty have a personal timetable.")


class TimetableChangeIn(BaseModel, extra="forbid"):
    kind: str = Field(..., pattern="^(replace|add|remove)$")
    day: Optional[str] = Field(None, max_length=16)
    start_time: Optional[str] = Field(None, max_length=8)
    end_time: Optional[str] = Field(None, max_length=8)
    course_code: Optional[str] = Field(None, max_length=32)
    course_name: Optional[str] = Field(None, max_length=256)
    session_type: Optional[str] = Field(None, max_length=16)
    room: Optional[str] = Field(None, max_length=64)
    faculty_name: Optional[str] = Field(None, max_length=128)
    note: Optional[str] = Field(None, max_length=500)
    replaces: Optional[str] = Field(None, max_length=64)


@router.post("/me/changes")
def add_my_timetable_change(body: TimetableChangeIn, identity: Identity = Depends(require_identity)):
    """Dashboard write path for one timetable edit — the direct-call sibling
    of the chat agent's update_my_timetable tool (see module docstring for
    why no confirm-preview step is needed here). Writes exactly one
    override row scoped to identity.erp_id via service.apply_change, same
    as the chat tool."""
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students have a personal timetable.")
    try:
        result = service.apply_change(
            identity,
            kind=body.kind,
            day=body.day,
            start_time=body.start_time,
            end_time=body.end_time,
            course_code=body.course_code,
            course_name=body.course_name,
            session_type=body.session_type,
            room=body.room,
            faculty_name=body.faculty_name,
            note=body.note,
            replaces=body.replaces,
        )
    except TimetableError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))

    result["calendar_sync"] = timetable_sync.resync_if_linked(identity)
    return result


@router.delete("/me/changes/{override_id}")
def remove_my_timetable_change(override_id: str, identity: Identity = Depends(require_identity)):
    """Soft-deletes one of the student's own overrides (service.clear_change
    already scopes the WHERE clause to erp_id, so this can never touch
    another student's row) and refreshes their calendar if linked."""
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students have a personal timetable.")
    try:
        parsed_uuid = str(uuid.UUID(override_id))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Timetable change not found.") from exc
    existing_ids = {str(c.get("id")) for c in service.list_my_changes(identity)}
    if parsed_uuid not in existing_ids:
        raise HTTPException(status_code=404, detail="Timetable change not found.")
    try:
        result = service.clear_change(identity, parsed_uuid)
    except TimetableError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))

    result["calendar_sync"] = timetable_sync.resync_if_linked(identity)
    return result


@router.post("/me/changes/{override_id}/restore")
def restore_my_timetable_change(override_id: str, identity: Identity = Depends(require_identity)):
    """Undo for the delete above: puts back one of the student's own changes."""
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students have a personal timetable.")
    try:
        result = service.restore_change(identity, str(uuid.UUID(override_id)))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Timetable change not found.") from exc
    except TimetableError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))

    result["calendar_sync"] = timetable_sync.resync_if_linked(identity)
    return result


@router.get("/me/changes")
def get_my_timetable_changes(identity: Identity = Depends(require_identity)):
    """List of the student's own personal edits, for a small 'your changes' list in the UI."""
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students have a personal timetable.")
    try:
        return {"changes": service.list_my_changes(identity)}
    except TimetableError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))


class ElectiveSelectionsIn(BaseModel, extra="forbid"):
    course_codes: list[str]


@router.get("/electives")
def get_electives(identity: Identity = Depends(require_identity)):
    """Available elective courses for the student's own cohort (year + sem),
    with a `selected` flag for each. See service.get_available_electives —
    scoped so a student never sees electives offered to a different
    year/semester."""
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students have elective selections.")
    try:
        return service.get_available_electives(identity)
    except TimetableError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))


@router.post("/electives")
def post_electives(body: ElectiveSelectionsIn, identity: Identity = Depends(require_identity)):
    """Save the student's elective course selections — resolved against
    their own cohort only (see service.save_elective_selections)."""
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students have elective selections.")
    try:
        result = service.save_elective_selections(identity, body.course_codes)
    except TimetableError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    result["calendar_sync"] = timetable_sync.resync_if_linked(identity)
    return result


class PushSubscriptionKeys(BaseModel):
    p256dh: str = Field(..., min_length=1, max_length=256)
    auth: str = Field(..., min_length=1, max_length=256)


class PushSubscriptionIn(BaseModel):
    endpoint: str = Field(..., min_length=1, max_length=2048)
    keys: PushSubscriptionKeys
    user_agent: str | None = Field(None, max_length=512)


@push_router.get("/vapid-public-key")
def get_vapid_public_key():
    """The frontend needs this to create a PushSubscription in the browser."""
    key = os.environ.get("VAPID_PUBLIC_KEY", "")
    if not key:
        raise HTTPException(status_code=503, detail="Push notifications are not configured on this server yet.")
    return {"publicKey": key}


def _validate_push_endpoint(endpoint: str) -> str:
    try:
        return notifier.validate_push_endpoint(endpoint)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@push_router.post("/subscribe")
def subscribe_to_push(body: PushSubscriptionIn, identity: Identity = Depends(require_identity)):
    if identity.role not in ("student", "faculty") or not identity.erp_id:
        raise HTTPException(status_code=403, detail="Only students and faculty can subscribe to calendar notifications.")

    endpoint = _validate_push_endpoint(body.endpoint)
    try:
        notifier.validate_push_keys(body.keys.p256dh, body.keys.auth)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    existing = db_conn.query(
        "SELECT id FROM push_subscriptions WHERE endpoint = %s", (endpoint,)
    )
    if existing:
        db_conn.execute(
            """UPDATE push_subscriptions
               SET erp_id = %s, p256dh = %s, auth_key = %s, user_agent = %s,
                   is_active = TRUE, last_seen_at = now()
               WHERE endpoint = %s""",
            (identity.erp_id, body.keys.p256dh, body.keys.auth, body.user_agent, endpoint),
        )
    else:
        db_conn.execute(
            """INSERT INTO push_subscriptions (id, erp_id, endpoint, p256dh, auth_key, user_agent)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (str(uuid.uuid4()), identity.erp_id, endpoint, body.keys.p256dh, body.keys.auth, body.user_agent),
        )
    return {"status": "subscribed"}


@push_router.get("/subscribe")
def is_subscribed_to_push(
    endpoint: str = Query(..., min_length=1, max_length=2048),
    identity: Identity = Depends(require_identity),
):
    """Whether notifications to this browser are the caller's own. Someone else's look like none at all."""
    rows = db_conn.query(
        "SELECT 1 FROM push_subscriptions WHERE endpoint = %s AND erp_id = %s AND is_active = TRUE",
        (endpoint, identity.erp_id),
    )
    return {"subscribed": bool(rows)}


@push_router.delete("/subscribe")
def unsubscribe_from_push(
    endpoint: str = Query(..., min_length=1, max_length=2048),
    identity: Identity = Depends(require_identity),
):
    db_conn.execute(
        "UPDATE push_subscriptions SET is_active = FALSE WHERE endpoint = %s AND erp_id = %s",
        (endpoint, identity.erp_id),
    )
    return {"status": "unsubscribed"}


# -- Cohort Profile endpoints (/profile/*) -------------------------------------

profile_router = APIRouter(prefix="/profile", tags=["profile"])


def _cohort_key(program: Optional[str], branch: Optional[str]) -> Optional[str]:
    """How a programme and branch are saved together, or None when there is no branch."""
    program, branch = service._normalize_dept(program), service._normalize_dept(branch)
    if not branch or branch == "CORE":
        return None
    return branch if program == "BTECH" else program + branch


class SaveCohortIn(BaseModel, extra="forbid"):
    program: str
    year: int
    semester: int
    section: str
    branch: Optional[str] = None
    lab_group: Optional[str] = None


@profile_router.get("/cohort")
def get_cohort_profile(identity: Identity = Depends(require_identity)):
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students have a cohort profile.")
    
    rows = db_conn.query(
        "SELECT current_year, current_sem, current_sec, current_lab_group, cohort_term, COALESCE(timetable_dept, dept) AS dept "
        "FROM user_identity_map WHERE erp_id = %s AND is_active = TRUE",
        (identity.erp_id,),
    )
    if not rows:
        return {
            "erp_id": identity.erp_id,
            "current_year": None,
            "current_sem": None,
            "current_sec": None,
            "current_lab_group": None,
            "cohort_key": None,
            "is_configured": False
        }
        
    row = service.current_cohort(rows[0])
    year = row.get("current_year")
    sem = row.get("current_sem")
    sec = row.get("current_sec")
    lab_group = row.get("current_lab_group")
    is_configured = (year is not None) and (sem is not None) and (sec is not None and sec != "")
    
    return {
        "erp_id": identity.erp_id,
        "current_year": year,
        "current_sem": sem,
        "current_sec": sec,
        "current_lab_group": lab_group,
        "cohort_key": service._normalize_dept(row.get("dept")) or None,
        "is_configured": is_configured
    }


@profile_router.post("/cohort")
def post_cohort_profile(body: SaveCohortIn, identity: Identity = Depends(require_identity)):
    if identity.role != "student":
        raise HTTPException(status_code=403, detail="Only students can set their cohort.")
    try:
        result = service.update_student_cohort(
            identity,
            timetable_dept=_cohort_key(body.program, body.branch),
            year=body.year,
            sem=body.semester,
            sec=body.section,
            lab_group=body.lab_group if "lab_group" in body.model_fields_set else service._UNSET,
        )
    except service.TimetableError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    result["calendar_sync"] = timetable_sync.resync_if_linked(identity)
    return result


@profile_router.get("/cohort-options")
def get_cohort_options(identity: Identity = Depends(require_identity)):
    # C-6 fix: require_identity alone also accepts the "guest" role (any
    # anonymous demo visitor — see the guest-cookie flow), which let anyone
    # on the internet enumerate every program/year/sem/section combination
    # in the university via this endpoint with no real authentication.
    # This data is only needed for a signed-in student/faculty/admin
    # setting up their own cohort, so guests are excluded here.
    if identity.role not in ("student", "faculty", "admin"):
        raise HTTPException(status_code=403, detail="Sign in to view cohort options.")

    if service.CURRENT_SEMESTER_LABEL:
        rows = db_conn.query(
            "SELECT DISTINCT program, branch, year, sem, sec, lab_group, course_type FROM timetable_master "
            "WHERE program IS NOT NULL AND semester_label = %s ORDER BY program, year, sem, sec",
            (service.CURRENT_SEMESTER_LABEL,),
        )
    else:
        rows = db_conn.query(
            "SELECT DISTINCT program, branch, year, sem, sec, lab_group, course_type FROM timetable_master "
            "WHERE program IS NOT NULL ORDER BY program, year, sem, sec"
        )

    by_program = {}
    for r in rows:
        prog = r["program"] or "BTech"
        low = prog.lower().replace(".", "")
        if "btech" in low:
            prog_key = "BTech"
        elif "bs-ms" in low or "bsms" in low:
            prog_key = "BS-MS"
        elif "mtech" in low:
            prog_key = "MTech"
        elif "msc" in low:
            prog_key = "MSc"
        elif "phd" in low:
            prog_key = "PhD"
        else:
            prog_key = prog

        year = r["year"]
        sem = r["sem"]
        sec = r["sec"]
        branch = (r.get("branch") or "").strip()

        if year is None or sem is None or year <= 0:
            continue

        if prog_key not in by_program:
            by_program[prog_key] = {
                "program": prog_key,
                "branches": set(),
                "years": {},
            }

        if branch:
            by_program[prog_key]["branches"].update(branch.split("/"))

        years_dict = by_program[prog_key]["years"]
        if year not in years_dict:
            years_dict[year] = {
                "year": year,
                "semesters": set(),
                "sections": set(),
                "groups": {},
                "elective_branches": set(),
            }

        if service._is_elective(r.get("course_type")):
            years_dict[year]["elective_branches"].update(branch.split("/"))
        if r.get("lab_group"):
            for target in branch.split("/"):
                years_dict[year]["groups"].setdefault(target, set()).update(r["lab_group"].split("/"))
        if sem:
            years_dict[year]["semesters"].add(sem)
        if sec:
            years_dict[year]["sections"].add(sec)

    default_branches = {
        "BTech": ["ICT", "ICT-CS", "MnC", "EVD", "CSAI", "ECEAI"],
        "BS-MS": ["DS + AI", "IT"],
        "MSc": ["AA", "DS", "IT"],
        "MTech": ["Core"],
    }
    options = []
    for prog_key, data in by_program.items():
        years_list = [
            {
                "year": yr,
                "semesters": sorted(ydata["semesters"]),
                "sections": sorted(ydata["sections"]),
                "elective_branches": sorted(ydata["elective_branches"]),
                "groups": {b: sorted(g) for b, g in ydata["groups"].items()},
            }
            for yr, ydata in sorted(data["years"].items())
        ]
        branches = sorted(data["branches"]) if data["branches"] else default_branches.get(prog_key, [])
        options.append({
            "program": prog_key,
            "branches": branches,
            "branch_keys": {branch: _cohort_key(prog_key, branch) for branch in branches},
            "years": years_list,
        })
        
    return {"options": options}

