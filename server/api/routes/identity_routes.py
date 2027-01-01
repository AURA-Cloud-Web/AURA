"""
identity_routes.py — Internal identity resolution endpoint.

Exposes exactly one endpoint:
  GET /internal/resolve-identity?email=<institutional_email>

Called exclusively by Next.js (inside the NextAuth jwt() callback) once
per user login to resolve a Google email into the ERP identity AURA needs.
Never called by a browser directly.

Security:
  - Requires X-Internal-Secret header matching INTERNAL_RESOLVE_SECRET env var.
  - Optional INTERNAL_RESOLVE_ALLOWLIST (comma-separated IPs/CIDRs).
  - Should be network-restricted to the Next.js server IP in production
    (nginx/firewall rule); the secret header is defense-in-depth.
  - Validates that the email domain is @dau.ac.in before
    doing any DB lookup.

Returns:
  { "erp_id": "202301234", "role": "student", "is_admin": false, "department": "ICT",
    "full_name": "Parth Agrawal", "current_year": 3, "current_sem": 5,
    "current_sec": null, "faculty_initials": null }

  full_name/current_year/current_sem/current_sec are only populated for
  students; faculty_initials is only populated for faculty (see
  FACULTY_INITIALS below). All of these are used purely to render the
  correct timetable — they are never used for authorization decisions
  (the ERP DB remains the source of truth for anything academic).

Next.js uses this to populate the jwt() callback, then mints the internal
JWT that FastAPI's require_identity() verifies on every chat request.
"""

import ipaddress
import json
import logging
import os
import re
import secrets
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request

import db.connection as db_conn
from access_control import bindings_grant_admin
from api import devices, two_factor
from api.academic_scope_persist import programme_duration, upsert_student_academic_scope
from pipeline.india_time import now_ist
from pipeline.timetable.service import current_cohort

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal", tags=["internal"])


def _persist_student_scope(erp_id: str, role: str, dept) -> None:
    """Best-effort write of AcademicScope tables after identity resolve."""
    if role != "student" or not erp_id:
        return
    try:
        upsert_student_academic_scope(erp_id=erp_id, dept=dept)
    except Exception as exc:
        logger.warning("Failed to persist academic scope for %s: %s", erp_id, exc)

INTERNAL_RESOLVE_SECRET = os.environ.get("INTERNAL_RESOLVE_SECRET", "")
ALLOWED_DOMAINS = {"dau.ac.in"}

# Load pre-compiled faculty email prefixes on startup
FACULTY_EMAILS_PATH = Path(__file__).resolve().parent.parent / "faculty_emails.json"
FACULTY_EMAILS: set[str] = set()
if FACULTY_EMAILS_PATH.exists():
    try:
        with open(FACULTY_EMAILS_PATH, "r", encoding="utf-8") as f:
            FACULTY_EMAILS = set(json.load(f))
    except Exception as e:
        logger.warning("Failed to load faculty_emails.json: %s", e)

# Load pre-compiled email-prefix -> faculty-initials map on startup. See
# scripts/build_faculty_initials.py for how this is derived (from the
# faculty-wise timetable doc, cross-referenced against FACULTY_EMAILS
# above). A prefix in FACULTY_EMAILS but absent here just means we don't
# yet have a confident initials mapping for that person -- resolve_identity
# still logs them in as faculty, they just get no personal schedule until
# the mapping is extended.
FACULTY_INITIALS_PATH = Path(__file__).resolve().parent.parent / "faculty_initials.json"
FACULTY_INITIALS: dict[str, str] = {}
if FACULTY_INITIALS_PATH.exists():
    try:
        with open(FACULTY_INITIALS_PATH, "r", encoding="utf-8") as f:
            FACULTY_INITIALS = json.load(f)
    except Exception as e:
        logger.warning("Failed to load faculty_initials.json: %s", e)


def _allowlist() -> list[str]:
    raw = os.environ.get("INTERNAL_RESOLVE_ALLOWLIST", "").strip()
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def _client_ip(request: Request) -> str:
    # Prefer the direct peer (request.client.host). Do NOT trust X-Forwarded-For
    # here — when the backend is reached without a trusted reverse-proxy hop
    # (or if host port 8000 were ever published), forged XFF would bypass the
    # allowlist. Nginx still sets XFF for logging; allowlist uses the TCP peer.
    if request.client:
        return request.client.host
    return ""


def _ip_allowed(client_ip: str, entries: list[str]) -> bool:
    if not client_ip:
        return False
    try:
        addr = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    for entry in entries:
        try:
            if "/" in entry:
                if addr in ipaddress.ip_network(entry, strict=False):
                    return True
            elif addr == ipaddress.ip_address(entry):
                return True
        except ValueError:
            continue
    return False


def _validate_secret(
    request: Request,
    x_internal_secret: str = Header(..., alias="X-Internal-Secret"),
) -> None:
    """Validates X-Internal-Secret and optional IP allowlist."""
    if not INTERNAL_RESOLVE_SECRET:
        raise HTTPException(
            status_code=500,
            detail="INTERNAL_RESOLVE_SECRET is not configured on the server.",
        )
    if not secrets.compare_digest(x_internal_secret, INTERNAL_RESOLVE_SECRET):
        raise HTTPException(status_code=403, detail="Forbidden")

    allowed = _allowlist()
    if allowed and not _ip_allowed(_client_ip(request), allowed):
        raise HTTPException(status_code=403, detail="Forbidden")


def _validate_email_domain(email: str) -> None:
    domain = email.split("@")[-1].lower() if "@" in email else ""
    if domain not in ALLOWED_DOMAINS:
        raise HTTPException(
            status_code=400,
            detail=f"Email domain '{domain}' is not an authorised DAU domain.",
        )


def _infer_role_and_cohort(email: str) -> dict:
    """Infer student/faculty/guest role, branch (dept), and default cohort from email.

    Branch is read off digits 5-6 (0-indexed [4:6]) of the 9-digit student id,
    e.g. 202601010 -> "01". Current (2026 batch) mapping:
        01 ICT/CS   03 MnC   04 EVD   05 CS-AI   06 ECE-AI
        31 BS-MS DS 32 BS-MS IT
    (11/12/18/21 are existing PG/PhD codes, unrelated to this table.)
    Digits 5-7 == "014" is the pre-existing ICT-CS specialization override
    within the 01 (ICT) branch and takes precedence over the 2-digit table.
    """
    prefix = email.split("@")[0].lower().strip()
    role = "guest"
    erp_id = f"GUEST_{prefix.upper()}"
    dept = None
    year = None
    sem = None
    sec = None
    faculty_initials = None

    if re.fullmatch(r"[0-9]{9}", prefix):
        programmes = {
            "01": "ICT", "03": "MnC", "04": "EVD", "05": "CSAI", "06": "ECEAI",
            "11": "MTech", "12": "MScIT", "18": "MScDS", "21": "PhD",
            "31": "BSMSDS", "32": "BSMSIT",
        }
        dept = "ICTCS" if prefix[4:7] == "014" else programmes.get(prefix[4:6])
        duration = programme_duration(dept)
        today = now_ist().date()
        autumn = int(os.getenv("AURA_AUTUMN_START_MONTH", "7"))
        winter = int(os.getenv("AURA_WINTER_START_MONTH", "1"))
        if not (1 <= autumn <= 12 and 1 <= winter <= 12 and autumn != winter):
            raise ValueError("Invalid academic semester start months")
        academic_year = today.year - int(today.month < autumn)
        study_year = academic_year - int(prefix[:4]) + 1
        if duration and 1 <= study_year <= duration:
            year = study_year
            is_winter = (today.month - autumn) % 12 >= (winter - autumn) % 12
            sem = year * 2 - 1 + int(is_winter)
            term = re.match(r"(autumn|winter)\s+(\d{4})", os.getenv("CURRENT_SEMESTER_LABEL", ""), re.IGNORECASE)
            term_year = int(term[2]) - int(prefix[:4]) + 1 if term else 0
            if 1 <= term_year <= duration:
                # The classes shown are those of this term, whatever the date says.
                year, sem = term_year, term_year * 2 - 1 + int(term[1].lower() == "winter")
            role = "student"
            erp_id = prefix

    elif prefix in FACULTY_EMAILS:
        role = "faculty"
        erp_id = f"FAC_{prefix.upper()}"
        dept = "ICT"
        faculty_initials = FACULTY_INITIALS.get(prefix)

    return {
        "role": role,
        "erp_id": erp_id,
        "dept": dept,
        "current_year": year,
        "current_sem": sem,
        "current_sec": sec,
        "faculty_initials": faculty_initials,
    }


@router.get("/resolve-identity")
def resolve_identity(
    email: str = Query(..., min_length=3, max_length=320, description="Institutional Google email to resolve"),
    refresh: bool = False,
    session: Optional[str] = Query(None, max_length=64, description="Which sign-in is asking; empty if it has no name yet"),
    device: Optional[str] = Query(None, max_length=80),
    _: None = Depends(_validate_secret),
):
    """
    Resolve a Google institutional email to an ERP identity.
    Called by Next.js inside the NextAuth jwt() callback — not by browsers.

    The default call is the LOGIN-time resolve and has side effects: it
    write-through-persists the student's academic scope (bumping
    student_identity.identity_version and student_academic_profile.
    profile_version, and resetting academic_status to 'active') and creates a
    row for a first-time user. ``refresh=true`` is for re-validating an
    already-signed-in session on a timer; it must be free of all of that, or a
    once-a-minute refresh per online user would keep bumping version counters
    and re-asserting 'active' status.

    A refresh also names the sign-in it is for (see api/devices.py). One that was
    signed out from another device gets the answer of a missing account, which
    ends that session. A site that sends no ``session`` at all is never refused.
    """
    identity = _resolve_identity(email, refresh=refresh)
    if refresh and session is not None and not devices.seen(identity["erp_id"], session, device):
        raise HTTPException(status_code=404, detail="This device was signed out.")
    return identity


def _resolve_identity(email: str, allow_provision: bool = True, refresh: bool = False):
    _validate_email_domain(email)

    rows = db_conn.query(
        """SELECT erp_id, role, dept, full_name, current_year, current_sem, current_sec,
                  current_lab_group, cohort_term, faculty_initials, is_active,
                  ARRAY(
                    SELECT rb.binding FROM role_bindings rb
                    WHERE rb.erp_id = user_identity_map.erp_id
                      AND rb.revoked = FALSE
                      AND (rb.expires_at IS NULL OR rb.expires_at > NOW())
                  ) AS live_bindings,
                  (SELECT tf.enabled_at::text FROM user_two_factor tf
                   WHERE tf.erp_id = user_identity_map.erp_id) AS two_factor
           FROM user_identity_map
           WHERE email = %s""",
        (email.lower().strip(),),
    )

    if rows:
        row = current_cohort(rows[0])
        if row.get("is_active") is False:
            raise HTTPException(status_code=404 if refresh else 403, detail="This account is disabled.")
        yr = row.get("current_year")
        sem = row.get("current_sem")
        sec = row.get("current_sec")
        dept = row.get("dept")
        fac_initials = row.get("faculty_initials")
        if (yr is None or sem is None or not sec or not dept) and row.get("erp_id") and re.match(r"^\d{9}$", row["erp_id"]):
            inferred = _infer_role_and_cohort(f"{row['erp_id']}@dau.ac.in")
            yr = yr if yr is not None else inferred["current_year"]
            sem = sem if sem is not None else inferred["current_sem"]
            sec = sec if sec else inferred["current_sec"]
            dept = dept if dept else inferred["dept"]
        if not fac_initials and row["role"] == "faculty":
            inferred = _infer_role_and_cohort(email)
            fac_initials = inferred["faculty_initials"]
            if fac_initials and not refresh:
                try:
                    db_conn.execute(
                        "UPDATE user_identity_map SET faculty_initials = %s WHERE email = %s",
                        (fac_initials, email.lower().strip()),
                    )
                except Exception as db_err:
                    logger.warning("Failed to backfill faculty_initials for %s: %s", email, db_err)

        if not refresh:
            _persist_student_scope(row["erp_id"], row["role"], dept)

        return {
            "erp_id": row["erp_id"],
            "role": row["role"],
            # Separate from role so one person can be a student and an admin.
            "is_admin": bindings_grant_admin(row.get("live_bindings")),
            # Set when this person signs in with a second step. Next.js holds the
            # session back until the code for this same enrolment is accepted.
            "two_factor": row.get("two_factor") if two_factor.asking() else None,
            "department": dept,
            "full_name": row.get("full_name"),
            "current_year": yr,
            "current_sem": sem,
            "current_sec": sec,
            "current_lab_group": row.get("current_lab_group"),
            "faculty_initials": fac_initials,
        }

    if refresh:
        raise HTTPException(status_code=404, detail="No active account for this email.")

    if not allow_provision:
        raise HTTPException(status_code=503, detail="Identity registration is temporarily unavailable.")

    # Fallback to dynamic classification
    inferred = _infer_role_and_cohort(email)
    role = inferred["role"]
    erp_id = inferred["erp_id"]
    dept = inferred["dept"]
    current_year = inferred["current_year"]
    current_sem = inferred["current_sem"]
    current_sec = inferred["current_sec"]
    faculty_initials = inferred["faculty_initials"]

    if role in ("student", "faculty"):
        # Save only verified cohort overrides. Inferred values are recalculated at login.
        try:
            db_conn.execute(
                """INSERT INTO user_identity_map
                       (email, erp_id, role, dept, current_year, current_sem, current_sec,
                        faculty_initials, is_active)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, TRUE)
                   ON CONFLICT (email) DO NOTHING""",
                (email.lower().strip(), erp_id, role, dept, None, None, None,
                 faculty_initials),
            )
        except Exception as db_err:
            if getattr(db_err, "pgcode", None) == "23505":
                logger.warning("Registration conflict on an existing identity")
                raise HTTPException(status_code=409, detail="Student identifier already registered. Contact an administrator.") from db_err
            logger.warning("Failed to register identity (%s)", type(db_err).__name__)
            raise HTTPException(status_code=503, detail="Identity registration is temporarily unavailable.") from db_err

        # Re-read the authoritative row, including an account created or
        # disabled concurrently with this first login. Never return the guess
        # if the database did not accept it.
        identity = _resolve_identity(email=email, allow_provision=False)
        # Only the registration response offers key setup. Refreshes and later
        # logins read the existing row above, even on a different device.
        return {**identity, "new_registration": True}

    return {
        "erp_id": erp_id,
        "programme_unmapped": dept is None and re.fullmatch(r"[0-9]{9}@dau\.ac\.in", email.lower()) is not None,
        "role": role,
        "is_admin": False,
        "department": dept,
        "full_name": None,
        "current_year": current_year,
        "current_sem": current_sem,
        "current_sec": current_sec,
        "current_lab_group": None,
        "faculty_initials": faculty_initials,
    }

