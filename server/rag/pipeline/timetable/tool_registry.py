"""
tool_registry.py -- timetable tools exposed to the timetable agent
(pipeline.timetable.agent).

update_my_timetable is a genuine, deliberate write tool: it lets a student
change their own AURA-side timetable view.

Every handler receives `identity` from the verified internal JWT and NEVER
accepts a student_id/erp_id argument from the model -- a student can only
ever read or edit their own timetable, by construction.

Faculty get a read-only view of their teaching schedule.
"""

from dataclasses import dataclass
import logging
import re
from typing import Callable
import datetime

from . import service
from ..google_calendar import timetable_sync

logger = logging.getLogger(__name__)


def _safe_resync_if_linked(identity) -> dict:
    try:
        return timetable_sync.resync_if_linked(identity)
    except Exception:
        logger.warning("Automatic calendar resync after timetable update failed", exc_info=True)
        return {"status": "resync_failed"}


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    category: str             # "read" | "derived" | "write"
    allowed_roles: list[str]
    handler: Callable


# -- Student read tools -------------------------------------------------------

def _handle_get_my_timetable(identity, **kwargs):
    try:
        return service.get_effective_timetable(identity)
    except service.TimetableError as e:
        return {"error": str(e)}


def _handle_list_my_timetable_changes(identity, **kwargs):
    try:
        return {"changes": service.list_my_changes(identity)}
    except service.TimetableError as e:
        return {"error": str(e)}


# -- Student write tools -------------------------------------------------------

def _handle_update_my_timetable(identity, **kwargs):
    """`confirm` gates the actual write. On the first call (confirm missing
    or false) this returns a preview of the change instead of applying it,
    per SYSTEM_PROMPT's confirm-before-write instruction -- the LLM is
    expected to show the user the preview and only call again with
    confirm=true once the user explicitly agrees."""
    confirm = bool(kwargs.pop("confirm", False))
    kwargs.pop("request_context", None)
    try:
        if not confirm:
            year = sem = sec = None
            if service.field(identity, "role") == "student":
                year = service.field(identity, "current_year")
                sem = service.field(identity, "current_sem")
                sec = service.field(identity, "current_sec")
                if year is None or sem is None or not sec:
                    try:
                        db_year, db_sem, db_sec = service._require_cohort(
                            identity, allow_incomplete=True
                        )
                        year = year if year is not None else db_year
                        sem = sem if sem is not None else db_sem
                        sec = sec or db_sec
                    except service.TimetableError:
                        pass
            return {
                "status": "confirmation_required",
                "preview": {k: v for k, v in kwargs.items() if v is not None},
                "message": (
                    "Here is the change I'm about to make to your timetable -- confirm and "
                    "I'll apply it, or tell me what to adjust."
                ),
                "cohort": {"year": year, "sem": sem, "sec": sec},
            }
        result = service.apply_change(identity, **kwargs)
        result["calendar_sync"] = _safe_resync_if_linked(identity)
        return {"status": "applied", **result}
    except service.TimetableError as e:
        return {"error": str(e)}


def _handle_undo_timetable_change(identity, **kwargs):
    try:
        override_id = kwargs.get("override_id")
        if not override_id:
            return {"error": "override_id is required -- use list_my_timetable_changes to find it."}
        result = service.clear_change(identity, override_id)
        result["calendar_sync"] = _safe_resync_if_linked(identity)
        return {"status": "applied", **result}
    except service.TimetableError as e:
        return {"error": str(e)}


# -- Any-cohort read tool (not scoped to the requester's own cohort) ----------

def _handle_get_cohort_timetable(identity, **kwargs):
    try:
        return service.get_timetable_for_cohort(
            year=kwargs.get("year"),
            sem=kwargs.get("sem"),
            sec=kwargs.get("sec"),
            branch=kwargs.get("branch"),
            program=kwargs.get("program"),
        )
    except service.TimetableError as e:
        return {"error": str(e)}


# -- Faculty read tools --------------------------------------------------------

def _handle_get_faculty_timetable(identity, **kwargs):
    """Returns all classes taught by the requesting faculty member,
    across every batch/section/year."""
    try:
        return service.get_faculty_timetable(identity)
    except service.TimetableError as e:
        return {"error": str(e)}


# -- Elective selection tools --------------------------------------------------

def _handle_get_available_electives(identity, **kwargs):
    try:
        return service.get_available_electives(identity)
    except service.TimetableError as e:
        return {"error": str(e)}


def _handle_save_my_elective_selections(identity, **kwargs):
    """Confirm-gated: first call returns a preview of what will be saved,
    second call with confirm=true actually saves."""
    confirm = bool(kwargs.pop("confirm", False))
    course_codes = kwargs.get("course_codes", [])
    if not course_codes:
        return {"error": "Please provide a list of course_codes for the electives you are taking."}
    try:
        if not confirm:
            return {
                "status": "confirmation_required",
                "preview": {"course_codes": course_codes},
                "message": (
                    "I will save these as your elective selections. Your timetable will then "
                    "show only these electives (plus all your core courses). Confirm to proceed."
                ),
            }
        result = service.save_elective_selections(identity, course_codes)
        if isinstance(result, dict):
            result["calendar_sync"] = _safe_resync_if_linked(identity)
        return result
    except service.TimetableError as e:
        return {"error": str(e)}


def _handle_set_my_cohort(identity, **kwargs):
    confirm = bool(kwargs.pop("confirm", False))
    year = kwargs.get("year")
    sem = kwargs.get("sem")
    sec = kwargs.get("sec")
    lab_group = kwargs.get("lab_group", service._UNSET)
    try:
        if not confirm:
            preview = {"year": year, "sem": sem, "sec": sec}
            if lab_group is not service._UNSET:
                preview["lab_group"] = lab_group
            lab_label = "current" if lab_group is service._UNSET else (lab_group or "none")
            return {
                "status": "confirmation_required",
                "preview": preview,
                "message": (
                    f"I will update your profile section/cohort to Year {year or 'current'}, "
                    f"Semester {sem or 'current'}, Section {sec or 'current'}, Lab Group {lab_label}. "
                    "This updates the timetable you see. Confirm to save."
                ),
            }
        result = service.update_student_cohort(identity, year=year, sem=sem, sec=sec, lab_group=lab_group)
        if isinstance(result, dict):
            result["calendar_sync"] = _safe_resync_if_linked(identity)
        return result
    except service.TimetableError as e:
        return {"error": str(e)}


# -- Tool definitions ----------------------------------------------------------

SET_MY_COHORT = Tool(
    name="set_my_cohort",
    description=(
        "Update the student's cohort section, semester, or academic year (e.g. changing from Section A to Section B). "
        "This saves the student's section into PostgreSQL user_identity_map for all future sessions. "
        "The orchestrator will automatically preview this change and require user confirmation."
    ),
    parameters={
        "type": "object",
        "properties": {
            "sec": {"type": "string", "description": "Section letter, e.g. 'A', 'B', 'C', 'D'."},
            "sem": {"type": "integer", "description": "Semester number, e.g. 1, 3, 5, 7."},
            "year": {"type": "integer", "description": "Academic year number, e.g. 1, 2, 3, 4."},
            "lab_group": {"type": "string", "description": "Lab group, e.g. 'G1', 'G2'. Optional."},
        },
    },
    category="write", allowed_roles=["student"], handler=_handle_set_my_cohort,
)

GET_MY_TIMETABLE = Tool(
    name="get_my_timetable",
    description=(
        "Get the requester's own current weekly class timetable (lectures, labs, tutorials), "
        "already merged with any personal changes they've previously asked AURA to make. "
        "Use this ONLY when the requester is asking about their own enrolled cohort with no "
        "other year/semester/section/branch explicitly named. If the query names a SPECIFIC "
        "cohort (e.g. 'what's my timetable for ICT 1st Yr Sec A' or 'my timetable for 2nd year "
        "MnC section B'), that named cohort is what they want to see -- even though the query "
        "says 'my', use get_cohort_timetable with the named year/sem/section/branch instead. "
        "The word 'my' alone is not enough signal; an explicitly named cohort always wins."
    ),
    parameters={"type": "object", "properties": {}},
    category="read", allowed_roles=["student"], handler=_handle_get_my_timetable,
)

GET_COHORT_TIMETABLE = Tool(
    name="get_cohort_timetable",
    description=(
        "Look up the published weekly class timetable for ANY cohort by semester/year, "
        "section, and branch/programme -- e.g. 'give me the timetable of BTech ICT 3rd sem "
        "section A' or 'what's the schedule for 2nd year MnC section B'. This is also the "
        "right tool when a query says 'my timetable' but explicitly names a different year/"
        "semester/section/branch than the requester's own profile -- e.g. 'what's my "
        "timetable for ICT 1st Yr Sec A' from a 3rd-year student names a specific OTHER "
        "cohort, so look that cohort up here rather than treating 'my' as meaning their own "
        "enrolled timetable. Returns the plain master schedule only (no personal overrides or "
        "elective picks applied). Use get_my_timetable instead only when the requester is "
        "asking about their own timetable with no other cohort named. "
        "Section defaults to 'A' if the user doesn't name one."
    ),
    parameters={
        "type": "object",
        "properties": {
            "sem": {
                "type": "integer",
                "description": "Semester number, e.g. 1, 3, 5, 7. Prefer this when the user names a semester.",
            },
            "year": {
                "type": "integer",
                "description": "Academic year 1-4, if the user says 'year' instead of 'semester'.",
            },
            "sec": {
                "type": "string",
                "description": "Section letter, e.g. 'A', 'B', 'C', 'D'. Defaults to 'A' if not given.",
            },
            "branch": {
                "type": "string",
                "description": "Branch, e.g. 'ICT', 'ICT-CS', 'MnC', 'EVD'.",
            },
            "program": {
                "type": "string",
                "description": "Degree programme, e.g. 'BTech', 'MTech', 'MSc'.",
            },
        },
    },
    category="read", allowed_roles=["student", "faculty"], handler=_handle_get_cohort_timetable,
)

LIST_MY_TIMETABLE_CHANGES = Tool(
    name="list_my_timetable_changes",
    description="List the personal changes the requester has previously made to their own timetable.",
    parameters={"type": "object", "properties": {}},
    category="read", allowed_roles=["student"], handler=_handle_list_my_timetable_changes,
)

UPDATE_MY_TIMETABLE = Tool(
    name="update_my_timetable",
    description=(
        "Change, add, or remove ONE entry on the requester's own timetable -- for example moving "
        "a class to a different room/time, or adding a new lab session. This ONLY ever affects "
        "the requester's own view; nobody else's timetable is touched. The orchestrator will "
        "automatically preview this change and require user confirmation before saving."
    ),
    parameters={
        "type": "object",
        "properties": {
            "kind": {
                "type": "string",
                "enum": ["replace", "add", "remove"],
                "description": (
                    "'replace' to change an existing class's time/room/etc, 'add' for a brand-new "
                    "class that isn't on the master timetable, 'remove' to hide an existing class. "
                    "If the student already connected Google Calendar with write access, a confirmed "
                    "change also refreshes their synced calendar automatically -- no separate sync call needed."
                ),
            },
            "day": {"type": "string", "description": "Weekday name, e.g. 'Tuesday'."},
            "start_time": {"type": "string", "description": "HH:MM 24-hour, e.g. '17:00'."},
            "end_time": {"type": "string", "description": "HH:MM 24-hour, e.g. '18:30'."},
            "course_code": {"type": "string", "description": "Existing course code to match, for replace/remove."},
            "course_name": {"type": "string"},
            "session_type": {"type": "string", "enum": ["lecture", "lab", "tutorial"]},
            "room": {"type": "string"},
            "faculty_name": {"type": "string"},
            "note": {"type": "string", "description": "Short note on why, for the student's own record."},
        },
        "required": ["kind"],
    },
    category="write", allowed_roles=["student"], handler=_handle_update_my_timetable,
)

UNDO_TIMETABLE_CHANGE = Tool(
    name="undo_timetable_change",
    description="Revert one previous personal timetable change back to the original master schedule.",
    parameters={
        "type": "object",
        "properties": {"override_id": {"type": "string", "description": "id from list_my_timetable_changes"}},
        "required": ["override_id"],
    },
    category="write", allowed_roles=["student"], handler=_handle_undo_timetable_change,
)

GET_FACULTY_TIMETABLE = Tool(
    name="get_my_teaching_schedule",
    description=(
        "Get the requesting faculty member's full weekly teaching schedule, showing every "
        "class they teach across all batches, sections, and years."
    ),
    parameters={"type": "object", "properties": {}},
    category="read", allowed_roles=["faculty"], handler=_handle_get_faculty_timetable,
)


def _normalize_hhmm(value) -> str | None:
    if value is None:
        return None
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(value).strip())
    if not m:
        return None
    return f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"


def _handle_check_my_schedule(identity, **kwargs):
    kwargs.pop("request_context", None)
    start_time = kwargs.get("start_time") or None
    end_time = kwargs.get("end_time") or None
    requested_filter = None
    if (start_time is None) != (end_time is None):
        requested_filter = {"start_time": start_time, "end_time": end_time}
        kwargs["start_time"] = None
        kwargs["end_time"] = None
    elif start_time is not None and end_time is not None:
        st_norm = _normalize_hhmm(start_time)
        en_norm = _normalize_hhmm(end_time)
        if st_norm is not None and en_norm is not None:
            kwargs["start_time"] = st_norm
            kwargs["end_time"] = en_norm
            if st_norm == en_norm:
                hh, mm = (int(x) for x in st_norm.split(":"))
                total_min = hh * 60 + mm + 1
                if total_min <= 23 * 60 + 59:
                    kwargs["end_time"] = f"{total_min // 60:02d}:{total_min % 60:02d}"
                else:
                    kwargs["start_time"] = "23:58"
                    kwargs["end_time"] = "23:59"
    try:
        result = service.check_my_schedule(
            identity, now=datetime.datetime.now(service._IST), **kwargs
        )
        if requested_filter is not None and isinstance(result, dict) and "error" not in result:
            result["requested_filter"] = requested_filter
        return result
    except service.TimetableError as e:
        return {"error": str(e)}


CHECK_MY_SCHEDULE = Tool(
    name="check_my_schedule",
    description=(
        "Check the requester's own schedule for ONE specific day, and optionally whether "
        "they are free during a specific time window that day. Prefer this over "
        "get_my_timetable/get_my_teaching_schedule for any question about a single day "
        "(\"what do I have Wednesday\", \"today\", \"tomorrow\") or about being free/busy at "
        "a specific time (\"am I free Friday 2-4pm\", \"is 3pm free on Monday\", \"can I meet "
        "at noon tomorrow\") -- it computes the day and any time overlap in code, so the "
        "answer is exact instead of worked out by hand. "
        "day: a weekday name ('Friday'), 'today', or 'tomorrow' -- omit it to mean today. "
        "start_time and end_time: 24-hour 'HH:MM' (e.g. '14:00'), always given TOGETHER to "
        "get a free/busy verdict for that window; omit BOTH to just list that day's classes. "
        "Convert a spoken time to 24-hour yourself (\"2 to 4\" in a class-timetable context "
        "means 14:00-16:00, not 02:00-04:00). "
        "The answer knows holidays, breaks and exams: when it has no_classes_because, say that reason and "
        "that no classes run that day. runs_on_the_timetable_of names the weekday whose classes run instead."
    ),
    parameters={
        "type": "object",
        "properties": {
            "day": {
                "type": "string",
                "description": "Weekday name (e.g. 'Friday'), 'today', or 'tomorrow'. Defaults to today.",
            },
            "date": {
                "type": "string",
                "description": "Optional explicit date in 'YYYY-MM-DD' or 'DD/MM/YYYY' format when user asks about a calendar date.",
            },
            "start_time": {
                "type": "string",
                "description": "24-hour HH:MM, e.g. '14:00'. Must be given together with end_time.",
            },
            "end_time": {
                "type": "string",
                "description": "24-hour HH:MM, e.g. '16:00'. Must be given together with start_time.",
            },
        },
    },
    category="derived", allowed_roles=["student", "faculty"], handler=_handle_check_my_schedule,
)


GET_AVAILABLE_ELECTIVES = Tool(
    name="get_available_electives",
    description=(
        "Get the list of elective courses available for the student's cohort this semester, "
        "along with which ones the student has already selected. Use this when the student "
        "asks about electives, wants to see which electives they picked, or needs to change "
        "their elective selections."
    ),
    parameters={"type": "object", "properties": {}},
    category="read", allowed_roles=["student"], handler=_handle_get_available_electives,
)

SAVE_MY_ELECTIVE_SELECTIONS = Tool(
    name="save_my_elective_selections",
    description=(
        "Save the student's chosen elective courses for this semester. After saving, the "
        "student's timetable will only show their core courses plus the selected electives "
        "(other electives they didn't pick will be hidden). The student can change their "
        "selections at any time by calling this tool again with the updated list. The orchestrator "
        "will automatically preview this change and require user confirmation before saving."
    ),
    parameters={
        "type": "object",
        "properties": {
            "course_codes": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "List of course codes for the electives the student is taking, "
                    "e.g. ['IT301', 'SC205']. Use get_available_electives to see valid codes."
                ),
            },
        },
        "required": ["course_codes"],
    },
    category="write", allowed_roles=["student"], handler=_handle_save_my_elective_selections,
)


TOOL_REGISTRY: dict[str, Tool] = {
    t.name: t for t in [
        GET_MY_TIMETABLE, GET_COHORT_TIMETABLE, LIST_MY_TIMETABLE_CHANGES, UPDATE_MY_TIMETABLE,
        UNDO_TIMETABLE_CHANGE,
        GET_FACULTY_TIMETABLE, CHECK_MY_SCHEDULE, GET_AVAILABLE_ELECTIVES, SAVE_MY_ELECTIVE_SELECTIONS,
        SET_MY_COHORT,
    ]
}

# Exposed on the agent's public-timetable scope too -- looking up another
# cohort's published timetable isn't the requester's own private data.
PUBLIC_TOOL_NAMES: frozenset[str] = frozenset({"get_cohort_timetable"})


def tools_for_role(role: str) -> list[Tool]:
    return [t for t in TOOL_REGISTRY.values() if role in t.allowed_roles]
