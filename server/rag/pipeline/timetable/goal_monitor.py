"""Bounded Phase 3 background goal monitoring, evaluation, and recovery worker.

Coordinates across multiple Gunicorn/FastAPI workers via Redis SETNX tick claims
with durable PostgreSQL fallback (`goal_store.claim_due_monitoring_jobs` using
`FOR UPDATE SKIP LOCKED`, heartbeat leases, and idempotency keys).

Security & reliability invariants:
  - Zero background LLM calls: all evaluation, optimization, and drift detection
    are deterministic.
  - Never holds a PostgreSQL connection across external Google Calendar HTTP calls.
  - Enforces user-approved AutomationLevel (0=suggest, 1=confirm, 2/3=goal-scoped
    auto-execute) and halts immediately when disabled, paused, cancelled, or expired.
  - Classifies OAuth/401/403 failures as non-retryable, pauses goal automation via
    BLOCKED status, and notifies the user instead of looping.
"""

from __future__ import annotations

import datetime
import logging
import os
import threading
from typing import Any, Optional
from zoneinfo import ZoneInfo

import db.connection as db_conn
from .. import redis_client
from ..google_calendar import audit_log, token_vault
from . import (
    booking_service,
    booking_store,
    context_retriever,
    goal_engine,
    goal_store,
    notifier,
    notification_coordinator,
    plan_executor,
    plan_verifier,
    preference_service,
    task_store,
)
from .goal_schemas import AutomationLevel, GoalStatus, MonitorJobRecord, SchedulingGoal
from .goal_store import GoalStoreError
from .planning_schemas import ContextBundle, PlanExecutionResult, PlanStatus
from .service import current_cohort
from .task_store import TaskExpiredError, TaskNotFoundError, TaskRevisionMismatchError, TaskStateError

logger = logging.getLogger("aura.timetable.goal_monitor")

DEFAULT_MONITOR_INTERVAL_SECONDS = 300
DEFAULT_LEASE_SECONDS = 300
MAX_MONITOR_ATTEMPTS = 3
_RETRY_BACKOFF_SECONDS = (60, 240, 900)


def monitor_interval_seconds() -> int:
    raw = (os.environ.get("AURA_PHASE3_MONITOR_INTERVAL_SECONDS") or "").strip()
    try:
        val = int(raw) if raw else DEFAULT_MONITOR_INTERVAL_SECONDS
    except ValueError:
        val = DEFAULT_MONITOR_INTERVAL_SECONDS
    return max(5, val)


def scheduler_enabled() -> bool:
    return os.getenv("AURA_SCHEDULER_ENABLED", "true").strip().lower() == "true"


def _now_utc(now: Optional[datetime.datetime] = None) -> datetime.datetime:
    if now is None:
        return datetime.datetime.now(datetime.timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=ZoneInfo("Asia/Kolkata")).astimezone(datetime.timezone.utc)
    return now.astimezone(datetime.timezone.utc)


def _tick_bucket(now_utc: datetime.datetime, interval_seconds: int) -> str:
    slot = int(now_utc.timestamp()) // max(1, interval_seconds)
    return f"{interval_seconds}:{slot}"


def _backoff_iso(now_utc: datetime.datetime, attempt: int) -> str:
    idx = max(0, min(attempt - 1, len(_RETRY_BACKOFF_SECONDS) - 1))
    return (now_utc + datetime.timedelta(seconds=_RETRY_BACKOFF_SECONDS[idx])).isoformat()


def _resolve_background_identity(erp_id: str) -> dict[str, Any]:
    ident: dict[str, Any] = {"erp_id": erp_id, "role": "student"}
    if not token_vault.uses_postgres():
        return ident
    try:
        rows = db_conn.query(
            """SELECT erp_id, role, dept, email, full_name,
                      current_year, current_sem, current_sec,
                      current_lab_group, cohort_term, faculty_initials
               FROM user_identity_map
               WHERE erp_id = %s AND is_active = TRUE
               LIMIT 1""",
            (erp_id,),
        )
        if rows:
            for k, v in current_cohort(dict(rows[0])).items():
                if v is not None:
                    ident[k] = v
    except Exception:
        logger.debug("Could not query user_identity_map for %s; using minimal identity.", erp_id, exc_info=True)
    return ident


def _find_due_active_goals(now_utc: datetime.datetime, limit: int) -> list[tuple[str, str]]:
    safe_limit = max(1, min(int(limit), 100))
    now_iso = now_utc.isoformat()
    with token_vault._connect() as conn:
        goal_store._ensure_tables(conn)
        if token_vault.uses_postgres():
            rows = conn.execute(
                """SELECT g.goal_id, g.erp_id
                   FROM gcal_scheduling_goals g
                   WHERE g.status = 'ACTIVE'
                     AND (g.next_evaluation_at IS NULL OR g.next_evaluation_at <= ?)
                     AND NOT EXISTS (
                         SELECT 1 FROM gcal_monitoring_jobs j
                         WHERE j.goal_id = g.goal_id
                           AND j.status IN ('PENDING', 'RUNNING')
                     )
                   ORDER BY COALESCE(g.next_evaluation_at, g.created_at) ASC
                   LIMIT ?""",
                (now_iso, safe_limit),
            ).fetchall()
            return [(str(r["goal_id"]), str(r["erp_id"])) for r in rows]

        rows = conn.execute(
            """SELECT g.goal_id, g.erp_id, g.next_evaluation_at
               FROM gcal_scheduling_goals g
               WHERE g.status = 'ACTIVE'
                 AND NOT EXISTS (
                     SELECT 1 FROM gcal_monitoring_jobs j
                     WHERE j.goal_id = g.goal_id
                       AND j.status IN ('PENDING', 'RUNNING')
                 )
               ORDER BY COALESCE(g.next_evaluation_at, g.created_at) ASC"""
        ).fetchall()
    due: list[tuple[str, str]] = []
    for r in rows:
        ne_raw = r["next_evaluation_at"]
        ne_dt = goal_store._parse_dt(ne_raw)
        if ne_raw is None or (ne_dt is not None and ne_dt <= now_utc):
            due.append((str(r["goal_id"]), str(r["erp_id"])))
            if len(due) >= safe_limit:
                break
    return due


def _get_push_subscriptions_for_user(erp_id: str) -> list[dict[str, Any]]:
    if not token_vault.uses_postgres():
        return []
    try:
        return db_conn.query(
            """SELECT id, erp_id, endpoint, p256dh, auth_key
               FROM push_subscriptions
               WHERE erp_id = %s AND is_active = TRUE""",
            (erp_id,),
        )
    except Exception:
        logger.debug("Could not load push subscriptions for %s.", erp_id, exc_info=True)
        return []


def _deliver_push_best_effort(
    erp_id: str,
    title: str,
    body: str,
    *,
    url: str = "/dashboard?tab=goals",
) -> Optional[str]:
    subs = _get_push_subscriptions_for_user(erp_id)
    if not subs:
        return None
    delivered = False
    for sub in subs:
        try:
            if notifier.send_push(sub, title, body, url=url):
                delivered = True
        except Exception:
            logger.debug("Push delivery failed for %s.", erp_id, exc_info=True)
    return _now_utc().isoformat() if delivered else None


def _notify_user(
    erp_id: str,
    *,
    goal_id: Optional[str],
    kind: str,
    severity: str,
    title: str,
    body: str,
    idempotency_key: str,
    payload: Optional[dict[str, Any]] = None,
    send_push: bool = False,
) -> None:
    target_url = "/dashboard?tab=goals" if goal_id else "/dashboard"
    clean_payload = dict(payload or {})
    clean_payload.setdefault("url", target_url)
    try:
        created, notice = goal_store.record_notification(
            erp_id,
            goal_id=goal_id,
            kind=kind,
            severity=severity,  # type: ignore[arg-type]
            title=title,
            body=body,
            payload=clean_payload,
            idempotency_key=idempotency_key,
        )
        if created and send_push:
            pushed_at = _deliver_push_best_effort(erp_id, title, body, url=target_url)
            if pushed_at:
                with token_vault._connect(immediate=True) as conn:
                    conn.execute(
                        "UPDATE gcal_goal_notifications SET pushed_at = ? WHERE notification_id = ? AND erp_id = ?",
                        (pushed_at, notice.notification_id, erp_id),
                    )
    except GoalStoreError as exc:
        logger.debug("Notification %s skipped (%s).", idempotency_key, exc)


def _merge_event_refs(
    existing_refs: list[dict[str, Any]],
    new_refs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for ref in [*(existing_refs or []), *(new_refs or [])]:
        if not isinstance(ref, dict):
            continue
        ev_id = str(ref.get("google_event_id") or "")
        if ev_id:
            if ev_id in seen_ids:
                continue
            seen_ids.add(ev_id)
        merged.append(ref)
    return merged


def _pause_for_auth_failure(
    goal: SchedulingGoal,
    erp_id: str,
    *,
    reason: str,
    now_utc: datetime.datetime,
) -> None:
    meta = dict(goal.decision_metadata or {})
    meta["blocked_reason"] = "oauth_reauth_required"
    meta["last_error"] = reason
    try:
        goal = goal_store.update_goal(
            goal.goal_id,
            erp_id,
            {
                "decision_metadata": meta,
                "last_evaluated_at": now_utc.isoformat(),
            },
        )
        if goal.status == GoalStatus.ACTIVE:
            goal_store.transition_goal_status(
                goal.goal_id,
                erp_id,
                GoalStatus.BLOCKED,
                reason="Google Calendar authorization expired or disconnected.",
            )
    except GoalStoreError as exc:
        logger.debug("Could not mark goal %s BLOCKED on auth failure: %s", goal.goal_id, exc)

    _notify_user(
        erp_id,
        goal_id=goal.goal_id,
        kind="oauth_reauth_required",
        severity="critical",
        title="Reconnect Google Calendar",
        body=(
            f"Automated scheduling for '{goal.title}' is paused because Google Calendar "
            "authorization expired or was revoked. Please reconnect in Settings."
        ),
        idempotency_key=f"notif:auth:{goal.goal_id}:rev{goal.current_revision}",
        payload={"goal_id": goal.goal_id, "reason": "oauth_reauth_required"},
        send_push=True,
    )


def _effective_level(goal: SchedulingGoal, policy: Any) -> int:
    if policy.automation_disabled:
        return 0
    return min(int(goal.automation_level), int(policy.effective_level))


def _sync_goal_refs_and_progress(
    goal: SchedulingGoal,
    erp_id: str,
    event_refs: list[dict[str, Any]],
    tz_name: str,
    now_local: datetime.datetime,
) -> SchedulingGoal:
    tz = ZoneInfo(tz_name)
    scheduled_mins = 0
    for ref in event_refs:
        if not isinstance(ref, dict):
            continue
        st = goal_engine._parse_iso(ref.get("start_iso"), tz)
        en = goal_engine._parse_iso(ref.get("end_iso"), tz)
        if st and en and en > st and en > now_local:
            scheduled_mins += int((en - st).total_seconds() // 60)
    goal = goal_store.update_goal(goal.goal_id, erp_id, {"event_refs": event_refs})
    return goal_store.update_goal_progress(
        goal.goal_id,
        erp_id,
        scheduled_minutes=scheduled_mins,
        auto_complete=False,
    )


def _handle_execution_result(
    job: MonitorJobRecord,
    goal: SchedulingGoal,
    identity: dict[str, Any],
    context: ContextBundle,
    exec_res: PlanExecutionResult,
    *,
    now_utc: datetime.datetime,
    now_local: datetime.datetime,
) -> str:
    erp_id = job.erp_id
    merged_refs = _merge_event_refs(goal.event_refs, exec_res.event_refs)
    goal = _sync_goal_refs_and_progress(goal, erp_id, merged_refs, context.timezone, now_local)

    if exec_res.overall_status == PlanStatus.COMPLETED:
        try:
            plan_verifier.verify_goal_events_state(
                erp_id,
                merged_refs,
                observed_events=context.calendar_events if context.calendar_complete else None,
            )
        except Exception:
            logger.debug("Post-execution goal verification skipped for %s.", goal.goal_id, exc_info=True)

        _notify_user(
            erp_id,
            goal_id=goal.goal_id,
            kind="goal_auto_executed",
            severity="success",
            title=f"Updated schedule for {goal.title}",
            body=exec_res.summary,
            idempotency_key=f"notif:exec_ok:{goal.goal_id}:rev{exec_res.revision}",
            payload={
                "goal_id": goal.goal_id,
                "task_id": exec_res.task_id,
                "revision": exec_res.revision,
                "completed_count": exec_res.completed_count,
            },
            send_push=True,
        )
        goal_store.complete_monitoring_job(job.job_id, status="COMPLETED")
        return "executed"

    # Classify failure outcomes for PARTIAL or FAILED.
    failed_outcomes = [o for o in exec_res.action_outcomes if o.status == PlanStatus.FAILED]
    classifications = [
        plan_executor.classify_execution_failure(o.error or "", o.result)
        for o in failed_outcomes
    ]
    if "auth_expired" in classifications or any("oauth_reauth_required" in w for w in exec_res.warnings):
        _pause_for_auth_failure(
            goal,
            erp_id,
            reason=exec_res.summary,
            now_utc=now_utc,
        )
        goal_store.complete_monitoring_job(
            job.job_id, status="COMPLETED", last_error="Paused due to expired/revoked OAuth."
        )
        return "blocked_auth"

    is_transient = any(c in ("rate_limited", "transient") for c in classifications)

    if exec_res.overall_status == PlanStatus.PARTIAL:
        # Preserve succeeded events and replan unmet remainder using fresh calendar state.
        try:
            goal_engine.replan_goal(
                goal,
                identity,
                trigger_type="partial_recovery",
                context=None,
                now_ist=now_utc,
                bypass_cooldown=True,
            )
        except GoalStoreError as exc:
            logger.debug("Partial recovery replan skipped for %s: %s", goal.goal_id, exc)

        _notify_user(
            erp_id,
            goal_id=goal.goal_id,
            kind="partial_execution",
            severity="warning",
            title=f"Partial update for {goal.title}",
            body=f"{exec_res.summary} Completed sessions were preserved.",
            idempotency_key=f"notif:partial:{goal.goal_id}:rev{exec_res.revision}:a{job.attempt}",
            payload={
                "goal_id": goal.goal_id,
                "completed_count": exec_res.completed_count,
                "failed_count": exec_res.failed_count,
            },
            send_push=True,
        )
        if is_transient and job.attempt < MAX_MONITOR_ATTEMPTS:
            goal_store.complete_monitoring_job(
                job.job_id,
                status="PENDING",
                last_error=exec_res.summary[:300],
                next_run_at=_backoff_iso(now_utc, job.attempt),
            )
            return "retried"
        goal_store.complete_monitoring_job(
            job.job_id,
            status="FAILED" if is_transient else "COMPLETED",
            last_error=exec_res.summary[:300],
        )
        return "partial"

    # Full execution failure (COMPLETED == 0)
    if is_transient and job.attempt < MAX_MONITOR_ATTEMPTS:
        goal_store.complete_monitoring_job(
            job.job_id,
            status="PENDING",
            last_error=exec_res.summary[:300],
            next_run_at=_backoff_iso(now_utc, job.attempt),
        )
        return "retried"

    _notify_user(
        erp_id,
        goal_id=goal.goal_id,
        kind="execution_failed",
        severity="critical",
        title=f"Could not update {goal.title}",
        body=exec_res.summary,
        idempotency_key=f"notif:exec_fail:{goal.goal_id}:rev{exec_res.revision}",
        payload={"goal_id": goal.goal_id, "revision": exec_res.revision},
        send_push=True,
    )
    goal_store.complete_monitoring_job(job.job_id, status="FAILED", last_error=exec_res.summary[:300])
    return "failed"


def _process_monitoring_job(
    job: MonitorJobRecord,
    *,
    now_utc: datetime.datetime,
    lease_seconds: int,
) -> str:
    erp_id = job.erp_id
    goal_store.touch_monitoring_heartbeat(job.job_id, lease_seconds=lease_seconds, now=now_utc)

    goal = goal_store.get_goal(job.goal_id, erp_id)
    if goal is None or goal.status in (
        GoalStatus.PAUSED,
        GoalStatus.CANCELLED,
        GoalStatus.EXPIRED,
        GoalStatus.COMPLETED,
    ):
        reason = f"Skipped: goal status is {goal.status.value}" if goal else "Skipped: goal not found"
        goal_store.complete_monitoring_job(job.job_id, status="COMPLETED", last_error=reason)
        return "skipped"

    if goal.status == GoalStatus.BLOCKED and (goal.decision_metadata or {}).get("blocked_reason") == "oauth_reauth_required":
        goal_store.complete_monitoring_job(
            job.job_id, status="COMPLETED", last_error="Skipped: waiting for OAuth reconnect"
        )
        return "skipped"

    identity = _resolve_background_identity(erp_id)
    if identity.get("role") != "student":
        goal_store.complete_monitoring_job(
            job.job_id, status="FAILED", last_error="Non-student account cannot run goal monitoring"
        )
        return "failed"

    # Sync any event_refs that succeeded on an earlier crashed partial task run.
    if goal.active_task_id:
        try:
            active_task = task_store.get_task(goal.active_task_id, erp_id)
            if active_task is not None and active_task.event_refs:
                merged = _merge_event_refs(goal.event_refs, active_task.event_refs)
                if len(merged) != len(goal.event_refs):
                    goal = goal_store.update_goal(goal.goal_id, erp_id, {"event_refs": merged})
        except Exception:
            logger.debug("Could not inspect active task %s for %s.", goal.active_task_id, goal.goal_id, exc_info=True)

    prefs = preference_service.get_preferences(erp_id)
    policy = preference_service.get_automation_policy(erp_id)
    eff_level = _effective_level(goal, policy)

    tz = ZoneInfo("Asia/Kolkata")
    now_local = now_utc.astimezone(tz)
    dl_dt = goal_engine._parse_iso(goal.deadline_at, tz)
    eval_end = dl_dt if (dl_dt is not None and dl_dt > now_local) else (now_local + datetime.timedelta(days=7))

    # No DB connection is held across Google Calendar HTTP calls.
    context = context_retriever.retrieve_planning_context(
        identity,
        now_local,
        eval_end,
        include_calendar=True,
        allow_db_errors=True,
    )
    tz = ZoneInfo(context.timezone)
    now_local = now_utc.astimezone(tz)

    if context.calendar_status in ("token_expired", "vault_error") or (
        context.calendar_status == "not_connected" and (eff_level >= 2 or bool(goal.event_refs))
    ):
        _pause_for_auth_failure(
            goal,
            erp_id,
            reason=f"Calendar status: {context.calendar_status}",
            now_utc=now_utc,
        )
        goal_store.complete_monitoring_job(
            job.job_id,
            status="COMPLETED",
            last_error=f"Paused automation: {context.calendar_status}",
        )
        return "blocked_auth"

    if context.calendar_status in ("rate_limited", "fetch_failed"):
        err_msg = f"Calendar read unavailable ({context.calendar_status})"
        if job.attempt < MAX_MONITOR_ATTEMPTS:
            goal_store.complete_monitoring_job(
                job.job_id,
                status="PENDING",
                last_error=err_msg,
                next_run_at=_backoff_iso(now_utc, job.attempt),
            )
            return "retried"
        _notify_user(
            erp_id,
            goal_id=goal.goal_id,
            kind="calendar_unavailable",
            severity="warning",
            title=f"Calendar check delayed for {goal.title}",
            body="Google Calendar was temporarily unavailable during monitoring.",
            idempotency_key=f"notif:cal_err:{goal.goal_id}:{now_utc.date().isoformat()}",
            payload={"goal_id": goal.goal_id, "calendar_status": context.calendar_status},
        )
        goal_store.complete_monitoring_job(job.job_id, status="FAILED", last_error=err_msg)
        return "failed"

    goal_store.touch_monitoring_heartbeat(job.job_id, lease_seconds=lease_seconds, now=now_utc)
    goal, summary, eval_info = goal_engine.evaluate_goal_progress(
        goal, identity, context=context, now_ist=now_utc
    )

    if goal.status == GoalStatus.EXPIRED:
        _notify_user(
            erp_id,
            goal_id=goal.goal_id,
            kind="goal_expired",
            severity="warning",
            title=f"Goal expired: {goal.title}",
            body=f"'{goal.title}' passed its deadline at {summary.completion_percent}% completion.",
            idempotency_key=f"notif:expired:{goal.goal_id}",
            payload={"goal_id": goal.goal_id},
            send_push=True,
        )
        goal_store.complete_monitoring_job(job.job_id, status="COMPLETED")
        return "expired"

    if goal.status == GoalStatus.COMPLETED:
        _notify_user(
            erp_id,
            goal_id=goal.goal_id,
            kind="goal_completed",
            severity="success",
            title=f"Goal completed: {goal.title}",
            body=f"You reached your target of {goal.target_minutes} minutes for '{goal.title}'.",
            idempotency_key=f"notif:completed:{goal.goal_id}",
            payload={"goal_id": goal.goal_id},
            send_push=True,
        )
        goal_store.complete_monitoring_job(job.job_id, status="COMPLETED")
        return "completed"

    if goal.status == GoalStatus.BLOCKED:
        _notify_user(
            erp_id,
            goal_id=goal.goal_id,
            kind="goal_infeasible",
            severity="critical",
            title=f"Goal blocked: {goal.title}",
            body=eval_info["explanation"]["summary"],
            idempotency_key=f"notif:blocked:{goal.goal_id}:rev{goal.current_revision}",
            payload={"goal_id": goal.goal_id, "explanation": eval_info["explanation"]},
            send_push=True,
        )
        goal_store.complete_monitoring_job(job.job_id, status="COMPLETED")
        return "blocked"

    if dl_dt is not None and (dl_dt - now_local) <= datetime.timedelta(hours=24) and summary.remaining_minutes > 0:
        _notify_user(
            erp_id,
            goal_id=goal.goal_id,
            kind="deadline_approaching",
            severity="warning",
            title=f"Deadline approaching: {goal.title}",
            body=f"{summary.remaining_minutes} minutes remaining before your deadline.",
            idempotency_key=f"notif:deadline24h:{goal.goal_id}:{now_utc.date().isoformat()}",
            payload={"goal_id": goal.goal_id, "remaining_minutes": summary.remaining_minutes},
            send_push=True,
        )

    if not eval_info.get("needs_replan"):
        opt = goal_engine.analyze_schedule_optimization(
            identity, context=context, goals=[goal], now_ist=now_utc
        )
        if opt.findings:
            _notify_user(
                erp_id,
                goal_id=goal.goal_id,
                kind="optimization_finding",
                severity="info",
                title=f"Schedule insight for {goal.title}",
                body=opt.findings[0].description,
                idempotency_key=f"notif:opt:{goal.goal_id}:{now_utc.date().isoformat()}",
                payload={"goal_id": goal.goal_id, "findings": [f.model_dump() for f in opt.findings[:3]]},
            )
        goal_store.complete_monitoring_job(job.job_id, status="COMPLETED")
        return "evaluated"

    # Trigger deterministic adaptive replanning for drift/under-scheduled hours.
    replan_res = goal_engine.replan_goal(
        goal,
        identity,
        trigger_type="monitor_drift",
        context=context,
        now_ist=now_utc,
    )

    if replan_res.status == "cooldown_blocked":
        # If a valid READY recovery/replan task already exists at the current revision and Level >= 2
        # is permitted, execute it rather than stalling a scheduled retry behind replan cooldown.
        policy = preference_service.get_automation_policy(erp_id)
        fresh_goal = goal_store.get_goal(goal.goal_id, erp_id) or goal
        eff_level = _effective_level(fresh_goal, policy)
        if (
            eff_level >= 2
            and fresh_goal.status == GoalStatus.ACTIVE
            and not policy.automation_disabled
            and fresh_goal.active_task_id
            and not (eff_level == 3 and not policy.advanced_automation_allowed)
        ):
            pending_task = task_store.get_task(fresh_goal.active_task_id, erp_id)
            if (
                pending_task is not None
                and pending_task.status == PlanStatus.READY
                and pending_task.current_plan.goal_id == fresh_goal.goal_id
                and plan_executor._count_today_auto_executions(erp_id) < plan_executor.MAX_AUTO_EXECUTIONS_PER_DAY
            ):
                try:
                    exec_res = plan_executor.execute_plan(
                        pending_task.task_id,
                        identity,
                        context_refresher=lambda _i, _s, _e: context,
                        scoped_staleness=True,
                    )
                    return _handle_execution_result(
                        job,
                        fresh_goal,
                        identity,
                        context,
                        exec_res,
                        now_utc=now_utc,
                        now_local=now_local,
                    )
                except (TaskStateError, TaskExpiredError, TaskRevisionMismatchError, TaskNotFoundError) as exc:
                    goal_store.complete_monitoring_job(
                        job.job_id, status="COMPLETED", last_error=str(exc)[:300]
                    )
                    return "skipped"

        goal_store.complete_monitoring_job(
            job.job_id, status="COMPLETED", last_error=replan_res.explanation.summary
        )
        return "cooldown_blocked"

    if replan_res.status == "infeasible":
        _notify_user(
            erp_id,
            goal_id=goal.goal_id,
            kind="goal_infeasible",
            severity="critical",
            title=f"Schedule infeasible: {goal.title}",
            body=replan_res.explanation.summary,
            idempotency_key=f"notif:infeasible:{goal.goal_id}:rev{replan_res.goal.current_revision}",
            payload={"goal_id": goal.goal_id, "explanation": replan_res.explanation.model_dump()},
            send_push=True,
        )
        goal_store.complete_monitoring_job(job.job_id, status="COMPLETED")
        return "infeasible"

    if not replan_res.replanned or replan_res.plan is None:
        goal_store.complete_monitoring_job(job.job_id, status="COMPLETED")
        return "evaluated"

    # Re-read policy immediately before acting so mid-tick user downgrades/disables win.
    policy = preference_service.get_automation_policy(erp_id)
    fresh_goal = goal_store.get_goal(goal.goal_id, erp_id) or replan_res.goal
    eff_level = _effective_level(fresh_goal, policy)

    if eff_level == int(AutomationLevel.SUGGEST_ONLY):
        _notify_user(
            erp_id,
            goal_id=fresh_goal.goal_id,
            kind="recommendation_ready",
            severity="info",
            title=f"Schedule recommendation for {fresh_goal.title}",
            body=replan_res.explanation.summary,
            idempotency_key=f"notif:rec:{fresh_goal.goal_id}:rev{fresh_goal.current_revision}",
            payload={
                "goal_id": fresh_goal.goal_id,
                "revision": fresh_goal.current_revision,
                "explanation": replan_res.explanation.model_dump(),
            },
            send_push=True,
        )
        goal_store.complete_monitoring_job(job.job_id, status="COMPLETED")
        return "recommended"

    if eff_level == int(AutomationLevel.CONFIRM_EVERY_CHANGE):
        _notify_user(
            erp_id,
            goal_id=fresh_goal.goal_id,
            kind="approval_required",
            severity="warning",
            title=f"Approval needed for {fresh_goal.title}",
            body=replan_res.explanation.summary,
            idempotency_key=f"notif:approval:{fresh_goal.goal_id}:rev{fresh_goal.current_revision}",
            payload={
                "goal_id": fresh_goal.goal_id,
                "revision": fresh_goal.current_revision,
                "task_id": fresh_goal.active_task_id,
                "explanation": replan_res.explanation.model_dump(),
            },
            send_push=True,
        )
        goal_store.complete_monitoring_job(job.job_id, status="COMPLETED")
        return "approval_required"

    # Level 2 or opt-in Level 3: strict goal-scoped execution with daily cap & verification.
    if (
        fresh_goal.status != GoalStatus.ACTIVE
        or policy.automation_disabled
        or not fresh_goal.active_task_id
        or (eff_level == 3 and not policy.advanced_automation_allowed)
    ):
        goal_store.complete_monitoring_job(
            job.job_id, status="COMPLETED", last_error="Automation policy or goal state blocked execution"
        )
        return "skipped"

    if plan_executor._count_today_auto_executions(erp_id) >= plan_executor.MAX_AUTO_EXECUTIONS_PER_DAY:
        _notify_user(
            erp_id,
            goal_id=fresh_goal.goal_id,
            kind="auto_limit_reached",
            severity="warning",
            title=f"Daily automation limit reached ({fresh_goal.title})",
            body="Pending schedule update requires manual approval.",
            idempotency_key=f"notif:autolimit:{fresh_goal.goal_id}:{now_utc.date().isoformat()}",
            payload={"goal_id": fresh_goal.goal_id, "revision": fresh_goal.current_revision},
        )
        goal_store.complete_monitoring_job(job.job_id, status="COMPLETED")
        return "approval_required"

    try:
        exec_res = plan_executor.execute_plan(
            fresh_goal.active_task_id,
            identity,
            context_refresher=lambda _i, _s, _e: context,
            scoped_staleness=True,
        )
    except (TaskStateError, TaskExpiredError, TaskRevisionMismatchError, TaskNotFoundError) as exc:
        err_str = str(exc)[:300]
        try:
            audit_log.log_action(
                erp_id,
                "phase3_goal_monitor_blocked",
                "skipped",
                {"goal_id": fresh_goal.goal_id, "reason": err_str},
            )
        except Exception:
            pass
        goal_store.complete_monitoring_job(job.job_id, status="COMPLETED", last_error=err_str)
        return "skipped"

    return _handle_execution_result(
        job,
        fresh_goal,
        identity,
        context,
        exec_res,
        now_utc=now_utc,
        now_local=now_local,
    )


def run_monitoring_tick(
    *,
    batch_limit: int = 25,
    now: Optional[datetime.datetime] = None,
) -> dict[str, Any]:
    """Run one bounded monitoring pass across due goals and pending monitoring jobs."""
    now_utc = _now_utc(now)
    interval = monitor_interval_seconds()
    bucket = _tick_bucket(now_utc, interval)
    lease_seconds = max(DEFAULT_LEASE_SECONDS, interval)

    redis_claimed = True
    try:
        if redis_client.available():
            redis_claimed = redis_client.set_if_not_exists(
                f"aura:p3_goal_monitor_tick:{bucket}",
                ttl_seconds=max(30, interval - 2),
            )
    except Exception:
        logger.debug("Redis tick claim check failed; continuing with DB claims.", exc_info=True)
        redis_claimed = True

    if not redis_claimed:
        return {
            "status": "skipped",
            "reason": "tick_already_claimed",
            "bucket": bucket,
            "expired": 0,
            "recovered": 0,
            "enqueued": 0,
            "claimed": 0,
            "processed": 0,
            "skipped": 0,
            "replanned": 0,
            "executed": 0,
            "retried": 0,
            "failed": 0,
        }

    safe_limit = max(1, min(int(batch_limit), 100))
    summary: dict[str, Any] = {
        "status": "ok",
        "bucket": bucket,
        "expired": 0,
        "recovered": 0,
        "enqueued": 0,
        "claimed": 0,
        "processed": 0,
        "skipped": 0,
        "replanned": 0,
        "executed": 0,
        "retried": 0,
        "failed": 0,
    }

    try:
        summary["expired"] = goal_store.expire_overdue_goals(now=now_utc)
        recovered = goal_store.recover_stale_monitoring_jobs(
            max_attempts=MAX_MONITOR_ATTEMPTS, now=now_utc
        )
        summary["recovered"] = len(recovered)

        due_goals = _find_due_active_goals(now_utc, safe_limit)
        for gid, erp_id in due_goals:
            try:
                created, _ = goal_store.enqueue_monitoring_job(
                    gid,
                    erp_id,
                    trigger_type="periodic_monitor",
                    idempotency_key=f"goal:{gid}:tick:{bucket}",
                    next_run_at=now_utc.isoformat(),
                )
                if created:
                    summary["enqueued"] += 1
            except GoalStoreError as exc:
                logger.debug("Could not enqueue monitoring job for %s: %s", gid, exc)

        claimed_jobs = goal_store.claim_due_monitoring_jobs(
            limit=safe_limit,
            lease_seconds=lease_seconds,
            now=now_utc,
        )
        summary["claimed"] = len(claimed_jobs)
    except Exception as exc:
        logger.warning("Goal monitoring DB setup/claim failed (%s): %s", type(exc).__name__, exc)
        summary["status"] = "error"
        summary["error"] = type(exc).__name__
        return summary

    for job in claimed_jobs:
        try:
            outcome = _process_monitoring_job(job, now_utc=now_utc, lease_seconds=lease_seconds)
            summary["processed"] += 1
            if outcome == "skipped":
                summary["skipped"] += 1
            elif outcome in ("recommended", "approval_required"):
                summary["replanned"] += 1
            elif outcome == "executed":
                summary["replanned"] += 1
                summary["executed"] += 1
            elif outcome == "retried":
                summary["retried"] += 1
            elif outcome == "failed":
                summary["failed"] += 1
        except Exception as exc:
            logger.exception("Monitoring job %s failed unexpectedly: %s", job.job_id, exc)
            summary["processed"] += 1
            err_msg = f"{type(exc).__name__}: {str(exc)[:200]}"
            try:
                if job.attempt < MAX_MONITOR_ATTEMPTS:
                    goal_store.complete_monitoring_job(
                        job.job_id,
                        status="PENDING",
                        last_error=err_msg,
                        next_run_at=_backoff_iso(now_utc, job.attempt),
                    )
                    summary["retried"] += 1
                else:
                    goal_store.complete_monitoring_job(
                        job.job_id, status="FAILED", last_error=err_msg
                    )
                    summary["failed"] += 1
            except Exception:
                summary["failed"] += 1

    try:
        summary["bookings_expired"] = booking_store.expire_due_bookings(now_utc)
        summary["bookings_recovered"] = booking_service.recover_stuck_bookings(now=now_utc)
    except Exception as exc:
        logger.warning("Booking clean-up failed (%s): %s", type(exc).__name__, exc)

    try:
        retry_res = notification_coordinator.process_due_notification_retries(limit=25)
        summary["notification_retries"] = retry_res
    except Exception as exc:
        logger.debug("Notification retry pass failed (%s): %s", type(exc).__name__, exc)

    return summary


_monitor_lock = threading.Lock()
_monitor_started = False
_monitor_stop_event = threading.Event()
_monitor_thread: threading.Thread | None = None


def start_goal_monitor() -> None:
    """Start the bounded Phase 3 goal monitoring daemon thread (idempotent)."""
    if not scheduler_enabled():
        logger.info("[goal_monitor] Goal monitor disabled via AURA_SCHEDULER_ENABLED.")
        return

    global _monitor_started, _monitor_thread
    with _monitor_lock:
        if _monitor_started and _monitor_thread is not None and _monitor_thread.is_alive():
            return
        _monitor_stop_event.clear()
        _monitor_started = True
        interval = monitor_interval_seconds()

        def _loop() -> None:
            if _monitor_stop_event.wait(min(15, interval)):
                return
            while not _monitor_stop_event.is_set():
                try:
                    run_monitoring_tick()
                except Exception:
                    logger.exception("[goal_monitor] Tick failed.")
                if _monitor_stop_event.wait(interval):
                    break

        t = threading.Thread(target=_loop, name="p3-goal-monitor", daemon=True)
        _monitor_thread = t
        t.start()
        logger.info("[goal_monitor] Started Phase 3 goal monitor (interval=%ss).", interval)


def stop_goal_monitor(timeout: float = 2.0) -> None:
    """Stop the Phase 3 goal monitoring daemon thread cleanly."""
    global _monitor_started, _monitor_thread
    with _monitor_lock:
        _monitor_stop_event.set()
        thread = _monitor_thread
        _monitor_started = False
        _monitor_thread = None
    if thread is not None and thread.is_alive():
        thread.join(timeout=timeout)
