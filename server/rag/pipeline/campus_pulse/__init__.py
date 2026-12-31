"""Feature gate and anonymous student identity for Campus Pulse."""
import hashlib
import hmac
import os
import re


MIN_REVIEWS = 3


def enabled():
    return os.getenv("AURA_CAMPUS_PULSE_ENABLED", "false").strip().lower() == "true"


def author(identity):
    email = (getattr(identity, "email", "") or "").strip().lower()
    secret = os.getenv("AURA_PULSE_AUTHOR_SECRET") or os.getenv("INTERNAL_RESOLVE_SECRET")
    if (getattr(identity, "role", None) != "student" or not secret
            or not re.fullmatch(r"[^@\s]+@(?:dau|daiict)\.ac\.in", email)):
        return None
    return hmac.new(secret.encode(), email.encode(), hashlib.sha256).hexdigest()


def unified_planning():
    """Whether one planner call reads the question. Campus Pulse needs it, whatever the setting says."""
    return enabled() or os.getenv("AURA_UNIFIED_PLANNER", "true").strip().lower() == "true"
