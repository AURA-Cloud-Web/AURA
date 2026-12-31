"""Deterministic availability resolution & multi-user scheduling optimizer (Features B, C, D, J).

Zero LLM calls. Privacy & reliability invariants:
  - External Google Calendar busy spans come strictly from `reader.list_free_busy_normalized`,
    which returns opaque UTC intervals (`busy`/`tentative`) with ZERO event titles,
    descriptions, locations, or IDs.
  - Cross-user `ParticipantAvailability` and `GroupSlotCandidate` NEVER expose private event
    titles, course names, or rooms for other users.
  - Missing/unlinked Google Calendar access NEVER returns `completeness="complete"`;
    limitations are surfaced explicitly.
  - Missing faculty office hours NEVER fabricate guaranteed availability; when fallback
    working-hours slots are shown, they carry explicit limitation metadata (`office_hours_aligned=False`).
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..google_calendar import reader
from . import academic_calendar, booking_store, context_retriever, directory_service, service
from .booking_schemas import (
    BookingPolicy,
    DirectoryParticipant,
    FacultyAvailabilityRule,
    GroupSlotCandidate,
    OpaqueBusySpan,
    ParticipantAvailability,
)
from .goal_schemas import DayOfWeek, SchedulingPreferences

logger = logging.getLogger("aura.timetable.availability")

_DOW_TO_ABBR: tuple[DayOfWeek, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_DEFAULT_TZ = "Asia/Kolkata"


def _now_utc(now: Optional[datetime.datetime] = None) -> datetime.datetime:
    if now is None:
        return datetime.datetime.now(datetime.timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=ZoneInfo(_DEFAULT_TZ)).astimezone(datetime.timezone.utc)
    return now.astimezone(datetime.timezone.utc)


def _parse_iso_utc(raw: str, fallback_tz: str = _DEFAULT_TZ) -> Optional[datetime.datetime]:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    try:
        if len(cleaned) == 10 and cleaned[4] == "-" and cleaned[7] == "-":
            d = datetime.date.fromisoformat(cleaned)
            return datetime.datetime.combine(d, datetime.time.min, tzinfo=ZoneInfo(fallback_tz)).astimezone(
                datetime.timezone.utc
            )
        dt = datetime.datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo(fallback_tz))
        return dt.astimezone(datetime.timezone.utc)
    except (ValueError, OverflowError):
        return None


def _parse_hhmm(val: str) -> datetime.time:
    hh, mm = (int(x) for x in val.strip().split(":")[:2])
    return datetime.time(hh, mm)


def _overlaps(
    a_start: datetime.datetime,
    a_end: datetime.datetime,
    b_start: datetime.datetime,
    b_end: datetime.datetime,
) -> bool:
    return a_start < b_end and b_start < a_end


def _merge_spans(
    spans: list[tuple[datetime.datetime, datetime.datetime, str]],
) -> list[tuple[datetime.datetime, datetime.datetime, str]]:
    """Merge overlapping spans (busy takes precedence over tentative)."""
    if not spans:
        return []
    ordered = sorted(spans, key=lambda x: (x[0], x[1], 0 if x[2] == "busy" else 1))
    merged: list[tuple[datetime.datetime, datetime.datetime, str]] = [ordered[0]]
    for s, e, st in ordered[1:]:
        ls, le, lst = merged[-1]
        if s <= le:
            merged[-1] = (ls, max(le, e), "busy" if ("busy" in (lst, st)) else "tentative")
        else:
            merged.append((s, e, st))
    return merged


def _expand_weekly_timetable_spans(
    slots: list[dict[str, Any]],
    start_utc: datetime.datetime,
    end_utc: datetime.datetime,
    tz_name: str,
    holidays: set[str],
    erp_id: str,
) -> list[OpaqueBusySpan]:
    """Expand weekly recurring timetable slots into opaque UTC busy intervals, on the days classes run."""
    tz = ZoneInfo(tz_name)
    start_local = start_utc.astimezone(tz)
    end_local = end_utc.astimezone(tz)
    cur_date = start_local.date()
    end_date = end_local.date()

    out: list[OpaqueBusySpan] = []
    while cur_date <= end_date:
        if cur_date.isoformat() not in holidays:
            dow = academic_calendar.class_weekday(cur_date, erp_id)
            for slot in slots:
                if slot.get("day_of_week") != dow:
                    continue
                st_raw = str(slot.get("start_time") or "").strip()
                en_raw = str(slot.get("end_time") or "").strip()
                if not st_raw or not en_raw:
                    continue
                try:
                    s_local = datetime.datetime.combine(cur_date, _parse_hhmm(st_raw), tzinfo=tz)
                    e_local = datetime.datetime.combine(cur_date, _parse_hhmm(en_raw), tzinfo=tz)
                except ValueError:
                    continue
                if e_local <= s_local:
                    continue
                s_utc = max(s_local.astimezone(datetime.timezone.utc), start_utc)
                e_utc = min(e_local.astimezone(datetime.timezone.utc), end_utc)
                if s_utc < e_utc:
                    out.append(
                        OpaqueBusySpan(
                            start_utc=s_utc.isoformat(),
                            end_utc=e_utc.isoformat(),
                            availability_state="busy",
                        )
                    )
        cur_date += datetime.timedelta(days=1)
    return out


def _rule_applies_on_date(rule: FacultyAvailabilityRule, target_date: datetime.date) -> bool:
    if not rule.is_active:
        return False
    d_iso = target_date.isoformat()
    if rule.effective_from and d_iso < rule.effective_from:
        return False
    if rule.effective_until and d_iso > rule.effective_until:
        return False
    if rule.rule_kind == "recurring_office_hours":
        return rule.day_of_week == target_date.weekday()
    if rule.rule_kind == "one_time_available":
        return rule.specific_date == d_iso
    if rule.rule_kind == "unavailable_block":
        if rule.specific_date:
            return rule.specific_date == d_iso
        if rule.day_of_week is not None:
            return rule.day_of_week == target_date.weekday()
    return False


def _expand_faculty_rule_windows(
    rules: list[FacultyAvailabilityRule],
    start_utc: datetime.datetime,
    end_utc: datetime.datetime,
    holidays: set[str],
) -> tuple[list[dict[str, Any]], list[OpaqueBusySpan]]:
    """Expand faculty rules into (allowed_open_windows, blocked_unavailable_spans)."""
    open_windows: list[dict[str, Any]] = []
    blocked_spans: list[OpaqueBusySpan] = []

    if not rules:
        return open_windows, blocked_spans

    # Determine union date span across rule timezones.
    base_start = start_utc.astimezone(ZoneInfo(_DEFAULT_TZ)).date() - datetime.timedelta(days=1)
    base_end = end_utc.astimezone(ZoneInfo(_DEFAULT_TZ)).date() + datetime.timedelta(days=1)

    cur_date = base_start
    while cur_date <= base_end:
        d_iso = cur_date.isoformat()
        if d_iso not in holidays:
            for rule in rules:
                if not _rule_applies_on_date(rule, cur_date):
                    continue
                tz = ZoneInfo(rule.timezone)
                s_local = datetime.datetime.combine(cur_date, _parse_hhmm(rule.start_time), tzinfo=tz)
                e_local = datetime.datetime.combine(cur_date, _parse_hhmm(rule.end_time), tzinfo=tz)
                if e_local <= s_local:
                    continue
                s_utc = max(s_local.astimezone(datetime.timezone.utc), start_utc)
                e_utc = min(e_local.astimezone(datetime.timezone.utc), end_utc)
                if s_utc >= e_utc:
                    continue
                if rule.rule_kind in ("recurring_office_hours", "one_time_available"):
                    open_windows.append({
                        "rule_id": rule.rule_id,
                        "start_utc": s_utc.isoformat(),
                        "end_utc": e_utc.isoformat(),
                        "location": rule.location,
                        "meeting_mode": rule.meeting_mode,
                        "slot_duration_minutes": rule.slot_duration_minutes,
                        "min_notice_minutes": rule.min_notice_minutes,
                        "max_horizon_days": rule.max_horizon_days,
                        "buffer_minutes": rule.buffer_minutes,
                        "auto_confirm_office_hours": rule.auto_confirm_office_hours,
                    })
                elif rule.rule_kind == "unavailable_block":
                    blocked_spans.append(
                        OpaqueBusySpan(
                            start_utc=s_utc.isoformat(),
                            end_utc=e_utc.isoformat(),
                            availability_state="busy",
                        )
                    )
        cur_date += datetime.timedelta(days=1)

    return open_windows, blocked_spans


def get_participant_availability(
    participant: DirectoryParticipant | dict[str, Any],
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    *,
    include_google_calendar: bool = True,
    holidays: Optional[list[str]] = None,
    exclude_booking_id: Optional[str] = None,
    preloaded_student_timetable: Optional[dict[str, Any]] = None,
) -> ParticipantAvailability:
    """Gather opaque, privacy-stripped availability for one student or faculty participant."""
    part = (
        participant
        if isinstance(participant, DirectoryParticipant)
        else DirectoryParticipant.model_validate(participant)
    )
    start_utc = _now_utc(start_dt)
    end_utc = _now_utc(end_dt)
    if start_utc >= end_utc:
        raise ValueError("start_dt must be strictly before end_dt.")
    if end_utc - start_utc > datetime.timedelta(days=31):
        raise ValueError("Availability searches cover at most 31 days.")

    holiday_set = set(holidays if holidays is not None else context_retriever.parse_academic_holidays())
    tz_name = _DEFAULT_TZ
    warnings: list[str] = []
    busy_spans: list[OpaqueBusySpan] = []

    # 1. Google Calendar free/busy (strictly opaque).
    cal_status = "skipped"
    completeness = "calendar_unlinked"
    if include_google_calendar:
        fb = reader.list_free_busy_normalized(part.erp_id, start_utc, end_utc)
        cal_status = str(fb.get("status") or "fetch_failed")
        completeness = str(fb.get("completeness") or "unavailable")
        for w in fb.get("warnings") or []:
            if w and w not in warnings:
                warnings.append(str(w))
        for item in fb.get("busy") or []:
            s_u = _parse_iso_utc(str(item.get("start") or ""), tz_name)
            e_u = _parse_iso_utc(str(item.get("end") or ""), tz_name)
            if s_u and e_u and s_u < e_u:
                s_clamped = max(s_u, start_utc)
                e_clamped = min(e_u, end_utc)
                if s_clamped < e_clamped:
                    st = "tentative" if item.get("availability_state") == "tentative" else "busy"
                    busy_spans.append(
                        OpaqueBusySpan(
                            start_utc=s_clamped.isoformat(),
                            end_utc=e_clamped.isoformat(),
                            availability_state=st,
                        )
                    )
    else:
        completeness = "calendar_unlinked"
        warnings.append("Google Calendar availability check was skipped.")

    # 2. Timetable classes (stripped of course codes/rooms).
    tt_available = True
    tt_slots: list[dict[str, Any]] = []
    try:
        if part.role == "faculty":
            init = part.faculty_initials
            if not init:
                init = service._resolve_faculty_initials(
                    {"erp_id": part.erp_id, "role": "faculty", "email": part.email}
                )
            if init:
                tt_slots = service.get_faculty_rows(init)
                tt_slots = [service._row_to_slot(r) for r in tt_slots]
            else:
                tt_available = False
        elif part.role == "student":
            eff = (
                preloaded_student_timetable
                if preloaded_student_timetable is not None
                else service.get_effective_timetable(
                    {"erp_id": part.erp_id, "role": "student", "email": part.email, "dept": part.department}
                )
            )
            tt_slots = list(eff.get("timetable") or [])
            tt_available = not bool(eff.get("needs_configuration"))
    except service.TimetableError:
        tt_available = False
        warnings.append(f"Academic timetable unavailable for {part.display_name}.")
    except Exception:
        tt_available = False

    if tt_slots:
        busy_spans.extend(
            _expand_weekly_timetable_spans(tt_slots, start_utc, end_utc, tz_name, holiday_set, part.erp_id)
        )

    # 3. Existing active AURA bookings (opaque UTC spans).
    active_map = booking_store.list_active_bookings_for_participants(
        [part.erp_id],
        start_utc.isoformat(),
        end_utc.isoformat(),
        exclude_booking_id=exclude_booking_id,
    )
    for bspan in active_map.get(part.erp_id, []):
        busy_spans.append(
            OpaqueBusySpan(
                start_utc=bspan["start_utc"],
                end_utc=bspan["end_utc"],
                availability_state=bspan["availability_state"],  # type: ignore[arg-type]
            )
        )

    # 4. Faculty explicit rules (office hours + unavailable blocks).
    allowed_windows: list[dict[str, Any]] = []
    office_hours_configured = False
    if part.role == "faculty":
        rules = booking_store.list_faculty_rules(part.erp_id, active_only=True)
        office_hours_configured = any(
            r.rule_kind in ("recurring_office_hours", "one_time_available") for r in rules
        )
        allowed_windows, blocked_spans = _expand_faculty_rule_windows(rules, start_utc, end_utc, holiday_set)
        busy_spans.extend(blocked_spans)

    return ParticipantAvailability(
        erp_id=part.erp_id,
        role=part.role,
        timezone=tz_name,
        calendar_source_status=cal_status,
        completeness=completeness,  # type: ignore[arg-type]
        timetable_available=tt_available,
        office_hours_configured=office_hours_configured,
        busy_spans=busy_spans,
        allowed_windows=allowed_windows,
        warnings=list(dict.fromkeys(warnings)),
    )


def _apply_buffer_to_spans(
    spans: list[OpaqueBusySpan],
    buffer_minutes: int,
) -> list[tuple[datetime.datetime, datetime.datetime, str]]:
    buf = datetime.timedelta(minutes=max(0, buffer_minutes))
    raw: list[tuple[datetime.datetime, datetime.datetime, str]] = []
    for sp in spans:
        s = _parse_iso_utc(sp.start_utc)
        e = _parse_iso_utc(sp.end_utc)
        if s and e and s < e:
            raw.append((s - buf, e + buf, sp.availability_state))
    return _merge_spans(raw)


def _window_state_for_participant(
    avail: ParticipantAvailability,
    merged_busy: list[tuple[datetime.datetime, datetime.datetime, str]],
    cand_start: datetime.datetime,
    cand_end: datetime.datetime,
    policy: BookingPolicy,
) -> tuple[str, bool]:
    """Return (state: free|busy|tentative|unknown, office_hours_aligned)."""
    for bs, be, bstate in merged_busy:
        if _overlaps(cand_start, cand_end, bs, be):
            return ("tentative" if bstate == "tentative" else "busy"), False

    office_aligned = False
    if avail.role == "faculty" and avail.office_hours_configured:
        for win in avail.allowed_windows:
            ws = _parse_iso_utc(str(win["start_utc"]))
            we = _parse_iso_utc(str(win["end_utc"]))
            if ws and we and ws <= cand_start and cand_end <= we:
                office_aligned = True
                break
        if not office_aligned:
            return "busy", False

    if avail.completeness in ("calendar_unlinked", "unavailable"):
        return "unknown", office_aligned
    return "free", office_aligned


def _within_working_hours(
    cand_start_utc: datetime.datetime,
    cand_end_utc: datetime.datetime,
    tz_name: str,
    policy: BookingPolicy,
) -> bool:
    tz = ZoneInfo(tz_name)
    s_loc = cand_start_utc.astimezone(tz)
    e_loc = cand_end_utc.astimezone(tz)
    if s_loc.date() != e_loc.date():
        return False
    if _DOW_TO_ABBR[s_loc.weekday()] not in policy.working_days:
        return False
    w_start = datetime.datetime.combine(s_loc.date(), _parse_hhmm(policy.work_start_hhmm), tzinfo=tz)
    w_end = datetime.datetime.combine(s_loc.date(), _parse_hhmm(policy.work_end_hhmm), tzinfo=tz)
    return w_start <= s_loc and e_loc <= w_end


def _min_gap_minutes(
    cand_start: datetime.datetime,
    cand_end: datetime.datetime,
    busy_lists: list[list[tuple[datetime.datetime, datetime.datetime, str]]],
) -> float:
    best_gap = 180.0
    for spans in busy_lists:
        for bs, be, _ in spans:
            if be <= cand_start:
                gap = (cand_start - be).total_seconds() / 60.0
                if gap < best_gap:
                    best_gap = gap
            elif cand_end <= bs:
                gap = (bs - cand_end).total_seconds() / 60.0
                if gap < best_gap:
                    best_gap = gap
    return max(0.0, best_gap)


def score_group_candidate(
    *,
    cand_start_utc: datetime.datetime,
    cand_end_utc: datetime.datetime,
    participant_states: dict[str, str],
    required_erp_ids: set[str],
    optional_erp_ids: set[str],
    office_hours_aligned: bool,
    working_hours_aligned: bool,
    min_breathing_minutes: float,
    organizer_preferences: Optional[SchedulingPreferences] = None,
    local_tz: str = _DEFAULT_TZ,
) -> tuple[float, list[str], str]:
    """Deterministic multi-user candidate scorer (identical inputs always produce identical score)."""
    score = 0.0
    reasons: list[str] = []

    req_states = [participant_states.get(pid, "unknown") for pid in required_erp_ids]
    opt_states = [participant_states.get(pid, "unknown") for pid in optional_erp_ids]

    req_free_or_unknown = sum(1 for s in req_states if s in ("free", "unknown"))
    req_verified_free = sum(1 for s in req_states if s == "free")
    all_req_ok = len(req_states) > 0 and req_free_or_unknown == len(req_states)
    all_req_verified_free = len(req_states) > 0 and req_verified_free == len(req_states)

    if all_req_ok:
        score += 50.0
        reasons.append("all_required_available")
    if all_req_verified_free:
        score += 6.0
        reasons.append("all_calendars_verified")

    if opt_states:
        opt_avail = sum(1 for s in opt_states if s in ("free", "unknown"))
        frac = opt_avail / len(opt_states)
        score += round(20.0 * frac, 2)
        if opt_avail == len(opt_states):
            reasons.append("all_optional_available")
        elif opt_avail > 0:
            reasons.append(f"optional_{opt_avail}_of_{len(opt_states)}_available")

    if office_hours_aligned:
        score += 12.0
        reasons.append("office_hours_aligned")
    if working_hours_aligned:
        score += 10.0
        reasons.append("working_hours_aligned")

    # Timetable/meeting breathing room (up to +8 pts for >= 60 min buffer).
    breathing_pts = round(min(8.0, (min_breathing_minutes / 60.0) * 8.0), 2)
    score += breathing_pts
    if min_breathing_minutes >= 30.0:
        reasons.append("low_schedule_disruption")

    if organizer_preferences is not None:
        loc_start = cand_start_utc.astimezone(ZoneInfo(local_tz))
        hr = loc_start.hour
        bias = organizer_preferences.morning_evening_bias
        if (bias == "morning" and 8 <= hr < 12) or (bias == "afternoon" and 12 <= hr < 17) or (
            bias == "evening" and 17 <= hr < 21
        ):
            score += 5.0
            reasons.append(f"matches_{bias}_preference")

    summary_parts = [
        f"{req_free_or_unknown}/{len(req_states)} required available" if req_states else "available"
    ]
    if opt_states:
        opt_avail = sum(1 for s in opt_states if s in ("free", "unknown"))
        summary_parts.append(f"{opt_avail}/{len(opt_states)} optional available")
    if office_hours_aligned:
        summary_parts.append("within published office hours")
    elif working_hours_aligned:
        summary_parts.append("within university working hours")
    if min_breathing_minutes >= 30.0:
        summary_parts.append("minimal disruption to classes and meetings")

    return round(score, 2), reasons, "; ".join(summary_parts).capitalize()


def find_common_meeting_slots(
    availabilities: list[ParticipantAvailability],
    *,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    duration_minutes: int,
    required_erp_ids: Optional[list[str]] = None,
    optional_erp_ids: Optional[list[str]] = None,
    policy: Optional[BookingPolicy] = None,
    organizer_preferences: Optional[SchedulingPreferences] = None,
    holidays: Optional[list[str]] = None,
    allow_unknown_calendar: bool = True,
    allow_tentative: bool = False,
    display_names: Optional[dict[str, str]] = None,
    max_candidates: int = 8,
    now: Optional[datetime.datetime] = None,
) -> dict[str, Any]:
    """Deterministically intersect participant availability and rank common candidate slots."""
    if not availabilities:
        raise ValueError("At least one participant availability is required.")

    eff_policy = policy or BookingPolicy()
    if duration_minutes < eff_policy.min_duration_minutes or duration_minutes > eff_policy.max_duration_minutes:
        raise ValueError(
            f"Meeting duration must be between {eff_policy.min_duration_minutes} and "
            f"{eff_policy.max_duration_minutes} minutes."
        )

    now_utc = _now_utc(now)
    start_utc = _now_utc(start_dt)
    end_utc = _now_utc(end_dt)
    if start_utc >= end_utc:
        raise ValueError("start_dt must be strictly before end_dt.")
    if end_utc - start_utc > datetime.timedelta(days=31):
        raise ValueError("Availability searches cover at most 31 days.")

    min_notice_cutoff = now_utc + datetime.timedelta(minutes=eff_policy.min_notice_minutes)
    max_horizon_cutoff = now_utc + datetime.timedelta(days=eff_policy.max_horizon_days)
    holiday_set = set(holidays if holidays is not None else context_retriever.parse_academic_holidays())

    if len(availabilities) > 30:
        raise ValueError("Choose at most 30 participants.")
    all_ids = [a.erp_id for a in availabilities]
    req_set = set(required_erp_ids) if required_erp_ids is not None else set(all_ids)
    opt_set = set(optional_erp_ids or []) - req_set

    # Merge buffered busy intervals per participant (unbuffered for gap calculation).
    buffered_by_pid = {
        a.erp_id: _apply_buffer_to_spans(a.busy_spans, eff_policy.buffer_minutes)
        for a in availabilities
    }
    raw_by_pid = {
        a.erp_id: _apply_buffer_to_spans(a.busy_spans, 0)
        for a in availabilities
    }

    tz_name = eff_policy.timezone or _DEFAULT_TZ
    tz = ZoneInfo(tz_name)
    step = datetime.timedelta(minutes=eff_policy.slot_step_minutes)
    dur = datetime.timedelta(minutes=duration_minutes)

    warnings: list[str] = []
    for a in availabilities:
        if a.completeness in ("calendar_unlinked", "unavailable", "partial"):
            label = (display_names or {}).get(a.erp_id, a.erp_id)
            if a.completeness == "calendar_unlinked":
                warnings.append(
                    f"Google Calendar is not connected for {label}; external calendar conflicts could not be verified."
                )
            else:
                warnings.append(
                    f"Google Calendar availability is {a.completeness} for {label}; external conflicts may be incomplete."
                )

    candidates: list[GroupSlotCandidate] = []
    search_start = max(start_utc, min_notice_cutoff)
    search_end = min(end_utc, max_horizon_cutoff)

    if search_start + dur <= search_end:
        start_loc = search_start.astimezone(tz)
        end_loc = search_end.astimezone(tz)
        cur_date = start_loc.date()
        last_date = end_loc.date()

        while cur_date <= last_date:
            d_iso = cur_date.isoformat()
            if d_iso not in holiday_set and _DOW_TO_ABBR[cur_date.weekday()] in eff_policy.working_days:
                w_start = datetime.datetime.combine(cur_date, _parse_hhmm(eff_policy.work_start_hhmm), tzinfo=tz)
                w_end = datetime.datetime.combine(cur_date, _parse_hhmm(eff_policy.work_end_hhmm), tzinfo=tz)
                cursor_utc = max(w_start.astimezone(datetime.timezone.utc), search_start)
                # Snap cursor up to slot_step_minutes boundary in local time for clean slots.
                cursor_loc = cursor_utc.astimezone(tz)
                rem = cursor_loc.minute % eff_policy.slot_step_minutes
                if rem or cursor_loc.second or cursor_loc.microsecond:
                    delta_mins = eff_policy.slot_step_minutes - rem if rem else 0
                    cursor_loc = cursor_loc.replace(second=0, microsecond=0) + datetime.timedelta(minutes=delta_mins)
                    cursor_utc = cursor_loc.astimezone(datetime.timezone.utc)
                day_limit_utc = min(w_end.astimezone(datetime.timezone.utc), search_end)

                while cursor_utc + dur <= day_limit_utc:
                    cand_start = cursor_utc
                    cand_end = cursor_utc + dur

                    p_states: dict[str, str] = {}
                    office_aligned_all = True
                    any_office_rule = any(a.role == "faculty" and a.office_hours_configured for a in availabilities)
                    valid = True
                    chosen_location: Optional[str] = None
                    chosen_mode: Optional[str] = None

                    for avail in availabilities:
                        state, oh_ok = _window_state_for_participant(
                            avail, buffered_by_pid[avail.erp_id], cand_start, cand_end, eff_policy
                        )
                        p_states[avail.erp_id] = state
                        if avail.role == "faculty" and avail.office_hours_configured:
                            office_aligned_all = office_aligned_all and oh_ok
                            if oh_ok and chosen_location is None:
                                for win in avail.allowed_windows:
                                    ws = _parse_iso_utc(str(win["start_utc"]))
                                    we = _parse_iso_utc(str(win["end_utc"]))
                                    if ws and we and ws <= cand_start and cand_end <= we:
                                        chosen_location = win.get("location")
                                        chosen_mode = win.get("meeting_mode")
                                        break
                        if avail.erp_id in req_set:
                            if state == "busy":
                                valid = False
                                break
                            if state == "tentative" and not allow_tentative:
                                valid = False
                                break
                            if state == "unknown" and not allow_unknown_calendar:
                                valid = False
                                break

                    if valid:
                        working_ok = all(
                            _within_working_hours(cand_start, cand_end, a.timezone, eff_policy)
                            for a in availabilities
                        )
                        if not working_ok:
                            valid = False

                    if valid:
                        oh_flag = any_office_rule and office_aligned_all
                        breathing = _min_gap_minutes(
                            cand_start, cand_end, [raw_by_pid[a.erp_id] for a in availabilities]
                        )
                        sc, reason_codes, explanation = score_group_candidate(
                            cand_start_utc=cand_start,
                            cand_end_utc=cand_end,
                            participant_states=p_states,
                            required_erp_ids=req_set,
                            optional_erp_ids=opt_set,
                            office_hours_aligned=oh_flag,
                            working_hours_aligned=working_ok,
                            min_breathing_minutes=breathing,
                            organizer_preferences=organizer_preferences,
                            local_tz=tz_name,
                        )
                        req_avail = sum(
                            1 for pid in req_set if p_states.get(pid) in ("free", "unknown")
                        )
                        opt_avail = sum(
                            1 for pid in opt_set if p_states.get(pid) in ("free", "unknown")
                        )
                        unavail = [
                            pid for pid, st in p_states.items() if st in ("busy", "tentative")
                        ]
                        loc_start = cand_start.astimezone(tz)
                        loc_end = cand_end.astimezone(tz)
                        candidates.append(
                            GroupSlotCandidate(
                                slot_index=0,
                                date=loc_start.date().isoformat(),
                                start_iso=loc_start.isoformat(),
                                end_iso=loc_end.isoformat(),
                                start_time=loc_start.strftime("%H:%M"),
                                end_time=loc_end.strftime("%H:%M"),
                                duration_minutes=duration_minutes,
                                timezone=tz_name,
                                score=sc,
                                all_required_available=(req_avail == len(req_set)),
                                available_participant_count=req_avail + opt_avail,
                                total_participant_count=len(req_set) + len(opt_set),
                                available_required_count=req_avail,
                                total_required_count=len(req_set),
                                available_optional_count=opt_avail,
                                total_optional_count=len(opt_set),
                                unavailable_participants=unavail,
                                participant_states=p_states,  # type: ignore[arg-type]
                                office_hours_aligned=oh_flag,
                                working_hours_aligned=working_ok,
                                reason_codes=reason_codes,
                                explanation=explanation,
                                location=chosen_location,
                                meeting_mode=chosen_mode,
                            )
                        )
                    cursor_utc += step
            cur_date += datetime.timedelta(days=1)

    # Sort deterministically: highest score first, then earliest start_iso.
    candidates.sort(key=lambda c: (-c.score, c.start_iso))

    # Deduplicate overlapping top slots slightly only if > max_candidates? Wait:
    # Keep distinct start times up to max_candidates, assigning sequential slot_index.
    selected: list[GroupSlotCandidate] = []
    for idx, cand in enumerate(candidates[: max(1, min(max_candidates, 25))]):
        selected.append(cand.model_copy(update={"slot_index": idx}))

    # Compute honest aggregate completeness across all participants rather than defaulting to "complete".
    comp_states = {str(a.completeness or "unavailable") for a in availabilities}
    if comp_states == {"complete"}:
        agg_completeness = "complete"
    elif comp_states == {"calendar_unlinked"}:
        agg_completeness = "calendar_unlinked"
    elif comp_states <= {"unavailable"}:
        agg_completeness = "unavailable"
    else:
        agg_completeness = "partial"

    return {
        "candidates": selected,
        "warnings": list(dict.fromkeys(warnings)),
        "completeness": agg_completeness,
        "total_candidates_evaluated": len(candidates),
        "policy": eff_policy.model_dump(mode="json"),
    }


def compute_multi_user_context_fingerprint(
    availabilities: list[ParticipantAvailability],
    *,
    policy: BookingPolicy,
    duration_minutes: int,
    holidays: list[str],
) -> str:
    """Deterministic SHA-256 fingerprint over opaque multi-participant availability."""
    payload = {
        "duration_minutes": duration_minutes,
        "holidays": sorted(set(holidays)),
        "policy": policy.model_dump(mode="json"),
        "participants": [
            {
                "erp_id": a.erp_id,
                "completeness": a.completeness,
                "office_hours_configured": a.office_hours_configured,
                "busy_spans": [b.model_dump(mode="json") for b in a.busy_spans],
                "allowed_windows": a.allowed_windows,
            }
            for a in sorted(availabilities, key=lambda x: x.erp_id)
        ],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_faculty_availability(
    faculty_query_or_erp_id: str,
    start_date: datetime.date | str,
    end_date: Optional[datetime.date | str] = None,
    *,
    duration_minutes: Optional[int] = None,
    requester_identity: Any = None,
    include_google_calendar: bool = True,
    allow_working_hours_fallback: bool = True,
    now: Optional[datetime.datetime] = None,
) -> dict[str, Any]:
    """Retrieve verified, conflict-aware availability slots for one faculty member."""
    if isinstance(start_date, str):
        start_date = datetime.date.fromisoformat(start_date.strip())
    if isinstance(end_date, str):
        end_date = datetime.date.fromisoformat(end_date.strip())

    eff_end_date = end_date or start_date
    if (eff_end_date - start_date).days >= 31:
        raise ValueError("Availability searches cover at most 31 days.")
    if eff_end_date < start_date:
        raise ValueError("end_date cannot be earlier than start_date.")

    try:
        fac = directory_service.resolve_faculty(
            faculty_query_or_erp_id, requester_identity=requester_identity
        )
        assert isinstance(fac, DirectoryParticipant)
    except directory_service.ParticipantNotFoundError:
        fac = DirectoryParticipant(
            erp_id=str(faculty_query_or_erp_id).strip(),
            role="faculty",
            display_name=str(faculty_query_or_erp_id).strip(),
            department="ICT",
        )

    if requester_identity is not None:
        allowed, reason = directory_service.verify_relationship_or_availability_access(
            requester_identity, fac.erp_id
        )
        if not allowed:
            raise directory_service.DirectoryError(reason, status_code=403)

    policy = booking_store.get_effective_policy(
        faculty_erp_id=fac.erp_id, department=fac.department
    )
    eff_duration = duration_minutes or policy.default_duration_minutes
    if eff_duration < policy.min_duration_minutes or eff_duration > policy.max_duration_minutes:
        raise ValueError(
            f"Duration must be between {policy.min_duration_minutes} and {policy.max_duration_minutes} minutes."
        )

    tz = ZoneInfo(policy.timezone or _DEFAULT_TZ)
    start_dt = datetime.datetime.combine(start_date, datetime.time.min, tzinfo=tz)
    end_dt = datetime.datetime.combine(eff_end_date + datetime.timedelta(days=1), datetime.time.min, tzinfo=tz)
    holidays = context_retriever.parse_academic_holidays()

    avail = get_participant_availability(
        fac,
        start_dt,
        end_dt,
        include_google_calendar=include_google_calendar,
        holidays=holidays,
    )

    warnings = list(avail.warnings)
    limitations: list[str] = []
    if not avail.office_hours_configured:
        limitations.append("no_published_office_hours")
        warnings.append(
            "This faculty member has not configured explicit office hours in AURA."
        )
    if avail.completeness != "complete":
        limitations.append(f"calendar_{avail.completeness}")

    # Do NOT invent availability from an empty/unlinked calendar when office hours are missing.
    if not avail.office_hours_configured and not allow_working_hours_fallback:
        return {
            "faculty_erp_id": fac.erp_id,
            "display_name": fac.display_name,
            "faculty_initials": fac.faculty_initials,
            "department": fac.department,
            "start_date": start_date.isoformat(),
            "end_date": eff_end_date.isoformat(),
            "timezone": policy.timezone,
            "calendar_linked": avail.completeness in ("complete", "partial"),
            "calendar_source_status": avail.calendar_source_status,
            "completeness": avail.completeness,
            "office_hours_configured": False,
            "limitations": limitations,
            "warnings": list(dict.fromkeys(warnings)),
            "available_slots": [],
            "policy": policy.model_dump(mode="json"),
        }

    # If no explicit office hours AND Google Calendar is unlinked/unavailable, refuse to fabricate slots!
    if not avail.office_hours_configured and avail.completeness in ("calendar_unlinked", "unavailable"):
        warnings.append(
            "Cannot assume faculty availability without published office hours or a connected Google Calendar."
        )
        return {
            "faculty_erp_id": fac.erp_id,
            "display_name": fac.display_name,
            "faculty_initials": fac.faculty_initials,
            "department": fac.department,
            "start_date": start_date.isoformat(),
            "end_date": eff_end_date.isoformat(),
            "timezone": policy.timezone,
            "calendar_linked": False,
            "calendar_source_status": avail.calendar_source_status,
            "completeness": avail.completeness,
            "office_hours_configured": False,
            "limitations": limitations,
            "warnings": list(dict.fromkeys(warnings)),
            "available_slots": [],
            "policy": policy.model_dump(mode="json"),
        }

    if not avail.office_hours_configured:
        warnings.append(
            "Showing tentative university working-hour windows avoiding classes and calendar conflicts; faculty confirmation is required."
        )

    # Optionally include requester's own availability if requester_identity is student/faculty
    participants_to_intersect = [avail]
    req_ids = [fac.erp_id]
    if requester_identity is not None and service.field(requester_identity, "erp_id"):
        req_erp = str(service.field(requester_identity, "erp_id"))
        req_role = str(service.field(requester_identity, "role") or "student")
        if req_erp != fac.erp_id and req_role in ("student", "faculty"):
            req_part = DirectoryParticipant(
                erp_id=req_erp,
                role=req_role,  # type: ignore[arg-type]
                display_name=str(service.field(requester_identity, "full_name") or req_erp),
                email=service.field(requester_identity, "email"),
                department=service.field(requester_identity, "dept"),
            )
            req_avail = get_participant_availability(
                req_part,
                start_dt,
                end_dt,
                include_google_calendar=include_google_calendar,
                holidays=holidays,
            )
            participants_to_intersect.append(req_avail)
            req_ids.append(req_erp)

    res = find_common_meeting_slots(
        participants_to_intersect,
        start_dt=start_dt,
        end_dt=end_dt,
        duration_minutes=eff_duration,
        required_erp_ids=req_ids,
        policy=policy,
        holidays=holidays,
        allow_unknown_calendar=True,
        max_candidates=24,
        now=now,
    )
    all_warnings = list(dict.fromkeys([*warnings, *(res.get("warnings") or [])]))
    return {
        "faculty_erp_id": fac.erp_id,
        "display_name": fac.display_name,
        "faculty_initials": fac.faculty_initials,
        "department": fac.department,
        "start_date": start_date.isoformat(),
        "end_date": eff_end_date.isoformat(),
        "timezone": policy.timezone,
        "calendar_linked": avail.completeness in ("complete", "partial"),
        "calendar_source_status": avail.calendar_source_status,
        "completeness": avail.completeness,
        "office_hours_configured": avail.office_hours_configured,
        "limitations": limitations,
        "warnings": all_warnings,
        "available_slots": [c.model_dump(mode="json") for c in res["candidates"]],
        "policy": policy.model_dump(mode="json"),
    }
