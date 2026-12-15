"""Structured planning engine, DAG validator, and follow-up re-planner (Features B, E, F, H)."""

from __future__ import annotations

import datetime
import hashlib
import json
import math
import re
import uuid
from typing import Any, Optional
from zoneinfo import ZoneInfo

from . import service
from .goal_schemas import ExplanationMetadata, SchedulingGoal
from .planning_schemas import (
    ACTION_TO_TOOL_NAME,
    ActionPlan,
    ActionType,
    CalendarIntentType,
    ConflictItem,
    ContextBundle,
    ExtractedIntent,
    FreeSlotOption,
    MUTATING_ACTION_TYPES,
    PlanStatus,
    PlannedAction,
    READ_ONLY_INTENTS,
    SlotSearchRequest,
    TaskRecord,
)
from .slot_engine import (
    build_busy_intervals,
    compute_existing_study_load,
    detect_conflicts,
    find_free_slots,
    pick_non_overlapping_slots,
    resolve_slot_search_request,
)

MAX_PLAN_STEPS = 12
MAX_MUTATION_STEPS = 8


_PHASE4_INTENTS = frozenset({
    CalendarIntentType.BOOK_APPOINTMENT,
    CalendarIntentType.FIND_FACULTY_AVAILABILITY,
    CalendarIntentType.SCHEDULE_GROUP_MEETING,
    CalendarIntentType.FIND_COMMON_SLOTS,
    CalendarIntentType.MANAGE_APPOINTMENT,
    CalendarIntentType.MANAGE_FACULTY_AVAILABILITY,
    CalendarIntentType.LIST_SHARED_EVENTS,
    CalendarIntentType.CREATE_SHARED_EVENT,
})

_PHASE4_FACULTY_ALLOWED_INTENTS = frozenset({
    CalendarIntentType.BOOK_APPOINTMENT,
    CalendarIntentType.FIND_FACULTY_AVAILABILITY,
    CalendarIntentType.SCHEDULE_GROUP_MEETING,
    CalendarIntentType.FIND_COMMON_SLOTS,
    CalendarIntentType.MANAGE_APPOINTMENT,
    CalendarIntentType.MANAGE_FACULTY_AVAILABILITY,
    CalendarIntentType.LIST_SHARED_EVENTS,
    CalendarIntentType.CREATE_SHARED_EVENT,
})


class PlanValidationError(ValueError):
    """Raised when an ActionPlan violates schema, dependency, role, or safety rules."""


def compute_plan_hash(plan: ActionPlan) -> str:
    """Compute canonical SHA-256 hash over immutable plan structure & parameters."""
    canonical: dict[str, Any] = {
        "task_id": plan.task_id,
        "erp_id": plan.erp_id,
        "user_role": plan.user_role,
        "intent": plan.intent.value,
        "revision": plan.revision,
        "actions": [
            {
                "action_id": a.action_id,
                "action_type": a.action_type.value,
                "tool_name": a.tool_name,
                "input_params": a.input_params,
                "dependencies": list(a.dependencies),
                "changes_external_state": a.changes_external_state,
                "requires_confirmation": a.requires_confirmation,
            }
            for a in plan.planned_actions
        ],
    }
    if plan.goal_id is not None:
        canonical["goal_id"] = plan.goal_id
        canonical["goal_revision"] = plan.goal_revision
        canonical["automation_level"] = plan.automation_level
    if plan.booking_draft is not None:
        canonical["booking_draft"] = plan.booking_draft.model_dump(mode="json")
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def topological_order(plan: ActionPlan) -> list[PlannedAction]:
    """Return actions in valid dependency order; raises PlanValidationError on cycles/missing deps."""
    action_map = {a.action_id: a for a in plan.planned_actions}
    if len(action_map) != len(plan.planned_actions):
        raise PlanValidationError("Duplicate action_id detected in plan.")

    in_degree: dict[str, int] = {a.action_id: 0 for a in plan.planned_actions}
    dependents: dict[str, list[str]] = {a.action_id: [] for a in plan.planned_actions}

    for action in plan.planned_actions:
        for dep in action.dependencies:
            if dep == action.action_id:
                raise PlanValidationError(f"Self-dependency detected on action {action.action_id!r}.")
            if dep not in action_map:
                raise PlanValidationError(f"Action {action.action_id!r} depends on unknown action {dep!r}.")
            in_degree[action.action_id] += 1
            dependents[dep].append(action.action_id)

    queue = [a.action_id for a in plan.planned_actions if in_degree[a.action_id] == 0]
    ordered: list[PlannedAction] = []
    while queue:
        aid = queue.pop(0)
        ordered.append(action_map[aid])
        for nxt in dependents[aid]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    if len(ordered) != len(plan.planned_actions):
        raise PlanValidationError("Dependency cycle detected in planned actions.")
    return ordered


def _parse_iso(value: Any, tz: ZoneInfo) -> datetime.datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return dt.astimezone(tz) if dt.tzinfo else dt.replace(tzinfo=tz)
    except ValueError:
        return None


def validate_plan(
    plan: ActionPlan,
    identity: Any,
    context: Optional[ContextBundle] = None,
) -> ActionPlan:
    """Strictly validate an ActionPlan before persistence or execution."""
    verified_erp_id = str(service.field(identity, "erp_id") or "").strip()
    verified_role = str(service.field(identity, "role") or "").strip()
    if not verified_erp_id or plan.erp_id != verified_erp_id:
        raise PlanValidationError("Plan erp_id does not match authenticated user identity.")
    if verified_role not in ("student", "faculty") and not (
        verified_role == "admin" and plan.intent in _PHASE4_INTENTS
    ):
        raise PlanValidationError(f"Role {verified_role!r} is not authorized for calendar planning.")
    if plan.intent == CalendarIntentType.UNSUPPORTED_REQUEST:
        raise PlanValidationError("Unsupported or unsafe calendar request cannot be executed.")

    if verified_role == "faculty" and plan.intent not in _PHASE4_FACULTY_ALLOWED_INTENTS:
        if plan.intent not in READ_ONLY_INTENTS:
            raise PlanValidationError("Faculty accounts are restricted to read-only calendar and schedule intents.")
        if any(a.action_type in MUTATING_ACTION_TYPES or a.changes_external_state for a in plan.planned_actions):
            raise PlanValidationError("Faculty accounts cannot execute mutating calendar or timetable actions.")

    if len(plan.planned_actions) > MAX_PLAN_STEPS:
        raise PlanValidationError(f"Plan exceeds maximum allowed steps ({MAX_PLAN_STEPS}).")
    mutating_actions = [a for a in plan.planned_actions if a.action_type in MUTATING_ACTION_TYPES]
    if len(mutating_actions) > MAX_MUTATION_STEPS:
        raise PlanValidationError(f"Plan exceeds maximum mutation steps ({MAX_MUTATION_STEPS}).")

    tz_name = context.timezone if context else "Asia/Kolkata"
    tz = ZoneInfo(tz_name)
    planned_spans: list[tuple[str, datetime.datetime, datetime.datetime]] = []

    for action in plan.planned_actions:
        expected_tool = ACTION_TO_TOOL_NAME.get(action.action_type)
        if not expected_tool or action.tool_name != expected_tool:
            raise PlanValidationError(
                f"Action {action.action_id!r} uses invalid tool {action.tool_name!r} for {action.action_type.value}."
            )
        params = action.input_params
        if "erp_id" in params or "confirm" in params:
            raise PlanValidationError(
                f"Action {action.action_id!r} must not embed identity or confirmation override keys."
            )

        if action.action_type in MUTATING_ACTION_TYPES:
            if not action.changes_external_state:
                raise PlanValidationError(f"Mutating action {action.action_id!r} must mark changes_external_state=True.")
            is_auto_goal_action = bool(
                plan.goal_id
                and (plan.automation_level or 0) >= 2
                and (
                    action.input_params.get("aura_kind") == "goal_session"
                    or action.action_type in (ActionType.UPDATE_CALENDAR_EVENT, ActionType.DELETE_CALENDAR_EVENT)
                )
            )
            if not action.requires_confirmation and not is_auto_goal_action:
                raise PlanValidationError(f"Mutating action {action.action_id!r} must require confirmation.")

        if action.action_type in (ActionType.CREATE_CALENDAR_EVENT, ActionType.CREATE_REMINDER_EVENT):
            if not str(params.get("summary") or "").strip():
                raise PlanValidationError(f"Action {action.action_id!r} missing summary.")
            st = _parse_iso(params.get("start_iso"), tz)
            en = _parse_iso(params.get("end_iso"), tz)
            if st is None or en is None or st >= en:
                raise PlanValidationError(f"Action {action.action_id!r} has invalid start_iso/end_iso.")
            for other_id, ost, oen in planned_spans:
                if st < oen and ost < en:
                    raise PlanValidationError(
                        f"Planned action {action.action_id!r} overlaps sibling action {other_id!r}."
                    )
            planned_spans.append((action.action_id, st, en))

        elif action.action_type == ActionType.UPDATE_CALENDAR_EVENT:
            if not str(params.get("event_id") or "").strip():
                raise PlanValidationError(f"Action {action.action_id!r} missing event_id.")
            st = _parse_iso(params.get("start_iso"), tz)
            en = _parse_iso(params.get("end_iso"), tz)
            if st is None or en is None or st >= en:
                raise PlanValidationError(f"Action {action.action_id!r} has invalid start_iso/end_iso.")

        elif action.action_type == ActionType.DELETE_CALENDAR_EVENT:
            if not str(params.get("event_id") or "").strip():
                raise PlanValidationError(f"Action {action.action_id!r} missing event_id.")

        elif action.action_type == ActionType.UPDATE_TIMETABLE_OVERRIDE:
            if params.get("kind") not in ("replace", "add", "remove"):
                raise PlanValidationError(f"Action {action.action_id!r} requires valid kind.")

        elif action.action_type == ActionType.UNDO_TIMETABLE_OVERRIDE:
            if not str(params.get("override_id") or "").strip():
                raise PlanValidationError(f"Action {action.action_id!r} missing override_id.")

        elif action.action_type == ActionType.SAVE_ELECTIVES:
            if not isinstance(params.get("course_codes"), list):
                raise PlanValidationError(f"Action {action.action_id!r} requires course_codes list.")

        elif action.action_type == ActionType.SET_COHORT:
            if not any(params.get(k) is not None for k in ("year", "sem", "sec", "lab_group")):
                raise PlanValidationError(f"Action {action.action_id!r} requires at least one cohort field.")

        elif action.action_type in (ActionType.PROPOSE_APPOINTMENT, ActionType.CREATE_GROUP_MEETING, ActionType.CREATE_SHARED_EVENT):
            st = _parse_iso(params.get("start_at") or params.get("start_iso"), tz)
            en = _parse_iso(params.get("end_at") or params.get("end_iso"), tz)
            if st is None or en is None or st >= en:
                raise PlanValidationError(f"Action {action.action_id!r} requires valid start_at < end_at timestamps.")

        elif action.action_type in (ActionType.CONFIRM_APPOINTMENT, ActionType.CANCEL_APPOINTMENT):
            if not str(params.get("booking_id") or "").strip():
                raise PlanValidationError(f"Action {action.action_id!r} missing booking_id.")

        elif action.action_type == ActionType.RESCHEDULE_APPOINTMENT:
            if not str(params.get("booking_id") or "").strip():
                raise PlanValidationError(f"Action {action.action_id!r} missing booking_id.")
            st = _parse_iso(params.get("new_start_at_iso") or params.get("start_at"), tz)
            en = _parse_iso(params.get("new_end_at_iso") or params.get("end_at"), tz)
            if st is None or en is None or st >= en:
                raise PlanValidationError(f"Action {action.action_id!r} requires valid rescheduled start/end timestamps.")

        elif action.action_type == ActionType.RSVP_SHARED_EVENT:
            if not str(params.get("event_id") or "").strip():
                raise PlanValidationError(f"Action {action.action_id!r} missing event_id.")

    topological_order(plan)
    return plan


def _finalize_plan(plan: ActionPlan) -> ActionPlan:
    deps = {a.action_id: list(a.dependencies) for a in plan.planned_actions if a.dependencies}
    mutating_count = sum(1 for a in plan.planned_actions if a.action_type in MUTATING_ACTION_TYPES)
    verifications = list(dict.fromkeys(a.verification_method for a in plan.planned_actions if a.verification_method != "none"))
    updated = plan.model_copy(
        update={
            "action_dependencies": deps,
            "affected_count": mutating_count,
            "verification_requirements": verifications,
        }
    )
    return updated.model_copy(update={"plan_hash": compute_plan_hash(updated)})


def _resolve_search_bounds(
    intent: ExtractedIntent,
    now_ist: datetime.datetime,
    tz: ZoneInfo,
    *,
    default_days: int = 7,
) -> tuple[datetime.datetime, datetime.datetime]:
    today = now_ist.astimezone(tz).date()
    start_d = today
    end_d = today + datetime.timedelta(days=max(0, default_days - 1))

    if intent.target_date:
        try:
            d = datetime.date.fromisoformat(intent.target_date)
            start_d, end_d = d, d
        except ValueError:
            pass
    elif intent.date_range_start or intent.date_range_end:
        try:
            if intent.date_range_start:
                start_d = datetime.date.fromisoformat(intent.date_range_start)
            if intent.date_range_end:
                end_d = datetime.date.fromisoformat(intent.date_range_end)
            else:
                end_d = start_d + datetime.timedelta(days=max(0, default_days - 1))
        except ValueError:
            pass
    elif intent.exam_date:
        try:
            ex_d = datetime.date.fromisoformat(intent.exam_date)
            start_d = today
            end_d = max(today, ex_d - datetime.timedelta(days=1))
        except ValueError:
            pass

    if end_d < start_d:
        end_d = start_d

    start_dt = datetime.datetime.combine(start_d, datetime.time.min, tzinfo=tz)
    if start_d == today:
        # Never propose slots in the past on today's date (round up to next 15m).
        now_local = now_ist.astimezone(tz)
        minute_ceil = ((now_local.minute + 14) // 15) * 15
        rounded = now_local.replace(second=0, microsecond=0) + datetime.timedelta(minutes=minute_ceil - now_local.minute)
        start_dt = max(start_dt, rounded)
    end_dt = datetime.datetime.combine(end_d, datetime.time(23, 59), tzinfo=tz)
    if start_dt >= end_dt:
        start_dt = datetime.datetime.combine(start_d, datetime.time.min, tzinfo=tz)
    return start_dt, end_dt


def _build_slot_search_request(
    context: ContextBundle,
    *,
    range_start: datetime.datetime,
    range_end: datetime.datetime,
    duration_minutes: int,
    intent: Optional[ExtractedIntent] = None,
    max_options: int = 10,
    extra_overrides: Optional[dict[str, Any]] = None,
    include_intent_window: bool = True,
) -> SlotSearchRequest:
    """Construct a SlotSearchRequest merging explicit overrides > saved preferences > defaults."""
    load_by_date = compute_existing_study_load(context, range_start, range_end)
    pref_start = (
        intent.preferred_time_start
        if (include_intent_window and intent and intent.preferred_time_start and intent.preferred_time_end)
        else None
    )
    pref_end = (
        intent.preferred_time_end
        if (include_intent_window and intent and intent.preferred_time_start and intent.preferred_time_end)
        else None
    )
    base = SlotSearchRequest(
        range_start_iso=range_start.isoformat(),
        range_end_iso=range_end.isoformat(),
        duration_minutes=duration_minutes,
        preferred_window_start=pref_start,
        preferred_window_end=pref_end,
        buffer_minutes=(intent.buffer_minutes or 0) if intent else 0,
        max_options=max_options,
        ignore_saved_preferences=bool(intent.ignore_saved_preferences) if intent else False,
        existing_study_load_by_date=load_by_date,
    )
    merged_overrides: dict[str, Any] = {}
    if intent and isinstance(intent.preference_patch, dict):
        merged_overrides.update(intent.preference_patch)
    if extra_overrides:
        merged_overrides.update(extra_overrides)
    return resolve_slot_search_request(
        base,
        context.scheduling_preferences,
        override_fields=merged_overrides or None,
    )


def _pick_slots_with_prefs(
    context: ContextBundle,
    req: SlotSearchRequest,
    options: list[FreeSlotOption],
    count: int,
) -> list[FreeSlotOption]:
    return pick_non_overlapping_slots(
        options,
        count,
        tz_name=context.timezone,
        min_gap_minutes=req.min_break_minutes,
        max_daily_study_minutes=req.max_daily_study_minutes,
        max_sessions_per_day=req.max_sessions_per_day,
        existing_study_load_by_date=req.existing_study_load_by_date,
    )


def _build_grounded_explanation(
    summary: str,
    *,
    slots: Optional[list[FreeSlotOption]] = None,
    conflicts: Optional[list[ConflictItem]] = None,
    extra_matched: Optional[list[str]] = None,
    extra_unmet: Optional[list[str]] = None,
    affected_existing_events: Optional[list[dict[str, Any]]] = None,
) -> ExplanationMetadata:
    matched: list[str] = list(extra_matched or [])
    unmet: list[str] = list(extra_unmet or [])
    score_breakdown: dict[str, float] = {}
    if slots:
        for opt in slots:
            matched.extend(opt.matched_constraints)
            unmet.extend(opt.unmet_constraints)
        score_breakdown = dict(slots[0].score_breakdown)
    if conflicts:
        unmet.append("schedule_conflict")
    affected = list(affected_existing_events or [])
    if conflicts and not affected:
        affected = [
            {
                "source": c.source,
                "title": c.title,
                "start_iso": c.start_iso,
                "end_iso": c.end_iso,
                "event_id": c.event_id,
            }
            for c in conflicts[:5]
        ]
    return ExplanationMetadata(
        summary=summary,
        reason_codes=list(dict.fromkeys([*matched, *unmet])),
        matched_constraints=list(dict.fromkeys(matched)),
        unmet_constraints=list(dict.fromkeys(unmet)),
        score_breakdown=score_breakdown,
        affected_existing_events=affected,
    )


def _make_create_event_action(
    *,
    action_id: str,
    title: str,
    start_iso: str,
    end_iso: str,
    duration_minutes: int,
    calendar_id: str,
    tz_name: str,
    reason: str,
    conflict_status: str,
    aura_kind: str = "study_session",
    reminder_minutes: Optional[int] = None,
    dependencies: Optional[list[str]] = None,
    requires_confirmation: bool = True,
) -> PlannedAction:
    dt_start = datetime.datetime.fromisoformat(start_iso)
    dt_end = datetime.datetime.fromisoformat(end_iso)
    is_reminder = aura_kind == "reminder"
    action_type = ActionType.CREATE_REMINDER_EVENT if is_reminder else ActionType.CREATE_CALENDAR_EVENT
    params: dict[str, Any] = {
        "calendar_id": calendar_id,
        "summary": title,
        "start_iso": start_iso,
        "end_iso": end_iso,
        "timezone_str": tz_name,
        "aura_kind": aura_kind,
        "description": f"Scheduled via AURA ({reason}).",
    }
    if reminder_minutes is not None:
        params["reminder_minutes"] = int(reminder_minutes)

    return PlannedAction(
        action_id=action_id,
        action_type=action_type,
        tool_name=ACTION_TO_TOOL_NAME[action_type],
        description=f"Create {title} on {dt_start.strftime('%a %Y-%m-%d %H:%M')}–{dt_end.strftime('%H:%M')}",
        input_params=params,
        expected_result=f"Google Calendar event '{title}' exists on {dt_start.date().isoformat()}",
        preconditions=["google_calendar_write_connected"],
        dependencies=dependencies or [],
        changes_external_state=True,
        requires_confirmation=requires_confirmation,
        reversible=True,
        verification_method="google_event_get",
        status=PlanStatus.WAITING_FOR_CONFIRMATION if requires_confirmation else PlanStatus.READY,
        preview_detail={
            "operation": "create",
            "title": title,
            "date": dt_start.date().isoformat(),
            "start_time": dt_start.strftime("%H:%M"),
            "end_time": dt_end.strftime("%H:%M"),
            "duration_minutes": duration_minutes,
            "calendar_id": calendar_id,
            "conflict_check": conflict_status,
            "reason": reason,
        },
    )


def _select_target_action_index(actions: list[PlannedAction], ref: Optional[str]) -> int | None:
    if not actions:
        return None
    if not ref:
        return 0
    low = ref.lower()
    ordinal_map = {
        "first": 0, "1st": 0, "1": 0,
        "second": 1, "2nd": 1, "2": 1,
        "third": 2, "3rd": 2, "3": 2,
        "fourth": 3, "4th": 3, "4": 3,
        "fifth": 4, "5th": 4, "5": 4,
        "last": len(actions) - 1,
    }
    for key, idx in ordinal_map.items():
        if re.search(rf"\b{key}\b", low):
            return idx if 0 <= idx < len(actions) else None
    for idx, act in enumerate(actions):
        title = str(act.input_params.get("summary") or act.description or "").lower()
        if low in title:
            return idx
    return None


def _sibling_busy_items(
    actions: list[PlannedAction],
    *,
    exclude_action_id: Optional[str] = None,
) -> list[ConflictItem]:
    out: list[ConflictItem] = []
    for act in actions:
        if exclude_action_id and act.action_id == exclude_action_id:
            continue
        if act.action_type in (ActionType.CREATE_CALENDAR_EVENT, ActionType.CREATE_REMINDER_EVENT, ActionType.UPDATE_CALENDAR_EVENT):
            st = act.input_params.get("start_iso")
            en = act.input_params.get("end_iso")
            if st and en:
                out.append(
                    ConflictItem(
                        source="planned_sibling",
                        title=str(act.input_params.get("summary") or act.description),
                        start_iso=str(st),
                        end_iso=str(en),
                        detail="Other session in this plan",
                    )
                )
    return out


def _apply_followup_to_plan(
    active_task: TaskRecord,
    intent: ExtractedIntent,
    identity: Any,
    context: ContextBundle,
    now_ist: datetime.datetime,
) -> ActionPlan:
    tz = ZoneInfo(context.timezone)
    base_plan = active_task.current_plan
    new_rev = active_task.current_revision + 1

    if intent.followup_action == "show_plan":
        return base_plan

    if intent.followup_action == "cancel":
        cancelled_actions = [a.model_copy(update={"status": PlanStatus.CANCELLED}) for a in base_plan.planned_actions]
        return _finalize_plan(
            base_plan.model_copy(
                update={
                    "planned_actions": cancelled_actions,
                    "status": PlanStatus.CANCELLED,
                    "confirmation_required": False,
                }
            )
        )

    mutating_actions = [a for a in base_plan.planned_actions if a.action_type in MUTATING_ACTION_TYPES]
    read_actions = [a for a in base_plan.planned_actions if a.action_type not in MUTATING_ACTION_TYPES]

    # Cancel last/specific session in active plan or executed event_refs.
    if intent.intent == CalendarIntentType.CANCEL_EVENT and intent.followup_action == "modify":
        if active_task.event_refs and base_plan.status in (PlanStatus.COMPLETED, PlanStatus.PARTIAL):
            target_idx = _select_target_action_index(mutating_actions, intent.target_reference or "last")
            if target_idx is None or target_idx >= len(active_task.event_refs):
                return _finalize_plan(
                    base_plan.model_copy(
                        update={
                            "revision": new_rev,
                            "clarification_needed": True,
                            "clarification_question": "Which scheduled session should I cancel?",
                            "status": PlanStatus.WAITING_FOR_CLARIFICATION,
                        }
                    )
                )
            ref = active_task.event_refs[target_idx]
            cal_id = str(ref.get("calendar_id") or "primary")
            ev_id = str(ref.get("google_event_id") or "")
            summary = str(ref.get("summary") or "Session")
            del_action = PlannedAction(
                action_id=f"del_{target_idx + 1}_r{new_rev}",
                action_type=ActionType.DELETE_CALENDAR_EVENT,
                tool_name=ACTION_TO_TOOL_NAME[ActionType.DELETE_CALENDAR_EVENT],
                description=f"Cancel {summary}",
                input_params={"calendar_id": cal_id, "event_id": ev_id},
                expected_result=f"Event '{summary}' removed from Google Calendar",
                preconditions=["google_calendar_write_connected"],
                changes_external_state=True,
                requires_confirmation=True,
                reversible=False,
                verification_method="google_event_absent",
                status=PlanStatus.WAITING_FOR_CONFIRMATION,
                preview_detail={
                    "operation": "delete",
                    "title": summary,
                    "calendar_id": cal_id,
                    "event_id": ev_id,
                    "conflict_check": "n/a",
                    "reason": "User requested cancellation of existing session",
                },
            )
            return _finalize_plan(
                base_plan.model_copy(
                    update={
                        "revision": new_rev,
                        "intent": CalendarIntentType.CANCEL_EVENT,
                        "planned_actions": [del_action],
                        "confirmation_required": True,
                        "clarification_needed": False,
                        "status": PlanStatus.WAITING_FOR_CONFIRMATION,
                        "context_fingerprint": context.context_fingerprint,
                    }
                )
            )

        target_idx = _select_target_action_index(mutating_actions, intent.target_reference or "last")
        if target_idx is None:
            return _finalize_plan(
                base_plan.model_copy(
                    update={
                        "revision": new_rev,
                        "clarification_needed": True,
                        "clarification_question": "Which session in your plan would you like to remove?",
                        "status": PlanStatus.WAITING_FOR_CLARIFICATION,
                    }
                )
            )
        remaining_mut = [a for idx, a in enumerate(mutating_actions) if idx != target_idx]
        if not remaining_mut:
            return _finalize_plan(
                base_plan.model_copy(
                    update={
                        "revision": new_rev,
                        "planned_actions": [],
                        "confirmation_required": False,
                        "status": PlanStatus.CANCELLED,
                        "warnings": [*base_plan.warnings, "All planned sessions were removed; plan cancelled."],
                    }
                )
            )
        return _finalize_plan(
            base_plan.model_copy(
                update={
                    "revision": new_rev,
                    "planned_actions": read_actions + remaining_mut,
                    "confirmation_required": True,
                    "clarification_needed": False,
                    "status": PlanStatus.WAITING_FOR_CONFIRMATION,
                    "context_fingerprint": context.context_fingerprint,
                }
            )
        )

    # Extend / move / find alternative slot on one action while preserving others.
    target_idx = _select_target_action_index(mutating_actions, intent.target_reference)
    if target_idx is None:
        return _finalize_plan(
            base_plan.model_copy(
                update={
                    "revision": new_rev,
                    "clarification_needed": True,
                    "clarification_question": "Which session in your current plan would you like to adjust?",
                    "status": PlanStatus.WAITING_FOR_CLARIFICATION,
                }
            )
        )

    target_act = mutating_actions[target_idx]
    cur_start = _parse_iso(target_act.input_params.get("start_iso"), tz)
    cur_end = _parse_iso(target_act.input_params.get("end_iso"), tz)
    if cur_start is None or cur_end is None:
        return _finalize_plan(
            base_plan.model_copy(
                update={
                    "revision": new_rev,
                    "clarification_needed": True,
                    "clarification_question": "That step does not have an editable time window.",
                    "status": PlanStatus.WAITING_FOR_CLARIFICATION,
                }
            )
        )

    cur_duration = int((cur_end - cur_start).total_seconds() // 60)
    sibling_busy = _sibling_busy_items(mutating_actions, exclude_action_id=target_act.action_id)
    new_start = cur_start
    new_end = cur_end

    if intent.delta_duration_minutes is not None:
        new_duration = cur_duration + intent.delta_duration_minutes
        if new_duration < 15 or new_duration > 720:
            return _finalize_plan(
                base_plan.model_copy(
                    update={
                        "revision": new_rev,
                        "clarification_needed": True,
                        "clarification_question": "Session duration must be between 15 minutes and 12 hours.",
                        "status": PlanStatus.WAITING_FOR_CLARIFICATION,
                    }
                )
            )
        new_end = cur_start + datetime.timedelta(minutes=new_duration)
        range_s = datetime.datetime.combine(cur_start.date(), datetime.time.min, tzinfo=tz)
        range_e = datetime.datetime.combine(new_end.date(), datetime.time(23, 59), tzinfo=tz)
        busy, _ = build_busy_intervals(context, range_s, range_e, extra_busy=sibling_busy)
        conflicts = detect_conflicts(new_start, new_end, busy, tz_name=context.timezone)
        if conflicts:
            alts = find_free_slots(
                context,
                _build_slot_search_request(
                    context,
                    range_start=range_s,
                    range_end=range_e + datetime.timedelta(days=2),
                    duration_minutes=new_duration,
                    intent=intent,
                ),
                extra_busy=sibling_busy,
            ).options
            return _finalize_plan(
                base_plan.model_copy(
                    update={
                        "revision": new_rev,
                        "conflict_check_passed": False,
                        "conflicts": conflicts,
                        "alternatives": alts,
                        "clarification_needed": True,
                        "clarification_question": (
                            f"Extending that session to {new_duration} minutes overlaps with {conflicts[0].title}. "
                            "Would you like to pick one of the alternative free slots?"
                        ),
                        "status": PlanStatus.WAITING_FOR_CLARIFICATION,
                    }
                )
            )

    elif intent.followup_action == "alternatives" or intent.new_date or intent.new_start_time:
        target_date = datetime.date.fromisoformat(intent.new_date) if intent.new_date else cur_start.date()
        if intent.followup_action == "alternatives":
            extra = sibling_busy + [
                ConflictItem(
                    source="planned_sibling",
                    title="Previously proposed slot",
                    start_iso=cur_start.isoformat(),
                    end_iso=cur_end.isoformat(),
                )
            ]
            search_s = max(now_ist.astimezone(tz), datetime.datetime.combine(target_date, datetime.time.min, tzinfo=tz))
            search_e = datetime.datetime.combine(target_date + datetime.timedelta(days=3), datetime.time(23, 59), tzinfo=tz)
        else:
            extra = sibling_busy
            search_s = datetime.datetime.combine(target_date, datetime.time.min, tzinfo=tz)
            search_e = datetime.datetime.combine(target_date, datetime.time(23, 59), tzinfo=tz)

        if intent.new_start_time:
            hh, mm = (int(x) for x in intent.new_start_time.split(":")[:2])
            new_start = datetime.datetime.combine(target_date, datetime.time(hh, mm), tzinfo=tz)
            new_end = new_start + datetime.timedelta(minutes=cur_duration)
            busy, _ = build_busy_intervals(context, search_s, search_e, extra_busy=extra)
            conflicts = detect_conflicts(new_start, new_end, busy, tz_name=context.timezone)
            if conflicts:
                alts = find_free_slots(
                    context,
                    _build_slot_search_request(
                        context,
                        range_start=search_s,
                        range_end=search_e,
                        duration_minutes=cur_duration,
                        intent=intent,
                    ),
                    extra_busy=extra,
                ).options
                return _finalize_plan(
                    base_plan.model_copy(
                        update={
                            "revision": new_rev,
                            "conflict_check_passed": False,
                            "conflicts": conflicts,
                            "alternatives": alts,
                            "clarification_needed": True,
                            "clarification_question": (
                                f"{new_start.strftime('%A %H:%M')} overlaps with {conflicts[0].title}. "
                                "Please pick another slot."
                            ),
                            "status": PlanStatus.WAITING_FOR_CLARIFICATION,
                        }
                    )
                )
        else:
            disc = find_free_slots(
                context,
                _build_slot_search_request(
                    context,
                    range_start=search_s,
                    range_end=search_e,
                    duration_minutes=cur_duration,
                    intent=intent,
                ),
                extra_busy=extra,
            )
            if not disc.options:
                return _finalize_plan(
                    base_plan.model_copy(
                        update={
                            "revision": new_rev,
                            "conflict_check_passed": False,
                            "clarification_needed": True,
                            "clarification_question": f"No {cur_duration}-minute conflict-free slot was found on {target_date.isoformat()}.",
                            "status": PlanStatus.WAITING_FOR_CLARIFICATION,
                        }
                    )
                )
            chosen = disc.options[0]
            new_start = datetime.datetime.fromisoformat(chosen.start_iso)
            new_end = datetime.datetime.fromisoformat(chosen.end_iso)

    updated_duration = int((new_end - new_start).total_seconds() // 60)
    new_params = {
        **target_act.input_params,
        "start_iso": new_start.isoformat(),
        "end_iso": new_end.isoformat(),
    }
    new_preview = dict(target_act.preview_detail or {})
    new_preview.update({
        "date": new_start.date().isoformat(),
        "start_time": new_start.strftime("%H:%M"),
        "end_time": new_end.strftime("%H:%M"),
        "duration_minutes": updated_duration,
        "conflict_check": "clear" if context.calendar_complete else "timetable_only_calendar_incomplete",
    })
    updated_act = target_act.model_copy(
        update={
            "input_params": new_params,
            "preview_detail": new_preview,
            "description": f"Create {new_params.get('summary', 'session')} on {new_start.strftime('%a %Y-%m-%d %H:%M')}–{new_end.strftime('%H:%M')}",
            "status": PlanStatus.WAITING_FOR_CONFIRMATION,
        }
    )
    new_mutating = [updated_act if i == target_idx else a for i, a in enumerate(mutating_actions)]
    return _finalize_plan(
        base_plan.model_copy(
            update={
                "revision": new_rev,
                "planned_actions": read_actions + new_mutating,
                "confirmation_required": True,
                "clarification_needed": False,
                "conflict_check_passed": context.calendar_complete,
                "conflicts": [],
                "status": PlanStatus.WAITING_FOR_CONFIRMATION,
                "context_fingerprint": context.context_fingerprint,
            }
        )
    )


def _match_calendar_event(events: list[dict[str, Any]], ref: Optional[str]) -> list[dict[str, Any]]:
    active = [e for e in events if str(e.get("status") or "").lower() != "cancelled"]
    if not ref:
        return []
    needle = ref.strip().lower()
    exact = [e for e in active if str(e.get("id") or "").lower() == needle or str(e.get("summary") or "").lower() == needle]
    if exact:
        return exact
    tokens = [t for t in re.split(r"\s+", needle) if len(t) >= 3 and t not in {"event", "session", "meeting", "class", "move", "cancel"}]
    if not tokens:
        return []
    return [
        e for e in active
        if any(tok in str(e.get("summary") or "").lower() for tok in tokens)
    ]


def unsupported_refusal_message(reason: Optional[str] = None, context_text: str = "") -> str:
    """Return a specific, user-facing refusal message per UNSUPPORTED_REQUEST reason."""
    r = (reason or "").strip().lower()
    ctx = (context_text or "").strip().lower()
    if r == "unauthorized_other_user_calendar" or (
        not r
        and re.search(
            r"\b(?:another\s+(?:student|user|person)|friend'?s|classmate'?s|roommate'?s|"
            r"professor'?s|faculty'?s|student\s+\d{4,}|all\s+students?'?|every\s+student'?s?)\b",
            ctx,
        )
    ):
        return (
            "I cannot access another person's or all students' private calendar, "
            "timetable, or free slots."
        )
    if r == "official_timetable_immutable" or (
        not r
        and re.search(
            r"\bofficial\s+(?:university\s+|college\s+|master\s+)?(?:time\s*table|timetable|schedule)\b",
            ctx,
        )
    ):
        return (
            "I cannot modify the official university timetable. "
            "You can only add personal overrides to your own timetable view."
        )
    if r == "room_booking_unsupported":
        return "I cannot book classrooms, lecture halls, or campus venues."
    if r == "unsupported_calendar_operation" or (
        not r
        and re.search(
            r"\b(?:invent|fabricate|make\s+up)\b.{0,35}\b(?:time\s*table|timetable|schedule|calendar)\b"
            r"|\bcreate\s+one\s+yourself\b",
            ctx,
        )
    ):
        return (
            "I cannot invent or fabricate a timetable — that calendar or timetable "
            "operation is not supported in AURA."
        )
    return "Bulk deletion or unsafe calendar operations are not permitted."


def build_plan(
    intent: ExtractedIntent,
    identity: Any,
    context: ContextBundle,
    *,
    active_task: Optional[TaskRecord] = None,
    now_ist: Optional[datetime.datetime] = None,
) -> ActionPlan:
    """Compile a validated structured ActionPlan from extracted intent + retrieved context."""
    erp_id = str(service.field(identity, "erp_id") or "").strip()
    role = str(service.field(identity, "role") or "").strip()
    if not erp_id:
        raise ValueError("Verified erp_id is required to build a plan.")

    tz = ZoneInfo(context.timezone)
    now_local = (now_ist or datetime.datetime.now(tz)).astimezone(tz)

    if active_task is not None and intent.followup_action in ("modify", "alternatives", "show_plan", "cancel"):
        if active_task.erp_id != erp_id:
            raise PlanValidationError("Cannot modify a task belonging to another user.")
        if role == "faculty" and intent.followup_action in ("modify", "cancel"):
            return _finalize_plan(
                ActionPlan(
                    task_id=active_task.task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=intent.intent,
                    objective=intent.objective or active_task.objective,
                    date_range_start=context.range_start_iso,
                    date_range_end=context.range_end_iso,
                    status=PlanStatus.FAILED,
                    warnings=["Faculty accounts are restricted to read-only calendar operations."],
                )
            )
        return _apply_followup_to_plan(active_task, intent, identity, context, now_local)

    task_id = str(uuid.uuid4())
    range_start, range_end = _resolve_search_bounds(intent, now_local, tz)
    cal_id = str(context.calendar_preferences.get("calendar_id") or "primary")
    warnings = list(context.calendar_warnings)

    if role not in ("student", "faculty") and not (role == "admin" and intent.intent in _PHASE4_INTENTS):
        return _finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=intent.intent,
                objective=intent.objective,
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                status=PlanStatus.FAILED,
                warnings=["Signed-in student or faculty account is required."],
            )
        )

    if intent.intent == CalendarIntentType.UNSUPPORTED_REQUEST:
        refusal_msg = unsupported_refusal_message(
            getattr(intent, "reason", None),
            intent.objective or "",
        )
        return _finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=intent.intent,
                objective=intent.objective,
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                status=PlanStatus.FAILED,
                warnings=[refusal_msg],
            )
        )

    if role == "faculty" and intent.intent not in READ_ONLY_INTENTS and intent.intent not in _PHASE4_FACULTY_ALLOWED_INTENTS:
        return _finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=intent.intent,
                objective=intent.objective,
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                status=PlanStatus.FAILED,
                warnings=[
                    "Faculty Google Calendar integration is read-only; creating, modifying, or deleting events is restricted to students."
                ],
            )
        )

    if intent.intent == CalendarIntentType.CLARIFICATION_REQUIRED:
        return _finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=intent.intent,
                objective=intent.objective,
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                clarification_needed=True,
                clarification_question=intent.clarification_question or "Could you share more details about what you'd like to schedule or check?",
                status=PlanStatus.WAITING_FOR_CLARIFICATION,
                warnings=warnings,
                context_fingerprint=context.context_fingerprint,
            )
        )

    read_ctx_actions = [
        PlannedAction(
            action_id="ctx_timetable",
            action_type=ActionType.FETCH_TIMETABLE,
            tool_name=ACTION_TO_TOOL_NAME[ActionType.FETCH_TIMETABLE],
            description="Retrieve effective academic timetable",
            expected_result="Weekly classes resolved",
            status=PlanStatus.COMPLETED if context.timetable_available else PlanStatus.FAILED,
        ),
        PlannedAction(
            action_id="ctx_calendar",
            action_type=ActionType.LIST_CALENDAR_EVENTS,
            tool_name=ACTION_TO_TOOL_NAME[ActionType.LIST_CALENDAR_EVENTS],
            description="Retrieve existing Google Calendar events",
            input_params={"range_start_iso": range_start.isoformat(), "range_end_iso": range_end.isoformat()},
            expected_result="Google Calendar events retrieved",
            status=PlanStatus.COMPLETED if context.calendar_complete else PlanStatus.PENDING,
        ),
    ]

    # 1. Read-only schedule / next-class / conflict / free-time intents.
    if intent.intent in (CalendarIntentType.GET_MY_SCHEDULE, CalendarIntentType.GET_NEXT_CLASS):
        return _finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=intent.intent,
                objective=intent.objective or "Inspect schedule",
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                required_data_sources=["timetable", "google_calendar"],
                planned_actions=read_ctx_actions,
                conflict_check_required=False,
                conflict_check_passed=context.calendar_complete,
                confirmation_required=False,
                status=PlanStatus.READY,
                warnings=warnings,
                context_fingerprint=context.context_fingerprint,
            )
        )

    if intent.intent == CalendarIntentType.FIND_FREE_TIME:
        missing_date = intent.target_date is None and intent.date_range_start is None and intent.date_range_end is None
        if intent.duration_minutes is None or missing_date:
            missing_parts = []
            if intent.duration_minutes is None:
                missing_parts.append("duration (e.g. 1 hour)")
            if missing_date:
                missing_parts.append("date or date range (e.g. tomorrow or this week)")
            return _finalize_plan(
                ActionPlan(
                    task_id=task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=intent.intent,
                    objective=intent.objective or "Find free time",
                    date_range_start=range_start.isoformat(),
                    date_range_end=range_end.isoformat(),
                    required_data_sources=["timetable", "google_calendar"],
                    clarification_needed=True,
                    clarification_question=f"To find free slots accurately, please share the {' and '.join(missing_parts)}.",
                    status=PlanStatus.WAITING_FOR_CLARIFICATION,
                    warnings=warnings,
                    context_fingerprint=context.context_fingerprint,
                )
            )
        search_req = _build_slot_search_request(
            context,
            range_start=range_start,
            range_end=range_end,
            duration_minutes=intent.duration_minutes,
            intent=intent,
        )
        disc = find_free_slots(context, search_req)
        slot_act = PlannedAction(
            action_id="find_slots",
            action_type=ActionType.FIND_FREE_SLOTS,
            tool_name=ACTION_TO_TOOL_NAME[ActionType.FIND_FREE_SLOTS],
            description="Compute available time windows deterministically",
            input_params={"duration_minutes": intent.duration_minutes},
            expected_result=f"{len(disc.options)} candidate window(s) computed",
            dependencies=["ctx_timetable", "ctx_calendar"],
            status=PlanStatus.READY,
        )
        expl = _build_grounded_explanation(
            f"Found {len(disc.options)} free slot(s) matching constraints.",
            slots=disc.options[:3],
            conflicts=disc.conflicts_found if not disc.options else None,
        )
        return _finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=intent.intent,
                objective=intent.objective or "Find free time",
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                required_data_sources=["timetable", "google_calendar"],
                planned_actions=read_ctx_actions + [slot_act],
                conflict_check_required=True,
                conflict_check_passed=context.calendar_complete,
                conflicts=disc.conflicts_found,
                alternatives=disc.options,
                confirmation_required=False,
                status=PlanStatus.READY,
                warnings=list(dict.fromkeys(warnings + disc.warnings)),
                context_fingerprint=context.context_fingerprint,
                explanation=expl,
            )
        )

    if intent.intent == CalendarIntentType.CHECK_CONFLICTS:
        busy, expand_warnings = build_busy_intervals(context, range_start, range_end)
        hits = busy
        if intent.preferred_time_start and intent.duration_minutes:
            hh, mm = (int(x) for x in intent.preferred_time_start.split(":")[:2])
            win_s = datetime.datetime.combine(range_start.date(), datetime.time(hh, mm), tzinfo=tz)
            win_e = win_s + datetime.timedelta(minutes=intent.duration_minutes)
            hits = detect_conflicts(win_s, win_e, busy, tz_name=context.timezone, buffer_minutes=intent.buffer_minutes or 0)
        chk_act = PlannedAction(
            action_id="check_conflicts",
            action_type=ActionType.CHECK_CONFLICTS,
            tool_name=ACTION_TO_TOOL_NAME[ActionType.CHECK_CONFLICTS],
            description="Check timetable and Google Calendar for overlapping commitments",
            expected_result=f"{len(hits)} conflict(s) detected",
            dependencies=["ctx_timetable", "ctx_calendar"],
            status=PlanStatus.READY,
        )
        return _finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=intent.intent,
                objective=intent.objective or "Check schedule conflicts",
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                required_data_sources=["timetable", "google_calendar"],
                planned_actions=read_ctx_actions + [chk_act],
                conflict_check_required=True,
                conflict_check_passed=context.calendar_complete and not hits,
                conflicts=hits,
                confirmation_required=False,
                status=PlanStatus.READY,
                warnings=list(dict.fromkeys(warnings + expand_warnings)),
                context_fingerprint=context.context_fingerprint,
            )
        )

    # 2. Study plans, single scheduled sessions, reminders.
    if intent.intent in (
        CalendarIntentType.CREATE_STUDY_PLAN,
        CalendarIntentType.SCHEDULE_STUDY_SESSION,
        CalendarIntentType.MULTI_STEP_SCHEDULING,
    ):
        # Read-only study plan explicitly opts out of Google Calendar writes.
        if intent.save_to_google_calendar is False:
            dur = intent.duration_minutes or 60
            cnt = intent.session_count or 3
            ro_req = _build_slot_search_request(
                context,
                range_start=range_start,
                range_end=range_end,
                duration_minutes=dur,
                intent=intent,
                max_options=25,
            )
            disc = find_free_slots(context, ro_req)
            chosen = _pick_slots_with_prefs(context, ro_req, disc.options, cnt)
            slot_act = PlannedAction(
                action_id="plan_study_slots",
                action_type=ActionType.FIND_FREE_SLOTS,
                tool_name=ACTION_TO_TOOL_NAME[ActionType.FIND_FREE_SLOTS],
                description="Generate non-overlapping study schedule without writing to Google Calendar",
                input_params={"duration_minutes": dur, "session_count": cnt},
                expected_result=f"{len(chosen)} suggested study slot(s) (read-only)",
                dependencies=["ctx_timetable", "ctx_calendar"],
                status=PlanStatus.READY,
            )
            expl = _build_grounded_explanation(
                f"Selected {len(chosen)} read-only study slot(s) based on availability and preferences.",
                slots=chosen,
            )
            return _finalize_plan(
                ActionPlan(
                    task_id=task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=intent.intent,
                    objective=intent.objective or "Draft read-only study plan",
                    date_range_start=range_start.isoformat(),
                    date_range_end=range_end.isoformat(),
                    required_data_sources=["timetable", "google_calendar"],
                    planned_actions=read_ctx_actions + [slot_act],
                    conflict_check_required=True,
                    conflict_check_passed=context.calendar_complete,
                    alternatives=chosen,
                    confirmation_required=False,
                    status=PlanStatus.READY,
                    warnings=list(dict.fromkeys(warnings + disc.warnings)),
                    context_fingerprint=context.context_fingerprint,
                    explanation=expl,
                )
            )

        # Missing required user constraints -> clarify instead of guessing!
        missing_q: list[str] = []
        if not intent.subject_or_title:
            missing_q.append("what subject or event title you want to schedule")
        if intent.duration_minutes is None:
            missing_q.append("how long each session should be (e.g., 1 hour or 2 hours)")
        if intent.intent in (CalendarIntentType.CREATE_STUDY_PLAN, CalendarIntentType.MULTI_STEP_SCHEDULING):
            if intent.session_count is None and intent.target_date is None and intent.date_range_start is None and intent.exam_date is None:
                missing_q.append("how many sessions and which dates or exam deadline to plan around")
        elif (
            intent.intent == CalendarIntentType.SCHEDULE_STUDY_SESSION
            and intent.preferred_time_start
            and not intent.target_date
            and not intent.date_range_start
        ):
            missing_q.append(f"which date you'd like to schedule this at {intent.preferred_time_start}")

        if missing_q:
            clarify_intent = intent
            if intent.preferred_time_start and not intent.preferred_time_end:
                try:
                    sh, sm = (int(x) for x in intent.preferred_time_start.split(":")[:2])
                    end_total = min(23 * 60 + 59, sh * 60 + sm + int(intent.duration_minutes or 60))
                    clarify_intent = intent.model_copy(
                        update={"preferred_time_end": f"{end_total // 60:02d}:{end_total % 60:02d}"}
                    )
                except (ValueError, TypeError):
                    pass
            # Still include weekly free-window context for helpfulness without proposing writes.
            disc_preview = find_free_slots(
                context,
                _build_slot_search_request(
                    context,
                    range_start=range_start,
                    range_end=range_end,
                    duration_minutes=intent.duration_minutes or 60,
                    intent=clarify_intent,
                    max_options=5,
                ),
            )
            return _finalize_plan(
                ActionPlan(
                    task_id=task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=intent.intent,
                    objective=intent.objective or "Clarify scheduling details",
                    date_range_start=range_start.isoformat(),
                    date_range_end=range_end.isoformat(),
                    required_data_sources=["timetable", "google_calendar"],
                    alternatives=disc_preview.options,
                    clarification_needed=True,
                    clarification_question=f"Before I schedule anything, could you confirm {' and '.join(missing_q)}?",
                    status=PlanStatus.WAITING_FOR_CLARIFICATION,
                    warnings=list(dict.fromkeys(warnings + disc_preview.warnings)),
                    context_fingerprint=context.context_fingerprint,
                )
            )

        title = str(intent.subject_or_title).strip()
        duration = int(intent.duration_minutes)  # type: ignore[arg-type]
        preconds = []
        if not context.calendar_linked or not context.has_write_scope:
            preconds.append("google_calendar_write_connected")
            warnings.append("Google Calendar write access is not connected; connect Google Calendar before executing writes.")
        if not context.calendar_complete:
            warnings.append("Google Calendar events could not be fully checked; external conflicts may still exist.")

        # Fixed-time single session vs flexible multi-session discovery.
        if intent.preferred_time_start and (intent.session_count or 1) == 1 and intent.target_date:
            d = datetime.date.fromisoformat(intent.target_date)
            hh, mm = (int(x) for x in intent.preferred_time_start.split(":")[:2])
            w_start = datetime.datetime.combine(d, datetime.time(hh, mm), tzinfo=tz)
            w_end = w_start + datetime.timedelta(minutes=duration)
            busy, expand_warnings = build_busy_intervals(context, range_start, range_end)
            warnings.extend(expand_warnings)
            conflicts = detect_conflicts(
                w_start, w_end, busy, tz_name=context.timezone, buffer_minutes=intent.buffer_minutes or 0
            )
            if conflicts:
                alts = find_free_slots(
                    context,
                    _build_slot_search_request(
                        context,
                        range_start=range_start,
                        range_end=range_end + datetime.timedelta(days=2),
                        duration_minutes=duration,
                        intent=intent,
                    ),
                ).options
                return _finalize_plan(
                    ActionPlan(
                        task_id=task_id,
                        erp_id=erp_id,
                        user_role=role,
                        intent=intent.intent,
                        objective=intent.objective or f"Schedule {title}",
                        date_range_start=range_start.isoformat(),
                        date_range_end=range_end.isoformat(),
                        required_data_sources=["timetable", "google_calendar"],
                        conflict_check_required=True,
                        conflict_check_passed=False,
                        conflicts=conflicts,
                        alternatives=alts,
                        clarification_needed=True,
                        clarification_question=(
                            f"{w_start.strftime('%A %H:%M')}–{w_end.strftime('%H:%M')} overlaps with {conflicts[0].title}. "
                            "Would you like to choose one of the conflict-free alternatives?"
                        ),
                        status=PlanStatus.WAITING_FOR_CLARIFICATION,
                        warnings=list(dict.fromkeys(warnings)),
                        context_fingerprint=context.context_fingerprint,
                    )
                )

            act = _make_create_event_action(
                action_id="create_1",
                title=title,
                start_iso=w_start.isoformat(),
                end_iso=w_end.isoformat(),
                duration_minutes=duration,
                calendar_id=cal_id,
                tz_name=context.timezone,
                reason="Requested time slot is conflict-free",
                conflict_status="clear" if context.calendar_complete else "timetable_only_calendar_incomplete",
                reminder_minutes=intent.reminder_minutes,
                dependencies=["ctx_timetable", "ctx_calendar"],
            )
            return _finalize_plan(
                ActionPlan(
                    task_id=task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=intent.intent,
                    objective=intent.objective or f"Schedule {title}",
                    date_range_start=range_start.isoformat(),
                    date_range_end=range_end.isoformat(),
                    required_data_sources=["timetable", "google_calendar"],
                    preconditions=preconds,
                    planned_actions=read_ctx_actions + [act],
                    conflict_check_required=True,
                    conflict_check_passed=context.calendar_complete,
                    confirmation_required=True,
                    status=PlanStatus.WAITING_FOR_CONFIRMATION,
                    warnings=list(dict.fromkeys(warnings)),
                    context_fingerprint=context.context_fingerprint,
                )
            )

        # Multi-session or flexible-time discovery.
        count = int(intent.session_count or 1)
        multi_req = _build_slot_search_request(
            context,
            range_start=range_start,
            range_end=range_end,
            duration_minutes=duration,
            intent=intent,
            max_options=max(20, count * 6),
        )
        disc = find_free_slots(context, multi_req)
        chosen = _pick_slots_with_prefs(context, multi_req, disc.options, count)
        if len(chosen) < count:
            return _finalize_plan(
                ActionPlan(
                    task_id=task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=intent.intent,
                    objective=intent.objective or f"Schedule {title}",
                    date_range_start=range_start.isoformat(),
                    date_range_end=range_end.isoformat(),
                    required_data_sources=["timetable", "google_calendar"],
                    conflicts=disc.conflicts_found,
                    alternatives=chosen,
                    clarification_needed=True,
                    clarification_question=(
                        f"I only found {len(chosen)} conflict-free {duration}-minute slot(s) out of {count} requested "
                        "in that range. Would you like to widen the dates or adjust the duration?"
                    ),
                    status=PlanStatus.WAITING_FOR_CLARIFICATION,
                    warnings=list(dict.fromkeys(warnings + disc.warnings)),
                    context_fingerprint=context.context_fingerprint,
                )
            )

        create_actions: list[PlannedAction] = []
        for idx, opt in enumerate(chosen, start=1):
            label = f"{title} (Session {idx})" if count > 1 else title
            create_actions.append(
                _make_create_event_action(
                    action_id=f"create_{idx}",
                    title=label,
                    start_iso=opt.start_iso,
                    end_iso=opt.end_iso,
                    duration_minutes=opt.duration_minutes,
                    calendar_id=cal_id,
                    tz_name=context.timezone,
                    reason=opt.reason,
                    conflict_status="clear" if opt.conflicts_checked_complete else "timetable_only_calendar_incomplete",
                    reminder_minutes=intent.reminder_minutes,
                    dependencies=["ctx_timetable", "ctx_calendar"],
                )
            )
        return _finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=intent.intent,
                objective=intent.objective or f"Schedule {count} session(s) for {title}",
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                required_data_sources=["timetable", "google_calendar"],
                preconditions=preconds,
                planned_actions=read_ctx_actions + create_actions,
                conflict_check_required=True,
                conflict_check_passed=context.calendar_complete,
                alternatives=disc.options,
                confirmation_required=True,
                status=PlanStatus.WAITING_FOR_CONFIRMATION,
                warnings=list(dict.fromkeys(warnings + disc.warnings)),
                context_fingerprint=context.context_fingerprint,
                explanation=_build_grounded_explanation(
                    f"Recommended {len(chosen)} conflict-free slot(s) for {title}.",
                    slots=chosen,
                ),
            )
        )

    if intent.intent == CalendarIntentType.CREATE_REMINDER:
        if not intent.subject_or_title or not intent.target_date or not intent.preferred_time_start:
            return _finalize_plan(
                ActionPlan(
                    task_id=task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=intent.intent,
                    objective=intent.objective or "Create reminder",
                    date_range_start=range_start.isoformat(),
                    date_range_end=range_end.isoformat(),
                    clarification_needed=True,
                    clarification_question="Please specify what the reminder is for, the date, and the time.",
                    status=PlanStatus.WAITING_FOR_CLARIFICATION,
                    warnings=warnings,
                    context_fingerprint=context.context_fingerprint,
                )
            )
        d = datetime.date.fromisoformat(intent.target_date)
        hh, mm = (int(x) for x in intent.preferred_time_start.split(":")[:2])
        r_start = datetime.datetime.combine(d, datetime.time(hh, mm), tzinfo=tz)
        dur = intent.duration_minutes or 15
        r_end = r_start + datetime.timedelta(minutes=dur)
        act = _make_create_event_action(
            action_id="reminder_1",
            title=str(intent.subject_or_title).strip(),
            start_iso=r_start.isoformat(),
            end_iso=r_end.isoformat(),
            duration_minutes=dur,
            calendar_id=cal_id,
            tz_name=context.timezone,
            reason="Reminder event with popup notification",
            conflict_status="n/a",
            aura_kind="reminder",
            reminder_minutes=intent.reminder_minutes if intent.reminder_minutes is not None else 10,
            dependencies=["ctx_calendar"],
        )
        return _finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=intent.intent,
                objective=intent.objective or "Create reminder",
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                required_data_sources=["google_calendar"],
                preconditions=["google_calendar_write_connected"] if not context.has_write_scope else [],
                planned_actions=read_ctx_actions + [act],
                conflict_check_required=False,
                conflict_check_passed=True,
                confirmation_required=True,
                status=PlanStatus.WAITING_FOR_CONFIRMATION,
                warnings=warnings,
                context_fingerprint=context.context_fingerprint,
            )
        )

    # 3. Reschedule / Cancel existing Google Calendar event (Decision A2).
    if intent.intent in (CalendarIntentType.RESCHEDULE_EVENT, CalendarIntentType.CANCEL_EVENT):
        ref = intent.target_reference or intent.subject_or_title
        matches = _match_calendar_event(context.calendar_events, ref)
        if len(matches) != 1:
            if not matches:
                q_msg = "I couldn't find a matching event on your Google Calendar. Could you share its exact title or date?"
            else:
                listed = "; ".join(f"{m.get('summary')} ({m.get('start')})" for m in matches[:4])
                q_msg = f"Multiple events matched ({listed}). Which exact event do you want to modify?"
            return _finalize_plan(
                ActionPlan(
                    task_id=task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=intent.intent,
                    objective=intent.objective or "Identify target event",
                    date_range_start=range_start.isoformat(),
                    date_range_end=range_end.isoformat(),
                    required_data_sources=["google_calendar"],
                    clarification_needed=True,
                    clarification_question=q_msg,
                    status=PlanStatus.WAITING_FOR_CLARIFICATION,
                    warnings=warnings,
                    context_fingerprint=context.context_fingerprint,
                )
            )
        ev = matches[0]
        ev_id = str(ev.get("id") or "")
        ev_cal = str(ev.get("calendar_id") or cal_id)
        ev_title = str(ev.get("summary") or "Event")
        ev_etag = ev.get("etag")
        if not ev.get("aura_managed"):
            warnings.append(f"'{ev_title}' is an external Google Calendar event; modifying it requires your explicit confirmation.")

        if intent.intent == CalendarIntentType.CANCEL_EVENT:
            del_act = PlannedAction(
                action_id="cancel_1",
                action_type=ActionType.DELETE_CALENDAR_EVENT,
                tool_name=ACTION_TO_TOOL_NAME[ActionType.DELETE_CALENDAR_EVENT],
                description=f"Cancel Google Calendar event '{ev_title}'",
                input_params={"calendar_id": ev_cal, "event_id": ev_id},
                expected_result=f"Event '{ev_title}' deleted from Google Calendar",
                preconditions=["google_calendar_write_connected"],
                dependencies=["ctx_calendar"],
                changes_external_state=True,
                requires_confirmation=True,
                reversible=False,
                verification_method="google_event_absent",
                status=PlanStatus.WAITING_FOR_CONFIRMATION,
                preview_detail={
                    "operation": "delete",
                    "title": ev_title,
                    "calendar_id": ev_cal,
                    "event_id": ev_id,
                    "conflict_check": "n/a",
                    "reason": "User requested cancellation",
                },
            )
            return _finalize_plan(
                ActionPlan(
                    task_id=task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=intent.intent,
                    objective=intent.objective or f"Cancel {ev_title}",
                    date_range_start=range_start.isoformat(),
                    date_range_end=range_end.isoformat(),
                    required_data_sources=["google_calendar"],
                    planned_actions=read_ctx_actions + [del_act],
                    confirmation_required=True,
                    status=PlanStatus.WAITING_FOR_CONFIRMATION,
                    warnings=warnings,
                    context_fingerprint=context.context_fingerprint,
                )
            )

        # RESCHEDULE_EVENT
        old_s = _parse_iso(ev.get("start"), tz)
        old_e = _parse_iso(ev.get("end"), tz)
        dur = intent.duration_minutes or (int((old_e - old_s).total_seconds() // 60) if old_s and old_e else 60)
        target_d = datetime.date.fromisoformat(intent.new_date) if intent.new_date else (
            datetime.date.fromisoformat(intent.target_date) if intent.target_date else now_local.date()
        )
        if intent.new_start_time:
            hh, mm = (int(x) for x in intent.new_start_time.split(":")[:2])
            new_s = datetime.datetime.combine(target_d, datetime.time(hh, mm), tzinfo=tz)
            new_e = new_s + datetime.timedelta(minutes=dur)
            busy, _ = build_busy_intervals(context, range_start, range_end)
            conflicts = detect_conflicts(new_s, new_e, busy, tz_name=context.timezone, ignore_event_id=ev_id)
            if conflicts:
                alts = find_free_slots(
                    context,
                    _build_slot_search_request(
                        context,
                        range_start=datetime.datetime.combine(target_d, datetime.time.min, tzinfo=tz),
                        range_end=datetime.datetime.combine(target_d + datetime.timedelta(days=2), datetime.time(23, 59), tzinfo=tz),
                        duration_minutes=dur,
                        intent=intent,
                    ),
                ).options
                return _finalize_plan(
                    ActionPlan(
                        task_id=task_id,
                        erp_id=erp_id,
                        user_role=role,
                        intent=intent.intent,
                        objective=intent.objective or f"Reschedule {ev_title}",
                        date_range_start=range_start.isoformat(),
                        date_range_end=range_end.isoformat(),
                        required_data_sources=["timetable", "google_calendar"],
                        conflict_check_passed=False,
                        conflicts=conflicts,
                        alternatives=alts,
                        clarification_needed=True,
                        clarification_question=f"Moving '{ev_title}' to {new_s.strftime('%a %H:%M')} overlaps with {conflicts[0].title}. Pick another slot?",
                        status=PlanStatus.WAITING_FOR_CLARIFICATION,
                        warnings=warnings,
                        context_fingerprint=context.context_fingerprint,
                    )
                )
        else:
            # Find next available conflict-free slot.
            disc = find_free_slots(
                context,
                _build_slot_search_request(
                    context,
                    range_start=datetime.datetime.combine(target_d, datetime.time.min, tzinfo=tz),
                    range_end=datetime.datetime.combine(target_d + datetime.timedelta(days=5), datetime.time(23, 59), tzinfo=tz),
                    duration_minutes=dur,
                    intent=intent,
                ),
            )
            if not disc.options:
                return _finalize_plan(
                    ActionPlan(
                        task_id=task_id,
                        erp_id=erp_id,
                        user_role=role,
                        intent=intent.intent,
                        objective=intent.objective or f"Reschedule {ev_title}",
                        date_range_start=range_start.isoformat(),
                        date_range_end=range_end.isoformat(),
                        clarification_needed=True,
                        clarification_question=f"Could not find a free {dur}-minute slot to move '{ev_title}'. Which date/time do you prefer?",
                        status=PlanStatus.WAITING_FOR_CLARIFICATION,
                        warnings=warnings,
                        context_fingerprint=context.context_fingerprint,
                    )
                )
            new_s = datetime.datetime.fromisoformat(disc.options[0].start_iso)
            new_e = datetime.datetime.fromisoformat(disc.options[0].end_iso)

        upd_params: dict[str, Any] = {
            "calendar_id": ev_cal,
            "event_id": ev_id,
            "summary": ev_title,
            "start_iso": new_s.isoformat(),
            "end_iso": new_e.isoformat(),
            "timezone_str": context.timezone,
        }
        if ev_etag:
            upd_params["expected_etag"] = ev_etag
        upd_act = PlannedAction(
            action_id="reschedule_1",
            action_type=ActionType.UPDATE_CALENDAR_EVENT,
            tool_name=ACTION_TO_TOOL_NAME[ActionType.UPDATE_CALENDAR_EVENT],
            description=f"Reschedule '{ev_title}' to {new_s.strftime('%a %Y-%m-%d %H:%M')}–{new_e.strftime('%H:%M')}",
            input_params=upd_params,
            expected_result=f"Event '{ev_title}' moved to {new_s.isoformat()}",
            preconditions=["google_calendar_write_connected"],
            dependencies=["ctx_timetable", "ctx_calendar"],
            changes_external_state=True,
            requires_confirmation=True,
            reversible=True,
            verification_method="google_event_get",
            status=PlanStatus.WAITING_FOR_CONFIRMATION,
            preview_detail={
                "operation": "modify",
                "title": ev_title,
                "date": new_s.date().isoformat(),
                "start_time": new_s.strftime("%H:%M"),
                "end_time": new_e.strftime("%H:%M"),
                "duration_minutes": dur,
                "calendar_id": ev_cal,
                "conflict_check": "clear" if context.calendar_complete else "timetable_only_calendar_incomplete",
                "reason": "Moved to conflict-free slot",
            },
        )
        return _finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=intent.intent,
                objective=intent.objective or f"Reschedule {ev_title}",
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                required_data_sources=["timetable", "google_calendar"],
                planned_actions=read_ctx_actions + [upd_act],
                conflict_check_required=True,
                conflict_check_passed=context.calendar_complete,
                confirmation_required=True,
                status=PlanStatus.WAITING_FOR_CONFIRMATION,
                warnings=warnings,
                context_fingerprint=context.context_fingerprint,
            )
        )

    # 4. Phase 1 timetable sync / unsync / override mutations wrapped in ActionPlan.
    if intent.intent in (CalendarIntentType.SYNC_TIMETABLE, CalendarIntentType.UNSYNC_TIMETABLE):
        a_type = ActionType.SYNC_TIMETABLE if intent.intent == CalendarIntentType.SYNC_TIMETABLE else ActionType.UNSYNC_TIMETABLE
        act = PlannedAction(
            action_id="sync_op_1",
            action_type=a_type,
            tool_name=ACTION_TO_TOOL_NAME[a_type],
            description="Sync AURA timetable to Google Calendar" if a_type == ActionType.SYNC_TIMETABLE else "Remove AURA timetable events from Google Calendar",
            input_params={},
            expected_result="Timetable events synchronized" if a_type == ActionType.SYNC_TIMETABLE else "AURA timetable events removed",
            preconditions=["google_calendar_write_connected"],
            changes_external_state=True,
            requires_confirmation=True,
            reversible=(a_type == ActionType.SYNC_TIMETABLE),
            verification_method="sync_map_check",
            status=PlanStatus.WAITING_FOR_CONFIRMATION,
        )
        return _finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=intent.intent,
                objective=intent.objective or act.description,
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                required_data_sources=["timetable", "google_calendar"],
                planned_actions=[act],
                conflict_check_required=False,
                conflict_check_passed=True,
                confirmation_required=True,
                status=PlanStatus.WAITING_FOR_CONFIRMATION,
                warnings=warnings,
                context_fingerprint=context.context_fingerprint,
            )
        )

    # UPDATE_TIMETABLE
    edit_params = dict(intent.timetable_edit or {})
    if edit_params.get("kind") not in ("replace", "add", "remove"):
        return _finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=intent.intent,
                objective=intent.objective or "Update timetable",
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                clarification_needed=True,
                clarification_question="Please specify whether you want to add, replace, or remove a class, along with the day and course details.",
                status=PlanStatus.WAITING_FOR_CLARIFICATION,
                warnings=warnings,
                context_fingerprint=context.context_fingerprint,
            )
        )
    tt_act = PlannedAction(
        action_id="tt_edit_1",
        action_type=ActionType.UPDATE_TIMETABLE_OVERRIDE,
        tool_name=ACTION_TO_TOOL_NAME[ActionType.UPDATE_TIMETABLE_OVERRIDE],
        description=f"Update personal timetable ({edit_params.get('kind')})",
        input_params=edit_params,
        expected_result="Timetable override saved",
        changes_external_state=True,
        requires_confirmation=True,
        reversible=True,
        verification_method="effective_timetable_check",
        status=PlanStatus.WAITING_FOR_CONFIRMATION,
    )
    return _finalize_plan(
        ActionPlan(
            task_id=task_id,
            erp_id=erp_id,
            user_role=role,
            intent=intent.intent,
            objective=intent.objective or "Update personal timetable",
            date_range_start=range_start.isoformat(),
            date_range_end=range_end.isoformat(),
            required_data_sources=["timetable"],
            planned_actions=[tt_act],
            conflict_check_required=True,
            conflict_check_passed=True,
            confirmation_required=True,
            status=PlanStatus.WAITING_FOR_CONFIRMATION,
            warnings=warnings,
            context_fingerprint=context.context_fingerprint,
        )
    )


def build_goal_action_plan(
    goal: SchedulingGoal,
    identity: Any,
    context: ContextBundle,
    *,
    remaining_minutes: int,
    session_minutes: Optional[int] = None,
    revision: int = 1,
    task_id: Optional[str] = None,
    range_start: Optional[datetime.datetime] = None,
    range_end: Optional[datetime.datetime] = None,
    extra_actions: Optional[list[PlannedAction]] = None,
    extra_busy: Optional[list[ConflictItem]] = None,
    effective_automation_level: Optional[int] = None,
    reason_summary: str = "",
    affected_existing_events: Optional[list[dict[str, Any]]] = None,
    now_ist: Optional[datetime.datetime] = None,
    force_confirmation: bool = False,
) -> ActionPlan:
    """Build a validated, preference-aware ActionPlan for a SchedulingGoal (Features B, C, D)."""
    erp_id = str(service.field(identity, "erp_id") or "").strip()
    role = str(service.field(identity, "role") or "").strip()
    if not erp_id or goal.erp_id != erp_id:
        raise PlanValidationError("Goal erp_id does not match authenticated user identity.")

    tz = ZoneInfo(context.timezone)
    now_local = (now_ist or datetime.datetime.now(tz)).astimezone(tz)
    tid = task_id or str(uuid.uuid4())
    cal_id = str(context.calendar_preferences.get("calendar_id") or "primary")
    warnings = list(context.calendar_warnings)

    if range_start is None:
        minute_ceil = ((now_local.minute + 14) // 15) * 15
        range_start = now_local.replace(second=0, microsecond=0) + datetime.timedelta(
            minutes=minute_ceil - now_local.minute
        )
        if goal.start_date:
            try:
                sd = datetime.date.fromisoformat(goal.start_date)
                range_start = max(range_start, datetime.datetime.combine(sd, datetime.time.min, tzinfo=tz))
            except ValueError:
                pass
    if range_end is None:
        if goal.deadline_at:
            dl = _parse_iso(goal.deadline_at, tz)
            range_end = dl if dl is not None else range_start + datetime.timedelta(days=7)
        else:
            range_end = range_start + datetime.timedelta(days=7)

    if role != "student":
        return _finalize_plan(
            ActionPlan(
                task_id=tid,
                erp_id=erp_id,
                user_role=role,
                intent=CalendarIntentType.CREATE_GOAL,
                objective=goal.title,
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                revision=revision,
                status=PlanStatus.FAILED,
                warnings=["Only student accounts can schedule calendar goal sessions."],
                goal_id=goal.goal_id,
                goal_revision=revision,
                automation_level=0,
            )
        )

    if range_start >= range_end:
        expl = _build_grounded_explanation(
            "Goal planning window has already passed.",
            extra_unmet=["deadline_passed"],
            affected_existing_events=affected_existing_events,
        )
        return _finalize_plan(
            ActionPlan(
                task_id=tid,
                erp_id=erp_id,
                user_role=role,
                intent=CalendarIntentType.CREATE_GOAL,
                objective=goal.title,
                date_range_start=range_start.isoformat(),
                date_range_end=(range_start + datetime.timedelta(minutes=1)).isoformat(),
                revision=revision,
                status=PlanStatus.FAILED,
                warnings=[*warnings, "Goal planning window has already passed."],
                context_fingerprint=context.context_fingerprint,
                goal_id=goal.goal_id,
                goal_revision=revision,
                automation_level=int(effective_automation_level if effective_automation_level is not None else goal.automation_level),
                explanation=expl,
            )
        )

    eff_level = int(effective_automation_level if effective_automation_level is not None else goal.automation_level)
    needs_confirm = bool(force_confirmation or eff_level < 2)

    read_ctx_actions = [
        PlannedAction(
            action_id="ctx_timetable",
            action_type=ActionType.FETCH_TIMETABLE,
            tool_name=ACTION_TO_TOOL_NAME[ActionType.FETCH_TIMETABLE],
            description="Retrieve effective academic timetable",
            expected_result="Weekly classes resolved",
            status=PlanStatus.COMPLETED if context.timetable_available else PlanStatus.FAILED,
        ),
        PlannedAction(
            action_id="ctx_calendar",
            action_type=ActionType.LIST_CALENDAR_EVENTS,
            tool_name=ACTION_TO_TOOL_NAME[ActionType.LIST_CALENDAR_EVENTS],
            description="Retrieve existing Google Calendar events",
            input_params={"range_start_iso": range_start.isoformat(), "range_end_iso": range_end.isoformat()},
            expected_result="Google Calendar events retrieved",
            status=PlanStatus.COMPLETED if context.calendar_complete else PlanStatus.PENDING,
        ),
    ]

    extra_list = list(extra_actions or [])
    extra_mut_count = sum(1 for a in extra_list if a.action_type in MUTATING_ACTION_TYPES)
    rem_mins = max(0, int(remaining_minutes))

    if rem_mins == 0:
        expl = _build_grounded_explanation(
            reason_summary or f"Goal '{goal.title}' already covers target hours.",
            affected_existing_events=affected_existing_events,
        )
        return _finalize_plan(
            ActionPlan(
                task_id=tid,
                erp_id=erp_id,
                user_role=role,
                intent=CalendarIntentType.CREATE_GOAL,
                objective=goal.title,
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                revision=revision,
                required_data_sources=["timetable", "google_calendar"],
                planned_actions=read_ctx_actions + extra_list,
                conflict_check_required=True,
                conflict_check_passed=context.calendar_complete,
                confirmation_required=bool(extra_mut_count > 0 and needs_confirm),
                status=PlanStatus.WAITING_FOR_CONFIRMATION if (extra_mut_count > 0 and needs_confirm) else PlanStatus.READY,
                warnings=list(dict.fromkeys(warnings)),
                context_fingerprint=context.context_fingerprint,
                goal_id=goal.goal_id,
                goal_revision=revision,
                automation_level=eff_level,
                explanation=expl,
            )
        )

    default_sess = (
        context.scheduling_preferences.preferred_session_minutes
        if context.scheduling_preferences is not None
        else 60
    )
    raw_sess = (
        session_minutes
        or goal.constraints.get("session_minutes")
        or goal.constraints.get("preferred_session_minutes")
        or default_sess
    )
    eff_sess = max(15, min(int(raw_sess), max(15, rem_mins)))
    raw_count = goal.target_sessions or max(1, math.ceil(rem_mins / eff_sess))
    max_new_muts = max(0, MAX_MUTATION_STEPS - extra_mut_count)
    count = min(raw_count, max_new_muts) if max_new_muts > 0 else 0
    if raw_count > count and count > 0:
        warnings.append(
            f"Planned the first {count} session(s) (batch limit {MAX_MUTATION_STEPS}); remaining sessions will schedule incrementally."
        )

    search_req = _build_slot_search_request(
        context,
        range_start=range_start,
        range_end=range_end,
        duration_minutes=eff_sess,
        max_options=max(30, count * 6),
        extra_overrides=dict(goal.constraints or {}),
    )
    disc = find_free_slots(context, search_req, extra_busy=extra_busy)
    chosen = _pick_slots_with_prefs(context, search_req, disc.options, count)

    if len(chosen) < count:
        expl = _build_grounded_explanation(
            reason_summary
            or (
                f"Goal '{goal.title}' needs {count} session(s) ({rem_mins} min) before deadline, "
                f"but only {len(chosen)} conflict-free slot(s) matched constraints."
            ),
            slots=chosen,
            conflicts=disc.conflicts_found,
            extra_unmet=["insufficient_free_time"],
            affected_existing_events=affected_existing_events,
        )
        return _finalize_plan(
            ActionPlan(
                task_id=tid,
                erp_id=erp_id,
                user_role=role,
                intent=CalendarIntentType.CREATE_GOAL,
                objective=goal.title,
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                revision=revision,
                required_data_sources=["timetable", "google_calendar"],
                planned_actions=read_ctx_actions + extra_list,
                conflicts=disc.conflicts_found,
                alternatives=chosen,
                clarification_needed=True,
                clarification_question=(
                    f"Only {len(chosen)} of {count} required {eff_sess}-minute slot(s) fit before the deadline. "
                    "Would you like to extend the deadline or relax daily study limits?"
                ),
                confirmation_required=False,
                status=PlanStatus.WAITING_FOR_CLARIFICATION,
                warnings=list(dict.fromkeys(warnings + disc.warnings)),
                context_fingerprint=context.context_fingerprint,
                goal_id=goal.goal_id,
                goal_revision=revision,
                automation_level=eff_level,
                explanation=expl,
            )
        )

    create_actions: list[PlannedAction] = []
    title_prefix = goal.subject or goal.title
    for idx, opt in enumerate(chosen, start=1):
        label = f"{title_prefix} (Session {idx})" if count > 1 else title_prefix
        create_actions.append(
            _make_create_event_action(
                action_id=f"goal_{goal.goal_id[:8]}_r{revision}_{idx}",
                title=label,
                start_iso=opt.start_iso,
                end_iso=opt.end_iso,
                duration_minutes=opt.duration_minutes,
                calendar_id=cal_id,
                tz_name=context.timezone,
                reason=opt.reason,
                conflict_status="clear" if opt.conflicts_checked_complete else "timetable_only_calendar_incomplete",
                aura_kind="goal_session",
                dependencies=["ctx_timetable", "ctx_calendar"],
                requires_confirmation=needs_confirm,
            )
        )

    summary_text = reason_summary or (
        f"Scheduled {len(create_actions)} {eff_sess}-minute session(s) for goal '{goal.title}'."
    )
    expl = _build_grounded_explanation(
        summary_text,
        slots=chosen,
        affected_existing_events=affected_existing_events,
    )
    return _finalize_plan(
        ActionPlan(
            task_id=tid,
            erp_id=erp_id,
            user_role=role,
            intent=CalendarIntentType.CREATE_GOAL,
            objective=goal.title,
            date_range_start=range_start.isoformat(),
            date_range_end=range_end.isoformat(),
            revision=revision,
            required_data_sources=["timetable", "google_calendar"],
            planned_actions=read_ctx_actions + extra_list + create_actions,
            conflict_check_required=True,
            conflict_check_passed=context.calendar_complete,
            alternatives=disc.options,
            confirmation_required=needs_confirm,
            status=PlanStatus.WAITING_FOR_CONFIRMATION if needs_confirm else PlanStatus.READY,
            warnings=list(dict.fromkeys(warnings + disc.warnings)),
            context_fingerprint=context.context_fingerprint,
            goal_id=goal.goal_id,
            goal_revision=revision,
            automation_level=eff_level,
            explanation=expl,
        )
    )
