# Roles: ROLE_ALLOWED_SETS for the retrieval access filter, and resolve_effective_role().

from __future__ import annotations


# ── Role allowed-sets for Pinecone DLS filter ─────────────────────────────
# Exported so Pushkar's retrieval_pipeline.py can import and use directly.
ROLE_ALLOWED_SETS: dict[str, set[str]] = {
    "public":              {"public"},
    "student":             {"public", "student"},
    "faculty_general":     {"public", "faculty"},
    "faculty_coord":       {"public", "faculty", "faculty_coord"},
    "faculty_convenor_ug": {"public", "faculty", "faculty_coord", "faculty_convenor_ug"},
    "faculty_convenor_pg": {"public", "faculty", "faculty_coord", "faculty_convenor_pg"},
    "dean_students":       {"public", "student", "faculty", "dean_students"},
    "dean_faculty":        {"public", "faculty", "dean_faculty"},
    "dean_academic":       {"public", "faculty", "faculty_coord",
                            "faculty_convenor_ug", "faculty_convenor_pg", "dean_academic"},
    "registrar":           {"public", "faculty", "dean_academic", "registrar"},
    "admin_staff":         {"public", "student", "faculty", "admin_staff"},
    "superadmin":          set(ROLE_ALLOWED_SETS_PLACEHOLDER := [
                               "public", "student", "faculty", "faculty_coord",
                               "faculty_convenor_ug", "faculty_convenor_pg",
                               "dean_students", "dean_faculty", "dean_academic",
                               "registrar", "admin_staff", "superadmin"]),
}
# Fix the forward-reference placeholder
ROLE_ALLOWED_SETS["superadmin"] = set(ROLE_ALLOWED_SETS_PLACEHOLDER)
del ROLE_ALLOWED_SETS_PLACEHOLDER

# Legacy binding strings → canonical effective role
_LEGACY_MAP = {
    "admin_full":       "superadmin",
    "dean_of_students": "dean_students",
    "exam_committee":   "registrar",
}

# Bindings that open the admin dashboard, and the legacy spelling of one of them.
ADMIN_LEVEL_ROLES = {"admin_staff", "superadmin"}
ADMIN_LEVEL_BINDINGS = ("admin_staff", "superadmin", "admin_full")

# ── resolve_effective_role ─────────────────────────────────────────────────
def resolve_effective_role(identity, db_module=None) -> str:
    # Resolves the JWT's broad role → most elevated fine-grained effective role.
    # Called by:
    # Returns one of the keys in ROLE_ALLOWED_SETS.
    if identity.role == "student":
        return "student"
    # Guests have no role_bindings rows — skip the DB round-trip used for
    # faculty/admin elevation. Maps to public DLS via get_allowed_roles().
    if identity.role == "guest":
        return "guest"

    if db_module is None:
        import db.connection as db_module  # noqa: PLC0415

    return _elevate(identity.role, _fetch_bindings(identity.erp_id, db_module))


def bindings_grant_admin(bindings) -> bool:
    """True when these live bindings pass the admin checks on /admin routes.

    Independent of the broad role, so a student can also be an admin: their
    session keeps role="student" for everything academic, and only the admin
    routes are called with an admin token.
    """
    return _admin_role(bindings or ()) is not None


def resolve_admin_role(identity, db_module=None) -> str | None:
    """"superadmin", "admin_staff" or None, for the admin checks.

    Someone can hold an office as well, such as registrar. The office decides which
    documents they read (resolve_effective_role) and leaves their admin access alone.
    """
    if identity.role in ("student", "guest"):
        return None
    if db_module is None:
        import db.connection as db_module  # noqa: PLC0415
    return _admin_role(_fetch_bindings(identity.erp_id, db_module))


def _admin_role(bindings) -> str | None:
    live = {_LEGACY_MAP.get(b, b) for b in bindings}
    return next((role for role in ("superadmin", "admin_staff") if role in live), None)


def _elevate(role: str, bindings) -> str:
    # Resolve legacy strings
    bindings = {_LEGACY_MAP.get(b, b) for b in bindings}

    # Check in descending privilege order
    if "superadmin" in bindings:                          return "superadmin"
    if "dean_academic" in bindings:                       return "dean_academic"
    if "dean_students" in bindings:                       return "dean_students"
    if "dean_faculty" in bindings:                        return "dean_faculty"
    if "registrar" in bindings:                           return "registrar"
    if "admin_staff" in bindings:                         return "admin_staff"
    if "faculty_convenor_ug" in bindings:                 return "faculty_convenor_ug"
    if "faculty_convenor_pg" in bindings:                 return "faculty_convenor_pg"
    if any(b.startswith("faculty_coord:") for b in bindings): return "faculty_coord"
    if role == "faculty":                                 return "faculty_general"
    # The session's broad role can outlive a dashboard revocation. Only live
    # bindings may grant administrative access; never elevate a stale claim.
    if role == "admin":                                   return "public"

    return role


def _fetch_bindings(erp_id: str, db) -> set[str]:
    try:
        rows = db.query(
            """SELECT binding FROM role_bindings
               WHERE erp_id = %s
                 AND (expires_at IS NULL OR expires_at > NOW())
                 AND revoked = FALSE
                 AND EXISTS (
                     SELECT 1 FROM user_identity_map uim
                     WHERE uim.erp_id = role_bindings.erp_id AND uim.is_active = TRUE
                 )""",
            (erp_id,),
        )
        return {r["binding"] for r in rows}
    except Exception:
        return set()
