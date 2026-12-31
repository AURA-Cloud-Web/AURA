"""Trusted identity & faculty directory resolver for Phase 4 multi-user coordination.

Bridges:
  - PostgreSQL `user_identity_map` (active signed-in students & faculty)
  - `server/api/faculty_emails.json` and `server/api/faculty_initials.json`
  - `data/faculty/faculty_name_abbreviations_raw.txt` (canonical full name <-> initials)
  - `timetable_master` (course instructors & student cohort courses)
  - Optional `ERPConnector` (when `ERP_DB_HOST` is configured; clean local fallback when unset)

Security & privacy invariants:
  - Guests and unauthenticated callers are always denied.
  - Ambiguous name queries NEVER guess silently — they raise `AmbiguousParticipantError`
    with safe candidate metadata for explicit user disambiguation.
  - Student-to-student searches expose only minimal scheduling directory fields
    (`erp_id`, `display_name`, `role`, `department`, `calendar_linked`), never
    academic records, grades, or private calendar metadata.
"""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import db.connection as db_conn

from ..google_calendar import token_vault
from . import service
from .booking_schemas import DirectoryParticipant

logger = logging.getLogger("aura.timetable.directory")

_SERVER_ROOT = Path(__file__).resolve().parents[3]  # .../server
_REPO_ROOT = _SERVER_ROOT.parent
_FACULTY_EMAILS_PATH = _SERVER_ROOT / "api" / "faculty_emails.json"
_FACULTY_INITIALS_PATH = _SERVER_ROOT / "api" / "faculty_initials.json"
_FACULTY_ABBREV_PATH = _REPO_ROOT / "data" / "faculty" / "faculty_name_abbreviations_raw.txt"
_LEGEND_ROW_RE = re.compile(r"^(.+?)\s*\(([A-Za-z0-9]+)\)\s*([A-Za-z0-9]*)$")
_STUDENT_ID_RE = re.compile(r"^\d{9}$")


class DirectoryError(Exception):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class ParticipantNotFoundError(DirectoryError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=404)


class AmbiguousParticipantError(DirectoryError):
    def __init__(self, query: str, candidates: list[DirectoryParticipant]) -> None:
        self.query = query
        self.candidates = candidates
        names = ", ".join(f"{c.display_name} ({c.faculty_initials or c.erp_id})" for c in candidates[:5])
        super().__init__(
            f"Multiple matches found for '{query}': {names}. Please specify which one you mean.",
            status_code=409,
        )


def _humanize_email_prefix(prefix: str) -> str:
    tokens = [t for t in re.split(r"[._\-]+", prefix.strip()) if t]
    if not tokens:
        return prefix
    return " ".join(t.capitalize() for t in tokens)


@lru_cache(maxsize=1)
def _load_faculty_static_catalog() -> tuple[set[str], dict[str, str], dict[str, str], dict[str, list[str]]]:
    """Return (faculty_emails, prefix_to_initials, initials_to_fullname, initials_to_prefixes)."""
    emails: set[str] = set()
    if _FACULTY_EMAILS_PATH.is_file():
        try:
            emails = {str(x).strip().lower() for x in json.loads(_FACULTY_EMAILS_PATH.read_text(encoding="utf-8"))}
        except Exception:
            logger.warning("Could not load %s", _FACULTY_EMAILS_PATH, exc_info=True)

    prefix_to_initials: dict[str, str] = {}
    if _FACULTY_INITIALS_PATH.is_file():
        try:
            raw_map = json.loads(_FACULTY_INITIALS_PATH.read_text(encoding="utf-8"))
            if isinstance(raw_map, dict):
                prefix_to_initials = {
                    str(k).strip().lower(): str(v).strip().upper()
                    for k, v in raw_map.items()
                    if str(k).strip() and str(v).strip()
                }
        except Exception:
            logger.warning("Could not load %s", _FACULTY_INITIALS_PATH, exc_info=True)

    initials_to_fullname: dict[str, str] = {}
    if _FACULTY_ABBREV_PATH.is_file():
        try:
            for line in _FACULTY_ABBREV_PATH.read_text(encoding="utf-8").splitlines():
                m = _LEGEND_ROW_RE.match(line.strip())
                if not m:
                    continue
                full_name, initials, short = m.group(1).strip(), m.group(2).strip().upper(), m.group(3).strip().upper()
                key = short or initials
                if key and full_name and key != "VF":
                    initials_to_fullname.setdefault(key, full_name)
                if initials and full_name and initials != "VF":
                    initials_to_fullname.setdefault(initials, full_name)
        except Exception:
            logger.warning("Could not load %s", _FACULTY_ABBREV_PATH, exc_info=True)

    initials_to_prefixes: dict[str, list[str]] = {}
    for prefix, init in prefix_to_initials.items():
        initials_to_prefixes.setdefault(init, []).append(prefix)
    for init, plist in initials_to_prefixes.items():
        plist.sort(key=lambda p: (0 if "." in p else 1, -len(p), p))

    return emails, prefix_to_initials, initials_to_fullname, initials_to_prefixes


def _query_identity_map(role_filter: str | None = None) -> list[dict[str, Any]]:
    if not token_vault.uses_postgres():
        return []
    try:
        if role_filter:
            return db_conn.query(
                """SELECT erp_id, email, role, dept, full_name, faculty_initials
                   FROM user_identity_map
                   WHERE is_active = TRUE AND role = %s
                   ORDER BY erp_id""",
                (role_filter,),
            )
        return db_conn.query(
            """SELECT erp_id, email, role, dept, full_name, faculty_initials
               FROM user_identity_map
               WHERE is_active = TRUE AND role IN ('student', 'faculty', 'admin')
               ORDER BY erp_id""",
        )
    except Exception:
        logger.debug("user_identity_map query failed in directory_service", exc_info=True)
        return []


def _faculty_courses_from_timetable() -> dict[str, list[str]]:
    """Map uppercase faculty_initials -> sorted distinct course_codes from timetable_master."""
    if not token_vault.uses_postgres():
        return {}
    try:
        if service.CURRENT_SEMESTER_LABEL:
            rows = db_conn.query(
                """SELECT DISTINCT faculty_name, course_code
                   FROM timetable_master
                   WHERE semester_label = %s
                     AND faculty_name IS NOT NULL AND faculty_name <> ''""",
                (service.CURRENT_SEMESTER_LABEL,),
            )
        else:
            rows = db_conn.query(
                """SELECT DISTINCT faculty_name, course_code
                   FROM timetable_master
                   WHERE faculty_name IS NOT NULL AND faculty_name <> ''"""
            )
    except Exception:  # noqa: BLE001 -- optional timetable lookup degrades to empty map
        return {}

    by_init: dict[str, set[str]] = {}
    for r in rows:
        raw_fac = str(r.get("faculty_name") or "").replace(" ", "")
        code = str(r.get("course_code") or "").strip().upper()
        if not raw_fac or not code:
            continue
        for token in raw_fac.split("/"):
            tok = token.strip().upper()
            if tok:
                by_init.setdefault(tok, set()).add(code)
    return {k: sorted(v) for k, v in by_init.items()}


def _published_office_hours_faculty_ids() -> set[str]:
    try:
        with token_vault._connect() as conn:
            if token_vault.uses_postgres():
                rows = conn.execute(
                    "SELECT DISTINCT faculty_erp_id FROM gcal_faculty_availability_rules WHERE is_active = TRUE"
                ).fetchall()
            else:
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gcal_faculty_availability_rules'"
                ).fetchone()
                if not exists:
                    return set()
                rows = conn.execute(
                    "SELECT DISTINCT faculty_erp_id FROM gcal_faculty_availability_rules WHERE is_active = 1"
                ).fetchall()
            return {str(r["faculty_erp_id"]) for r in rows if r["faculty_erp_id"]}
    except Exception:  # noqa: BLE001 -- optional office-hours lookup degrades to empty set
        return set()


def _safe_calendar_flags(erp_id: str) -> tuple[bool, bool]:
    try:
        linked = bool(token_vault.is_linked(erp_id))
        write = bool(linked and token_vault.has_write_scope(erp_id))
        return linked, write
    except Exception:  # noqa: BLE001 -- token vault failure degrades to unlinked
        return False, False


def _all_calendar_flags_map() -> dict[str, tuple[bool, bool]] | None:
    """Batch-load `{erp_id: (linked, write_scope)}` in a single vault query unless mocked."""
    if (
        token_vault.is_linked is not token_vault._ORIG_IS_LINKED
        or token_vault.has_write_scope is not token_vault._ORIG_HAS_WRITE_SCOPE
    ):
        return None
    try:
        with token_vault._connect() as conn:
            rows = conn.execute("SELECT erp_id, scope FROM gcal_tokens").fetchall()
        return {
            str(r["erp_id"]).strip(): (True, r["scope"] == token_vault.SCOPE_EVENTS)
            for r in rows
            if r["erp_id"]
        }
    except Exception:  # noqa: BLE001 -- batch token vault lookup falls back per-user
        return None


def _build_faculty_catalog() -> list[DirectoryParticipant]:
    """Build deduplicated canonical faculty directory combining DB + static maps."""
    _emails, prefix_to_initials, initials_to_fullname, initials_to_prefixes = _load_faculty_static_catalog()
    courses_by_init = _faculty_courses_from_timetable()
    office_hour_ids = _published_office_hours_faculty_ids()
    cal_flags_map = _all_calendar_flags_map()

    by_erp: dict[str, DirectoryParticipant] = {}
    seen_initials: set[str] = set()
    seen_prefixes: set[str] = set()

    # 1. Registered faculty rows from user_identity_map take authoritative precedence.
    for row in _query_identity_map("faculty"):
        erp_id = str(row["erp_id"]).strip()
        email = str(row.get("email") or "").strip().lower() or None
        prefix = email.split("@", 1)[0].lower() if email and "@" in email else ""
        init = (row.get("faculty_initials") or prefix_to_initials.get(prefix) or "").strip().upper() or None
        if init:
            seen_initials.add(init)
            for p in initials_to_prefixes.get(init, []):
                seen_prefixes.add(p)
        if prefix:
            seen_prefixes.add(prefix)
        display_name = (
            (row.get("full_name") or "").strip()
            or (initials_to_fullname.get(init, "") if init else "")
            or (_humanize_email_prefix(prefix) if prefix else erp_id)
        )
        linked, write_scope = (
            cal_flags_map.get(erp_id, (False, False))
            if cal_flags_map is not None
            else _safe_calendar_flags(erp_id)
        )
        by_erp[erp_id] = DirectoryParticipant(
            erp_id=erp_id,
            role="faculty",
            display_name=display_name,
            email=email,
            department=(row.get("dept") or "ICT"),
            faculty_initials=init,
            courses_taught=courses_by_init.get(init, []) if init else [],
            calendar_linked=linked,
            has_write_scope=write_scope,
            has_office_hours=(erp_id in office_hour_ids),
        )

    # 2. Synthesize directory entries for known faculty initials not yet signed into user_identity_map.
    for init, prefixes in sorted(initials_to_prefixes.items()):
        if init in seen_initials:
            continue
        if any(p in seen_prefixes for p in prefixes):
            continue
        canonical_prefix = prefixes[0]
        erp_id = f"FAC_{canonical_prefix.upper()}"
        if erp_id in by_erp:
            continue
        display_name = initials_to_fullname.get(init) or _humanize_email_prefix(canonical_prefix)
        linked, write_scope = (
            cal_flags_map.get(erp_id, (False, False))
            if cal_flags_map is not None
            else _safe_calendar_flags(erp_id)
        )
        by_erp[erp_id] = DirectoryParticipant(
            erp_id=erp_id,
            role="faculty",
            display_name=display_name,
            email=f"{canonical_prefix}@dau.ac.in",
            department="ICT",
            faculty_initials=init,
            courses_taught=courses_by_init.get(init, []),
            calendar_linked=linked,
            has_write_scope=write_scope,
            has_office_hours=(erp_id in office_hour_ids),
        )

    return sorted(by_erp.values(), key=lambda p: (p.display_name.lower(), p.erp_id))


def _faculty_aliases(fac: DirectoryParticipant) -> set[str]:
    _, _, _, initials_to_prefixes = _load_faculty_static_catalog()
    aliases: set[str] = {
        fac.erp_id.upper(),
        fac.display_name.lower(),
    }
    if fac.email:
        aliases.add(fac.email.lower())
        aliases.add(fac.email.split("@", 1)[0].lower())
    if fac.faculty_initials:
        aliases.add(fac.faculty_initials.upper())
        for p in initials_to_prefixes.get(fac.faculty_initials.upper(), []):
            aliases.add(p.lower())
            aliases.add(f"FAC_{p.upper()}")
            aliases.add(f"{p.lower()}@dau.ac.in")
    return aliases


def _score_faculty_match(fac: DirectoryParticipant, query: str) -> int:
    q = query.strip()
    q_low = q.lower()
    q_up = q.upper()
    q_clean = re.sub(r"^(?:prof\.?|professor|dr\.?)\s+", "", q_low, flags=re.IGNORECASE).strip()

    if q_up == fac.erp_id.upper() or (fac.email and q_low == fac.email.lower()):
        return 100
    if fac.faculty_initials and q_up == fac.faculty_initials.upper():
        return 98
    if q_clean in _faculty_aliases(fac) or q_up in _faculty_aliases(fac):
        return 95
    name_low = fac.display_name.lower()
    if q_clean == name_low:
        return 95
    if q_clean and q_clean in name_low:
        # Full word boundary match scores higher than substring.
        if re.search(r"\b" + re.escape(q_clean) + r"\b", name_low):
            return 85
        return 70
    tokens = [t for t in re.split(r"\s+", q_clean) if len(t) >= 2]
    if tokens and all(t in name_low for t in tokens):
        return 75
    for code in fac.courses_taught:
        if q_up == code.upper():
            return 60
    return 0


def resolve_faculty(
    query: str,
    *,
    requester_identity: Any = None,
    allow_ambiguous: bool = False,
) -> DirectoryParticipant | list[DirectoryParticipant]:
    """Resolve a faculty member by erp_id, email, initials, or name using trusted data."""
    if requester_identity is not None:
        req_role = str(service.field(requester_identity, "role") or "").strip().lower()
        req_erp = str(service.field(requester_identity, "erp_id") or "").strip()
        if not req_erp or req_role not in ("student", "faculty", "admin"):
            raise DirectoryError("Authentication required to resolve faculty.", status_code=403)

    cleaned = str(query or "").strip()
    if not cleaned:
        raise DirectoryError("Faculty query must not be empty.", status_code=400)

    catalog = _build_faculty_catalog()
    scored: list[tuple[int, DirectoryParticipant]] = []
    for fac in catalog:
        score = _score_faculty_match(fac, cleaned)
        if score > 0:
            scored.append((score, fac))

    # Also consult ERPConnector when available if query looks like an employee_id or email prefix.
    if not scored:
        try:
            from erp_connector import ERPConnector
            erp = ERPConnector()
            if erp.available:
                rows = erp.get_faculty_courses(cleaned)
                if rows:
                    linked, write_scope = _safe_calendar_flags(cleaned)
                    match = DirectoryParticipant(
                        erp_id=cleaned,
                        role="faculty",
                        display_name=cleaned,
                        department=None,
                        courses_taught=sorted({str(r["course_code"]) for r in rows if r.get("course_code")}),
                        calendar_linked=linked,
                        has_write_scope=write_scope,
                        has_office_hours=(cleaned in _published_office_hours_faculty_ids()),
                    )
                    scored.append((90, match))
        except Exception:
            logger.debug("ERP fallback lookup failed for faculty %r", cleaned, exc_info=True)

    if not scored:
        raise ParticipantNotFoundError(f"Could not find a verified faculty member matching '{cleaned}'.")

    scored.sort(key=lambda item: (-item[0], item[1].display_name.lower(), item[1].erp_id))
    top_score = scored[0][0]
    top_matches = [fac for sc, fac in scored if sc == top_score or (top_score >= 90 and sc >= 90)]

    if len(top_matches) > 1:
        if allow_ambiguous:
            return top_matches
        raise AmbiguousParticipantError(cleaned, top_matches)

    fac = top_matches[0]
    if requester_identity is not None and service.field(requester_identity, "role") == "student":
        tags = _student_faculty_relationship_tags(requester_identity, fac)
        if tags:
            fac = fac.model_copy(update={"relationship_tags": tags})
    return fac


def _student_faculty_relationship_tags(
    student_identity: Any,
    fac: DirectoryParticipant,
    *,
    preloaded_timetable: dict[str, Any] | None = None,
) -> list[str]:
    tags: list[str] = []
    student_erp = str(service.field(student_identity, "erp_id") or "").strip()
    if not student_erp:
        return tags

    # 1. Check ERP relationships if available.
    try:
        from erp_connector import ERPConnector
        erp = ERPConnector()
        candidates = [fac.erp_id]
        if fac.faculty_initials:
            candidates.append(fac.faculty_initials)
        for fid in dict.fromkeys(candidates):
            if erp.get_shared_courses(fid, student_erp):
                tags.append("course_instructor")
            if erp.is_advisee(fid, student_erp):
                tags.append("faculty_advisor")
            btp = erp.get_btp_students(fid)
            if any(str(b.get("student_roll")) == student_erp for b in btp):
                tags.append("btp_guide")
            mentees = erp.get_exploration_mentees(fid)
            if any(str(m.get("student_roll")) == student_erp for m in mentees):
                tags.append("exploration_mentor")
    except Exception:
        logger.debug("ERP relationship lookup failed", exc_info=True)

    # 2. Local fallback via student's effective timetable.
    if fac.faculty_initials and "course_instructor" not in tags:
        try:
            eff = preloaded_timetable if preloaded_timetable is not None else service.get_effective_timetable(student_identity)
            target_init = fac.faculty_initials.upper()
            for slot in eff.get("timetable") or []:
                raw_fac = str(slot.get("faculty_name") or "").replace(" ", "").upper()
                if target_init in raw_fac.split("/"):
                    tags.append("course_instructor")
                    break
        except Exception:
            logger.debug("Effective timetable relationship lookup failed", exc_info=True)

    if fac.has_office_hours:
        tags.append("published_office_hours")

    return list(dict.fromkeys(tags))


def verify_relationship_or_availability_access(
    requester_identity: Any,
    faculty_erp_id: str,
) -> tuple[bool, str]:
    """Authorize whether `requester_identity` may query `faculty_erp_id` availability slots.

    Returns `(allowed, reason_or_relationship)`.
    - Guests or missing identity are always rejected.
    - Faculty and admins are allowed.
    - Students are allowed when ANY trusted relationship exists:
      ERP shared course / BTP guide / advisee / exploration mentor, local
      effective timetable match, OR explicit published faculty office hours.
    """
    role = str(service.field(requester_identity, "role") or "").strip()
    req_erp = str(service.field(requester_identity, "erp_id") or "").strip()
    target_id = str(faculty_erp_id or "").strip()

    if not req_erp or role not in ("student", "faculty", "admin"):
        return False, "Sign in with a student or faculty account to view availability."
    if not target_id:
        return False, "Missing faculty identifier."
    if role in ("faculty", "admin"):
        return True, role

    # Direct ERP checks first (preserves test mocks on ERPConnector methods).
    try:
        from erp_connector import ERPConnector
        erp = ERPConnector()
        if erp.get_shared_courses(target_id, req_erp):
            return True, "erp_shared_course"
        btp = erp.get_btp_students(target_id)
        if any(str(b.get("student_roll")) == req_erp for b in btp):
            return True, "erp_btp_guide"
        if erp.is_advisee(target_id, req_erp):
            return True, "erp_advisee"
        mentees = erp.get_exploration_mentees(target_id)
        if any(str(m.get("student_roll")) == req_erp for m in mentees):
            return True, "erp_exploration_mentor"
    except Exception:
        logger.debug("ERP relationship check failed", exc_info=True)

    # Check published office hours explicitly configured by this faculty member.
    if target_id in _published_office_hours_faculty_ids():
        return True, "published_office_hours"

    # Local fallback: check student's effective timetable against resolved faculty initials.
    try:
        fac = resolve_faculty(target_id)
        assert isinstance(fac, DirectoryParticipant)
        if fac.faculty_initials:
            eff = service.get_effective_timetable(requester_identity)
            target_init = fac.faculty_initials.upper()
            for slot in eff.get("timetable") or []:
                raw_fac = str(slot.get("faculty_name") or "").replace(" ", "").upper()
                if target_init in raw_fac.split("/"):
                    return True, "timetable_course_instructor"
        if fac.erp_id in _published_office_hours_faculty_ids():
            return True, "published_office_hours"
    except DirectoryError:
        pass
    except Exception:
        logger.debug("Local timetable relationship check failed", exc_info=True)

    return False, "You can only view slots for faculty in your enrolled courses, your advisor/guide, or faculty with published office hours."


def _course_codes(person: Any) -> set[str]:
    try:
        slots = service.get_effective_timetable(person).get("timetable") or []
    except Exception:
        logger.debug("No timetable to compare", exc_info=True)
        return set()
    return {str(slot.get("course_code") or "").strip().upper() for slot in slots} - {""}


def require_free_time_access(requester_identity: Any, people: list[DirectoryParticipant]) -> None:
    """Refuse to compare the free time of someone the requester has no tie to.

    Professors and admins may compare anyone's. A student may compare that of a professor
    whose availability they can see, and that of students who take a course with them.
    """
    if str(service.field(requester_identity, "role") or "").strip() in ("faculty", "admin"):
        return
    requester = str(service.field(requester_identity, "erp_id") or "").strip()
    own_courses: set[str] | None = None
    for person in people:
        if person.erp_id == requester:
            continue
        if person.role == "faculty":
            allowed, reason = verify_relationship_or_availability_access(requester_identity, person.erp_id)
        else:
            if own_courses is None:
                own_courses = _course_codes(requester_identity)
            theirs = _course_codes(
                {"erp_id": person.erp_id, "role": "student", "email": person.email, "dept": person.department}
            )
            allowed = bool(own_courses & theirs)
            reason = (
                "You can only compare free times with students who take a course with you. "
                "You can still send others a meeting request."
            )
        if not allowed:
            raise DirectoryError(reason, status_code=403)


def _build_student_directory() -> list[DirectoryParticipant]:
    out: list[DirectoryParticipant] = []
    cal_flags_map = _all_calendar_flags_map()
    for row in _query_identity_map("student"):
        erp_id = str(row["erp_id"]).strip()
        email = str(row.get("email") or "").strip().lower() or None
        full_name = (row.get("full_name") or "").strip() or erp_id
        linked, write_scope = (
            cal_flags_map.get(erp_id, (False, False))
            if cal_flags_map is not None
            else _safe_calendar_flags(erp_id)
        )
        out.append(
            DirectoryParticipant(
                erp_id=erp_id,
                role="student",
                display_name=full_name,
                email=email,
                department=row.get("dept"),
                calendar_linked=linked,
                has_write_scope=write_scope,
            )
        )
    return out


def resolve_participant(
    query: str,
    *,
    requester_identity: Any = None,
) -> DirectoryParticipant:
    """Resolve a single participant (faculty or student) by id, email, initials, or unique name."""
    cleaned = str(query or "").strip()
    if not cleaned:
        raise DirectoryError("Participant identifier must not be empty.", status_code=400)

    if requester_identity is not None:
        req_role = str(service.field(requester_identity, "role") or "").strip()
        if req_role not in ("student", "faculty", "admin"):
            raise DirectoryError("Authentication required to resolve participants.", status_code=403)

    # Exact 9-digit student roll or @dau.ac.in student email.
    prefix = cleaned.split("@", 1)[0].lower() if "@" in cleaned else ""
    if _STUDENT_ID_RE.match(cleaned) or (_STUDENT_ID_RE.match(prefix) and cleaned.lower().endswith("@dau.ac.in")):
        roll = prefix or cleaned
        for st in _build_student_directory():
            if st.erp_id == roll:
                return st
        linked, write_scope = _safe_calendar_flags(roll)
        full_name = roll
        try:
            from erp_connector import ERPConnector
            erp = ERPConnector()
            if erp.available:
                prof = erp.get_student_profile(roll)
                if prof and prof.get("full_name"):
                    full_name = str(prof["full_name"])
        except Exception:
            logger.debug("ERP student profile lookup failed", exc_info=True)
        return DirectoryParticipant(
            erp_id=roll,
            role="student",
            display_name=full_name,
            email=f"{roll}@dau.ac.in",
            calendar_linked=linked,
            has_write_scope=write_scope,
        )

    # Try faculty catalog first.
    try:
        fac = resolve_faculty(cleaned, requester_identity=requester_identity)
        if isinstance(fac, DirectoryParticipant):
            return fac
    except ParticipantNotFoundError:
        pass

    # Search active students in user_identity_map.
    q_low = cleaned.lower()
    student_matches = [
        st for st in _build_student_directory()
        if st.erp_id.lower() == q_low
        or (st.email and st.email.lower() == q_low)
        or q_low in st.display_name.lower()
    ]
    if len(student_matches) == 1:
        return student_matches[0]
    if len(student_matches) > 1:
        exact = [
            st for st in student_matches
            if st.erp_id.lower() == q_low
            or (st.email and st.email.lower() == q_low)
            or st.display_name.lower() == q_low
        ]
        if len(exact) == 1:
            return exact[0]
        raise AmbiguousParticipantError(cleaned, exact or student_matches)

    raise ParticipantNotFoundError(f"Could not find a verified DAU user matching '{cleaned}'.")


def resolve_participants(
    requester_identity: Any,
    queries: list[str],
) -> list[DirectoryParticipant]:
    """Resolve multiple participant identifiers/names into deduplicated DirectoryParticipants."""
    resolved: list[DirectoryParticipant] = []
    seen: set[str] = set()
    for q in queries:
        part = resolve_participant(q, requester_identity=requester_identity)
        if part.erp_id not in seen:
            seen.add(part.erp_id)
            resolved.append(part)
    return resolved


def search_directory(
    requester_identity: Any,
    query: str = "",
    *,
    role: Literal["faculty", "student", "all"] | None = "all",
    limit: int = 20,
) -> list[DirectoryParticipant]:
    """Search verified DAU faculty and students for scheduling UI autocomplete."""
    req_role = str(service.field(requester_identity, "role") or "").strip()
    if req_role not in ("student", "faculty", "admin"):
        raise DirectoryError("Authentication required to search directory.", status_code=403)

    safe_limit = max(1, min(int(limit), 50))
    q_clean = str(query or "").strip()
    results: list[DirectoryParticipant] = []

    if role in ("all", "faculty", None):
        fac_catalog = _build_faculty_catalog()
        if q_clean:
            scored = [(sc, f) for f in fac_catalog if (sc := _score_faculty_match(f, q_clean)) > 0]
            scored.sort(key=lambda item: (-item[0], item[1].display_name.lower()))
            fac_hits = [f for _, f in scored]
        else:
            fac_hits = fac_catalog
        sliced_fac = fac_hits[:safe_limit]
        preloaded_tt: dict[str, Any] | None = None
        if req_role == "student" and sliced_fac:
            try:
                preloaded_tt = service.get_effective_timetable(requester_identity)
            except Exception:  # noqa: BLE001 -- timetable preloading is optional for directory search
                preloaded_tt = None
        for fac in sliced_fac:
            if req_role == "student":
                tags = _student_faculty_relationship_tags(
                    requester_identity,
                    fac,
                    preloaded_timetable=preloaded_tt,
                )
                if tags:
                    fac = fac.model_copy(update={"relationship_tags": tags})
            results.append(fac)

    if role in ("all", "student", None) and req_role in ("faculty", "admin"):
        students = _build_student_directory()
        q_low = q_clean.lower()
        for st in students:
            if not q_low or q_low in st.erp_id.lower() or (st.email and q_low in st.email.lower()) or q_low in st.display_name.lower():
                results.append(st)

    return results[:safe_limit]
