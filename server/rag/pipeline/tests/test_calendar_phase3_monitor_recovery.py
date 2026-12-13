"""Tests for Phase 3 bounded goal monitor, multi-worker safety, policies, and failure recovery (§9E, §9F, §9G, §9L)."""

from __future__ import annotations

import datetime
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from api import deps
from pipeline import redis_client
from pipeline.google_calendar import token_vault
from pipeline.timetable import (
    calendar_mcp_client,
    context_retriever,
    goal_engine,
    goal_monitor,
    goal_store,
    notifier,
    plan_builder,
    plan_executor,
    plan_verifier,
    preference_service,
    task_store,
)
from pipeline.timetable.goal_schemas import AutomationLevel, CreateGoalRequest, GoalStatus
from pipeline.timetable.planning_schemas import (
    ActionExecutionOutcome,
    ActionType,
    ContextBundle,
    PlanExecutionResult,
    PlanStatus,
    VerificationOutcome,
)

_IST = ZoneInfo("Asia/Kolkata")
FIXED_NOW = datetime.datetime(2026, 9, 24, 9, 0, tzinfo=_IST)


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "phase3_monitor_test.db"
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(db_path))
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("AURA_ALLOW_ADVANCED_AUTOMATION", raising=False)
    monkeypatch.setenv("AURA_SCHEDULER_ENABLED", "true")
    monkeypatch.setenv("AURA_PHASE3_MONITOR_INTERVAL_SECONDS", "300")
    goal_monitor.stop_goal_monitor()
    preference_service._INITIALIZED_DBS.clear()
    goal_store._INITIALIZED_DBS.clear()
    task_store._INITIALIZED_DBS.clear()
    token_vault._initialized_sqlite_files.clear()
    return db_path


def _make_ctx(
    *,
    erp_id: str = "STU_MON",
    calendar_status: str = "ok",
    calendar_complete: bool = True,
    calendar_linked: bool = True,
    has_write_scope: bool = True,
    calendar_events: list[dict[str, Any]] | None = None,
    timetable_slots: list[dict[str, Any]] | None = None,
    now_dt: datetime.datetime = FIXED_NOW,
) -> ContextBundle:
    prefs = preference_service.get_preferences(erp_id)
    policy = preference_service.get_automation_policy(erp_id)
    goals = goal_store.list_goals(erp_id, status=GoalStatus.ACTIVE)
    return ContextBundle(
        erp_id=erp_id,
        role="student",
        timezone="Asia/Kolkata",
        range_start_iso=now_dt.isoformat(),
        range_end_iso=(now_dt + datetime.timedelta(days=5)).isoformat(),
        timetable_slots=timetable_slots or [],
        timetable_available=True,
        calendar_status=calendar_status,  # type: ignore[arg-type]
        calendar_complete=calendar_complete,
        calendar_linked=calendar_linked,
        has_write_scope=has_write_scope,
        calendar_events=calendar_events or [],
        scheduling_preferences=prefs,
        automation_policy=policy,
        active_goals=goals,
        context_fingerprint=f"fp-{calendar_status}-{len(calendar_events or [])}",
    )


def _utc_iso(dt: datetime.datetime) -> str:
    return dt.astimezone(datetime.timezone.utc).isoformat()


def _create_goal(
    erp_id: str = "STU_MON",
    *,
    title: str = "ML Revision",
    target_minutes: int = 120,
    automation_level: AutomationLevel = AutomationLevel.SUGGEST_ONLY,
    deadline_days: int = 4,
    expires_at_iso: str = "2030-01-01T00:00:00+00:00",
    start_days: int = 0,
    next_eval_iso: str | None = None,
) -> Any:
    start_d = (FIXED_NOW + datetime.timedelta(days=start_days)).date().isoformat()
    g = goal_store.create_goal(
        erp_id,
        CreateGoalRequest(
            title=title,
            subject="ML",
            start_date=start_d,
            deadline_at=_utc_iso(FIXED_NOW + datetime.timedelta(days=deadline_days)),
            expires_at=expires_at_iso,
            target_minutes=target_minutes,
            automation_level=automation_level,
        ),
    )
    if next_eval_iso is not None:
        g = goal_store.update_goal(g.goal_id, erp_id, {"next_evaluation_at": next_eval_iso})
    return g


# ---------------------------------------------------------------------------
# 1. Config, Lifecycle, & deps.py Integration
# ---------------------------------------------------------------------------


def test_monitor_config_and_deps_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AURA_PHASE3_MONITOR_INTERVAL_SECONDS", "not-an-int")
    assert goal_monitor.monitor_interval_seconds() == goal_monitor.DEFAULT_MONITOR_INTERVAL_SECONDS
    monkeypatch.setenv("AURA_PHASE3_MONITOR_INTERVAL_SECONDS", "1")
    assert goal_monitor.monitor_interval_seconds() == 5

    # Disabled via AURA_SCHEDULER_ENABLED
    monkeypatch.setenv("AURA_SCHEDULER_ENABLED", "false")
    goal_monitor.start_goal_monitor()
    assert goal_monitor._monitor_started is False

    # Wire via deps.start_background_services / stop_background_services
    monkeypatch.setenv("AURA_SCHEDULER_ENABLED", "true")
    monkeypatch.setenv("AURA_CALENDAR_SYNC_ENABLED", "false")
    monkeypatch.setenv("AURA_PHASE3_MONITOR_INTERVAL_SECONDS", "60")
    monkeypatch.setattr("pipeline.timetable.notifier.start_scheduler", lambda: None)
    monkeypatch.setattr("pipeline.timetable.notifier.stop_scheduler", lambda: None)
    monkeypatch.setattr(goal_monitor, "run_monitoring_tick", lambda: {"status": "ok"})

    deps.start_background_services()
    assert goal_monitor._monitor_started is True
    assert goal_monitor._monitor_thread is not None and goal_monitor._monitor_thread.is_alive()

    # Idempotent start does not create a second thread
    first_thread = goal_monitor._monitor_thread
    goal_monitor.start_goal_monitor()
    assert goal_monitor._monitor_thread is first_thread

    deps.stop_background_services()
    assert goal_monitor._monitor_started is False
    assert goal_monitor._monitor_thread is None


# ---------------------------------------------------------------------------
# 2. Status Filtering: Active Evaluated; Paused/Cancelled/Expired/Completed Skipped
# ---------------------------------------------------------------------------


def test_monitor_evaluates_active_and_skips_inactive_goals(monkeypatch: pytest.MonkeyPatch) -> None:
    erp_id = "STU_STATUS"
    past_iso = _utc_iso(FIXED_NOW - datetime.timedelta(minutes=5))

    g_active = _create_goal(erp_id, title="Active Goal", target_minutes=60, next_eval_iso=past_iso)
    g_paused = _create_goal(erp_id, title="Paused Goal", target_minutes=60, next_eval_iso=past_iso)
    goal_store.transition_goal_status(g_paused.goal_id, erp_id, GoalStatus.PAUSED)

    g_cancelled = _create_goal(erp_id, title="Cancelled Goal", target_minutes=60, next_eval_iso=past_iso)
    goal_store.transition_goal_status(g_cancelled.goal_id, erp_id, GoalStatus.CANCELLED)

    g_completed = _create_goal(erp_id, title="Completed Goal", target_minutes=60, next_eval_iso=past_iso)
    goal_store.update_goal_progress(g_completed.goal_id, erp_id, completed_minutes=60)

    g_oauth_blocked = _create_goal(erp_id, title="Blocked Auth", target_minutes=60, next_eval_iso=past_iso)
    goal_store.update_goal(
        g_oauth_blocked.goal_id, erp_id, {"decision_metadata": {"blocked_reason": "oauth_reauth_required"}}
    )
    goal_store.transition_goal_status(g_oauth_blocked.goal_id, erp_id, GoalStatus.BLOCKED)

    g_overdue = _create_goal(
        erp_id,
        title="Overdue Goal",
        target_minutes=60,
        start_days=-5,
        deadline_days=-1,
        expires_at_iso=_utc_iso(FIXED_NOW - datetime.timedelta(days=1)),
        next_eval_iso=past_iso,
    )

    # Enqueue explicit jobs for all inactive goals to ensure claimed inactive jobs are cleanly skipped
    for idx, g in enumerate([g_paused, g_cancelled, g_completed, g_oauth_blocked]):
        goal_store.enqueue_monitoring_job(
            g.goal_id, erp_id, trigger_type="manual", idempotency_key=f"inactive:{idx}", next_run_at=past_iso
        )

    evaluated_ids: list[str] = []

    def _fake_ctx(ident, s_dt, e_dt, **kwargs):
        return _make_ctx(erp_id=erp_id)

    orig_eval = goal_engine.evaluate_goal_progress

    def _spy_eval(goal_or_id, ident, **kwargs):
        gid = goal_or_id if isinstance(goal_or_id, str) else goal_or_id.goal_id
        evaluated_ids.append(gid)
        return orig_eval(goal_or_id, ident, **kwargs)

    monkeypatch.setattr(context_retriever, "retrieve_planning_context", _fake_ctx)
    monkeypatch.setattr(goal_engine, "evaluate_goal_progress", _spy_eval)

    res = goal_monitor.run_monitoring_tick(batch_limit=20, now=FIXED_NOW)
    assert res["status"] == "ok"
    assert res["expired"] >= 1
    assert res["enqueued"] == 1  # only g_active was ACTIVE & due
    assert res["skipped"] == 4
    assert evaluated_ids == [g_active.goal_id]
    assert goal_store.get_goal(g_overdue.goal_id, erp_id).status == GoalStatus.EXPIRED  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# 3. Multi-Worker Safety, Redis Fallback, DB Errors & Stale Lease Recovery
# ---------------------------------------------------------------------------


def test_redis_tick_dedup_and_offline_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    erp_id = "STU_REDIS"
    _create_goal(erp_id, title="Redis Goal", next_eval_iso=FIXED_NOW.isoformat())
    monkeypatch.setattr(
        context_retriever,
        "retrieve_planning_context",
        lambda *_a, **_kw: _make_ctx(erp_id=erp_id),
    )

    # 1. When Redis is available, first worker claims tick; second worker skips immediately
    seen_keys: set[str] = set()
    monkeypatch.setattr(redis_client, "available", lambda: True)

    def _fake_setnx(key: str, ttl_seconds: int = 300) -> bool:
        if key in seen_keys:
            return False
        seen_keys.add(key)
        return True

    monkeypatch.setattr(redis_client, "set_if_not_exists", _fake_setnx)

    r1 = goal_monitor.run_monitoring_tick(now=FIXED_NOW)
    r2 = goal_monitor.run_monitoring_tick(now=FIXED_NOW)
    assert r1["status"] == "ok" and r1["enqueued"] == 1
    assert r2["status"] == "skipped" and r2["reason"] == "tick_already_claimed"

    # 2. When Redis raises or is unavailable, gracefully falls back to DB idempotency keys
    monkeypatch.setattr(redis_client, "available", lambda: (_ for _ in ()).throw(RuntimeError("redis down")))
    r3 = goal_monitor.run_monitoring_tick(now=FIXED_NOW)
    assert r3["status"] == "ok"
    # Same bucket already enqueued in r1 -> duplicate job is NOT created
    assert r3["enqueued"] == 0


def test_multi_worker_contention_and_stale_lease_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    erp_id = "STU_MULTI"
    goals = [
        _create_goal(erp_id, title=f"Goal {i}", target_minutes=60, next_eval_iso=FIXED_NOW.isoformat())
        for i in range(4)
    ]
    monkeypatch.setattr(
        context_retriever,
        "retrieve_planning_context",
        lambda *_a, **_kw: _make_ctx(erp_id=erp_id),
    )

    # Simulate an already-crashed RUNNING job whose lease expired
    stale_started = FIXED_NOW - datetime.timedelta(minutes=20)
    _, stale_job = goal_store.enqueue_monitoring_job(
        goals[0].goal_id,
        erp_id,
        trigger_type="crash_test",
        idempotency_key="crash:stale:1",
        next_run_at=_utc_iso(stale_started),
    )
    goal_store.claim_due_monitoring_jobs(
        limit=5, lease_seconds=60, now=stale_started.astimezone(datetime.timezone.utc)
    )

    # Two concurrent workers race on the same tick without Redis
    monkeypatch.setattr(redis_client, "available", lambda: False)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: goal_monitor.run_monitoring_tick(batch_limit=10, now=FIXED_NOW), range(2)))

    total_processed = sum(r["processed"] for r in results)
    total_recovered = sum(r["recovered"] for r in results)
    assert total_recovered == 1
    assert total_processed == 4  # 1 recovered job for goals[0] + 3 due active jobs, zero duplicates


def test_db_unavailable_and_non_student_resilience(monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as m:
        m.setattr(
            goal_store,
            "expire_overdue_goals",
            lambda **_kw: (_ for _ in ()).throw(RuntimeError("db connection lost")),
        )
        res = goal_monitor.run_monitoring_tick(now=FIXED_NOW)
        assert res["status"] == "error"
        assert res["error"] == "RuntimeError"

    # Non-student role blocked cleanly
    erp_id = "FAC_01"
    _create_goal(erp_id, title="Faculty Hijack", next_eval_iso=_utc_iso(FIXED_NOW))
    monkeypatch.setattr(
        goal_monitor,
        "_resolve_background_identity",
        lambda eid: {"erp_id": eid, "role": "faculty"},
    )
    res2 = goal_monitor.run_monitoring_tick(now=FIXED_NOW)
    assert res2["failed"] == 1


# ---------------------------------------------------------------------------
# 4. Automation Policy Levels (0, 1, 2, 3) & Mid-Flight Downgrade/Disable
# ---------------------------------------------------------------------------


def test_automation_levels_0_1_2_3_and_policy_downgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx_events: list[dict[str, Any]] = []
    monkeypatch.setattr(
        context_retriever,
        "retrieve_planning_context",
        lambda *_a, **_kw: _make_ctx(erp_id="STU_POL", calendar_events=ctx_events),
    )

    # Level 0 (Suggest Only): zero calendar writes, notification recorded
    g0 = _create_goal("STU_POL", title="Level 0 Goal", target_minutes=60, automation_level=AutomationLevel.SUGGEST_ONLY, next_eval_iso=FIXED_NOW.isoformat())
    mcp_calls: list[str] = []
    monkeypatch.setattr(
        calendar_mcp_client,
        "execute_phase2_mcp_tool",
        lambda tool, ident, args, *, confirmed=False: mcp_calls.append(tool) or {"status": "created", "event_id": "e1"},
    )

    r0 = goal_monitor.run_monitoring_tick(now=FIXED_NOW)
    assert r0["replanned"] == 1 and r0["executed"] == 0
    assert mcp_calls == []
    notifs0 = goal_store.list_notifications("STU_POL", goal_id=g0.goal_id)
    assert any(n.kind == "recommendation_ready" for n in notifs0)

    # Pause g0 so next tests isolate g1
    goal_store.transition_goal_status(g0.goal_id, "STU_POL", GoalStatus.PAUSED)

    # Level 1 (Confirm Every Change): pending approval notification, zero writes
    preference_service.set_automation_policy("STU_POL", AutomationLevel.CONFIRM_EVERY_CHANGE)
    g1 = _create_goal("STU_POL", title="Level 1 Goal", target_minutes=60, automation_level=AutomationLevel.CONFIRM_EVERY_CHANGE, next_eval_iso=FIXED_NOW.isoformat())
    r1 = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=10))
    assert r1["replanned"] == 1 and r1["executed"] == 0
    assert mcp_calls == []
    revs1 = goal_store.list_goal_revisions(g1.goal_id, "STU_POL")
    assert revs1[0].approval_status == "PENDING"
    notifs1 = goal_store.list_notifications("STU_POL", goal_id=g1.goal_id)
    assert any(n.kind == "approval_required" for n in notifs1)
    goal_store.transition_goal_status(g1.goal_id, "STU_POL", GoalStatus.PAUSED)

    # Level 2 (Limited Approved Automation): executes & verifies goal_session writes
    preference_service.set_automation_policy("STU_POL", AutomationLevel.LIMITED_APPROVED_AUTOMATION)
    g2 = _create_goal("STU_POL", title="Level 2 Goal", target_minutes=60, automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION, next_eval_iso=FIXED_NOW.isoformat())

    created_by_eid: dict[str, dict[str, Any]] = {}

    def _ok_mcp(tool, ident, args, *, confirmed=False):
        mcp_calls.append(tool)
        eid = f"gcal-l2-{len(mcp_calls)}"
        created_by_eid[eid] = {
            "id": eid,
            "status": "confirmed",
            "summary": args.get("summary"),
            "start": {"dateTime": args.get("start_iso")},
            "end": {"dateTime": args.get("end_iso")},
        }
        return {"status": "created", "event_id": eid, "calendar_id": "primary", "etag": '"v1"'}

    monkeypatch.setattr(calendar_mcp_client, "execute_phase2_mcp_tool", _ok_mcp)
    monkeypatch.setattr(
        plan_verifier,
        "_verify_google_event",
        lambda _e, _c, eid: created_by_eid.get(eid),
    )

    r2 = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=20))
    assert r2["executed"] == 1
    assert len(mcp_calls) == 1
    refreshed_g2 = goal_store.get_goal(g2.goal_id, "STU_POL")
    assert refreshed_g2 is not None and len(refreshed_g2.event_refs) == 1
    assert any(n.kind == "goal_auto_executed" for n in goal_store.list_notifications("STU_POL", goal_id=g2.goal_id))
    goal_store.transition_goal_status(g2.goal_id, "STU_POL", GoalStatus.PAUSED)

    # Mid-flight policy disable blocks Level 2 execution even if goal.automation_level == 2
    g_dis = _create_goal("STU_POL", title="Disabled Policy", target_minutes=60, automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION, next_eval_iso=FIXED_NOW.isoformat())
    preference_service.disable_all_automation("STU_POL")
    mcp_calls.clear()
    r_dis = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=30))
    assert r_dis["executed"] == 0
    assert mcp_calls == []
    goal_store.transition_goal_status(g_dis.goal_id, "STU_POL", GoalStatus.PAUSED)

    # Level 3 requires AURA_ALLOW_ADVANCED_AUTOMATION=true
    monkeypatch.setenv("AURA_ALLOW_ADVANCED_AUTOMATION", "true")
    preference_service.set_automation_policy("STU_POL", AutomationLevel.ADVANCED_AUTOMATION)
    g3 = _create_goal("STU_POL", title="Level 3 Goal", target_minutes=60, automation_level=AutomationLevel.ADVANCED_AUTOMATION, next_eval_iso=FIXED_NOW.isoformat())
    r3 = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=40))
    assert r3["executed"] == 1
    assert len(mcp_calls) == 1

    # Daily automation execution cap blocks excess automated writes
    goal_store.transition_goal_status(g3.goal_id, "STU_POL", GoalStatus.PAUSED)
    g_cap = _create_goal("STU_POL", title="Cap Goal", target_minutes=60, automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION, next_eval_iso=FIXED_NOW.isoformat())
    monkeypatch.setattr(plan_executor, "_count_today_auto_executions", lambda _e: plan_executor.MAX_AUTO_EXECUTIONS_PER_DAY)
    mcp_calls.clear()
    r_cap = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=50))
    assert r_cap["executed"] == 0
    assert mcp_calls == []
    assert any(n.kind == "auto_limit_reached" for n in goal_store.list_notifications("STU_POL", goal_id=g_cap.goal_id))


# ---------------------------------------------------------------------------
# 5. Failure Recovery: 429 Backoff, Expired/Revoked OAuth, Partial Execution
# ---------------------------------------------------------------------------


def test_calendar_rate_limit_retries_with_backoff_and_exhausts(monkeypatch: pytest.MonkeyPatch) -> None:
    erp_id = "STU_429"
    g = _create_goal(erp_id, title="Rate Limit Goal", target_minutes=60, next_eval_iso=FIXED_NOW.isoformat())
    monkeypatch.setattr(
        context_retriever,
        "retrieve_planning_context",
        lambda *_a, **_kw: _make_ctx(erp_id=erp_id, calendar_status="rate_limited", calendar_complete=False),
    )

    # Attempt 1 -> retried with backoff
    t1 = FIXED_NOW
    r1 = goal_monitor.run_monitoring_tick(now=t1)
    assert r1["retried"] == 1

    # Attempt 2 -> retried again once next_run_at is due
    t2 = t1 + datetime.timedelta(minutes=6)
    r2 = goal_monitor.run_monitoring_tick(now=t2)
    assert r2["retried"] == 1

    # Attempt 3 (MAX_MONITOR_ATTEMPTS=3) -> FAILED + calendar_unavailable notification
    t3 = t2 + datetime.timedelta(minutes=10)
    r3 = goal_monitor.run_monitoring_tick(now=t3)
    assert r3["failed"] == 1
    assert any(n.kind == "calendar_unavailable" for n in goal_store.list_notifications(erp_id, goal_id=g.goal_id))


def test_expired_oauth_pauses_goal_and_sends_push_alert(monkeypatch: pytest.MonkeyPatch) -> None:
    erp_id = "STU_OAUTH"
    preference_service.set_automation_policy(erp_id, AutomationLevel.LIMITED_APPROVED_AUTOMATION)
    g = _create_goal(
        erp_id,
        title="OAuth Goal",
        target_minutes=60,
        automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION,
        next_eval_iso=FIXED_NOW.isoformat(),
    )

    push_sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        goal_monitor,
        "_get_push_subscriptions_for_user",
        lambda _e: [{"id": "sub1", "erp_id": erp_id, "endpoint": "https://fcm.googleapis.com/x", "p256dh": "k", "auth_key": "a"}],
    )
    monkeypatch.setattr(
        notifier,
        "send_push",
        lambda sub, title, body, url="/dashboard": push_sent.append((title, body)) or True,
    )
    monkeypatch.setattr(
        context_retriever,
        "retrieve_planning_context",
        lambda *_a, **_kw: _make_ctx(erp_id=erp_id, calendar_status="token_expired", calendar_complete=False, calendar_linked=False),
    )

    res = goal_monitor.run_monitoring_tick(now=FIXED_NOW)
    assert res["processed"] == 1
    blocked = goal_store.get_goal(g.goal_id, erp_id)
    assert blocked is not None and blocked.status == GoalStatus.BLOCKED
    assert blocked.decision_metadata.get("blocked_reason") == "oauth_reauth_required"
    assert len(push_sent) == 1
    notifs = goal_store.list_notifications(erp_id, goal_id=g.goal_id)
    assert any(n.kind == "oauth_reauth_required" and n.pushed_at is not None for n in notifs)


def test_partial_execution_recovery_preserves_events_without_duplicates(monkeypatch: pytest.MonkeyPatch) -> None:
    erp_id = "STU_PARTIAL"
    preference_service.set_automation_policy(erp_id, AutomationLevel.LIMITED_APPROVED_AUTOMATION)
    g = _create_goal(
        erp_id,
        title="Partial Recovery",
        target_minutes=120,
        automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION,
        next_eval_iso=FIXED_NOW.isoformat(),
    )

    created_calls: list[dict[str, Any]] = []
    live_events: list[dict[str, Any]] = []

    def _ctx_fn(*_a, **_kw):
        return _make_ctx(erp_id=erp_id, calendar_events=list(live_events))

    def _partial_then_ok_mcp(tool, ident, args, *, confirmed=False):
        created_calls.append(args)
        # First call succeeds; calls 2 & 3 (both executor attempts for action 2) fail with 503; call 4 (recovery) succeeds!
        if len(created_calls) == 1:
            ev = {
                "id": "g-part-1",
                "calendar_id": "primary",
                "status": "confirmed",
                "summary": args["summary"],
                "start": {"dateTime": args["start_iso"]},
                "end": {"dateTime": args["end_iso"]},
                "etag": '"e1"',
            }
            live_events.append(ev)
            return {"status": "created", "event_id": "g-part-1", "calendar_id": "primary", "etag": '"e1"'}
        if len(created_calls) in (2, 3):
            return {"status": "error", "error": "503 Service Unavailable", "status_code": 503}
        ev2 = {
            "id": "g-part-2",
            "calendar_id": "primary",
            "status": "confirmed",
            "summary": args["summary"],
            "start": {"dateTime": args["start_iso"]},
            "end": {"dateTime": args["end_iso"]},
            "etag": '"e2"',
        }
        live_events.append(ev2)
        return {"status": "created", "event_id": "g-part-2", "calendar_id": "primary", "etag": '"e2"'}

    monkeypatch.setattr(context_retriever, "retrieve_planning_context", _ctx_fn)
    monkeypatch.setattr(calendar_mcp_client, "execute_phase2_mcp_tool", _partial_then_ok_mcp)
    monkeypatch.setattr(
        plan_verifier,
        "_verify_google_event",
        lambda _e, _c, eid: next((ev for ev in live_events if ev["id"] == eid), None),
    )

    # Tick 1: creates event 1, fails event 2 -> PARTIAL -> preserves event 1, replans remainder, schedules retry
    r1 = goal_monitor.run_monitoring_tick(now=FIXED_NOW)
    assert r1["retried"] == 1
    g_after_part = goal_store.get_goal(g.goal_id, erp_id)
    assert g_after_part is not None
    assert [ref["google_event_id"] for ref in g_after_part.event_refs] == ["g-part-1"]
    assert any(n.kind == "partial_execution" for n in goal_store.list_notifications(erp_id, goal_id=g.goal_id))

    # Tick 2 (after retry backoff): schedules ONLY remaining 60 min without recreating g-part-1
    t2 = FIXED_NOW + datetime.timedelta(minutes=20)
    r2 = goal_monitor.run_monitoring_tick(now=t2)
    assert r2["executed"] == 1
    assert len(created_calls) == 4  # 1 initial create + 2 failed attempts + 1 recovery create (never duplicated g-part-1)
    g_final = goal_store.get_goal(g.goal_id, erp_id)
    assert g_final is not None
    assert [ref["google_event_id"] for ref in g_final.event_refs] == ["g-part-1", "g-part-2"]


# ---------------------------------------------------------------------------
# 6. Additional Branch Coverage: Completed, Blocked, Deadline24h, Opt, Crash Sync, Result Paths
# ---------------------------------------------------------------------------


def test_monitor_additional_branches_and_error_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    erp_id = "STU_BRANCH"

    # 1. Completed notification path & 24h deadline warning + optimization finding
    g_done = _create_goal(erp_id, title="Done Goal", target_minutes=60, next_eval_iso=FIXED_NOW.isoformat())
    # Give it a past completed event ref so evaluate_goal_progress marks it COMPLETED
    goal_store.update_goal(
        g_done.goal_id,
        erp_id,
        {
            "event_refs": [
                {
                    "google_event_id": "past_1",
                    "calendar_id": "primary",
                    "summary": "Done",
                    "start_iso": (FIXED_NOW - datetime.timedelta(hours=2)).isoformat(),
                    "end_iso": (FIXED_NOW - datetime.timedelta(hours=1)).isoformat(),
                }
            ]
        },
    )
    past_ev = {
        "id": "past_1",
        "calendar_id": "primary",
        "status": "confirmed",
        "summary": "Done",
        "start": (FIXED_NOW - datetime.timedelta(hours=2)).isoformat(),
        "end": (FIXED_NOW - datetime.timedelta(hours=1)).isoformat(),
    }
    monkeypatch.setattr(
        context_retriever,
        "retrieve_planning_context",
        lambda *_a, **_kw: _make_ctx(erp_id=erp_id, calendar_events=[past_ev]),
    )
    r_done = goal_monitor.run_monitoring_tick(now=FIXED_NOW)
    assert r_done["processed"] == 1
    assert goal_store.get_goal(g_done.goal_id, erp_id).status == GoalStatus.COMPLETED  # type: ignore[union-attr]
    assert any(n.kind == "goal_completed" for n in goal_store.list_notifications(erp_id, goal_id=g_done.goal_id))

    # 2. 24h approaching deadline + on-track + optimization finding (overload)
    g_soon = _create_goal(
        erp_id,
        title="Soon Goal",
        target_minutes=60,
        deadline_days=1,
        next_eval_iso=FIXED_NOW.isoformat(),
    )
    # Schedule it completely in upcoming event, plus overloaded extra study event to trigger analyze_schedule_optimization
    preference_service.upsert_preferences(erp_id, {"max_sessions_per_day": 1})
    up_ev1 = {
        "id": "up_1",
        "calendar_id": "primary",
        "status": "confirmed",
        "aura_managed": True,
        "aura_kind": "goal_session",
        "summary": "Soon Goal",
        "start": (FIXED_NOW + datetime.timedelta(hours=2)).isoformat(),
        "end": (FIXED_NOW + datetime.timedelta(hours=3)).isoformat(),
    }
    up_ev2 = {
        "id": "up_2",
        "calendar_id": "primary",
        "status": "confirmed",
        "aura_managed": True,
        "aura_kind": "study_session",
        "summary": "Extra Study",
        "start": (FIXED_NOW + datetime.timedelta(hours=5)).isoformat(),
        "end": (FIXED_NOW + datetime.timedelta(hours=6)).isoformat(),
    }
    goal_store.update_goal(
        g_soon.goal_id,
        erp_id,
        {
            "deadline_at": (FIXED_NOW + datetime.timedelta(hours=18)).isoformat(),
            "event_refs": [
                {
                    "google_event_id": "up_1",
                    "calendar_id": "primary",
                    "summary": "Soon Goal",
                    "start_iso": up_ev1["start"],
                    "end_iso": up_ev1["end"],
                }
            ],
        },
    )
    monkeypatch.setattr(
        context_retriever,
        "retrieve_planning_context",
        lambda *_a, **_kw: _make_ctx(erp_id=erp_id, calendar_events=[up_ev1, up_ev2]),
    )
    r_soon = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=10))
    assert r_soon["processed"] == 1
    soon_notifs = goal_store.list_notifications(erp_id, goal_id=g_soon.goal_id)
    assert any(n.kind == "deadline_approaching" for n in soon_notifs)
    assert any(n.kind == "optimization_finding" for n in soon_notifs)
    goal_store.transition_goal_status(g_soon.goal_id, erp_id, GoalStatus.PAUSED)

    # 3. Infeasible / BLOCKED goal notification
    g_inf = _create_goal(erp_id, title="Impossible", target_minutes=600, deadline_days=1, next_eval_iso=FIXED_NOW.isoformat())
    goal_store.update_goal(g_inf.goal_id, erp_id, {"deadline_at": (FIXED_NOW + datetime.timedelta(hours=2)).isoformat()})
    monkeypatch.setattr(
        context_retriever,
        "retrieve_planning_context",
        lambda *_a, **_kw: _make_ctx(erp_id=erp_id, calendar_events=[]),
    )
    goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=20))
    assert goal_store.get_goal(g_inf.goal_id, erp_id).status == GoalStatus.BLOCKED  # type: ignore[union-attr]
    assert any(n.kind == "goal_infeasible" for n in goal_store.list_notifications(erp_id, goal_id=g_inf.goal_id))

    # 4. Unexpected exception inside job processing triggers retry then fail
    g_err = _create_goal(erp_id, title="Crash Job", target_minutes=60, next_eval_iso=FIXED_NOW.isoformat())
    monkeypatch.setattr(
        context_retriever,
        "retrieve_planning_context",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    r_err1 = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=30))
    assert r_err1["retried"] == 1
    r_err2 = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=40))
    assert r_err2["retried"] == 1
    r_err3 = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=50))
    assert r_err3["failed"] == 1
    goal_store.transition_goal_status(g_err.goal_id, erp_id, GoalStatus.PAUSED)


def test_handle_execution_result_auth_permanent_and_task_sync_edges(monkeypatch: pytest.MonkeyPatch) -> None:
    erp_id = "STU_EXEC_EDGE"
    g = _create_goal(erp_id, title="Edge Goal", target_minutes=60)
    ctx = _make_ctx(erp_id=erp_id)
    _, job = goal_store.enqueue_monitoring_job(g.goal_id, erp_id, trigger_type="test", idempotency_key="edge:1")
    claimed = goal_store.claim_due_monitoring_jobs(limit=5)[0]

    # Auth expired inside PlanExecutionResult pauses goal
    auth_fail = PlanExecutionResult(
        task_id="t1",
        revision=1,
        plan_hash="h1",
        overall_status=PlanStatus.FAILED,
        action_outcomes=[
            ActionExecutionOutcome(
                action_id="a1",
                action_type=ActionType.CREATE_CALENDAR_EVENT,
                status=PlanStatus.FAILED,
                idempotency_key="k1",
                error="401 invalid_grant token_expired",
            )
        ],
        completed_count=0,
        failed_count=1,
        skipped_count=0,
        verified_count=0,
        summary="Token expired",
        warnings=["oauth_reauth_required"],
        event_refs=[],
    )
    out_auth = goal_monitor._handle_execution_result(
        claimed, g, {"erp_id": erp_id, "role": "student"}, ctx, auth_fail, now_utc=FIXED_NOW, now_local=FIXED_NOW
    )
    assert out_auth == "blocked_auth"
    assert goal_store.get_goal(g.goal_id, erp_id).status == GoalStatus.BLOCKED  # type: ignore[union-attr]

    # Permanent failure inside PlanExecutionResult marks job FAILED & notifies
    _, j2 = goal_store.enqueue_monitoring_job(g.goal_id, erp_id, trigger_type="test", idempotency_key="edge:2")
    claimed2 = goal_store.claim_due_monitoring_jobs(limit=5)[0]
    perm_fail = PlanExecutionResult(
        task_id="t2",
        revision=1,
        plan_hash="h2",
        overall_status=PlanStatus.FAILED,
        action_outcomes=[
            ActionExecutionOutcome(
                action_id="a1",
                action_type=ActionType.CREATE_CALENDAR_EVENT,
                status=PlanStatus.FAILED,
                idempotency_key="k2",
                error="400 invalid payload",
            )
        ],
        completed_count=0,
        failed_count=1,
        skipped_count=0,
        verified_count=0,
        summary="400 bad request",
        warnings=[],
        event_refs=[],
    )
    out_perm = goal_monitor._handle_execution_result(
        claimed2, g, {"erp_id": erp_id, "role": "student"}, ctx, perm_fail, now_utc=FIXED_NOW, now_local=FIXED_NOW
    )
    assert out_perm == "failed"
    assert any(n.kind == "execution_failed" for n in goal_store.list_notifications(erp_id, goal_id=g.goal_id))


def test_crash_sync_cooldown_infeasible_deadline_expired_and_pg_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Crash recovery syncs active_task.event_refs onto goal before evaluation
    erp_id = "STU_CRASH_SYNC"
    g_sync = _create_goal(erp_id, title="Crash Sync", target_minutes=60, next_eval_iso=_utc_iso(FIXED_NOW))
    p_sync = plan_builder.build_goal_action_plan(
        g_sync, {"erp_id": erp_id, "role": "student"}, _make_ctx(erp_id=erp_id),
        remaining_minutes=60, revision=1, now_ist=FIXED_NOW,
    )
    t_sync = task_store.create_task(p_sync)
    past_start = (FIXED_NOW - datetime.timedelta(hours=2)).isoformat()
    past_end = (FIXED_NOW - datetime.timedelta(hours=1)).isoformat()
    task_store.save_execution_state(
        t_sync.task_id,
        erp_id,
        status=PlanStatus.PARTIAL,
        current_plan=p_sync,
        execution_results=[],
        event_refs=[{"google_event_id": "crash_ev_1", "calendar_id": "primary", "summary": "Crash Sync", "start_iso": past_start, "end_iso": past_end}],
    )
    goal_store.update_goal(g_sync.goal_id, erp_id, {"active_task_id": t_sync.task_id})
    monkeypatch.setattr(
        context_retriever,
        "retrieve_planning_context",
        lambda *_a, **_kw: _make_ctx(
            erp_id=erp_id,
            calendar_events=[{"id": "crash_ev_1", "calendar_id": "primary", "status": "confirmed", "start": past_start, "end": past_end}],
        ),
    )
    r_sync = goal_monitor.run_monitoring_tick(now=FIXED_NOW)
    assert r_sync["processed"] == 1
    g_synced = goal_store.get_goal(g_sync.goal_id, erp_id)
    assert g_synced is not None and g_synced.status == GoalStatus.COMPLETED
    assert any(ref.get("google_event_id") == "crash_ev_1" for ref in g_synced.event_refs)

    # 2. Deadline passed (while expires_at is future) -> EXPIRED inside _process_monitoring_job
    g_dl_exp = _create_goal(
        erp_id, title="Deadline Passed", target_minutes=60, start_days=-5, deadline_days=-1, next_eval_iso=_utc_iso(FIXED_NOW)
    )
    r_dl = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=10))
    assert r_dl["processed"] == 1
    assert goal_store.get_goal(g_dl_exp.goal_id, erp_id).status == GoalStatus.EXPIRED  # type: ignore[union-attr]
    assert any(n.kind == "goal_expired" for n in goal_store.list_notifications(erp_id, goal_id=g_dl_exp.goal_id))

    # 3. Cooldown blocked & replan infeasible & TaskStateError paths
    g_cd = _create_goal(erp_id, title="Cooldown Goal", target_minutes=60, next_eval_iso=_utc_iso(FIXED_NOW))
    goal_store.update_goal(g_cd.goal_id, erp_id, {"cooldown_until": _utc_iso(FIXED_NOW + datetime.timedelta(hours=1))})
    monkeypatch.setattr(context_retriever, "retrieve_planning_context", lambda *_a, **_kw: _make_ctx(erp_id=erp_id))
    r_cd = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=20))
    assert r_cd["processed"] == 1 and r_cd["replanned"] == 0
    goal_store.transition_goal_status(g_cd.goal_id, erp_id, GoalStatus.PAUSED)

    g_rinf = _create_goal(erp_id, title="Replan Infeasible", target_minutes=120, next_eval_iso=_utc_iso(FIXED_NOW))
    with monkeypatch.context() as m:
        m.setattr(
            goal_engine,
            "replan_goal",
            lambda goal, ident, **kw: goal_engine.ReplanResult(
                replanned=False,
                status="infeasible",
                goal=goal,
                explanation=goal_engine.ExplanationMetadata(summary="No free time", reason_codes=["replan_infeasible"]),
            ),
        )
        r_rinf = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=30))
        assert r_rinf["processed"] == 1
        assert any(n.kind == "goal_infeasible" for n in goal_store.list_notifications(erp_id, goal_id=g_rinf.goal_id))
    goal_store.transition_goal_status(g_rinf.goal_id, erp_id, GoalStatus.PAUSED)

    # TaskStateError from plan_executor.execute_plan is handled gracefully
    preference_service.set_automation_policy(erp_id, AutomationLevel.LIMITED_APPROVED_AUTOMATION)
    g_tse = _create_goal(
        erp_id, title="TSE Goal", target_minutes=60, automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION, next_eval_iso=_utc_iso(FIXED_NOW)
    )
    with monkeypatch.context() as m:
        m.setattr(
            plan_executor,
            "execute_plan",
            lambda *_a, **_kw: (_ for _ in ()).throw(task_store.TaskStateError("blocked by test")),
        )
        r_tse = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=40))
        assert r_tse["skipped"] == 1
    goal_store.transition_goal_status(g_tse.goal_id, erp_id, GoalStatus.PAUSED)

    # Partial permanent failure inside _handle_execution_result completes job without retry
    _, j_perm_part = goal_store.enqueue_monitoring_job(g_tse.goal_id, erp_id, trigger_type="test", idempotency_key="perm_part:1")
    claimed_pp = goal_store.claim_due_monitoring_jobs(limit=5)[0]
    perm_part = PlanExecutionResult(
        task_id="t_pp",
        revision=1,
        plan_hash="h_pp",
        overall_status=PlanStatus.PARTIAL,
        action_outcomes=[
            ActionExecutionOutcome(
                action_id="a1",
                action_type=ActionType.CREATE_CALENDAR_EVENT,
                status=PlanStatus.FAILED,
                idempotency_key="k_pp",
                error="400 invalid event",
            )
        ],
        completed_count=1,
        failed_count=1,
        skipped_count=0,
        verified_count=1,
        summary="1 completed, 1 failed",
        warnings=[],
        event_refs=[],
    )
    with monkeypatch.context() as m:
        m.setattr(goal_engine, "replan_goal", lambda *_a, **_kw: (_ for _ in ()).throw(goal_store.GoalStateError("paused")))
        res_pp = goal_monitor._handle_execution_result(
            claimed_pp, g_tse, {"erp_id": erp_id, "role": "student"}, _make_ctx(erp_id=erp_id), perm_part, now_utc=FIXED_NOW, now_local=FIXED_NOW
        )
        assert res_pp == "partial"

    # 4. Postgres query branches in _resolve_background_identity, _find_due_active_goals, _get_push_subscriptions_for_user
    class _FakeCursor:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self._rows = rows

        def fetchall(self) -> list[dict[str, Any]]:
            return self._rows

    class _FakePgConn:
        def __enter__(self) -> _FakePgConn:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakeCursor:
            return _FakeCursor([{"goal_id": "g_pg", "erp_id": "u_pg"}])

    with monkeypatch.context() as m:
        m.setattr(token_vault, "uses_postgres", lambda: True)
        m.setattr(token_vault, "_connect", lambda immediate=False: _FakePgConn())
        m.setattr(
            goal_monitor.db_conn,
            "query",
            lambda sql, params=(): (
                [{"erp_id": "u_pg", "role": "student", "dept": "ICT", "current_year": 3}]
                if "user_identity_map" in sql
                else [{"id": "sub_pg", "erp_id": "u_pg", "endpoint": "https://fcm.googleapis.com/1", "p256dh": "k", "auth_key": "a"}]
            ),
        )
        ident_pg = goal_monitor._resolve_background_identity("u_pg")
        assert ident_pg["dept"] == "ICT"
        due_pg = goal_monitor._find_due_active_goals(FIXED_NOW, 10)
        assert due_pg == [("g_pg", "u_pg")]
        subs_pg = goal_monitor._get_push_subscriptions_for_user("u_pg")
        assert len(subs_pg) == 1

        # Also exercise push exception branch
        m.setattr(notifier, "send_push", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("push err")))
        assert goal_monitor._deliver_push_best_effort("u_pg", "t", "b") is None

    # Helper branch coverage: _merge_event_refs, _notify_user error suppression, _pause_for_auth_failure error handling, SQLite vs PG query fallback
    merged = goal_monitor._merge_event_refs(
        [{"google_event_id": "e1"}, "not-a-dict", {"summary": "no-id"}],  # type: ignore[list-item]
        [{"google_event_id": "e1"}, {"google_event_id": "e2"}],
    )
    assert [r.get("google_event_id") for r in merged] == ["e1", None, "e2"]

    with monkeypatch.context() as m:
        m.setattr(goal_store, "record_notification", lambda *_a, **_kw: (_ for _ in ()).throw(goal_store.GoalStateError("dup")))
        goal_monitor._notify_user("u_x", goal_id="g_x", kind="k", severity="info", title="t", body="b", idempotency_key="idemp")

        g_tmp = _create_goal("u_auth_err", title="Auth Err", target_minutes=60)
        m.setattr(goal_store, "update_goal", lambda *_a, **_kw: (_ for _ in ()).throw(goal_store.GoalNotFoundError("gone")))
        goal_monitor._pause_for_auth_failure(g_tmp, "u_auth_err", reason="401", now_utc=FIXED_NOW)

    assert goal_monitor._get_push_subscriptions_for_user("u_sqlite") == []

    # Cover goal_monitor cooldown_blocked READY task auto-exec + TaskStateError + Level 1 notification branches
    erp_mon = "STU_MON_L2_RDY"
    preference_service.set_automation_policy(erp_mon, AutomationLevel.LIMITED_APPROVED_AUTOMATION)
    g_rdy = _create_goal(
        erp_mon,
        title="Ready Cooldown",
        target_minutes=60,
        automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION,
        next_eval_iso=_utc_iso(FIXED_NOW),
    )
    p_rdy = plan_builder.build_goal_action_plan(
        g_rdy,
        {"erp_id": erp_mon, "role": "student"},
        _make_ctx(erp_id=erp_mon),
        remaining_minutes=60,
        revision=1,
        effective_automation_level=2,
        now_ist=FIXED_NOW,
    )
    t_rdy = task_store.create_task(p_rdy)
    goal_store.update_goal(
        g_rdy.goal_id,
        erp_mon,
        {"active_task_id": t_rdy.task_id, "cooldown_until": _utc_iso(FIXED_NOW + datetime.timedelta(hours=1))},
    )
    with monkeypatch.context() as m:
        m.setattr(context_retriever, "retrieve_planning_context", lambda *_a, **_kw: _make_ctx(erp_id=erp_mon))
        m.setattr(
            plan_executor,
            "execute_plan",
            lambda *_a, **_kw: (_ for _ in ()).throw(task_store.TaskStateError("simulated tse")),
        )
        res_skip = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=5))
        assert res_skip["skipped"] == 1

    # Also test Level 1 pending-approval notification inside monitor tick
    g_l1 = _create_goal(
        erp_mon,
        title="Level 1 Replan",
        target_minutes=60,
        automation_level=AutomationLevel.CONFIRM_EVERY_CHANGE,
        next_eval_iso=_utc_iso(FIXED_NOW),
    )
    with monkeypatch.context() as m:
        m.setattr(context_retriever, "retrieve_planning_context", lambda *_a, **_kw: _make_ctx(erp_id=erp_mon))
        res_l1 = goal_monitor.run_monitoring_tick(now=FIXED_NOW + datetime.timedelta(minutes=15))
        assert res_l1["processed"] >= 1
        assert any(n.kind == "approval_required" for n in goal_store.list_notifications(erp_mon, goal_id=g_l1.goal_id))


