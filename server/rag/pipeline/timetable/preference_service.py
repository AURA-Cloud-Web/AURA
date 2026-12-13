"""Persistent per-user scheduling preferences, override learning, and automation policy.

Uses `token_vault._connect()` for dual PostgreSQL (migration 024) + SQLite persistence.
All reads and writes are strictly scoped by `erp_id`.
"""

from __future__ import annotations

import datetime
import json
import os
import sqlite3
import threading
from typing import Any

from ..google_calendar import token_vault
from .goal_schemas import (
    AutomationLevel,
    AutomationPolicy,
    PreferenceOverrideSuggestion,
    SchedulingPreferences,
    SchedulingPreferencesUpdate,
)

OVERRIDE_SUGGESTION_THRESHOLD = 3

_SQLITE_SCHEMA_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()


class PreferenceServiceError(Exception):
    pass


class AutomationPolicyError(ValueError):
    """Raised when an invalid or disallowed automation policy is requested."""


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _require_erp_id(erp_id: str) -> str:
    cleaned = str(erp_id or "").strip()
    if not cleaned:
        raise ValueError("erp_id must not be empty.")
    return cleaned


def is_advanced_automation_allowed() -> bool:
    return os.environ.get("AURA_ALLOW_ADVANCED_AUTOMATION", "").strip().lower() == "true"


def _parse_json_col(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return default
    return default


def _ensure_table(conn: Any) -> None:
    if token_vault.uses_postgres():
        return
    db_key = str(token_vault.resolve_vault_db_path())
    if db_key in _INITIALIZED_DBS and isinstance(conn, sqlite3.Connection):
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gcal_scheduling_preferences'"
        ).fetchone()
        if exists:
            return
    with _SQLITE_SCHEMA_LOCK:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS gcal_scheduling_preferences (
                erp_id TEXT PRIMARY KEY,
                preferred_days TEXT NOT NULL DEFAULT '["mon","tue","wed","thu","fri","sat"]',
                preferred_windows TEXT NOT NULL DEFAULT '[]',
                morning_evening_bias TEXT NOT NULL DEFAULT 'balanced',
                min_break_minutes INTEGER NOT NULL DEFAULT 15,
                max_daily_study_minutes INTEGER NOT NULL DEFAULT 240,
                preferred_session_minutes INTEGER NOT NULL DEFAULT 60,
                max_sessions_per_day INTEGER NOT NULL DEFAULT 3,
                avoid_late_night INTEGER NOT NULL DEFAULT 1,
                late_night_cutoff_hour INTEGER NOT NULL DEFAULT 22,
                lecture_buffer_minutes INTEGER NOT NULL DEFAULT 15,
                exam_priority_weight REAL NOT NULL DEFAULT 1.5,
                blocked_windows TEXT NOT NULL DEFAULT '[]',
                learned_overrides_json TEXT NOT NULL DEFAULT '{}',
                automation_level INTEGER NOT NULL DEFAULT 0,
                automation_disabled INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        _INITIALIZED_DBS.add(db_key)


def _row_to_preferences(row: Any) -> SchedulingPreferences:
    d = dict(row)
    for ts_field in ("created_at", "updated_at"):
        val = d.get(ts_field)
        if isinstance(val, datetime.datetime):
            d[ts_field] = val.isoformat()

    return SchedulingPreferences(
        erp_id=str(d["erp_id"]),
        preferred_days=_parse_json_col(
            d.get("preferred_days"), ["mon", "tue", "wed", "thu", "fri", "sat"]
        ),
        preferred_windows=_parse_json_col(d.get("preferred_windows"), []),
        morning_evening_bias=d.get("morning_evening_bias", "balanced"),
        min_break_minutes=int(d["min_break_minutes"]),
        max_daily_study_minutes=int(d["max_daily_study_minutes"]),
        preferred_session_minutes=int(d["preferred_session_minutes"]),
        max_sessions_per_day=int(d["max_sessions_per_day"]),
        avoid_late_night=bool(d["avoid_late_night"]),
        late_night_cutoff_hour=int(d["late_night_cutoff_hour"]),
        lecture_buffer_minutes=int(d["lecture_buffer_minutes"]),
        exam_priority_weight=float(d["exam_priority_weight"]),
        blocked_windows=_parse_json_col(d.get("blocked_windows"), []),
        learned_overrides_json=_parse_json_col(d.get("learned_overrides_json"), {}),
        automation_level=AutomationLevel(int(d["automation_level"])),
        automation_disabled=bool(d["automation_disabled"]),
        created_at=d.get("created_at"),
        updated_at=d.get("updated_at"),
    )


def _upsert_preferences_row(conn: Any, prefs: SchedulingPreferences, *, now_iso: str) -> SchedulingPreferences:
    dumped = prefs.model_dump(mode="json")
    created_at = prefs.created_at or now_iso
    conn.execute(
        """INSERT INTO gcal_scheduling_preferences (
            erp_id, preferred_days, preferred_windows, morning_evening_bias,
            min_break_minutes, max_daily_study_minutes, preferred_session_minutes,
            max_sessions_per_day, avoid_late_night, late_night_cutoff_hour,
            lecture_buffer_minutes, exam_priority_weight, blocked_windows,
            learned_overrides_json, automation_level, automation_disabled,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (erp_id) DO UPDATE SET
            preferred_days = EXCLUDED.preferred_days,
            preferred_windows = EXCLUDED.preferred_windows,
            morning_evening_bias = EXCLUDED.morning_evening_bias,
            min_break_minutes = EXCLUDED.min_break_minutes,
            max_daily_study_minutes = EXCLUDED.max_daily_study_minutes,
            preferred_session_minutes = EXCLUDED.preferred_session_minutes,
            max_sessions_per_day = EXCLUDED.max_sessions_per_day,
            avoid_late_night = EXCLUDED.avoid_late_night,
            late_night_cutoff_hour = EXCLUDED.late_night_cutoff_hour,
            lecture_buffer_minutes = EXCLUDED.lecture_buffer_minutes,
            exam_priority_weight = EXCLUDED.exam_priority_weight,
            blocked_windows = EXCLUDED.blocked_windows,
            learned_overrides_json = EXCLUDED.learned_overrides_json,
            automation_level = EXCLUDED.automation_level,
            automation_disabled = EXCLUDED.automation_disabled,
            updated_at = EXCLUDED.updated_at""",
        (
            prefs.erp_id,
            json.dumps(dumped["preferred_days"]),
            json.dumps(dumped["preferred_windows"]),
            dumped["morning_evening_bias"],
            dumped["min_break_minutes"],
            dumped["max_daily_study_minutes"],
            dumped["preferred_session_minutes"],
            dumped["max_sessions_per_day"],
            bool(dumped["avoid_late_night"]),
            dumped["late_night_cutoff_hour"],
            dumped["lecture_buffer_minutes"],
            dumped["exam_priority_weight"],
            json.dumps(dumped["blocked_windows"]),
            json.dumps(dumped["learned_overrides_json"], default=str),
            int(dumped["automation_level"]),
            bool(dumped["automation_disabled"]),
            created_at,
            now_iso,
        ),
    )
    row = conn.execute(
        "SELECT * FROM gcal_scheduling_preferences WHERE erp_id = ?",
        (prefs.erp_id,),
    ).fetchone()
    return _row_to_preferences(row)


def get_preferences(erp_id: str) -> SchedulingPreferences:
    """Return stored preferences for `erp_id`, or default preferences if none exist."""
    uid = _require_erp_id(erp_id)
    with token_vault._connect() as conn:
        _ensure_table(conn)
        row = conn.execute(
            "SELECT * FROM gcal_scheduling_preferences WHERE erp_id = ?",
            (uid,),
        ).fetchone()
    if not row:
        return SchedulingPreferences(erp_id=uid)
    return _row_to_preferences(row)


def upsert_preferences(
    erp_id: str,
    patch: SchedulingPreferencesUpdate | dict[str, Any],
) -> SchedulingPreferences:
    """Validate and persist a partial or full preference update for `erp_id`."""
    uid = _require_erp_id(erp_id)
    update_model = (
        patch
        if isinstance(patch, SchedulingPreferencesUpdate)
        else SchedulingPreferencesUpdate.model_validate(patch)
    )
    patch_data = update_model.model_dump(exclude_none=True, mode="json")
    now_iso = _now_iso()

    with token_vault._connect(immediate=True) as conn:
        _ensure_table(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"prefs:{uid}",))
        row = conn.execute(
            "SELECT * FROM gcal_scheduling_preferences WHERE erp_id = ?",
            (uid,),
        ).fetchone()
        current = _row_to_preferences(row) if row else SchedulingPreferences(erp_id=uid)
        merged_dict = current.model_dump(mode="json")
        merged_dict.update(patch_data)
        learned = dict(merged_dict.get("learned_overrides_json") or {})
        obs = dict(learned.get("observations") or {})
        for key, new_val in patch_data.items():
            entry = obs.get(key)
            if isinstance(entry, dict) and entry.get("last_value") == new_val:
                obs.pop(key, None)
            elif key in obs:
                obs.pop(key, None)
        learned["observations"] = obs
        merged_dict["learned_overrides_json"] = learned
        merged = SchedulingPreferences.model_validate(merged_dict)
        return _upsert_preferences_row(conn, merged, now_iso=now_iso)


def delete_preferences(erp_id: str) -> bool:
    """Delete persisted preferences for `erp_id` (resets to server defaults)."""
    uid = _require_erp_id(erp_id)
    with token_vault._connect(immediate=True) as conn:
        _ensure_table(conn)
        cur = conn.execute(
            "DELETE FROM gcal_scheduling_preferences WHERE erp_id = ?",
            (uid,),
        )
        return cur.rowcount > 0


def reset_learned_preferences(erp_id: str) -> SchedulingPreferences:
    """Clear learned override observations for `erp_id` without resetting explicit settings."""
    uid = _require_erp_id(erp_id)
    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_table(conn)
        row = conn.execute(
            "SELECT * FROM gcal_scheduling_preferences WHERE erp_id = ?",
            (uid,),
        ).fetchone()
        if not row:
            return SchedulingPreferences(erp_id=uid)
        conn.execute(
            """UPDATE gcal_scheduling_preferences
               SET learned_overrides_json = '{}', updated_at = ?
               WHERE erp_id = ?""",
            (now_iso, uid),
        )
        updated = conn.execute(
            "SELECT * FROM gcal_scheduling_preferences WHERE erp_id = ?",
            (uid,),
        ).fetchone()
    return _row_to_preferences(updated)


def record_override_observation(
    erp_id: str,
    patch_fields: SchedulingPreferencesUpdate | dict[str, Any],
) -> list[PreferenceOverrideSuggestion]:
    """Track manual override patterns and surface suggestions only at >= 3 consistent overrides."""
    uid = _require_erp_id(erp_id)
    update_model = (
        patch_fields
        if isinstance(patch_fields, SchedulingPreferencesUpdate)
        else SchedulingPreferencesUpdate.model_validate(patch_fields)
    )
    observed = update_model.model_dump(exclude_none=True, mode="json")
    if not observed:
        return []

    now_iso = _now_iso()
    suggestions: list[PreferenceOverrideSuggestion] = []

    with token_vault._connect(immediate=True) as conn:
        _ensure_table(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"prefs:{uid}",))
        row = conn.execute(
            "SELECT * FROM gcal_scheduling_preferences WHERE erp_id = ?",
            (uid,),
        ).fetchone()
        current = _row_to_preferences(row) if row else SchedulingPreferences(erp_id=uid)
        current_dumped = current.model_dump(mode="json")

        learned = dict(current.learned_overrides_json or {})
        observations = dict(learned.get("observations") or {})

        for field_name, observed_val in observed.items():
            current_val = current_dumped.get(field_name)
            if observed_val == current_val:
                observations.pop(field_name, None)
                continue

            prev = observations.get(field_name)
            if isinstance(prev, dict) and prev.get("last_value") == observed_val:
                count = int(prev.get("count", 0)) + 1
            else:
                count = 1

            observations[field_name] = {
                "last_value": observed_val,
                "count": count,
                "updated_at": now_iso,
            }

            if count >= OVERRIDE_SUGGESTION_THRESHOLD:
                suggestions.append(
                    PreferenceOverrideSuggestion(
                        field=field_name,
                        suggested_value=observed_val,
                        current_value=current_val,
                        observation_count=count,
                        confidence=min(1.0, round(count / 5.0, 2)),
                        reason=(
                            f"Observed {count} consistent manual overrides for "
                            f"{field_name}; would you like to save this preference?"
                        ),
                        requires_confirmation=True,
                    )
                )

        learned["observations"] = observations
        updated_prefs = current.model_copy(update={"learned_overrides_json": learned})
        _upsert_preferences_row(conn, updated_prefs, now_iso=now_iso)

    return suggestions


def _to_policy(prefs: SchedulingPreferences) -> AutomationPolicy:
    allowed = is_advanced_automation_allowed()
    if prefs.automation_disabled:
        effective = AutomationLevel.SUGGEST_ONLY
    elif prefs.automation_level == AutomationLevel.ADVANCED_AUTOMATION and not allowed:
        effective = AutomationLevel.LIMITED_APPROVED_AUTOMATION
    else:
        effective = prefs.automation_level

    return AutomationPolicy(
        erp_id=prefs.erp_id,
        automation_level=prefs.automation_level,
        automation_disabled=prefs.automation_disabled,
        effective_level=effective,
        advanced_automation_allowed=allowed,
        updated_at=prefs.updated_at,
    )


def get_automation_policy(erp_id: str) -> AutomationPolicy:
    """Return the user's automation policy (default Level 0)."""
    prefs = get_preferences(erp_id)
    return _to_policy(prefs)


def set_automation_policy(
    erp_id: str,
    level: int | AutomationLevel,
    disabled: bool = False,
) -> AutomationPolicy:
    """Update the user's automation level (0-3) and disabled flag."""
    uid = _require_erp_id(erp_id)
    try:
        level_enum = AutomationLevel(int(level))
    except (TypeError, ValueError) as exc:
        raise AutomationPolicyError("automation_level must be an integer between 0 and 3.") from exc

    if level_enum == AutomationLevel.ADVANCED_AUTOMATION and not is_advanced_automation_allowed():
        raise AutomationPolicyError(
            "Level 3 advanced automation is disabled unless AURA_ALLOW_ADVANCED_AUTOMATION=true."
        )

    now_iso = _now_iso()
    with token_vault._connect(immediate=True) as conn:
        _ensure_table(conn)
        if token_vault.uses_postgres():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (f"prefs:{uid}",))
        row = conn.execute(
            "SELECT * FROM gcal_scheduling_preferences WHERE erp_id = ?",
            (uid,),
        ).fetchone()
        current = _row_to_preferences(row) if row else SchedulingPreferences(erp_id=uid)
        updated = current.model_copy(
            update={
                "automation_level": level_enum,
                "automation_disabled": bool(disabled),
            }
        )
        saved = _upsert_preferences_row(conn, updated, now_iso=now_iso)
    return _to_policy(saved)


def disable_all_automation(erp_id: str) -> AutomationPolicy:
    """Immediately disable all automated calendar changes and revert level to 0."""
    return set_automation_policy(erp_id, AutomationLevel.SUGGEST_ONLY, disabled=True)
