"""Controlled, idempotent, revision-bound execution engine (Phase 2 Feature G).

Safety invariants:
  - Executes ONLY plans passing `plan_builder.validate_plan()`.
  - Enforces server-side `erp_id` ownership and role boundaries independently of any LLM.
  - Enforces exact `(confirmed_revision, confirmed_plan_hash)` confirmation binding.
  - Checks `context_fingerprint` staleness before executing external mutations.
  - Claims idempotency keys `{erp_id}:{task_id}:{revision}:{action_id}` in `task_store`
    before running mutating tools so retries/replays never create duplicate events.
  - Dispatches Google Calendar mutations via `calendar_mcp_client.execute_phase2_mcp_tool`.
  - Runs authoritative post-execution verification via `plan_verifier.verify_action_outcome`.
"""

from __future__ import annotations

import datetime
import logging
import time
from typing import Any, Callable, Literal, Optional
from zoneinfo import ZoneInfo

from ..google_calendar import audit_log, timetable_sync
from . import context_retriever, goal_store, plan_builder, plan_verifier, preference_service, service, slot_engine, task_store
from .goal_schemas import GoalStatus
from .planning_schemas import (
    ActionExecutionOutcome,
    ActionPlan,
    ActionType,
    CalendarPhaseState,
    CalendarStatusEvent,
    ContextBundle,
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

logger = logging.getLogger("aura.timetable.plan_executor")

_SAFE_RETRY_ACTIONS = frozenset({
    ActionType.FETCH_TIMETABLE,
    ActionType.LIST_CALENDAR_EVENTS,
    ActionType.DELETE_CALENDAR_EVENT,
    ActionType.UPDATE_CALENDAR_EVENT,
    # Create is safe to retry ONLY because aura_action_id pre-create lookup deduplicates it.
    ActionType.CREATE_CALENDAR_EVENT,
    ActionType.CREATE_REMINDER_EVENT,
})

_NON_RETRYABLE_STATUS_HINTS = (
    "400", "401", "403", "404", "410", "412",
    "invalid", "not_connected", "calendar_not_connected", "forbidden",
    "token_expired", "invalid_grant", "revoked", "insufficient_scope", "etag_conflict",
)
_RETRYABLE_STATUS_HINTS = ("429", "500", "502", "503", "504", "timeout", "timed out", "connection", "rate_limit")

MAX_AUTO_EXECUTIONS_PER_DAY = 20
_AUTO_ALLOWED_ACTION_TYPES = frozenset({
    ActionType.FETCH_TIMETABLE,
    ActionType.LIST_CALENDAR_EVENTS,
    ActionType.FIND_FREE_SLOTS,
    ActionType.CHECK_CONFLICTS,
    ActionType.CREATE_CALENDAR_EVENT,
    ActionType.UPDATE_CALENDAR_EVENT,
    ActionType.DELETE_CALENDAR_EVENT,
})


def classify_execution_failure(
    error_text: str,
    raw_res: Optional[dict[str, Any]] = None,
) -> Literal["auth_expired", "rate_limited", "transient", "conflict_or_etag", "permanent"]:
    """Classify an execution failure for safe recovery & retry decisions (Feature H)."""
    err_code = str((raw_res or {}).get("error") or "").lower()
    status_code = (raw_res or {}).get("status_code")
    low = f"{error_text or ''} {err_code} {status_code or ''}".lower()
    if any(
        tok in low
        for tok in (
            "token_expired",
            "invalid_grant",
            "revoked",
            "calendar_not_connected",
            "not_connected",
            "insufficient_scope",
            "401",
            "403",
        )
    ):
        return "auth_expired"
    if any(tok in low for tok in ("412", "etag_conflict", "404", "410")):
        return "conflict_or_etag"
    if any(tok in low for tok in ("429", "rate_limit", "rate limited")):
        return "rate_limited"
    if any(tok in low for tok in ("500", "502", "503", "504", "timeout", "timed out", "connection")):
        return "transient"
    return "permanent"


def _emit_status(
    callback: Optional[Callable[[dict[str, Any]], None]],
    phase: CalendarPhaseState,
    label: str,
    task_id: str,
    revision: int,
) -> None:
    if callback is None:
        return
    try:
        evt = CalendarStatusEvent(phase=phase, label=label, task_id=task_id, plan_revision=revision)
        callback(evt.model_dump())
    except Exception:
        logger.debug("Status callback failed for phase %s", phase.value, exc_info=True)


def is_retryable_execution_error(action_type: ActionType, error_text: str) -> bool:
    if action_type not in _SAFE_RETRY_ACTIONS:
        return False
    low = (error_text or "").lower()
    if any(h in low for h in _NON_RETRYABLE_STATUS_HINTS):
        return False
    return any(h in low for h in _RETRYABLE_STATUS_HINTS)


def _identity_dict(identity: Any) -> dict[str, Any]:
    return {
        "erp_id": service.field(identity, "erp_id"),
        "role": service.field(identity, "role"),
        "dept": service.field(identity, "dept"),
        "email": service.field(identity, "email"),
        "full_name": service.field(identity, "full_name"),
        "current_year": service.field(identity, "current_year"),
        "current_sem": service.field(identity, "current_sem"),
        "current_sec": service.field(identity, "current_sec"),
        "current_lab_group": service.field(identity, "current_lab_group"),
        "faculty_initials": service.field(identity, "faculty_initials"),
    }


def _dispatch_mcp_tool(
    tool_name: str,
    identity: dict[str, Any],
    arguments: dict[str, Any],
    *,
    confirmed: bool,
) -> dict[str, Any]:
    """Isolated dispatch hook matching Wave A `calendar_mcp_client.execute_phase2_mcp_tool`."""
    from . import calendar_mcp_client

    exec_fn = getattr(calendar_mcp_client, "execute_phase2_mcp_tool", None)
    if exec_fn is not None:
        return exec_fn(tool_name, identity, arguments, confirmed=confirmed)
    # Fallback to Wave A Phase 1 registry if execute_phase2_mcp_tool isn't present yet.
    tool = calendar_mcp_client.calendar_mcp_registry().get(tool_name)
    if tool is None:
        return {"status": "error", "error": f"MCP tool {tool_name} is unavailable."}
    return tool.handler(identity, **arguments)


def _execute_single_action(
    action: PlannedAction,
    identity: Any,
    *,
    task_id: str,
    idempotency_key: str,
    fresh_ctx: Optional[ContextBundle] = None,
) -> dict[str, Any]:
    ident_dict = _identity_dict(identity)
    params = dict(action.input_params)
    # Never allow model/plan args to inject erp_id or confirm.
    params.pop("erp_id", None)
    params.pop("confirm", None)

    if action.action_type == ActionType.FETCH_TIMETABLE:
        if fresh_ctx is not None:
            if not fresh_ctx.timetable_available:
                return {"status": "error", "error": fresh_ctx.timetable_error or "Timetable unavailable."}
            return {"status": "ok", "slots": fresh_ctx.timetable_slots, "cohort": fresh_ctx.cohort}
        if ident_dict["role"] == "faculty":
            return {"status": "ok", **service.get_faculty_timetable(identity)}
        return {"status": "ok", **service.get_effective_timetable(identity)}

    if action.action_type in (ActionType.LIST_CALENDAR_EVENTS, ActionType.FIND_FREE_SLOTS, ActionType.CHECK_CONFLICTS):
        return {"status": "ok"}

    if action.action_type in (ActionType.CREATE_CALENDAR_EVENT, ActionType.CREATE_REMINDER_EVENT):
        if type(params.get("reminder_minutes")) is int:
            # Persisted plans can contain one scalar. The MCP schema takes a list.
            params["reminder_minutes"] = [params["reminder_minutes"]]
        args = {
            **params,
            "aura_task_id": task_id,
            "aura_action_id": idempotency_key,
        }
        return _dispatch_mcp_tool(action.tool_name, ident_dict, args, confirmed=True)

    if action.action_type in (
        ActionType.UPDATE_CALENDAR_EVENT,
        ActionType.DELETE_CALENDAR_EVENT,
        ActionType.SYNC_TIMETABLE,
        ActionType.UNSYNC_TIMETABLE,
    ):
        return _dispatch_mcp_tool(action.tool_name, ident_dict, params, confirmed=True)

    if action.action_type == ActionType.UPDATE_TIMETABLE_OVERRIDE:
        res = service.apply_change(identity, **params)
        res["calendar_sync"] = timetable_sync.resync_if_linked(identity)
        return {"status": "applied", **res}

    if action.action_type == ActionType.UNDO_TIMETABLE_OVERRIDE:
        res = service.clear_change(identity, str(params["override_id"]))
        res["calendar_sync"] = timetable_sync.resync_if_linked(identity)
        return {"status": "applied", **res}

    if action.action_type == ActionType.SAVE_ELECTIVES:
        res = service.save_elective_selections(identity, list(params["course_codes"]))
        res["calendar_sync"] = timetable_sync.resync_if_linked(identity)
        return {"status": "saved", **res}

    if action.action_type == ActionType.SET_COHORT:
        res = service.update_student_cohort(identity, **params)
        res["calendar_sync"] = timetable_sync.resync_if_linked(identity)
        return {"status": "updated", **res}

    if action.action_type in (
        ActionType.GET_FACULTY_AVAILABILITY,
        ActionType.FIND_COMMON_SLOTS,
        ActionType.PROPOSE_APPOINTMENT,
        ActionType.CONFIRM_APPOINTMENT,
        ActionType.RESCHEDULE_APPOINTMENT,
        ActionType.CANCEL_APPOINTMENT,
        ActionType.CREATE_GROUP_MEETING,
        ActionType.GET_BOOKING_STATUS,
        ActionType.GET_SHARED_EVENTS,
        ActionType.CREATE_SHARED_EVENT,
        ActionType.RSVP_SHARED_EVENT,
        ActionType.SET_AVAILABILITY_RULES,
    ):
        return _execute_phase4_action(
            action,
            identity,
            ident_dict,
            params,
            task_id=task_id,
            idempotency_key=idempotency_key,
        )

    return {"status": "error", "error": f"Unsupported action type {action.action_type.value}"}


def _execute_phase4_action(
    action: PlannedAction,
    identity: Any,
    ident_dict: dict[str, Any],
    params: dict[str, Any],
    *,
    task_id: str,
    idempotency_key: str,
) -> dict[str, Any]:
    """Dispatch Phase 4 collaborative scheduling/booking actions via Wave 1A services."""
    from . import availability_service, booking_service, booking_store, directory_service, shared_events_service
    from .booking_schemas import BookingStatus
    from .booking_store import BookingStoreError
    from .directory_service import DirectoryError

    try:
        if action.action_type == ActionType.GET_FACULTY_AVAILABILITY:
            target_fac = str(params.get("faculty_erp_id") or params.get("faculty_query") or "").strip()
            s_date = str(params.get("date") or params.get("start_date") or datetime.date.today().isoformat())
            res_fa = availability_service.get_faculty_availability(
                target_fac,
                s_date,
                end_date=params.get("end_date"),
                duration_minutes=params.get("duration_minutes"),
                requester_identity=identity,
                include_google_calendar=bool(params.get("include_google_calendar", True)),
            )
            return {"status": "ok", "slots": list(res_fa.get("available_slots") or []), **res_fa}

        if action.action_type == ActionType.FIND_COMMON_SLOTS:
            queries = list(params.get("participant_erp_ids") or params.get("participant_queries") or [])
            opt_queries = list(params.get("optional_erp_ids") or [])
            resolved_req = directory_service.resolve_participants(identity, queries) if queries else []
            resolved_opt = directory_service.resolve_participants(identity, opt_queries) if opt_queries else []
            tz = ZoneInfo("Asia/Kolkata")
            s_dt = slot_engine._parse_iso_datetime(str(params.get("start_at") or params.get("start_iso") or ""), tz)
            e_dt = slot_engine._parse_iso_datetime(str(params.get("end_at") or params.get("end_iso") or ""), tz)
            if s_dt is None or e_dt is None:
                base_day = datetime.date.fromisoformat(str(params.get("date") or datetime.date.today().isoformat()))
                s_dt = datetime.datetime.combine(base_day, datetime.time(0, 0), tzinfo=tz)
                e_dt = datetime.datetime.combine(base_day + datetime.timedelta(days=1), datetime.time(0, 0), tzinfo=tz)
            all_parts = list({p.erp_id: p for p in [*resolved_req, *resolved_opt]}.values())
            directory_service.require_free_time_access(identity, all_parts)
            avails = [
                availability_service.get_participant_availability(p, s_dt, e_dt, include_google_calendar=True)
                for p in all_parts
            ]
            names = {p.erp_id: p.display_name for p in all_parts}
            res_cm = availability_service.find_common_meeting_slots(
                avails,
                start_dt=s_dt,
                end_dt=e_dt,
                duration_minutes=int(params.get("duration_minutes") or 30),
                required_erp_ids=[p.erp_id for p in resolved_req],
                optional_erp_ids=[p.erp_id for p in resolved_opt],
                display_names=names,
                max_candidates=int(params.get("limit") or 8),
            )
            ser_cm = [
                c.model_dump(mode="json") if hasattr(c, "model_dump") else dict(c)
                for c in (res_cm.get("candidates") or [])
            ]
            return {"status": "ok", **res_cm, "candidates": ser_cm}

        if action.action_type in (ActionType.PROPOSE_APPOINTMENT, ActionType.CREATE_GROUP_MEETING):
            from ..google_calendar import writer

            b_type = (
                "group_meeting"
                if action.action_type == ActionType.CREATE_GROUP_MEETING
                else str(params.get("booking_type") or "faculty_appointment")
            )
            host_q = params.get("host_erp_id") or params.get("faculty_erp_id") or params.get("host_query")
            if b_type == "group_meeting" and host_q == ident_dict.get("erp_id"):
                host_q = None
            explicit_sync = params.get("sync_to_google")
            do_sync = (
                bool(writer.authorize_booking_write_owner(str(ident_dict.get("erp_id") or ""), host_erp_id=str(host_q or "") or None).get("authorized"))
                if explicit_sync is None
                else bool(explicit_sync)
            )
            parts = list(params.get("participant_erp_ids") or params.get("participants") or [])
            appt = booking_service.propose_booking(
                identity,
                booking_type=b_type,
                title=str(params.get("title") or "Meeting"),
                start_at_iso=str(params.get("start_at") or params.get("start_iso") or ""),
                end_at_iso=str(params.get("end_at") or params.get("end_iso") or ""),
                host_query=host_q,
                participants=parts,
                timezone_str=str(params.get("timezone") or "Asia/Kolkata"),
                description=params.get("description"),
                location=params.get("location"),
                create_meet_link=bool(params.get("create_meet_link", do_sync)),
                idempotency_key=idempotency_key,
                task_id=task_id,
                proposal_only=bool(params.get("proposal_only", False)),
                sync_to_google_if_auto_confirmed=do_sync,
            )
            if (
                not bool(params.get("proposal_only", False))
                and appt.status in (BookingStatus.PROPOSED, BookingStatus.PENDING_CONFIRMATION)
                and (
                    ident_dict.get("role") in ("faculty", "admin")
                    or appt.host_erp_id == ident_dict.get("erp_id")
                    or b_type == "group_meeting"
                )
                and not booking_service.waiting_for(appt)
            ):
                appt = booking_service.confirm_booking(
                    identity,
                    appt.booking_id,
                    expected_revision=appt.revision,
                    sync_to_google=do_sync,
                    create_meet_link=bool(params.get("create_meet_link", do_sync)),
                )
            return {
                "status": appt.status.value,
                "booking_id": appt.booking_id,
                "booking_revision": appt.revision,
                "google_event_id": appt.google_event_id,
                "calendar_id": appt.google_calendar_id,
                "meeting_link": appt.meeting_link,
                "start_at": appt.start_at,
                "end_at": appt.end_at,
                "booking": appt.model_dump(mode="json"),
            }

        if action.action_type == ActionType.CONFIRM_APPOINTMENT:
            from ..google_calendar import writer

            bid = str(params["booking_id"])
            curr = booking_store.get_appointment(bid, str(ident_dict.get("erp_id") or ""))
            explicit_sync = params.get("sync_to_google")
            do_sync = (
                bool(writer.authorize_booking_write_owner(curr.organizer_erp_id, host_erp_id=curr.host_erp_id).get("authorized"))
                if explicit_sync is None
                else bool(explicit_sync)
            )
            appt = booking_service.confirm_booking(
                identity,
                bid,
                expected_revision=params.get("expected_revision"),
                sync_to_google=do_sync,
                create_meet_link=params.get("create_meet_link"),
                location=params.get("location"),
                notes=params.get("notes"),
            )
            return {
                "status": appt.status.value,
                "booking_id": appt.booking_id,
                "booking_revision": appt.revision,
                "google_event_id": appt.google_event_id,
                "calendar_id": appt.google_calendar_id,
                "meeting_link": appt.meeting_link,
                "start_at": appt.start_at,
                "end_at": appt.end_at,
                "booking": appt.model_dump(mode="json"),
            }

        if action.action_type == ActionType.RESCHEDULE_APPOINTMENT:
            from ..google_calendar import writer

            bid = str(params["booking_id"])
            curr = booking_store.get_appointment(bid, str(ident_dict.get("erp_id") or ""))
            explicit_sync = params.get("sync_to_google")
            do_sync = (
                bool(writer.authorize_booking_write_owner(curr.organizer_erp_id, host_erp_id=curr.host_erp_id).get("authorized"))
                if explicit_sync is None
                else bool(explicit_sync)
            )
            appt = booking_service.reschedule_booking(
                identity,
                bid,
                new_start_at_iso=str(params.get("new_start_at_iso") or params.get("start_at") or ""),
                new_end_at_iso=str(params.get("new_end_at_iso") or params.get("end_at") or ""),
                expected_revision=params.get("expected_revision"),
                location=params.get("location"),
                notes=params.get("notes"),
                reason=params.get("reason"),
                sync_to_google=do_sync,
            )
            return {
                "status": appt.status.value,
                "booking_id": appt.booking_id,
                "booking_revision": appt.revision,
                "google_event_id": appt.google_event_id,
                "calendar_id": appt.google_calendar_id,
                "meeting_link": appt.meeting_link,
                "start_at": appt.start_at,
                "end_at": appt.end_at,
                "booking": appt.model_dump(mode="json"),
            }

        if action.action_type == ActionType.CANCEL_APPOINTMENT:
            from ..google_calendar import writer

            bid = str(params["booking_id"])
            curr = booking_store.get_appointment(bid, str(ident_dict.get("erp_id") or ""))
            explicit_sync = params.get("sync_to_google")
            do_sync = (
                bool(writer.authorize_booking_write_owner(curr.organizer_erp_id, host_erp_id=curr.host_erp_id).get("authorized"))
                if explicit_sync is None
                else bool(explicit_sync)
            )
            appt = booking_service.cancel_booking(
                identity,
                bid,
                expected_revision=params.get("expected_revision"),
                reason=params.get("reason"),
                sync_to_google=do_sync,
            )
            return {
                "status": appt.status.value,
                "booking_id": appt.booking_id,
                "booking_revision": appt.revision,
                "booking": appt.model_dump(mode="json"),
            }

        if action.action_type == ActionType.GET_BOOKING_STATUS:
            if params.get("booking_id"):
                appt = booking_service.get_booking_detail(identity, str(params["booking_id"]))
                return {"status": "ok", "booking_id": appt.booking_id, "booking": appt.model_dump(mode="json")}
            items = booking_service.list_bookings_for_user(identity, limit=int(params.get("limit") or 10))
            return {"status": "ok", "bookings": [b.model_dump(mode="json") for b in items]}

        if action.action_type == ActionType.GET_SHARED_EVENTS:
            evs = shared_events_service.list_shared_events(
                identity,
                include_cancelled=bool(params.get("include_cancelled", False)),
                limit=int(params.get("limit") or 20),
            )
            return {"status": "ok", "events": [e.model_dump(mode="json") for e in evs]}

        if action.action_type == ActionType.CREATE_SHARED_EVENT:
            ev = shared_events_service.create_shared_event(
                identity,
                title=str(params.get("title") or "Shared Event"),
                start_at_iso=str(params.get("start_at") or ""),
                end_at_iso=str(params.get("end_at") or ""),
                event_type=str(params.get("event_type") or "seminar"),  # type: ignore[arg-type]
                visibility_scope=str(params.get("visibility_scope") or "university"),  # type: ignore[arg-type]
                description=params.get("description"),
                department=params.get("department"),
                location=params.get("location"),
                meeting_link=params.get("meeting_link"),
                timezone_str=str(params.get("timezone") or "Asia/Kolkata"),
                max_participants=params.get("max_participants"),
                invited_erp_ids=params.get("invited_erp_ids"),
            )
            return {"status": "ok", "event_id": ev.event_id, "event": ev.model_dump(mode="json")}

        if action.action_type == ActionType.RSVP_SHARED_EVENT:
            eid = str(params["event_id"])
            rsvp = shared_events_service.rsvp_shared_event(
                identity,
                eid,
                str(params.get("rsvp_status") or params.get("status") or "going"),
                sync_to_google=bool(params.get("sync_to_google", False)),
            )
            return {"status": "ok", "event_id": eid, "rsvp_status": rsvp.rsvp_status, "rsvp": rsvp.model_dump(mode="json")}

        if action.action_type == ActionType.SET_AVAILABILITY_RULES:
            if ident_dict.get("role") not in ("faculty", "admin"):
                return {"status": "error", "error": "Only faculty can update faculty availability rules."}
            fac_id = str(ident_dict.get("erp_id") or "")
            rules = list(params.get("rules") or [])
            saved = booking_store.replace_faculty_rules(fac_id, rules)
            return {"status": "ok", "rules": [r.model_dump(mode="json") for r in saved]}
    except (booking_service.BookingExecutionError, BookingStoreError, DirectoryError) as exc:
        return {"status": "error", "error": str(exc)}
    except Exception as exc:
        return {"status": "error", "error": f"{type(exc).__name__}: {exc}"}

    return {"status": "error", "error": f"Unsupported Phase 4 action type {action.action_type.value}"}


def _run_with_safe_retry(
    action: PlannedAction,
    identity: Any,
    *,
    task_id: str,
    idempotency_key: str,
    fresh_ctx: Optional[ContextBundle] = None,
    max_attempts: int = 2,
) -> dict[str, Any]:
    last_res: dict[str, Any] = {}
    for attempt in range(max_attempts):
        try:
            res = _execute_single_action(
                action,
                identity,
                task_id=task_id,
                idempotency_key=idempotency_key,
                fresh_ctx=fresh_ctx,
            )
            if not isinstance(res, dict):
                res = {"status": "error", "error": "Invalid tool response."}
        except Exception as exc:
            err_msg = str(exc) or type(exc).__name__
            if attempt + 1 < max_attempts and is_retryable_execution_error(action.action_type, err_msg):
                time.sleep(0.05 * (attempt + 1))
                continue
            return {"status": "error", "error": err_msg}

        err_text = str(res.get("error") or res.get("message") or "")
        is_err = bool(res.get("error")) or res.get("status") in ("error", "failed", "calendar_not_connected", "unavailable")
        if is_err and attempt + 1 < max_attempts and is_retryable_execution_error(action.action_type, err_text):
            last_res = res
            time.sleep(0.05 * (attempt + 1))
            continue
        return res
    return last_res


def _parse_plan_range(plan: ActionPlan, tz_name: str = "Asia/Kolkata") -> tuple[datetime.datetime, datetime.datetime]:
    tz = ZoneInfo(tz_name)
    try:
        st = datetime.datetime.fromisoformat(plan.date_range_start.replace("Z", "+00:00"))
        en = datetime.datetime.fromisoformat(plan.date_range_end.replace("Z", "+00:00"))
        if st.tzinfo is None:
            st = st.replace(tzinfo=tz)
        if en.tzinfo is None:
            en = en.replace(tzinfo=tz)
        if st < en:
            return st, en
    except ValueError:
        pass
    now = datetime.datetime.now(tz)
    return now, now + datetime.timedelta(days=7)


def _format_honest_summary(
    outcomes: list[ActionExecutionOutcome],
    plan: ActionPlan,
) -> str:
    mut_outcomes = [o for o in outcomes if o.action_type in MUTATING_ACTION_TYPES]
    if not mut_outcomes:
        return "Read-only plan checks completed."

    verified_ok = [o for o in mut_outcomes if o.status == PlanStatus.COMPLETED and o.verification and o.verification.verified]
    unverified_ok = [o for o in mut_outcomes if o.status == PlanStatus.COMPLETED and (not o.verification or not o.verification.verified)]
    failed = [o for o in mut_outcomes if o.status == PlanStatus.FAILED]
    skipped = [o for o in mut_outcomes if o.status == PlanStatus.SKIPPED]

    if len(verified_ok) == len(mut_outcomes):
        return f"{len(verified_ok)} action(s) completed and verified against authoritative state."
    if not verified_ok and not unverified_ok:
        first_err = failed[0].error if failed and failed[0].error else "precondition or API failure"
        return f"No changes were applied: {first_err}."

    parts: list[str] = []
    if verified_ok:
        parts.append(f"{len(verified_ok)} action(s) completed and verified")
    if unverified_ok:
        parts.append(f"{len(unverified_ok)} action(s) completed, but verification could not be confirmed")
    if failed:
        parts.append(f"{len(failed)} failed ({failed[0].error or 'error'})")
    if skipped:
        parts.append(f"{len(skipped)} skipped")
    return "; ".join(parts) + "."


def _count_today_auto_executions(erp_id: str) -> int:
    try:
        entries = audit_log.get_history(erp_id, limit=100)
    except Exception:
        return 0
    today_utc = datetime.datetime.now(datetime.timezone.utc).date()
    count = 0
    for row in entries:
        if row.get("action") != "phase3_goal_auto_execute":
            continue
        ts = task_store._parse_dt(row.get("ts"))
        if ts is not None and ts.date() == today_utc:
            count += 1
    return count


def _authorize_goal_automation(
    plan: ActionPlan,
    erp_id: str,
) -> int:
    """Strictly verify Level 2/3 goal automation scope without ever bypassing user ownership/policy."""
    if not plan.goal_id:
        raise TaskStateError("Confirmation is required before executing external or timetable mutations.")
    goal = goal_store.get_goal(plan.goal_id, erp_id)
    if goal is None:
        raise TaskStateError("Associated goal not found for the authenticated user.")
    if goal.status != GoalStatus.ACTIVE:
        raise TaskStateError(f"Goal automation is blocked because goal status is {goal.status.value}.")
    exp_dt = task_store._parse_dt(goal.expires_at)
    if exp_dt is not None and exp_dt <= datetime.datetime.now(datetime.timezone.utc):
        raise TaskStateError("Goal automation is blocked because the goal has expired.")

    policy = preference_service.get_automation_policy(erp_id)
    if policy.automation_disabled:
        raise TaskStateError("Automated calendar execution is disabled by user policy.")

    eff_level = min(int(policy.effective_level), int(goal.automation_level))
    if eff_level < 2:
        raise TaskStateError("Confirmation is required under the current automation policy (Level < 2).")
    if eff_level == 3 and not policy.advanced_automation_allowed:
        raise TaskStateError("Level 3 advanced automation is not enabled.")

    if _count_today_auto_executions(erp_id) >= MAX_AUTO_EXECUTIONS_PER_DAY:
        raise TaskStateError("Daily automated calendar execution limit reached.")

    owned_event_ids = {
        str(ref.get("google_event_id"))
        for ref in (goal.event_refs or [])
        if isinstance(ref, dict) and ref.get("google_event_id")
    }
    for act in plan.planned_actions:
        if act.action_type not in MUTATING_ACTION_TYPES:
            continue
        if act.action_type not in _AUTO_ALLOWED_ACTION_TYPES:
            raise TaskStateError(
                f"Action {act.action_type.value} cannot run automatically without explicit user confirmation."
            )
        if act.action_type == ActionType.CREATE_CALENDAR_EVENT:
            if act.input_params.get("aura_kind") != "goal_session":
                raise TaskStateError("Automated event creation is restricted to goal_session events.")
        elif act.action_type in (ActionType.UPDATE_CALENDAR_EVENT, ActionType.DELETE_CALENDAR_EVENT):
            target_ev = str(act.input_params.get("event_id") or "")
            if not target_ev or target_ev not in owned_event_ids:
                raise TaskStateError(
                    "Automated updates/deletions cannot modify external events outside the approved goal scope."
                )
    return eff_level


def _scoped_staleness_conflicts(
    plan: ActionPlan,
    fresh_ctx: ContextBundle,
) -> list[str]:
    """Validate only the target time windows and target events of mutating actions."""
    tz = ZoneInfo(fresh_ctx.timezone)
    s_dt, e_dt = _parse_plan_range(plan, fresh_ctx.timezone)
    prefs = fresh_ctx.scheduling_preferences
    blocked = prefs.blocked_windows if prefs is not None else None
    lec_buf = prefs.lecture_buffer_minutes if prefs is not None else 0
    min_brk = prefs.min_break_minutes if prefs is not None else 0
    busy, _ = slot_engine.build_busy_intervals(fresh_ctx, s_dt, e_dt, blocked_windows=blocked)
    events_by_id = {str(ev.get("id")): ev for ev in fresh_ctx.calendar_events if ev.get("id")}
    issues: list[str] = []

    for act in plan.planned_actions:
        if act.action_type not in MUTATING_ACTION_TYPES:
            continue
        if act.action_type in (ActionType.CREATE_CALENDAR_EVENT, ActionType.CREATE_REMINDER_EVENT):
            st = slot_engine._parse_iso_datetime(str(act.input_params.get("start_iso") or ""), tz)
            en = slot_engine._parse_iso_datetime(str(act.input_params.get("end_iso") or ""), tz)
            if st is None or en is None or st >= en:
                issues.append(f"Action {act.action_id} has invalid start/end bounds.")
                continue
            hits = slot_engine.detect_conflicts(
                st,
                en,
                busy,
                tz_name=fresh_ctx.timezone,
                lecture_buffer_minutes=lec_buf,
                min_break_minutes=min_brk,
            )
            if hits:
                issues.append(
                    f"Slot {st.strftime('%Y-%m-%d %H:%M')} now conflicts with {hits[0].title}."
                )
        elif act.action_type == ActionType.UPDATE_CALENDAR_EVENT:
            ev_id = str(act.input_params.get("event_id") or "")
            live = events_by_id.get(ev_id)
            if fresh_ctx.calendar_complete and (live is None or str(live.get("status") or "").lower() == "cancelled"):
                issues.append(f"Target event {ev_id} no longer exists on Google Calendar.")
                continue
            exp_etag = act.input_params.get("expected_etag")
            if live is not None and exp_etag and live.get("etag") and live.get("etag") != exp_etag:
                issues.append(f"Target event {ev_id} was modified externally.")
                continue
            st = slot_engine._parse_iso_datetime(str(act.input_params.get("start_iso") or ""), tz)
            en = slot_engine._parse_iso_datetime(str(act.input_params.get("end_iso") or ""), tz)
            if st and en and st < en:
                hits = slot_engine.detect_conflicts(
                    st,
                    en,
                    busy,
                    tz_name=fresh_ctx.timezone,
                    lecture_buffer_minutes=lec_buf,
                    min_break_minutes=min_brk,
                    ignore_event_id=ev_id,
                )
                if hits:
                    issues.append(f"Rescheduled slot now conflicts with {hits[0].title}.")
    return issues


def execute_plan(
    task_or_id: TaskRecord | str,
    identity: Any,
    *,
    expected_revision: Optional[int] = None,
    expected_plan_hash: Optional[str] = None,
    expected_thread: Optional[str] = None,
    context_refresher: Optional[Callable[[Any, datetime.datetime, datetime.datetime], ContextBundle]] = None,
    status_callback: Optional[Callable[[dict[str, Any]], None]] = None,
    strict_staleness: bool = True,
    scoped_staleness: bool = False,
) -> PlanExecutionResult:
    """Execute a validated (and confirmation- or policy-bound when mutating) TaskRecord safely."""
    erp_id = str(service.field(identity, "erp_id") or "").strip()
    if not erp_id:
        raise ValueError("Verified erp_id is required to execute a plan.")

    stored: Optional[TaskRecord] = None
    if isinstance(task_or_id, str):
        stored = task_store.get_task(task_or_id, erp_id, include_expired=True)
        if stored is None:
            raise TaskNotFoundError("Task not found for this user.")
        task = stored
    else:
        if task_or_id.erp_id != erp_id:
            raise TaskNotFoundError("Task does not belong to the authenticated user.")
        stored = task_store.get_task(task_or_id.task_id, erp_id, include_expired=True)
        task = stored if stored is not None else task_or_id

    if expected_thread is not None and (stored is None or task.thread_id != expected_thread):
        raise TaskNotFoundError("Task changed or belongs to a different thread.")

    # Expiry check
    exp_dt = task_store._parse_dt(task.expires_at)
    if exp_dt is not None and exp_dt <= datetime.datetime.now(datetime.timezone.utc):
        raise TaskExpiredError("This task has expired and cannot be executed.")

    if task.status in (PlanStatus.CANCELLED, PlanStatus.COMPLETED) or (
        task.status == PlanStatus.RUNNING and (stored is None or expected_thread is not None or not task_store.claim_is_stale(task))
    ):
        raise TaskStateError(f"Task cannot be executed in status {task.status.value}.")

    plan = task.current_plan
    plan_builder.validate_plan(plan, identity)

    computed_hash = plan_builder.compute_plan_hash(plan)
    if computed_hash != plan.plan_hash or computed_hash != task.plan_hash:
        raise TaskRevisionMismatchError("Plan hash mismatch detected; refusing tampered or stale plan.")
    if expected_revision is not None and expected_revision != plan.revision:
        raise TaskRevisionMismatchError("Plan revision does not match expected revision.")
    if expected_plan_hash is not None and expected_plan_hash != plan.plan_hash:
        raise TaskRevisionMismatchError("Plan hash does not match expected confirmation hash.")

    has_mutations = any(a.action_type in MUTATING_ACTION_TYPES for a in plan.planned_actions)
    auto_executed = False
    require_confirmed = bool(plan.confirmation_required or has_mutations)
    if require_confirmed:
        if task.confirmation_status == "CONFIRMED":
            if task.confirmed_revision != plan.revision or task.confirmed_plan_hash != plan.plan_hash:
                raise TaskRevisionMismatchError("Confirmed revision/hash does not match the current plan revision.")
        else:
            _authorize_goal_automation(plan, erp_id)
            auto_executed = True

    if stored is not None:
        task = task_store.claim_task_execution(
            task.task_id,
            erp_id,
            expected_revision=expected_revision,
            expected_plan_hash=expected_plan_hash,
            require_confirmed=bool(require_confirmed and not auto_executed),
            allow_retry=expected_thread is None,
            **({"expected_thread": expected_thread} if expected_thread is not None else {}),
        )

    # Stale plan check before external writes.
    warnings = list(plan.warnings)
    fresh_ctx: Optional[ContextBundle] = None
    try:
        if strict_staleness and has_mutations and task.context_fingerprint:
            refresher = context_refresher or (
                lambda ident, s_dt, e_dt: context_retriever.retrieve_planning_context(ident, s_dt, e_dt, allow_db_errors=True)
            )
            s_dt, e_dt = _parse_plan_range(plan)
            fresh_ctx = refresher(identity, s_dt, e_dt)
            if fresh_ctx.context_fingerprint != task.context_fingerprint:
                if scoped_staleness:
                    scoped_issues = _scoped_staleness_conflicts(plan, fresh_ctx)
                else:
                    scoped_issues = [
                        "Underlying timetable or calendar changed since this plan was created; revalidation is required."
                    ]
                if scoped_issues:
                    stale_msg = "; ".join(scoped_issues)
                    if stored is not None:
                        failed_actions = [a.model_copy(update={"status": PlanStatus.FAILED}) for a in plan.planned_actions]
                        failed_plan = plan.model_copy(update={"status": PlanStatus.FAILED, "planned_actions": failed_actions})
                        try:
                            task_store.save_execution_state(
                                task.task_id,
                                erp_id,
                                status=PlanStatus.FAILED,
                                current_plan=failed_plan,
                                execution_results=[],
                                event_refs=list(task.event_refs or []),
                            )
                        except TaskNotFoundError:
                            pass
                    _emit_status(status_callback, CalendarPhaseState.FAILED, stale_msg, task.task_id, plan.revision)
                    return PlanExecutionResult(
                        task_id=task.task_id,
                        revision=plan.revision,
                        plan_hash=plan.plan_hash,
                        overall_status=PlanStatus.FAILED,
                        action_outcomes=[],
                        completed_count=0,
                        failed_count=len(plan.planned_actions),
                        skipped_count=0,
                        verified_count=0,
                        summary=f"No changes were made: {stale_msg}",
                        warnings=list(dict.fromkeys([*warnings, stale_msg])),
                        event_refs=list(task.event_refs),
                    )

        ordered_actions = plan_builder.topological_order(plan)
        _emit_status(status_callback, CalendarPhaseState.EXECUTING, "Executing approved actions", task.task_id, plan.revision)

        outcomes_by_id: dict[str, ActionExecutionOutcome] = {}
        ordered_outcomes: list[ActionExecutionOutcome] = []
        event_refs = list(task.event_refs)

        for action in ordered_actions:
            failed_deps = [
                dep for dep in action.dependencies
                if outcomes_by_id.get(dep) is None or outcomes_by_id[dep].status != PlanStatus.COMPLETED
            ]
            idem_key = f"{erp_id}:{plan.task_id}:{plan.revision}:{action.action_id}"

            if failed_deps:
                out = ActionExecutionOutcome(
                    action_id=action.action_id,
                    action_type=action.action_type,
                    status=PlanStatus.SKIPPED,
                    idempotency_key=idem_key,
                    error=f"Skipped because dependency failed: {', '.join(failed_deps)}",
                )
                outcomes_by_id[action.action_id] = out
                ordered_outcomes.append(out)
                continue

            # Idempotent receipt claim for mutating actions (if persisted in task_store).
            claimed = True
            existing_receipt: dict[str, Any] | None = None
            if action.action_type in MUTATING_ACTION_TYPES:
                try:
                    claimed, existing_receipt = task_store.claim_action_receipt(
                        idem_key,
                        task_id=plan.task_id,
                        erp_id=erp_id,
                        action_id=action.action_id,
                        action_type=action.action_type.value,
                    )
                except TaskNotFoundError:
                    if expected_thread is not None:
                        raise
                    claimed = True

            if not claimed and existing_receipt is not None:
                rec_status = str(existing_receipt.get("status") or "")
                if rec_status == PlanStatus.COMPLETED.value:
                    cached_payload = dict(existing_receipt.get("result_payload") or {})
                    out = ActionExecutionOutcome(
                        action_id=action.action_id,
                        action_type=action.action_type,
                        status=PlanStatus.COMPLETED,
                        idempotency_key=idem_key,
                        calendar_id=existing_receipt.get("calendar_id"),
                        google_event_id=existing_receipt.get("google_event_id"),
                        etag=existing_receipt.get("etag"),
                        result=cached_payload,
                    )
                    outcomes_by_id[action.action_id] = out
                    ordered_outcomes.append(out)
                    continue
                if rec_status == PlanStatus.RUNNING.value:
                    err_msg = "Action execution is already in progress concurrently; refusing duplicate mutation."
                    out = ActionExecutionOutcome(
                        action_id=action.action_id,
                        action_type=action.action_type,
                        status=PlanStatus.FAILED,
                        idempotency_key=idem_key,
                        result=dict(existing_receipt.get("result_payload") or {}),
                        error=err_msg,
                    )
                    outcomes_by_id[action.action_id] = out
                    ordered_outcomes.append(out)
                    warnings.append(err_msg)
                    continue

            if fresh_ctx is None and context_refresher is not None and action.action_type == ActionType.FETCH_TIMETABLE:
                s_dt, e_dt = _parse_plan_range(plan)
                fresh_ctx = context_refresher(identity, s_dt, e_dt)

            raw_res = _run_with_safe_retry(
                action,
                identity,
                task_id=plan.task_id,
                idempotency_key=idem_key,
                fresh_ctx=fresh_ctx,
            )
            res_status = str(raw_res.get("status") or "")
            is_failed = bool(raw_res.get("error")) or res_status in (
                "error",
                "failed",
                "calendar_not_connected",
                "unavailable",
                "confirmation_required",
            )
            act_status = PlanStatus.FAILED if is_failed else PlanStatus.COMPLETED
            err_str = str(raw_res.get("error") or raw_res.get("message") or "") if is_failed else None
            if is_failed and err_str:
                failure_kind = classify_execution_failure(err_str, raw_res)
                if failure_kind == "auth_expired":
                    warnings.append("oauth_reauth_required: Google Calendar authorization expired or revoked.")
            cal_id = raw_res.get("calendar_id") or action.input_params.get("calendar_id")
            ev_id = raw_res.get("google_event_id") or raw_res.get("event_id") or raw_res.get("id") or action.input_params.get("event_id")
            etag = raw_res.get("etag")

            out = ActionExecutionOutcome(
                action_id=action.action_id,
                action_type=action.action_type,
                status=act_status,
                idempotency_key=idem_key,
                calendar_id=str(cal_id) if cal_id else None,
                google_event_id=str(ev_id) if ev_id else None,
                etag=str(etag) if etag else None,
                result=raw_res,
                error=err_str,
            )
            outcomes_by_id[action.action_id] = out
            ordered_outcomes.append(out)

            if act_status == PlanStatus.COMPLETED and out.google_event_id and action.action_type in (
                ActionType.CREATE_CALENDAR_EVENT,
                ActionType.CREATE_REMINDER_EVENT,
                ActionType.UPDATE_CALENDAR_EVENT,
            ):
                new_ref = {
                    "action_id": action.action_id,
                    "calendar_id": out.calendar_id or "primary",
                    "google_event_id": out.google_event_id,
                    "etag": out.etag,
                    "summary": action.input_params.get("summary"),
                    "start_iso": action.input_params.get("start_iso"),
                    "end_iso": action.input_params.get("end_iso"),
                }
                if not any(r.get("google_event_id") == out.google_event_id for r in event_refs if isinstance(r, dict)):
                    event_refs.append(new_ref)

        # Authoritative post-write verification
        _emit_status(status_callback, CalendarPhaseState.VERIFYING, "Verifying results", task.task_id, plan.revision)
        verified_outcomes: list[ActionExecutionOutcome] = []
        verified_count = 0
        for out in ordered_outcomes:
            act = next(a for a in plan.planned_actions if a.action_id == out.action_id)
            ver = plan_verifier.verify_action_outcome(act, out, identity)
            if ver.verified and out.status == PlanStatus.COMPLETED:
                verified_count += 1
            elif out.status == PlanStatus.COMPLETED and ver.status == "mismatch":
                warnings.extend(ver.discrepancies)
                out = out.model_copy(update={"status": PlanStatus.FAILED, "error": "; ".join(ver.discrepancies)})
            elif out.status == PlanStatus.COMPLETED and ver.status == "unverified":
                warnings.extend(ver.discrepancies)
            out = out.model_copy(update={"verification": ver})
            verified_outcomes.append(out)

            if act.action_type in MUTATING_ACTION_TYPES:
                try:
                    task_store.finalize_action_receipt(
                        out.idempotency_key,
                        erp_id=erp_id,
                        status=out.status.value,
                        calendar_id=out.calendar_id,
                        google_event_id=out.google_event_id,
                        etag=out.etag,
                        verification_status=ver.status,
                        result_payload=out.result,
                    )
                except Exception:
                    logger.debug("Could not finalize receipt %s", out.idempotency_key, exc_info=True)

        mut_outcomes = [o for o in verified_outcomes if o.action_type in MUTATING_ACTION_TYPES]
        eval_pool = mut_outcomes if mut_outcomes else verified_outcomes

        completed_count = sum(1 for o in eval_pool if o.status == PlanStatus.COMPLETED)
        failed_count = sum(1 for o in eval_pool if o.status == PlanStatus.FAILED)
        skipped_count = sum(1 for o in eval_pool if o.status == PlanStatus.SKIPPED)
        mut_verified_count = sum(
            1 for o in eval_pool if o.status == PlanStatus.COMPLETED and o.verification and o.verification.verified
        )

        if completed_count == len(eval_pool) and mut_verified_count == len(eval_pool):
            overall = PlanStatus.COMPLETED
            final_phase = CalendarPhaseState.COMPLETED
        elif completed_count > 0:
            overall = PlanStatus.PARTIAL
            final_phase = CalendarPhaseState.PARTIALLY_COMPLETED
        else:
            overall = PlanStatus.FAILED
            final_phase = CalendarPhaseState.FAILED

        updated_actions = []
        out_map = {o.action_id: o for o in verified_outcomes}
        for act in plan.planned_actions:
            o = out_map.get(act.action_id)
            updated_actions.append(act.model_copy(update={"status": o.status if o else act.status}))

        updated_plan = plan.model_copy(update={"status": overall, "planned_actions": updated_actions})
        last_ver_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        try:
            task_store.save_execution_state(
                task.task_id,
                erp_id,
                status=overall,
                current_plan=updated_plan,
                execution_results=[o.model_dump() for o in verified_outcomes],
                event_refs=event_refs,
                last_verified_at=last_ver_iso,
            )
        except TaskNotFoundError:
            pass
    except Exception:
        if stored is not None:
            try:
                task_store.save_execution_state(
                    task.task_id,
                    erp_id,
                    status=PlanStatus.FAILED,
                    current_plan=plan.model_copy(update={"status": PlanStatus.FAILED}),
                    execution_results=list(task.execution_results or []),
                    event_refs=list(task.event_refs or []),
                )
            except Exception:
                logger.debug("Could not transition failed task %s out of RUNNING", task.task_id, exc_info=True)
        raise

    try:
        audit_log.log_action(
            erp_id,
            "phase3_goal_auto_execute" if auto_executed else "phase2_execute",
            "success" if overall == PlanStatus.COMPLETED else overall.value.lower(),
            {
                "task_id": task.task_id,
                "goal_id": plan.goal_id,
                "revision": plan.revision,
                "automation_level": plan.automation_level,
                "completed": completed_count,
                "failed": failed_count,
                "skipped": skipped_count,
                "verified": mut_verified_count,
            },
        )
    except Exception:
        pass

    summary = _format_honest_summary(verified_outcomes, plan)
    _emit_status(status_callback, final_phase, summary, task.task_id, plan.revision)

    return PlanExecutionResult(
        task_id=task.task_id,
        revision=plan.revision,
        plan_hash=plan.plan_hash,
        overall_status=overall,
        action_outcomes=verified_outcomes,
        completed_count=completed_count,
        failed_count=failed_count,
        skipped_count=skipped_count,
        verified_count=mut_verified_count,
        summary=summary,
        warnings=list(dict.fromkeys(warnings)),
        event_refs=event_refs,
    )
