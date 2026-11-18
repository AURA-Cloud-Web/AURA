"""Availability shared by the chat, calendar API and background sync worker."""
import os


def calendar_sync_enabled() -> bool:
    if os.getenv("AURA_CALENDAR_SYNC_ENABLED", "true").lower() != "true":
        return False
    production = any(os.getenv(name, "").lower() in {"prod", "production"} for name in ("ENV", "AURA_ENV"))
    return not production or all(os.getenv(name, "").strip() for name in (
        "GOOGLE_CALENDAR_CLIENT_ID", "GOOGLE_CALENDAR_CLIENT_SECRET", "GOOGLE_CALENDAR_VAULT_KEY",
    ))


CALENDAR_UNAVAILABLE = "Google Calendar sync is not available yet. You can still view your timetable in AURA."
