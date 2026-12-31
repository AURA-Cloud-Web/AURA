"""
Admin routes — role_bindings management (B2-AUTH-11).

Updated to support scoped binding formats:
  faculty_coord:{program_id}   e.g. faculty_coord:BTech-ICT
  faculty_convenor_ug
  faculty_convenor_pg
  dean_students / dean_faculty / dean_academic
  registrar / admin_staff / superadmin
  class_advisor:{dept}:{batch}  (legacy, still accepted)
  course_instructor:{code}      (legacy, still accepted)

All endpoints require role == 'admin'. A faculty member calling any of these
gets 403 before any DB operation runs.

Example admin workflow:
  1. Appoint a Program Coordinator:
     POST /admin/users/FAC042/bindings
     { "binding": "faculty_coord:BTech-ICT" }

  2. Appoint UG Convenor:
     POST /admin/users/FAC007/bindings
     { "binding": "faculty_convenor_ug" }

  3. Revoke a binding:
     DELETE /admin/bindings/{binding_id}
"""

from __future__ import annotations

import datetime
import json
import math
import os
import re
import uuid
from fastapi import APIRouter, HTTPException, Depends
from psycopg2.errors import UniqueViolation
from pydantic import BaseModel, Field, field_validator
from typing import Literal, Optional

from fastapi.background import BackgroundTasks

import db.connection as db_conn
from api import admin_log, two_factor
from api.auth import require_identity, Identity
from access_control import ADMIN_LEVEL_BINDINGS, resolve_admin_role

router = APIRouter(prefix="/admin", tags=["admin"])

_DAU_EMAIL_DOMAIN = "dau.ac.in"
_STUDENT_ERP_PATTERN = re.compile(r"^\d{9}$")
_ADMIN_STAFF_BINDING = "admin_staff"

# ── Valid binding patterns ─────────────────────────────────────────────────
# Simple exact-match strings
_EXACT_BINDINGS = {
    "faculty_convenor_ug",
    "faculty_convenor_pg",
    "dean_students",
    "dean_faculty",
    "dean_academic",
    "registrar",
    "admin_staff",
    "superadmin",
    # Legacy equivalents (still stored as-is, access_control maps them)
    "admin_full",
    "dean_of_students",
    "exam_committee",
}

# Regex patterns for parameterised bindings
_PARAM_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^faculty_coord:[A-Za-z0-9_\-]+$"),
     "faculty_coord:{program_id}  e.g. faculty_coord:BTech-ICT"),
    (re.compile(r"^class_advisor:[A-Za-z0-9_\-]+:\d{4}$"),
     "class_advisor:{dept}:{batch_year}  e.g. class_advisor:ICT:2024"),
    (re.compile(r"^course_instructor:[A-Z]{2,}\d{3,}$"),
     "course_instructor:{code}  e.g. course_instructor:IT205"),
]


_SUPERADMIN_BINDINGS = {"superadmin", "admin_full"}


def _validate_binding(binding: str) -> None:
    if binding in _EXACT_BINDINGS:
        return
    for pattern, example in _PARAM_PATTERNS:
        if pattern.match(binding):
            return
    raise HTTPException(
        status_code=400,
        detail=(
            f"Invalid binding string: '{binding}'. "
            "Valid formats: "
            + ", ".join(
                list(_EXACT_BINDINGS)[:5]
            )
            + " ... or parameterised: "
            + " | ".join(ex for _, ex in _PARAM_PATTERNS)
        ),
    )


def _require_admin(identity: Identity = Depends(require_identity)) -> Identity:
    # SEC-08 fix: previously checked only identity.role != "admin", which
    # ignores the fine-grained role_bindings system entirely — a faculty
    # member whose JWT carries role="faculty" but who has an admin_staff or
    # superadmin binding (the RBAC system's actual source of truth for
    # elevated access) was incorrectly locked out of every admin endpoint.
    if resolve_admin_role(identity) is None:
        raise HTTPException(status_code=403, detail="Admin access required.")
    ask_for_two_factor(identity)
    return identity


def _check_may_change(admin: Identity, erp_id: str, bindings) -> None:
    """Nobody changes their own roles, and only a superadmin gives or takes away that role."""
    if erp_id == admin.erp_id:
        raise HTTPException(status_code=403, detail="You cannot change your own roles. Ask another admin.")
    if _SUPERADMIN_BINDINGS.intersection(bindings) and resolve_admin_role(admin) != "superadmin":
        raise HTTPException(status_code=403, detail="Only a superadmin can give or take away the superadmin role.")


def ask_for_two_factor(identity: Identity) -> None:
    """With AURA_ADMIN_TWO_FACTOR=true, turns away an admin who has no authenticator app.

    One who has it was already asked for a code at sign-in (docs/two-factor.md).
    """
    if os.environ.get("AURA_ADMIN_TWO_FACTOR", "").strip().lower() != "true" or not two_factor.asking():
        return
    if not db_conn.query(
        "SELECT 1 FROM user_two_factor WHERE erp_id = %s AND enabled_at IS NOT NULL", (identity.erp_id,)
    ):
        raise HTTPException(
            status_code=403,
            detail="Admin tools need two-factor login. Turn it on in Settings > Security, then come back.",
        )


def _check_erp_exists(erp_id: str) -> None:
    rows = db_conn.query(
        "SELECT 1 FROM user_identity_map WHERE erp_id = %s AND is_active = TRUE",
        (erp_id,),
    )
    if not rows:
        raise HTTPException(
            status_code=404,
            detail=f"No active user with erp_id '{erp_id}' in user_identity_map.",
        )


class AddBindingRequest(BaseModel, extra="forbid"):
    binding:    str = Field(..., min_length=1, max_length=128)
    expires_at: Optional[str] = Field(None, max_length=64)   # ISO-8601 datetime string, or null = permanent


class GrantDashboardAccessRequest(BaseModel, extra="forbid"):
    email:  str = Field(..., min_length=5, max_length=320)
    role:   Literal["admin"] = "admin"
    erp_id: Optional[str] = Field(None, min_length=1, max_length=64)
    dept:   Optional[str] = Field(None, max_length=64)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class RevokeDashboardAccessRequest(BaseModel, extra="forbid"):
    email: str = Field(..., min_length=5, max_length=320)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return value.strip().lower()


def _validate_dau_email(email: str) -> None:
    if "@" not in email:
        raise HTTPException(status_code=400, detail="Invalid email address.")
    local, domain = email.rsplit("@", 1)
    if not local or domain != _DAU_EMAIL_DOMAIN:
        raise HTTPException(
            status_code=400,
            detail=f"Email must be an @{_DAU_EMAIL_DOMAIN} address.",
        )


def _resolve_erp_id(email: str, erp_id: Optional[str]) -> str:
    if erp_id:
        erp_id = erp_id.strip()
        if not erp_id:
            raise HTTPException(status_code=400, detail="erp_id cannot be empty.")
        return erp_id

    local = email.split("@", 1)[0]
    if _STUDENT_ERP_PATTERN.match(local):
        return local

    raise HTTPException(
        status_code=400,
        detail=(
            "erp_id is required when the email local-part is not a 9-digit student ID."
        ),
    )


def _infer_base_role(erp_id: str) -> Literal["student", "faculty"]:
    """Map an erp_id back to student/faculty after admin dashboard access is revoked.

    user_identity_map only stores student|faculty|admin. 9-digit IDs are students;
    everything else (FAC…, staff codes) is treated as faculty.
    """
    if _STUDENT_ERP_PATTERN.match(erp_id):
        return "student"
    return "faculty"


def _ensure_admin_staff_binding(erp_id: str, granted_by: str) -> bool:
    rows = db_conn.query(
        """SELECT id FROM role_bindings
           WHERE erp_id = %s AND binding = %s AND revoked = FALSE
             AND (expires_at IS NULL OR expires_at > NOW())""",
        (erp_id, _ADMIN_STAFF_BINDING),
    )
    if rows:
        return False

    _give_binding(erp_id, _ADMIN_STAFF_BINDING, granted_by, None)
    return True


def _give_binding(erp_id: str, binding: str, granted_by: str, expires_at: Optional[str]) -> None:
    """A person holds a binding once. Giving it again replaces the earlier one and its end date."""
    try:
        with db_conn.get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE role_bindings SET revoked = TRUE WHERE erp_id = %s AND binding = %s AND revoked = FALSE",
                (erp_id, binding),
            )
            cur.execute(
                """INSERT INTO role_bindings (erp_id, binding, granted_by, expires_at)
                   VALUES (%s, %s, %s, %s::timestamptz)""",
                (erp_id, binding, granted_by, expires_at),
            )
    except UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="Someone else just gave this role. Please reload the page.") from exc


def _live_admin_bindings(erp_id: str) -> list[str]:
    rows = db_conn.query(
        """SELECT id, binding FROM role_bindings
           WHERE erp_id = %s AND binding = ANY(%s) AND revoked = FALSE""",
        (erp_id, list(ADMIN_LEVEL_BINDINGS)),
    )
    return [row["binding"] for row in rows]


def _revoke_admin_bindings(erp_id: str) -> None:
    # Every admin-level binding, not just admin_staff: a leftover superadmin
    # binding would keep the person an admin after "revoke".

    db_conn.execute(
        """UPDATE role_bindings SET revoked = TRUE
           WHERE erp_id = %s AND binding = ANY(%s) AND revoked = FALSE""",
        (erp_id, list(ADMIN_LEVEL_BINDINGS)),
    )


@router.get("/users/access")
def list_dashboard_access(admin: Identity = Depends(_require_admin)):
    """List active dashboard admins: role = admin, or any role with a live admin binding."""
    rows = db_conn.query(
        """SELECT uim.email, uim.erp_id, uim.role, uim.dept, uim.created_at,
                  EXISTS (
                    SELECT 1 FROM role_bindings rb
                    WHERE rb.erp_id = uim.erp_id
                      AND rb.binding = %s
                      AND rb.revoked = FALSE
                      AND (rb.expires_at IS NULL OR rb.expires_at > NOW())
                  ) AS has_admin_staff_binding
           FROM user_identity_map uim
           WHERE uim.is_active = TRUE
             AND (uim.role = 'admin' OR EXISTS (
                    SELECT 1 FROM role_bindings rb
                    WHERE rb.erp_id = uim.erp_id
                      AND rb.binding = ANY(%s)
                      AND rb.revoked = FALSE
                      AND (rb.expires_at IS NULL OR rb.expires_at > NOW())
                  ))
           ORDER BY uim.email""",
        (_ADMIN_STAFF_BINDING, list(ADMIN_LEVEL_BINDINGS)),
    )
    return {
        "admins": [
            {
                "email": r["email"],
                "erp_id": r["erp_id"],
                "role": r["role"],
                "dept": r.get("dept"),
                "created_at": r.get("created_at"),
                "has_admin_staff_binding": bool(r["has_admin_staff_binding"]),
            }
            for r in rows
        ],
    }


@router.post("/users/access")
def grant_dashboard_access(
    body: GrantDashboardAccessRequest,
    admin: Identity = Depends(_require_admin),
):
    """Grant admin dashboard access by email (upserts user_identity_map + admin_staff binding).

    A student stays a student and gains the binding on top, so they keep their
    timetable, goals and student answers. Other accounts become role "admin".
    """
    _validate_dau_email(body.email)
    erp_id = _resolve_erp_id(body.email, body.erp_id)

    existing = db_conn.query(
        "SELECT erp_id, email FROM user_identity_map WHERE email = %s OR erp_id = %s",
        (body.email, erp_id),
    )
    if existing:
        row = existing[0]
        if row["email"] != body.email:
            raise HTTPException(
                status_code=409,
                detail=f"erp_id '{erp_id}' is already assigned to another email.",
            )
        if row["erp_id"] != erp_id:
            raise HTTPException(
                status_code=409,
                detail=f"Email '{body.email}' is already mapped to erp_id '{row['erp_id']}'.",
            )

    role = "student" if _infer_base_role(erp_id) == "student" else body.role
    db_conn.execute(
        """INSERT INTO user_identity_map (email, erp_id, role, dept, is_active)
           VALUES (%s, %s, %s, %s, TRUE)
           ON CONFLICT (email) DO UPDATE
           SET erp_id = EXCLUDED.erp_id,
               role = EXCLUDED.role,
               dept = COALESCE(EXCLUDED.dept, user_identity_map.dept),
               is_active = TRUE""",
        (body.email, erp_id, role, body.dept),
    )

    binding_added = _ensure_admin_staff_binding(erp_id, admin.erp_id)
    admin_log.record(admin.erp_id, "gave dashboard access", body.email, f"role {role}")

    return {
        "status": "granted",
        "email": body.email,
        "erp_id": erp_id,
        "role": role,
        "admin_staff_binding_added": binding_added,
        "granted_by": admin.erp_id,
    }


@router.delete("/users/access")
def revoke_dashboard_access(
    body: RevokeDashboardAccessRequest,
    admin: Identity = Depends(_require_admin),
):
    """Revoke dashboard admin access: role back to student/faculty, admin bindings revoked.

    SSO login keeps working if the account is active.
    """
    _validate_dau_email(body.email)

    rows = db_conn.query(
        "SELECT erp_id, role, is_active FROM user_identity_map WHERE email = %s",
        (body.email,),
    )
    if not rows:
        raise HTTPException(
            status_code=404,
            detail=f"No user found for email '{body.email}'.",
        )

    target = rows[0]
    if target["erp_id"] == admin.erp_id:
        raise HTTPException(
            status_code=400,
            detail="You cannot revoke your own admin dashboard access.",
        )

    held = _live_admin_bindings(target["erp_id"])
    if target["role"] != "admin" and not held:
        raise HTTPException(
            status_code=400,
            detail=f"User '{body.email}' does not have admin dashboard access.",
        )
    _check_may_change(admin, target["erp_id"], held)
    _revoke_admin_bindings(target["erp_id"])

    # Demote to student/faculty and leave is_active alone. Setting it to FALSE would ban
    # the user from SSO entirely (/internal/resolve-identity requires is_active=TRUE), and
    # setting it to TRUE would let someone back in whose account was switched off.
    restored_role = _infer_base_role(target["erp_id"]) if target["role"] == "admin" else target["role"]
    db_conn.execute(
        """UPDATE user_identity_map
           SET role = %s
           WHERE email = %s""",
        (restored_role, body.email),
    )
    admin_log.record(admin.erp_id, "took away dashboard access", body.email, f"role {restored_role}")

    return {
        "status": "revoked",
        "email": body.email,
        "erp_id": target["erp_id"],
        "restored_role": restored_role,
        "bindings_revoked": len(held),
        "revoked_by": admin.erp_id,
    }


@router.post("/users/two-factor/reset")
def reset_two_factor(
    body: RevokeDashboardAccessRequest, background: BackgroundTasks, admin: Identity = Depends(_require_admin),
):
    """For someone who lost their phone and their recovery codes. Google alone signs them in again."""
    from api.routes.two_factor_routes import tell_owner

    _validate_dau_email(body.email)
    rows = db_conn.query("SELECT erp_id, role FROM user_identity_map WHERE email = %s", (body.email,))
    if not rows or not two_factor.status(rows[0]["erp_id"])["enabled"]:
        raise HTTPException(status_code=404, detail=f"{body.email} doesn't use two-factor login.")
    target = Identity(erp_id=rows[0]["erp_id"], role=rows[0]["role"])
    if target.erp_id == admin.erp_id:
        raise HTTPException(status_code=400, detail="Turn off your own with a code, in Settings > Security.")
    if resolve_admin_role(target) is not None and resolve_admin_role(admin) != "superadmin":
        raise HTTPException(status_code=403, detail="Only a superadmin can do this for another admin.")

    two_factor.turn_off(target.erp_id)
    admin_log.record(admin.erp_id, "reset two-factor login", body.email)
    background.add_task(
        tell_owner, target.erp_id, "Two-factor login was reset",
        "An admin turned it off for your account. Set it up again in Settings > Security.",
    )
    return {"status": "reset", "email": body.email}


@router.get("/users/{erp_id}/bindings")
def list_bindings(erp_id: str, admin: Identity = Depends(_require_admin)):
    """List all active and revoked bindings for a user."""
    _check_erp_exists(erp_id)
    rows = db_conn.query(
        """SELECT id, binding, granted_by, granted_at, expires_at, revoked
           FROM role_bindings
           WHERE erp_id = %s
           ORDER BY granted_at DESC""",
        (erp_id,),
    )
    return {"erp_id": erp_id, "bindings": [dict(r) for r in rows]}


@router.post("/users/{erp_id}/bindings")
def add_binding(
    erp_id: str,
    body:   AddBindingRequest,
    admin:  Identity = Depends(_require_admin),
):
    """
    Add a role binding for a user.
    For faculty_coord, supply the program_id:
      { "binding": "faculty_coord:BTech-ICT" }
    For dean roles, just the role string:
      { "binding": "dean_students" }
    """
    binding = body.binding.strip()
    _validate_binding(binding)
    _check_may_change(admin, erp_id, [binding])
    _check_erp_exists(erp_id)
    expires_at = body.expires_at.strip() if isinstance(body.expires_at, str) and body.expires_at.strip() else None
    if expires_at is not None:
        try:
            parsed_expiry = datetime.datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            if parsed_expiry.tzinfo is None:
                parsed_expiry = parsed_expiry.replace(tzinfo=datetime.timezone.utc)
            expires_at = parsed_expiry.astimezone(datetime.timezone.utc).isoformat()
        except (ValueError, OverflowError):
            raise HTTPException(status_code=400, detail="expires_at must be a valid ISO-8601 datetime.")

    _give_binding(erp_id, binding, admin.erp_id, expires_at)
    admin_log.record(admin.erp_id, "gave role", erp_id, f"{binding}, until {expires_at}" if expires_at else binding)
    return {
        "status":     "added",
        "erp_id":     erp_id,
        "binding":    binding,
        "granted_by": admin.erp_id,
        "expires_at": expires_at,
    }


@router.delete("/bindings/{binding_id}")
def revoke_binding(binding_id: str, admin: Identity = Depends(_require_admin)):
    """Revoke an existing binding by its UUID."""
    try:
        uuid.UUID(binding_id)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid binding_id UUID format.")
    rows = db_conn.query(
        "SELECT id, erp_id, binding FROM role_bindings WHERE id = %s AND revoked = FALSE",
        (binding_id,),
    )
    if not rows:
        raise HTTPException(
            status_code=404,
            detail="Binding not found or already revoked.",
        )
    _check_may_change(admin, rows[0]["erp_id"], [rows[0]["binding"]])
    db_conn.execute(
        "UPDATE role_bindings SET revoked = TRUE WHERE erp_id = %s AND binding = %s AND revoked = FALSE",
        (rows[0]["erp_id"], rows[0]["binding"]),
    )
    admin_log.record(admin.erp_id, "took away role", rows[0]["erp_id"], rows[0]["binding"])
    return {
        "status":     "revoked",
        "binding_id": binding_id,
        "erp_id":     rows[0]["erp_id"],
        "binding":    rows[0]["binding"],
    }


@router.get("/programs")
def list_coordinators(admin: Identity = Depends(_require_admin)):
    """List all active program coordinator bindings — useful for admin overview."""
    rows = db_conn.query(
        """SELECT rb.erp_id, rb.binding, rb.granted_at, rb.expires_at,
                  uim.dept
           FROM role_bindings rb
           JOIN user_identity_map uim ON uim.erp_id = rb.erp_id
           WHERE rb.binding LIKE 'faculty_coord:%'
             AND rb.revoked = FALSE
             AND (rb.expires_at IS NULL OR rb.expires_at > NOW())
           ORDER BY rb.binding, rb.erp_id""",
        (),
    )
    return {"coordinators": [dict(r) for r in rows]}


@router.get("/deans")
def list_deans(admin: Identity = Depends(_require_admin)):
    """List all active dean-level and convenor bindings."""
    dean_bindings = [
        "faculty_convenor_ug", "faculty_convenor_pg",
        "dean_students", "dean_faculty", "dean_academic",
        "registrar", "superadmin",
    ]
    placeholders = ",".join(["%s"] * len(dean_bindings))
    rows = db_conn.query(
        f"""SELECT rb.erp_id, rb.binding, rb.granted_at,
                   uim.dept
            FROM role_bindings rb
            JOIN user_identity_map uim ON uim.erp_id = rb.erp_id
            WHERE rb.binding IN ({placeholders})
              AND rb.revoked = FALSE
              AND (rb.expires_at IS NULL OR rb.expires_at > NOW())
            ORDER BY rb.binding, rb.erp_id""",
        tuple(dean_bindings),
    )
    return {"dean_bindings": [dict(r) for r in rows]}


@router.get("/stats/users")
def get_user_stats(days: int = 7, admin: Identity = Depends(_require_admin)):
    """
    User counts for the admin dashboard, split by role.

    registered       — active accounts in user_identity_map (is_active = TRUE)
    recently_active  — distinct users seen in audit_log within the window.
                       audit_log only records personal-data queries, so this
                       undercounts users who exclusively ask public questions.
    """
    if days <= 0 or days > 90:
        raise HTTPException(
            status_code=400,
            detail="Days parameter must be between 1 and 90.",
        )

    registered_rows = db_conn.query(
        """SELECT role, COUNT(*) AS count
           FROM user_identity_map
           WHERE is_active = TRUE
           GROUP BY role""",
        (),
    )
    active_rows = db_conn.query(
        """SELECT role, COUNT(DISTINCT erp_id) AS count
           FROM audit_log
           WHERE ts >= NOW() - %s * INTERVAL '1 day'
           GROUP BY role""",
        (days,),
    )

    def _by_role(rows) -> dict:
        counts = {"student": 0, "faculty": 0, "admin": 0}
        for r in rows:
            if r["role"] in counts:
                counts[r["role"]] = r["count"]
        counts["total"] = sum(counts.values())
        return counts

    return {
        "registered": _by_role(registered_rows),
        "recently_active": _by_role(active_rows),
        "window_days": days,
    }


@router.get("/latency")
def get_latency_stats(hours: int = 24, admin: Identity = Depends(_require_admin)):
    if hours <= 0 or hours > 720:
        raise HTTPException(
            status_code=400,
            detail="Hours parameter must be between 1 and 720 (30 days)."
        )
    
    rows = db_conn.query(
        """SELECT
            count(*) as count,
            min(guardrail_time) as guardrail_min,
            percentile_cont(0.25) within group (order by guardrail_time) as guardrail_q1,
            percentile_cont(0.50) within group (order by guardrail_time) as guardrail_median,
            percentile_cont(0.75) within group (order by guardrail_time) as guardrail_q3,
            percentile_cont(0.95) within group (order by guardrail_time) as guardrail_p95,
            max(guardrail_time) as guardrail_max,
            avg(guardrail_time) as guardrail_mean,
            
            min(retrieval_time) as retrieval_min,
            percentile_cont(0.25) within group (order by retrieval_time) as retrieval_q1,
            percentile_cont(0.50) within group (order by retrieval_time) as retrieval_median,
            percentile_cont(0.75) within group (order by retrieval_time) as retrieval_q3,
            percentile_cont(0.95) within group (order by retrieval_time) as retrieval_p95,
            max(retrieval_time) as retrieval_max,
            avg(retrieval_time) as retrieval_mean,
            
            min(generation_time) as generation_min,
            percentile_cont(0.25) within group (order by generation_time) as generation_q1,
            percentile_cont(0.50) within group (order by generation_time) as generation_median,
            percentile_cont(0.75) within group (order by generation_time) as generation_q3,
            percentile_cont(0.95) within group (order by generation_time) as generation_p95,
            max(generation_time) as generation_max,
            avg(generation_time) as generation_mean,
            
            min(total_time) as total_min,
            percentile_cont(0.25) within group (order by total_time) as total_q1,
            percentile_cont(0.50) within group (order by total_time) as total_median,
            percentile_cont(0.75) within group (order by total_time) as total_q3,
            percentile_cont(0.95) within group (order by total_time) as total_p95,
            max(total_time) as total_max,
            avg(total_time) as total_mean
        FROM latency_logs
        WHERE created_at >= NOW() - %s * INTERVAL '1 hour'""",
        (hours,)
    )

    if not rows or rows[0]["count"] == 0:
        return {"segments": [], "total_requests": 0}

    r = rows[0]
    count = r["count"]

    segments = []
    for prefix in ["guardrail", "retrieval", "generation", "total"]:
        segments.append({
            "name": prefix,
            "min": r[f"{prefix}_min"],
            "q1": r[f"{prefix}_q1"],
            "median": r[f"{prefix}_median"],
            "q3": r[f"{prefix}_q3"],
            "p95": r[f"{prefix}_p95"],
            "max": r[f"{prefix}_max"],
            "mean": r[f"{prefix}_mean"],
            "count": count
        })

    return {"segments": segments, "total_requests": count}


@router.get("/latency/routes")
def get_route_latency(admin: Identity = Depends(_require_admin)):
    """p50 and p95 of every API route over the last hour, slowest first.

    Kept in this process's memory, so a restart clears it and each worker
    reports only the requests that it served.
    """
    from api.observability import chat_admission, route_latency
    return {"routes": route_latency.snapshot(), "window_minutes": route_latency.WINDOW_S // 60,
            "chat_queue": chat_admission.snapshot()}


# ── Query Traceability & Failure Telemetry Endpoints ─────────────────────────


@router.get("/queries")
def list_query_traces(
    status: Optional[str] = None,
    stage: Optional[str] = None,
    role: Optional[str] = None,
    search: Optional[str] = None,
    hours: int = 24,
    page: int = 1,
    page_size: int = 20,
    admin: Identity = Depends(_require_admin),
):
    if hours <= 0 or hours > 720:
        raise HTTPException(
            status_code=400,
            detail="Hours parameter must be between 1 and 720 (30 days)."
        )
    if page < 1:
        page = 1
    if page_size < 1:
        page_size = 20
    if page_size > 100:
        page_size = 100

    where_clauses = ["created_at >= NOW() - %s * INTERVAL '1 hour'"]
    params: list = [hours]

    if status and status.lower() not in ("all", ""):
        where_clauses.append("status = %s")
        params.append(status.lower())

    if stage and stage.lower() not in ("all", ""):
        where_clauses.append("failure_stage = %s")
        params.append(stage.lower())

    if role and role.lower() not in ("all", ""):
        where_clauses.append("user_role = %s")
        params.append(role.lower())

    if search and search.strip():
        term = f"%{search.strip()}%"
        where_clauses.append("(query_text ILIKE %s OR erp_id ILIKE %s)")
        params.extend([term, term])

    where_sql = " AND ".join(where_clauses)

    count_rows = db_conn.query(
        f"SELECT COUNT(*) AS total FROM query_trace_logs WHERE {where_sql}",
        tuple(params),
    )
    total = count_rows[0]["total"] if count_rows else 0

    offset = (page - 1) * page_size
    query_params = list(params)
    query_params.extend([page_size, offset])

    items_rows = db_conn.query(
        f"""SELECT
            id, created_at, erp_id, user_role, user_dept,
            query_text, query_type, status, failure_stage, failure_reason,
            sources_fetched, sources_count, answer_preview,
            latency_total_ms, latency_guardrail_ms, latency_retrieval_ms, latency_generation_ms,
            is_personal_data, diagnostics
        FROM query_trace_logs
        WHERE {where_sql}
        ORDER BY created_at DESC
        LIMIT %s OFFSET %s""",
        tuple(query_params),
    )

    items = []
    for r in items_rows:
        item = dict(r)
        if item.get("id"):
            item["id"] = str(item["id"])
        if item.get("created_at") and hasattr(item["created_at"], "isoformat"):
            item["created_at"] = item["created_at"].isoformat()
        sf = item.get("sources_fetched")
        if isinstance(sf, str):
            try:
                item["sources_fetched"] = json.loads(sf)
            except Exception:
                item["sources_fetched"] = []
        elif sf is None:
            item["sources_fetched"] = []
        from pipeline.query_diagnostics import safe_diagnostics
        diagnostics = item.get("diagnostics")
        if isinstance(diagnostics, str):
            try:
                diagnostics = json.loads(diagnostics)
            except ValueError:
                diagnostics = None
        item["diagnostics"] = safe_diagnostics(diagnostics)
        items.append(item)

    pages = (total + page_size - 1) // page_size if total > 0 else 1

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
    }


def _answer_budget(counts):
    """Only definitive answer outcomes count. Safety denials and clarification are intentional."""
    eligible = sum(counts[key] for key in ("passed", "failed", "fallback"))
    misses = counts["failed"] + counts["fallback"]
    target = 95
    allowed = eligible * (100 - target) // 100
    return {
        "target_percent": target,
        "eligible": eligible,
        "misses": misses,
        "allowed": allowed,
        "remaining": allowed - misses if eligible else None,
    }


@router.get("/queries/stats")
def get_query_trace_stats(
    hours: int = 24,
    admin: Identity = Depends(_require_admin),
):
    if hours <= 0 or hours > 720:
        raise HTTPException(
            status_code=400,
            detail="Hours parameter must be between 1 and 720 (30 days)."
        )

    # 1. Total counts by status
    status_rows = db_conn.query(
        """SELECT status, COUNT(*) AS count
        FROM query_trace_logs
        WHERE created_at >= NOW() - %s * INTERVAL '1 hour'
        GROUP BY status""",
        (hours,),
    )
    status_counts = {
        "passed": 0,
        "failed": 0,
        "flagged": 0,
        "fallback": 0,
    }
    total_queries = 0
    for r in status_rows:
        st = (r["status"] or "").lower()
        cnt = int(r["count"])
        status_counts[st] = cnt
        total_queries += cnt

    passed_count = status_counts.get("passed", 0)
    failed_count = status_counts.get("failed", 0)
    flagged_count = status_counts.get("flagged", 0)
    fallback_count = status_counts.get("fallback", 0)

    pass_rate = round((passed_count / total_queries * 100.0), 1) if total_queries > 0 else 100.0

    # 2. Failure breakdown by failure_stage (excluding 'none')
    failure_rows = db_conn.query(
        """SELECT failure_stage, COUNT(*) AS count
        FROM query_trace_logs
        WHERE created_at >= NOW() - %s * INTERVAL '1 hour'
          AND failure_stage != 'none'
        GROUP BY failure_stage
        ORDER BY count DESC""",
        (hours,),
    )
    failure_breakdown = []
    total_failures = sum(r["count"] for r in failure_rows)
    for r in failure_rows:
        stage = r["failure_stage"]
        count = int(r["count"])
        percentage = round((count / total_failures * 100.0), 1) if total_failures > 0 else 0.0
        failure_breakdown.append({
            "stage": stage,
            "count": count,
            "percentage": percentage,
        })

    top_failure_cause = failure_breakdown[0]["stage"] if failure_breakdown else None

    # 3. Latency summary
    latency_rows = db_conn.query(
        """SELECT
            AVG(latency_total_ms) AS avg_total,
            AVG(latency_guardrail_ms) AS avg_guardrail,
            AVG(latency_retrieval_ms) AS avg_retrieval,
            AVG(latency_generation_ms) AS avg_generation
        FROM query_trace_logs
        WHERE created_at >= NOW() - %s * INTERVAL '1 hour'""",
        (hours,),
    )
    avg_latency = 0
    if latency_rows and latency_rows[0]["avg_total"] is not None:
        avg_latency = round(float(latency_rows[0]["avg_total"]))

    return {
        "total_queries": total_queries,
        "passed_count": passed_count,
        "failed_count": failed_count,
        "flagged_count": flagged_count,
        "fallback_count": fallback_count,
        "pass_rate": pass_rate,
        "top_failure_cause": top_failure_cause,
        "failure_breakdown": failure_breakdown,
        "status_counts": status_counts,
        "answer_budget": _answer_budget(status_counts),
        "avg_latency_ms": avg_latency,
        "window_hours": hours,
    }


@router.get("/queries/{id}")
def get_query_trace_detail(
    id: str,
    admin: Identity = Depends(_require_admin),
):
    try:
        uuid.UUID(id)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="Invalid query trace UUID format")

    rows = db_conn.query(
        """SELECT
            id, created_at, erp_id, user_role, user_dept,
            query_text, query_type, status, failure_stage, failure_reason,
            sources_fetched, sources_count, answer_preview,
            latency_total_ms, latency_guardrail_ms, latency_retrieval_ms, latency_generation_ms,
            is_personal_data, diagnostics
        FROM query_trace_logs
        WHERE id = %s""",
        (id,),
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Query trace not found")

    r = dict(rows[0])
    if r.get("id"):
        r["id"] = str(r["id"])
    if r.get("created_at") and hasattr(r["created_at"], "isoformat"):
        r["created_at"] = r["created_at"].isoformat()

    sf = r.get("sources_fetched")
    if isinstance(sf, str):
        try:
            r["sources_fetched"] = json.loads(sf)
        except Exception:
            r["sources_fetched"] = []
    elif sf is None:
        r["sources_fetched"] = []
    from pipeline.query_diagnostics import safe_diagnostics
    diagnostics = r.get("diagnostics")
    if isinstance(diagnostics, str):
        try:
            diagnostics = json.loads(diagnostics)
        except ValueError:
            diagnostics = None
    r["diagnostics"] = safe_diagnostics(diagnostics)

    return r

