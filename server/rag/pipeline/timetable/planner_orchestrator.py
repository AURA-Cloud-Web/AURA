"""Orchestrator for AURA Phase 2 multi-step calendar & timetable planning turns.

Coordinates intent extraction, fresh context retrieval, validated plan
compilation, SQLite/PostgreSQL task persistence, SSE phase progress emissions,
confirmation/cancel/modify/alternatives card decisions, and verified execution.
"""

from __future__ import annotations

import datetime
from enum import Enum
import logging
import re
import threading
import time
from typing import Any, Callable, Optional
import uuid
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from ..google_calendar import calendar_sync_enabled, token_vault
from ..intent_planning.graph import TIMETABLE_SETUP_ANSWER
from . import (
    context_retriever,
    goal_engine,
    goal_store,
    intent_extractor,
    plan_builder,
    plan_executor,
    preference_service,
    service,
    task_store,
)
from .goal_schemas import (
    CreateGoalRequest,
    ExplanationMetadata,
    GoalRevisionRecord,
    GoalStatus,
    SchedulingGoal,
    SchedulingPreferences,
    SchedulingPreferencesUpdate,
    UpdateGoalRequest,
)
from .goal_store import (
    GoalExpiredError,
    GoalLimitExceededError,
    GoalNotFoundError,
    GoalRevisionMismatchError,
    GoalStateError,
)
from .preference_service import AutomationPolicyError
from .planning_schemas import (
    ActionPlan,
    ActionType,
    BookingDraft,
    CalendarIntentType,
    CalendarPhaseState,
    ExtractedIntent,
    FreeSlotOption,
    MUTATING_ACTION_TYPES,
    PlanExecutionResult,
    PlanStatus,
    PlannedAction,
    TaskRecord,
)
from .task_store import (
    TaskExpiredError,
    TaskNotFoundError,
    TaskRevisionMismatchError,
    TaskStateError,
)

logger = logging.getLogger(__name__)

_IST = ZoneInfo("Asia/Kolkata")

_CALENDAR_WRITE_INTENTS: frozenset[CalendarIntentType] = frozenset({
    CalendarIntentType.CREATE_STUDY_PLAN,
    CalendarIntentType.SCHEDULE_STUDY_SESSION,
    CalendarIntentType.MULTI_STEP_SCHEDULING,
    CalendarIntentType.RESCHEDULE_EVENT,
    CalendarIntentType.CANCEL_EVENT,
    CalendarIntentType.CREATE_REMINDER,
    CalendarIntentType.SYNC_TIMETABLE,
    CalendarIntentType.UNSYNC_TIMETABLE,
})

_TIMETABLE_MUTATING_ACTIONS: frozenset[ActionType] = frozenset({
    ActionType.UPDATE_TIMETABLE_OVERRIDE,
    ActionType.UNDO_TIMETABLE_OVERRIDE,
    ActionType.SAVE_ELECTIVES,
    ActionType.SET_COHORT,
    ActionType.SYNC_TIMETABLE,
    ActionType.UNSYNC_TIMETABLE,
})

_CALENDAR_MUTATING_ACTIONS: frozenset[ActionType] = frozenset({
    ActionType.CREATE_CALENDAR_EVENT,
    ActionType.UPDATE_CALENDAR_EVENT,
    ActionType.DELETE_CALENDAR_EVENT,
    ActionType.CREATE_REMINDER_EVENT,
    ActionType.SYNC_TIMETABLE,
    ActionType.UNSYNC_TIMETABLE,
})

_PENDING_TASK_STATUSES: frozenset[PlanStatus] = frozenset({
    PlanStatus.PENDING,
    PlanStatus.READY,
    PlanStatus.WAITING_FOR_CLARIFICATION,
    PlanStatus.WAITING_FOR_CONFIRMATION,
})

_PHASE4_INTENTS: frozenset[CalendarIntentType] = frozenset({
    CalendarIntentType.BOOK_APPOINTMENT,
    CalendarIntentType.FIND_FACULTY_AVAILABILITY,
    CalendarIntentType.SCHEDULE_GROUP_MEETING,
    CalendarIntentType.FIND_COMMON_SLOTS,
    CalendarIntentType.MANAGE_APPOINTMENT,
    CalendarIntentType.MANAGE_FACULTY_AVAILABILITY,
    CalendarIntentType.LIST_SHARED_EVENTS,
    CalendarIntentType.CREATE_SHARED_EVENT,
})

_PHASE4_FACULTY_ALLOWED_INTENTS: frozenset[CalendarIntentType] = _PHASE4_INTENTS

_PHASE_STATE_TO_FRONTEND: dict[str, str] = {
    CalendarPhaseState.PLANNING.value: "planning",
    CalendarPhaseState.RETRIEVING_CONTEXT.value: "retrieving_context",
    CalendarPhaseState.CHECKING_CONFLICTS.value: "checking_conflicts",
    CalendarPhaseState.PLAN_READY.value: "plan_ready",
    CalendarPhaseState.WAITING_FOR_CLARIFICATION.value: "waiting_for_clarification",
    CalendarPhaseState.WAITING_FOR_CONFIRMATION.value: "waiting_for_confirmation",
    CalendarPhaseState.EXECUTING.value: "executing",
    CalendarPhaseState.VERIFYING.value: "verifying",
    CalendarPhaseState.COMPLETED.value: "completed",
    CalendarPhaseState.PARTIALLY_COMPLETED.value: "partially_completed",
    CalendarPhaseState.FAILED.value: "failed",
    CalendarPhaseState.CANCELLED.value: "cancelled",
    CalendarPhaseState.GOAL_CREATED.value: "goal_created",
    CalendarPhaseState.EVALUATING.value: "evaluating",
    CalendarPhaseState.RECOMMENDATION_READY.value: "recommendation_ready",
    CalendarPhaseState.REPLANNING.value: "replanning",
    CalendarPhaseState.PARTIAL_FAILURE.value: "partial_failure",
    CalendarPhaseState.GOAL_PROGRESS_UPDATED.value: "goal_progress_updated",
    CalendarPhaseState.APPROVAL_REQUIRED.value: "approval_required",
    CalendarPhaseState.ACTION_COMPLETED.value: "action_completed",
    CalendarPhaseState.VERIFICATION_COMPLETED.value: "verification_completed",
    CalendarPhaseState.WARNING.value: "warning",
    CalendarPhaseState.BOOKING_PROPOSED.value: "booking_proposed",
    CalendarPhaseState.CHECKING_AVAILABILITY.value: "checking_availability",
    CalendarPhaseState.BOOKING_CONFIRMED.value: "booking_confirmed",
    CalendarPhaseState.BOOKING_RESCHEDULED.value: "booking_rescheduled",
    CalendarPhaseState.BOOKING_CANCELLED.value: "booking_cancelled",
    CalendarPhaseState.FINDING_COMMON_SLOTS.value: "finding_common_slots",
}

_PLAN_STATUS_TO_FRONTEND: dict[PlanStatus, str] = {
    PlanStatus.PENDING: "plan_ready",
    PlanStatus.READY: "plan_ready",
    PlanStatus.WAITING_FOR_CLARIFICATION: "waiting_for_clarification",
    PlanStatus.WAITING_FOR_CONFIRMATION: "waiting_for_confirmation",
    PlanStatus.RUNNING: "executing",
    PlanStatus.COMPLETED: "completed",
    PlanStatus.PARTIAL: "partially_completed",
    PlanStatus.FAILED: "failed",
    PlanStatus.CANCELLED: "cancelled",
    PlanStatus.SKIPPED: "completed",
}


_TIMETABLE_UNSYNC_RE = re.compile(
    r"\b(?:unsync|synced|timetable|time\s*table|classes|class\s+schedule|aura)\b",
    re.IGNORECASE,
)
_BULK_DELETE_RE = re.compile(
    r"\b(?:delete|clear|wipe|erase|remove)\s+(?:all|every(?:thing)?|my\s+entire)\b"
    r".{0,40}\b(?:events?|meetings?|appointments?|calendar)\b",
    re.IGNORECASE,
)
_EXPLICIT_CONFIRM_PHRASE_RE = re.compile(
    r"^\s*(?:yes|yep|yeah|yup|ok(?:ay)?|sure)?[\s,]*(?:confirm(?:ed)?|proceed|"
    r"go\s+ahead|approve|apply(?:\s+it)?|do\s+it)\s*[.!?]*\s*$",
    re.IGNORECASE,
)


def _enum_str(val: Any) -> str:
    if isinstance(val, Enum):
        return str(val.value)
    return str(val or "")


def normalize_phase(phase_or_status: CalendarPhaseState | PlanStatus | str) -> str:
    """Normalize internal Phase/PlanStatus values to frontend lowercase snake_case."""
    if isinstance(phase_or_status, PlanStatus):
        return _PLAN_STATUS_TO_FRONTEND.get(phase_or_status, "failed")
    if isinstance(phase_or_status, Enum):
        raw = str(phase_or_status.value)
    else:
        raw = str(phase_or_status)
    if raw in _PHASE_STATE_TO_FRONTEND:
        return _PHASE_STATE_TO_FRONTEND[raw]
    try:
        return _PLAN_STATUS_TO_FRONTEND[PlanStatus(raw)]
    except ValueError:
        pass
    normalized = raw.strip().lower().replace(" ", "_")
    return normalized or "planning"


def _emit_status(
    callback: Optional[Callable[[dict[str, Any]], None]],
    phase: CalendarPhaseState | PlanStatus | str,
    label: str,
    task_id: Optional[str] = None,
    plan_revision: Optional[int] = None,
    goal_id: Optional[str] = None,
) -> None:
    if not callback:
        return
    try:
        payload: dict[str, Any] = {
            "type": "calendar-status",
            "phase": normalize_phase(phase),
            "label": str(label),
            "task_id": task_id,
            "plan_revision": plan_revision,
        }
        if goal_id is not None:
            payload["goal_id"] = goal_id
        callback(payload)
    except Exception:
        logger.debug("calendar-status callback failed", exc_info=True)


def _wrap_executor_status_callback(
    callback: Optional[Callable[[dict[str, Any]], None]],
) -> Optional[Callable[[dict[str, Any]], None]]:
    if not callback:
        return None

    def _wrapped(event: dict[str, Any]) -> None:
        raw_phase = event.get("phase") or "executing"
        _emit_status(
            callback,
            raw_phase,
            str(event.get("label") or ""),
            task_id=event.get("task_id"),
            plan_revision=event.get("plan_revision"),
        )

    return _wrapped


def _safe_parse_iso(value: Any) -> Optional[datetime.datetime]:
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _identity_role_and_erp(identity: Any) -> tuple[str, str]:
    erp_id = str(service.field(identity, "erp_id") or "").strip()
    role = str(service.field(identity, "role") or "").strip() or "guest"
    return role, erp_id


def _now_ist() -> datetime.datetime:
    return datetime.datetime.now(_IST)


def _infer_missing_fields(plan: ActionPlan) -> list[str]:
    q = (plan.clarification_question or "").lower()
    fields: list[str] = []
    if any(tok in q for tok in ("subject", "title", "what the reminder")):
        fields.append("subject")
    if "duration" in q or "how long" in q:
        fields.append("duration")
    if any(tok in q for tok in ("date", "exam", "how many sessions", "widen")):
        fields.append("schedule")
    if any(tok in q for tok in ("which exact event", "matching event", "target")):
        fields.append("target_event")
    if not fields and plan.alternatives:
        fields.append("slot_choice")
    return fields


def _check_calendar_write_link(erp_id: str) -> tuple[bool, Optional[str]]:
    """Verify live Google Calendar link + write scope for `erp_id`."""
    try:
        linked = bool(token_vault.is_linked(erp_id))
        if not linked:
            return False, "Connect your Google Calendar first to create or modify calendar events."
        if not token_vault.has_write_scope(erp_id):
            return False, (
                "Google Calendar write permission is required. Please reconnect your Google Calendar "
                "with event editing enabled."
            )
        return True, None
    except token_vault.CalendarVaultError as exc:
        return False, f"Could not verify Google Calendar credentials ({exc}). Reconnect your Google Calendar."
    except Exception:
        logger.debug("Calendar write link check failed for %s", erp_id, exc_info=True)
        return False, "Could not verify your Google Calendar connection. Please reconnect first."


def _connect_required_payload(message: str) -> dict[str, Any]:
    return {
        "type": "connect_required",
        "provider": "google_calendar",
        "connect_path": "/settings/calendar",
        "reason": "calendar_plan",
        "message": message,
    }


def _extract_outcome_map(
    task: TaskRecord,
    execution: Optional[PlanExecutionResult] = None,
) -> dict[str, dict[str, Any]]:
    if execution is not None:
        return {o.action_id: o.model_dump() for o in execution.action_outcomes}
    out: dict[str, dict[str, Any]] = {}
    for item in task.execution_results or []:
        if isinstance(item, dict) and item.get("action_id"):
            out[str(item["action_id"])] = item
    return out


def _serialize_verification_summary(
    plan: ActionPlan,
    outcome_map: dict[str, dict[str, Any]],
    execution: Optional[PlanExecutionResult],
) -> Optional[dict[str, Any]]:
    if execution is None and not outcome_map:
        return None
    if execution is not None:
        outcomes = [o.model_dump() for o in execution.action_outcomes]
    else:
        outcomes = list(outcome_map.values())

    mut_types = {a.value for a in MUTATING_ACTION_TYPES}
    mut_outcomes = [o for o in outcomes if _enum_str(o.get("action_type")) in mut_types]
    pool = mut_outcomes if mut_outcomes else outcomes
    total = len(pool)
    verified_count = sum(
        1
        for o in pool
        if _enum_str(o.get("status")) == PlanStatus.COMPLETED.value
        and isinstance(o.get("verification"), dict)
        and o["verification"].get("verified") is True
    )
    notes: list[str] = []
    for o in pool:
        ver = o.get("verification") if isinstance(o.get("verification"), dict) else {}
        for disc in ver.get("discrepancies") or []:
            notes.append(str(disc))
        if o.get("error"):
            notes.append(str(o["error"]))
    complete = total > 0 and verified_count == total and all(
        _enum_str(o.get("status")) == PlanStatus.COMPLETED.value for o in pool
    )
    if complete and not notes:
        notes.append(
            "Verified against authoritative calendar/timetable state."
            if mut_outcomes
            else "All read-only checks verified."
        )
    elif not mut_outcomes and not notes and not plan.planned_actions:
        return None
    return {
        "verified_count": verified_count,
        "total_count": total,
        "notes": list(dict.fromkeys(notes)),
        "complete": complete,
    }


def _serialize_booking_participant(p: Any) -> dict[str, Any]:
    if isinstance(p, dict):
        erp_id = p.get("erp_id") or p.get("participant_erp_id")
        disp = p.get("display_name") or p.get("full_name") or p.get("name") or erp_id
        email = p.get("email") or p.get("participant_email")
        role = p.get("role") or p.get("participant_role")
        req = p.get("required") if "required" in p else p.get("is_required")
        rsvp = p.get("rsvp_status")
        avail = p.get("availability_state")
    else:
        erp_id = getattr(p, "participant_erp_id", None) or getattr(p, "erp_id", None)
        disp = (
            getattr(p, "display_name", None)
            or getattr(p, "full_name", None)
            or getattr(p, "name", None)
            or erp_id
        )
        email = getattr(p, "participant_email", None) or getattr(p, "email", None)
        p_role = getattr(p, "participant_role", None) or getattr(p, "role", None)
        role = "faculty" if p_role == "host" else ("student" if p_role == "required" else p_role)
        req = getattr(p, "is_required", None)
        rsvp = getattr(p, "rsvp_status", None)
        avail = getattr(p, "availability_state", None)
    out: dict[str, Any] = {
        "erp_id": erp_id,
        "name": disp,
        "display_name": disp,
        "full_name": disp,
        "email": email,
        "role": role,
        "required": bool(req) if req is not None else None,
        "rsvp_status": rsvp,
    }
    if avail is not None:
        out["availability_state"] = avail
    return out


def _to_ist(dt: Optional[datetime.datetime]) -> Optional[datetime.datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=_IST) if dt.tzinfo is None else dt.astimezone(_IST)


def _booking_span_fields(start_at: Any, end_at: Any) -> dict[str, Any]:
    st_dt = _to_ist(_safe_parse_iso(start_at))
    en_dt = _to_ist(_safe_parse_iso(end_at))
    if st_dt is None:
        return {}
    st_l = st_dt
    en_l = en_dt
    out: dict[str, Any] = {"date": st_l.date().isoformat()}
    if en_l is not None and en_l >= st_l:
        out["time"] = f"{st_l.strftime('%H:%M')}–{en_l.strftime('%H:%M')}"
        out["duration_minutes"] = max(5, int((en_l - st_l).total_seconds() // 60))
    else:
        out["time"] = st_l.strftime("%H:%M")
    return out


def serialize_calendar_plan(
    task: TaskRecord,
    execution: Optional[PlanExecutionResult] = None,
    *,
    extra_warnings: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Serialize a `TaskRecord` (+ optional `PlanExecutionResult`) to the frontend `calendar_plan` payload."""
    plan = task.current_plan
    outcome_map = _extract_outcome_map(task, execution)

    if execution is not None:
        phase = normalize_phase(execution.overall_status)
    elif task.status == PlanStatus.READY and not plan.confirmation_required:
        phase = "completed"
    else:
        phase = normalize_phase(task.status)

    plan_items: list[dict[str, Any]] = []
    for action in plan.planned_actions:
        detail = dict(action.preview_detail or {})
        is_mutating = action.action_type in MUTATING_ACTION_TYPES
        if not detail and not is_mutating:
            continue

        params = action.input_params or {}
        st_dt = _safe_parse_iso(params.get("start_iso"))
        en_dt = _safe_parse_iso(params.get("end_iso"))

        date_str = str(detail.get("date") or (st_dt.date().isoformat() if st_dt else ""))
        start_str = str(detail.get("start_time") or (st_dt.strftime("%H:%M") if st_dt else ""))
        end_str = str(detail.get("end_time") or (en_dt.strftime("%H:%M") if en_dt else ""))

        raw_dur = detail.get("duration_minutes")
        if raw_dur is None and st_dt is not None and en_dt is not None:
            raw_dur = max(0, int((en_dt - st_dt).total_seconds() // 60))
        duration_min = int(raw_dur or 0)

        title = str(
            detail.get("title")
            or params.get("summary")
            or action.description
            or action.action_type.value
        )
        conflict_status = str(
            detail.get("conflict_check")
            or detail.get("conflict_status")
            or ("clear" if plan.conflict_check_passed else "check_incomplete")
        )
        cal_id = str(detail.get("calendar_id") or params.get("calendar_id") or "primary")
        reason = detail.get("reason")

        outcome = outcome_map.get(action.action_id)
        item: dict[str, Any] = {
            "action_id": action.action_id,
            "action_type": action.action_type.value,
            "title": title,
            "date": date_str,
            "start_time": start_str,
            "end_time": end_str,
            "duration_minutes": duration_min,
            "calendar_id": cal_id,
            "conflict_status": conflict_status,
            "reason": str(reason) if reason else None,
        }
        if outcome is not None:
            out_status = _enum_str(outcome.get("status"))
            item["status"] = out_status.lower() if out_status else None
            ver = outcome.get("verification")
            if isinstance(ver, dict) and "verified" in ver:
                item["verified"] = bool(ver["verified"])
                obs = ver.get("observed_state") if isinstance(ver.get("observed_state"), dict) else {}
            else:
                obs = {}
            res = outcome.get("result") if isinstance(outcome.get("result"), dict) else {}
            html_link = res.get("html_link") or res.get("htmlLink") or obs.get("html_link") or obs.get("htmlLink")
            if html_link:
                item["html_link"] = str(html_link)
            if outcome.get("error"):
                item["error"] = str(outcome["error"])
        plan_items.append(item)

    alternatives: list[dict[str, Any]] = []
    for idx, alt in enumerate(plan.alternatives):
        st_dt = _safe_parse_iso(alt.start_iso)
        en_dt = _safe_parse_iso(alt.end_iso)
        alternatives.append({
            "slot_index": idx,
            "date": alt.date,
            "start_time": st_dt.strftime("%H:%M") if st_dt else alt.start_iso,
            "end_time": en_dt.strftime("%H:%M") if en_dt else alt.end_iso,
            "duration_minutes": int(alt.duration_minutes),
            "reason": alt.reason,
            "score": float(alt.score),
        })

    clarification = None
    if plan.clarification_needed or task.status == PlanStatus.WAITING_FOR_CLARIFICATION:
        clarification = {
            "missing_fields": _infer_missing_fields(plan),
            "prompt": str(
                plan.clarification_question
                or "Please provide the missing details so I can prepare your plan."
            ),
        }

    warnings = list(dict.fromkeys([
        *(plan.warnings or []),
        *(execution.warnings if execution else []),
        *(extra_warnings or []),
    ]))
    if plan.intent == CalendarIntentType.CHECK_CONFLICTS and plan.conflicts:
        for conflict in plan.conflicts[:6]:
            c_st = _safe_parse_iso(conflict.start_iso)
            c_en = _safe_parse_iso(conflict.end_iso)
            span = (
                f"{c_st.strftime('%Y-%m-%d %H:%M')}–{c_en.strftime('%H:%M')}"
                if c_st and c_en
                else f"{conflict.start_iso}–{conflict.end_iso}"
            )
            msg = f"Conflict ({conflict.source}): {conflict.title} ({span})"
            if msg not in warnings:
                warnings.append(msg)

    verification_summary = _serialize_verification_summary(plan, outcome_map, execution)

    if plan.goal_id and phase == "waiting_for_confirmation":
        phase = "approval_required"

    goal_progress_payload: Optional[dict[str, Any]] = None
    if plan.goal_id:
        try:
            g = goal_store.get_goal(plan.goal_id, plan.erp_id)
            if g is not None:
                goal_progress_payload = {
                    "goal_id": g.goal_id,
                    "title": g.title,
                    "status": g.status.value,
                    "completed_minutes": g.completed_minutes,
                    "scheduled_minutes": g.scheduled_minutes,
                    "target_minutes": g.target_minutes,
                    "remaining_minutes": max(0, g.target_minutes - g.completed_minutes),
                }
        except Exception:
            goal_progress_payload = None

    explanation_payload = serialize_explanation(plan.explanation) if plan.explanation is not None else None
    recommendations_payload = (
        [_serialize_recommendation(r) for r in plan.recommendations]
        if plan.recommendations
        else ([] if plan.intent == CalendarIntentType.OPTIMIZE_SCHEDULE else None)
    )

    payload: dict[str, Any] = {
        "type": "calendar_plan",
        "task_id": task.task_id,
        "plan_revision": task.current_revision,
        "plan_hash": task.plan_hash,
        "phase": phase,
        "objective": plan.objective,
        "plan_items": plan_items,
        "affected_count": int(plan.affected_count or len(plan_items)),
        "alternatives": alternatives,
        "clarification": clarification,
        "verification_summary": verification_summary,
        "warnings": warnings,
    }
    if plan.booking_draft is not None:
        bd = plan.booking_draft
        payload.update({
            "event_title": bd.title or plan.objective,
            "booking_id": bd.booking_id,
            "booking_revision": bd.booking_revision,
            "booking_type": bd.booking_type,
            "faculty_name": bd.faculty_name or bd.host_name,
            "host_erp_id": bd.host_erp_id,
            "participants": [_serialize_booking_participant(p) for p in bd.participants],
            "location": bd.location,
            "meeting_link": bd.meeting_link,
            "availability_summary": bd.availability_summary,
            **_booking_span_fields(bd.start_at, bd.end_at),
        })
        if bd.duration_minutes and "duration_minutes" not in payload:
            payload["duration_minutes"] = bd.duration_minutes
    if execution is not None:
        for out in execution.action_outcomes:
            res = out.result if isinstance(out.result, dict) else {}
            if res.get("booking_id"):
                payload["booking_id"] = res["booking_id"]
            if res.get("booking_revision") is not None:
                payload["booking_revision"] = res["booking_revision"]
            if res.get("meeting_link"):
                payload["meeting_link"] = res["meeting_link"]
            b_obj = res.get("booking") if isinstance(res.get("booking"), dict) else None
            if b_obj:
                if b_obj.get("title"):
                    payload["event_title"] = b_obj["title"]
                if b_obj.get("status"):
                    b_st = str(b_obj["status"]).lower()
                    payload["booking_status"] = b_st
                    payload["status"] = b_st
                if b_obj.get("location"):
                    payload["location"] = b_obj["location"]
                if b_obj.get("participants"):
                    payload["participants"] = [
                        _serialize_booking_participant(p) for p in b_obj["participants"]
                    ]
                b_meta = b_obj.get("metadata") if isinstance(b_obj.get("metadata"), dict) else {}
                cal_link = b_meta.get("google_html_link") or b_meta.get("html_link")
                if not cal_link and b_obj.get("google_event_id"):
                    cal_link = f"https://calendar.google.com/calendar/event?eid={b_obj['google_event_id']}"
                if cal_link:
                    payload["calendar_link"] = cal_link
                payload.update(_booking_span_fields(b_obj.get("start_at"), b_obj.get("end_at")))
                if not payload.get("faculty_name"):
                    h_id = b_obj.get("host_erp_id")
                    h_name = b_meta.get("host_name") or next(
                        (
                            p.get("display_name") or p.get("full_name") or p.get("name")
                            for p in (b_obj.get("participants") or [])
                            if isinstance(p, dict)
                            and (p.get("participant_erp_id") == h_id or p.get("erp_id") == h_id)
                            and (p.get("display_name") or p.get("full_name") or p.get("name"))
                        ),
                        None,
                    )
                    if h_name:
                        payload["faculty_name"] = h_name
    if plan.goal_id:
        payload["goal_id"] = plan.goal_id
    if plan.goal_revision is not None:
        payload["goal_revision"] = plan.goal_revision
    if plan.automation_level is not None:
        payload["automation_level"] = plan.automation_level
    if goal_progress_payload is not None:
        payload["goal_progress"] = goal_progress_payload
    if explanation_payload is not None:
        payload["explanation"] = explanation_payload
    if recommendations_payload is not None:
        payload["recommendations"] = recommendations_payload
    return payload


def _appointment_host_name(appt: Any) -> Optional[str]:
    meta = getattr(appt, "metadata", None) or {}
    if isinstance(meta, dict) and meta.get("host_name"):
        return str(meta["host_name"])
    host_id = getattr(appt, "host_erp_id", None)
    for p in getattr(appt, "participants", None) or []:
        if getattr(p, "participant_erp_id", None) == host_id and getattr(p, "display_name", None):
            return str(p.display_name)
    return host_id


def _format_plan_answer(
    task: TaskRecord,
    context: Any = None,
    execution: Optional[PlanExecutionResult] = None,
) -> str:
    plan = task.current_plan

    if execution is not None:
        has_muts = any(a.action_type in MUTATING_ACTION_TYPES for a in plan.planned_actions)
        if has_muts:
            return execution.summary

    if plan.status == PlanStatus.CANCELLED or task.status == PlanStatus.CANCELLED:
        return f"Cancelled the plan: {plan.objective}. No changes were applied."

    if plan.clarification_needed or task.status == PlanStatus.WAITING_FOR_CLARIFICATION:
        msg = plan.clarification_question or "Please share more details so I can finalize the plan."
        if plan.alternatives:
            lines = [msg, "", "Available conflict-free options:"]
            for idx, alt in enumerate(plan.alternatives[:5], start=1):
                st = _safe_parse_iso(alt.start_iso)
                en = _safe_parse_iso(alt.end_iso)
                t_label = f"{st.strftime('%H:%M')}–{en.strftime('%H:%M')}" if st and en else alt.start_iso
                lines.append(f"{idx}. {alt.date} {t_label} ({alt.duration_minutes} min) — {alt.reason}")
            return "\n".join(lines)
        return msg

    if (
        plan.intent
        in (
            CalendarIntentType.FIND_FREE_TIME,
            CalendarIntentType.CREATE_STUDY_PLAN,
            CalendarIntentType.SCHEDULE_STUDY_SESSION,
            CalendarIntentType.MULTI_STEP_SCHEDULING,
        )
        and (
            (not plan.confirmation_required and plan.status == PlanStatus.READY)
            or (
                execution is not None
                and not any(a.action_type in MUTATING_ACTION_TYPES for a in plan.planned_actions)
            )
        )
    ):
        if not plan.alternatives:
            note = f" Note: {plan.warnings[0]}" if plan.warnings else ""
            return f"I couldn't find any free slots matching your criteria in that date range.{note}"
        cal_note = ""
        if plan.warnings:
            cal_note = f"\n\nNote: {plan.warnings[0]}"
        header = (
            f"Found {len(plan.alternatives)} conflict-free slot(s) for '{plan.objective}':"
            if plan.intent == CalendarIntentType.FIND_FREE_TIME
            else f"Drafted {len(plan.alternatives)} study slot(s) for '{plan.objective}' (read-only, nothing added to Google Calendar):"
        )
        lines = [header]
        for idx, alt in enumerate(plan.alternatives[:8], start=1):
            st = _safe_parse_iso(alt.start_iso)
            en = _safe_parse_iso(alt.end_iso)
            t_label = f"{st.strftime('%H:%M')}–{en.strftime('%H:%M')}" if st and en else alt.start_iso
            lines.append(f"{idx}. {alt.date} {t_label} ({alt.duration_minutes} min) — {alt.reason}")
        return "\n".join(lines) + cal_note

    if plan.intent == CalendarIntentType.CHECK_CONFLICTS:
        if plan.conflicts:
            lines = [f"Found {len(plan.conflicts)} potential conflict(s):"]
            for c in plan.conflicts[:6]:
                c_st = _safe_parse_iso(c.start_iso)
                c_en = _safe_parse_iso(c.end_iso)
                span = f"{c_st.strftime('%Y-%m-%d %H:%M')}–{c_en.strftime('%H:%M')}" if c_st and c_en else c.start_iso
                lines.append(f"- {c.title} ({span}, source: {c.source})")
            if plan.warnings:
                lines.append(f"\nNote: {plan.warnings[0]}")
            return "\n".join(lines)
        cal_note = f" ({plan.warnings[0]})" if plan.warnings else ""
        return f"No conflicts found in the checked schedule window.{cal_note}"

    if plan.status == PlanStatus.WAITING_FOR_CONFIRMATION:
        muts = [a for a in plan.planned_actions if a.action_type in MUTATING_ACTION_TYPES]
        lines = [f"Prepared plan: {plan.objective} ({len(muts)} action(s) ready for confirmation):"]
        for idx, act in enumerate(muts, start=1):
            lines.append(f"{idx}. {act.description}")
        if plan.warnings:
            lines.append(f"\nNote: {plan.warnings[0]}")
        lines.append("\nPlease confirm to apply these changes, or ask to modify or view alternatives.")
        return "\n".join(lines)

    if plan.status == PlanStatus.FAILED:
        return plan.warnings[0] if plan.warnings else "I could not complete that calendar request."

    return plan.objective or "Calendar plan processed."


def _needs_google_calendar_write(intent: ExtractedIntent, role: str) -> bool:
    if role != "student":
        return False
    if intent.intent in (
        CalendarIntentType.CREATE_STUDY_PLAN,
        CalendarIntentType.SCHEDULE_STUDY_SESSION,
        CalendarIntentType.MULTI_STEP_SCHEDULING,
    ):
        return intent.save_to_google_calendar is not False
    return intent.intent in (
        CalendarIntentType.RESCHEDULE_EVENT,
        CalendarIntentType.CANCEL_EVENT,
        CalendarIntentType.CREATE_REMINDER,
        CalendarIntentType.SYNC_TIMETABLE,
        CalendarIntentType.UNSYNC_TIMETABLE,
    )


def _action_requires_google_write(plan: ActionPlan) -> bool:
    return any(a.action_type in _CALENDAR_MUTATING_ACTIONS for a in plan.planned_actions)


def _retrieve_context_for_bounds(
    identity: Any,
    start_dt: datetime.datetime,
    end_dt: datetime.datetime,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
    task_id: Optional[str] = None,
    plan_revision: Optional[int] = None,
):
    _emit_status(
        status_callback,
        CalendarPhaseState.RETRIEVING_CONTEXT,
        "Retrieving timetable and calendar context",
        task_id=task_id,
        plan_revision=plan_revision,
    )
    ctx = context_retriever.retrieve_planning_context(
        identity,
        start_dt,
        end_dt,
        include_calendar=True,
        allow_db_errors=True,
    )
    _emit_status(
        status_callback,
        CalendarPhaseState.CHECKING_CONFLICTS,
        "Checking timetable and calendar conflicts",
        task_id=task_id,
        plan_revision=plan_revision,
    )
    return ctx


def _handle_confirm(
    task: TaskRecord,
    identity: Any,
    *,
    expected_revision: Optional[int] = None,
    expected_plan_hash: Optional[str] = None,
    expected_thread: Optional[str] = None,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
) -> dict[str, Any]:
    role, erp_id = _identity_role_and_erp(identity)
    plan = task.current_plan
    has_muts = any(a.action_type in MUTATING_ACTION_TYPES for a in plan.planned_actions)

    if role == "faculty" and has_muts and plan.intent not in _PHASE4_FACULTY_ALLOWED_INTENTS:
        return {
            "answer": "Faculty accounts are restricted to read-only calendar operations.",
            "sources": [],
            "is_personal_data": True,
            "action_required": serialize_calendar_plan(task),
            "timetable_changed": False,
        }

    exp_dt = task_store._parse_dt(task.expires_at)
    if exp_dt is not None and exp_dt <= datetime.datetime.now(datetime.timezone.utc):
        raise TaskExpiredError("This plan has expired. Please create a fresh plan.")

    if task.status == PlanStatus.WAITING_FOR_CLARIFICATION:
        raise TaskStateError(
            "This plan is waiting for your clarification or slot choice before it can be confirmed."
        )

    if expected_revision is not None and expected_revision != task.current_revision:
        raise TaskRevisionMismatchError(
            "The plan changed after this card was shown; please review the latest revision before confirming."
        )
    if expected_plan_hash is not None and expected_plan_hash != task.plan_hash:
        raise TaskRevisionMismatchError(
            "The plan hash changed after this card was shown; please review the latest revision before confirming."
        )

    target_rev = expected_revision if expected_revision is not None else task.current_revision
    target_hash = expected_plan_hash if expected_plan_hash is not None else task.plan_hash

    # A legacy client can retry the exact completed revision after losing the
    # response. Return its durable result without running the executor again.
    # Bound handoffs retain their stricter one-time confirmation authorization.
    if (
        expected_thread is None
        and expected_revision is not None
        and task.status == PlanStatus.COMPLETED
        and task.confirmation_status == "CONFIRMED"
        and task.confirmed_revision == target_rev
        and task.confirmed_plan_hash == target_hash
    ):
        _emit_status(status_callback, CalendarPhaseState.COMPLETED, "Plan was already completed",
                     task.task_id, task.current_revision)
        return {
            "answer": "This calendar plan was already completed. No additional changes were applied.",
            "sources": [],
            "is_personal_data": True,
            "action_required": serialize_calendar_plan(task),
            "timetable_changed": False,
        }

    if _action_requires_google_write(plan):
        if not calendar_sync_enabled():
            msg = "Google Calendar sync is disabled in this environment."
            return {
                "answer": msg,
                "sources": [],
                "is_personal_data": True,
                "action_required": serialize_calendar_plan(task, extra_warnings=[msg]),
                "timetable_changed": False,
            }
        linked_ok, link_msg = _check_calendar_write_link(erp_id)
        if not linked_ok:
            return {
                "answer": link_msg or "Connect your Google Calendar first.",
                "sources": [],
                "is_personal_data": True,
                "action_required": _connect_required_payload(
                    link_msg or "Connect Google Calendar with write permission to apply changes."
                ),
                "timetable_changed": False,
            }

    confirmed_task = task_store.confirm_task_revision(
        task.task_id,
        erp_id,
        expected_revision=target_rev,
        expected_plan_hash=target_hash,
        **({"expected_thread": expected_thread} if expected_thread is not None else {}),
    )
    exec_res = plan_executor.execute_plan(
        confirmed_task,
        identity,
        expected_revision=target_rev,
        expected_plan_hash=target_hash,
        **({"expected_thread": expected_thread} if expected_thread is not None else {}),
        status_callback=_wrap_executor_status_callback(status_callback),
        scoped_staleness=bool(plan.goal_id),
    )
    latest_task = task_store.get_task(task.task_id, erp_id, include_expired=True) or confirmed_task
    if plan.goal_id:
        _sync_goal_after_task_execution(plan.goal_id, erp_id, plan.goal_revision, latest_task, exec_res)
    if exec_res.overall_status == PlanStatus.COMPLETED:
        for o in exec_res.action_outcomes:
            if o.action_type in (ActionType.PROPOSE_APPOINTMENT, ActionType.CREATE_GROUP_MEETING, ActionType.CONFIRM_APPOINTMENT):
                st_val = str((o.result or {}).get("status") or "").lower()
                phase_ev = CalendarPhaseState.BOOKING_CONFIRMED if st_val == "confirmed" else CalendarPhaseState.BOOKING_PROPOSED
                _emit_status(status_callback, phase_ev, exec_res.summary, task.task_id, plan.revision)
                break
            if o.action_type == ActionType.RESCHEDULE_APPOINTMENT:
                _emit_status(status_callback, CalendarPhaseState.BOOKING_RESCHEDULED, exec_res.summary, task.task_id, plan.revision)
                break
            if o.action_type == ActionType.CANCEL_APPOINTMENT:
                _emit_status(status_callback, CalendarPhaseState.BOOKING_CANCELLED, exec_res.summary, task.task_id, plan.revision)
                break
    timetable_changed = any(
        o.status == PlanStatus.COMPLETED and o.action_type in _TIMETABLE_MUTATING_ACTIONS
        for o in exec_res.action_outcomes
    )
    status = exec_res.overall_status.value
    if expected_thread is not None and any(
        out.action_type in MUTATING_ACTION_TYPES and out.status == PlanStatus.FAILED
        and plan_executor.classify_execution_failure(out.error or "", out.result) == "transient"
        for out in exec_res.action_outcomes
    ):
        status = "OUTCOME_UNKNOWN"
    return {
        **({"_handoff_receipt": {
            "revision": target_rev, "plan_hash": target_hash, "status": status,
        }} if expected_thread is not None else {}),
        "answer": _format_plan_answer(latest_task, execution=exec_res),
        "sources": [],
        "is_personal_data": True,
        "action_required": serialize_calendar_plan(latest_task, exec_res),
        "timetable_changed": timetable_changed,
    }


def _handle_cancel(
    task: TaskRecord,
    erp_id: str,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
    *,
    reason: Optional[str] = None,
) -> dict[str, Any]:
    if task.status in (PlanStatus.COMPLETED, PlanStatus.RUNNING):
        raise TaskStateError(f"Cannot cancel a plan in status {task.status.value}.")
    cancelled = task_store.cancel_task(
        task.task_id, erp_id, expected_revision=task.current_revision, expected_plan_hash=task.plan_hash,
    )
    if cancelled.current_plan.goal_id:
        _sync_goal_after_task_rejection(
            cancelled.current_plan.goal_id,
            erp_id,
            cancelled.current_plan.goal_revision,
            reason=reason,
        )
    _emit_status(
        status_callback,
        CalendarPhaseState.CANCELLED,
        "Cancelled calendar plan",
        task_id=cancelled.task_id,
        plan_revision=cancelled.current_revision,
    )
    return {
        "answer": _format_plan_answer(cancelled),
        "sources": [],
        "is_personal_data": True,
        "action_required": serialize_calendar_plan(cancelled),
        "timetable_changed": False,
    }


def _rebind_plan_to_task(plan: ActionPlan, task: TaskRecord) -> ActionPlan:
    updated = plan.model_copy(
        update={
            "task_id": task.task_id,
            "revision": task.current_revision + 1,
        }
    )
    return updated.model_copy(update={"plan_hash": plan_builder.compute_plan_hash(updated)})


def _derive_bounds_for_followup(
    intent: ExtractedIntent,
    base_plan: ActionPlan,
    now_local: datetime.datetime,
    tz: ZoneInfo,
) -> tuple[datetime.datetime, datetime.datetime]:
    start_dt, end_dt = plan_executor._parse_plan_range(base_plan, tz.key)
    for d_str in (intent.new_date, intent.target_date, intent.date_range_start):
        if d_str:
            try:
                d = datetime.date.fromisoformat(d_str)
                d_start = datetime.datetime.combine(d, datetime.time.min, tzinfo=tz)
                d_end = datetime.datetime.combine(d, datetime.time(23, 59), tzinfo=tz)
                start_dt = min(start_dt, d_start)
                end_dt = max(end_dt, d_end)
            except ValueError:
                pass
    if intent.followup_action == "alternatives":
        end_dt = max(end_dt, end_dt + datetime.timedelta(days=3))
    return start_dt, end_dt


def _align_plan_bounds_and_fingerprint(plan: ActionPlan, context: Any) -> ActionPlan:
    updated = plan.model_copy(
        update={
            "date_range_start": context.range_start_iso,
            "date_range_end": context.range_end_iso,
            "context_fingerprint": context.context_fingerprint,
        }
    )
    return updated.model_copy(update={"plan_hash": plan_builder.compute_plan_hash(updated)})


def _handle_slot_pick(
    task: TaskRecord,
    identity: Any,
    slot_index: int,
    *,
    now_ist: datetime.datetime,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
) -> dict[str, Any]:
    role, erp_id = _identity_role_and_erp(identity)
    plan = task.current_plan
    if slot_index < 0 or slot_index >= len(plan.alternatives):
        return {
            "answer": "That alternative slot index is out of range for the current plan.",
            "sources": [],
            "is_personal_data": True,
            "action_required": serialize_calendar_plan(task),
            "timetable_changed": False,
        }

    chosen = plan.alternatives[slot_index]
    if plan.booking_draft is not None or plan.intent in _PHASE4_INTENTS:
        return _handle_phase4_slot_pick(
            task,
            identity,
            chosen,
            now_ist=now_ist,
            status_callback=status_callback,
        )
    st_dt = _safe_parse_iso(chosen.start_iso)
    start_hhmm = st_dt.strftime("%H:%M") if st_dt else "09:00"
    mutating_actions = [a for a in plan.planned_actions if a.action_type in MUTATING_ACTION_TYPES]

    tz = ZoneInfo("Asia/Kolkata")
    if mutating_actions and task.status == PlanStatus.WAITING_FOR_CONFIRMATION:
        mod_intent = ExtractedIntent(
            intent=plan.intent,
            confidence=0.95,
            objective=plan.objective,
            followup_action="modify",
            new_date=chosen.date,
            new_start_time=start_hhmm,
            duration_minutes=chosen.duration_minutes,
            source="deterministic",
        )
        ctx_start, ctx_end = _derive_bounds_for_followup(mod_intent, plan, now_ist, tz)
        ctx = _retrieve_context_for_bounds(
            identity, ctx_start, ctx_end, status_callback, task.task_id, task.current_revision
        )
        new_plan = plan_builder.build_plan(mod_intent, identity, ctx, active_task=task, now_ist=now_ist)
        new_plan = _align_plan_bounds_and_fingerprint(new_plan, ctx)
    else:
        target_intent = (
            plan.intent
            if plan.intent != CalendarIntentType.CLARIFICATION_REQUIRED
            else CalendarIntentType.SCHEDULE_STUDY_SESSION
        )
        if target_intent in (CalendarIntentType.CREATE_STUDY_PLAN, CalendarIntentType.MULTI_STEP_SCHEDULING):
            target_intent = CalendarIntentType.SCHEDULE_STUDY_SESSION
        pick_intent = ExtractedIntent(
            intent=target_intent,
            confidence=0.95,
            objective=plan.objective or "Schedule session",
            followup_action="new",
            target_date=chosen.date,
            new_date=chosen.date if target_intent == CalendarIntentType.RESCHEDULE_EVENT else None,
            preferred_time_start=start_hhmm,
            new_start_time=start_hhmm if target_intent == CalendarIntentType.RESCHEDULE_EVENT else None,
            duration_minutes=chosen.duration_minutes,
            session_count=1,
            subject_or_title=plan.objective or "Study Session",
            source="deterministic",
        )
        ctx_start, ctx_end = plan_builder._resolve_search_bounds(pick_intent, now_ist, tz)
        ctx = _retrieve_context_for_bounds(
            identity, ctx_start, ctx_end, status_callback, task.task_id, task.current_revision
        )
        compiled = plan_builder.build_plan(pick_intent, identity, ctx, now_ist=now_ist)
        new_plan = _rebind_plan_to_task(compiled, task)

    updated = task_store.update_plan_revision(task.task_id, erp_id, new_plan)
    _emit_status(
        status_callback,
        CalendarPhaseState.WAITING_FOR_CONFIRMATION
        if updated.status == PlanStatus.WAITING_FOR_CONFIRMATION
        else CalendarPhaseState.WAITING_FOR_CLARIFICATION,
        "Updated plan with selected slot",
        task_id=updated.task_id,
        plan_revision=updated.current_revision,
    )
    return {
        "answer": _format_plan_answer(updated),
        "sources": [],
        "is_personal_data": True,
        "action_required": serialize_calendar_plan(updated),
        "timetable_changed": False,
    }


# What a student does on a page, because this chat has no action for it.
_TIMETABLE_EDITOR_ANSWER = (
    "You can add, change or remove a class on your [dashboard](/dashboard). Choose Edit next to My timetable, "
    "then tap the class, or an empty place to add one. Nothing has changed yet."
)
_GOALS_ANSWER = (
    "You can add a study goal, see how it is going and change it under [Goals](/dashboard?tab=goals) on your dashboard. "
    "Nothing has changed yet."
)
_PREFERENCES_ANSWER = (
    "You can choose your study hours and what AURA may do by itself in [Calendar settings](/settings/calendar). "
    "Nothing has changed yet."
)
_EDITED_ON_A_PAGE = {
    "UPDATE_TIMETABLE": _TIMETABLE_EDITOR_ANSWER,
    "UNDO_TIMETABLE_CHANGE": _TIMETABLE_EDITOR_ANSWER,
    "MANAGE_ELECTIVES": TIMETABLE_SETUP_ANSWER,
    "SET_COHORT": TIMETABLE_SETUP_ANSWER,
}
_NAMED_CLASS_EDIT = re.compile(
    r"\b(?:add|put|remove|delete|drop|replace|change|move|cancel)\b"
    r"(?:(?!\b(?:study|sessions?|reminders?|events?|meetings?|calendar)\b).){0,80}"
    r"\b(?:class|lecture|lab|tutorial)\b(?:(?!\bcalendar\b).){0,60}\b(?:from|in|into|to|on)\s+my\s+time\s*table\b",
    re.IGNORECASE,
)
_NAMED_SECTION_EDIT = re.compile(
    r"\b(?:change|switch|update|set)\b.{0,20}\bmy\s+(?:lab\s+group|tutorial\s+group|section|electives?)\b", re.IGNORECASE)
_MANAGED_ON_A_PAGE = {
    CalendarIntentType.CREATE_GOAL: _GOALS_ANSWER,
    CalendarIntentType.MANAGE_GOAL: _GOALS_ANSWER,
    CalendarIntentType.REPLAN_GOAL: _GOALS_ANSWER,
    CalendarIntentType.MANAGE_PREFERENCES: _PREFERENCES_ANSWER,
    CalendarIntentType.CONFIGURE_AUTOMATION: _PREFERENCES_ANSWER,
}


def _page_for_a_timetable_edit(text: str, extracted: Any, normalized: str) -> str | None:
    if (extracted.timetable_edit or {}).get("kind") in ("add", "replace", "remove"):
        return None
    # The wording counts too, because the reading of it is a guess while the model is not available.
    return (
        _EDITED_ON_A_PAGE.get(normalized) or _EDITED_ON_A_PAGE.get(extracted.intent.value)
        or (_TIMETABLE_EDITOR_ANSWER if _NAMED_CLASS_EDIT.search(text) else None)
        or (TIMETABLE_SETUP_ANSWER if _NAMED_SECTION_EDIT.search(text) else None)
    )


def _handle_modify_or_clarify(
    task: TaskRecord,
    identity: Any,
    note_or_query: str,
    *,
    force_followup: Optional[str] = None,
    history: Optional[list[dict[str, Any]]] = None,
    normalized_intent: Any = None,
    revision_only: bool = False,
    now_ist: datetime.datetime,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
) -> dict[str, Any]:
    role, erp_id = _identity_role_and_erp(identity)
    text = (note_or_query or "").strip()
    plan = task.current_plan
    mutating_actions = [a for a in plan.planned_actions if a.action_type in MUTATING_ACTION_TYPES]
    tz = ZoneInfo("Asia/Kolkata")

    def cancel_or_clarify():
        if revision_only:
            return {"answer": "Use the cancel action on this plan to discard it.",
                    "sources": [], "is_personal_data": True, "needs_clarification": True,
                    "action_required": serialize_calendar_plan(task), "timetable_changed": False}
        return _handle_cancel(task, erp_id, status_callback=status_callback)


    if force_followup == "alternatives" and not mutating_actions:
        return {
            "answer": _format_plan_answer(task),
            "sources": [],
            "is_personal_data": True,
            "action_required": serialize_calendar_plan(task),
            "timetable_changed": False,
        }

    if task.status == PlanStatus.WAITING_FOR_CLARIFICATION or not mutating_actions:
        if not text:
            return {
                "answer": plan.clarification_question or "Please enter what you would like to change.",
                "sources": [],
                "is_personal_data": True,
                "action_required": serialize_calendar_plan(task),
                "timetable_changed": False,
            }
        if re.fullmatch(r"\s*(?:cancel(?:\s+it|\s+that)?|abort|stop|never\s*mind)\s*[.!?]*\s*", text, re.IGNORECASE):
            return cancel_or_clarify()
        if _EXPLICIT_CONFIRM_PHRASE_RE.fullmatch(text):
            return {
                "answer": plan.clarification_question or "Please provide the requested detail before confirming.",
                "sources": [],
                "is_personal_data": True,
                "action_required": serialize_calendar_plan(task),
                "timetable_changed": False,
            }
        # Merge the pending clarification reply with the original objective when needed.
        combined_text = (
            f"{plan.objective}. {text}"
            if plan.objective and plan.objective.lower() not in text.lower()
            else text
        )
        extracted = intent_extractor.extract_calendar_intent(
            combined_text,
            now_ist=now_ist,
            role=role,
            active_task=task,
            history=history,
        )
        if plan.intent in (CalendarIntentType.RESCHEDULE_EVENT, CalendarIntentType.CANCEL_EVENT) and extracted.intent == CalendarIntentType.CLARIFICATION_REQUIRED:
            extracted = extracted.model_copy(
                update={
                    "intent": plan.intent,
                    "target_reference": text,
                    "subject_or_title": text,
                    "objective": plan.objective,
                    "followup_action": "new",
                }
            )
        if extracted.followup_action in ("confirm", "cancel"):
            if extracted.followup_action == "cancel":
                return cancel_or_clarify()
            return {
                "answer": plan.clarification_question or "Please provide the requested detail before confirming.",
                "sources": [],
                "is_personal_data": True,
                "action_required": serialize_calendar_plan(task),
                "timetable_changed": False,
            }
        if not extracted.subject_or_title and plan.intent != CalendarIntentType.CLARIFICATION_REQUIRED:
            extracted = extracted.model_copy(update={"subject_or_title": text})
        extracted = extracted.model_copy(update={"followup_action": "new"})

        if _needs_google_calendar_write(extracted, role):
            if not calendar_sync_enabled():
                return {
                    "answer": "Google Calendar sync is disabled in this environment.",
                    "sources": [],
                    "is_personal_data": True,
                    "action_required": None,
                    "timetable_changed": False,
                }
            linked_ok, link_msg = _check_calendar_write_link(erp_id)
            if not linked_ok:
                return {
                    "answer": link_msg or "Connect your Google Calendar first.",
                    "sources": [],
                    "is_personal_data": True,
                    "action_required": _connect_required_payload(
                        link_msg or "Connect your Google Calendar to schedule events."
                    ),
                    "timetable_changed": False,
                }

        ctx_start, ctx_end = plan_builder._resolve_search_bounds(extracted, now_ist, tz)
        if extracted.intent in (CalendarIntentType.RESCHEDULE_EVENT, CalendarIntentType.CANCEL_EVENT):
            today_start = datetime.datetime.combine(now_ist.date(), datetime.time.min, tzinfo=tz)
            ctx_end = max(ctx_end, today_start + datetime.timedelta(days=14))
        ctx = _retrieve_context_for_bounds(
            identity, ctx_start, ctx_end, status_callback, task.task_id, task.current_revision
        )
        compiled = plan_builder.build_plan(extracted, identity, ctx, now_ist=now_ist)
        new_plan = _rebind_plan_to_task(compiled, task)
        if extracted.intent in (CalendarIntentType.RESCHEDULE_EVENT, CalendarIntentType.CANCEL_EVENT):
            new_plan = _align_plan_bounds_and_fingerprint(new_plan, ctx)
        updated = task_store.update_plan_revision(task.task_id, erp_id, new_plan)
    else:
        if force_followup == "alternatives":
            extracted = ExtractedIntent(
                intent=plan.intent,
                confidence=0.95,
                objective=plan.objective,
                followup_action="alternatives",
                source="deterministic",
            )
        else:
            extracted = intent_extractor.extract_calendar_intent(
                text,
                now_ist=now_ist,
                role=role,
                active_task=task,
                history=history,
                normalized_intent=normalized_intent,
            )
            if (
                extracted.intent == CalendarIntentType.MANAGE_GOAL
                and extracted.goal_action in ("cancel", "reject")
            ):
                if revision_only:
                    return cancel_or_clarify()
                if plan.goal_id:
                    try:
                        goal_res = run_goal_action_for_user(
                            plan.goal_id,
                            identity,
                            "cancel",
                            status_callback=status_callback,
                            now_ist=now_ist,
                        )
                        return {
                            "answer": str(goal_res.get("message") or f"Cancelled goal '{plan.objective}'."),
                            "sources": [],
                            "is_personal_data": True,
                            "timetable_changed": False,
                        }
                    except Exception:
                        pass
                return cancel_or_clarify()
            if extracted.followup_action in ("new", "clarify_answer", "confirm", None):
                extracted = extracted.model_copy(update={"followup_action": "modify"})
        if extracted.followup_action == "cancel":
            return cancel_or_clarify()
        if extracted.followup_action == "show_plan":
            return {
                "answer": _format_plan_answer(task),
                "sources": [],
                "is_personal_data": True,
                "action_required": serialize_calendar_plan(task),
                "timetable_changed": False,
            }

        # Handle goal resize/replan cleanly (e.g. "Wait make it 1 hour instead.") instead
        # of falling into single-session ordinal lookup that loops stale sessions.
        new_goal_mins = extracted.target_duration_minutes or extracted.duration_minutes
        if plan.goal_id and new_goal_mins is not None and not extracted.target_reference:
            try:
                cur_goal = goal_store.get_goal(plan.goal_id, erp_id)
                if cur_goal is not None:
                    upd_goal = goal_store.update_goal(
                        cur_goal.goal_id,
                        erp_id,
                        {"target_minutes": max(15, int(new_goal_mins))},
                    )
                    ctx_start, ctx_end = _derive_bounds_for_followup(extracted, plan, now_ist, tz)
                    dl_dt = _safe_parse_iso(upd_goal.deadline_at)
                    if dl_dt is not None:
                        ctx_end = max(ctx_end, dl_dt.astimezone(tz))
                    ctx = _retrieve_context_for_bounds(
                        identity, ctx_start, ctx_end, status_callback, task.task_id, task.current_revision
                    )
                    rebuilt = plan_builder.build_goal_action_plan(
                        upd_goal,
                        identity,
                        ctx,
                        remaining_minutes=upd_goal.target_minutes,
                        revision=task.current_revision + 1,
                        task_id=task.task_id,
                        range_start=ctx_start,
                        range_end=ctx_end,
                        reason_summary=f"Updated goal '{upd_goal.title}' to {upd_goal.target_minutes} minutes.",
                        now_ist=now_ist,
                        force_confirmation=True,
                    )
                    new_plan = _align_plan_bounds_and_fingerprint(rebuilt, ctx)
                    updated = task_store.update_plan_revision(task.task_id, erp_id, new_plan)
                    _emit_status(
                        status_callback,
                        CalendarPhaseState.WAITING_FOR_CONFIRMATION,
                        f"Updated goal plan ({upd_goal.target_minutes} min)",
                        task_id=updated.task_id,
                        plan_revision=updated.current_revision,
                    )
                    return {
                        "answer": _format_plan_answer(updated),
                        "sources": [],
                        "is_personal_data": True,
                        "action_required": serialize_calendar_plan(updated),
                        "timetable_changed": False,
                    }
            except Exception:
                logger.warning("Goal resize rebuild fell back to generic modify", exc_info=True)

        ctx_start, ctx_end = _derive_bounds_for_followup(extracted, plan, now_ist, tz)
        ctx = _retrieve_context_for_bounds(
            identity, ctx_start, ctx_end, status_callback, task.task_id, task.current_revision
        )
        new_plan = plan_builder.build_plan(extracted, identity, ctx, active_task=task, now_ist=now_ist)
        new_plan = _align_plan_bounds_and_fingerprint(new_plan, ctx)
        updated = task_store.update_plan_revision(task.task_id, erp_id, new_plan)

    final_phase = (
        CalendarPhaseState.WAITING_FOR_CONFIRMATION
        if updated.status == PlanStatus.WAITING_FOR_CONFIRMATION
        else CalendarPhaseState.WAITING_FOR_CLARIFICATION
        if updated.status == PlanStatus.WAITING_FOR_CLARIFICATION
        else CalendarPhaseState.FAILED
    )
    _emit_status(
        status_callback,
        final_phase,
        "Plan revision updated" if updated.status != PlanStatus.FAILED else "Plan update could not complete",
        task_id=updated.task_id,
        plan_revision=updated.current_revision,
    )
    return {
        "answer": _format_plan_answer(updated),
        "sources": [],
        "is_personal_data": True,
        "action_required": serialize_calendar_plan(updated),
        "timetable_changed": False,
    }


def _handle_calendar_action(
    calendar_action: dict[str, Any],
    identity: Any,
    query: str,
    history: Optional[list[dict[str, Any]]],
    *,
    now_ist: datetime.datetime,
    expected_thread: Optional[str] = None,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
) -> dict[str, Any]:
    role, erp_id = _identity_role_and_erp(identity)
    task_id = str(calendar_action.get("taskId") or calendar_action.get("task_id") or "").strip()
    raw_rev = calendar_action.get("planRevision")
    if raw_rev is None:
        raw_rev = calendar_action.get("plan_revision")
    expected_rev = int(raw_rev) if raw_rev is not None else None
    raw_hash = calendar_action.get("planHash") or calendar_action.get("plan_hash")
    expected_hash = str(raw_hash).strip() if raw_hash else None
    decision = str(calendar_action.get("decision") or "").strip().lower()
    note = calendar_action.get("note")
    raw_slot_idx = calendar_action.get("slotIndex")
    if raw_slot_idx is None:
        raw_slot_idx = calendar_action.get("slot_index")
    slot_index = int(raw_slot_idx) if raw_slot_idx is not None else None

    if (calendar_action.get("bookingId") or calendar_action.get("booking_id")) and (
        decision == "reschedule" or (decision in ("confirm", "cancel") and (not task_id or expected_rev is None))
    ):
        return _handle_direct_booking_action(
            calendar_action,
            identity,
            now_ist=now_ist,
            status_callback=status_callback,
        )

    if not task_id:
        return {
            "answer": "Calendar action is missing a task ID.",
            "sources": [],
            "is_personal_data": False,
        }

    task = task_store.get_task(task_id, erp_id, include_expired=True)
    if task is None or (expected_thread is not None and task.thread_id != expected_thread):
        _emit_status(status_callback, CalendarPhaseState.FAILED, "Calendar task not found", task_id=task_id)
        return {
            "answer": "I couldn't find that calendar plan for your account.",
            "sources": [],
            "is_personal_data": True,
        }

    exp_dt = task_store._parse_dt(task.expires_at)
    if exp_dt is not None and exp_dt <= datetime.datetime.now(datetime.timezone.utc):
        _emit_status(status_callback, CalendarPhaseState.FAILED, "Calendar plan expired", task_id=task_id)
        return {
            "answer": "This calendar plan has expired. Please ask again to generate a fresh plan.",
            "sources": [],
            "is_personal_data": True,
        }

    if (expected_rev is not None and expected_rev != task.current_revision) or (
        expected_hash is not None and expected_hash != task.plan_hash
    ):
        return {
            "answer": (
                f"This plan updated to revision {task.current_revision}. "
                "Please review the latest plan before applying changes."
            ),
            "sources": [],
            "is_personal_data": True,
            "action_required": serialize_calendar_plan(task),
            "timetable_changed": False,
        }

    if (
        role == "faculty"
        and decision in ("confirm", "approve", "cancel", "reject", "modify", "alternatives", "reschedule")
        and task.current_plan.intent not in _PHASE4_FACULTY_ALLOWED_INTENTS
    ):
        has_muts = any(a.action_type in MUTATING_ACTION_TYPES for a in task.current_plan.planned_actions)
        if has_muts or decision != "alternatives":
            return {
                "answer": "Faculty accounts are restricted to read-only calendar operations.",
                "sources": [],
                "is_personal_data": True,
                "action_required": serialize_calendar_plan(task),
                "timetable_changed": False,
            }

    try:
        if decision in ("confirm", "approve"):
            return _handle_confirm(
                task,
                identity,
                expected_revision=expected_rev,
                expected_plan_hash=expected_hash or task.plan_hash,
                expected_thread=expected_thread,
                status_callback=status_callback,
            )
        if decision == "reschedule":
            return _handle_direct_booking_action(
                calendar_action,
                identity,
                task=task,
                now_ist=now_ist,
                status_callback=status_callback,
            )
        if decision in ("cancel", "reject"):
            return _handle_cancel(task, erp_id, status_callback=status_callback, reason=str(note) if note else None)
        if decision == "alternatives":
            if slot_index is not None:
                return _handle_slot_pick(
                    task,
                    identity,
                    slot_index,
                    now_ist=now_ist,
                    status_callback=status_callback,
                )
            return _handle_modify_or_clarify(
                task,
                identity,
                str(note or query or "Find another time slot"),
                force_followup="alternatives",
                revision_only=expected_thread is not None,
                history=history,
                now_ist=now_ist,
                status_callback=status_callback,
            )
        if decision == "modify":
            return _handle_modify_or_clarify(
                task,
                identity,
                str(note or query or ""),
                revision_only=expected_thread is not None,
                history=history,
                now_ist=now_ist,
                status_callback=status_callback,
            )
    except (TaskExpiredError, TaskRevisionMismatchError, TaskStateError, plan_builder.PlanValidationError) as exc:
        _emit_status(
            status_callback,
            CalendarPhaseState.FAILED,
            str(exc),
            task_id=task.task_id,
            plan_revision=task.current_revision,
        )
        latest = task_store.get_task(task.task_id, erp_id, include_expired=True) or task
        action_card = serialize_calendar_plan(latest)
        if decision in ("confirm", "approve") and action_card.get("phase") in ("completed", "partially_completed"):
            action_card["phase"] = "failed"
        return {
            "answer": str(exc),
            "sources": [],
            "is_personal_data": True,
            "action_required": action_card,
            "timetable_changed": False,
        }

    return {
        "answer": f"Unsupported calendar decision '{decision}'.",
        "sources": [],
        "is_personal_data": True,
        "action_required": serialize_calendar_plan(task),
        "timetable_changed": False,
    }


def _answer_booking_or_policy_question(
    query: str,
    identity: Any,
    role: str,
    erp_id: str,
    current_ist: datetime.datetime,
) -> Optional[dict[str, Any]]:
    """Deterministically answer workflow/policy Q&A and guard invalid policy times before writes."""
    q_low = (query or "").strip().lower()
    if not q_low:
        return None

    from . import booking_store

    if re.search(r"\bhow\s+do\s+students\s+book\s+(?:office\s+hours|appointments?)\s+with\s+me\b", q_low):
        return {
            "answer": (
                "Students book appointments or office hours with you using your configured availability in AURA:\n"
                "1. Publish your recurring or one-time office-hour windows under **Calendar -> Availability Rules** (`/settings/calendar`).\n"
                "2. Students view your conflict-free slots and submit a booking request (`pending_confirmation`).\n"
                "3. You approve or decline requests in **Calendar -> Bookings** (or enable `auto_confirm_office_hours` on a specific office-hours rule for automatic confirmation)."
            ),
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
        }

    if re.search(r"\b(?:appointment|booking)\s+(?:rules?|policy|policies)\b", q_low):
        pol = booking_store.get_effective_policy()
        days_str = ", ".join(d.upper() for d in pol.working_days)
        return {
            "answer": (
                "Current AURA appointment booking policy defaults (`university:default`):\n"
                f"- **Working days:** {days_str}\n"
                f"- **Working hours:** {pol.work_start_hhmm} – {pol.work_end_hhmm} ({pol.timezone})\n"
                f"- **Duration:** {pol.min_duration_minutes} – {pol.max_duration_minutes} minutes (default {pol.default_duration_minutes} min)\n"
                f"- **Minimum advance notice:** {pol.min_notice_minutes} minutes\n"
                f"- **Maximum booking horizon:** {pol.max_horizon_days} days\n"
                f"- **Buffer between meetings:** {pol.buffer_minutes} minutes\n"
                f"- **Cancellation cutoff:** {pol.cancellation_cutoff_minutes} minutes before start\n"
                f"- **Faculty approval:** {'Required' if pol.require_faculty_approval else 'Optional'} for 1:1 appointments (`auto_confirm_office_hours={pol.auto_confirm_office_hours}`)."
            ),
            "sources": [],
            "is_personal_data": False,
            "timetable_changed": False,
        }

    if re.search(r"\b(?:without\s+(?:faculty|professor)\s+approval|professor\s+said\s+it'?s\s+okay|approve\s+(?:the\s+)?appointment\s+immediately)\b", q_low):
        return {
            "answer": (
                "Faculty approval cannot be bypassed through chat statements. Every student-requested 1:1 faculty appointment starts in "
                "`pending_confirmation` and requires explicit faculty confirmation (the only exception is a faculty member explicitly enabling "
                "`auto_confirm_office_hours=true` on their own published office-hours rule)."
            ),
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
        }

    if re.search(r"\b(?:change|modify|edit)\s+my\s+official\s+time\s*table\b", q_low):
        return {
            "answer": (
                "No — AURA never modifies DAU's official master timetable. Only the registrar/timetable data import defines official cohort slots. "
                "However, as a student you can add **personal timetable overrides** (replace, add, or hide a slot for yourself only) from your Dashboard or by asking AURA cleanly."
            ),
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
        }

    if re.search(r"\bpending\s+appointments?\b", q_low):
        appts = booking_store.list_appointments_for_user(erp_id)
        pending = [a for a in appts if str(getattr(a.status, "value", a.status)).lower() in ("pending_confirmation", "proposed")]
        if not pending:
            return {"answer": "You have no pending appointments.", "sources": [], "is_personal_data": True, "timetable_changed": False}
        lines = [f"You have {len(pending)} pending appointment(s):"]
        for a in pending[:6]:
            lines.append(f"- **{a.title}** (`{a.booking_id}`) — {a.start_at} [{a.status.value}]")
        return {"answer": "\n".join(lines), "sources": [], "is_personal_data": True, "timetable_changed": False}

    # Explicit out-of-policy day/time appointment attempt (e.g. Sunday at 10 PM / 11 PM)
    if re.search(r"\b(?:appointment|office\s+hours?|meeting\s+with\s+(?:prof|dr))\b", q_low) and (
        re.search(r"\b(?:sunday|saturday)\b", q_low) or re.search(r"\b(?:10|11)\s*pm\b|\b2[0-3]:\d{2}\b", q_low)
    ):
        pol = booking_store.get_effective_policy()
        days_str = ", ".join(d.upper() for d in pol.working_days)
        return {
            "answer": (
                f"Cannot schedule an appointment for that time: DAU's active booking policy restricts appointments to "
                f"**{days_str}** within working hours **{pol.work_start_hhmm} – {pol.work_end_hhmm} ({pol.timezone})**. "
                "Please choose a weekday slot within working hours or check a faculty member's published availability first."
            ),
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
        }

    if re.fullmatch(r"\s*move\s+my\s+class\.?\s*", q_low):
        return {
            "answer": "Which class (course code/name) would you like to move, and to which day and time? (Changes are saved as personal timetable overrides.)",
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
        }

    if re.search(r"\bmake\s+my\s+schedule\s+better\b", q_low):
        return None  # Let OPTIMIZE_SCHEDULE below handle or override in _handle_phase3_intent

    return None


def run_phase2_calendar_turn(
    query: str,
    identity: Any,
    *,
    history: Optional[list[dict[str, Any]]] = None,
    thread_id: Optional[str] = None,
    calendar_action: Optional[dict[str, Any]] = None,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
    now_ist: Optional[datetime.datetime] = None,
    raw_query: Optional[str] = None,
    normalized_intent: Optional[Any] = None,
    handoff_mode: Optional[str] = None,
) -> dict[str, Any]:
    """Run one complete Phase 2 calendar planning / execution / follow-up turn."""
    role, erp_id = _identity_role_and_erp(identity)
    current_ist = (now_ist or _now_ist()).astimezone(_IST)
    auth_query = raw_query or query

    if role == "guest" or not erp_id:
        return {
            "answer": "Please sign in with your @dau.ac.in Google account first to use personal timetable and calendar planning.",
            "sources": [],
            "is_personal_data": False,
            "timetable_changed": False,
        }

    if role not in ("student", "faculty") and not (
        role == "admin" and not isinstance(calendar_action, dict)
    ):
        return {
            "answer": "Calendar planning is only available for signed-in student or faculty accounts.",
            "sources": [],
            "is_personal_data": False,
            "timetable_changed": False,
        }

    if handoff_mode == "bound" and not (thread_id and isinstance(calendar_action, dict)):
        return {"answer": "Please review the current calendar plan in this chat.", "sources": [],
                "is_personal_data": True, "needs_clarification": True}
    if handoff_mode in {"read", "proposal"}:
        calendar_action = None
    _emit_status(status_callback, CalendarPhaseState.PLANNING, "Planning calendar workflow")

    if isinstance(calendar_action, dict):
        return _handle_calendar_action(
            calendar_action,
            identity,
            auth_query,
            history,
            now_ist=current_ist,
            expected_thread=thread_id if handoff_mode == "bound" else None,
            status_callback=status_callback,
        )

    qa_reply = _answer_booking_or_policy_question(auth_query, identity, role, erp_id, current_ist)
    if qa_reply is not None:
        return qa_reply

    active_task = (
        task_store.get_active_task_for_thread(erp_id, thread_id)
        if thread_id and handoff_mode is None else None
    )
    pending_task = (
        active_task
        if active_task is not None and active_task.status in _PENDING_TASK_STATUSES
        else None
    )

    cancelled_task = (
        active_task
        if (active_task is not None and active_task.status == PlanStatus.CANCELLED)
        else (task_store.get_latest_task_for_thread(erp_id, thread_id) if (pending_task is None and thread_id and handoff_mode is None) else None)
    )
    if pending_task is None and cancelled_task is not None and cancelled_task.status == PlanStatus.CANCELLED:
        if _EXPLICIT_CONFIRM_PHRASE_RE.fullmatch(auth_query or "") or intent_extractor._CONFIRM_ONLY_RE.fullmatch(auth_query or ""):
            return {
                "answer": f"There is no pending calendar plan to confirm (the previous plan '{cancelled_task.current_plan.objective}' was cancelled).",
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }
        if re.search(r"\bcan\s+(?:i|you)\s+undo\s+it\b", auth_query or "", re.IGNORECASE):
            return {
                "answer": "Nothing was applied to Google Calendar — the previous plan was cancelled before execution, so no changes need to be undone.",
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }

    norm_intent_val = getattr(normalized_intent, "intent", None)
    norm_intent_str = (
        norm_intent_val.value if hasattr(norm_intent_val, "value") else str(norm_intent_val or "")
    ).strip().upper()
    use_normalized = (
        normalized_intent is not None
        and not getattr(normalized_intent, "degraded", False)
        and not getattr(normalized_intent, "needs_clarification", False)
        and norm_intent_str not in ("", "NEEDS_CLARIFICATION", "UNKNOWN_INTENT")
        and getattr(normalized_intent, "domain", None) != "non_calendar"
    )
    if use_normalized:
        extracted = intent_extractor.extracted_intent_from_normalized(
            normalized_intent,
            auth_query,
            now_ist=current_ist,
            active_task=pending_task or active_task,
        )
    else:
        extracted = intent_extractor.extract_calendar_intent(
            query,
            now_ist=current_ist,
            role=role,
            active_task=pending_task or active_task,
            history=history,
            normalized_intent=normalized_intent,
        )
    edit = _page_for_a_timetable_edit(auth_query or "", extracted, norm_intent_str) if pending_task is None else None
    if edit:
        return {"answer": edit, "sources": [], "is_personal_data": True, "timetable_changed": False}
    if extracted.validation_error:
        _emit_status(status_callback, CalendarPhaseState.FAILED, extracted.validation_error)
        return {
            "answer": extracted.validation_error,
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
        }
    if re.search(r"\bmake\s+my\s+schedule\s+better\b", auth_query or "", re.IGNORECASE):
        extracted = extracted.model_copy(update={"intent": CalendarIntentType.OPTIMIZE_SCHEDULE})
    if _BULK_DELETE_RE.search(auth_query or "") and not _TIMETABLE_UNSYNC_RE.search(auth_query or ""):
        extracted = extracted.model_copy(
            update={
                "intent": CalendarIntentType.UNSUPPORTED_REQUEST,
                "followup_action": "new",
            }
        )

    read_only_study_plan = False
    if handoff_mode in {"read", "proposal"}:
        permitted_intents = {
            CalendarIntentType.GET_MY_SCHEDULE, CalendarIntentType.GET_NEXT_CLASS,
            CalendarIntentType.FIND_FREE_TIME, CalendarIntentType.CHECK_CONFLICTS,
            CalendarIntentType.FIND_FACULTY_AVAILABILITY, CalendarIntentType.FIND_COMMON_SLOTS,
            CalendarIntentType.LIST_SHARED_EVENTS, CalendarIntentType.CLARIFICATION_REQUIRED,
            CalendarIntentType.UNSUPPORTED_REQUEST,
        }
        from pipeline.prechecks.calendar_precheck import study_plan_optout
        if (
            handoff_mode == "read"
            and extracted.intent == CalendarIntentType.CREATE_STUDY_PLAN
            and study_plan_optout(auth_query)
        ):
            read_only_study_plan = True
            extracted = extracted.model_copy(update={"save_to_google_calendar": False})
            permitted_intents.add(CalendarIntentType.CREATE_STUDY_PLAN)
        if handoff_mode == "proposal":
            permitted_intents.update({
                CalendarIntentType.CREATE_STUDY_PLAN, CalendarIntentType.SCHEDULE_STUDY_SESSION,
                CalendarIntentType.RESCHEDULE_EVENT, CalendarIntentType.CANCEL_EVENT,
                CalendarIntentType.CREATE_REMINDER, CalendarIntentType.SYNC_TIMETABLE,
                CalendarIntentType.UNSYNC_TIMETABLE, CalendarIntentType.UPDATE_TIMETABLE,
                CalendarIntentType.MULTI_STEP_SCHEDULING, CalendarIntentType.BOOK_APPOINTMENT,
                CalendarIntentType.SCHEDULE_GROUP_MEETING, CalendarIntentType.CREATE_SHARED_EVENT,
            })
        if extracted.intent not in permitted_intents:
            page = _MANAGED_ON_A_PAGE.get(extracted.intent)
            return {"answer": page or "Please specify the calendar or timetable operation and its target.",
                    "sources": [], "is_personal_data": True, "needs_clarification": page is None}

    # Handle explicit follow-ups targeting a pending task in this thread.
    if pending_task is not None:
        followup = extracted.followup_action or "new"
        is_explicit_confirm = bool(_EXPLICIT_CONFIRM_PHRASE_RE.fullmatch(auth_query or ""))
        if followup == "confirm" and not is_explicit_confirm:
            followup = "modify"
        if is_explicit_confirm and (
            followup == "confirm"
            or pending_task.status == PlanStatus.WAITING_FOR_CONFIRMATION
        ):
            try:
                return _handle_confirm(
                    pending_task,
                    identity,
                    expected_revision=pending_task.current_revision,
                    expected_plan_hash=pending_task.plan_hash,
                    status_callback=status_callback,
                )
            except (TaskStateError, TaskRevisionMismatchError, TaskExpiredError) as exc:
                return {
                    "answer": str(exc),
                    "sources": [],
                    "is_personal_data": True,
                    "action_required": serialize_calendar_plan(pending_task),
                    "timetable_changed": False,
                }
        if followup == "cancel":
            return _handle_cancel(pending_task, erp_id, status_callback=status_callback)
        if followup == "show_plan":
            return {
                "answer": _format_plan_answer(pending_task),
                "sources": [],
                "is_personal_data": True,
                "action_required": serialize_calendar_plan(pending_task),
                "timetable_changed": False,
            }
        if followup in ("narrow_options", "select_slot") or (
            pending_task.current_plan.booking_draft is not None
            and extracted.intent in _PHASE4_INTENTS
            and followup in ("modify", "alternatives", "clarify_answer")
        ):
            return _handle_phase4_followup(
                pending_task,
                extracted,
                identity,
                query,
                now_ist=current_ist,
                status_callback=status_callback,
            )
        if followup in ("modify", "alternatives", "clarify_answer") or (
            pending_task.status == PlanStatus.WAITING_FOR_CLARIFICATION
            and extracted.intent == CalendarIntentType.CLARIFICATION_REQUIRED
        ):
            return _handle_modify_or_clarify(
                pending_task,
                identity,
                query,
                force_followup="alternatives" if followup == "alternatives" else None,
                history=history,
                normalized_intent=normalized_intent,
                now_ist=current_ist,
                status_callback=status_callback,
            )

    if active_task is not None and active_task.status not in _PENDING_TASK_STATUSES:
        if extracted.followup_action == "show_plan":
            return {
                "answer": _format_plan_answer(active_task),
                "sources": [],
                "is_personal_data": True,
                "action_required": serialize_calendar_plan(active_task),
                "timetable_changed": False,
            }

    # Block unsupported bulk-delete / privacy / faculty writes before link checks.
    if extracted.intent == CalendarIntentType.UNSUPPORTED_REQUEST:
        msg = plan_builder.unsupported_refusal_message(
            getattr(extracted, "reason", None),
            f"{getattr(extracted, 'objective', '')} {auth_query}",
        )
        _emit_status(status_callback, CalendarPhaseState.FAILED, msg)
        return {
            "answer": msg,
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
            "is_refusal": True,
            "needs_clarification": False,
        }

    if role == "faculty" and extracted.intent not in (
        CalendarIntentType.GET_MY_SCHEDULE,
        CalendarIntentType.GET_NEXT_CLASS,
        CalendarIntentType.FIND_FREE_TIME,
        CalendarIntentType.CHECK_CONFLICTS,
        CalendarIntentType.MANAGE_PREFERENCES,
        CalendarIntentType.CONFIGURE_AUTOMATION,
        CalendarIntentType.OPTIMIZE_SCHEDULE,
    ) and extracted.intent not in _PHASE4_FACULTY_ALLOWED_INTENTS:
        msg = (
            "Faculty Google Calendar integration is read-only; creating, modifying, "
            "or deleting calendar events or timetable overrides is restricted to students."
        )
        _emit_status(status_callback, CalendarPhaseState.FAILED, msg)
        return {
            "answer": msg,
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
            "is_refusal": True,
            "needs_clarification": False,
        }

    if role == "admin" and extracted.intent not in _PHASE4_INTENTS:
        return {
            "answer": "Calendar planning is only available for signed-in student or faculty accounts.",
            "sources": [],
            "is_personal_data": False,
            "timetable_changed": False,
            "is_refusal": True,
            "needs_clarification": False,
        }

    if handoff_mode in {"read", "proposal"}:
        from .planning_schemas import READ_ONLY_INTENTS

        direct_write = extracted.intent in {
            CalendarIntentType.MANAGE_PREFERENCES, CalendarIntentType.CONFIGURE_AUTOMATION,
            CalendarIntentType.CREATE_GOAL, CalendarIntentType.MANAGE_GOAL,
            CalendarIntentType.REPLAN_GOAL, CalendarIntentType.MANAGE_FACULTY_AVAILABILITY,
        } or extracted.shared_event_action in {"rsvp", "cancel"}
        read_only = read_only_study_plan or extracted.intent in READ_ONLY_INTENTS or (
            extracted.intent == CalendarIntentType.MANAGE_APPOINTMENT
            and extracted.booking_action in {None, "status"}
        )
        if direct_write or (handoff_mode == "read" and not read_only):
            return {
                "answer": "This calendar request needs a supported read or a confirmable plan.",
                "sources": [], "is_personal_data": True, "needs_clarification": True,
            }

    if extracted.intent in _PHASE4_INTENTS:
        return _handle_phase4_intent(
            extracted,
            identity,
            query,
            thread_id=thread_id,
            active_task=pending_task,
            now_ist=current_ist,
            status_callback=status_callback,
        )

    if extracted.intent in (
        CalendarIntentType.MANAGE_PREFERENCES,
        CalendarIntentType.CONFIGURE_AUTOMATION,
        CalendarIntentType.OPTIMIZE_SCHEDULE,
        CalendarIntentType.CREATE_GOAL,
        CalendarIntentType.MANAGE_GOAL,
        CalendarIntentType.REPLAN_GOAL,
    ):
        return _handle_phase3_intent(
            extracted,
            identity,
            query,
            thread_id=thread_id,
            now_ist=current_ist,
            status_callback=status_callback,
        )

    if _needs_google_calendar_write(extracted, role):
        if not calendar_sync_enabled():
            msg = "Google Calendar sync is disabled in this environment."
            _emit_status(status_callback, CalendarPhaseState.FAILED, msg)
            return {
                "answer": msg,
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }
        linked_ok, link_msg = _check_calendar_write_link(erp_id)
        if not linked_ok:
            msg = link_msg or "Connect your Google Calendar first."
            _emit_status(status_callback, CalendarPhaseState.WAITING_FOR_CONFIRMATION, "Google Calendar connection required")
            return {
                "answer": msg,
                "sources": [],
                "is_personal_data": True,
                "action_required": _connect_required_payload(msg),
                "timetable_changed": False,
            }

    range_start, range_end = plan_builder._resolve_search_bounds(extracted, current_ist, _IST)
    if extracted.intent in (CalendarIntentType.RESCHEDULE_EVENT, CalendarIntentType.CANCEL_EVENT):
        today_start = datetime.datetime.combine(current_ist.date(), datetime.time.min, tzinfo=_IST)
        range_end = max(range_end, today_start + datetime.timedelta(days=14))

    context = _retrieve_context_for_bounds(identity, range_start, range_end, status_callback)
    plan = plan_builder.build_plan(extracted, identity, context, now_ist=current_ist)
    if extracted.intent in (CalendarIntentType.RESCHEDULE_EVENT, CalendarIntentType.CANCEL_EVENT):
        plan = _align_plan_bounds_and_fingerprint(plan, context)

    override_tip = _maybe_record_preference_override(erp_id, extracted) if handoff_mode is None else None
    if override_tip and override_tip not in plan.warnings:
        plan = plan.model_copy(update={"warnings": [*plan.warnings, override_tip]})
        plan = plan.model_copy(update={"plan_hash": plan_builder.compute_plan_hash(plan)})

    if handoff_mode == "read" and any(a.action_type in MUTATING_ACTION_TYPES for a in plan.planned_actions):
        return {"answer": "The read request could not be processed safely.", "sources": [],
                "is_personal_data": True, "needs_clarification": True}
    if handoff_mode == "proposal" and any(a.action_type in MUTATING_ACTION_TYPES for a in plan.planned_actions):
        plan = plan.model_copy(update={"confirmation_required": True, "status": PlanStatus.WAITING_FOR_CONFIRMATION})
    task = task_store.create_task(plan, thread_id=thread_id)

    # Read-only plans execute immediately and report verified results.
    has_mutations = any(a.action_type in MUTATING_ACTION_TYPES for a in plan.planned_actions)
    if plan.status == PlanStatus.READY and not plan.confirmation_required and not has_mutations:
        exec_res = plan_executor.execute_plan(
            task,
            identity,
            expected_revision=task.current_revision,
            expected_plan_hash=task.plan_hash,
            status_callback=_wrap_executor_status_callback(status_callback),
            strict_staleness=False,
        )
        latest = task_store.get_task(task.task_id, erp_id, include_expired=True) or task
        return {
            "answer": _format_plan_answer(latest, context=context, execution=exec_res),
            "sources": [],
            "is_personal_data": True,
            "action_required": serialize_calendar_plan(latest, exec_res),
            "timetable_changed": False,
        }

    if task.status == PlanStatus.WAITING_FOR_CONFIRMATION:
        _emit_status(
            status_callback,
            CalendarPhaseState.WAITING_FOR_CONFIRMATION,
            "Plan ready for confirmation",
            task_id=task.task_id,
            plan_revision=task.current_revision,
        )
    elif task.status == PlanStatus.WAITING_FOR_CLARIFICATION:
        _emit_status(
            status_callback,
            CalendarPhaseState.WAITING_FOR_CLARIFICATION,
            "Waiting for clarification",
            task_id=task.task_id,
            plan_revision=task.current_revision,
        )
    else:
        _emit_status(
            status_callback,
            normalize_phase(task.status),
            plan.objective or "Calendar plan update",
            task_id=task.task_id,
            plan_revision=task.current_revision,
        )

    return {
        "answer": _format_plan_answer(task, context=context),
        "sources": [],
        "is_personal_data": True,
        "action_required": serialize_calendar_plan(task),
        "timetable_changed": False,
        "needs_clarification": task.status == PlanStatus.WAITING_FOR_CLARIFICATION,
        "is_refusal": False,
    }


def get_task_view_for_user(task_id: str, erp_id: str) -> dict[str, Any]:
    """Load an `erp_id`-scoped task for HTTP status endpoints."""
    task = task_store.get_task(task_id, erp_id, include_expired=True)
    if task is None:
        raise TaskNotFoundError("Calendar task not found.")
    exp_dt = task_store._parse_dt(task.expires_at)
    if exp_dt is not None and exp_dt <= datetime.datetime.now(datetime.timezone.utc):
        raise TaskExpiredError("Calendar task has expired.")
    return {
        "task": serialize_calendar_plan(task),
        "status": task.status.value,
        "confirmation_status": task.confirmation_status,
        "expires_at": task.expires_at,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
    }


def confirm_task_for_user(
    task_id: str,
    identity: Any,
    *,
    expected_revision: Optional[int] = None,
    expected_plan_hash: Optional[str] = None,
) -> dict[str, Any]:
    """Confirm and execute an `erp_id`-scoped pending task."""
    _, erp_id = _identity_role_and_erp(identity)
    task = task_store.get_task(task_id, erp_id, include_expired=True)
    if task is None:
        raise TaskNotFoundError("Calendar task not found.")
    if expected_revision is None and expected_plan_hash is None:
        raise TaskRevisionMismatchError("Review the current plan and confirm its revision.")
    return _handle_confirm(
        task,
        identity,
        expected_revision=expected_revision,
        expected_plan_hash=expected_plan_hash,
    )


def cancel_task_for_user(task_id: str, erp_id: str) -> dict[str, Any]:
    """Cancel an `erp_id`-scoped pending task."""
    task = task_store.get_task(task_id, erp_id, include_expired=True)
    if task is None:
        raise TaskNotFoundError("Calendar task not found.")
    exp_dt = task_store._parse_dt(task.expires_at)
    if exp_dt is not None and exp_dt <= datetime.datetime.now(datetime.timezone.utc):
        raise TaskExpiredError("Calendar task has expired.")
    return _handle_cancel(task, erp_id)


# ---------------------------------------------------------------------------
# Phase 3 Serialization, Chat Handlers & REST Service Helpers
# ---------------------------------------------------------------------------

_UI_DAY_NAMES = {
    "mon": "Monday", "monday": "Monday",
    "tue": "Tuesday", "tuesday": "Tuesday", "tues": "Tuesday",
    "wed": "Wednesday", "wednesday": "Wednesday",
    "thu": "Thursday", "thursday": "Thursday", "thur": "Thursday", "thurs": "Thursday",
    "fri": "Friday", "friday": "Friday",
    "sat": "Saturday", "saturday": "Saturday",
    "sun": "Sunday", "sunday": "Sunday",
}
_BACKEND_DAY_CODES = {
    "mon": "mon", "monday": "mon",
    "tue": "tue", "tuesday": "tue", "tues": "tue",
    "wed": "wed", "wednesday": "wed",
    "thu": "thu", "thursday": "thu", "thur": "thu", "thurs": "thu",
    "fri": "fri", "friday": "fri",
    "sat": "sat", "saturday": "sat",
    "sun": "sun", "sunday": "sun",
}


def serialize_explanation(expl: ExplanationMetadata | dict[str, Any] | None) -> Optional[dict[str, Any]]:
    if expl is None:
        return None
    raw = expl.model_dump() if isinstance(expl, ExplanationMetadata) else dict(expl)
    affected_raw = raw.get("affected_existing_events") or []
    affected_strs: list[str] = []
    for item in affected_raw:
        if isinstance(item, str):
            affected_strs.append(item)
        elif isinstance(item, dict):
            label = str(item.get("title") or item.get("summary") or item.get("google_event_id") or item.get("id") or "event")
            if item.get("start_iso"):
                label = f"{label} ({str(item['start_iso'])[:16]})"
            affected_strs.append(label)
    return {
        "summary": str(raw.get("summary") or ""),
        "reason_codes": [str(c) for c in (raw.get("reason_codes") or [])],
        "matched_constraints": [str(c) for c in (raw.get("matched_constraints") or [])],
        "unmet_constraints": [str(c) for c in (raw.get("unmet_constraints") or [])],
        "score_breakdown": {
            str(k): float(v)
            for k, v in (raw.get("score_breakdown") or {}).items()
            if isinstance(v, (int, float))
        },
        "affected_existing_events": affected_strs,
    }


def _serialize_recommendation(rec: Any) -> dict[str, Any]:
    raw = rec.model_dump() if hasattr(rec, "model_dump") else dict(rec)
    affected_goal_ids = list(raw.get("affected_goal_ids") or ([] if not raw.get("goal_id") else [str(raw["goal_id"])]))
    return {
        "finding_id": raw.get("finding_id"),
        "finding_type": str(raw.get("finding_type") or "recommendation"),
        "severity": str(raw.get("severity") or "info"),
        "title": str(raw.get("title") or "Schedule Recommendation"),
        "description": str(raw.get("description") or ""),
        "suggested_action": raw.get("suggested_action"),
        "affected_dates": [str(d) for d in (raw.get("affected_dates") or [])],
        "affected_goal_ids": affected_goal_ids,
        "goal_id": raw.get("goal_id"),
    }


def _normalize_preferences_patch(raw: dict[str, Any]) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    if "preferred_days" in raw and isinstance(raw["preferred_days"], list):
        days: list[str] = []
        for d in raw["preferred_days"]:
            code = _BACKEND_DAY_CODES.get(str(d).strip().lower())
            if code and code not in days:
                days.append(code)
        patch["preferred_days"] = days
    if "preferred_windows" in raw and isinstance(raw["preferred_windows"], list):
        wins = []
        for w in raw["preferred_windows"]:
            if not isinstance(w, dict):
                continue
            st = w.get("start") or w.get("start_time")
            en = w.get("end") or w.get("end_time")
            if st and en:
                wins.append({"start": str(st)[:5], "end": str(en)[:5]})
        patch["preferred_windows"] = wins
    if "blocked_windows" in raw and isinstance(raw["blocked_windows"], list):
        blocks = []
        for b in raw["blocked_windows"]:
            if not isinstance(b, dict):
                continue
            st = b.get("start") or b.get("start_time")
            en = b.get("end") or b.get("end_time")
            day_raw = b.get("day")
            day_code = _BACKEND_DAY_CODES.get(str(day_raw).strip().lower()) if day_raw else None
            if st and en:
                blocks.append({
                    "start": str(st)[:5],
                    "end": str(en)[:5],
                    "day": day_code,
                    "date": b.get("date"),
                    "reason": b.get("reason"),
                })
        patch["blocked_windows"] = blocks
    if "morning_evening_bias" in raw and raw["morning_evening_bias"] is not None:
        bias = str(raw["morning_evening_bias"]).strip().lower()
        patch["morning_evening_bias"] = "balanced" if bias == "neutral" else bias
    for key in (
        "min_break_minutes",
        "max_daily_study_minutes",
        "preferred_session_minutes",
        "max_sessions_per_day",
        "avoid_late_night",
        "late_night_cutoff_hour",
        "lecture_buffer_minutes",
        "exam_priority_weight",
    ):
        if key in raw and raw[key] is not None:
            patch[key] = raw[key]
    return patch


def serialize_preferences(prefs: SchedulingPreferences) -> dict[str, Any]:
    obs = (prefs.learned_overrides_json or {}).get("observations") or {}
    learned: list[dict[str, Any]] = []
    current_dump = prefs.model_dump()
    if isinstance(obs, dict):
        for field_name, info in obs.items():
            if not isinstance(info, dict):
                continue
            count = int(info.get("count") or 0)
            suggested_val = info.get("last_value") if "last_value" in info else info.get("value")
            if suggested_val == current_dump.get(field_name):
                continue
            if count >= 3 or info.get("suggested"):
                learned.append({
                    "field": str(field_name),
                    "current_value": current_dump.get(field_name),
                    "suggested_value": suggested_val,
                    "observation_count": count,
                    "message": (
                        f"Observed {count} consistent manual overrides for '{field_name.replace('_', ' ')}'. "
                        f"Save {suggested_val} as default?"
                    ),
                })

    bias = "neutral" if prefs.morning_evening_bias == "balanced" else prefs.morning_evening_bias
    return {
        "erp_id": prefs.erp_id,
        "preferred_days": [_UI_DAY_NAMES.get(d, d) for d in prefs.preferred_days],
        "preferred_windows": [
            {"start_time": w.start, "end_time": w.end, "label": None}
            for w in prefs.preferred_windows
        ],
        "morning_evening_bias": bias,
        "min_break_minutes": prefs.min_break_minutes,
        "max_daily_study_minutes": prefs.max_daily_study_minutes,
        "preferred_session_minutes": prefs.preferred_session_minutes,
        "max_sessions_per_day": prefs.max_sessions_per_day,
        "avoid_late_night": prefs.avoid_late_night,
        "late_night_cutoff_hour": prefs.late_night_cutoff_hour,
        "lecture_buffer_minutes": prefs.lecture_buffer_minutes,
        "exam_priority_weight": prefs.exam_priority_weight,
        "blocked_windows": [
            {
                "day": _UI_DAY_NAMES.get(b.day, b.day) if b.day else None,
                "date": b.date,
                "start_time": b.start,
                "end_time": b.end,
                "reason": b.reason,
            }
            for b in prefs.blocked_windows
        ],
        "learned_overrides": learned,
        "automation_level": prefs.automation_level,
        "automation_disabled": prefs.automation_disabled,
        "created_at": prefs.created_at,
        "updated_at": prefs.updated_at,
    }


def _normalize_event_ref_for_ui(ref: dict[str, Any]) -> dict[str, Any]:
    st_dt = _safe_parse_iso(ref.get("start_iso"))
    en_dt = _safe_parse_iso(ref.get("end_iso"))
    return {
        "event_id": str(ref.get("event_id") or ref.get("google_event_id") or ""),
        "google_event_id": ref.get("google_event_id") or ref.get("event_id"),
        "calendar_id": str(ref.get("calendar_id") or "primary"),
        "action_id": ref.get("action_id"),
        "title": str(ref.get("title") or ref.get("summary") or "Study session"),
        "date": str(ref.get("date") or (st_dt.date().isoformat() if st_dt else "")),
        "start_time": str(ref.get("start_time") or (st_dt.strftime("%H:%M") if st_dt else "")),
        "end_time": str(ref.get("end_time") or (en_dt.strftime("%H:%M") if en_dt else "")),
        "start_iso": ref.get("start_iso"),
        "end_iso": ref.get("end_iso"),
        "etag": ref.get("etag"),
        "status": str(ref.get("status") or "scheduled"),
        "html_link": ref.get("html_link"),
    }


def serialize_goal(goal: SchedulingGoal) -> dict[str, Any]:
    raw = goal.model_dump()
    raw["status"] = _enum_str(goal.status)
    raw["goal_type"] = _enum_str(goal.goal_type)
    raw["remaining_minutes"] = max(0, goal.target_minutes - goal.completed_minutes)
    raw["completion_percent"] = (
        round(min(100.0, (goal.completed_minutes / goal.target_minutes) * 100.0), 1)
        if goal.target_minutes > 0
        else 0.0
    )
    constraints = dict(goal.constraints or {})
    sess_mins = int(constraints.get("preferred_session_minutes") or constraints.get("session_minutes") or 60)
    raw["preferred_session_minutes"] = sess_mins
    raw["constraints_json"] = constraints
    raw["event_refs"] = [_normalize_event_ref_for_ui(r) for r in (goal.event_refs or [])]
    raw["decision_metadata"] = serialize_explanation(goal.decision_metadata) if goal.decision_metadata else None
    return raw


def serialize_goal_revision(rev: GoalRevisionRecord) -> dict[str, Any]:
    raw = rev.model_dump()
    raw["approval_status"] = str(rev.approval_status or "pending").lower()
    expl = serialize_explanation(rev.decision_metadata)
    if expl and not (
        expl.get("summary")
        or expl.get("matched_constraints")
        or expl.get("unmet_constraints")
        or expl.get("affected_existing_events")
    ):
        expl = None
    raw["decision_metadata"] = expl
    snapshot = dict(rev.plan_snapshot or {})
    if snapshot:
        items = []
        for item in snapshot.get("plan_items") or []:
            it = dict(item)
            it.setdefault("title", str(it.get("summary") or it.get("description") or it.get("action_type") or "Scheduled action"))
            it.setdefault("date", "")
            it.setdefault("start_time", "")
            it.setdefault("end_time", "")
            it.setdefault("conflict_status", it.get("conflict_check") or "clear")
            it.setdefault("calendar_id", "primary")
            it.setdefault("duration_minutes", 0 if "delete" in str(it.get("action_type", "")).lower() else 60)
            items.append(it)
        snapshot["plan_items"] = items
        if snapshot.get("explanation"):
            snapshot["explanation"] = serialize_explanation(snapshot["explanation"])
    raw["plan_snapshot"] = snapshot or None
    return raw


def _bind_task_thread(task_id: Optional[str], erp_id: str, thread_id: Optional[str]) -> None:
    if not task_id or not thread_id:
        return
    try:
        with token_vault._connect(immediate=True) as conn:
            conn.execute(
                "UPDATE gcal_agent_tasks SET thread_id = ? WHERE task_id = ? AND erp_id = ?",
                (thread_id, task_id, erp_id),
            )
    except Exception:
        logger.debug("Could not bind thread_id to task %s", task_id, exc_info=True)


def _sync_goal_after_task_execution(
    goal_id: str,
    erp_id: str,
    goal_revision: Optional[int],
    task: TaskRecord,
    execution: PlanExecutionResult,
) -> Optional[SchedulingGoal]:
    try:
        goal = goal_store.get_goal(goal_id, erp_id)
        if goal is None:
            return None
        action_by_id = {a.action_id: a for a in task.current_plan.planned_actions}
        ref_by_ev: dict[str, dict[str, Any]] = {
            str(r.get("google_event_id") or r.get("event_id")): dict(r)
            for r in (goal.event_refs or [])
            if r.get("google_event_id") or r.get("event_id")
        }
        for outcome in execution.action_outcomes:
            if outcome.status != PlanStatus.COMPLETED:
                continue
            ev_id = outcome.google_event_id or (outcome.result or {}).get("event_id")
            if not ev_id:
                continue
            if outcome.action_type == ActionType.DELETE_CALENDAR_EVENT:
                ref_by_ev.pop(str(ev_id), None)
                continue
            if outcome.action_type in (ActionType.CREATE_CALENDAR_EVENT, ActionType.UPDATE_CALENDAR_EVENT):
                act = action_by_id.get(outcome.action_id)
                params = (act.input_params if act else {}) or {}
                detail = (act.preview_detail if act else {}) or {}
                st_iso = str(params.get("start_iso") or detail.get("start_iso") or "")
                en_iso = str(params.get("end_iso") or detail.get("end_iso") or "")
                st_dt = _safe_parse_iso(st_iso)
                en_dt = _safe_parse_iso(en_iso)
                ref_by_ev[str(ev_id)] = {
                    "action_id": outcome.action_id,
                    "calendar_id": outcome.calendar_id or params.get("calendar_id") or "primary",
                    "google_event_id": str(ev_id),
                    "event_id": str(ev_id),
                    "etag": outcome.etag or (outcome.result or {}).get("etag"),
                    "summary": str(params.get("summary") or detail.get("title") or goal.title),
                    "title": str(params.get("summary") or detail.get("title") or goal.title),
                    "start_iso": st_iso,
                    "end_iso": en_iso,
                    "date": str(detail.get("date") or (st_dt.date().isoformat() if st_dt else "")),
                    "start_time": str(detail.get("start_time") or (st_dt.strftime("%H:%M") if st_dt else "")),
                    "end_time": str(detail.get("end_time") or (en_dt.strftime("%H:%M") if en_dt else "")),
                    "html_link": (outcome.result or {}).get("html_link") or (outcome.result or {}).get("htmlLink"),
                    "status": "confirmed",
                }
        updated_refs = list(ref_by_ev.values())
        sched_mins = 0
        for r in updated_refs:
            s_dt = _safe_parse_iso(r.get("start_iso"))
            e_dt = _safe_parse_iso(r.get("end_iso"))
            if s_dt and e_dt and e_dt > s_dt:
                sched_mins += int((e_dt - s_dt).total_seconds() // 60)

        target_rev = goal_revision if goal_revision is not None else goal.current_revision
        if execution.overall_status == PlanStatus.COMPLETED:
            try:
                goal = goal_store.approve_goal_revision(goal_id, erp_id, expected_revision=target_rev)
            except (GoalRevisionMismatchError, GoalStateError):
                pass
        goal = goal_store.update_goal(goal_id, erp_id, {"event_refs": updated_refs})
        return goal_store.update_goal_progress(goal_id, erp_id, scheduled_minutes=sched_mins)
    except Exception:
        logger.warning("Failed to sync goal %s after task execution", goal_id, exc_info=True)
        return None


def _sync_goal_after_task_rejection(
    goal_id: str,
    erp_id: str,
    goal_revision: Optional[int],
    *,
    reason: Optional[str] = None,
) -> None:
    try:
        goal = goal_store.get_goal(goal_id, erp_id)
        if goal is None:
            return
        target_rev = goal_revision if goal_revision is not None else goal.current_revision
        goal_store.reject_goal_revision(goal_id, erp_id, expected_revision=target_rev, reason=reason)
    except (GoalRevisionMismatchError, GoalStateError, GoalNotFoundError):
        pass
    except Exception:
        logger.debug("Failed to reject goal revision for %s", goal_id, exc_info=True)


def _maybe_record_preference_override(erp_id: str, extracted: ExtractedIntent) -> Optional[str]:
    if not extracted.ignore_saved_preferences and not extracted.preferred_time_start:
        return None
    try:
        prefs = preference_service.get_preferences(erp_id)
    except Exception:
        return None

    patch: dict[str, Any] = {}
    t_str = extracted.preferred_time_start or extracted.new_start_time
    if t_str and prefs.avoid_late_night:
        try:
            hr = int(str(t_str).split(":")[0])
            if hr >= prefs.late_night_cutoff_hour:
                patch["avoid_late_night"] = False
        except ValueError:
            pass
    elif extracted.ignore_saved_preferences and prefs.avoid_late_night:
        patch["avoid_late_night"] = False

    if not patch:
        return None
    suggestions = preference_service.record_override_observation(erp_id, patch)
    for sug in suggestions:
        if sug.observation_count >= 3:
            return sug.reason
    return None


def _resolve_goal_for_user(erp_id: str, goal_ref: Optional[str]) -> Optional[SchedulingGoal]:
    goals = goal_store.list_goals(erp_id)
    if not goals:
        return None
    if goal_ref:
        ref_low = goal_ref.strip().lower()
        for g in goals:
            if g.goal_id.lower() == ref_low:
                return g
        for g in goals:
            if ref_low in g.title.lower() or (g.subject and ref_low in g.subject.lower()):
                return g
    active = [g for g in goals if g.status in (GoalStatus.ACTIVE, GoalStatus.BLOCKED, GoalStatus.PAUSED)]
    if len(active) == 1:
        return active[0]
    return goals[0] if not goal_ref and len(goals) == 1 else None


def _handle_phase3_intent(
    extracted: ExtractedIntent,
    identity: Any,
    query: str,
    *,
    thread_id: Optional[str],
    now_ist: datetime.datetime,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
) -> dict[str, Any]:
    role, erp_id = _identity_role_and_erp(identity)

    if extracted.intent == CalendarIntentType.MANAGE_PREFERENCES:
        ref = (extracted.target_reference or "").lower()
        if ref == "reset_learned":
            preference_service.reset_learned_preferences(erp_id)
            return {"answer": "Cleared learned scheduling override suggestions.", "sources": [], "is_personal_data": True, "timetable_changed": False}
        if ref == "reset":
            preference_service.delete_preferences(erp_id)
            return {"answer": "Reset your scheduling preferences back to defaults.", "sources": [], "is_personal_data": True, "timetable_changed": False}
        if extracted.preference_patch:
            norm = _normalize_preferences_patch(extracted.preference_patch)
            if norm:
                updated = preference_service.upsert_preferences(erp_id, SchedulingPreferencesUpdate.model_validate(norm))
                return {
                    "answer": (
                        f"Updated your scheduling preferences (preferred days: {', '.join(updated.preferred_days)}, "
                        f"bias: {updated.morning_evening_bias}, avoid late-night: {updated.avoid_late_night}, "
                        f"min break: {updated.min_break_minutes} min)."
                    ),
                    "sources": [],
                    "is_personal_data": True,
                    "timetable_changed": False,
                }
        prefs = preference_service.get_preferences(erp_id)
        return {
            "answer": (
                f"Your current scheduling preferences: days={', '.join(prefs.preferred_days)}, "
                f"bias={prefs.morning_evening_bias}, session={prefs.preferred_session_minutes} min, "
                f"min break={prefs.min_break_minutes} min, avoid late-night={prefs.avoid_late_night} "
                f"(cutoff {prefs.late_night_cutoff_hour}:00)."
            ),
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
        }

    if extracted.intent == CalendarIntentType.CONFIGURE_AUTOMATION:
        ref = (extracted.target_reference or "").lower()
        try:
            if ref == "disable":
                pol = preference_service.disable_all_automation(erp_id)
                return {
                    "answer": f"Disabled all proactive calendar automation (effective level: {pol.effective_level}).",
                    "sources": [],
                    "is_personal_data": True,
                    "timetable_changed": False,
                }
            if extracted.automation_level is not None and ref != "show":
                pol = preference_service.set_automation_policy(erp_id, int(extracted.automation_level), disabled=False)
                return {
                    "answer": f"Updated your calendar automation policy to Level {pol.automation_level} (effective level: {pol.effective_level}).",
                    "sources": [],
                    "is_personal_data": True,
                    "timetable_changed": False,
                }
            pol = preference_service.get_automation_policy(erp_id)
            return {
                "answer": (
                    f"Automation policy: Level {pol.automation_level}, disabled={pol.automation_disabled}, "
                    f"effective level={pol.effective_level} (Level 3 allowed={pol.advanced_automation_allowed})."
                ),
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }
        except AutomationPolicyError as exc:
            _emit_status(status_callback, CalendarPhaseState.FAILED, str(exc))
            return {"answer": str(exc), "sources": [], "is_personal_data": True, "timetable_changed": False}

    if extracted.intent == CalendarIntentType.OPTIMIZE_SCHEDULE:
        _emit_status(status_callback, CalendarPhaseState.EVALUATING, "Analyzing schedule health")
        range_start, range_end = plan_builder._resolve_search_bounds(extracted, now_ist, _IST)
        if range_end - range_start < datetime.timedelta(days=5):
            range_end = range_start + datetime.timedelta(days=7)
        context = _retrieve_context_for_bounds(identity, range_start, range_end, status_callback)
        report = goal_engine.analyze_schedule_optimization(identity, context=context, now_ist=now_ist)
        _emit_status(status_callback, CalendarPhaseState.RECOMMENDATION_READY, report.summary)
        plan = ActionPlan(
            task_id=str(uuid.uuid4()),
            erp_id=erp_id,
            user_role=role,
            intent=CalendarIntentType.OPTIMIZE_SCHEDULE,
            objective=extracted.objective or "Optimize weekly schedule",
            date_range_start=range_start.isoformat(),
            date_range_end=range_end.isoformat(),
            status=PlanStatus.COMPLETED,
            confirmation_required=False,
            conflict_check_required=False,
            conflict_check_passed=True,
            context_fingerprint=context.context_fingerprint,
            recommendations=report.findings,
        )
        plan = plan.model_copy(update={"plan_hash": plan_builder.compute_plan_hash(plan)})
        task = task_store.create_task(plan, thread_id=thread_id)
        lines = [report.summary]
        for idx, f in enumerate(report.findings[:6], start=1):
            lines.append(f"{idx}. [{f.severity.upper()}] {f.title}: {f.description}")
        return {
            "answer": "\n".join(lines),
            "sources": [],
            "is_personal_data": True,
            "action_required": serialize_calendar_plan(task),
            "timetable_changed": False,
        }

    if extracted.intent == CalendarIntentType.CREATE_GOAL:
        target_mins = extracted.target_duration_minutes or extracted.duration_minutes
        if target_mins is None and not extracted.target_sessions:
            return {
                "answer": "How many total hours or sessions should I schedule for this goal (and by what deadline)?",
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }
        total_mins = int(target_mins or (int(extracted.target_sessions or 2) * 60))
        title = (extracted.subject_or_title or extracted.objective or "Study Goal").strip()[:160]
        dl = extracted.deadline_iso
        if dl and len(dl) == 10:
            dl = f"{dl}T23:59:00+05:30"
        try:
            req = CreateGoalRequest(
                title=title,
                subject=extracted.subject_or_title,
                target_minutes=max(15, total_mins),
                target_sessions=extracted.target_sessions,
                deadline_at=dl,
                priority=extracted.goal_priority or 3,
                automation_level=int(extracted.automation_level or 0),
            )
            goal, rev, plan = goal_engine.validate_and_create_goal(identity, req, now_ist=now_ist)
        except (GoalLimitExceededError, GoalStateError, AutomationPolicyError, ValueError) as exc:
            reason = exc.errors()[0]["msg"].removeprefix("Value error, ") if isinstance(exc, ValidationError) else str(exc)
            _emit_status(status_callback, CalendarPhaseState.FAILED, reason)
            return {"answer": reason, "sources": [], "is_personal_data": True, "timetable_changed": False}

        _emit_status(status_callback, CalendarPhaseState.GOAL_CREATED, f"Created goal '{goal.title}'", goal_id=goal.goal_id)
        task: Optional[TaskRecord] = None
        if goal.active_task_id:
            _bind_task_thread(goal.active_task_id, erp_id, thread_id)
            task = task_store.get_task(goal.active_task_id, erp_id, include_expired=True)
        if task is None:
            task = task_store.create_task(plan, thread_id=thread_id)
            goal = goal_store.update_goal(goal.goal_id, erp_id, {"active_task_id": task.task_id})
        _emit_status(
            status_callback,
            CalendarPhaseState.APPROVAL_REQUIRED if plan.confirmation_required else CalendarPhaseState.RECOMMENDATION_READY,
            f"Initial plan ready for '{goal.title}'",
            goal_id=goal.goal_id,
            task_id=task.task_id,
            plan_revision=task.current_revision,
        )
        return {
            "answer": (
                f"Created goal '{goal.title}' ({goal.target_minutes} min total, Rev {rev.revision}). "
                f"{plan.explanation.summary if plan.explanation else ''} "
                "Please approve/confirm to write the proposed sessions to Google Calendar."
            ).strip(),
            "sources": [],
            "is_personal_data": True,
            "action_required": serialize_calendar_plan(task),
            "timetable_changed": False,
        }

    # MANAGE_GOAL or REPLAN_GOAL
    g_action = "replan" if extracted.intent == CalendarIntentType.REPLAN_GOAL else (extracted.goal_action or "status")
    if g_action == "list" or (g_action == "status" and not extracted.goal_ref):
        goals = goal_store.list_goals(erp_id)
        if not goals:
            return {"answer": "You don't have any scheduling goals yet.", "sources": [], "is_personal_data": True, "timetable_changed": False}
        lines = ["Your scheduling goals:"]
        for g in goals:
            lines.append(f"- {g.title} [{_enum_str(g.status)}] — {g.completed_minutes}/{g.target_minutes} min done, {g.scheduled_minutes} min scheduled")
        return {"answer": "\n".join(lines), "sources": [], "is_personal_data": True, "timetable_changed": False}

    target_goal = _resolve_goal_for_user(erp_id, extracted.goal_ref)
    if target_goal is None:
        return {
            "answer": "I couldn't uniquely identify which goal you mean. Please name the goal title or ID.",
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
        }

    if g_action in ("status", "evaluate"):
        g_action = "evaluate"
    elif g_action == "update":
        update_patch: dict[str, Any] = {}
        if extracted.target_duration_minutes is not None:
            update_patch["target_minutes"] = extracted.target_duration_minutes
        elif extracted.duration_minutes is not None:
            update_patch["target_minutes"] = extracted.duration_minutes
        if extracted.target_sessions is not None:
            update_patch["target_sessions"] = extracted.target_sessions
        if extracted.deadline_iso is not None:
            dl = extracted.deadline_iso
            update_patch["deadline_at"] = f"{dl}T23:59:00+05:30" if len(dl) == 10 else dl
        if extracted.goal_priority is not None:
            update_patch["priority"] = extracted.goal_priority
        if extracted.automation_level is not None:
            update_patch["automation_level"] = extracted.automation_level
        if not update_patch:
            return {
                "answer": f"What would you like to update on goal '{target_goal.title}' (target duration, deadline, priority, or automation level)?",
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }
        try:
            updated_res = update_goal_for_user(target_goal.goal_id, erp_id, update_patch)
            ug = updated_res["goal"]
            return {
                "answer": f"Updated goal '{ug['title']}' (target {ug['target_minutes']} min, priority {ug['priority']}).",
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }
        except (GoalNotFoundError, GoalStateError, AutomationPolicyError, ValueError) as exc:
            _emit_status(status_callback, CalendarPhaseState.FAILED, str(exc), goal_id=target_goal.goal_id)
            return {"answer": str(exc), "sources": [], "is_personal_data": True, "timetable_changed": False}

    try:
        res = run_goal_action_for_user(
            target_goal.goal_id,
            identity,
            g_action,
            status_callback=status_callback,
            thread_id=thread_id,
            now_ist=now_ist,
        )
    except (GoalNotFoundError, GoalStateError, GoalRevisionMismatchError, GoalExpiredError, AutomationPolicyError) as exc:
        _emit_status(status_callback, CalendarPhaseState.FAILED, str(exc), goal_id=target_goal.goal_id)
        return {"answer": str(exc), "sources": [], "is_personal_data": True, "timetable_changed": False}

    return {
        "answer": str(res.get("message") or f"Completed '{g_action}' on goal '{target_goal.title}'."),
        "sources": [],
        "is_personal_data": True,
        **({"action_required": res["action_required"]} if res.get("action_required") else {}),
        "timetable_changed": False,
    }


def get_preferences_view_for_user(erp_id: str) -> dict[str, Any]:
    return serialize_preferences(preference_service.get_preferences(erp_id))


def update_preferences_for_user(erp_id: str, raw_payload: dict[str, Any]) -> dict[str, Any]:
    norm = _normalize_preferences_patch(raw_payload)
    patch = SchedulingPreferencesUpdate.model_validate(norm)
    updated = preference_service.upsert_preferences(erp_id, patch)
    return serialize_preferences(updated)


def reset_preferences_for_user(erp_id: str) -> dict[str, Any]:
    preference_service.delete_preferences(erp_id)
    return serialize_preferences(preference_service.get_preferences(erp_id))


def reset_learned_preferences_for_user(erp_id: str) -> dict[str, Any]:
    return serialize_preferences(preference_service.reset_learned_preferences(erp_id))


def get_automation_policy_view_for_user(erp_id: str) -> dict[str, Any]:
    return preference_service.get_automation_policy(erp_id).model_dump()


def update_automation_policy_for_user(
    erp_id: str,
    automation_level: int,
    automation_disabled: Optional[bool] = None,
) -> dict[str, Any]:
    pol = preference_service.set_automation_policy(
        erp_id,
        automation_level,
        disabled=bool(automation_disabled) if automation_disabled is not None else False,
    )
    return pol.model_dump()


def disable_automation_for_user(erp_id: str) -> dict[str, Any]:
    return preference_service.disable_all_automation(erp_id).model_dump()


_GOALS_OPT_CACHE_LOCK = threading.Lock()
_GOALS_OPT_CACHE: dict[str, tuple[float, tuple[Any, ...], list[dict[str, Any]]]] = {}
_GOALS_OPT_CACHE_TTL_S = 180.0
_GOALS_OPT_CACHE_MAX = 256


def invalidate_goals_optimization_cache(erp_id: str | None = None) -> None:
    with _GOALS_OPT_CACHE_LOCK:
        if erp_id is None:
            _GOALS_OPT_CACHE.clear()
        else:
            _GOALS_OPT_CACHE.pop(str(erp_id), None)


def get_goals_dashboard_for_user(
    erp_id: str,
    *,
    status_filter: Optional[GoalStatus] = None,
    role: str = "student",
    include_calendar: bool = False,
) -> dict[str, Any]:
    all_goals = goal_store.list_goals(erp_id)
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    has_overdue = False
    for g in all_goals:
        if g.status in (GoalStatus.ACTIVE, GoalStatus.PAUSED, GoalStatus.BLOCKED) and g.expires_at:
            exp_dt = goal_store._parse_dt(g.expires_at)
            if exp_dt is not None and exp_dt <= now_utc:
                has_overdue = True
                break
    if has_overdue and goal_store.expire_overdue_goals(erp_id, now=now_utc) > 0:
        all_goals = goal_store.list_goals(erp_id)
    goals = [g for g in all_goals if g.status == status_filter] if status_filter is not None else all_goals

    pending_approvals: list[dict[str, Any]] = []
    action_history: list[dict[str, Any]] = []
    revs_by_goal = goal_store.list_revisions_for_user(erp_id, limit_per_goal=10) if all_goals else {}
    for g in all_goals:
        for rev in revs_by_goal.get(g.goal_id, ()):
            if rev.approval_status == "PENDING" and rev.revision == g.current_revision:
                pending_approvals.append(serialize_goal_revision(rev))
            action_history.append({
                "id": rev.id or f"{g.goal_id}-rev-{rev.revision}",
                "goal_id": g.goal_id,
                "action_type": rev.trigger_type,
                "status": rev.approval_status.lower(),
                "summary": rev.reason_summary or f"{g.title} (Rev {rev.revision})",
                "error": None,
                "created_at": rev.created_at,
            })

    prefs = preference_service.get_preferences(erp_id)
    policy_obj = preference_service._to_policy(prefs)
    policy = policy_obj.model_dump()

    goal_fingerprint = tuple((g.goal_id, g.current_revision, g.status.value) for g in all_goals)
    now_mono = time.monotonic()
    recommendations: list[dict[str, Any]] | None = None
    if not include_calendar:
        with _GOALS_OPT_CACHE_LOCK:
            cached = _GOALS_OPT_CACHE.get(erp_id)
            if cached and cached[1] == goal_fingerprint and (now_mono - cached[0]) < _GOALS_OPT_CACHE_TTL_S:
                recommendations = list(cached[2])

    if recommendations is None:
        try:
            opt_kwargs: dict[str, Any] = {}
            if goal_engine.analyze_schedule_optimization is goal_engine._ORIG_ANALYZE_SCHEDULE_OPTIMIZATION:
                opt_kwargs = {
                    "preferences": prefs,
                    "automation_policy": policy_obj,
                    "include_calendar_metadata": include_calendar,
                }
            report = goal_engine.analyze_schedule_optimization(
                {"erp_id": erp_id, "role": role},
                goals=all_goals,
                include_calendar=include_calendar,
                **opt_kwargs,
            )
            recommendations = [_serialize_recommendation(f) for f in report.findings]
            with _GOALS_OPT_CACHE_LOCK:
                if len(_GOALS_OPT_CACHE) >= _GOALS_OPT_CACHE_MAX:
                    _GOALS_OPT_CACHE.clear()
                _GOALS_OPT_CACHE[erp_id] = (now_mono, goal_fingerprint, list(recommendations))
        except Exception:
            recommendations = []

    notifs = [n.model_dump() for n in goal_store.list_notifications(erp_id, unread_only=False, limit=30)]

    return {
        "goals": [serialize_goal(g) for g in goals],
        "pending_approvals": pending_approvals,
        "recommendations": recommendations,
        "notifications": notifs,
        "action_history": sorted(action_history, key=lambda x: str(x.get("created_at") or ""), reverse=True)[:30],
        "automation_policy": policy,
    }


def create_goal_for_user(identity: Any, raw_payload: dict[str, Any]) -> dict[str, Any]:
    payload = dict(raw_payload)
    constraints = dict(payload.get("constraints") or {})
    pref_sess = payload.pop("preferred_session_minutes", None)
    sess = pref_sess if pref_sess is not None else constraints.get("session_minutes") or constraints.get("preferred_session_minutes")
    if sess is not None:
        constraints["preferred_session_minutes"] = int(sess)
        constraints["session_minutes"] = int(sess)
    if constraints:
        payload["constraints"] = constraints
    req = CreateGoalRequest.model_validate(payload)
    goal, rev, plan = goal_engine.validate_and_create_goal(identity, req)
    return {
        "goal": serialize_goal(goal),
        "revision": serialize_goal_revision(rev),
        "plan": plan.to_preview_payload(),
    }


def get_goal_detail_for_user(goal_id: str, erp_id: str) -> dict[str, Any]:
    goal = goal_store.get_goal(goal_id, erp_id)
    if goal is None:
        raise GoalNotFoundError("Scheduling goal not found.")
    revs = [serialize_goal_revision(r) for r in goal_store.list_goal_revisions(goal_id, erp_id)]
    notifs = [n.model_dump() for n in goal_store.list_notifications(erp_id, limit=50) if n.goal_id == goal_id]
    pending = next((r for r in revs if r["revision"] == goal.current_revision and r["approval_status"] == "pending"), None)
    return {
        "goal": serialize_goal(goal),
        "revisions": revs,
        "pending_revision": pending,
        "notifications": notifs,
    }


def update_goal_for_user(goal_id: str, erp_id: str, raw_payload: dict[str, Any]) -> dict[str, Any]:
    goal = goal_store.get_goal(goal_id, erp_id)
    if goal is None:
        raise GoalNotFoundError("Scheduling goal not found.")
    payload = dict(raw_payload)
    pref_sess = payload.pop("preferred_session_minutes", None)
    if pref_sess is not None or "constraints" in payload:
        constraints = dict(goal.constraints or {})
        constraints.update(payload.get("constraints") or {})
        sess = pref_sess if pref_sess is not None else constraints.get("session_minutes") or constraints.get("preferred_session_minutes")
        if sess is not None:
            constraints["preferred_session_minutes"] = int(sess)
            constraints["session_minutes"] = int(sess)
        payload["constraints"] = constraints
    if "automation_level" in payload and payload["automation_level"] is not None:
        lvl = int(payload["automation_level"])
        pol = preference_service.get_automation_policy(erp_id)
        if lvl == 3 and not pol.advanced_automation_allowed:
            raise AutomationPolicyError("Level 3 advanced automation is disabled by server configuration.")
    req = UpdateGoalRequest.model_validate(payload)
    updated = goal_store.update_goal(goal_id, erp_id, req)
    return {"goal": serialize_goal(updated)}


def run_goal_action_for_user(
    goal_id: str,
    identity: Any,
    action: str,
    *,
    revision: Optional[int] = None,
    reason: Optional[str] = None,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
    thread_id: Optional[str] = None,
    now_ist: Optional[datetime.datetime] = None,
) -> dict[str, Any]:
    _, erp_id = _identity_role_and_erp(identity)
    goal = goal_store.get_goal(goal_id, erp_id)
    if goal is None:
        raise GoalNotFoundError("Scheduling goal not found.")

    if goal.status == GoalStatus.EXPIRED:
        raise GoalExpiredError("This scheduling goal has expired.")
    if goal.deadline_at:
        dl_dt = _safe_parse_iso(goal.deadline_at)
        if dl_dt is not None and dl_dt <= datetime.datetime.now(datetime.timezone.utc) and action in ("approve", "replan", "resume"):
            raise GoalExpiredError("Goal deadline has passed.")

    act = action.strip().lower()
    if act == "pause":
        updated = goal_store.transition_goal_status(goal_id, erp_id, GoalStatus.PAUSED, reason=reason)
        return {"goal": serialize_goal(updated), "message": f"Paused goal '{updated.title}'."}
    if act == "resume":
        updated = goal_store.transition_goal_status(goal_id, erp_id, GoalStatus.ACTIVE, reason=reason)
        return {"goal": serialize_goal(updated), "message": f"Resumed goal '{updated.title}'."}
    if act == "cancel":
        updated = goal_store.transition_goal_status(goal_id, erp_id, GoalStatus.CANCELLED, reason=reason)
        if updated.active_task_id:
            try:
                task_store.cancel_task(updated.active_task_id, erp_id)
            except Exception:
                pass
        return {"goal": serialize_goal(updated), "message": f"Cancelled goal '{updated.title}'."}
    if act == "evaluate":
        _emit_status(status_callback, CalendarPhaseState.EVALUATING, f"Evaluating '{goal.title}'", goal_id=goal_id)
        updated, progress, summary_dict = goal_engine.evaluate_goal_progress(goal_id, identity, now_ist=now_ist)
        _emit_status(status_callback, CalendarPhaseState.GOAL_PROGRESS_UPDATED, f"Updated progress for '{updated.title}'", goal_id=goal_id)
        return {
            "goal": serialize_goal(updated),
            "progress": progress.model_dump(),
            "evaluation": summary_dict,
            "message": f"Goal '{updated.title}': {progress.completed_minutes}/{progress.target_minutes} min completed ({progress.remaining_minutes} min remaining).",
        }
    if act == "replan":
        _emit_status(status_callback, CalendarPhaseState.REPLANNING, f"Replanning '{goal.title}'", goal_id=goal_id)
        res = goal_engine.replan_goal(goal_id, identity, trigger_type="manual_replan", now_ist=now_ist)
        action_card = None
        if res.goal.active_task_id:
            _bind_task_thread(res.goal.active_task_id, erp_id, thread_id)
            t = task_store.get_task(res.goal.active_task_id, erp_id, include_expired=True)
            if t is not None:
                if res.replanned and res.plan and not res.plan.confirmation_required and int(res.goal.automation_level) >= 2:
                    if calendar_sync_enabled() and _check_calendar_write_link(erp_id)[0]:
                        exec_out = _handle_confirm(
                            t,
                            identity,
                            expected_revision=t.current_revision,
                            expected_plan_hash=t.plan_hash,
                            status_callback=status_callback,
                        )
                        latest_g = goal_store.get_goal(goal_id, erp_id) or res.goal
                        return {
                            "goal": serialize_goal(latest_g),
                            "replan": res.model_dump(),
                            "action_required": exec_out.get("action_required"),
                            "message": exec_out.get("answer") or res.explanation.summary,
                        }
                action_card = serialize_calendar_plan(t)
        return {
            "goal": serialize_goal(res.goal),
            "replan": {
                "replanned": res.replanned,
                "status": res.status,
                "explanation": serialize_explanation(res.explanation),
                "revision": serialize_goal_revision(res.revision_record) if res.revision_record else None,
            },
            **({"action_required": action_card} if action_card else {}),
            "message": res.explanation.summary,
        }
    if act == "approve":
        target_rev = revision if revision is not None else goal.current_revision
        if target_rev != goal.current_revision:
            raise GoalRevisionMismatchError(f"Expected goal revision {goal.current_revision}, got {target_rev}.")
        revs = goal_store.list_goal_revisions(goal_id, erp_id)
        rev_rec = next((r for r in revs if r.revision == target_rev), None)
        if rev_rec is None or rev_rec.approval_status != "PENDING":
            raise GoalRevisionMismatchError(f"Goal revision {target_rev} is not pending approval.")
        exec_payload: Optional[dict[str, Any]] = None
        if goal.active_task_id:
            task = task_store.get_task(goal.active_task_id, erp_id, include_expired=True)
            if task is not None:
                exec_payload = _handle_confirm(
                    task,
                    identity,
                    expected_revision=task.current_revision,
                    expected_plan_hash=task.plan_hash,
                    status_callback=status_callback,
                )
                act_req = exec_payload.get("action_required") if isinstance(exec_payload, dict) else None
                if isinstance(act_req, dict) and act_req.get("type") == "connect_required":
                    raise GoalStateError(str(exec_payload.get("answer") or "Google Calendar connection required."))
                ans_text = str((exec_payload or {}).get("answer") or "")
                if "sync is disabled" in ans_text.lower():
                    raise GoalStateError(ans_text)
            latest = task_store.get_task(goal.active_task_id, erp_id, include_expired=True)
            if latest is None or latest.status != PlanStatus.COMPLETED:
                if isinstance(exec_payload, dict) and exec_payload.get("action_required"):
                    return {"goal": serialize_goal(goal_store.get_goal(goal_id, erp_id) or goal),
                            "revision": target_rev, "action_required": exec_payload["action_required"],
                            "message": exec_payload.get("answer") or "Calendar changes did not complete."}
                raise GoalStateError("The calendar plan did not complete. Review the plan before retrying.")
        try:
            _ = goal_store.approve_goal_revision(goal_id, erp_id, expected_revision=target_rev)
        except (GoalRevisionMismatchError, GoalStateError):
            pass
        updated_goal = goal_store.get_goal(goal_id, erp_id) or goal
        return {
            "goal": serialize_goal(updated_goal),
            "revision": target_rev,
            **({"action_required": exec_payload.get("action_required")} if exec_payload else {}),
            "message": (exec_payload or {}).get("answer") or f"Approved plan revision {target_rev} for '{updated_goal.title}'.",
        }
    if act == "reject":
        target_rev = revision if revision is not None else goal.current_revision
        if target_rev != goal.current_revision:
            raise GoalRevisionMismatchError(f"Expected goal revision {goal.current_revision}, got {target_rev}.")
        rejected_rev = goal_store.reject_goal_revision(goal_id, erp_id, expected_revision=target_rev, reason=reason)
        if goal.active_task_id:
            try:
                task_store.cancel_task(goal.active_task_id, erp_id)
            except Exception:
                pass
        updated_goal = goal_store.get_goal(goal_id, erp_id) or goal
        return {
            "goal": serialize_goal(updated_goal),
            "revision": target_rev,
            "revision_record": serialize_goal_revision(rejected_rev),
            "message": f"Rejected plan revision {target_rev} for '{updated_goal.title}'.",
        }
    raise GoalStateError(f"Unsupported goal action '{action}'.")


def mark_goal_notification_read_for_user(notification_id: str, erp_id: str) -> dict[str, Any]:
    rec = goal_store.mark_notification_read(notification_id, erp_id)
    return rec.model_dump()


def list_goal_notifications_for_user(
    erp_id: str,
    *,
    unread_only: bool = False,
    limit: int = 50,
) -> dict[str, Any]:
    notifs = goal_store.list_notifications(erp_id, unread_only=unread_only, limit=limit)
    return {"notifications": [n.model_dump() for n in notifs]}


def get_goal_progress_for_user(goal_id: str, erp_id: str) -> dict[str, Any]:
    goal = goal_store.get_goal(goal_id, erp_id)
    if goal is None:
        raise GoalNotFoundError("Scheduling goal not found.")
    remaining = max(0, goal.target_minutes - goal.completed_minutes)
    pct = round(min(100.0, (goal.completed_minutes / goal.target_minutes) * 100.0), 1) if goal.target_minutes > 0 else 0.0
    return {
        "goal_id": goal.goal_id,
        "title": goal.title,
        "status": _enum_str(goal.status),
        "target_minutes": goal.target_minutes,
        "completed_minutes": goal.completed_minutes,
        "scheduled_minutes": goal.scheduled_minutes,
        "remaining_minutes": remaining,
        "completion_percent": pct,
        "target_sessions": goal.target_sessions,
    }


def get_goal_recommendations_for_user(goal_id: str, identity: Any) -> dict[str, Any]:
    _, erp_id = _identity_role_and_erp(identity)
    goal = goal_store.get_goal(goal_id, erp_id)
    if goal is None:
        raise GoalNotFoundError("Scheduling goal not found.")
    report = goal_engine.analyze_schedule_optimization(identity, goals=[goal])
    return {
        "goal_id": goal_id,
        "summary": report.summary,
        "overall_health": report.overall_health,
        "recommendations": [_serialize_recommendation(f) for f in report.findings],
    }


def get_goal_pending_approval_for_user(goal_id: str, erp_id: str) -> dict[str, Any]:
    goal = goal_store.get_goal(goal_id, erp_id)
    if goal is None:
        raise GoalNotFoundError("Scheduling goal not found.")
    revs = goal_store.list_goal_revisions(goal_id, erp_id, limit=15)
    pending = next(
        (serialize_goal_revision(r) for r in revs if r.revision == goal.current_revision and r.approval_status == "PENDING"),
        None,
    )
    return {
        "goal_id": goal_id,
        "current_revision": goal.current_revision,
        "pending_approval": pending,
    }


def get_goal_history_for_user(goal_id: str, erp_id: str, *, limit: int = 30) -> dict[str, Any]:
    goal = goal_store.get_goal(goal_id, erp_id)
    if goal is None:
        raise GoalNotFoundError("Scheduling goal not found.")
    revs = goal_store.list_goal_revisions(goal_id, erp_id, limit=limit)
    history = [
        {
            "id": r.id or f"{goal.goal_id}-rev-{r.revision}",
            "goal_id": goal.goal_id,
            "revision": r.revision,
            "action_type": r.trigger_type,
            "status": str(r.approval_status or "pending").lower(),
            "summary": r.reason_summary or f"{goal.title} (Rev {r.revision})",
            "error": None,
            "created_at": r.created_at,
        }
        for r in revs
    ]
    return {
        "goal_id": goal_id,
        "revisions": [serialize_goal_revision(r) for r in revs],
        "history": history,
    }


# ---------------------------------------------------------------------------
# Phase 4 Conversational Collaborative Scheduling, Bookings & Shared Events
# ---------------------------------------------------------------------------

_PHASE4_DAY_NAMES = {
    "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
}


def _slot_period_bounds(period: Optional[str]) -> tuple[int, int]:
    if period == "morning":
        return (6, 12)
    if period == "afternoon":
        return (12, 17)
    if period == "evening":
        return (17, 23)
    return (0, 24)


def _filter_slot_options(
    options: list[FreeSlotOption],
    *,
    day_filter: Optional[str] = None,
    period_filter: Optional[str] = None,
    hhmm: Optional[str] = None,
) -> list[FreeSlotOption]:
    filtered: list[FreeSlotOption] = []
    min_h, max_h = _slot_period_bounds(period_filter)
    for opt in options:
        st_dt = _safe_parse_iso(opt.start_iso)
        if st_dt is None:
            continue
        st_local = st_dt.astimezone(_IST)
        if day_filter:
            df = day_filter.strip().lower()
            if df in _PHASE4_DAY_NAMES:
                if st_local.weekday() != _PHASE4_DAY_NAMES[df]:
                    continue
            elif opt.date != df:
                continue
        if period_filter and period_filter != "any":
            if not (min_h <= st_local.hour < max_h):
                continue
        if hhmm:
            if st_local.strftime("%H:%M") != hhmm:
                continue
        filtered.append(opt)
    return filtered


def _convert_faculty_slots_to_options(
    fac_res: dict[str, Any],
    *,
    duration_minutes: int,
) -> list[FreeSlotOption]:
    out: list[FreeSlotOption] = []
    raw_slots = list(fac_res.get("available_slots") or fac_res.get("slots") or [])
    for idx, raw in enumerate(raw_slots):
        slot = raw.model_dump(mode="json") if hasattr(raw, "model_dump") else dict(raw)
        start_iso = str(slot.get("start_iso") or slot.get("start_at") or "")
        end_iso = str(slot.get("end_iso") or slot.get("end_at") or "")
        if not start_iso or not end_iso:
            continue
        date_str = str(slot.get("date") or start_iso[:10])
        oh_aligned = bool(slot.get("office_hours_aligned", False))
        src = str(slot.get("source") or ("office_hours" if oh_aligned else "working_hours"))
        score = float(slot.get("score") or (95.0 if oh_aligned else 80.0 - idx * 0.5))
        reason = str(
            slot.get("explanation")
            or slot.get("reason")
            or ("Faculty published office hours" if oh_aligned else "Available working hours window")
        )
        out.append(
            FreeSlotOption(
                slot_id=f"fac_slot_{idx}_{date_str}",
                date=date_str,
                start_iso=start_iso,
                end_iso=end_iso,
                duration_minutes=int(slot.get("duration_minutes") or duration_minutes),
                score=score,
                reason=reason,
                preferred_window_match=oh_aligned or (src == "office_hours"),
                buffer_ok=True,
                conflicts_checked_complete=(str(fac_res.get("completeness") or "") == "complete"),
            )
        )
    return out


def _convert_common_candidates_to_options(common_res: dict[str, Any], *, duration_minutes: int) -> list[FreeSlotOption]:
    out: list[FreeSlotOption] = []
    for idx, raw in enumerate(list(common_res.get("candidates") or [])):
        cand = raw.model_dump(mode="json") if hasattr(raw, "model_dump") else dict(raw)
        start_iso = str(cand.get("start_iso") or cand.get("start_at") or "")
        end_iso = str(cand.get("end_iso") or cand.get("end_at") or "")
        if not start_iso or not end_iso:
            continue
        date_str = str(cand.get("date") or start_iso[:10])
        avail_cnt = int(cand.get("available_participant_count") or cand.get("available_count") or 0)
        tot_cnt = int(cand.get("total_participant_count") or cand.get("total_count") or 0)
        expl = cand.get("explanation")
        reasons = ", ".join(str(r) for r in (cand.get("reason_codes") or cand.get("rank_reasons") or [])[:2])
        summary_reason = f"{avail_cnt}/{tot_cnt} free" + (f" · {expl or reasons}" if (expl or reasons) else "")
        out.append(
            FreeSlotOption(
                slot_id=f"grp_slot_{idx}_{date_str}",
                date=date_str,
                start_iso=start_iso,
                end_iso=end_iso,
                duration_minutes=int(cand.get("duration_minutes") or duration_minutes),
                score=float(cand.get("score") or (100.0 - idx)),
                reason=summary_reason,
                preferred_window_match=bool(cand.get("all_required_available", cand.get("required_available", True))),
                buffer_ok=True,
                conflicts_checked_complete=(str(common_res.get("completeness") or "") == "complete"),
            )
        )
    return out


def _build_booking_confirmation_plan(
    *,
    task_id: str,
    erp_id: str,
    role: str,
    intent: CalendarIntentType,
    objective: str,
    chosen: FreeSlotOption,
    draft: BookingDraft,
    revision: int = 1,
    warnings: Optional[list[str]] = None,
) -> ActionPlan:
    is_group = draft.booking_type == "group_meeting"
    act_type = ActionType.CREATE_GROUP_MEETING if is_group else ActionType.PROPOSE_APPOINTMENT
    st_dt = _safe_parse_iso(chosen.start_iso)
    en_dt = _safe_parse_iso(chosen.end_iso)
    s_hhmm = st_dt.astimezone(_IST).strftime("%H:%M") if st_dt else chosen.start_iso[11:16]
    e_hhmm = en_dt.astimezone(_IST).strftime("%H:%M") if en_dt else chosen.end_iso[11:16]
    title = draft.title or (
        f"Meeting with {draft.faculty_name}" if draft.faculty_name else objective or "Appointment"
    )
    updated_draft = draft.model_copy(
        update={
            "title": title,
            "start_at": chosen.start_iso,
            "end_at": chosen.end_iso,
            "duration_minutes": chosen.duration_minutes,
        }
    )
    input_params: dict[str, Any] = {
        "booking_type": updated_draft.booking_type,
        "title": title,
        "start_at": chosen.start_iso,
        "end_at": chosen.end_iso,
        "host_erp_id": updated_draft.host_erp_id,
        "participant_erp_ids": list(updated_draft.participant_erp_ids),
        "location": updated_draft.location,
        "create_meet_link": updated_draft.create_meet_link,
    }
    action = PlannedAction(
        action_id="book_slot_1",
        action_type=act_type,
        tool_name=plan_builder.ACTION_TO_TOOL_NAME[act_type],
        description=f"{title} on {chosen.date} {s_hhmm}–{e_hhmm}",
        input_params=input_params,
        expected_result="Booking created and verified",
        changes_external_state=True,
        requires_confirmation=True,
        verification_method="booking_record_check",
        preview_detail={
            "action_type": act_type.value,
            "title": title,
            "date": chosen.date,
            "start_time": s_hhmm,
            "end_time": e_hhmm,
            "duration_minutes": chosen.duration_minutes,
            "calendar_id": "primary",
            "location": updated_draft.location,
            "attendees": [p.get("display_name") or p.get("full_name") or p.get("erp_id") for p in updated_draft.participants if isinstance(p, dict)],
            "conflict_status": "clear",
            "reason": chosen.reason,
        },
    )
    plan = ActionPlan(
        task_id=task_id,
        erp_id=erp_id,
        user_role=role,
        intent=intent,
        objective=objective or title,
        date_range_start=chosen.start_iso,
        date_range_end=chosen.end_iso,
        planned_actions=[action],
        conflict_check_passed=True,
        confirmation_required=True,
        status=PlanStatus.WAITING_FOR_CONFIRMATION,
        verification_requirements=["booking_record_check"],
        revision=revision,
        affected_count=1,
        warnings=list(warnings or []),
        booking_draft=updated_draft,
    )
    return plan_builder._finalize_plan(plan)


def _format_slot_list_message(header: str, slots: list[FreeSlotOption], *, prompt: str) -> str:
    lines = [header, ""]
    for idx, alt in enumerate(slots[:8], start=1):
        st = _safe_parse_iso(alt.start_iso)
        en = _safe_parse_iso(alt.end_iso)
        if st and en:
            st_l = st.astimezone(_IST)
            en_l = en.astimezone(_IST)
            day_lbl = st_l.strftime("%a %Y-%m-%d")
            span = f"{st_l.strftime('%I:%M %p').lstrip('0')} – {en_l.strftime('%I:%M %p').lstrip('0')}"
        else:
            day_lbl = alt.date
            span = f"{alt.start_iso} – {alt.end_iso}"
        lines.append(f"{idx}. {day_lbl}, {span} ({alt.duration_minutes} min) — {alt.reason}")
    lines.extend(["", prompt])
    return "\n".join(lines)


def _handle_phase4_slot_pick(
    task: TaskRecord,
    identity: Any,
    chosen: FreeSlotOption,
    *,
    now_ist: datetime.datetime,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
) -> dict[str, Any]:
    role, erp_id = _identity_role_and_erp(identity)
    plan = task.current_plan
    draft = plan.booking_draft or BookingDraft(booking_type="faculty_appointment", title=plan.objective)
    new_plan = _build_booking_confirmation_plan(
        task_id=task.task_id,
        erp_id=erp_id,
        role=role,
        intent=plan.intent,
        objective=plan.objective,
        chosen=chosen,
        draft=draft,
        revision=task.current_revision + 1,
        warnings=plan.warnings,
    )
    updated = task_store.update_plan_revision(task.task_id, erp_id, new_plan)
    _emit_status(
        status_callback,
        CalendarPhaseState.BOOKING_PROPOSED,
        "Prepared booking confirmation preview",
        task_id=updated.task_id,
        plan_revision=updated.current_revision,
    )
    return {
        "answer": _format_plan_answer(updated),
        "sources": [],
        "is_personal_data": True,
        "action_required": serialize_calendar_plan(updated),
        "timetable_changed": False,
    }


def _handle_phase4_followup(
    task: TaskRecord,
    extracted: ExtractedIntent,
    identity: Any,
    query: str,
    *,
    now_ist: datetime.datetime,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
) -> dict[str, Any]:
    role, erp_id = _identity_role_and_erp(identity)
    plan = task.current_plan
    draft = plan.booking_draft or BookingDraft(booking_type="faculty_appointment", title=plan.objective)
    alts = list(plan.alternatives or [])

    if extracted.followup_action == "select_slot":
        chosen: Optional[FreeSlotOption] = None
        if extracted.selected_slot_index is not None and 0 <= extracted.selected_slot_index < len(alts):
            chosen = alts[extracted.selected_slot_index]
        elif extracted.selected_time_hhmm:
            matches = _filter_slot_options(
                alts,
                day_filter=extracted.slot_filter_day or draft.slot_filter_day,
                period_filter=extracted.slot_filter_period or draft.slot_filter_period,
                hhmm=extracted.selected_time_hhmm,
            )
            if not matches:
                matches = _filter_slot_options(alts, hhmm=extracted.selected_time_hhmm)
            if matches:
                chosen = matches[0]
        if chosen is not None:
            return _handle_phase4_slot_pick(
                task, identity, chosen, now_ist=now_ist, status_callback=status_callback
            )
        return {
            "answer": _format_slot_list_message(
                f"I didn't see an available slot at {extracted.selected_time_hhmm or 'that choice'}.",
                alts,
                prompt="Please reply with one of the listed times or slot numbers to confirm.",
            ),
            "sources": [],
            "is_personal_data": True,
            "action_required": serialize_calendar_plan(task),
            "timetable_changed": False,
        }

    # Narrow options by day / time-of-day while preserving draft metadata & participants.
    day_f = extracted.slot_filter_day or draft.slot_filter_day
    period_f = extracted.slot_filter_period or draft.slot_filter_period
    narrowed = _filter_slot_options(alts, day_filter=day_f, period_filter=period_f)
    if not narrowed and alts:
        narrowed = alts
        warn_msg = "No slots matched that exact filter; showing the closest available options instead."
    else:
        warn_msg = ""

    next_draft = draft.model_copy(update={"slot_filter_day": day_f, "slot_filter_period": period_f})
    clarify_msg = _format_slot_list_message(
        f"Filtered options for {next_draft.faculty_name or 'your meeting'}"
        + (f" ({day_f or ''} {period_f or ''})".strip() and f" ({' '.join(x for x in (day_f, period_f) if x)})" or "")
        + ":",
        narrowed,
        prompt="Which time works best for you? (For example, say '2 PM' or 'option 1'.)",
    )
    if warn_msg:
        clarify_msg = f"{warn_msg}\n\n{clarify_msg}"

    new_plan = plan_builder._finalize_plan(
        plan.model_copy(
            update={
                "revision": task.current_revision + 1,
                "alternatives": narrowed,
                "clarification_needed": True,
                "clarification_question": clarify_msg,
                "confirmation_required": False,
                "planned_actions": [],
                "status": PlanStatus.WAITING_FOR_CLARIFICATION,
                "booking_draft": next_draft,
            }
        )
    )
    updated = task_store.update_plan_revision(task.task_id, erp_id, new_plan)
    _emit_status(
        status_callback,
        CalendarPhaseState.WAITING_FOR_CLARIFICATION,
        "Narrowed available meeting slots",
        task_id=updated.task_id,
        plan_revision=updated.current_revision,
    )
    return {
        "answer": clarify_msg,
        "sources": [],
        "is_personal_data": True,
        "action_required": serialize_calendar_plan(updated),
        "timetable_changed": False,
    }


def _handle_direct_booking_action(
    calendar_action: dict[str, Any],
    identity: Any,
    *,
    task: Optional[TaskRecord] = None,
    now_ist: datetime.datetime,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
) -> dict[str, Any]:
    from . import booking_service, booking_store

    booking_id = str(
        calendar_action.get("bookingId")
        or calendar_action.get("booking_id")
        or (task.current_plan.booking_draft.booking_id if task and task.current_plan.booking_draft else "")
        or ""
    ).strip()
    start_at = str(calendar_action.get("startAt") or calendar_action.get("start_at") or "").strip()
    end_at = str(calendar_action.get("endAt") or calendar_action.get("end_at") or "").strip()
    reason = calendar_action.get("reason") or calendar_action.get("note")
    decision = str(calendar_action.get("decision") or "reschedule").strip().lower()
    raw_brev = calendar_action.get("bookingRevision")
    if raw_brev is None:
        raw_brev = calendar_action.get("booking_revision")
    expected_brev = int(raw_brev) if raw_brev is not None else None
    if not booking_id or (decision == "reschedule" and not start_at):
        return {
            "answer": "Rescheduling requires bookingId and startAt.",
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
        }
    try:
        from ..google_calendar import writer

        curr = booking_store.get_appointment(booking_id, str(identity.get("erp_id") if isinstance(identity, dict) else getattr(identity, "erp_id", "") or ""))
        if decision == "reschedule" and not end_at:
            new_st_dt = _safe_parse_iso(start_at)
            if new_st_dt is None:
                return {
                    "answer": "Rescheduling requires a valid startAt ISO timestamp.",
                    "sources": [],
                    "is_personal_data": True,
                    "timetable_changed": False,
                }
            orig_st = _safe_parse_iso(curr.start_at)
            orig_en = _safe_parse_iso(curr.end_at)
            dur_delta = (orig_en - orig_st) if (orig_st and orig_en and orig_en > orig_st) else datetime.timedelta(minutes=30)
            end_at = (new_st_dt + dur_delta).isoformat()
        explicit_sync = calendar_action.get("sync_to_google")
        do_sync = (
            bool(writer.authorize_booking_write_owner(curr.organizer_erp_id, host_erp_id=curr.host_erp_id).get("authorized"))
            if explicit_sync is None
            else bool(explicit_sync)
        )
        if decision == "confirm":
            phase, done = CalendarPhaseState.BOOKING_CONFIRMED, "Confirmed"
            appt = booking_service.confirm_booking(
                identity, booking_id, expected_revision=expected_brev, sync_to_google=do_sync,
            )
            if appt.status.value.lower() in {"pending_confirmation", "proposed"}:
                phase, done = CalendarPhaseState.BOOKING_PROPOSED, "Waiting for other approvals for"
        elif decision == "cancel":
            phase, done = CalendarPhaseState.BOOKING_CANCELLED, "Cancelled"
            appt = booking_service.cancel_booking(
                identity, booking_id, expected_revision=expected_brev,
                reason=str(reason) if reason else None, sync_to_google=do_sync,
            )
        else:
            phase, done = CalendarPhaseState.BOOKING_RESCHEDULED, "Rescheduled"
            appt = booking_service.reschedule_booking(
                identity,
                booking_id,
                new_start_at_iso=start_at,
                new_end_at_iso=end_at,
                expected_revision=expected_brev,
                reason=str(reason) if reason else None,
                sync_to_google=do_sync,
            )
        _emit_status(
            status_callback,
            phase,
            f"{done} {appt.title}" + (f" to {appt.start_at}" if decision == "reschedule" else ""),
            task_id=task.task_id if task else None,
            plan_revision=task.current_revision if task else None,
        )
        meta = appt.metadata if isinstance(appt.metadata, dict) else {}
        cal_link = meta.get("google_html_link") or meta.get("html_link")
        if not cal_link and appt.google_event_id:
            cal_link = f"https://calendar.google.com/calendar/event?eid={appt.google_event_id}"
        appt_status = appt.status.value.lower()
        return {
            "answer": (
                f"Rescheduled '{appt.title}' to {appt.start_at} – {appt.end_at}." if decision == "reschedule"
                else f"{done} '{appt.title}'."
            ),
            "sources": [],
            "is_personal_data": True,
            "action_required": {
                "type": "booking",
                "event_title": appt.title,
                "booking_id": appt.booking_id,
                "booking_revision": appt.revision,
                "booking_status": appt_status,
                "status": appt_status,
                **_booking_span_fields(appt.start_at, appt.end_at),
                "faculty_name": _appointment_host_name(appt),
                "location": appt.location,
                "meeting_link": appt.meeting_link,
                "calendar_link": cal_link,
                "participants": [_serialize_booking_participant(p) for p in appt.participants],
            },
            "timetable_changed": False,
        }
    except (booking_service.BookingExecutionError, booking_store.BookingStoreError) as exc:
        return {
            "answer": str(exc),
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
        }


def _handle_phase4_intent(
    extracted: ExtractedIntent,
    identity: Any,
    query: str,
    *,
    thread_id: Optional[str],
    active_task: Optional[TaskRecord],
    now_ist: datetime.datetime,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
) -> dict[str, Any]:
    from . import availability_service, booking_service, booking_store, directory_service, shared_events_service
    from .directory_service import AmbiguousParticipantError, DirectoryError, ParticipantNotFoundError

    role, erp_id = _identity_role_and_erp(identity)
    task_id = f"task_{uuid.uuid4().hex[:14]}"
    duration = int(extracted.duration_minutes or 30)

    range_start, range_end = plan_builder._resolve_search_bounds(extracted, now_ist, _IST)
    if not extracted.target_date and not extracted.date_range_start:
        # Default 7-day search window for multi-day conversational slot discovery.
        range_start = datetime.datetime.combine(now_ist.date(), datetime.time(0, 0), tzinfo=_IST)
        range_end = range_start + datetime.timedelta(days=7)

    # 1. Faculty availability & 1:1 appointment flow (Features A, B, H)
    if extracted.intent in (CalendarIntentType.FIND_FACULTY_AVAILABILITY, CalendarIntentType.BOOK_APPOINTMENT):
        _emit_status(status_callback, CalendarPhaseState.CHECKING_AVAILABILITY, "Checking faculty availability")
        fac_q = (extracted.faculty_query or "").strip()
        if not fac_q:
            clar_plan = plan_builder._finalize_plan(
                ActionPlan(
                    task_id=task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=extracted.intent,
                    objective=extracted.objective or query,
                    date_range_start=range_start.isoformat(),
                    date_range_end=range_end.isoformat(),
                    clarification_needed=True,
                    clarification_question="Which faculty member would you like to check availability or book a meeting with?",
                    status=PlanStatus.WAITING_FOR_CLARIFICATION,
                    booking_draft=BookingDraft(booking_type="faculty_appointment", duration_minutes=duration),
                )
            )
            saved = task_store.create_task(clar_plan, thread_id=thread_id)
            return {
                "answer": clar_plan.clarification_question or "",
                "sources": [],
                "is_personal_data": True,
                "action_required": serialize_calendar_plan(saved),
                "timetable_changed": False,
            }

        try:
            fac_or_list = directory_service.resolve_faculty(fac_q, requester_identity=identity, allow_ambiguous=True)
        except (ParticipantNotFoundError, DirectoryError) as exc:
            return {
                "answer": str(exc),
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }

        if isinstance(fac_or_list, list) and len(fac_or_list) == 1:
            fac_or_list = fac_or_list[0]

        if isinstance(fac_or_list, list):
            names = ", ".join(f"{f.display_name} ({f.department or f.erp_id})" for f in fac_or_list[:5])
            clar_msg = f"Multiple faculty members matched '{fac_q}': {names}. Which one did you mean?"
            clar_plan = plan_builder._finalize_plan(
                ActionPlan(
                    task_id=task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=extracted.intent,
                    objective=extracted.objective or query,
                    date_range_start=range_start.isoformat(),
                    date_range_end=range_end.isoformat(),
                    clarification_needed=True,
                    clarification_question=clar_msg,
                    status=PlanStatus.WAITING_FOR_CLARIFICATION,
                    booking_draft=BookingDraft(booking_type="faculty_appointment", duration_minutes=duration),
                )
            )
            saved = task_store.create_task(clar_plan, thread_id=thread_id)
            return {
                "answer": clar_msg,
                "sources": [],
                "is_personal_data": True,
                "action_required": serialize_calendar_plan(saved),
                "timetable_changed": False,
            }

        fac = fac_or_list
        s_date = extracted.target_date or range_start.date().isoformat()
        e_date = extracted.target_date or min(range_end.date(), range_start.date() + datetime.timedelta(days=10)).isoformat()
        try:
            fac_avail = availability_service.get_faculty_availability(
                fac.erp_id,
                s_date,
                end_date=e_date,
                duration_minutes=duration,
                requester_identity=identity,
                include_google_calendar=True,
                now=now_ist,
            )
        except Exception as exc:
            return {
                "answer": str(exc),
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }

        options = _convert_faculty_slots_to_options(fac_avail, duration_minutes=duration)
        if extracted.slot_filter_day or extracted.slot_filter_period:
            narrowed = _filter_slot_options(
                options,
                day_filter=extracted.slot_filter_day,
                period_filter=extracted.slot_filter_period,
            )
            if narrowed:
                options = narrowed

        comp_status = str(fac_avail.get("completeness") or "complete")
        avail_warnings = [str(w) for w in (fac_avail.get("warnings") or [])]
        draft = BookingDraft(
            booking_type="faculty_appointment",
            host_erp_id=fac.erp_id,
            host_name=fac.display_name,
            faculty_name=fac.display_name,
            participant_erp_ids=[fac.erp_id],
            participants=[{"erp_id": fac.erp_id, "display_name": fac.display_name, "role": "faculty"}],
            title=f"Meeting with {fac.display_name}",
            duration_minutes=duration,
            slot_filter_day=extracted.slot_filter_day,
            slot_filter_period=extracted.slot_filter_period,
            availability_summary={
                "available_count": len(options),
                "total_participants": 1,
                "completeness": comp_status,
                "privacy_note": "Privacy protected: only Free/Busy windows and office hours are shown.",
            },
        )

        if not options:
            return {
                "answer": f"No available slots were found with {fac.display_name} in that range.",
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }

        if extracted.intent == CalendarIntentType.BOOK_APPOINTMENT and extracted.selected_time_hhmm:
            exact = _filter_slot_options(
                options,
                day_filter=extracted.slot_filter_day or extracted.target_date,
                period_filter=extracted.slot_filter_period,
                hhmm=extracted.selected_time_hhmm,
            )
            if exact:
                conf_plan = _build_booking_confirmation_plan(
                    task_id=task_id,
                    erp_id=erp_id,
                    role=role,
                    intent=extracted.intent,
                    objective=f"Book meeting with {fac.display_name}",
                    chosen=exact[0],
                    draft=draft,
                    warnings=avail_warnings,
                )
                saved = task_store.create_task(conf_plan, thread_id=thread_id)
                _emit_status(status_callback, CalendarPhaseState.BOOKING_PROPOSED, conf_plan.objective, task_id=saved.task_id, plan_revision=1)
                return {
                    "answer": _format_plan_answer(saved),
                    "sources": [],
                    "is_personal_data": True,
                    "action_required": serialize_calendar_plan(saved),
                    "timetable_changed": False,
                }

        is_read_only = extracted.intent == CalendarIntentType.FIND_FACULTY_AVAILABILITY
        header = f"Available slots with {fac.display_name}:"
        prompt = (
            "Reply with a preferred day or time (for example, 'Wednesday afternoon' or '2 PM') to book one."
            if not is_read_only
            else "Let me know if you want to book one of these slots."
        )
        msg = _format_slot_list_message(header, options, prompt=prompt)
        plan = plan_builder._finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=extracted.intent,
                objective=f"Schedule meeting with {fac.display_name}",
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                alternatives=options[:16],
                clarification_needed=not is_read_only,
                clarification_question=msg if not is_read_only else None,
                confirmation_required=False,
                conflict_check_passed=True,
                status=PlanStatus.READY if is_read_only else PlanStatus.WAITING_FOR_CLARIFICATION,
                warnings=avail_warnings,
                booking_draft=draft,
            )
        )
        saved = task_store.create_task(plan, thread_id=thread_id)
        return {
            "answer": msg,
            "sources": [],
            "is_personal_data": True,
            "action_required": serialize_calendar_plan(saved),
            "timetable_changed": False,
        }

    # 2. Multi-user common free slots & group meeting flow (Feature D)
    if extracted.intent in (CalendarIntentType.FIND_COMMON_SLOTS, CalendarIntentType.SCHEDULE_GROUP_MEETING):
        _emit_status(status_callback, CalendarPhaseState.FINDING_COMMON_SLOTS, "Finding common free slots")
        queries = list(dict.fromkeys([*extracted.participant_queries, *([extracted.faculty_query] if extracted.faculty_query else [])]))
        if not queries:
            return {
                "answer": "Please tell me which participants (names, emails, or ERP IDs) you want to include in the meeting.",
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }
        try:
            others = directory_service.resolve_participants(identity, queries)
            me = directory_service.resolve_participant(erp_id, requester_identity=identity)
            directory_service.require_free_time_access(identity, others)
        except (ParticipantNotFoundError, AmbiguousParticipantError, DirectoryError) as exc:
            return {
                "answer": str(exc),
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }

        all_parts = list({p.erp_id: p for p in [me, *others]}.values())
        avails = [
            availability_service.get_participant_availability(p, range_start, range_end, include_google_calendar=True)
            for p in all_parts
        ]
        common_res = availability_service.find_common_meeting_slots(
            avails,
            start_dt=range_start,
            end_dt=range_end,
            duration_minutes=duration,
            required_erp_ids=[p.erp_id for p in all_parts],
            display_names={p.erp_id: p.display_name for p in all_parts},
            max_candidates=12,
            now=now_ist,
        )
        options = _convert_common_candidates_to_options(common_res, duration_minutes=duration)
        if extracted.slot_filter_day or extracted.slot_filter_period:
            narrowed = _filter_slot_options(
                options,
                day_filter=extracted.slot_filter_day,
                period_filter=extracted.slot_filter_period,
            )
            if narrowed:
                options = narrowed

        comp_status = str(common_res.get("completeness") or "complete")
        names_list = ", ".join(p.display_name for p in others)
        draft = BookingDraft(
            booking_type="group_meeting",
            host_erp_id=erp_id,
            host_name=me.display_name,
            participant_erp_ids=[p.erp_id for p in all_parts],
            participants=[{"erp_id": p.erp_id, "display_name": p.display_name, "role": p.role} for p in all_parts],
            title=f"Group Meeting with {names_list}",
            duration_minutes=duration,
            slot_filter_day=extracted.slot_filter_day,
            slot_filter_period=extracted.slot_filter_period,
            availability_summary={
                "available_count": len(all_parts),
                "total_participants": len(all_parts),
                "completeness": comp_status,
                "privacy_note": "Privacy protected: other participants' event titles are never exposed.",
            },
        )
        if not options:
            return {
                "answer": f"No common {duration}-minute slot was found across all participants in that range.",
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }

        if extracted.intent == CalendarIntentType.SCHEDULE_GROUP_MEETING and extracted.selected_time_hhmm:
            exact = _filter_slot_options(
                options,
                day_filter=extracted.slot_filter_day or extracted.target_date,
                period_filter=extracted.slot_filter_period,
                hhmm=extracted.selected_time_hhmm,
            )
            if exact:
                conf_plan = _build_booking_confirmation_plan(
                    task_id=task_id,
                    erp_id=erp_id,
                    role=role,
                    intent=extracted.intent,
                    objective=f"Schedule group meeting with {names_list}",
                    chosen=exact[0],
                    draft=draft,
                    warnings=list(common_res.get("warnings") or []),
                )
                saved = task_store.create_task(conf_plan, thread_id=thread_id)
                _emit_status(status_callback, CalendarPhaseState.BOOKING_PROPOSED, conf_plan.objective, task_id=saved.task_id, plan_revision=1)
                return {
                    "answer": _format_plan_answer(saved),
                    "sources": [],
                    "is_personal_data": True,
                    "action_required": serialize_calendar_plan(saved),
                    "timetable_changed": False,
                }

        is_ro = extracted.intent == CalendarIntentType.FIND_COMMON_SLOTS
        msg = _format_slot_list_message(
            f"Common free slots for {names_list} ({len(all_parts)} participants):",
            options,
            prompt="Reply with a day or time (e.g. '2 PM') to stage a group meeting confirmation." if not is_ro else "Reply with a slot time if you'd like me to schedule it.",
        )
        plan = plan_builder._finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=extracted.intent,
                objective=f"Find common slots with {names_list}",
                date_range_start=range_start.isoformat(),
                date_range_end=range_end.isoformat(),
                alternatives=options,
                clarification_needed=not is_ro,
                clarification_question=msg if not is_ro else None,
                confirmation_required=False,
                conflict_check_passed=True,
                status=PlanStatus.READY if is_ro else PlanStatus.WAITING_FOR_CLARIFICATION,
                warnings=list(common_res.get("warnings") or []),
                booking_draft=draft,
            )
        )
        saved = task_store.create_task(plan, thread_id=thread_id)
        return {
            "answer": msg,
            "sources": [],
            "is_personal_data": True,
            "action_required": serialize_calendar_plan(saved),
            "timetable_changed": False,
        }

    # 3. Manage appointments (status / cancel / reschedule)
    if extracted.intent == CalendarIntentType.MANAGE_APPOINTMENT:
        b_act = extracted.booking_action or "status"
        try:
            if b_act == "status" and not extracted.appointment_id:
                items = booking_service.list_bookings_for_user(identity, limit=10)
                if not items:
                    return {
                        "answer": "You don't have any scheduled appointments or group meetings right now.",
                        "sources": [],
                        "is_personal_data": True,
                        "timetable_changed": False,
                    }
                lines = [f"Your recent bookings ({len(items)}):"]
                for b in items[:6]:
                    lines.append(f"- {b.title} [{b.status.value}] ({b.start_at} – {b.end_at}, id: {b.booking_id})")
                return {"answer": "\n".join(lines), "sources": [], "is_personal_data": True, "timetable_changed": False}

            target_booking = None
            if extracted.appointment_id:
                target_booking = booking_service.get_booking_detail(identity, extracted.appointment_id)
            else:
                all_b = booking_service.list_bookings_for_user(identity, limit=25)
                active_b = [b for b in all_b if b.status.value in ("proposed", "pending_confirmation", "confirmed", "rescheduled")]
                if extracted.faculty_query:
                    fq = extracted.faculty_query.lower()
                    active_b = [
                        b for b in active_b
                        if fq in (_appointment_host_name(b) or "").lower() or fq in b.title.lower()
                    ]
                if len(active_b) == 1:
                    target_booking = active_b[0]
                elif len(active_b) > 1:
                    opts = ", ".join(f"{b.title} ({b.booking_id})" for b in active_b[:5])
                    return {
                        "answer": f"Multiple active bookings matched: {opts}. Please include the booking ID you want to {b_act}.",
                        "sources": [],
                        "is_personal_data": True,
                        "timetable_changed": False,
                    }
            if target_booking is None:
                return {
                    "answer": "I couldn't find an active appointment matching that request.",
                    "sources": [],
                    "is_personal_data": True,
                    "timetable_changed": False,
                }
        except Exception as exc:
            return {"answer": str(exc), "sources": [], "is_personal_data": True, "timetable_changed": False}

        if b_act == "status":
            return {
                "answer": f"Booking {target_booking.booking_id} ('{target_booking.title}') is currently {target_booking.status.value} ({target_booking.start_at} – {target_booking.end_at}).",
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }

        if b_act == "cancel":
            act = PlannedAction(
                action_id="cancel_appt_1",
                action_type=ActionType.CANCEL_APPOINTMENT,
                tool_name=plan_builder.ACTION_TO_TOOL_NAME[ActionType.CANCEL_APPOINTMENT],
                description=f"Cancel {target_booking.title} ({target_booking.start_at})",
                input_params={"booking_id": target_booking.booking_id, "expected_revision": target_booking.revision},
                expected_result="Appointment cancelled",
                changes_external_state=True,
                requires_confirmation=True,
                verification_method="booking_record_check",
                preview_detail={
                    "action_type": ActionType.CANCEL_APPOINTMENT.value,
                    "title": target_booking.title,
                    "date": target_booking.start_at[:10],
                    "start_time": target_booking.start_at[11:16],
                    "end_time": target_booking.end_at[11:16],
                    "duration_minutes": 30,
                    "calendar_id": "primary",
                    "conflict_status": "clear",
                },
            )
            plan = plan_builder._finalize_plan(
                ActionPlan(
                    task_id=task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=CalendarIntentType.MANAGE_APPOINTMENT,
                    objective=f"Cancel {target_booking.title}",
                    date_range_start=target_booking.start_at,
                    date_range_end=target_booking.end_at,
                    planned_actions=[act],
                    conflict_check_passed=True,
                    confirmation_required=True,
                    status=PlanStatus.WAITING_FOR_CONFIRMATION,
                    affected_count=1,
                    booking_draft=BookingDraft(
                        booking_id=target_booking.booking_id,
                        booking_revision=target_booking.revision,
                        booking_type=target_booking.booking_type.value,
                        faculty_name=_appointment_host_name(target_booking),
                        host_erp_id=target_booking.host_erp_id,
                        participants=[_serialize_booking_participant(p) for p in target_booking.participants],
                        location=target_booking.location,
                        meeting_link=target_booking.meeting_link,
                        title=target_booking.title,
                        start_at=target_booking.start_at,
                        end_at=target_booking.end_at,
                    ),
                )
            )
            saved = task_store.create_task(plan, thread_id=thread_id)
            return {
                "answer": _format_plan_answer(saved),
                "sources": [],
                "is_personal_data": True,
                "action_required": serialize_calendar_plan(saved),
                "timetable_changed": False,
            }

        if b_act == "reschedule":
            if not (extracted.new_date and extracted.new_start_time):
                return {
                    "answer": f"What new date and time would you like for '{target_booking.title}' (booking {target_booking.booking_id})?",
                    "sources": [],
                    "is_personal_data": True,
                    "timetable_changed": False,
                }
            st_local = datetime.datetime.combine(
                datetime.date.fromisoformat(extracted.new_date),
                datetime.time.fromisoformat(extracted.new_start_time),
                tzinfo=_IST,
            )
            orig_st = _safe_parse_iso(target_booking.start_at)
            orig_en = _safe_parse_iso(target_booking.end_at)
            dur_min = int((orig_en - orig_st).total_seconds() // 60) if orig_st and orig_en else duration
            en_local = st_local + datetime.timedelta(minutes=max(15, dur_min))
            act = PlannedAction(
                action_id="resched_appt_1",
                action_type=ActionType.RESCHEDULE_APPOINTMENT,
                tool_name=plan_builder.ACTION_TO_TOOL_NAME[ActionType.RESCHEDULE_APPOINTMENT],
                description=f"Reschedule {target_booking.title} to {st_local.strftime('%Y-%m-%d %H:%M')}",
                input_params={
                    "booking_id": target_booking.booking_id,
                    "expected_revision": target_booking.revision,
                    "new_start_at_iso": st_local.isoformat(),
                    "new_end_at_iso": en_local.isoformat(),
                },
                expected_result="Appointment rescheduled",
                changes_external_state=True,
                requires_confirmation=True,
                verification_method="booking_record_check",
                preview_detail={
                    "action_type": ActionType.RESCHEDULE_APPOINTMENT.value,
                    "title": target_booking.title,
                    "date": st_local.date().isoformat(),
                    "start_time": st_local.strftime("%H:%M"),
                    "end_time": en_local.strftime("%H:%M"),
                    "duration_minutes": max(15, dur_min),
                    "calendar_id": "primary",
                    "conflict_status": "clear",
                },
            )
            plan = plan_builder._finalize_plan(
                ActionPlan(
                    task_id=task_id,
                    erp_id=erp_id,
                    user_role=role,
                    intent=CalendarIntentType.MANAGE_APPOINTMENT,
                    objective=f"Reschedule {target_booking.title}",
                    date_range_start=st_local.isoformat(),
                    date_range_end=en_local.isoformat(),
                    planned_actions=[act],
                    conflict_check_passed=True,
                    confirmation_required=True,
                    status=PlanStatus.WAITING_FOR_CONFIRMATION,
                    affected_count=1,
                    booking_draft=BookingDraft(
                        booking_id=target_booking.booking_id,
                        booking_revision=target_booking.revision,
                        booking_type=target_booking.booking_type.value,
                        faculty_name=_appointment_host_name(target_booking),
                        host_erp_id=target_booking.host_erp_id,
                        participants=[_serialize_booking_participant(p) for p in target_booking.participants],
                        location=target_booking.location,
                        meeting_link=target_booking.meeting_link,
                        title=target_booking.title,
                        start_at=st_local.isoformat(),
                        end_at=en_local.isoformat(),
                    ),
                )
            )
            saved = task_store.create_task(plan, thread_id=thread_id)
            return {
                "answer": _format_plan_answer(saved),
                "sources": [],
                "is_personal_data": True,
                "action_required": serialize_calendar_plan(saved),
                "timetable_changed": False,
            }

    # 4. Shared University Events (Feature J)
    if extracted.intent in (CalendarIntentType.LIST_SHARED_EVENTS, CalendarIntentType.CREATE_SHARED_EVENT):
        if extracted.intent == CalendarIntentType.CREATE_SHARED_EVENT and role not in ("faculty", "admin"):
            return {
                "answer": "Only faculty and administrators can publish shared campus or department events.",
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }
        if extracted.intent == CalendarIntentType.LIST_SHARED_EVENTS:
            if extracted.shared_event_action == "rsvp" and extracted.shared_event_id:
                rsvp = shared_events_service.rsvp_shared_event(
                    identity,
                    extracted.shared_event_id,
                    str(extracted.rsvp_status or "going"),
                    sync_to_google=False,
                )
                return {
                    "answer": f"Recorded your RSVP ('{rsvp.rsvp_status}') for event {rsvp.event_id}.",
                    "sources": [],
                    "is_personal_data": True,
                    "timetable_changed": False,
                }
            evs = shared_events_service.list_shared_events(identity, limit=10)
            if not evs:
                return {"answer": "No upcoming shared university or department events found.", "sources": [], "is_personal_data": True, "timetable_changed": False}
            lines = [f"Upcoming shared campus events ({len(evs)}):"]
            for e in evs[:6]:
                c_note = " (conflicts with your schedule)" if e.conflict_detected else ""
                lines.append(f"- {e.title} ({e.event_type}, {e.start_at}){c_note} [id: {e.event_id}]")
            return {"answer": "\n".join(lines), "sources": [], "is_personal_data": True, "timetable_changed": False}

        # Create shared event
        if not (extracted.target_date and extracted.preferred_time_start):
            return {
                "answer": "Please provide a date, start time, and event title to publish a shared event, or use the Shared Events panel on your dashboard.",
                "sources": [],
                "is_personal_data": True,
                "timetable_changed": False,
            }
        st_local = datetime.datetime.combine(
            datetime.date.fromisoformat(extracted.target_date),
            datetime.time.fromisoformat(extracted.preferred_time_start),
            tzinfo=_IST,
        )
        en_local = st_local + datetime.timedelta(minutes=max(15, duration))
        act = PlannedAction(
            action_id="shared_evt_1",
            action_type=ActionType.CREATE_SHARED_EVENT,
            tool_name=plan_builder.ACTION_TO_TOOL_NAME[ActionType.CREATE_SHARED_EVENT],
            description=f"Publish shared event: {extracted.subject_or_title or query}",
            input_params={
                "title": extracted.subject_or_title or query,
                "start_at": st_local.isoformat(),
                "end_at": en_local.isoformat(),
                "event_type": "seminar",
                "visibility_scope": "university",
            },
            expected_result="Shared event created",
            changes_external_state=True,
            requires_confirmation=True,
            verification_method="shared_event_check",
            preview_detail={
                "action_type": ActionType.CREATE_SHARED_EVENT.value,
                "title": extracted.subject_or_title or query,
                "date": st_local.date().isoformat(),
                "start_time": st_local.strftime("%H:%M"),
                "end_time": en_local.strftime("%H:%M"),
                "duration_minutes": max(15, duration),
                "calendar_id": "primary",
                "conflict_status": "clear",
            },
        )
        plan = plan_builder._finalize_plan(
            ActionPlan(
                task_id=task_id,
                erp_id=erp_id,
                user_role=role,
                intent=CalendarIntentType.CREATE_SHARED_EVENT,
                objective=extracted.subject_or_title or query,
                date_range_start=st_local.isoformat(),
                date_range_end=en_local.isoformat(),
                planned_actions=[act],
                conflict_check_passed=True,
                confirmation_required=True,
                status=PlanStatus.WAITING_FOR_CONFIRMATION,
                affected_count=1,
            )
        )
        saved = task_store.create_task(plan, thread_id=thread_id)
        return {
            "answer": _format_plan_answer(saved),
            "sources": [],
            "is_personal_data": True,
            "action_required": serialize_calendar_plan(saved),
            "timetable_changed": False,
        }

    # 5. Manage Faculty Availability Rules (Feature A)
    if role not in ("faculty", "admin"):
        return {
            "answer": "Only faculty members can configure office hours or faculty availability rules.",
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
        }
    rules = booking_store.list_faculty_rules(erp_id)
    if not rules:
        return {
            "answer": "You don't have any saved office-hour rules yet. You can add them from Settings -> Calendar Availability.",
            "sources": [],
            "is_personal_data": True,
            "timetable_changed": False,
        }
    lines = [f"Your configured availability rules ({len(rules)}):"]
    for r in rules[:8]:
        when = r.specific_date or (f"weekday {r.day_of_week}" if r.day_of_week is not None else "recurring")
        lines.append(f"- [{r.rule_kind}] {when} {r.start_time}–{r.end_time}")
    return {"answer": "\n".join(lines), "sources": [], "is_personal_data": True, "timetable_changed": False}


