"""Features an admin can switch off, and on again, without a deploy (Dashboard > Features).

To put a new feature behind a switch, add it to FEATURES and ask `is_on("name")` where it
starts, or `Depends(require("name"))` on its route.

This is for turning a working feature off for a while. Settings that need a restart or new
data, such as AURA_CAMPUS_PULSE_ENABLED, stay environment variables.

Each process keeps a copy and refreshes it in the background, so asking never waits for the
database after the first time. A change applies at once in the process that made it and
within REFRESH_SECONDS elsewhere. If the database can't be read, the last known answer
holds, and before there is one, everything is on.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from fastapi import HTTPException

import db.connection as db_conn

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 30.0


@dataclass(frozen=True)
class Feature:
    label: str
    description: str
    paused: str     # what someone is told when they use it while it is off


FEATURES = {
    "guest_chat": Feature(
        "Guest questions",
        "People who are not signed in can ask AURA. Switch off to save the shared daily limit for DAU accounts.",
        "Guest questions are paused right now. Sign in with your DAU account to ask.",
    ),
    "voice": Feature(
        "Voice input",
        "Speaking a question instead of typing it.",
        "Voice input is paused right now. Please type your question.",
    ),
    "bookings": Feature(
        "New appointments",
        "Requesting faculty appointments and group meetings, from the dashboard and in chat. "
        "Existing ones can still be confirmed, moved or cancelled.",
        "New appointments are paused right now. Please try again later.",
    ),
    "reminders": Feature(
        "Class and exam reminders",
        "Notifications before a class or exam, for people who turned them on.",
        "Reminders are paused right now.",
    ),
}

_lock = threading.Lock()
_known: dict[str, bool] | None = None
_loaded_at = 0.0
_refreshing = False


def _reload() -> None:
    global _known, _loaded_at, _refreshing
    try:
        fresh = {row["name"]: row["is_on"] for row in db_conn.query("SELECT name, is_on FROM feature_switches")}
    except Exception as exc:
        logger.warning("feature switches could not be read (%s)", type(exc).__name__)
        fresh = None
    with _lock:
        if fresh is not None or _known is None:
            _known = fresh or {}
        _loaded_at = time.monotonic()
        _refreshing = False


def is_on(name: str) -> bool:
    """Whether a feature is available now. Unknown names are a mistake in the code."""
    global _refreshing
    if name not in FEATURES:
        raise KeyError(name)
    with _lock:
        known = _known
        refresh = known is not None and not _refreshing and time.monotonic() - _loaded_at >= REFRESH_SECONDS
        if refresh:
            _refreshing = True
    if known is None:
        _reload()
        known = _known or {}
    elif refresh:
        threading.Thread(target=_reload, name="feature-switches", daemon=True).start()
    return known.get(name, True)


def paused(name: str) -> HTTPException:
    return HTTPException(status_code=403, detail=FEATURES[name].paused, headers={"X-Error-Code": "FEATURE_PAUSED"})


def require(name: str):
    """A route dependency that turns people away while the feature is off."""
    def check() -> None:
        if not is_on(name):
            raise paused(name)
    return check


def listing() -> list[dict]:
    rows = {row["name"]: row for row in db_conn.query(
        "SELECT name, is_on, changed_by, changed_at FROM feature_switches")}
    return [
        {
            "name": name, "label": feature.label, "description": feature.description,
            "is_on": rows[name]["is_on"] if name in rows else True,
            "changed_by": rows[name]["changed_by"] if name in rows else None,
            "changed_at": rows[name]["changed_at"] if name in rows else None,
        }
        for name, feature in FEATURES.items()
    ]


def switch(name: str, on: bool, by: str) -> None:
    db_conn.execute(
        """INSERT INTO feature_switches (name, is_on, changed_by) VALUES (%s, %s, %s)
           ON CONFLICT (name) DO UPDATE
               SET is_on = EXCLUDED.is_on, changed_by = EXCLUDED.changed_by, changed_at = now()""",
        (name, on, by),
    )
    _reload()


def reset_for_tests() -> None:
    global _known, _loaded_at, _refreshing
    with _lock:
        _known, _loaded_at, _refreshing = None, 0.0, False
