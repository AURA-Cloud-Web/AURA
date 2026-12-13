"""Availability shared by the chat, calendar API and background sync worker."""
from datetime import date
import os
from typing import Any

from cryptography.fernet import Fernet


def calendar_sync_enabled() -> bool:
    if os.getenv("AURA_CALENDAR_SYNC_ENABLED", "true").lower() != "true":
        return False
    production = any(os.getenv(name, "").lower() in {"prod", "production"} for name in ("ENV", "AURA_ENV"))
    return not production or all(os.getenv(name, "").strip() for name in (
        "GOOGLE_CALENDAR_CLIENT_ID", "GOOGLE_CALENDAR_CLIENT_SECRET", "GOOGLE_CALENDAR_VAULT_KEY",
    ))


def validate_calendar_configuration() -> dict[str, Any]:
    """Return non-fatal readiness diagnostics for startup logging and health checks."""
    flag_enabled = os.getenv("AURA_CALENDAR_SYNC_ENABLED", "true").strip().lower() == "true"
    production = any(
        os.getenv(name, "").strip().lower() in {"prod", "production"}
        for name in ("ENV", "AURA_ENV")
    )
    required_vars = (
        "GOOGLE_CALENDAR_CLIENT_ID",
        "GOOGLE_CALENDAR_CLIENT_SECRET",
        "GOOGLE_CALENDAR_VAULT_KEY",
    )
    missing_required = [name for name in required_vars if not os.getenv(name, "").strip()]
    errors: list[str] = []
    warnings: list[str] = []

    if not flag_enabled:
        return {
            "enabled": False,
            "configured": False,
            "production": production,
            "missing_required": missing_required,
            "errors": errors,
            "warnings": warnings,
        }

    if missing_required:
        msg = f"Missing required Google Calendar env vars: {', '.join(missing_required)}"
        if production:
            errors.append(msg)
        else:
            warnings.append(msg)

    vault_raw = os.getenv("GOOGLE_CALENDAR_VAULT_KEY", "").strip()
    if vault_raw:
        try:
            keys = [Fernet(k.strip().encode()) for k in vault_raw.split(",") if k.strip()]
            if not keys:
                errors.append("GOOGLE_CALENDAR_VAULT_KEY is empty.")
        except (ValueError, TypeError):
            errors.append("GOOGLE_CALENDAR_VAULT_KEY is not a valid Fernet key.")

    sem_end = os.getenv("GOOGLE_CALENDAR_SEMESTER_END", "").strip()
    if not sem_end:
        warnings.append("GOOGLE_CALENDAR_SEMESTER_END is not set; recurring sync will fail until configured.")
    else:
        try:
            date.fromisoformat(sem_end)
        except ValueError:
            errors.append("GOOGLE_CALENDAR_SEMESTER_END must be a valid YYYY-MM-DD date.")

    enabled = calendar_sync_enabled()
    return {
        "enabled": enabled,
        "configured": enabled and not errors and (not production or not warnings),
        "production": production,
        "missing_required": missing_required,
        "errors": errors,
        "warnings": warnings,
    }


CALENDAR_UNAVAILABLE = "Google Calendar sync is not available yet. You can still view your timetable in AURA."
