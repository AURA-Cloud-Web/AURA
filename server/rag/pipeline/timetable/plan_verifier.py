"""Authoritative post-execution verification (Phase 2 Feature I).

Never marks an action as verified solely because a write API returned 200/201.
Retrieves authoritative state from Google Calendar (`verify_single_event`) or AURA's
effective timetable (`service.get_effective_timetable` / `list_my_changes`) and
compares observed state against the planned outcome.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any, Optional

from ..google_calendar import token_vault
from . import service
from .planning_schemas import (
    ActionExecutionOutcome,
    ActionType,
    PlanStatus,
    PlannedAction,
    VerificationOutcome,
)

logger = logging.getLogger("aura.timetable.plan_verifier")


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _parse_iso_instant(val: Any) -> datetime.datetime | None:
    if not val or not isinstance(val, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(val.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=service._IST)
        return dt.astimezone(datetime.timezone.utc)
    except ValueError:
        return None


def _verify_google_event(erp_id: str, calendar_id: str, event_id: str) -> dict[str, Any] | None:
    """Isolated import hook for `google_calendar.writer.verify_single_event`."""
    from ..google_calendar import writer

    fn = getattr(writer, "verify_single_event", None)
    if fn is not None:
        return fn(erp_id, calendar_id=calendar_id, event_id=event_id)
    # Fallback to writer._get_calendar_event + get_valid_access_token if Wave A hasn't merged.
    from ..google_calendar import client as gcal_client

    hdrs = writer._make_headers(gcal_client.get_valid_access_token(erp_id))
    return writer._get_calendar_event(calendar_id, event_id, hdrs)


def _compare_event_fields(
    expected_params: dict[str, Any],
    observed: dict[str, Any],
) -> list[str]:
    discrepancies: list[str] = []
    if str(observed.get("status") or "").lower() == "cancelled":
        discrepancies.append("Event status is cancelled on Google Calendar.")
        return discrepancies

    expected_summary = expected_params.get("summary")
    observed_summary = observed.get("summary")
    if expected_summary and observed_summary and expected_summary.strip() != str(observed_summary).strip():
        discrepancies.append(f"Summary mismatch: expected {expected_summary!r}, got {observed_summary!r}.")

    for key, obs_key in (("start_iso", "start"), ("end_iso", "end")):
        exp_raw = expected_params.get(key)
        obs_raw = observed.get(obs_key)
        if isinstance(obs_raw, dict):
            obs_raw = obs_raw.get("dateTime") or obs_raw.get("date")
        if exp_raw and obs_raw:
            exp_dt = _parse_iso_instant(str(exp_raw))
            obs_dt = _parse_iso_instant(str(obs_raw))
            if exp_dt is not None and obs_dt is not None:
                if abs((exp_dt - obs_dt).total_seconds()) > 60:
                    discrepancies.append(f"{key} mismatch: expected {exp_raw}, observed {obs_raw}.")
    return discrepancies


def verify_action_outcome(
    action: PlannedAction,
    outcome: ActionExecutionOutcome,
    identity: Any,
) -> VerificationOutcome:
    """Verify one executed action against authoritative storage."""
    checked_at = _now_iso()
    erp_id = str(service.field(identity, "erp_id") or "")

    if outcome.status in (PlanStatus.FAILED, PlanStatus.SKIPPED, PlanStatus.CANCELLED):
        return VerificationOutcome(
            action_id=action.action_id,
            verified=False,
            status="skipped" if outcome.status != PlanStatus.FAILED else "failed",
            authoritative_source="none",
            discrepancies=[outcome.error] if outcome.error else [],
            checked_at=checked_at,
        )

    method = action.verification_method
    if method == "none":
        return VerificationOutcome(
            action_id=action.action_id,
            verified=True,
            status="verified",
            authoritative_source="read_only",
            checked_at=checked_at,
        )

    if method == "google_event_get":
        cal_id = outcome.calendar_id or str(action.input_params.get("calendar_id") or "primary")
        ev_id = outcome.google_event_id or str(action.input_params.get("event_id") or "")
        if not ev_id:
            return VerificationOutcome(
                action_id=action.action_id,
                verified=False,
                status="mismatch",
                authoritative_source="google_calendar",
                discrepancies=["No Google Calendar event_id returned to verify."],
                checked_at=checked_at,
            )
        try:
            observed = _verify_google_event(erp_id, cal_id, ev_id)
        except Exception as exc:
            logger.warning("Authoritative Google Calendar verification failed for %s: %s", ev_id, exc)
            return VerificationOutcome(
                action_id=action.action_id,
                verified=False,
                status="unverified",
                authoritative_source="google_calendar",
                discrepancies=[f"Verification read failed ({type(exc).__name__})."],
                checked_at=checked_at,
            )
        if not observed:
            return VerificationOutcome(
                action_id=action.action_id,
                verified=False,
                status="mismatch",
                authoritative_source="google_calendar",
                discrepancies=["Event was not found on Google Calendar after write."],
                checked_at=checked_at,
            )
        discrepancies = _compare_event_fields(action.input_params, observed)
        return VerificationOutcome(
            action_id=action.action_id,
            verified=not discrepancies,
            status="verified" if not discrepancies else "mismatch",
            authoritative_source="google_calendar",
            observed_state=observed,
            discrepancies=discrepancies,
            checked_at=checked_at,
        )

    if method == "google_event_absent":
        cal_id = outcome.calendar_id or str(action.input_params.get("calendar_id") or "primary")
        ev_id = outcome.google_event_id or str(action.input_params.get("event_id") or "")
        if not ev_id:
            return VerificationOutcome(
                action_id=action.action_id,
                verified=False,
                status="unverified",
                authoritative_source="google_calendar",
                discrepancies=["Missing event_id for deletion verification."],
                checked_at=checked_at,
            )
        try:
            observed = _verify_google_event(erp_id, cal_id, ev_id)
        except Exception as exc:
            logger.warning("Deletion verification failed for %s: %s", ev_id, exc)
            return VerificationOutcome(
                action_id=action.action_id,
                verified=False,
                status="unverified",
                authoritative_source="google_calendar",
                discrepancies=[f"Verification read failed ({type(exc).__name__})."],
                checked_at=checked_at,
            )
        if observed is None or str(observed.get("status") or "").lower() == "cancelled":
            return VerificationOutcome(
                action_id=action.action_id,
                verified=True,
                status="verified",
                authoritative_source="google_calendar",
                observed_state=observed or {"deleted": True},
                checked_at=checked_at,
            )
        return VerificationOutcome(
            action_id=action.action_id,
            verified=False,
            status="mismatch",
            authoritative_source="google_calendar",
            observed_state=observed,
            discrepancies=["Event still exists on Google Calendar after delete request."],
            checked_at=checked_at,
        )

    if method == "effective_timetable_check":
        try:
            effective = service.get_effective_timetable(identity)
            slots = list(effective.get("timetable") or [])
            if action.action_type == ActionType.UPDATE_TIMETABLE_OVERRIDE:
                kind = action.input_params.get("kind")
                day = action.input_params.get("day")
                code = action.input_params.get("course_code")
                name = action.input_params.get("course_name")
                if kind in ("add", "replace"):
                    found = any(
                        (not day or str(s.get("day", "")).lower() == str(day).lower())
                        and (not code or str(s.get("course_code", "")).lower() == str(code).lower())
                        and (not name or str(s.get("course_name", "")).lower() == str(name).lower())
                        for s in slots
                    )
                    if not found:
                        return VerificationOutcome(
                            action_id=action.action_id,
                            verified=False,
                            status="mismatch",
                            authoritative_source="effective_timetable",
                            discrepancies=["Expected timetable slot was not found in effective timetable."],
                            checked_at=checked_at,
                        )
            elif action.action_type == ActionType.UNDO_TIMETABLE_OVERRIDE:
                ov_id = str(action.input_params.get("override_id") or "")
                changes = service.list_my_changes(identity)
                if any(str(c.get("id")) == ov_id for c in changes):
                    return VerificationOutcome(
                        action_id=action.action_id,
                        verified=False,
                        status="mismatch",
                        authoritative_source="effective_timetable",
                        discrepancies=["Override still appears active after undo."],
                        checked_at=checked_at,
                    )
            return VerificationOutcome(
                action_id=action.action_id,
                verified=True,
                status="verified",
                authoritative_source="effective_timetable",
                observed_state={"slot_count": len(slots)},
                checked_at=checked_at,
            )
        except Exception as exc:
            return VerificationOutcome(
                action_id=action.action_id,
                verified=False,
                status="unverified",
                authoritative_source="effective_timetable",
                discrepancies=[f"Timetable verification failed ({type(exc).__name__})."],
                checked_at=checked_at,
            )

    if method == "sync_map_check":
        try:
            mapped = token_vault.get_synced_event_map(erp_id)
            if action.action_type == ActionType.UNSYNC_TIMETABLE and mapped:
                return VerificationOutcome(
                    action_id=action.action_id,
                    verified=False,
                    status="mismatch",
                    authoritative_source="gcal_synced_events",
                    discrepancies=[f"{len(mapped)} synced timetable mapping(s) still present after unsync."],
                    checked_at=checked_at,
                )
            return VerificationOutcome(
                action_id=action.action_id,
                verified=True,
                status="verified",
                authoritative_source="gcal_synced_events",
                observed_state={"mapped_count": len(mapped)},
                checked_at=checked_at,
            )
        except Exception as exc:
            return VerificationOutcome(
                action_id=action.action_id,
                verified=False,
                status="unverified",
                authoritative_source="gcal_synced_events",
                discrepancies=[f"Sync-map verification failed ({type(exc).__name__})."],
                checked_at=checked_at,
            )

    if method == "booking_record_check":
        from . import booking_store

        booking_id = str(outcome.result.get("booking_id") or action.input_params.get("booking_id") or "").strip()
        if not booking_id:
            return VerificationOutcome(
                action_id=action.action_id,
                verified=False,
                status="unverified",
                authoritative_source="gcal_appointments",
                discrepancies=["Missing booking_id for booking verification."],
                checked_at=checked_at,
            )
        try:
            appt = booking_store.get_appointment(booking_id, erp_id)
        except Exception as exc:
            return VerificationOutcome(
                action_id=action.action_id,
                verified=False,
                status="unverified",
                authoritative_source="gcal_appointments",
                discrepancies=[f"Booking verification read failed ({type(exc).__name__})."],
                checked_at=checked_at,
            )
        discrepancies: list[str] = []
        status_val = appt.status.value.lower()
        if action.action_type == ActionType.CANCEL_APPOINTMENT:
            if status_val != "cancelled":
                discrepancies.append(f"Expected cancelled booking, got {status_val!r}.")
        elif action.action_type == ActionType.CONFIRM_APPOINTMENT:
            if status_val not in ("confirmed", "rescheduled"):
                discrepancies.append(f"Expected confirmed booking, got {status_val!r}.")
        elif action.action_type == ActionType.RESCHEDULE_APPOINTMENT:
            if status_val not in ("rescheduled", "confirmed"):
                discrepancies.append(f"Expected rescheduled booking, got {status_val!r}.")
            exp_start = _parse_iso_instant(action.input_params.get("start_at") or outcome.result.get("start_at"))
            obs_start = _parse_iso_instant(appt.start_at)
            if exp_start is not None and obs_start is not None and abs((exp_start - obs_start).total_seconds()) > 60:
                discrepancies.append(f"Rescheduled start_at mismatch (observed {appt.start_at}).")
        elif status_val in ("cancelled", "failed", "expired"):
            discrepancies.append(f"Expected active booking, got {status_val!r}.")

        if discrepancies:
            return VerificationOutcome(
                action_id=action.action_id,
                verified=False,
                status="mismatch",
                authoritative_source="gcal_appointments",
                observed_state={"booking_id": appt.booking_id, "status": status_val, "revision": appt.revision},
                discrepancies=discrepancies,
                checked_at=checked_at,
            )
        return VerificationOutcome(
            action_id=action.action_id,
            verified=True,
            status="verified",
            authoritative_source="gcal_appointments",
            observed_state={
                "booking_id": appt.booking_id,
                "status": status_val,
                "revision": appt.revision,
                "start_at": appt.start_at,
                "end_at": appt.end_at,
            },
            checked_at=checked_at,
        )

    if method == "shared_event_check":
        from . import booking_store

        event_id = str(outcome.result.get("event_id") or action.input_params.get("event_id") or "").strip()
        if not event_id:
            return VerificationOutcome(
                action_id=action.action_id,
                verified=False,
                status="unverified",
                authoritative_source="gcal_shared_events",
                discrepancies=["Missing event_id for shared-event verification."],
                checked_at=checked_at,
            )
        try:
            ev = booking_store.get_shared_event_record(event_id, viewer_erp_id=erp_id)
        except Exception as exc:
            return VerificationOutcome(
                action_id=action.action_id,
                verified=False,
                status="unverified",
                authoritative_source="gcal_shared_events",
                discrepancies=[f"Shared-event verification read failed ({type(exc).__name__})."],
                checked_at=checked_at,
            )
        return VerificationOutcome(
            action_id=action.action_id,
            verified=True,
            status="verified",
            authoritative_source="gcal_shared_events",
            observed_state={"event_id": ev.event_id, "status": ev.status, "my_rsvp": ev.my_rsvp},
            checked_at=checked_at,
        )

    return VerificationOutcome(
        action_id=action.action_id,
        verified=False,
        status="unverified",
        authoritative_source="unknown",
        discrepancies=[f"Unsupported verification method {method!r}."],
        checked_at=checked_at,
    )


def verify_goal_events_state(
    erp_id: str,
    event_refs: list[dict[str, Any]],
    *,
    observed_events: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Verify a list of goal event_refs against observed range events or live Google Calendar."""
    present: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    modified: list[dict[str, Any]] = []
    unverified: list[dict[str, Any]] = []

    obs_by_id = (
        {str(e.get("id")): e for e in observed_events if isinstance(e, dict) and e.get("id")}
        if observed_events is not None
        else None
    )

    for ref in event_refs or []:
        if not isinstance(ref, dict):
            continue
        ev_id = str(ref.get("google_event_id") or "")
        cal_id = str(ref.get("calendar_id") or "primary")
        if not ev_id:
            unverified.append({**ref, "reason": "missing_google_event_id"})
            continue

        if obs_by_id is not None:
            observed = obs_by_id.get(ev_id)
        else:
            try:
                observed = _verify_google_event(erp_id, cal_id, ev_id)
            except Exception as exc:
                unverified.append({**ref, "reason": f"verification_error:{type(exc).__name__}"})
                continue

        if observed is None or str(observed.get("status") or "").lower() == "cancelled":
            missing.append({**ref, "reason": "deleted_or_cancelled"})
            continue

        discrepancies = _compare_event_fields(
            {
                "summary": ref.get("summary"),
                "start_iso": ref.get("start_iso"),
                "end_iso": ref.get("end_iso"),
            },
            observed,
        )
        if discrepancies:
            modified.append({**ref, "discrepancies": discrepancies, "observed": observed})
        else:
            present.append({**ref, "observed": observed})

    return {
        "present": present,
        "missing": missing,
        "modified": modified,
        "unverified": unverified,
    }
