"""Deterministic free-slot discovery, conflict detection, and slot ranking.

Zero LLM calls. Performs all interval arithmetic using timezone-aware ZoneInfo
datetimes, respecting university holidays, recurring weekly timetable slots,
all-day Google Calendar events (exclusive end.date), transparent events,
midnight-crossing events, preferred time windows, and buffer time.
"""

from __future__ import annotations

import datetime
from functools import lru_cache
from typing import Any, Optional
from zoneinfo import ZoneInfo

from . import academic_calendar
from .goal_schemas import (
    BlockedWindow,
    DayOfWeek,
    ExplanationMetadata,
    MorningEveningBias,
    SchedulingPreferences,
    TimeWindow,
    accepted_by,
)
from .planning_schemas import (
    ConflictItem,
    ContextBundle,
    FreeSlotOption,
    SlotDiscoveryResult,
    SlotSearchRequest,
)

# The longest range that one search may cover.
MAX_SEARCH_DAYS = 370
# Free time beside a session counts up to this many minutes.
_MAX_USEFUL_GAP_MINUTES = 60

_DOW_TO_ABBR: tuple[DayOfWeek, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _parse_hhmm(hhmm: str, label: str) -> datetime.time:
    raw = (hhmm or "").strip()
    parts = raw.split(":")
    if len(parts) not in (2, 3):
        raise ValueError(f"{label} must be in HH:MM format, got {hhmm!r}")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        second = int(parts[2]) if len(parts) == 3 else 0
        return datetime.time(hour, minute, second)
    except ValueError as exc:
        raise ValueError(f"Invalid {label} time {hhmm!r}") from exc


@lru_cache(maxsize=4096)
def _parse_iso_datetime(value: str, tz: ZoneInfo) -> datetime.datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=tz)
        return dt.astimezone(tz)
    except (ValueError, OverflowError):
        return None


def _intervals_overlap(
    a_start: datetime.datetime,
    a_end: datetime.datetime,
    b_start: datetime.datetime,
    b_end: datetime.datetime,
) -> bool:
    return a_start < b_end and b_start < a_end


def _parse_event_span(
    ev: dict[str, Any],
    tz: ZoneInfo,
    range_start: datetime.datetime,
    range_end: datetime.datetime,
) -> tuple[datetime.datetime, datetime.datetime] | None:
    raw_start = ev.get("start")
    raw_end = ev.get("end")
    if isinstance(raw_start, dict):
        raw_start = raw_start.get("dateTime") or raw_start.get("date")
    if isinstance(raw_end, dict):
        raw_end = raw_end.get("dateTime") or raw_end.get("date")
    if not isinstance(raw_start, str) or not isinstance(raw_end, str):
        return None

    is_all_day = bool(ev.get("all_day")) or (len(raw_start.strip()) == 10 and len(raw_end.strip()) == 10)
    if is_all_day:
        if len(raw_start.strip()) != 10 or len(raw_end.strip()) != 10:
            return None
        try:
            start_d = datetime.date.fromisoformat(raw_start.strip())
            end_d = datetime.date.fromisoformat(raw_end.strip())
        except ValueError:
            return None
        if start_d >= end_d:
            return None
        # Google Calendar all-day end.date is exclusive.
        ev_start = datetime.datetime.combine(start_d, datetime.time.min, tzinfo=tz)
        ev_end = datetime.datetime.combine(end_d, datetime.time.min, tzinfo=tz)
    else:
        ev_start = _parse_iso_datetime(raw_start, tz)
        ev_end = _parse_iso_datetime(raw_end, tz)
        if ev_start is None or ev_end is None or ev_start >= ev_end:
            return None

    clamped_start = max(ev_start, range_start)
    clamped_end = min(ev_end, range_end)
    if clamped_start >= clamped_end:
        return None
    return clamped_start, clamped_end


def compute_existing_study_load(
    context: ContextBundle,
    range_start: datetime.datetime,
    range_end: datetime.datetime,
) -> dict[str, tuple[int, int]]:
    """Aggregate (scheduled_minutes, session_count) per date for AURA-managed study/goal events."""
    tz = ZoneInfo(context.timezone)
    start_dt = range_start.astimezone(tz) if range_start.tzinfo else range_start.replace(tzinfo=tz)
    end_dt = range_end.astimezone(tz) if range_end.tzinfo else range_end.replace(tzinfo=tz)
    load: dict[str, tuple[int, int]] = {}
    for ev in context.calendar_events:
        if str(ev.get("status") or "").lower() == "cancelled":
            continue
        if not ev.get("aura_managed"):
            continue
        if str(ev.get("aura_kind") or "") not in ("study_session", "goal_session"):
            continue
        span = _parse_event_span(ev, tz, start_dt, end_dt)
        if span is None:
            continue
        ev_start, ev_end = span
        mins = max(0, int((ev_end - ev_start).total_seconds() // 60))
        if mins <= 0:
            continue
        d_key = ev_start.date().isoformat()
        prev_mins, prev_cnt = load.get(d_key, (0, 0))
        load[d_key] = (prev_mins + mins, prev_cnt + 1)
    return load


def resolve_slot_search_request(
    base: SlotSearchRequest,
    preferences: Optional[SchedulingPreferences] = None,
    *,
    override_fields: Optional[dict[str, Any]] = None,
) -> SlotSearchRequest:
    """Merge preference layers deterministically: override_fields > request > saved preferences > defaults."""
    updates: dict[str, Any] = {}
    if preferences is not None and not base.ignore_saved_preferences:
        if base.preferred_days is None:
            updates["preferred_days"] = list(preferences.preferred_days)
        if not base.preferred_windows and base.preferred_window_start is None and base.preferred_window_end is None:
            updates["preferred_windows"] = list(preferences.preferred_windows)
        if not base.blocked_windows:
            updates["blocked_windows"] = list(preferences.blocked_windows)
        if base.morning_evening_bias == "balanced":
            updates["morning_evening_bias"] = preferences.morning_evening_bias
        if base.min_break_minutes == 0:
            updates["min_break_minutes"] = preferences.min_break_minutes
        if base.max_daily_study_minutes is None:
            updates["max_daily_study_minutes"] = preferences.max_daily_study_minutes
        if base.max_sessions_per_day is None:
            updates["max_sessions_per_day"] = preferences.max_sessions_per_day
        if not base.avoid_late_night and preferences.avoid_late_night:
            updates["avoid_late_night"] = True
        if base.late_night_cutoff_hour == 22:
            updates["late_night_cutoff_hour"] = preferences.late_night_cutoff_hour
        if base.lecture_buffer_minutes == 0:
            updates["lecture_buffer_minutes"] = preferences.lecture_buffer_minutes

    if base.preferred_window_start is not None and base.preferred_window_end is not None:
        updates["preferred_windows"] = [
            TimeWindow(start=base.preferred_window_start, end=base.preferred_window_end)
        ]

    eff = base.model_copy(update=updates) if updates else base
    if override_fields:
        clean_overrides = {
            k: v
            for k, v in override_fields.items()
            if k in SlotSearchRequest.model_fields and v is not None
        }
        if clean_overrides:
            eff, _ = accepted_by(SlotSearchRequest, eff.model_dump(), clean_overrides)
    return eff


def build_busy_intervals(
    context: ContextBundle,
    range_start: datetime.datetime,
    range_end: datetime.datetime,
    *,
    extra_busy: list[ConflictItem] | None = None,
    blocked_windows: list[BlockedWindow] | None = None,
) -> tuple[list[ConflictItem], list[str]]:
    """Expand timetable classes, Google Calendar events, and user restrictions into ConflictItems."""
    tz = ZoneInfo(context.timezone)
    start_dt = range_start.astimezone(tz) if range_start.tzinfo else range_start.replace(tzinfo=tz)
    end_dt = range_end.astimezone(tz) if range_end.tzinfo else range_end.replace(tzinfo=tz)
    if start_dt >= end_dt:
        raise ValueError("range_start must be strictly before range_end.")

    holidays = set(context.holidays)
    busy: list[ConflictItem] = []
    warnings: list[str] = []

    # Track expanded timetable (slot_id, start, end) to avoid double-counting synced Google events.
    expanded_tt_keys: set[tuple[str, str, str]] = set()
    active_slot_ids = {str(s.get("id")) for s in context.timetable_slots if s.get("id") is not None}

    cur_date = start_dt.date()
    end_date = end_dt.date()
    while cur_date <= end_date:
        if cur_date.isoformat() not in holidays:
            dow = academic_calendar.class_weekday(cur_date, context.erp_id)
            for slot in context.timetable_slots:
                if slot.get("day_of_week") != dow:
                    continue
                try:
                    st_t = _parse_hhmm(str(slot.get("start_time") or ""), "slot.start_time")
                    en_t = _parse_hhmm(str(slot.get("end_time") or ""), "slot.end_time")
                except ValueError:
                    warnings.append(f"Skipped malformed timetable slot {slot.get('course_code', '')!r}.")
                    continue
                if st_t >= en_t:
                    continue
                slot_start = datetime.datetime.combine(cur_date, st_t, tzinfo=tz)
                slot_end = datetime.datetime.combine(cur_date, en_t, tzinfo=tz)
                if not _intervals_overlap(slot_start, slot_end, start_dt, end_dt):
                    continue
                c_start = max(slot_start, start_dt)
                c_end = min(slot_end, end_dt)
                code = str(slot.get("course_code") or "").strip()
                name = str(slot.get("course_name") or code or "Class").strip()
                title = f"{code}: {name}" if code and code not in name else name
                busy.append(
                    ConflictItem(
                        source="timetable",
                        title=title,
                        start_iso=c_start.isoformat(),
                        end_iso=c_end.isoformat(),
                        course_code=code or None,
                        detail=f"{slot.get('session_type', 'class')} {slot.get('room') or ''}".strip(),
                    )
                )
                if slot.get("id") is not None:
                    expanded_tt_keys.add((str(slot["id"]), c_start.isoformat(), c_end.isoformat()))
        cur_date += datetime.timedelta(days=1)

    for ev in context.calendar_events:
        if str(ev.get("status") or "").lower() == "cancelled":
            continue
        if ev.get("transparency") == "transparent" or ev.get("is_busy") is False:
            continue
        span = _parse_event_span(ev, tz, start_dt, end_dt)
        if span is None:
            if ev.get("start") or ev.get("end"):
                warnings.append(f"Ignored calendar event with unparseable span: {ev.get('summary', '(untitled)')}")
            continue
        ev_start, ev_end = span
        slot_key = str(ev.get("aura_slot_key") or "")
        if slot_key and slot_key in active_slot_ids and (slot_key, ev_start.isoformat(), ev_end.isoformat()) in expanded_tt_keys:
            # Already accounted for via AURA timetable expansion.
            continue
        aura_kind = str(ev.get("aura_kind") or "")
        detail = f"Google Calendar event ({aura_kind})" if aura_kind else "Google Calendar event"
        busy.append(
            ConflictItem(
                source="google_calendar",
                title=str(ev.get("summary") or "(Busy event)"),
                start_iso=ev_start.isoformat(),
                end_iso=ev_end.isoformat(),
                calendar_id=ev.get("calendar_id"),
                event_id=ev.get("id"),
                detail=detail,
            )
        )

    if blocked_windows:
        cur_d = start_dt.date()
        end_d = end_dt.date()
        while cur_d <= end_d:
            d_iso = cur_d.isoformat()
            d_abbr = _DOW_TO_ABBR[cur_d.weekday()]
            for blk in blocked_windows:
                if blk.date and blk.date != d_iso:
                    continue
                if blk.day and blk.day != d_abbr:
                    continue
                try:
                    bst = _parse_hhmm(blk.start, "blocked_window.start")
                    ben = _parse_hhmm(blk.end, "blocked_window.end")
                except ValueError:
                    continue
                b_start = max(datetime.datetime.combine(cur_d, bst, tzinfo=tz), start_dt)
                b_end = min(datetime.datetime.combine(cur_d, ben, tzinfo=tz), end_dt)
                if b_start < b_end:
                    busy.append(
                        ConflictItem(
                            source="preference_restriction",
                            title=blk.reason or "Blocked study window",
                            start_iso=b_start.isoformat(),
                            end_iso=b_end.isoformat(),
                            detail="User-configured scheduling restriction",
                        )
                    )
            cur_d += datetime.timedelta(days=1)

    for item in extra_busy or []:
        busy.append(item)

    busy.sort(key=lambda c: (c.start_iso, c.end_iso))
    return busy, warnings


def _buffer_minutes_for(item: ConflictItem, base_buf: int, lec_buf: int, study_buf: int) -> int:
    if item.source == "timetable":
        return lec_buf
    if item.source == "preference_restriction":
        return 0
    if "study_session" in (item.detail or "") or "goal_session" in (item.detail or "") or item.source == "planned_sibling":
        return study_buf
    return base_buf


def detect_conflicts(
    window_start: datetime.datetime,
    window_end: datetime.datetime,
    busy_intervals: list[ConflictItem],
    *,
    tz_name: str = "Asia/Kolkata",
    buffer_minutes: int = 0,
    lecture_buffer_minutes: int = 0,
    min_break_minutes: int = 0,
    ignore_event_id: str | None = None,
) -> list[ConflictItem]:
    """Return every ConflictItem overlapping [window_start - buffer, window_end + buffer)."""
    tz = ZoneInfo(tz_name)
    w_start = window_start.astimezone(tz) if window_start.tzinfo else window_start.replace(tzinfo=tz)
    w_end = window_end.astimezone(tz) if window_end.tzinfo else window_end.replace(tzinfo=tz)
    if w_start >= w_end:
        raise ValueError("window_start must be before window_end.")
    base_buf = max(0, buffer_minutes)
    lec_buf = max(base_buf, max(0, lecture_buffer_minutes))
    study_buf = max(base_buf, max(0, min_break_minutes))

    hits: list[ConflictItem] = []
    for item in busy_intervals:
        if ignore_event_id and item.event_id == ignore_event_id:
            continue
        b_start = _parse_iso_datetime(item.start_iso, tz)
        b_end = _parse_iso_datetime(item.end_iso, tz)
        if b_start is None or b_end is None:
            continue
        buf = datetime.timedelta(minutes=_buffer_minutes_for(item, base_buf, lec_buf, study_buf))
        if _intervals_overlap(w_start - buf, w_end + buf, b_start, b_end):
            hits.append(item)
    return hits


def _score_candidate_detailed(
    cand_start: datetime.datetime,
    cand_end: datetime.datetime,
    *,
    range_start: datetime.datetime,
    preferred_windows: list[tuple[datetime.time, datetime.time]] | None = None,
    preferred_days: list[DayOfWeek] | None = None,
    morning_evening_bias: MorningEveningBias = "balanced",
    preferred_session_minutes: int | None = None,
    busy_parsed: list[tuple[datetime.datetime, datetime.datetime]],
) -> tuple[float, bool, str, dict[str, float], list[str], list[str]]:
    breakdown: dict[str, float] = {"base": 50.0}
    score = 50.0
    reasons: list[str] = ["No timetable or calendar conflicts"]
    matched: list[str] = ["no_conflicts"]
    unmet: list[str] = []

    # Preferred time windows.
    pref_match = False
    windows = preferred_windows or []
    if windows:
        if any(ws <= cand_start.time() and cand_end.time() <= we for ws, we in windows):
            breakdown["preferred_window"] = 40.0
            score += 40.0
            pref_match = True
            reasons.append("matches preferred time window")
            matched.append("preferred_window")
        else:
            breakdown["preferred_window"] = -10.0
            score -= 10.0
            unmet.append("preferred_window")

    # Preferred days of week.
    if preferred_days:
        day_abbr = _DOW_TO_ABBR[cand_start.weekday()]
        if day_abbr in preferred_days:
            breakdown["preferred_day"] = 15.0
            score += 15.0
            reasons.append("matches preferred study day")
            matched.append("preferred_day")
        else:
            breakdown["preferred_day"] = -20.0
            score -= 20.0
            unmet.append("preferred_day")

    # Time-of-day bias.
    tod_delta = 0.0
    if morning_evening_bias == "morning":
        if datetime.time(6, 0) <= cand_start.time() and cand_end.time() <= datetime.time(12, 0):
            tod_delta = 16.0
            reasons.append("matches morning study preference")
            matched.append("morning_preference")
        else:
            tod_delta = -4.0
            unmet.append("morning_preference")
    elif morning_evening_bias == "afternoon":
        if datetime.time(12, 0) <= cand_start.time() and cand_end.time() <= datetime.time(17, 0):
            tod_delta = 16.0
            reasons.append("matches afternoon study preference")
            matched.append("afternoon_preference")
        else:
            tod_delta = -4.0
            unmet.append("afternoon_preference")
    elif morning_evening_bias == "evening":
        if datetime.time(17, 0) <= cand_start.time() and cand_end.time() <= datetime.time(22, 0):
            tod_delta = 16.0
            reasons.append("matches evening study preference")
            matched.append("evening_preference")
        else:
            tod_delta = -4.0
            unmet.append("evening_preference")
    else:
        if datetime.time(9, 0) <= cand_start.time() and cand_end.time() <= datetime.time(21, 0):
            tod_delta = 12.0
            reasons.append("within daytime/evening study hours")
            matched.append("daytime_hours")
        elif cand_start.time() < datetime.time(8, 0) or cand_end.time() > datetime.time(22, 0):
            tod_delta = -8.0
            unmet.append("core_study_hours")
    breakdown["time_of_day_bias"] = tod_delta
    score += tod_delta

    # Mild preference for earlier days in the requested window.
    day_offset = max(0, (cand_start.date() - range_start.date()).days)
    earlier_bonus = max(0.0, 10.0 - day_offset * 1.5)
    breakdown["earlier_day"] = round(earlier_bonus, 2)
    score += earlier_bonus

    # Bonus for breathing room around adjacent events.
    gap_before = gap_after = float(_MAX_USEFUL_GAP_MINUTES)
    for b_start, b_end in busy_parsed:
        if b_end <= cand_start:
            gap_before = min(gap_before, (cand_start - b_end).total_seconds() / 60.0)
        if b_start >= cand_end:
            gap_after = min(gap_after, (b_start - cand_end).total_seconds() / 60.0)
    breathing = min(gap_before, gap_after)
    breath_bonus = min(10.0, breathing / 6.0)
    breakdown["breathing_room"] = round(breath_bonus, 2)
    score += breath_bonus
    if breathing >= 30.0:
        reasons.append("good buffer around adjacent commitments")
        matched.append("adjacent_buffer")

    dur_mins = int((cand_end - cand_start).total_seconds() // 60)
    if preferred_session_minutes is not None and dur_mins == preferred_session_minutes:
        breakdown["session_length_match"] = 5.0
        score += 5.0
        matched.append("preferred_session_length")

    return round(score, 2), pref_match, "; ".join(reasons), breakdown, matched, unmet


def find_free_slots(
    context: ContextBundle,
    request: SlotSearchRequest,
    *,
    extra_busy: list[ConflictItem] | None = None,
    skip_holidays: bool = True,
) -> SlotDiscoveryResult:
    """Deterministically discover and rank available time windows."""
    tz = ZoneInfo(context.timezone)
    eff_request = resolve_slot_search_request(request, context.scheduling_preferences)
    range_start = _parse_iso_datetime(eff_request.range_start_iso, tz)
    range_end = _parse_iso_datetime(eff_request.range_end_iso, tz)
    if range_start is None or range_end is None or range_start >= range_end:
        raise ValueError("SlotSearchRequest requires valid range_start_iso < range_end_iso.")
    if range_end - range_start > datetime.timedelta(days=MAX_SEARCH_DAYS):
        raise ValueError(f"A search can cover at most {MAX_SEARCH_DAYS} days.")
    # model_copy() skips the limits of the model, and the search below never ends without a step.
    if eff_request.step_minutes < 5 or eff_request.duration_minutes < 5:
        raise ValueError("step_minutes and duration_minutes must be at least 5.")

    if eff_request.min_duration_minutes is not None and eff_request.duration_minutes < eff_request.min_duration_minutes:
        raise ValueError("duration_minutes cannot be smaller than min_duration_minutes.")
    if eff_request.max_duration_minutes is not None and eff_request.duration_minutes > eff_request.max_duration_minutes:
        raise ValueError("duration_minutes cannot exceed max_duration_minutes.")

    work_start_t = _parse_hhmm(eff_request.work_start, "work_start")
    work_end_t = _parse_hhmm(eff_request.work_end, "work_end")
    if work_start_t >= work_end_t:
        raise ValueError("work_start must be before work_end.")

    pref_start_t: datetime.time | None = None
    pref_end_t: datetime.time | None = None
    if (eff_request.preferred_window_start is None) != (eff_request.preferred_window_end is None):
        raise ValueError("preferred_window_start and preferred_window_end must be supplied together.")
    if eff_request.preferred_window_start is not None and eff_request.preferred_window_end is not None:
        pref_start_t = _parse_hhmm(eff_request.preferred_window_start, "preferred_window_start")
        pref_end_t = _parse_hhmm(eff_request.preferred_window_end, "preferred_window_end")
        if pref_start_t >= pref_end_t:
            raise ValueError("preferred_window_start must be before preferred_window_end.")

    parsed_pref_windows: list[tuple[datetime.time, datetime.time]] = []
    for win in eff_request.preferred_windows:
        try:
            ws = _parse_hhmm(win.start, "preferred_windows.start")
            we = _parse_hhmm(win.end, "preferred_windows.end")
            if ws < we:
                parsed_pref_windows.append((ws, we))
        except ValueError:
            continue
    if pref_start_t is not None and pref_end_t is not None and (pref_start_t, pref_end_t) not in parsed_pref_windows:
        parsed_pref_windows.append((pref_start_t, pref_end_t))

    warnings = list(context.calendar_warnings)
    if not context.timetable_available:
        warnings.append("Timetable data could not be loaded; availability may be inaccurate.")
    if not context.calendar_complete:
        warnings.append("Google Calendar data is incomplete; conflict detection covers timetable only.")
        if eff_request.require_complete_calendar:
            return SlotDiscoveryResult(
                options=[],
                conflicts_found=[],
                calendar_complete=False,
                warnings=list(dict.fromkeys(warnings)),
                searched_range={"start": range_start.isoformat(), "end": range_end.isoformat()},
            )

    busy, expand_warnings = build_busy_intervals(
        context,
        range_start,
        range_end,
        extra_busy=extra_busy,
        blocked_windows=eff_request.blocked_windows,
    )
    warnings.extend(expand_warnings)

    # Each busy time once, with the pause that it needs on both sides.
    base_buf = max(0, eff_request.buffer_minutes)
    lec_buf = max(base_buf, eff_request.lecture_buffer_minutes)
    study_buf = max(base_buf, eff_request.min_break_minutes)
    busy_parsed: list[tuple[datetime.datetime, datetime.datetime, datetime.timedelta]] = []
    for b in busy:
        bs = _parse_iso_datetime(b.start_iso, tz)
        be = _parse_iso_datetime(b.end_iso, tz)
        if bs is not None and be is not None:
            pause = datetime.timedelta(minutes=_buffer_minutes_for(b, base_buf, lec_buf, study_buf))
            busy_parsed.append((bs, be, pause))
    reach = datetime.timedelta(minutes=max(_MAX_USEFUL_GAP_MINUTES, lec_buf, study_buf))

    existing_load = (
        eff_request.existing_study_load_by_date
        if eff_request.existing_study_load_by_date
        else compute_existing_study_load(context, range_start, range_end)
        if (eff_request.max_daily_study_minutes is not None or eff_request.max_sessions_per_day is not None)
        else {}
    )

    duration_td = datetime.timedelta(minutes=eff_request.duration_minutes)
    step_td = datetime.timedelta(minutes=eff_request.step_minutes)
    holiday_set = set(context.holidays)

    # Widen day bounds if the user explicitly requested a preferred window outside default hours.
    all_pref_starts = [ws for ws, _ in parsed_pref_windows]
    all_pref_ends = [we for _, we in parsed_pref_windows]
    eff_work_start = min([work_start_t, *all_pref_starts]) if all_pref_starts else work_start_t
    eff_work_end = max([work_end_t, *all_pref_ends]) if all_pref_ends else work_end_t

    late_cutoff_t = datetime.time(eff_request.late_night_cutoff_hour, 0)
    explicit_late_override = bool(pref_end_t is not None and pref_end_t > late_cutoff_t)
    pref_session_mins = (
        context.scheduling_preferences.preferred_session_minutes
        if context.scheduling_preferences is not None and not eff_request.ignore_saved_preferences
        else None
    )

    candidates: list[FreeSlotOption] = []
    cur_date = range_start.date()
    last_date = range_end.date()
    while cur_date <= last_date:
        d_iso = cur_date.isoformat()
        if skip_holidays and d_iso in holiday_set:
            cur_date += datetime.timedelta(days=1)
            continue
        if eff_request.avoid_weekends and cur_date.weekday() >= 5:
            cur_date += datetime.timedelta(days=1)
            continue

        day_mins, day_cnt = existing_load.get(d_iso, (0, 0))
        if eff_request.max_daily_study_minutes is not None and (day_mins + eff_request.duration_minutes) > eff_request.max_daily_study_minutes:
            cur_date += datetime.timedelta(days=1)
            continue
        if eff_request.max_sessions_per_day is not None and (day_cnt + 1) > eff_request.max_sessions_per_day:
            cur_date += datetime.timedelta(days=1)
            continue

        day_start = max(range_start, datetime.datetime.combine(cur_date, eff_work_start, tzinfo=tz))
        day_end = min(range_end, datetime.datetime.combine(cur_date, eff_work_end, tzinfo=tz))

        # Only the busy times near this day can matter to its sessions.
        nearby = [b for b in busy_parsed if b[0] < day_end + reach and b[1] > day_start - reach]
        nearby_spans = [(bs, be) for bs, be, _ in nearby]
        cursor = day_start
        while cursor + duration_td <= day_end:
            cand_end = cursor + duration_td
            if eff_request.avoid_late_night and not explicit_late_override:
                if cand_end.date() > cur_date or cand_end.time() > late_cutoff_t:
                    cursor += step_td
                    continue
            if not any(_intervals_overlap(cursor - pause, cand_end + pause, bs, be) for bs, be, pause in nearby):
                score, pref_match, reason, breakdown, matched, unmet = _score_candidate_detailed(
                    cursor,
                    cand_end,
                    range_start=range_start,
                    preferred_windows=parsed_pref_windows,
                    preferred_days=eff_request.preferred_days,
                    morning_evening_bias=eff_request.morning_evening_bias,
                    preferred_session_minutes=pref_session_mins,
                    busy_parsed=nearby_spans,
                )
                if eff_request.lecture_buffer_minutes > 0:
                    matched.append("lecture_buffer")
                if eff_request.min_break_minutes > 0:
                    matched.append("min_break")
                if eff_request.avoid_late_night and not explicit_late_override:
                    matched.append("avoid_late_night")
                if not context.calendar_complete:
                    reason += " (Google Calendar not fully verified)"
                slot_id = f"{d_iso}_{cursor.strftime('%H%M')}_{cand_end.strftime('%H%M')}"
                explanation = ExplanationMetadata(
                    summary=reason,
                    reason_codes=list(dict.fromkeys(matched)),
                    matched_constraints=list(dict.fromkeys(matched)),
                    unmet_constraints=list(dict.fromkeys(unmet)),
                    score_breakdown=breakdown,
                )
                candidates.append(
                    FreeSlotOption(
                        slot_id=slot_id,
                        date=d_iso,
                        start_iso=cursor.isoformat(),
                        end_iso=cand_end.isoformat(),
                        duration_minutes=eff_request.duration_minutes,
                        score=score,
                        reason=reason,
                        preferred_window_match=pref_match,
                        buffer_ok=True,
                        conflicts_checked_complete=context.calendar_complete,
                        explanation=explanation,
                        score_breakdown=breakdown,
                        matched_constraints=list(dict.fromkeys(matched)),
                        unmet_constraints=list(dict.fromkeys(unmet)),
                    )
                )
            cursor += step_td
        cur_date += datetime.timedelta(days=1)

    # Sort deterministically: preferred match, score desc, then chronological start_iso.
    candidates.sort(key=lambda o: (-int(o.preferred_window_match), -o.score, o.start_iso))

    return SlotDiscoveryResult(
        options=candidates[: eff_request.max_options],
        conflicts_found=busy,
        calendar_complete=context.calendar_complete,
        warnings=list(dict.fromkeys(warnings)),
        searched_range={"start": range_start.isoformat(), "end": range_end.isoformat()},
    )


def pick_non_overlapping_slots(
    options: list[FreeSlotOption],
    count: int,
    *,
    tz_name: str = "Asia/Kolkata",
    min_gap_minutes: int = 0,
    spread_across_days: bool = True,
    max_daily_study_minutes: Optional[int] = None,
    max_sessions_per_day: Optional[int] = None,
    existing_study_load_by_date: Optional[dict[str, tuple[int, int]]] = None,
) -> list[FreeSlotOption]:
    """Select up to `count` mutually non-overlapping slots obeying break & daily load caps."""
    if count <= 0 or not options:
        return []
    tz = ZoneInfo(tz_name)
    gap = datetime.timedelta(minutes=max(0, min_gap_minutes))
    chosen: list[FreeSlotOption] = []
    chosen_spans: list[tuple[datetime.datetime, datetime.datetime]] = []
    used_dates: set[str] = set()
    daily_load: dict[str, tuple[int, int]] = dict(existing_study_load_by_date or {})

    def _fits(opt: FreeSlotOption) -> tuple[datetime.datetime, datetime.datetime] | None:
        st = _parse_iso_datetime(opt.start_iso, tz)
        en = _parse_iso_datetime(opt.end_iso, tz)
        if st is None or en is None:
            return None
        cur_mins, cur_cnt = daily_load.get(opt.date, (0, 0))
        if max_daily_study_minutes is not None and (cur_mins + opt.duration_minutes) > max_daily_study_minutes:
            return None
        if max_sessions_per_day is not None and (cur_cnt + 1) > max_sessions_per_day:
            return None
        for cst, cen in chosen_spans:
            if _intervals_overlap(st - gap, en + gap, cst, cen):
                return None
        return st, en

    def _accept(opt: FreeSlotOption, span: tuple[datetime.datetime, datetime.datetime]) -> None:
        chosen.append(opt)
        chosen_spans.append(span)
        cur_mins, cur_cnt = daily_load.get(opt.date, (0, 0))
        daily_load[opt.date] = (cur_mins + opt.duration_minutes, cur_cnt + 1)

    if spread_across_days:
        for opt in options:
            if len(chosen) >= count:
                break
            if opt.date in used_dates:
                continue
            span = _fits(opt)
            if span is not None:
                _accept(opt, span)
                used_dates.add(opt.date)

    for opt in options:
        if len(chosen) >= count:
            break
        if any(c.slot_id == opt.slot_id for c in chosen):
            continue
        span = _fits(opt)
        if span is not None:
            _accept(opt, span)

    chosen.sort(key=lambda o: o.start_iso)
    return chosen
