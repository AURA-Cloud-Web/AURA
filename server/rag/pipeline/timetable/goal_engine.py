"""Deterministic Phase 3 goal lifecycle, progress evaluation, optimization, and adaptive replanning.

Zero LLM calls. All time arithmetic, feasibility checks, workload caps, cooldowns,
and grounded explanations are computed deterministically from verified context and
validated user preferences.
"""

from __future__ import annotations

import datetime
import logging
import uuid
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from . import (
    context_retriever,
    goal_store,
    plan_builder,
    preference_service,
    service,
    slot_engine,
    task_store,
)
from .goal_schemas import (
    MAX_GOAL_DAYS,
    AutomationPolicy,
    CreateGoalRequest,
    ExplanationMetadata,
    GoalProgressSummary,
    GoalRevisionRecord,
    GoalStatus,
    OptimizationFinding,
    OptimizationReport,
    SchedulingGoal,
    SchedulingPreferences,
)
from .goal_store import GoalNotFoundError, GoalStateError
from .planning_schemas import (
    ACTION_TO_TOOL_NAME,
    ActionPlan,
    ActionType,
    ConflictItem,
    ContextBundle,
    PlannedAction,
    PlanStatus,
)
from .preference_service import AutomationPolicyError

logger = logging.getLogger("aura.timetable.goal_engine")

REPLAN_COOLDOWN_MINUTES = 15
MAX_REPLANS_PER_DAY = 4
_DEFAULT_EVAL_INTERVAL_HOURS = 6


class GoalEngineError(Exception):
    pass


class GoalValidationError(GoalEngineError, ValueError):
    pass


class ReplanResult(BaseModel):
    replanned: bool
    status: Literal["replanned", "no_change", "cooldown_blocked", "infeasible"]
    goal: SchedulingGoal
    revision_record: GoalRevisionRecord | None = None
    plan: ActionPlan | None = None
    explanation: ExplanationMetadata
    preserved_event_refs: list[dict[str, Any]] = Field(default_factory=list)
    affected_existing_events: list[dict[str, Any]] = Field(default_factory=list)


def _now_utc(now_ist: datetime.datetime | None = None) -> datetime.datetime:
    if now_ist is None:
        return datetime.datetime.now(datetime.timezone.utc)
    if now_ist.tzinfo is None:
        return now_ist.replace(tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(datetime.timezone.utc)
    return now_ist.astimezone(datetime.timezone.utc)


def _parse_iso(value: Any, tz: ZoneInfo) -> datetime.datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return dt.astimezone(tz) if dt.tzinfo else dt.replace(tzinfo=tz)
    except ValueError:
        return None


def _require_student_identity(identity: Any) -> tuple[str, str]:
    erp_id = str(service.field(identity, "erp_id") or "").strip()
    role = str(service.field(identity, "role") or "").strip()
    if not erp_id:
        raise GoalValidationError("Verified erp_id is required.")
    if role != "student":
        raise GoalValidationError("Only student accounts can create or modify scheduling goals.")
    return erp_id, role


def _goal_window_bounds(
    *,
    start_date: str | None,
    deadline_at: str | None,
    now_local: datetime.datetime,
    tz: ZoneInfo,
) -> tuple[datetime.datetime, datetime.datetime]:
    minute_ceil = ((now_local.minute + 14) // 15) * 15
    start_dt = now_local.replace(second=0, microsecond=0) + datetime.timedelta(
        minutes=minute_ceil - now_local.minute
    )
    if start_date:
        try:
            sd = datetime.date.fromisoformat(start_date)
            start_dt = max(start_dt, datetime.datetime.combine(sd, datetime.time.min, tzinfo=tz))
        except ValueError:
            pass
    if deadline_at:
        dl_dt = _parse_iso(deadline_at, tz)
        if dl_dt is None:
            raise GoalValidationError("Invalid deadline_at timestamp.")
        end_dt = min(dl_dt, now_local + datetime.timedelta(days=MAX_GOAL_DAYS))
    else:
        end_dt = start_dt + datetime.timedelta(days=7)
    return start_dt, end_dt


def _duration_minutes_from_span(start_iso: Any, end_iso: Any, tz: ZoneInfo) -> int:
    st = _parse_iso(start_iso, tz)
    en = _parse_iso(end_iso, tz)
    if st is None or en is None or en <= st:
        return 0
    return int((en - st).total_seconds() // 60)


def validate_and_create_goal(
    identity: Any,
    request: CreateGoalRequest | dict[str, Any],
    *,
    context: ContextBundle | None = None,
    now_ist: datetime.datetime | None = None,
) -> tuple[SchedulingGoal, GoalRevisionRecord, ActionPlan]:
    """Validate goal, retrieve context, generate initial plan, and persist PENDING approval (never writes GCal)."""
    erp_id, _ = _require_student_identity(identity)
    req = request if isinstance(request, CreateGoalRequest) else CreateGoalRequest.model_validate(request)

    policy = preference_service.get_automation_policy(erp_id)
    if int(req.automation_level) == 3 and not policy.advanced_automation_allowed:
        raise AutomationPolicyError(
            "Level 3 advanced automation is disabled unless AURA_ALLOW_ADVANCED_AUTOMATION=true."
        )

    tz = ZoneInfo(context.timezone if context else "Asia/Kolkata")
    now_utc = _now_utc(now_ist)
    now_local = now_utc.astimezone(tz)

    start_dt, end_dt = _goal_window_bounds(
        start_date=req.start_date,
        deadline_at=req.deadline_at,
        now_local=now_local,
        tz=tz,
    )
    if end_dt <= now_local:
        raise GoalValidationError("Goal deadline must be in the future.")
    if start_dt >= end_dt:
        raise GoalValidationError("Goal start time must be strictly before deadline.")
    eff_start = max(start_dt, now_local)
    available_span_minutes = int((end_dt - eff_start).total_seconds() // 60)
    if (context is None or req.target_minutes > available_span_minutes * 2) and req.target_minutes > available_span_minutes:
        raise GoalValidationError(
            f"Target study time ({req.target_minutes} min) exceeds total time available before deadline ({available_span_minutes} min)."
        )

    if context is None:
        context = context_retriever.retrieve_planning_context(
            identity,
            start_dt,
            end_dt,
            include_calendar=True,
            allow_db_errors=True,
        )

    eff_level = (
        0
        if policy.automation_disabled
        else min(int(req.automation_level), int(policy.effective_level))
    )
    sanitized_req = req.model_copy(update={"automation_level": eff_level})
    goal = goal_store.draft_goal(erp_id, sanitized_req)

    # Creation ALWAYS produces a pending-approval plan without executing external writes.
    plan = plan_builder.build_goal_action_plan(
        goal,
        identity,
        context,
        remaining_minutes=goal.target_minutes,
        revision=1,
        range_start=start_dt,
        range_end=end_dt,
        effective_automation_level=eff_level,
        reason_summary=f"Initial schedule plan for goal '{goal.title}'.",
        now_ist=now_local,
        force_confirmation=True,
    )
    # Stored only now, so a goal that cannot be planned never reaches the monitor.
    goal = goal_store.create_goal(erp_id, sanitized_req, goal_id=goal.goal_id)

    scheduled_mins = sum(
        _duration_minutes_from_span(a.input_params.get("start_iso"), a.input_params.get("end_iso"), tz)
        for a in plan.planned_actions
        if a.action_type == ActionType.CREATE_CALENDAR_EVENT
    )

    task_id_to_link: str | None = None
    if plan.planned_actions and plan.status == PlanStatus.WAITING_FOR_CONFIRMATION:
        created_task = task_store.create_task(plan)
        task_id_to_link = created_task.task_id

    feasible = plan.status == PlanStatus.WAITING_FOR_CONFIRMATION
    expl_dict = (
        plan.explanation.model_dump()
        if plan.explanation is not None
        else {"summary": plan.objective, "reason_codes": []}
    )
    expl_dict["feasible"] = feasible
    next_eval_iso = (now_utc + datetime.timedelta(hours=_DEFAULT_EVAL_INTERVAL_HOURS)).isoformat()

    goal = goal_store.update_goal(
        goal.goal_id,
        erp_id,
        {
            "active_task_id": task_id_to_link,
            "context_fingerprint": context.context_fingerprint,
            "decision_metadata": expl_dict,
            "last_evaluated_at": now_utc.isoformat(),
            "next_evaluation_at": next_eval_iso,
        },
    )
    if scheduled_mins > 0:
        goal = goal_store.update_goal_progress(
            goal.goal_id,
            erp_id,
            scheduled_minutes=scheduled_mins,
            auto_complete=False,
        )

    rev = goal_store.save_goal_revision(
        goal.goal_id,
        erp_id,
        trigger_type="goal_created",
        status=plan.status.value,
        reason_summary=expl_dict.get("summary"),
        decision_metadata=expl_dict,
        plan_snapshot=plan.to_preview_payload(),
        approval_status="PENDING" if feasible else "NOT_REQUIRED",
        increment_replan_count=False,
    )
    return goal, rev, plan


def _classify_goal_event_refs(
    goal: SchedulingGoal,
    context: ContextBundle,
    now_local: datetime.datetime,
) -> dict[str, Any]:
    """Classify goal.event_refs against live calendar events and timetable conflicts."""
    tz = ZoneInfo(context.timezone)
    range_start = _parse_iso(context.range_start_iso, tz) or now_local
    range_end = _parse_iso(context.range_end_iso, tz) or (now_local + datetime.timedelta(days=14))
    busy, _ = slot_engine.build_busy_intervals(context, range_start, range_end)

    events_by_id = {
        str(ev.get("id")): ev
        for ev in context.calendar_events
        if ev.get("id")
    }

    completed_refs: list[dict[str, Any]] = []
    upcoming_valid_refs: list[dict[str, Any]] = []
    conflicted_refs: list[dict[str, Any]] = []
    missing_refs: list[dict[str, Any]] = []
    completed_minutes = 0
    upcoming_valid_minutes = 0

    for ref in goal.event_refs or []:
        if not isinstance(ref, dict):
            continue
        ev_id = str(ref.get("google_event_id") or "")
        st = _parse_iso(ref.get("start_iso"), tz)
        en = _parse_iso(ref.get("end_iso"), tz)
        mins = int((en - st).total_seconds() // 60) if (st and en and en > st) else 0
        live_ev = events_by_id.get(ev_id) if ev_id else None
        is_cancelled = live_ev is not None and str(live_ev.get("status") or "").lower() == "cancelled"

        # The calendar is usually read from now on, so a finished session is not in it. A session
        # counts as deleted only when the part of the calendar that was read includes its time.
        was_read = st is None or en is None or (en > range_start and st < range_end)
        if is_cancelled or (context.calendar_complete and ev_id and live_ev is None and was_read):
            missing_refs.append({**ref, "reason": "deleted_or_cancelled"})
            continue

        if en is not None and en <= now_local:
            completed_refs.append(ref)
            completed_minutes += mins
            continue

        if st is not None and en is not None and en > st:
            # Check conflicts against timetable + other Google Calendar events, ignoring self.
            conflicts = slot_engine.detect_conflicts(
                st,
                en,
                busy,
                tz_name=context.timezone,
                ignore_event_id=ev_id or None,
            )
            if conflicts:
                conflicted_refs.append({
                    **ref,
                    "conflicts": [c.model_dump() for c in conflicts],
                    "reason": f"overlaps_{conflicts[0].source}",
                })
                continue

        upcoming_valid_refs.append(ref)
        upcoming_valid_minutes += mins

    return {
        "completed_refs": completed_refs,
        "upcoming_valid_refs": upcoming_valid_refs,
        "conflicted_refs": conflicted_refs,
        "missing_refs": missing_refs,
        "completed_minutes": completed_minutes,
        "upcoming_valid_minutes": upcoming_valid_minutes,
    }


def evaluate_goal_progress(
    goal_or_id: SchedulingGoal | str,
    identity: Any,
    *,
    context: ContextBundle | None = None,
    now_ist: datetime.datetime | None = None,
) -> tuple[SchedulingGoal, GoalProgressSummary, dict[str, Any]]:
    """Deterministically evaluate goal progress, event drift, deadline feasibility, and status."""
    erp_id = str(service.field(identity, "erp_id") or "").strip()
    if not erp_id:
        raise GoalValidationError("Verified erp_id is required.")

    goal = (
        goal_store.get_goal(goal_or_id, erp_id)
        if isinstance(goal_or_id, str)
        else goal_store.get_goal(goal_or_id.goal_id, erp_id)
    )
    if goal is None:
        raise GoalNotFoundError("Goal not found for this user.")

    now_utc = _now_utc(now_ist)
    tz = ZoneInfo(context.timezone if context else "Asia/Kolkata")
    now_local = now_utc.astimezone(tz)

    # Check expiry / deadline pass first.
    exp_dt = _parse_iso(goal.expires_at, tz)
    dl_dt = _parse_iso(goal.deadline_at, tz)
    if goal.status in (GoalStatus.ACTIVE, GoalStatus.PAUSED, GoalStatus.BLOCKED) and (
        (exp_dt is not None and exp_dt <= now_local)
        or (dl_dt is not None and dl_dt <= now_local and goal.completed_minutes < goal.target_minutes)
    ):
        # Sessions that ended since the last look may have completed the goal.
        goal = goal_store.credit_finished_sessions(goal.goal_id, erp_id, now=now_utc)
        if goal.status not in (GoalStatus.EXPIRED, GoalStatus.COMPLETED):
            goal = goal_store.transition_goal_status(
                goal.goal_id,
                erp_id,
                GoalStatus.EXPIRED,
                reason="Goal deadline or expiration time passed.",
            )
    if goal.status == GoalStatus.EXPIRED:
        summary = goal.to_progress_summary()
        return goal, summary, {
            "feasible": False,
            "needs_replan": False,
            "missing_events": [],
            "conflicted_events": [],
            "available_free_minutes": 0,
            "explanation": ExplanationMetadata(
                summary=f"Goal '{goal.title}' expired before reaching target duration.",
                reason_codes=["goal_expired"],
                unmet_constraints=["deadline_passed"],
            ).model_dump(),
        }

    if goal.status in (GoalStatus.CANCELLED, GoalStatus.COMPLETED, GoalStatus.EXPIRED, GoalStatus.PAUSED):
        summary = goal.to_progress_summary()
        return goal, summary, {
            "feasible": goal.status == GoalStatus.COMPLETED,
            "needs_replan": False,
            "missing_events": [],
            "conflicted_events": [],
            "available_free_minutes": 0,
            "explanation": ExplanationMetadata(
                summary=f"Goal '{goal.title}' is {goal.status.value}.",
                reason_codes=[f"status_{goal.status.value.lower()}"],
            ).model_dump(),
        }

    eval_end = dl_dt if (dl_dt is not None and dl_dt > now_local) else (now_local + datetime.timedelta(days=7))
    eval_end = min(eval_end, now_local + datetime.timedelta(days=MAX_GOAL_DAYS))
    if context is None:
        context = context_retriever.retrieve_planning_context(
            identity,
            now_local,
            eval_end,
            include_calendar=True,
            allow_db_errors=True,
        )

    classified = _classify_goal_event_refs(goal, context, now_local)
    observed_completed = int(classified["completed_minutes"])
    eff_completed = max(goal.completed_minutes, observed_completed) if goal.event_refs else goal.completed_minutes
    eff_scheduled = int(classified["upcoming_valid_minutes"])

    if eff_completed >= goal.target_minutes and goal.status == GoalStatus.ACTIVE:
        done_expl = ExplanationMetadata(
            summary=f"Goal '{goal.title}' completed ({eff_completed}/{goal.target_minutes} min).",
            reason_codes=["goal_completed"],
            matched_constraints=["target_duration_met"],
        )
        goal = goal_store.update_goal(
            goal.goal_id,
            erp_id,
            {
                "last_evaluated_at": now_utc.isoformat(),
                "decision_metadata": {**done_expl.model_dump(), "feasible": True},
            },
        )
        goal = goal_store.update_goal_progress(
            goal.goal_id,
            erp_id,
            completed_minutes=eff_completed,
            scheduled_minutes=eff_scheduled,
            auto_complete=True,
        )
        return goal, goal.to_progress_summary(), {
            "feasible": True,
            "needs_replan": False,
            "missing_events": classified["missing_refs"],
            "conflicted_events": classified["conflicted_refs"],
            "available_free_minutes": 0,
            "explanation": done_expl.model_dump(),
        }

    goal = goal_store.update_goal_progress(
        goal.goal_id,
        erp_id,
        completed_minutes=eff_completed,
        scheduled_minutes=eff_scheduled,
        auto_complete=True,
    )

    remaining_to_cover = max(0, goal.target_minutes - eff_completed - eff_scheduled)
    has_drift = bool(classified["missing_refs"] or classified["conflicted_refs"])

    # Compute deterministic remaining free capacity up to eval_end.
    sess_mins = int(
        goal.constraints.get("session_minutes")
        or goal.constraints.get("preferred_session_minutes")
        or (context.scheduling_preferences.preferred_session_minutes if context.scheduling_preferences else 60)
    )
    sess_mins = max(15, min(sess_mins, max(15, remaining_to_cover or sess_mins)))
    search_req = plan_builder._build_slot_search_request(
        context,
        range_start=now_local,
        range_end=eval_end,
        duration_minutes=sess_mins,
        max_options=50,
        extra_overrides=dict(goal.constraints or {}),
    )
    disc = slot_engine.find_free_slots(context, search_req)
    non_overlap = plan_builder._pick_slots_with_prefs(context, search_req, disc.options, 50)
    available_free_minutes = sum(o.duration_minutes for o in non_overlap)

    feasible = remaining_to_cover == 0 or (available_free_minutes >= remaining_to_cover)
    needs_replan = has_drift or (remaining_to_cover > 0 and feasible)

    reason_codes: list[str] = []
    unmet: list[str] = []
    matched: list[str] = []
    if classified["missing_refs"]:
        reason_codes.append("external_event_missing")
        unmet.append("scheduled_session_deleted")
    if classified["conflicted_refs"]:
        reason_codes.append("schedule_conflict_detected")
        unmet.append("schedule_conflict")
    if remaining_to_cover > 0:
        reason_codes.append("insufficient_scheduled_time")
    else:
        matched.append("target_hours_scheduled")

    if not feasible:
        unmet.append("insufficient_free_time")
        summary_msg = (
            f"Goal '{goal.title}' is infeasible before deadline: needs {remaining_to_cover} more min, "
            f"but only {available_free_minutes} min of conflict-free time remains."
        )
        if goal.status == GoalStatus.ACTIVE:
            goal = goal_store.transition_goal_status(
                goal.goal_id,
                erp_id,
                GoalStatus.BLOCKED,
                reason=summary_msg,
            )
    else:
        if goal.status == GoalStatus.BLOCKED:
            goal = goal_store.transition_goal_status(
                goal.goal_id,
                erp_id,
                GoalStatus.ACTIVE,
                reason="Sufficient free capacity is now available.",
            )
        summary_msg = (
            f"Goal '{goal.title}' is on track ({eff_completed} min done, {eff_scheduled} min scheduled)."
            if not needs_replan
            else f"Goal '{goal.title}' needs {remaining_to_cover} additional min scheduled ({available_free_minutes} min available)."
        )

    expl = ExplanationMetadata(
        summary=summary_msg,
        reason_codes=reason_codes or ["on_track"],
        matched_constraints=matched,
        unmet_constraints=unmet,
        affected_existing_events=[
            *classified["missing_refs"][:3],
            *classified["conflicted_refs"][:3],
        ],
    )
    next_eval_iso = (now_utc + datetime.timedelta(hours=_DEFAULT_EVAL_INTERVAL_HOURS)).isoformat()
    goal = goal_store.update_goal(
        goal.goal_id,
        erp_id,
        {
            "last_evaluated_at": now_utc.isoformat(),
            "next_evaluation_at": next_eval_iso,
            "decision_metadata": {**expl.model_dump(), "feasible": feasible},
        },
    )
    return goal, goal.to_progress_summary(), {
        "feasible": feasible,
        "needs_replan": needs_replan,
        "missing_events": classified["missing_refs"],
        "conflicted_events": classified["conflicted_refs"],
        "available_free_minutes": available_free_minutes,
        "explanation": expl.model_dump(),
    }


def analyze_schedule_optimization(
    identity: Any,
    *,
    context: ContextBundle | None = None,
    goals: list[SchedulingGoal] | None = None,
    range_days: int = 7,
    now_ist: datetime.datetime | None = None,
    include_calendar: bool = True,
    preferences: SchedulingPreferences | None = None,
    automation_policy: AutomationPolicy | None = None,
    include_calendar_metadata: bool | None = None,
) -> OptimizationReport:
    """Deterministically inspect schedule health and generate grounded optimization findings (Feature C)."""
    erp_id = str(service.field(identity, "erp_id") or "").strip()
    if not erp_id:
        raise GoalValidationError("Verified erp_id is required.")

    now_utc = _now_utc(now_ist)
    tz = ZoneInfo(context.timezone if context else "Asia/Kolkata")
    now_local = now_utc.astimezone(tz)
    range_start = now_local
    range_end = now_local + datetime.timedelta(days=max(1, range_days))

    if context is None:
        meta_flag = include_calendar if include_calendar_metadata is None else include_calendar_metadata
        context = context_retriever.retrieve_planning_context(
            identity,
            range_start,
            range_end,
            include_calendar=include_calendar,
            allow_db_errors=True,
            preloaded_preferences=preferences,
            preloaded_automation_policy=automation_policy,
            preloaded_goals=goals,
            include_calendar_metadata=meta_flag,
            skip_overrides_summary=not include_calendar,
        )

    prefs = preferences or context.scheduling_preferences or preference_service.get_preferences(erp_id)
    active_goals = goals if goals is not None else context.active_goals
    findings: list[OptimizationFinding] = []

    busy, _ = slot_engine.build_busy_intervals(context, range_start, range_end)
    tt_intervals: list[tuple[datetime.datetime, datetime.datetime, ConflictItem]] = []
    for b in busy:
        if b.source == "timetable":
            bs = _parse_iso(b.start_iso, tz)
            be = _parse_iso(b.end_iso, tz)
            if bs and be:
                tt_intervals.append((bs, be, b))

    # Inspect AURA-managed study/goal events for overload, fatigue, preference mismatch, & conflicts.
    study_events: list[tuple[datetime.datetime, datetime.datetime, dict[str, Any]]] = []
    daily_load: dict[str, tuple[int, int]] = {}
    for ev in context.calendar_events:
        if str(ev.get("status") or "").lower() == "cancelled":
            continue
        if not ev.get("aura_managed"):
            continue
        if str(ev.get("aura_kind") or "") not in ("study_session", "goal_session"):
            continue
        st = _parse_iso(ev.get("start"), tz)
        en = _parse_iso(ev.get("end"), tz)
        if st is None or en is None or en <= st:
            continue
        if en <= range_start or st >= range_end:
            continue
        study_events.append((st, en, ev))
        d_iso = st.date().isoformat()
        mins = int((en - st).total_seconds() // 60)
        pm, pc = daily_load.get(d_iso, (0, 0))
        daily_load[d_iso] = (pm + mins, pc + 1)

    study_events.sort(key=lambda t: t[0])

    # 1. Overloaded days
    overloaded_dates = [
        d
        for d, (mins, cnt) in sorted(daily_load.items())
        if mins > prefs.max_daily_study_minutes or cnt > prefs.max_sessions_per_day
    ]
    if overloaded_dates:
        findings.append(
            OptimizationFinding(
                finding_id=f"opt_overload_{uuid.uuid4().hex[:8]}",
                finding_type="overload",
                severity="warning",
                title="Daily study workload limit exceeded",
                description=(
                    f"{len(overloaded_dates)} day(s) exceed your configured limit "
                    f"({prefs.max_daily_study_minutes} min / {prefs.max_sessions_per_day} sessions)."
                ),
                affected_dates=overloaded_dates,
                suggested_action="Spread excess study sessions to lighter days.",
                metrics={
                    "max_daily_study_minutes": prefs.max_daily_study_minutes,
                    "max_sessions_per_day": prefs.max_sessions_per_day,
                    "overloaded_days": {d: daily_load[d] for d in overloaded_dates},
                },
            )
        )

    # 2. Tight lecture buffer / back-to-back study fatigue
    fatigue_dates: set[str] = set()
    conflict_dates: set[str] = set()
    late_dates: set[str] = set()
    pref_mismatch_dates: set[str] = set()
    cutoff_t = datetime.time(prefs.late_night_cutoff_hour, 0)

    for idx, (st, en, ev) in enumerate(study_events):
        d_iso = st.date().isoformat()
        ev_id = str(ev.get("id") or "")
        conflicts = slot_engine.detect_conflicts(st, en, busy, tz_name=context.timezone, ignore_event_id=ev_id or None)
        if conflicts:
            conflict_dates.add(d_iso)

        if prefs.lecture_buffer_minutes > 0:
            buf_td = datetime.timedelta(minutes=prefs.lecture_buffer_minutes)
            for l_st, l_en, _ in tt_intervals:
                if l_st.date() != st.date():
                    continue
                if st < l_en + buf_td and l_st < en + buf_td and not (st < l_en and l_st < en):
                    fatigue_dates.add(d_iso)

        if idx > 0 and prefs.min_break_minutes > 0:
            prev_en = study_events[idx - 1][1]
            if prev_en.date() == st.date():
                gap_mins = (st - prev_en).total_seconds() / 60.0
                if 0 <= gap_mins < prefs.min_break_minutes:
                    fatigue_dates.add(d_iso)

        if prefs.avoid_late_night and (en.date() > st.date() or en.time() > cutoff_t):
            late_dates.add(d_iso)
        elif prefs.preferred_windows:
            in_pref = any(
                slot_engine._parse_hhmm(w.start, "w.start") <= st.time()
                and en.time() <= slot_engine._parse_hhmm(w.end, "w.end")
                for w in prefs.preferred_windows
            )
            if not in_pref:
                pref_mismatch_dates.add(d_iso)

    if conflict_dates:
        findings.append(
            OptimizationFinding(
                finding_id=f"opt_conflict_{uuid.uuid4().hex[:8]}",
                finding_type="conflict",
                severity="critical",
                title="Scheduled study sessions overlap commitments",
                description=f"Detected schedule overlaps on {len(conflict_dates)} day(s).",
                affected_dates=sorted(conflict_dates),
                suggested_action="Replan conflicted sessions into free slots.",
            )
        )

    if fatigue_dates:
        findings.append(
            OptimizationFinding(
                finding_id=f"opt_fatigue_{uuid.uuid4().hex[:8]}",
                finding_type="back_to_back_fatigue",
                severity="warning",
                title="Sessions too close to lectures or consecutive study blocks",
                description=(
                    f"Found sessions violating your lecture buffer ({prefs.lecture_buffer_minutes} min) "
                    f"or minimum break ({prefs.min_break_minutes} min)."
                ),
                affected_dates=sorted(fatigue_dates),
                suggested_action="Shift tight sessions to slots with adequate buffer.",
            )
        )

    if late_dates or pref_mismatch_dates:
        findings.append(
            OptimizationFinding(
                finding_id=f"opt_pref_{uuid.uuid4().hex[:8]}",
                finding_type="preference_mismatch",
                severity="info",
                title="Sessions outside preferred study hours",
                description="Some scheduled sessions fall outside your preferred windows or late-night cutoff.",
                affected_dates=sorted(late_dates | pref_mismatch_dates),
                suggested_action="Move flexible sessions into preferred study hours.",
            )
        )

    # 3. Under-scheduled active goals & unused high-score windows
    for goal in active_goals:
        if goal.status != GoalStatus.ACTIVE:
            continue
        rem_mins = max(0, goal.target_minutes - goal.completed_minutes - goal.scheduled_minutes)
        if rem_mins <= 0:
            continue
        dl_dt = _parse_iso(goal.deadline_at, tz) or range_end
        search_end = min(range_end, dl_dt) if dl_dt > range_start else range_end
        req = plan_builder._build_slot_search_request(
            context,
            range_start=range_start,
            range_end=search_end,
            duration_minutes=min(prefs.preferred_session_minutes, max(15, rem_mins)),
            max_options=5,
            extra_overrides=dict(goal.constraints or {}),
        )
        disc = slot_engine.find_free_slots(context, req)
        hours_short = round(rem_mins / 60.0, 1)
        findings.append(
            OptimizationFinding(
                finding_id=f"opt_goal_{goal.goal_id[:8]}",
                finding_type="deadline_risk",
                severity="critical" if (dl_dt - range_start) <= datetime.timedelta(days=2) else "warning",
                title=f"Goal '{goal.title}' is short by {hours_short}h",
                description=(
                    f"{rem_mins} minute(s) remain unscheduled; found {len(disc.options)} open preferred slot(s) "
                    "before the deadline."
                ),
                affected_dates=sorted({o.date for o in disc.options}),
                goal_id=goal.goal_id,
                suggested_action=(
                    f"Schedule {len(disc.options)} recommended slot(s) for '{goal.title}'."
                    if disc.options
                    else "Extend deadline or adjust constraints to free up time."
                ),
                metrics={
                    "remaining_minutes": rem_mins,
                    "available_slot_count": len(disc.options),
                },
            )
        )

    if any(f.severity == "critical" for f in findings):
        health: Literal["healthy", "attention_needed", "at_risk"] = "at_risk"
    elif findings:
        health = "attention_needed"
    else:
        health = "healthy"

    summary = (
        "Schedule matches your preferences and goal targets with no conflicts."
        if not findings
        else f"Identified {len(findings)} schedule optimization finding(s)."
    )
    return OptimizationReport(
        erp_id=erp_id,
        generated_at=now_utc.isoformat(),
        range_start=range_start.isoformat(),
        range_end=range_end.isoformat(),
        findings=findings,
        summary=summary,
        overall_health=health,
    )


_ORIG_ANALYZE_SCHEDULE_OPTIMIZATION = analyze_schedule_optimization


def replan_goal(
    goal_or_id: SchedulingGoal | str,
    identity: Any,
    *,
    trigger_type: str = "manual_replan",
    context: ContextBundle | None = None,
    now_ist: datetime.datetime | None = None,
    bypass_cooldown: bool = False,
) -> ReplanResult:
    """Perform scoped adaptive replanning for `goal_or_id` while preserving completed work (Feature D)."""
    erp_id, _ = _require_student_identity(identity)
    goal = (
        goal_store.get_goal(goal_or_id, erp_id)
        if isinstance(goal_or_id, str)
        else goal_store.get_goal(goal_or_id.goal_id, erp_id)
    )
    if goal is None:
        raise GoalNotFoundError("Goal not found for this user.")
    if goal.status in (GoalStatus.CANCELLED, GoalStatus.COMPLETED, GoalStatus.EXPIRED):
        raise GoalStateError(f"Cannot replan goal in status {goal.status.value}.")

    now_utc = _now_utc(now_ist)
    tz = ZoneInfo(context.timezone if context else "Asia/Kolkata")
    now_local = now_utc.astimezone(tz)

    if not bypass_cooldown:
        cd_dt = _parse_iso(goal.cooldown_until, datetime.timezone.utc)
        last_rep_dt = _parse_iso(goal.last_replan_at, datetime.timezone.utc)
        cooldown_cutoff = now_utc - datetime.timedelta(minutes=REPLAN_COOLDOWN_MINUTES)
        if (cd_dt is not None and cd_dt > now_utc) or (last_rep_dt is not None and last_rep_dt > cooldown_cutoff):
            expl = ExplanationMetadata(
                summary=f"Replanning skipped due to {REPLAN_COOLDOWN_MINUTES}-minute cooldown.",
                reason_codes=["replan_cooldown_active"],
            )
            return ReplanResult(
                replanned=False,
                status="cooldown_blocked",
                goal=goal,
                explanation=expl,
                preserved_event_refs=list(goal.event_refs),
            )

        revs = goal_store.list_goal_revisions(goal.goal_id, erp_id, limit=30)
        today_utc = now_utc.date()
        replans_today = sum(
            1
            for r in revs
            if r.trigger_type != "goal_created"
            and (_parse_iso(r.created_at, datetime.timezone.utc) or now_utc).date() == today_utc
        )
        if replans_today >= MAX_REPLANS_PER_DAY:
            expl = ExplanationMetadata(
                summary=f"Daily replanning cap ({MAX_REPLANS_PER_DAY}/day) reached.",
                reason_codes=["daily_replan_limit_reached"],
            )
            return ReplanResult(
                replanned=False,
                status="cooldown_blocked",
                goal=goal,
                explanation=expl,
                preserved_event_refs=list(goal.event_refs),
            )

    start_dt, end_dt = _goal_window_bounds(
        start_date=goal.start_date,
        deadline_at=goal.deadline_at,
        now_local=now_local,
        tz=tz,
    )
    if context is None:
        context = context_retriever.retrieve_planning_context(
            identity,
            start_dt,
            end_dt,
            include_calendar=True,
            allow_db_errors=True,
        )

    classified = _classify_goal_event_refs(goal, context, now_local)
    preserved_refs = [*classified["completed_refs"], *classified["upcoming_valid_refs"]]
    affected = [*classified["missing_refs"], *classified["conflicted_refs"]]

    completed_mins = max(goal.completed_minutes, int(classified["completed_minutes"])) if goal.event_refs else goal.completed_minutes
    covered_mins = completed_mins + int(classified["upcoming_valid_minutes"])
    remaining_to_schedule = max(0, goal.target_minutes - covered_mins)

    if not affected and remaining_to_schedule == 0:
        expl = ExplanationMetadata(
            summary=f"Current schedule for '{goal.title}' remains valid and covers target hours.",
            reason_codes=["plan_valid_no_change"],
            matched_constraints=["target_duration_met"],
        )
        return ReplanResult(
            replanned=False,
            status="no_change",
            goal=goal,
            explanation=expl,
            preserved_event_refs=preserved_refs,
        )

    # Cancel/remove ONLY conflicted goal-owned events (never unrelated events).
    cleanup_actions: list[PlannedAction] = []
    next_rev = goal.current_revision + 1
    for idx, cref in enumerate(classified["conflicted_refs"], start=1):
        ev_id = str(cref.get("google_event_id") or "")
        cal_id = str(cref.get("calendar_id") or "primary")
        if not ev_id:
            continue
        summary = str(cref.get("summary") or goal.title)
        cleanup_actions.append(
            PlannedAction(
                action_id=f"replan_del_{idx}_r{next_rev}",
                action_type=ActionType.DELETE_CALENDAR_EVENT,
                tool_name=ACTION_TO_TOOL_NAME[ActionType.DELETE_CALENDAR_EVENT],
                description=f"Remove conflicted goal session '{summary}'",
                input_params={"calendar_id": cal_id, "event_id": ev_id},
                expected_result=f"Conflicted goal event '{summary}' removed",
                preconditions=["google_calendar_write_connected"],
                changes_external_state=True,
                requires_confirmation=int(goal.automation_level) < 2,
                reversible=False,
                verification_method="google_event_absent",
                status=PlanStatus.WAITING_FOR_CONFIRMATION if int(goal.automation_level) < 2 else PlanStatus.READY,
                preview_detail={
                    "operation": "delete",
                    "title": summary,
                    "calendar_id": cal_id,
                    "event_id": ev_id,
                    "conflict_check": "overlap_detected",
                    "reason": "Goal session conflicted with updated calendar/timetable",
                },
            )
        )

    # Treat still-valid upcoming goal events as extra busy so replanned sessions don't overlap them.
    preserved_busy = [
        ConflictItem(
            source="planned_sibling",
            title=str(ref.get("summary") or goal.title),
            start_iso=str(ref["start_iso"]),
            end_iso=str(ref["end_iso"]),
            event_id=ref.get("google_event_id"),
            detail="Preserved goal_session",
        )
        for ref in classified["upcoming_valid_refs"]
        if ref.get("start_iso") and ref.get("end_iso")
    ]

    policy = preference_service.get_automation_policy(erp_id)
    eff_level = (
        0
        if policy.automation_disabled
        else min(int(goal.automation_level), int(policy.effective_level))
    )

    reason_parts: list[str] = []
    if classified["conflicted_refs"]:
        reason_parts.append(f"{len(classified['conflicted_refs'])} session(s) conflicted with updated schedule")
    if classified["missing_refs"]:
        reason_parts.append(f"{len(classified['missing_refs'])} session(s) missing on Google Calendar")
    if not reason_parts:
        reason_parts.append(f"{remaining_to_schedule} minute(s) remaining to schedule")
    reason_summary = f"Replanned '{goal.title}': " + "; ".join(reason_parts) + "."

    new_plan = plan_builder.build_goal_action_plan(
        goal,
        identity,
        context,
        remaining_minutes=remaining_to_schedule,
        revision=next_rev,
        range_start=start_dt,
        range_end=end_dt,
        extra_actions=cleanup_actions,
        extra_busy=preserved_busy,
        effective_automation_level=eff_level,
        reason_summary=reason_summary,
        affected_existing_events=affected,
        now_ist=now_local,
    )

    if new_plan.status in (PlanStatus.WAITING_FOR_CLARIFICATION, PlanStatus.FAILED):
        expl = new_plan.explanation or ExplanationMetadata(
            summary=f"Goal '{goal.title}' could not be replanned within remaining free time.",
            reason_codes=["replan_infeasible"],
            unmet_constraints=["insufficient_free_time"],
            affected_existing_events=affected,
        )
        rev_rec = goal_store.save_goal_revision(
            goal.goal_id,
            erp_id,
            trigger_type=trigger_type,
            status="INFEASIBLE",
            reason_summary=expl.summary,
            decision_metadata=expl.model_dump(),
            plan_snapshot=new_plan.to_preview_payload(),
            approval_status="NOT_REQUIRED",
            increment_replan_count=True,
        )
        if goal.status == GoalStatus.ACTIVE:
            goal = goal_store.transition_goal_status(goal.goal_id, erp_id, GoalStatus.BLOCKED, reason=expl.summary)
        goal = goal_store.update_goal(
            goal.goal_id,
            erp_id,
            {
                "event_refs": preserved_refs,
                "cooldown_until": (now_utc + datetime.timedelta(minutes=REPLAN_COOLDOWN_MINUTES)).isoformat(),
                "context_fingerprint": context.context_fingerprint,
            },
        )
        return ReplanResult(
            replanned=False,
            status="infeasible",
            goal=goal,
            revision_record=rev_rec,
            plan=new_plan,
            explanation=expl,
            preserved_event_refs=preserved_refs,
            affected_existing_events=affected,
        )

    created_task = task_store.create_task(new_plan)
    expl = new_plan.explanation or ExplanationMetadata(
        summary=reason_summary,
        reason_codes=["adaptive_replan"],
        affected_existing_events=affected,
    )
    approval_status: Literal["NOT_REQUIRED", "PENDING"] = (
        "PENDING" if new_plan.confirmation_required else "NOT_REQUIRED"
    )
    rev_rec = goal_store.save_goal_revision(
        goal.goal_id,
        erp_id,
        trigger_type=trigger_type,
        status=new_plan.status.value,
        reason_summary=expl.summary,
        decision_metadata=expl.model_dump(),
        plan_snapshot=new_plan.to_preview_payload(),
        approval_status=approval_status,
        increment_replan_count=True,
    )
    if goal.status == GoalStatus.BLOCKED:
        goal = goal_store.transition_goal_status(
            goal.goal_id,
            erp_id,
            GoalStatus.ACTIVE,
            reason="Valid replan generated.",
        )
    goal = goal_store.update_goal(
        goal.goal_id,
        erp_id,
        {
            "active_task_id": created_task.task_id,
            "event_refs": preserved_refs,
            "context_fingerprint": context.context_fingerprint,
            "cooldown_until": (now_utc + datetime.timedelta(minutes=REPLAN_COOLDOWN_MINUTES)).isoformat(),
            "last_evaluated_at": now_utc.isoformat(),
        },
    )
    return ReplanResult(
        replanned=True,
        status="replanned",
        goal=goal,
        revision_record=rev_rec,
        plan=new_plan,
        explanation=expl,
        preserved_event_refs=preserved_refs,
        affected_existing_events=affected,
    )
