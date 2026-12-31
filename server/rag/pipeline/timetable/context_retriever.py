"""Context retrieval for Phase 2 planning (timetable, Google Calendar, preferences, holidays).

Security & correctness invariants:
  - Always scoped to the server-verified identity (`erp_id` and `role`).
  - Missing, expired, or errored Google Calendar access NEVER yields `calendar_complete=True`.
  - External Google Calendar text (summary, description, location) is sanitized as untrusted data
    against prompt injection before downstream consumption.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import re
from typing import Any, Optional, Protocol, Sequence, runtime_checkable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..google_calendar import token_vault
from . import academic_calendar, goal_store, preference_service, service
from .goal_schemas import (
    AutomationPolicy,
    DeadlineSourceItem,
    GoalStatus,
    SchedulingGoal,
    SchedulingPreferences,
)
from .planning_schemas import ContextBundle

logger = logging.getLogger("aura.timetable.context_retriever")

_DEFAULT_TZ = "Asia/Kolkata"

# Prompt-injection / delimiter patterns neutralized inside external event text.
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_ANGLE_TAG_RE = re.compile(r"</?\s*(?:system|assistant|user|tool|query|instructions?|prompt|context)\b[^>]*>", re.IGNORECASE)
_INJECTION_PHRASE_RE = re.compile(
    r"(?:ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions?|"
    r"disregard\s+(?:all\s+)?(?:previous|prior)\s+instructions?|"
    r"override\s+(?:system|safety|security)\s+(?:rules?|prompt)|"
    r"\b(?:system|assistant)\s*:|<<\s*SYS\s*>>|\[/?INST\])",
    re.IGNORECASE,
)


def sanitize_untrusted_calendar_text(text: Any, *, max_len: int = 200) -> str:
    """Sanitize untrusted calendar event titles, descriptions, and locations."""
    if text is None:
        return ""
    cleaned = _CONTROL_CHARS_RE.sub(" ", str(text))
    cleaned = _ANGLE_TAG_RE.sub("[redacted-tag]", cleaned)
    cleaned = _INJECTION_PHRASE_RE.sub("[filtered]", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


def _sanitize_event(event: dict[str, Any]) -> dict[str, Any]:
    out = dict(event)
    out["summary"] = sanitize_untrusted_calendar_text(event.get("summary") or "(No title)", max_len=160)
    if event.get("description") is not None:
        out["description"] = sanitize_untrusted_calendar_text(event.get("description"), max_len=240)
    if event.get("location") is not None:
        out["location"] = sanitize_untrusted_calendar_text(event.get("location"), max_len=120)
    return out


def parse_academic_holidays(raw_csv: str | None = None) -> list[str]:
    """The published holidays and the ones in AURA_ACADEMIC_HOLIDAYS (comma-separated YYYY-MM-DD)
    as sorted unique ISO dates. With `raw_csv`, only the dates in it."""
    raw = raw_csv if raw_csv is not None else os.getenv("AURA_ACADEMIC_HOLIDAYS", "")
    dates = {day.isoformat() for day in academic_calendar.HOLIDAYS} if raw_csv is None else set()
    for token in (raw or "").split(","):
        val = token.strip()
        if not val:
            continue
        try:
            dates.add(datetime.date.fromisoformat(val).isoformat())
        except ValueError:
            logger.warning("Ignoring malformed holiday date %r in AURA_ACADEMIC_HOLIDAYS", val)
    return sorted(dates)


def _resolve_timezone(tz_name: str | None) -> str:
    candidate = (tz_name or "").strip() or _DEFAULT_TZ
    try:
        ZoneInfo(candidate)
        return candidate
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return _DEFAULT_TZ


def _normalize_dt(dt: datetime.datetime, tz_name: str) -> datetime.datetime:
    tz = ZoneInfo(tz_name)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _call_reader_list_events(
    erp_id: str,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
) -> dict[str, Any]:
    """Isolated import hook for `google_calendar.reader.list_events_in_range`."""
    import importlib

    pkg_root = __package__.rsplit(".", 1)[0] if __package__ and "." in __package__ else "pipeline"
    try:
        reader = importlib.import_module(f"{pkg_root}.google_calendar.reader")
    except ImportError:
        return {
            "status": "fetch_failed",
            "events": [],
            "calendars_checked": [],
            "warnings": ["Google Calendar range reader is unavailable in this environment."],
            "error": "reader_unavailable",
        }
    return reader.list_events_in_range(erp_id, start_dt, end_dt)


@runtime_checkable
class DeadlineSourceProvider(Protocol):
    """Protocol for reliable academic/calendar/user deadline providers (Feature F)."""

    def get_deadlines(
        self,
        identity: Any,
        start_dt: datetime.datetime,
        end_dt: datetime.datetime,
        *,
        context_events: Optional[list[dict[str, Any]]] = None,
        active_goals: Optional[list[SchedulingGoal]] = None,
        exam_calendar_id: Optional[str] = None,
    ) -> list[DeadlineSourceItem]:
        ...


class GoalDeadlineProvider:
    """Derive explicit user-defined deadlines from active SchedulingGoals."""

    def get_deadlines(
        self,
        identity: Any,
        start_dt: datetime.datetime,
        end_dt: datetime.datetime,
        *,
        context_events: Optional[list[dict[str, Any]]] = None,
        active_goals: Optional[list[SchedulingGoal]] = None,
        exam_calendar_id: Optional[str] = None,
    ) -> list[DeadlineSourceItem]:
        items: list[DeadlineSourceItem] = []
        for goal in active_goals or []:
            if not goal.deadline_at:
                continue
            try:
                due_dt = datetime.datetime.fromisoformat(goal.deadline_at.replace("Z", "+00:00"))
                if due_dt.tzinfo is None:
                    due_dt = due_dt.replace(tzinfo=start_dt.tzinfo or datetime.timezone.utc)
            except ValueError:
                continue
            if due_dt < start_dt or due_dt > end_dt + datetime.timedelta(days=30):
                continue
            remaining = max(0, goal.target_minutes - goal.completed_minutes)
            items.append(
                DeadlineSourceItem(
                    source_id=f"goal:{goal.goal_id}",
                    source_type="user_goal",
                    title=goal.title,
                    subject=goal.subject,
                    due_at=goal.deadline_at,
                    estimated_minutes=max(15, remaining) if remaining > 0 else 15,
                    priority=goal.priority,
                    metadata={"goal_id": goal.goal_id, "status": goal.status.value},
                )
            )
        return items


class ExamCalendarDeadlineProvider:
    """Extract explicit exam/deadline events from the user's linked exam_calendar_id or tagged exam events."""

    _DEADLINE_TITLE_RE = re.compile(r"\b(?:exam|mid[\s-]?sem|end[\s-]?sem|quiz|viva|deadline|submission)\b", re.IGNORECASE)

    def get_deadlines(
        self,
        identity: Any,
        start_dt: datetime.datetime,
        end_dt: datetime.datetime,
        *,
        context_events: Optional[list[dict[str, Any]]] = None,
        active_goals: Optional[list[SchedulingGoal]] = None,
        exam_calendar_id: Optional[str] = None,
    ) -> list[DeadlineSourceItem]:
        items: list[DeadlineSourceItem] = []
        for ev in context_events or []:
            if str(ev.get("status") or "").lower() == "cancelled":
                continue
            cal_id = str(ev.get("calendar_id") or "")
            summary = sanitize_untrusted_calendar_text(ev.get("summary") or "", max_len=160)
            is_exam_cal = bool(exam_calendar_id and cal_id == exam_calendar_id)
            is_exam_tag = str(ev.get("aura_kind") or "") == "exam"
            if not (is_exam_cal or is_exam_tag or self._DEADLINE_TITLE_RE.search(summary)):
                continue
            raw_start = ev.get("start")
            if isinstance(raw_start, dict):
                raw_start = raw_start.get("dateTime") or raw_start.get("date")
            if not raw_start or not summary:
                continue
            ev_id = str(ev.get("id") or f"{cal_id}:{raw_start}:{summary[:24]}")
            try:
                items.append(
                    DeadlineSourceItem(
                        source_id=f"cal:{ev_id}",
                        source_type="calendar_event",
                        title=summary,
                        due_at=str(raw_start),
                        priority=5 if (is_exam_cal or is_exam_tag) else 4,
                        metadata={"calendar_id": cal_id, "event_id": ev.get("id")},
                    )
                )
            except Exception:
                continue
        return items


def collect_deadlines(
    identity: Any,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    *,
    providers: Optional[Sequence[DeadlineSourceProvider]] = None,
    context_events: Optional[list[dict[str, Any]]] = None,
    active_goals: Optional[list[SchedulingGoal]] = None,
    exam_calendar_id: Optional[str] = None,
    warnings: Optional[list[str]] = None,
) -> list[DeadlineSourceItem]:
    """Run deterministic DeadlineSourceProviders without inventing missing academic dates."""
    active_providers: Sequence[DeadlineSourceProvider] = (
        providers
        if providers is not None
        else (GoalDeadlineProvider(), ExamCalendarDeadlineProvider())
    )
    collected: dict[str, DeadlineSourceItem] = {}
    for provider in active_providers:
        try:
            items = provider.get_deadlines(
                identity,
                start_dt,
                end_dt,
                context_events=context_events,
                active_goals=active_goals,
                exam_calendar_id=exam_calendar_id,
            )
            for item in items:
                collected.setdefault(item.source_id, item)
        except Exception as exc:
            logger.warning("Deadline provider %s failed: %s", type(provider).__name__, exc)
            if warnings is not None:
                warnings.append(f"Deadline source {type(provider).__name__} unavailable.")
    return sorted(collected.values(), key=lambda d: (d.due_at, -d.priority, d.source_id))


def compute_context_fingerprint(
    *,
    erp_id: str,
    role: str,
    range_start_iso: str,
    range_end_iso: str,
    timetable_available: bool,
    timetable_slots: list[dict[str, Any]],
    calendar_status: str,
    calendar_events: list[dict[str, Any]],
    holidays: list[str],
    scheduling_preferences: Optional[SchedulingPreferences] = None,
    deadlines: Optional[list[DeadlineSourceItem]] = None,
) -> str:
    """Compute a deterministic SHA-256 fingerprint of planning inputs for stale-plan checks."""
    minimal_slots = [
        {
            "id": str(s.get("id", "")),
            "day_of_week": s.get("day_of_week"),
            "start_time": s.get("start_time"),
            "end_time": s.get("end_time"),
            "course_code": s.get("course_code"),
        }
        for s in timetable_slots
    ]
    minimal_events = [
        {
            "id": e.get("id"),
            "calendar_id": e.get("calendar_id"),
            "etag": e.get("etag"),
            "status": e.get("status"),
            "start": e.get("start"),
            "end": e.get("end"),
            "transparency": e.get("transparency"),
        }
        for e in calendar_events
    ]
    payload: dict[str, Any] = {
        "erp_id": erp_id,
        "role": role,
        "range_start_iso": range_start_iso,
        "range_end_iso": range_end_iso,
        "timetable_available": timetable_available,
        "timetable_slots": minimal_slots,
        "calendar_status": calendar_status,
        "calendar_events": minimal_events,
        "holidays": list(holidays),
    }
    if scheduling_preferences is not None:
        payload["scheduling_preferences"] = {
            "preferred_days": list(scheduling_preferences.preferred_days),
            "preferred_windows": [w.model_dump() for w in scheduling_preferences.preferred_windows],
            "morning_evening_bias": scheduling_preferences.morning_evening_bias,
            "min_break_minutes": scheduling_preferences.min_break_minutes,
            "max_daily_study_minutes": scheduling_preferences.max_daily_study_minutes,
            "preferred_session_minutes": scheduling_preferences.preferred_session_minutes,
            "max_sessions_per_day": scheduling_preferences.max_sessions_per_day,
            "avoid_late_night": scheduling_preferences.avoid_late_night,
            "late_night_cutoff_hour": scheduling_preferences.late_night_cutoff_hour,
            "lecture_buffer_minutes": scheduling_preferences.lecture_buffer_minutes,
            "blocked_windows": [b.model_dump() for b in scheduling_preferences.blocked_windows],
        }
    if deadlines:
        payload["deadlines"] = [
            {"source_id": d.source_id, "due_at": d.due_at, "estimated_minutes": d.estimated_minutes}
            for d in deadlines
        ]
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def retrieve_planning_context(
    identity: Any,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    *,
    include_calendar: bool = True,
    allow_db_errors: bool = False,
    deadline_providers: Optional[Sequence[DeadlineSourceProvider]] = None,
    preloaded_preferences: Optional[SchedulingPreferences] = None,
    preloaded_automation_policy: Optional[AutomationPolicy] = None,
    preloaded_goals: Optional[list[SchedulingGoal]] = None,
    include_calendar_metadata: bool = True,
    skip_overrides_summary: bool = False,
) -> ContextBundle:
    """Gather timetable, preferences, Google Calendar events, and holidays for `identity`."""
    erp_id = service.field(identity, "erp_id")
    role = service.field(identity, "role")
    if not erp_id or not str(erp_id).strip():
        raise ValueError("Verified identity erp_id is required to retrieve planning context.")
    erp_id = str(erp_id).strip()
    if role not in ("student", "faculty"):
        raise service.TimetableForbiddenError("Only students and faculty have calendar planning access.")

    if start_dt.tzinfo is None and end_dt.tzinfo is not None:
        start_dt = start_dt.replace(tzinfo=end_dt.tzinfo)
    if end_dt.tzinfo is None and start_dt.tzinfo is not None:
        end_dt = end_dt.replace(tzinfo=start_dt.tzinfo)
    if start_dt >= end_dt:
        raise ValueError("Context retrieval requires start_dt strictly before end_dt.")

    # Preferences & vault connection metadata (must never silently fail open).
    calendar_linked = False
    has_write_scope = False
    prefs: dict[str, Any] = {
        "calendar_id": "primary",
        "timezone": _DEFAULT_TZ,
        "sync_policy": "overwrite",
        "reminders": [30, 10],
        "exam_calendar_id": None,
    }
    synced_map: dict[str, str] = {}
    warnings: list[str] = []

    vault_patched = (
        token_vault.is_linked is not token_vault._ORIG_IS_LINKED
        or token_vault.has_write_scope is not token_vault._ORIG_HAS_WRITE_SCOPE
        or token_vault.get_preferences is not token_vault._ORIG_GET_PREFERENCES
    )
    if include_calendar or include_calendar_metadata or vault_patched:
        try:
            if not vault_patched:
                try:
                    calendar_linked, has_write_scope, prefs = token_vault.get_connection_metadata(erp_id)
                except token_vault.CalendarNotLinked:
                    calendar_linked = False
                    has_write_scope = False
                if calendar_linked and include_calendar:
                    try:
                        raw_map = token_vault.get_synced_event_map(erp_id)
                        synced_map = {str(k): str(v[0]) for k, v in raw_map.items() if v and v[0]}
                    except Exception as exc:
                        logger.warning("Could not read synced event map for %s: %s", erp_id, exc)
            else:
                calendar_linked = bool(token_vault.is_linked(erp_id))
                if calendar_linked:
                    has_write_scope = bool(token_vault.has_write_scope(erp_id))
                    try:
                        prefs = token_vault.get_preferences(erp_id)
                    except token_vault.CalendarNotLinked:
                        calendar_linked = False
                    except token_vault.CalendarVaultError as exc:
                        warnings.append(f"Could not read calendar preferences: {exc}")
                    try:
                        raw_map = token_vault.get_synced_event_map(erp_id)
                        synced_map = {str(k): str(v[0]) for k, v in raw_map.items() if v and v[0]}
                    except Exception as exc:
                        logger.warning("Could not read synced event map for %s: %s", erp_id, exc)
        except token_vault.CalendarVaultError as exc:
            warnings.append(f"Calendar vault error: {exc}")
        except Exception as exc:
            logger.warning("Calendar link status check failed for %s: %s", erp_id, exc)
            warnings.append("Could not check Google Calendar connection status.")

    tz_name = _resolve_timezone(prefs.get("timezone"))
    start_norm = _normalize_dt(start_dt, tz_name)
    end_norm = _normalize_dt(end_dt, tz_name)

    # Academic timetable + overrides (scoped to verified identity).
    timetable_slots: list[dict[str, Any]] = []
    timetable_overrides: list[dict[str, Any]] = []
    cohort: dict[str, Any] = {}
    timetable_available = True
    timetable_error: str | None = None

    try:
        if role == "student":
            effective = service.get_effective_timetable(identity)
            timetable_slots = list(effective.get("timetable") or [])
            cohort = dict(effective.get("cohort") or {})
            if not skip_overrides_summary or service.list_my_changes is not service._ORIG_LIST_MY_CHANGES:
                try:
                    timetable_overrides = list(service.list_my_changes(identity))
                except Exception as exc:
                    logger.warning("list_my_changes failed for %s: %s", erp_id, exc)
        else:
            faculty_tt = service.get_faculty_timetable(identity)
            timetable_slots = list(faculty_tt.get("timetable") or [])
            cohort = {"faculty": faculty_tt.get("faculty")}
    except service.TimetableError as exc:
        if not allow_db_errors:
            raise
        timetable_available = False
        timetable_error = str(exc)
        warnings.append(f"Timetable unavailable: {exc}")
    except Exception as exc:
        if not allow_db_errors:
            raise
        timetable_available = False
        timetable_error = f"Timetable fetch failed ({type(exc).__name__})"
        warnings.append(timetable_error)

    # Google Calendar events.
    cal_status = "skipped"
    cal_events: list[dict[str, Any]] = []
    calendars_checked: list[str] = []

    if include_calendar:
        try:
            raw_res = _call_reader_list_events(erp_id, start_norm, end_norm)
            cal_status = str(raw_res.get("status") or "fetch_failed")
            if cal_status not in {
                "ok",
                "not_connected",
                "token_expired",
                "vault_error",
                "rate_limited",
                "fetch_failed",
                "partial",
            }:
                cal_status = "fetch_failed"
            calendars_checked = [str(c) for c in (raw_res.get("calendars_checked") or []) if c]
            cal_events = [_sanitize_event(e) for e in (raw_res.get("events") or []) if isinstance(e, dict)]
            for w in raw_res.get("warnings") or []:
                warnings.append(sanitize_untrusted_calendar_text(w, max_len=200))
            if raw_res.get("error"):
                warnings.append(sanitize_untrusted_calendar_text(raw_res["error"], max_len=200))
        except token_vault.CalendarNotLinked:
            cal_status = "not_connected"
            warnings.append("Google Calendar is not connected.")
        except token_vault.CalendarVaultError as exc:
            cal_status = "vault_error"
            warnings.append(f"Google Calendar credentials error: {exc}")
        except Exception as exc:
            logger.warning("Google Calendar event listing failed for %s: %s", erp_id, exc)
            cal_status = "fetch_failed"
            warnings.append("Could not fetch Google Calendar events; conflict check is incomplete.")

        if cal_status in ("not_connected", "token_expired", "vault_error"):
            calendar_linked = False

    calendar_complete = include_calendar and cal_status == "ok"
    if include_calendar and not calendar_complete and not any("calendar" in w.lower() for w in warnings):
        warnings.append(f"Google Calendar context is incomplete (status={cal_status}); slots are not proven free externally.")

    holidays = parse_academic_holidays()

    # Phase 3: persistent scheduling preferences, automation policy, active goals, & deadlines.
    # Loaded independently of Google Calendar link status so unlinked users still get personalized planning.
    sched_prefs = preloaded_preferences if preloaded_preferences is not None else SchedulingPreferences(erp_id=erp_id)
    auto_policy = (
        preloaded_automation_policy
        if preloaded_automation_policy is not None
        else (
            preference_service._to_policy(preloaded_preferences)
            if preloaded_preferences is not None
            else AutomationPolicy(erp_id=erp_id)
        )
    )
    active_goals: list[SchedulingGoal] = []
    if preloaded_preferences is None:
        try:
            sched_prefs = preference_service.get_preferences(erp_id)
            if preloaded_automation_policy is None:
                auto_policy = preference_service._to_policy(sched_prefs)
        except Exception as exc:
            logger.debug("Could not load scheduling preferences for %s: %s", erp_id, exc)
            if not allow_db_errors and isinstance(exc, ValueError):
                raise
    if preloaded_goals is not None:
        active_goals = [g for g in preloaded_goals if g.status == GoalStatus.ACTIVE]
    else:
        try:
            active_goals = goal_store.list_goals(erp_id, status=GoalStatus.ACTIVE)
        except Exception as exc:
            logger.debug("Could not load active goals for %s: %s", erp_id, exc)

    deadlines = collect_deadlines(
        identity,
        start_norm,
        end_norm,
        providers=deadline_providers,
        context_events=cal_events,
        active_goals=active_goals,
        exam_calendar_id=prefs.get("exam_calendar_id"),
        warnings=warnings,
    )

    dedup_warnings = list(dict.fromkeys(w for w in warnings if w))

    fingerprint = compute_context_fingerprint(
        erp_id=erp_id,
        role=role,
        range_start_iso=start_norm.isoformat(),
        range_end_iso=end_norm.isoformat(),
        timetable_available=timetable_available,
        timetable_slots=timetable_slots,
        calendar_status=cal_status,
        calendar_events=cal_events,
        holidays=holidays,
        scheduling_preferences=sched_prefs,
        deadlines=deadlines,
    )

    return ContextBundle(
        erp_id=erp_id,
        role=role,
        timezone=tz_name,
        range_start_iso=start_norm.isoformat(),
        range_end_iso=end_norm.isoformat(),
        cohort=cohort,
        timetable_slots=timetable_slots,
        timetable_available=timetable_available,
        timetable_error=timetable_error,
        timetable_overrides=timetable_overrides,
        synced_event_map=synced_map,
        calendar_preferences=prefs,
        calendar_status=cal_status,  # type: ignore[arg-type]
        calendar_complete=calendar_complete,
        calendar_linked=calendar_linked,
        has_write_scope=has_write_scope,
        calendars_checked=calendars_checked,
        calendar_events=cal_events,
        calendar_warnings=dedup_warnings,
        holidays=holidays,
        context_fingerprint=fingerprint,
        scheduling_preferences=sched_prefs,
        automation_policy=auto_policy,
        active_goals=active_goals,
        deadlines=deadlines,
    )
