"""
service.py — resolves a student's *effective* timetable (cohort master
merged with that student's own overrides) and applies new overrides.

Security invariant, enforced everywhere in this file: every write is scoped
to `identity.erp_id` taken from the verified internal JWT. There is no code
path here that accepts a student_id/erp_id argument from tool call
arguments — a student can only ever change their own timetable.
"""

from __future__ import annotations

import datetime
import logging
import os
import re
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional, Union
from zoneinfo import ZoneInfo

import db.connection as db_conn
from . import academic_calendar

logger = logging.getLogger("aura.timetable.service")

# The active semester's timetable_master.semester_label. Every real import
# (import_timetable_xlsx.py --semester "...") stamps this on every row it
# writes; historical/other-semester imports and legacy seed data
# (server/scripts/load_timetable.sql never sets semester_label at all, so
# those rows are NULL) are excluded by the exact-match filter this enables.
#
# Without this, get_master_rows/get_effective_timetable/get_all_elective_rows
# match purely on (year, sem, sec) and silently merge every semester's data
# ever imported for that cohort into one view -- this is what caused Section
# A and B (and stale/demo rows) to show up mixed together. Must be set in
# the backend's .env on every deploy where the semester changes.
CURRENT_SEMESTER_LABEL = os.getenv("CURRENT_SEMESTER_LABEL", "").strip()
if not CURRENT_SEMESTER_LABEL:
    logger.warning(
        "CURRENT_SEMESTER_LABEL is not set - timetable queries will NOT filter "
        "by semester_label and may return rows from stale/demo imports. Set it "
        "in the backend's .env to e.g. 'Autumn 2026-27'."
    )

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
VALID_SESSION_TYPES = {"lecture", "lab", "tutorial"}

# DAU is in Gandhinagar; same convention used throughout pipeline/google_calendar
# (e.g. google_calendar/slot_service.py). Needed to resolve "today"/"tomorrow"
# in check_my_schedule below.
_IST = ZoneInfo("Asia/Kolkata")

# BUG-02 fix: start_time/end_time arrive as raw strings from LLM tool-call
# arguments. Without a format check here, malformed values (e.g. "8:00 AM",
# "25:00") reach the DB and either raise an unhandled psycopg2 exception
# (leaking a DB traceback to the LLM/client) or silently misbehave.
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)(:[0-5]\d)?$")


def _validate_time(t: Optional[str], field_name: str) -> Optional[str]:
    if t is None:
        return None
    if not _TIME_RE.match(t):
        raise TimetableError(f"{field_name} must be in 24-hour HH:MM format (e.g. '09:00').")
    return t


def _to_minutes(t: str) -> int:
    parts = t.split(":")
    return int(parts[0]) * 60 + int(parts[1])


def _slots_overlap(start_a: str, end_a: str, start_b: str, end_b: str) -> bool:
    return _to_minutes(start_a) < _to_minutes(end_b) and _to_minutes(start_b) < _to_minutes(end_a)


@dataclass
class _CohortLookup:
    """Minimal identity-shaped object for scheduler-side lookups, which run
    outside a request context and therefore have no verified JWT/Identity —
    only the erp_id + cohort fields already read from the DB."""
    role: str
    erp_id: str
    current_year: int
    current_sem: int
    current_sec: str
    current_lab_group: Optional[str] = None
    dept: Optional[str] = None


class TimetableError(Exception):
    """Raised for user-facing validation problems (bad day name, missing cohort, etc.).

    API-03 fix: carries an explicit `status_code` (default 400, the common
    case — bad input / not-yet-configured state) so route handlers can map
    it correctly instead of blanket-returning 409 for everything. Pass
    status_code=404 for "couldn't find the thing you're referring to" and
    status_code=409 for a genuine resource conflict (e.g. overlapping slot).
    """

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


class TimetableForbiddenError(TimetableError):
    """Role-mismatch errors (e.g. a faculty-only tool called by a student)."""

    def __init__(self, message: str):
        super().__init__(message, status_code=403)


def _field(identity, name: str):
    """Reads a field off `identity` whether it's the api.auth.Identity
    dataclass (attribute access, used by FastAPI routes) or a plain dict
    (used by the timetable agent's tool-calling convention)."""
    if isinstance(identity, dict):
        return identity.get(name)
    return getattr(identity, name, None)


# Public alias — tool_registry.py and other callers outside this module use
# this name instead of reaching for the "_"-prefixed one.
field = _field


def day_name(day_of_week: int) -> str:
    return DAY_NAMES[day_of_week] if 0 <= day_of_week <= 6 else "Unknown"


def parse_day(value) -> int:
    """Accepts an int 0-6, or a day name/abbreviation (case-insensitive)."""
    if isinstance(value, int):
        if 0 <= value <= 6:
            return value
        raise TimetableError("day_of_week must be between 0 (Monday) and 6 (Sunday).")
    text = str(value).strip().lower()
    for idx, name in enumerate(DAY_NAMES):
        if text == name.lower() or text == name[:3].lower():
            return idx
    raise TimetableError(f"Could not understand the day '{value}'. Use a weekday name like 'Tuesday'.")


def _fmt_time(t) -> str:
    if t is None:
        return ""
    if isinstance(t, str):
        return t[:5]
    return t.strftime("%H:%M")


def _resolve_faculty_initials(identity) -> Optional[str]:
    """Best-effort resolution of a faculty member's short initials (e.g.
    'AM1'), used to look up their teaching schedule in timetable_master.
    Mirrors _resolve_dept() above: the REST /timetable/me path already
    carries faculty_initials on the JWT, but the chat/agent path keeps its
    internal JWT deliberately minimal (role/erp_id/department/email only),
    so this falls back to a DB lookup — and, if that row itself doesn't
    have it cached yet, to re-inferring it from FACULTY_INITIALS the same
    way resolve_identity() does at login. Never raises: a faculty member
    whose initials can't be determined simply gets no personal schedule
    rather than an error."""
    initials = _field(identity, "faculty_initials")
    if initials:
        return str(initials)

    erp_id = _field(identity, "erp_id")
    email = _field(identity, "email")

    try:
        if erp_id:
            rows = db_conn.query(
                "SELECT faculty_initials, email FROM user_identity_map WHERE erp_id = %s AND is_active = TRUE",
                (erp_id,),
            )
            if rows:
                r = rows[0]
                if r.get("faculty_initials"):
                    return str(r["faculty_initials"])
                email = email or r.get("email")
    except Exception:
        pass

    if email:
        try:
            from api.routes.identity_routes import _infer_role_and_cohort
            inferred = _infer_role_and_cohort(email)
            if inferred.get("faculty_initials"):
                return str(inferred["faculty_initials"])
        except Exception:
            pass

    return None


def _resolve_dept(identity) -> Optional[str]:
    """Best-effort resolution of the student's branch/department (e.g. 'ICT',
    'MnC', 'ICTCS'), used to keep two different branches that happen to share
    the same (year, sem, sec) label — e.g. both have a 'Section A' — from
    being merged into a single combined timetable. Never raises: a student
    whose department can't be determined simply gets the old unfiltered
    behaviour rather than an error."""
    dept = _field(identity, "dept")
    if dept:
        return str(dept)

    erp_id = _field(identity, "erp_id")
    if not erp_id:
        return None

    try:
        rows = db_conn.query(
            "SELECT dept, email FROM user_identity_map WHERE erp_id = %s AND is_active = TRUE",
            (erp_id,),
        )
        if rows:
            r = rows[0]
            if r.get("dept"):
                return str(r["dept"])
            email = r.get("email") or f"{erp_id}@dau.ac.in"
            from api.routes.identity_routes import _infer_role_and_cohort
            inferred = _infer_role_and_cohort(email)
            if inferred.get("dept"):
                return str(inferred["dept"])
    except Exception:
        pass

    try:
        from api.routes.identity_routes import _infer_role_and_cohort
        inferred = _infer_role_and_cohort(f"{erp_id}@dau.ac.in")
        if inferred.get("dept"):
            return str(inferred["dept"])
    except Exception:
        pass

    return None


def _narrow_by_dept(rows: list[dict], dept: Optional[str]) -> list[dict]:
    """Soft-filters master rows down to just this student's branch, e.g. so
    an ICT student doesn't see MnC's classes mixed into their own timetable
    just because both cohorts share the same (year, sem, sec) label.

    Only `branch` (e.g. 'MnC') carries department info — `program` is the
    degree level ('BTech'/'MTech') and is set on essentially every row
    regardless of department, so it must NOT be treated as a dept tag or
    matched against `dept`. Rows with an empty `branch` (the untagged
    2nd/3rd-year Core batches called out in migration 007) are ambiguous by
    design and always kept, regardless of whether other rows in this set
    happen to match `dept`."""
    needle = _normalize_dept(dept)
    # Student identities encode the degree and branch together. The
    # registrar workbook stores these in separate columns.
    degree = next((prefix for prefix in ("BSMS", "MSC", "MTECH", "PHD") if needle.startswith(prefix)), None)
    if needle in ("ICT", "ICTCS", "MNC", "EVD", "CSAI", "ECEAI"):
        degree = "BTECH"
    if not needle or not rows:
        return rows
    out = []
    for r in rows:
        program = _normalize_dept(r.get("program"))
        if degree and program in {"BTECH", "MTECH", "MSC", "BSMS", "PHD"} and program != degree:
            continue
        branch = _normalize_dept(r.get("branch"))
        if not branch:
            out.append(r)
            continue
        if degree and program == degree and degree != "BTECH":
            suffix = needle.removeprefix(degree)
            if not suffix or branch == suffix or (suffix == "DS" and branch == "DSAI"):
                out.append(r)
        elif "/" in r["branch"] or branch == "ICTCS":
            if needle in {_normalize_dept(b) for b in r["branch"].split("/")}:
                out.append(r)
        elif needle in branch:
            out.append(r)
    return out


def _normalize_dept(value: Optional[str]) -> str:
    """'ICT-CS' / 'ICT_CS' / 'ict cs' all normalize to 'ICTCS' so dept values
    coming from different places (email-inferred 'ICTCS', curated doc labels
    'ICT-CS', DB free text, etc.) compare equal."""
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


# Course-code → branch(es) lookup, hand-verified against the curated
# per-branch timetable docs in data/academics/timetable/*.md (produced by
# cross-referencing the raw combined sheet against the registrar's course
# structure). The source spreadsheet's "Core" batch blocks for 2nd/3rd year
# don't tag each row with a branch at all — course codes are the only signal
# — so this map exists to fill that gap for the specific codes that were
# actually confirmed. Deliberately NOT exhaustive: a course_code with no
# entry here is left unfiltered (shown to every branch), matching the
# curated docs' own approach of flagging genuine ambiguity instead of
# guessing. Extend this as more cohorts/years get verified.
#
# Year 3 / Sem 5 (see ICT_3rd_Yr_Sem5.md, ICT-CS_3rd_Yr_Sem5.md,
# MNC_3rd_Yr_Sem5.md, EVD_3rd_Yr_Sem5.md):
#   - IT304/IT314/CT303 are the shared ICT + ICT-CS core (ICT-CS only
#     diverges starting Sem 4, and CS374 is its one added specialization
#     course this semester).
#   - MC311-314 are MnC-only; ED311/ED312 + HM116 are EVD-only. MC314 and
#     HM116 are the SAME Principles of Economics class recorded under two
#     different codes for MnC vs EVD — not two separate classes.
# Year 2 / Sem 3 (see ICT_and_ICT-CS_2nd_Yr_Sem3.md, MNC_2nd_Yr_Sem3.md,
# EVD_2nd_Yr_Sem3.md): ICT and ICT-CS are still on an identical curriculum
# this semester, so both map to the same course codes (that's correct, not
# a mixing bug). HM216 is intentionally left OUT of this map — it's a large
# shared lecture taken by all four branches, just split into two
# room-capacity sections, so it should stay visible to everyone.
COURSE_BRANCH_MAP: dict[str, set[str]] = {
    # Year 3 / Sem 5
    "IT304": {"ICT", "ICTCS"},
    "IT314": {"ICT", "ICTCS"},
    "CT303": {"ICT", "ICTCS"},
    "CS374": {"ICTCS"},
    "MC311": {"MNC"}, "MC312": {"MNC"}, "MC313": {"MNC"}, "MC314": {"MNC"},
    "ED311": {"EVD"}, "ED312": {"EVD"}, "HM116": {"EVD"},
    # Year 2 / Sem 3
    "SC223": {"ICT", "ICTCS"}, "IT227": {"ICT", "ICTCS"},
    "CT204": {"ICT", "ICTCS"}, "IT216": {"ICT", "ICTCS"},
    "MC211": {"MNC"}, "MC212": {"MNC"}, "MC213": {"MNC"},
    "MC214": {"MNC"}, "MC216": {"MNC"},
    "ED211": {"EVD"}, "ED212": {"EVD"}, "ED213": {"EVD"}, "ED214": {"EVD"},
}


def _narrow_by_course_branch_map(rows: list[dict], dept: Optional[str]) -> list[dict]:
    """Drops rows whose course_code is confirmed (via COURSE_BRANCH_MAP) to
    belong to a *different* branch than the student's. Unknown course codes
    and unknown student dept both pass through unfiltered — this only acts
    where we have a verified answer, never a guess."""
    dept_norm = _normalize_dept(dept)
    if not dept_norm:
        return rows
    out = []
    for row in rows:
        branches = COURSE_BRANCH_MAP.get((row.get("course_code") or "").strip().upper())
        if branches and not row.get("branch") and dept_norm not in branches:
            continue
        out.append(row)
    return out


def _exclude_electives(rows: list[dict]) -> list[dict]:
    """Electives must only ever enter the timetable through the explicit
    selection step below (get_all_elective_rows + selected_ids) — never
    through the general per-cohort query. Without this, an elective master
    row that happens to share the student's (year, sem, sec) — including
    the 'sec is blank' rows the common-fallback query matches — leaks into
    every student's timetable regardless of whether they've picked it."""
    return [row for row in rows if not _is_elective(row.get("course_type", ""))]
def _resolve_lab_group(identity) -> Optional[str]:
    lab_group = _field(identity, "current_lab_group")
    erp_id = _field(identity, "erp_id")
    if lab_group or not erp_id or isinstance(identity, _CohortLookup):
        return lab_group
    try:
        rows = db_conn.query(
            "SELECT current_lab_group, cohort_term FROM user_identity_map WHERE erp_id = %s AND is_active = TRUE",
            (erp_id,),
        )
        return current_cohort(rows[0]).get("current_lab_group") if rows else None
    except Exception:
        logger.warning("Could not resolve the student's lab group", exc_info=True)
        return None


def current_cohort(row: Optional[dict]) -> Optional[dict]:
    """The row of a student without the year, semester, section and lab group of an earlier term.

    A section is chosen for one term. In the next one the year and semester follow from
    the student number, and the student is asked for the section again.
    """
    saved_in = (row or {}).get("cohort_term")
    if not saved_in or not CURRENT_SEMESTER_LABEL or saved_in == CURRENT_SEMESTER_LABEL:
        return row
    return {**row, "current_year": None, "current_sem": None, "current_sec": None, "current_lab_group": None}


def _require_cohort(identity, *, allow_incomplete=False):
    role = _field(identity, "role")
    if role != "student":
        raise TimetableForbiddenError("Only students have a personal timetable in AURA.")

    erp_id = _field(identity, "erp_id")
    year = sem = sec = None
    ended = False  # The sign-in can still carry the section of the term before.

    if erp_id:
        try:
            rows = db_conn.query(
                "SELECT current_year, current_sem, current_sec, cohort_term, email FROM user_identity_map WHERE erp_id = %s AND is_active = TRUE",
                (erp_id,),
            )
            if rows:
                r = current_cohort(rows[0])
                ended = r is not rows[0]
                year = r.get("current_year")
                sem = r.get("current_sem")
                sec = r.get("current_sec")

                # If still missing in DB, infer from email
                if (year is None or sem is None or not sec) and r.get("email"):
                    from api.routes.identity_routes import _infer_role_and_cohort
                    inferred = _infer_role_and_cohort(r["email"])
                    if inferred["role"] == "student":
                        year = year if year is not None else inferred["current_year"]
                        sem = sem if sem is not None else inferred["current_sem"]
                        sec = sec if sec else inferred["current_sec"]
        except Exception:
            pass

    # Fallback to identity object if DB fields were empty
    if year is None: year = _field(identity, "current_year")
    if sem is None: sem = _field(identity, "current_sem")
    if not sec and not ended: sec = _field(identity, "current_sec")

    # If still missing, infer directly from erp_id
    if (year is None or sem is None or not sec) and erp_id:
        try:
            from api.routes.identity_routes import _infer_role_and_cohort
            inferred = _infer_role_and_cohort(f"{erp_id}@dau.ac.in")
            if inferred["role"] == "student":
                year = year if year is not None else inferred["current_year"]
                sem = sem if sem is not None else inferred["current_sem"]
                sec = sec if sec else inferred["current_sec"]
        except Exception:
            pass

    if allow_incomplete:
        return year, sem, sec or None

    # Writes and section-specific reads require a complete cohort.
    if year is None or sem is None or not sec:
        raise TimetableError(
            "Your year, semester, and section are not set up in AURA yet. "
            "Please contact your administrator or set your cohort before using timetable features."
        )

    return int(year), int(sem), str(sec)


def get_cohort_lab_groups(year: int, sem: int, sec: str, dept: Optional[str] = None) -> list[str]:
    """Return distinct non-empty lab_group values offered for a cohort."""
    try:
        if CURRENT_SEMESTER_LABEL:
            rows = db_conn.query(
                """SELECT DISTINCT lab_group, branch, program
                   FROM timetable_master
                   WHERE year = %s AND sem = %s AND (sec IS NULL OR sec = '' OR sec = %s)
                     AND lab_group IS NOT NULL AND lab_group <> ''
                     AND semester_label = %s
                   ORDER BY lab_group""",
                (year, sem, sec, CURRENT_SEMESTER_LABEL),
            )
        else:
            rows = db_conn.query(
                """SELECT DISTINCT lab_group, branch, program
                   FROM timetable_master
                   WHERE year = %s AND sem = %s AND (sec IS NULL OR sec = '' OR sec = %s)
                     AND lab_group IS NOT NULL AND lab_group <> ''
                   ORDER BY lab_group""",
                (year, sem, sec),
            )
        filtered = (
            _narrow_by_dept(rows, dept)
            if any(isinstance(r, dict) and ("branch" in r or "program" in r) for r in rows)
            else rows
        )
        seen: list[str] = []
        for row in filtered:
            if not isinstance(row, dict):
                continue
            val = str(row.get("lab_group") or "").strip().upper()
            for group in val.split("/"):
                if group and group not in seen:
                    seen.append(group)
        return sorted(seen)
    except Exception:
        logger.debug("Could not inspect cohort lab groups", exc_info=True)
        return []


def get_master_rows(year: int, sem: int, sec: str, dept: Optional[str] = None, lab_group: Optional[str] = None) -> list[dict]:
    # Filter dirty placeholder rows (e.g. '.'/'.' in master import) so they never surface in schedules.
    placeholder_filter = "AND NOT (COALESCE(TRIM(course_code), '') IN ('', '.') AND COALESCE(TRIM(course_name), '') IN ('', '.'))"
    if CURRENT_SEMESTER_LABEL:
        rows = db_conn.query(
            f"""SELECT id, year, sem, sec, day_of_week, start_time, end_time,
                      course_code, course_name, session_type, room, faculty_name,
                      course_type, branch, program
               FROM timetable_master
               WHERE year = %s AND sem = %s AND (sec IS NULL OR sec = '' OR sec = %s)
                 AND (lab_group IS NULL OR lab_group = '' OR string_to_array(lab_group, '/') && string_to_array(%s, '/'))
                 AND semester_label = %s
                 {placeholder_filter}
               ORDER BY day_of_week, start_time""",
            (year, sem, sec, lab_group or "", CURRENT_SEMESTER_LABEL),
        )
    else:
        rows = db_conn.query(
            f"""SELECT id, year, sem, sec, day_of_week, start_time, end_time,
                      course_code, course_name, session_type, room, faculty_name,
                      course_type, branch, program
               FROM timetable_master
               WHERE year = %s AND sem = %s AND (sec IS NULL OR sec = '' OR sec = %s)
                 AND (lab_group IS NULL OR lab_group = '' OR string_to_array(lab_group, '/') && string_to_array(%s, '/'))
                 {placeholder_filter}
               ORDER BY day_of_week, start_time""",
            (year, sem, sec, lab_group or ""),
        )
    return _narrow_by_dept(rows, dept)


def get_overrides(erp_id: str) -> list[dict]:
    return db_conn.query(
        """SELECT id, erp_id, kind, master_id, day_of_week, start_time, end_time,
                  course_code, course_name, session_type, room, faculty_name, note
           FROM timetable_overrides
           WHERE erp_id = %s AND is_active = TRUE
           ORDER BY day_of_week, start_time""",
        (erp_id,),
    )


def _slot_order(slot: dict) -> tuple:
    # Classes can share a slot, and the database returns those in any order.
    return slot["day_of_week"], slot["start_time"], slot["course_code"] or "", slot["id"]


def _row_to_slot(row: dict, is_custom: bool = False, override_id=None) -> dict:
    # BUG-03 support: expose the underlying master_id so overlap detection
    # can exclude a slot from colliding with the very master row it's
    # replacing. An override row (fetched via get_overrides) already carries
    # its own "master_id" column (None for a plain 'add'); a plain master
    # row, or a replace-merged dict copied from one, has no "master_id" key
    # and its "id" field IS the master id.
    master_id_val = row.get("master_id") if "master_id" in row else row.get("id")

    return {
        "id": str(override_id or row["id"]),
        "master_id": str(master_id_val) if master_id_val else None,
        "day_of_week": row["day_of_week"],
        "day": day_name(row["day_of_week"]),
        "start_time": _fmt_time(row["start_time"]),
        "end_time": _fmt_time(row["end_time"]),
        "course_code": row["course_code"],
        "course_name": row["course_name"],
        "session_type": row["session_type"],
        "room": row.get("room"),
        "faculty_name": row.get("faculty_name"),
        "course_type": row.get("course_type", ""),
        "is_custom": is_custom,
    }


def _is_elective(course_type: str) -> bool:
    """Returns True if the course_type indicates an elective."""
    return bool(course_type) and "elective" in course_type.lower()


def _get_selected_elective_ids(erp_id: str) -> set[str]:
    """Returns the set of master_ids the student has selected as their electives.
    Empty set means no preferences saved yet."""
    rows = db_conn.query(
        "SELECT master_id FROM student_elective_selections WHERE erp_id = %s",
        (erp_id,),
    )
    return {str(r["master_id"]) for r in rows}


def get_all_elective_rows(year: int, sem: int) -> list[dict]:
    """Returns elective-type master rows offered to a specific (year, sem) —
    NOT every elective in the whole database. Electives are commonly pooled
    across all sections of the same year+sem (matching the source
    timetable), so this intentionally does not filter by `sec`.

    This scoping matters: without it, a student's course_code could
    resolve to a master row belonging to a completely different cohort
    (different year/semester), and get_effective_timetable would then
    merge that unrelated class straight into their own timetable."""
    if CURRENT_SEMESTER_LABEL:
        return db_conn.query(
            """SELECT id, year, sem, sec, day_of_week, start_time, end_time,
                      course_code, course_name, session_type, room, faculty_name,
                      course_type, program, branch
               FROM timetable_master
               WHERE (course_type ILIKE '%%Elective%%' OR program ILIKE '%%Elective%%')
                 AND ((year = %s AND sem = %s) OR (year = 0 AND sem = 0))
                 AND semester_label = %s
               ORDER BY course_code, day_of_week, start_time""",
            (year, sem, CURRENT_SEMESTER_LABEL),
        )
    return db_conn.query(
        """SELECT id, year, sem, sec, day_of_week, start_time, end_time,
                  course_code, course_name, session_type, room, faculty_name,
                  course_type, program, branch
           FROM timetable_master
           WHERE (course_type ILIKE '%%Elective%%' OR program ILIKE '%%Elective%%')
             AND ((year = %s AND sem = %s) OR (year = 0 AND sem = 0))
           ORDER BY course_code, day_of_week, start_time""",
        (year, sem),
    )


def _resolve_student_scope_once(identity) -> tuple[Optional[int], Optional[int], Optional[str], Optional[str], Optional[str]]:
    """Resolve (year, sem, sec, dept, lab_group) using at most one user_identity_map query."""
    role = _field(identity, "role")
    if role != "student":
        raise TimetableForbiddenError("Only students have a personal timetable in AURA.")

    erp_id = _field(identity, "erp_id")
    dept = _field(identity, "dept")
    lab_group = _field(identity, "current_lab_group")
    year = sem = sec = None
    row_email = _field(identity, "email")
    ended = False

    if erp_id and not isinstance(identity, _CohortLookup):
        try:
            rows = db_conn.query(
                """SELECT dept, timetable_dept, current_year, current_sem, current_sec, current_lab_group, cohort_term, email
                   FROM user_identity_map WHERE erp_id = %s AND is_active = TRUE""",
                (erp_id,),
            )
            if rows:
                r = current_cohort(rows[0])
                if r is not rows[0]:
                    # The sign-in can still carry the section of the term before.
                    ended, lab_group = True, None
                year = r.get("current_year")
                sem = r.get("current_sem")
                sec = r.get("current_sec")
                dept = r.get("timetable_dept") or dept or r.get("dept")
                if not lab_group:
                    lab_group = r.get("current_lab_group")
                row_email = row_email or r.get("email")
        except Exception:
            pass

    if not ended:
        if year is None:
            year = _field(identity, "current_year")
        if sem is None:
            sem = _field(identity, "current_sem")
        if not sec:
            sec = _field(identity, "current_sec")

    if (year is None or sem is None or not sec or not dept) and erp_id:
        try:
            from api.routes.identity_routes import _infer_role_and_cohort
            inferred = _infer_role_and_cohort(row_email or f"{erp_id}@dau.ac.in")
            if inferred.get("role") == "student":
                year = year if year is not None else inferred.get("current_year")
                sem = sem if sem is not None else inferred.get("current_sem")
                sec = sec if sec else inferred.get("current_sec")
            if not dept and inferred.get("dept"):
                dept = str(inferred["dept"])
        except Exception:
            pass

    return year, sem, sec or None, (str(dept) if dept else None), (str(lab_group) if lab_group else None)


class StudentBatch:
    """Timetable reads for many students at once, for jobs that go through all of them.

    Personal rows come from three queries for the whole group. Class rows are
    read once per cohort, because classmates share them. Use one batch for one
    run of a job: it never refreshes.
    """

    def __init__(self, erp_ids) -> None:
        ids = list(erp_ids)
        self._profiles = {row["erp_id"]: current_cohort(row) for row in db_conn.query(
            """SELECT erp_id, current_year, current_sem, current_sec, current_lab_group, cohort_term, COALESCE(timetable_dept, dept) AS dept, email, role
               FROM user_identity_map WHERE erp_id = ANY(%s) AND is_active = TRUE""",
            (ids,),
        )}
        self._overrides: dict[str, list[dict]] = {}
        for row in db_conn.query(
            """SELECT id, erp_id, kind, master_id, day_of_week, start_time, end_time,
                      course_code, course_name, session_type, room, faculty_name, note
               FROM timetable_overrides
               WHERE erp_id = ANY(%s) AND is_active = TRUE
               ORDER BY day_of_week, start_time""",
            (ids,),
        ):
            self._overrides.setdefault(row["erp_id"], []).append(row)
        self._elective_ids: dict[str, set[str]] = {}
        for row in db_conn.query(
            "SELECT erp_id, master_id FROM student_elective_selections WHERE erp_id = ANY(%s)", (ids,),
        ):
            self._elective_ids.setdefault(row["erp_id"], set()).add(str(row["master_id"]))
        self._shared: dict[tuple, list] = {}

    def _once(self, read, *args) -> list:
        key = (read.__name__, *args)
        if key not in self._shared:
            self._shared[key] = read(*args)
        return self._shared[key]

    def profile(self, erp_id: str) -> Optional[dict]:
        return self._profiles.get(erp_id)

    def overrides(self, erp_id: str) -> list[dict]:
        return self._overrides.get(erp_id, [])

    def elective_ids(self, erp_id: str) -> set[str]:
        return self._elective_ids.get(erp_id, set())

    def master_rows(self, *cohort) -> list[dict]:
        return self._once(get_master_rows, *cohort)

    def elective_rows(self, year: int, sem: int) -> list[dict]:
        return self._once(get_all_elective_rows, year, sem)

    def lab_groups(self, *cohort) -> list[str]:
        return self._once(get_cohort_lab_groups, *cohort)


def any_class_starts_at(start_time: str) -> bool:
    """Whether any class, of any cohort or added by a student, starts at this time of day."""
    rows = db_conn.query(
        """SELECT EXISTS (SELECT 1 FROM timetable_master
                          WHERE start_time = %s::time AND (%s = '' OR semester_label = %s))
               OR EXISTS (SELECT 1 FROM timetable_overrides
                          WHERE start_time = %s::time AND is_active = TRUE) AS due""",
        (start_time, CURRENT_SEMESTER_LABEL or "", CURRENT_SEMESTER_LABEL or "", start_time),
    )
    return bool(rows[0]["due"])


def get_effective_timetable(identity, batch: Optional[StudentBatch] = None) -> dict:
    """Returns {"cohort": {...}, "timetable": [slot, ...], "electives_configured": bool}
    sorted by day/time, for the identity's own (year, sem, sec), merged with
    their overrides and selected electives.
    """
    erp_id = _field(identity, "erp_id")
    if batch:
        # The caller filled in the cohort from batch.profile().
        year, sem, sec = (_field(identity, name) for name in ("current_year", "current_sem", "current_sec"))
        dept, lab_group = _resolve_dept(identity), _field(identity, "current_lab_group")
    elif (
        _require_cohort is _ORIG_REQUIRE_COHORT
        and _resolve_dept is _ORIG_RESOLVE_DEPT
        and _resolve_lab_group is _ORIG_RESOLVE_LAB_GROUP
        and not isinstance(identity, _CohortLookup)
    ):
        year, sem, sec, dept, lab_group = _resolve_student_scope_once(identity)
    else:
        year, sem, sec = _require_cohort(identity, allow_incomplete=True)
        dept = _resolve_dept(identity)
        lab_group = _resolve_lab_group(identity)

    if year is None or sem is None:
        return {
            "cohort": {"year": year, "sem": sem, "sec": sec},
            "timetable": [], "is_common": True, "needs_configuration": True,
            "electives_configured": False,
            "lab_group": None,
            "lab_group_configured": False,
            "lab_groups_available": [],
        }

    # An empty section matches only the classes shared across sections.
    rows = (batch.master_rows if batch else get_master_rows)(year, sem, sec or "", dept, lab_group)
    rows = _exclude_electives(_narrow_by_course_branch_map(rows, dept))
    master_rows = {row["id"]: row for row in rows}

    overrides = (batch.overrides if batch else get_overrides)(erp_id) if erp_id else []

    # Elective filtering & inclusion
    selected_ids = (batch.elective_ids if batch else _get_selected_elective_ids)(erp_id) if erp_id else set()
    electives_configured = False
    if selected_ids:
        all_electives = (batch.elective_rows if batch else get_all_elective_rows)(year, sem)
        chosen = {erow["id"]: erow for erow in _narrow_by_dept(all_electives, dept) if str(erow["id"]) in selected_ids}
        master_rows.update(chosen)
        # Choices of an earlier term are kept, but say nothing about this one.
        electives_configured = bool(chosen)

    removed_master_ids = {o["master_id"] for o in overrides if o["kind"] == "remove" and o["master_id"]}
    replace_by_master = {o["master_id"]: o for o in overrides if o["kind"] == "replace" and o["master_id"]}
    added = [o for o in overrides if o["kind"] == "add"]

    slots: list[dict] = []
    for master_id, row in master_rows.items():
        if master_id in removed_master_ids:
            continue

        # Filter electives: skip if student has configured preferences
        # and this elective is NOT one they selected
        if electives_configured and _is_elective(row.get("course_type", "")):
            if str(master_id) not in selected_ids:
                continue

        if master_id in replace_by_master:
            override = replace_by_master[master_id]
            merged = dict(row)
            for fld in ("day_of_week", "start_time", "end_time", "course_code",
                          "course_name", "session_type", "room", "faculty_name"):
                if override.get(fld) is not None:
                    merged[fld] = override[fld]
            slots.append(_row_to_slot(merged, is_custom=True, override_id=override["id"]))
        else:
            slots.append(_row_to_slot(row))

    for override in added:
        slots.append(_row_to_slot(override, is_custom=True, override_id=override["id"]))

    slots.sort(key=_slot_order)
    lab_groups_available = (
        (batch.lab_groups if batch else get_cohort_lab_groups)(year, sem, sec or "", dept)
        if not lab_group
        else []
    )
    lab_group_missing = bool(lab_groups_available) and not lab_group
    return {
        "cohort": {"year": year, "sem": sem, "sec": sec},
        "electives_configured": electives_configured,
        "lab_group": lab_group,
        "lab_group_configured": bool(lab_group),
        "lab_groups_available": lab_groups_available,
        "timetable": slots,
        "is_common": sec is None,
        "needs_configuration": sec is None or not electives_configured or lab_group_missing,
    }



def list_my_changes(identity) -> list[dict]:
    if _field(identity, "role") != "student":
        raise TimetableForbiddenError("Only students have a personal timetable in AURA.")
    overrides = get_overrides(_field(identity, "erp_id"))
    return [
        {
            "id": str(o["id"]),
            "kind": o["kind"],
            "day": day_name(o["day_of_week"]) if o["day_of_week"] is not None else None,
            "course_code": o["course_code"],
            "note": o["note"],
        }
        for o in overrides
    ]


def _find_master_id(
    year: int,
    sem: int,
    sec: str,
    day_of_week: int,
    start_time: Optional[str],
    course_code: Optional[str],
    *,
    dept: Optional[str] = None,
    lab_group: Optional[str] = None,
    erp_id: Optional[str] = None,
    master_id: Optional[str] = None,
) -> Optional[str]:
    """The class on the student's own timetable, by its id or else by day, time and course."""
    rows = _narrow_by_course_branch_map(get_master_rows(year, sem, sec, dept, lab_group), dept)
    rows = _exclude_electives(rows)
    if erp_id:
        selected_ids = _get_selected_elective_ids(erp_id)
        if selected_ids:
            rows.extend(
                r for r in _narrow_by_dept(get_all_elective_rows(year, sem), dept)
                if str(r["id"]) in selected_ids
            )
    if master_id:
        return next((row["id"] for row in rows if str(row["id"]) == master_id), None)
    for row in rows:
        if row["day_of_week"] != day_of_week:
            continue
        if course_code and row["course_code"].lower() != course_code.lower():
            continue
        if start_time and _fmt_time(row["start_time"]) != start_time:
            continue
        return row["id"]
    return None


def _reject_overlap(
    identity,
    day_of_week: Optional[int],
    start_time: Optional[str],
    end_time: Optional[str],
    replaced_master_id=None,
) -> None:
    """Raises if these times clash with another class on the student's own timetable."""
    if day_of_week is None or not start_time or not end_time:
        return
    for slot in get_effective_timetable(identity)["timetable"]:
        if slot["day_of_week"] != day_of_week:
            continue
        if replaced_master_id is not None and slot.get("master_id") == str(replaced_master_id):
            continue
        if _slots_overlap(start_time, end_time, slot["start_time"], slot["end_time"]):
            raise TimetableError(
                f"That overlaps with {slot.get('course_code') or 'an existing class'} "
                f"({slot['start_time']}\u2013{slot['end_time']}) on {day_name(day_of_week)}.",
                status_code=409,
            )


def apply_change(
    identity,
    kind: str,
    day: Optional[str] = None,
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
    course_code: Optional[str] = None,
    course_name: Optional[str] = None,
    session_type: Optional[str] = None,
    room: Optional[str] = None,
    faculty_name: Optional[str] = None,
    note: Optional[str] = None,
    replaces: Optional[str] = None,
) -> dict:
    """Writes ONE new override row scoped to identity.erp_id. `kind` is one of
    'replace' | 'add' | 'remove'. Never accepts an erp_id/student_id argument —
    the requester can only ever edit their own timetable. `replaces` is the id of the class
    as the timetable shows it, for a change of the day, time or code that it is known by."""
    year, sem, sec = _require_cohort(identity)

    if kind not in ("replace", "add", "remove"):
        raise TimetableError("kind must be 'replace', 'add', or 'remove'.")
    if session_type and session_type not in VALID_SESSION_TYPES:
        raise TimetableError("session_type must be 'lecture', 'lab', or 'tutorial'.")

    # BUG-02 fix: validate time format before it ever reaches the DB.
    start_time = _validate_time(start_time, "start_time")
    end_time = _validate_time(end_time, "end_time")
    if start_time and end_time and _to_minutes(end_time) <= _to_minutes(start_time):
        raise TimetableError("end_time must be after start_time.")

    day_of_week = parse_day(day) if day is not None else None

    master_id = None
    if kind in ("replace", "remove"):
        if day_of_week is None:
            raise TimetableError("Please tell me which day the class you want to change is on.")
        master_id = _find_master_id(
            year, sem, sec, day_of_week, start_time, course_code,
            dept=_resolve_student_scope_once(identity)[3],
            lab_group=_resolve_lab_group(identity),
            erp_id=_field(identity, "erp_id"),
            master_id=replaces,
        )
        if master_id is None:
            raise TimetableError(
                "I couldn't find a matching class on your timetable for that day/time/course — "
                "could you double check the details?",
                status_code=404,
            )
    elif kind == "add":
        if day_of_week is None or not start_time or not end_time or not course_name:
            raise TimetableError(
                "To add a new class I need at least the day, start time, end time, and course name."
            )

    # BUG-03 fix: for 'add' and 'replace', reject a slot that overlaps an
    # existing slot on the same day in the student's *effective* timetable
    # (skipping the slot being replaced itself), so a student can't end up
    # with two classes at the same time.
    if kind in ("add", "replace"):
        _reject_overlap(identity, day_of_week, start_time, end_time, master_id if kind == "replace" else None)

    change_id = str(uuid.uuid4())
    db_conn.execute(
        """INSERT INTO timetable_overrides
             (id, erp_id, kind, master_id, day_of_week, start_time, end_time,
              course_code, course_name, session_type, room, faculty_name, note)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            change_id, _field(identity, "erp_id"), kind, master_id, day_of_week, start_time, end_time,
            course_code, course_name, session_type, room, faculty_name, note,
        ),
    )

    # change_id lets the caller take this back with clear_change.
    return {**get_effective_timetable(identity), "change_id": change_id}


def clear_change(identity, override_id: str) -> dict:
    """Soft-deletes one of the requester's OWN overrides (never another
    student's — the WHERE clause is scoped to erp_id)."""
    if _field(identity, "role") != "student":
        raise TimetableForbiddenError("Only students have a personal timetable in AURA.")
    db_conn.execute(
        """UPDATE timetable_overrides SET is_active = FALSE, updated_at = now()
           WHERE id = %s AND erp_id = %s""",
        (override_id, _field(identity, "erp_id")),
    )
    return get_effective_timetable(identity)


def restore_change(identity, override_id: str) -> dict:
    """Puts back one of the requester's OWN overrides that clear_change took off."""
    if _field(identity, "role") != "student":
        raise TimetableForbiddenError("Only students have a personal timetable in AURA.")
    erp_id = _field(identity, "erp_id")
    rows = db_conn.query(
        """SELECT kind, master_id, day_of_week, start_time, end_time
             FROM timetable_overrides
            WHERE erp_id = %s AND id = %s AND is_active = FALSE""",
        (erp_id, override_id),
    )
    if not rows:
        raise TimetableError("Timetable change not found.", status_code=404)
    change = rows[0]
    # The gap may have been filled since the change came off.
    if change["kind"] in ("add", "replace"):
        _reject_overlap(
            identity, change["day_of_week"],
            _fmt_time(change["start_time"]), _fmt_time(change["end_time"]),
            change["master_id"] if change["kind"] == "replace" else None,
        )
    db_conn.execute(
        """UPDATE timetable_overrides SET is_active = TRUE, updated_at = now()
           WHERE id = %s AND erp_id = %s""",
        (override_id, erp_id),
    )
    return get_effective_timetable(identity)


def find_slots_starting_in(
    erp_id: str, minutes_from_now: int, now: Optional[datetime.datetime] = None,
    batch: Optional[StudentBatch] = None,
) -> list[dict]:
    """Used by the notification scheduler: does this student have a class
    starting in exactly `minutes_from_now` minutes (rounded to the minute)?

    Timetable start_time values are IST wall-clock ("09:00" means 9 AM in
    Gandhinagar). The default "now" must therefore be IST too: the backend
    container is python:3.11-slim with no TZ set, i.e. UTC, so a naive
    datetime.now() compared a UTC clock against IST class times and every
    reminder fired 5.5 hours off (the reminder for an 08:30 IST class went
    out at 13:55 IST).

    Returns nothing on holidays, exam days, breaks and between terms, and uses
    the substituted weekday when the calendar swaps one (see academic_calendar).
    """
    now = now or datetime.datetime.now(_IST)
    target = now + datetime.timedelta(minutes=minutes_from_now)
    target_hm = target.strftime("%H:%M")
    target_dow = academic_calendar.class_weekday(target.date(), erp_id)
    if target_dow is None:
        return []

    rows = [batch.profile(erp_id)] if batch else db_conn.query(
        """SELECT current_year, current_sem, current_sec, current_lab_group, cohort_term, COALESCE(timetable_dept, dept) AS dept, email, role
           FROM user_identity_map WHERE erp_id = %s AND is_active = TRUE""",
        (erp_id,),
    )
    if not rows or not rows[0] or rows[0]["role"] != "student":
        return []
    profile = current_cohort(rows[0])
    yr = profile.get("current_year")
    sem = profile.get("current_sem")
    sec = profile.get("current_sec")
    dept = profile.get("dept")
    if (yr is None or sem is None or not dept) and (profile.get("email") or erp_id):
        try:
            from api.routes.identity_routes import _infer_role_and_cohort
            inferred = _infer_role_and_cohort(profile.get("email") or f"{erp_id}@dau.ac.in")
            if inferred.get("role") == "student":
                yr = yr if yr is not None else inferred.get("current_year")
                sem = sem if sem is not None else inferred.get("current_sem")
                dept = dept or inferred.get("dept")
        except Exception:
            pass
    if yr is None or sem is None or not sec:
        return []

    pseudo_identity = _CohortLookup(
        role="student",
        erp_id=erp_id,
        current_year=yr,
        current_sem=sem,
        current_sec=sec,
        current_lab_group=profile.get("current_lab_group"),
        dept=dept,
    )
    effective = get_effective_timetable(pseudo_identity, batch) if batch else get_effective_timetable(pseudo_identity)
    return [
        slot for slot in effective["timetable"]
        if slot["day_of_week"] == target_dow and slot["start_time"] == target_hm
    ]


# -- Faculty timetable (read-only, across all batches) -------------------------


def get_faculty_rows(faculty_name: str) -> list[dict]:
    """Get all master rows where faculty_name matches an exact slash-separated token."""
    where = (
        "UPPER(%s) = ANY(string_to_array(REPLACE(UPPER(COALESCE(faculty_name, '')), ' ', ''), '/'))"
        " AND NOT (COALESCE(TRIM(course_code), '') IN ('', '.') AND COALESCE(TRIM(course_name), '') IN ('', '.'))"
    )
    params: list = [faculty_name.replace(" ", "")]
    if CURRENT_SEMESTER_LABEL:
        where += " AND semester_label = %s"
        params.append(CURRENT_SEMESTER_LABEL)
    return db_conn.query(
        f"""SELECT id, year, sem, sec, day_of_week, start_time, end_time,
                  course_code, course_name, session_type, room, faculty_name,
                  batch_raw, branch, program, credits, course_type
           FROM timetable_master
           WHERE {where}
           ORDER BY day_of_week, start_time""",
        tuple(params),
    )


def class_title(slot: dict) -> str:
    """"Name (CODE)" for a reminder, or the only one of the two that there is."""
    name, code = slot.get("course_name"), slot.get("course_code")
    return f"{name} ({code})" if name and code and name != code else name or code or "Class"


def with_course_names(result: dict) -> dict:
    """Name the classes whose spreadsheet row had only a code, for display.

    The import then stores the code as the name. The course catalogue knows the real
    one. Without it the code stays, so a class never disappears over a missing name.
    """
    slots = result.get("timetable") or []

    def is_unnamed(slot: dict) -> bool:
        return bool(slot.get("course_code")) and slot.get("course_name") in (None, "", slot["course_code"])

    unnamed = sorted({s["course_code"] for s in slots if is_unnamed(s)})
    if not unnamed:
        return result
    try:
        rows = db_conn.query(
            "SELECT code, title FROM campus_entities WHERE category='course' AND code = ANY(%s) AND title <> code",
            ([code.replace(" ", "") for code in unnamed],),
        )
        names = {row["code"]: row["title"] for row in rows}
    except Exception:
        logger.warning("Course names could not be looked up", exc_info=True)
        return result
    return {**result, "timetable": [
        {**s, "course_name": names.get(s["course_code"].replace(" ", ""), s.get("course_name"))} if is_unnamed(s) else s
        for s in slots
    ]}


def get_faculty_timetable(identity) -> dict:
    """Returns the full weekly teaching schedule for a faculty member.
    Queries all classes across every batch/year/section where this
    faculty member is listed as the instructor."""
    role = _field(identity, "role")
    if role != "faculty":
        raise TimetableForbiddenError("This tool is only available to faculty members.")

    faculty_name = _resolve_faculty_initials(identity) or _field(identity, "erp_id")
    if not faculty_name:
        raise TimetableError(
            "Your faculty identifier is not set up in AURA. "
            "Please contact the administrator."
        )

    rows = get_faculty_rows(faculty_name)
    slots = []
    seen = set()
    for row in rows:
        # A shared lab is listed under each participating cohort.
        key = tuple(row.get(k) for k in ("day_of_week", "start_time", "end_time", "room", "course_code", "session_type"))
        if key in seen:
            continue
        seen.add(key)
        slot = _row_to_slot(row)
        slot["batch"] = row.get("batch_raw", "")
        slot["branch"] = row.get("branch", "")
        slot["program"] = row.get("program", "")
        slot["credits"] = row.get("credits", "")
        slot["course_type"] = row.get("course_type", "")
        slots.append(slot)

    return {
        "faculty": faculty_name,
        "total_classes_per_week": len(slots),
        "timetable": slots,
    }


def _parse_calendar_date(raw: Optional[str]) -> Optional[datetime.date]:
    """Parse YYYY-MM-DD, DD/MM/YYYY, or DD-MM-YYYY dates deterministically."""
    if not raw:
        return None
    cleaned = str(raw).strip()
    if m_iso := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", cleaned):
        try:
            return datetime.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError as exc:
            raise TimetableError(f"Invalid calendar date '{cleaned}'.") from exc
    if m_dmy := re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", cleaned):
        try:
            return datetime.date(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)))
        except ValueError as exc:
            raise TimetableError(f"Invalid calendar date '{cleaned}'.") from exc
    return None


def check_my_schedule(
    identity,
    day: Optional[str] = None,
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
    date: Optional[str] = None,
    now: Optional[datetime.datetime] = None,
) -> dict:
    """Deterministic day-filter and free/busy check over the requester's own
    effective timetable (student) or teaching schedule (faculty).

    Why this exists rather than leaving it to the model: "am I free Friday
    2-4pm" needs interval-overlap arithmetic across every row of a day, one
    shot, with no working-out shown (the agent calls the LLM in no_think
    mode) -- exactly the kind of small arithmetic task a 32B model running
    without chain-of-thought gets wrong just often enough to matter. This
    does the actual comparison in code with _slots_overlap (already used
    elsewhere in this file for the same computation on writes) and hands
    back a definite answer instead of a pile of rows to reason over.

    day: a weekday name/abbreviation (case-insensitive), "today", or
         "tomorrow". Defaults to "today".
    date: optional explicit date ("YYYY-MM-DD" or "DD/MM/YYYY") whose weekday
         and ISO date are resolved deterministically.
    start_time / end_time: "HH:MM" 24-hour. Give both to also get a
        free/busy verdict for that window; give neither to just list the
        day's classes. Giving only one is a usage error.
    now: the current instant, IST. Always supplied by the tool handler
         (trusted, server-computed) -- never accepted from the model, so
         "today"/"tomorrow" can't be spoofed. Tests may pass it directly.
    """
    role = _field(identity, "role")
    if role == "faculty":
        effective = get_faculty_timetable(identity)
    elif role == "student":
        effective = get_effective_timetable(identity)
    else:
        raise TimetableForbiddenError("Only students and faculty have a personal timetable in AURA.")

    now = now or datetime.datetime.now(_IST)
    parsed_date = _parse_calendar_date(date) if date else _parse_calendar_date(day)
    resolved_date: Optional[datetime.date] = parsed_date
    if parsed_date is not None:
        day_idx = parsed_date.weekday()
    else:
        day_text = re.sub(r"^(?:next|this)\s+", "", str(day).strip().lower()) if day else "today"
        if day_text in ("today", "aaj"):
            resolved_date = now.date()
            day_idx = now.weekday()
        elif day_text in ("tomorrow", "tommorow", "tomorow", "tmrw", "kal"):
            resolved_date = now.date() + datetime.timedelta(days=1)
            day_idx = (now.weekday() + 1) % 7
        else:
            day_idx = parse_day(day_text)
            delta = (day_idx - now.weekday()) % 7
            resolved_date = now.date() + datetime.timedelta(days=delta)

    if (start_time is None) != (end_time is None):
        raise TimetableError(
            "Give both start_time and end_time to check a specific window, or neither to just list the day."
        )
    start_time = _validate_time(start_time, "start_time")
    end_time = _validate_time(end_time, "end_time")
    if start_time is not None and _to_minutes(end_time) <= _to_minutes(start_time):
        raise TimetableError("end_time must be after start_time.")

    def classes_of(weekday):
        return sorted((s for s in effective["timetable"] if s["day_of_week"] == weekday), key=lambda s: s["start_time"])

    # Holidays, breaks and exams have no classes, and some days run on another weekday's timetable.
    erp_id = str(_field(identity, "erp_id") or "")
    runs_as = academic_calendar.class_weekday(resolved_date, erp_id)
    day_slots = [] if runs_as is None else classes_of(runs_as)

    result: dict = {
        "day": day_name(day_idx),
        "date": resolved_date.isoformat(),
        "classes": day_slots,
    }
    if runs_as is None:
        result["no_classes_because"] = academic_calendar.why_no_classes(resolved_date, erp_id)
        result["classes_in_a_normal_week"] = classes_of(day_idx)
    elif runs_as != day_idx:
        result["runs_on_the_timetable_of"] = day_name(runs_as)
    if start_time is not None:
        conflicts = [
            s for s in day_slots
            if _slots_overlap(start_time, end_time, s["start_time"], s["end_time"])
        ]
        result["window"] = {"start_time": start_time, "end_time": end_time}
        result["free"] = not conflicts
        result["conflicts"] = conflicts
    return result


# -- Any-cohort timetable lookup (read-only, not scoped to the requester) -----


_DEGREES = ("BTECH", "BSMS", "MSC", "MTECH", "PHD")


def _rows_of_programme(rows: list[dict], program: Optional[str], branch: Optional[str]) -> list[dict]:
    """The classes of the named programme and branch, or [] when none are known for them."""
    asked, asked_branch = _normalize_dept(program), _normalize_dept(branch)
    # "MSc IT" can come as a programme, as a branch, or split over both.
    degree = next((d for d in _DEGREES for text in (asked, asked_branch) if text.startswith(d)), None)
    if asked and not degree:
        asked, asked_branch = "", asked_branch or asked  # A branch in the place of the programme.
    named = asked_branch.removeprefix(degree or "") or asked.removeprefix(degree or "")

    if not named:
        # Sections and "semester 4" alone mean BTech, where nearly everyone is.
        wanted = degree or "BTECH"
        kept = [r for r in rows if _normalize_dept(r.get("program")) in ("", wanted)]
        if degree or not kept:
            return kept
        # Without a branch, only add the shared classes of the branches in this section.
        branches = {_normalize_dept(r.get("branch")) for r in kept if r["sec"]}
        return [r for r in kept if r["sec"] or not branches or _normalize_dept(r.get("branch")) in branches | {""}]

    needle = named if degree in (None, "BTECH") else degree + named
    kept = _narrow_by_dept(rows, needle)
    tagged = [r for r in rows if _normalize_dept(r.get("branch"))]
    if tagged and not any(_normalize_dept(r.get("branch")) for r in kept):
        return []
    return _narrow_by_course_branch_map(kept, needle)



def get_timetable_for_cohort(
    year: Optional[int] = None,
    sem: Optional[int] = None,
    sec: Optional[str] = None,
    branch: Optional[str] = None,
    program: Optional[str] = None,
) -> dict:
    """Read-only lookup of ANY cohort's master timetable by semester/section
    (+ optional branch/program), for chat queries like "give me the timetable
    of BTech ICT 3rd sem sec A" that are NOT about the requester's own
    schedule. Unlike get_effective_timetable, this never applies a specific
    student's personal overrides or elective picks -- it's the plain master
    schedule for whichever cohort was asked about.

    `sec` defaults to 'A' when omitted, matching the rest of the timetable
    feature's default section. Classes without a section are for all sections
    and belong to every one of them. A programme or branch that is named has to
    match: another programme's classes are never shown in its place. Electives
    are left out, because which of them a student takes is a personal choice.
    """
    if sem is None and year is not None:
        # Infer current semester from the current month:
        # Autumn (Jul-Dec) -> odd semesters; Spring (Jan-Jun) -> even semesters.
        current_month = datetime.datetime.now(_IST).month
        if 7 <= current_month <= 12:
            sem = year * 2 - 1
        else:
            sem = year * 2

    if sem is None:
        raise TimetableError(
            "Please tell me the semester (or academic year) you'd like the timetable for."
        )

    sec_norm = (sec or "A").strip().upper()

    where = ["sem = %s", "sec IN (%s, '')"]
    params: list = [int(sem), sec_norm]
    if year is not None:
        where.append("year = %s")
        params.append(int(year))
    if CURRENT_SEMESTER_LABEL:
        where.append("semester_label = %s")
        params.append(CURRENT_SEMESTER_LABEL)

    rows = db_conn.query(
        f"""SELECT id, year, sem, sec, day_of_week, start_time, end_time,
                   course_code, course_name, session_type, room, faculty_name,
                   course_type, branch, program
            FROM timetable_master
            WHERE {' AND '.join(where)}
            ORDER BY day_of_week, start_time""",
        tuple(params),
    )

    core = _exclude_electives(rows)
    has_electives = len(core) < len(rows)
    rows = _rows_of_programme(core, program, branch)
    has_section = any(r["sec"] == sec_norm for r in rows)

    if not rows:
        where_desc = f"Semester {sem}, Section '{sec_norm}'"
        if year is not None:
            where_desc = f"Year {year}, " + where_desc
        if program:
            where_desc += f", Programme '{program}'"
        if branch:
            where_desc += f", Branch '{branch}'"
        raise TimetableError(
            f"I couldn't find a timetable for {where_desc}. "
            "Double check the year/semester, branch, and section.",
            status_code=404,
        )

    slots = [_row_to_slot(r) for r in rows]
    slots.sort(key=_slot_order)
    resolved_year = rows[0].get("year", year)
    resolved_branch = next((r.get("branch") for r in rows if r.get("branch")), branch)

    return {
        "cohort": {
            "year": resolved_year,
            "sem": int(sem),
            "sec": sec_norm if has_section else None,
            "program": next((r["program"] for r in rows if r.get("program")), program),
            "branch": branch or resolved_branch,
        },
        "timetable": slots,
        **({"note": "Electives are not listed. Each student chooses their own."} if has_electives else {}),
    }


# -- Elective selection -------------------------------------------------------


def get_available_electives(identity) -> dict:
    """Returns all elective-type courses for the student's cohort, with a
    `selected` flag indicating whether the student has chosen each one.

    Courses are grouped by course_code so the student sees each elective
    once (not once per time slot). The individual time slots are nested
    under each course for reference.
    """
    year, sem, sec = _require_cohort(identity)
    erp_id = _field(identity, "erp_id")
    selected_ids = _get_selected_elective_ids(erp_id)
    electives_configured = len(selected_ids) > 0

    elective_rows = _narrow_by_dept(get_all_elective_rows(year, sem), _resolve_student_scope_once(identity)[3])
    # Group by course_code
    courses: dict[str, dict] = {}
    for row in elective_rows:
        code = row["course_code"]
        mid = str(row["id"])
        if code not in courses:
            courses[code] = {
                "course_code": code,
                "course_name": row["course_name"],
                "course_type": row.get("course_type", ""),
                "selected": mid in selected_ids if electives_configured else False,
                "slots": [],
            }
        # If any slot for this course is selected, mark the course as selected
        if electives_configured and mid in selected_ids:
            courses[code]["selected"] = True
        courses[code]["slots"].append({
            "master_id": mid,
            "day": day_name(row["day_of_week"]),
            "day_of_week": row["day_of_week"],
            "start_time": _fmt_time(row["start_time"]),
            "end_time": _fmt_time(row["end_time"]),
            "faculty_name": row.get("faculty_name", ""),
            "room": row.get("room", ""),
        })

    return {
        "cohort": {"year": year, "sem": sem, "sec": sec},
        "electives_configured": electives_configured,
        "electives": list(courses.values()),
    }


def _replace_elective_slots(erp_id, matched_ids):
    # Two simultaneous saves can otherwise interleave even inside transactions,
    # especially on first save when DELETE has no existing row to lock.
    with db_conn.get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("electives:" + erp_id,))
        cur.execute("DELETE FROM student_elective_selections WHERE erp_id = %s", (erp_id,))
        if matched_ids:
            cur.execute(
                "INSERT INTO student_elective_selections (erp_id, master_id) "
                "SELECT %s, slot_id FROM unnest(%s::uuid[]) AS slots(slot_id)",
                (erp_id, matched_ids),
            )


def save_elective_selections(identity, course_codes: list[str]) -> dict:
    """Saves the student's elective choices. Accepts a list of course_codes
    (not master_ids) -- all master slots for each selected course_code are
    automatically included.

    Replaces any previous selections entirely (idempotent).
    """
    year, sem, sec = _require_cohort(identity)
    erp_id = _field(identity, "erp_id")

    if not course_codes:
        _replace_elective_slots(erp_id, [])
        return {
            "status": "reset",
            "selected_courses": [],
            "total_slots": 0,
            "timetable": get_effective_timetable(identity),
        }

    # Resolve course_codes to master_ids — scoped to the student's own
    # (year, sem) so they can only select electives actually offered to
    # their cohort, never a course_code that happens to also exist in a
    # different year/semester's offering.
    elective_rows = _narrow_by_dept(get_all_elective_rows(year, sem), _resolve_student_scope_once(identity)[3])

    code_set = {c.strip().upper() for c in course_codes}
    matched_ids = []
    matched_codes = set()
    for row in elective_rows:
        if row["course_code"].upper() in code_set:
            matched_ids.append(str(row["id"]))
            matched_codes.add(row["course_code"].upper())

    unmatched = code_set - matched_codes
    if unmatched:
        raise TimetableError(
            f"These course codes are not available as electives: "
            f"{', '.join(sorted(unmatched))}. Use get_available_electives to see valid options."
        )

    _replace_elective_slots(erp_id, matched_ids)

    # API-02 fix: return the updated effective timetable inline so the
    # frontend doesn't need a second round trip to /timetable/me.
    return {
        "status": "saved",
        "selected_courses": sorted(matched_codes),
        "total_slots": len(matched_ids),
        "timetable": get_effective_timetable(identity),
    }


_UNSET = object()


def update_student_cohort(
    identity: Union[Any, Dict[str, Any]],
    year: Optional[int] = None,
    sem: Optional[int] = None,
    sec: Optional[str] = None,
    lab_group: Any = _UNSET,
    timetable_dept: Optional[str] = None,
) -> Dict[str, Any]:
    """Updates the student's cohort (year, semester, section) in user_identity_map."""
    role = _field(identity, "role")
    if role != "student":
        raise TimetableForbiddenError("Only students can set their cohort.")
    erp_id = _field(identity, "erp_id")

    saved = db_conn.query(
        "SELECT current_sec, cohort_term FROM user_identity_map WHERE erp_id = %s AND is_active = TRUE", (erp_id,),
    ) if CURRENT_SEMESTER_LABEL else []
    ended = bool(saved) and current_cohort(saved[0]) is not saved[0]
    cur_year, cur_sem, cur_sec = (
        None if ended else _field(identity, name) for name in ("current_year", "current_sem", "current_sec"))
    if cur_year is None or cur_sem is None or not cur_sec:
        db_year, db_sem, db_sec = _require_cohort(identity, allow_incomplete=True)
        cur_year = cur_year if cur_year is not None else db_year
        cur_sem = cur_sem if cur_sem is not None else db_sem
        cur_sec = cur_sec or db_sec

    new_year = int(year) if year is not None else cur_year
    new_sem = int(sem) if sem is not None else cur_sem
    new_sec = str(sec).strip().upper() if sec else cur_sec
    if lab_group is _UNSET:
        new_lab = None if ended else _resolve_lab_group(identity)
    elif lab_group is None or not str(lab_group).strip():
        new_lab = None
    else:
        new_lab = str(lab_group).strip().upper()

    if new_year is None or new_sem is None or not new_sec:
        raise TimetableError(
            "I don't know your full cohort yet, so I can't fill in what you didn't "
            "specify — please tell me your year, semester, and section together this first time."
        )

    # Validate against timetable_master
    # Note: we don't strictly require lab_group to match because they might not have a lab group selected yet
    section_filter = "sec = %s" if new_sec != "ALL" else "(sec = %s OR sec = '')"
    if CURRENT_SEMESTER_LABEL:
        check = db_conn.query(
            f"SELECT 1 FROM timetable_master WHERE year = %s AND sem = %s AND {section_filter} "
            "AND semester_label = %s LIMIT 1",
            (new_year, new_sem, new_sec, CURRENT_SEMESTER_LABEL),
        )
    else:
        check = db_conn.query(
            f"SELECT 1 FROM timetable_master WHERE year = %s AND sem = %s AND {section_filter} LIMIT 1",
            (new_year, new_sem, new_sec),
        )
    if not check:
        raise TimetableError(
            f"No timetable found for Year {new_year}, Semester {new_sem}, Section '{new_sec}'.",
            status_code=404,
        )

    db_conn.execute(
        """UPDATE user_identity_map SET current_year = %s, current_sem = %s, current_sec = %s,
           current_lab_group = CASE WHEN %s THEN current_lab_group ELSE %s END,
           timetable_dept = COALESCE(%s, timetable_dept), cohort_term = %s
           WHERE erp_id = %s""",
        (new_year, new_sem, new_sec, lab_group is _UNSET and not ended, new_lab, timetable_dept,
         CURRENT_SEMESTER_LABEL or None, erp_id),
    )

    if isinstance(identity, dict):
        identity["current_year"] = new_year
        identity["current_sem"] = new_sem
        identity["current_sec"] = new_sec
        identity["current_lab_group"] = new_lab
    else:
        setattr(identity, "current_year", new_year)
        setattr(identity, "current_sem", new_sem)
        setattr(identity, "current_sec", new_sec)
        setattr(identity, "current_lab_group", new_lab)

    return {
        "status": "updated",
        "cohort": {"year": new_year, "sem": new_sem, "sec": new_sec},
        "message": f"Successfully updated your cohort to Year {new_year}, Semester {new_sem}, Section {new_sec}.",
        "timetable": get_effective_timetable(identity),
    }


_ORIG_REQUIRE_COHORT = _require_cohort
_ORIG_RESOLVE_DEPT = _resolve_dept
_ORIG_RESOLVE_LAB_GROUP = _resolve_lab_group
_ORIG_LIST_MY_CHANGES = list_my_changes
