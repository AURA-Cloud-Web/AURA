"""Unit and DB tests for Phase 3 scheduling preferences, goals, revisions, jobs, and notifications."""

from __future__ import annotations

import datetime
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from pipeline.google_calendar import token_vault
from pipeline.timetable import goal_store, preference_service
from pipeline.timetable.goal_schemas import (
    AutomationLevel,
    BlockedWindow,
    CreateGoalRequest,
    DeadlineSourceItem,
    ExplanationMetadata,
    GoalStatus,
    OptimizationFinding,
    OptimizationReport,
    SchedulingGoal,
    SchedulingPreferences,
    SchedulingPreferencesUpdate,
    TimeWindow,
    UpdateGoalRequest,
)
from pipeline.timetable.goal_store import (
    MAX_ACTIVE_GOALS_PER_USER,
    GoalExpiredError,
    GoalLimitExceededError,
    GoalNotFoundError,
    GoalRevisionMismatchError,
    GoalStateError,
)
from pipeline.timetable.preference_service import AutomationPolicyError


@pytest.fixture(autouse=True)
def _isolated_vault_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "phase3_goals_test.db"
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(db_path))
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.delenv("AURA_ALLOW_ADVANCED_AUTOMATION", raising=False)
    preference_service._INITIALIZED_DBS.clear()
    goal_store._INITIALIZED_DBS.clear()
    token_vault._initialized_sqlite_files.clear()
    return db_path


def _future_iso(days: int = 7) -> str:
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=days)).isoformat()


def _past_iso(minutes: int = 30) -> str:
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes)).isoformat()


# ---------------------------------------------------------------------------
# 1. Migration SQL sanity
# ---------------------------------------------------------------------------


def test_migration_024_declares_all_phase3_tables_and_grants() -> None:
    sql_path = Path(__file__).resolve().parents[3] / "db" / "migrations" / "024_calendar_phase3_goals.sql"
    assert sql_path.is_file()
    sql = sql_path.read_text(encoding="utf-8")
    for table in (
        "gcal_scheduling_preferences",
        "gcal_scheduling_goals",
        "gcal_goal_revisions",
        "gcal_monitoring_jobs",
        "gcal_goal_notifications",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in sql
    assert "WHERE status = 'ACTIVE'" in sql
    assert "TO aura_app" in sql
    assert "REVOKE ALL ON" in sql
    assert "gcal_goal_revisions_id_seq" in sql


# ---------------------------------------------------------------------------
# 2. Schema validation & bounds (goal_schemas.py)
# ---------------------------------------------------------------------------


def test_schema_time_and_blocked_window_validation() -> None:
    tw = TimeWindow(start="08:30", end="11:00")
    assert tw.start == "08:30"
    bw = BlockedWindow(start="13:00", end="14:00", day="mon", date="2026-12-14", reason="Lunch")
    assert bw.day == "mon"

    with pytest.raises(ValidationError):
        TimeWindow(start="25:00", end="26:00")
    with pytest.raises(ValidationError):
        TimeWindow(start="14:00", end="14:00")
    with pytest.raises(ValidationError):
        BlockedWindow(start="09:00", end="10:00", date="2026-02-30")
    with pytest.raises(ValidationError):
        BlockedWindow(start="09:00", end="10:00", date="not-a-date")


def test_schema_preferences_validation_bounds_and_cross_field() -> None:
    prefs = SchedulingPreferences(
        erp_id="  202401001  ",
        preferred_days=["MON", "wed", "mon", "Fri"],  # type: ignore[list-item]
    )
    assert prefs.erp_id == "202401001"
    assert prefs.preferred_days == ["mon", "wed", "fri"]
    assert prefs.automation_level == AutomationLevel.SUGGEST_ONLY

    with pytest.raises(ValidationError):
        SchedulingPreferences(erp_id="   ")
    with pytest.raises(ValidationError):
        SchedulingPreferences(erp_id="u1", preferred_days="mon")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        SchedulingPreferences(erp_id="u1", preferred_days=[])
    with pytest.raises(ValidationError):
        SchedulingPreferences(erp_id="u1", preferred_days=["funday"])  # type: ignore[list-item]
    with pytest.raises(ValidationError):
        SchedulingPreferences(erp_id="u1", preferred_session_minutes=180, max_daily_study_minutes=120)
    with pytest.raises(ValidationError):
        SchedulingPreferences(erp_id="u1", late_night_cutoff_hour=24)

    upd = SchedulingPreferencesUpdate(preferred_days=["tue", "thu"], min_break_minutes=20)
    assert upd.preferred_days == ["tue", "thu"]
    with pytest.raises(ValidationError):
        SchedulingPreferencesUpdate(preferred_days="tue")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        SchedulingPreferencesUpdate(preferred_session_minutes=200, max_daily_study_minutes=100)
    with pytest.raises(ValidationError):
        SchedulingPreferencesUpdate(unknown_field=123)  # type: ignore[call-arg]


def test_schema_goal_requests_progress_explanation_and_deadlines() -> None:
    req = CreateGoalRequest(
        title="  DSA Prep  ",
        subject="CS301",
        start_date="2026-12-12",
        deadline_at="2026-12-20T18:00:00",
        target_minutes=300,
        target_sessions=5,
        priority=4,
    )
    assert req.title == "DSA Prep"
    assert req.deadline_at is not None and req.deadline_at.endswith("+00:00")

    with pytest.raises(ValidationError):
        CreateGoalRequest(title="   ", target_minutes=60)
    with pytest.raises(ValidationError):
        CreateGoalRequest(title="Math", target_minutes=10)
    with pytest.raises(ValidationError):
        CreateGoalRequest(title="Math", target_minutes=60, start_date="2026-12-20", deadline_at="2026-12-10T10:00:00Z")
    with pytest.raises(ValidationError):
        CreateGoalRequest(title="Math", target_minutes=60, deadline_at="   ")
    with pytest.raises(ValidationError):
        CreateGoalRequest(title="Math", target_minutes=60, deadline_at="bad-dt")
    with pytest.raises(ValidationError):
        UpdateGoalRequest(title="   ")

    upd = UpdateGoalRequest(title="Updated Title", priority=5)
    assert upd.title == "Updated Title"

    now_iso = _future_iso(0)
    goal = SchedulingGoal(
        goal_id="g1",
        erp_id="u1",
        title="DSA",
        target_minutes=200,
        completed_minutes=50,
        scheduled_minutes=100,
        expires_at=_future_iso(5),
        created_at=now_iso,
        updated_at=now_iso,
    )
    summary = goal.to_progress_summary()
    assert summary.remaining_minutes == 150
    assert summary.completion_percent == 25.0

    exp = ExplanationMetadata(
        summary="Scheduled in morning free window",
        reason_codes=["MORNING_BIAS_MATCH"],
        matched_constraints=["no_class_overlap"],
        unmet_constraints=[],
        score_breakdown={"window_fit": 0.9},
    )
    assert exp.reason_codes == ["MORNING_BIAS_MATCH"]

    finding = OptimizationFinding(
        finding_type="overload",
        title="Heavy Thursday",
        description="5h scheduled",
        affected_dates=["2026-12-17"],
    )
    report = OptimizationReport(
        erp_id="u1",
        generated_at=now_iso,
        range_start="2026-12-14",
        range_end="2026-12-20",
        findings=[finding],
        overall_health="attention_needed",
    )
    assert len(report.findings) == 1

    d1 = DeadlineSourceItem(source_id="s1", source_type="exam_timetable", title="Midsem", due_at="2026-12-25")
    d2 = DeadlineSourceItem(source_id="s2", source_type="syllabus", title="Lab", due_at="2026-12-25T14:00:00Z")
    assert d1.due_at == "2026-12-25"
    assert d2.due_at.endswith("+00:00")


# ---------------------------------------------------------------------------
# 3. Preference Service & Automation Policy
# ---------------------------------------------------------------------------


def test_preferences_crud_and_partial_merge() -> None:
    defaults = preference_service.get_preferences("202401001")
    assert defaults.erp_id == "202401001"
    assert defaults.preferred_session_minutes == 60
    assert defaults.automation_level == AutomationLevel.SUGGEST_ONLY

    updated = preference_service.upsert_preferences(
        "202401001",
        {
            "preferred_days": ["mon", "tue", "thu"],
            "morning_evening_bias": "morning",
            "preferred_session_minutes": 90,
            "max_daily_study_minutes": 180,
            "preferred_windows": [{"start": "08:00", "end": "12:00"}],
        },
    )
    assert updated.morning_evening_bias == "morning"
    assert updated.preferred_session_minutes == 90
    assert len(updated.preferred_windows) == 1

    # Partial update violating stored max_daily_study_minutes must be rejected
    with pytest.raises(ValidationError):
        preference_service.upsert_preferences("202401001", {"preferred_session_minutes": 240})

    # Other user remains isolated with defaults
    other = preference_service.get_preferences("202401002")
    assert other.morning_evening_bias == "balanced"

    assert preference_service.delete_preferences("202401001") is True
    assert preference_service.delete_preferences("202401001") is False
    assert preference_service.get_preferences("202401001").morning_evening_bias == "balanced"


def test_override_learning_threshold_and_reset() -> None:
    erp_id = "202401010"
    # Empty observation -> []
    assert preference_service.record_override_observation(erp_id, {}) == []

    # 1st & 2nd overrides do not surface a suggestion
    assert preference_service.record_override_observation(erp_id, {"preferred_session_minutes": 45}) == []
    assert preference_service.record_override_observation(erp_id, {"preferred_session_minutes": 45}) == []

    # Inconsistent override resets count back to 1
    assert preference_service.record_override_observation(erp_id, {"preferred_session_minutes": 30}) == []
    assert preference_service.record_override_observation(erp_id, {"preferred_session_minutes": 30}) == []

    # 3rd consistent override surfaces suggestion
    suggestions = preference_service.record_override_observation(erp_id, {"preferred_session_minutes": 30})
    assert len(suggestions) == 1
    s = suggestions[0]
    assert s.field == "preferred_session_minutes"
    assert s.suggested_value == 30
    assert s.current_value == 60
    assert s.observation_count == 3
    assert s.requires_confirmation is True

    # Observing value equal to already saved preference clears observation
    assert preference_service.record_override_observation(erp_id, {"preferred_session_minutes": 60}) == []

    # Build up observations again, then reset learned overrides
    for _ in range(3):
        preference_service.record_override_observation(erp_id, {"morning_evening_bias": "evening"})
    preference_service.upsert_preferences(erp_id, {"min_break_minutes": 25})
    cleared = preference_service.reset_learned_preferences(erp_id)
    assert cleared.learned_overrides_json == {}
    assert cleared.min_break_minutes == 25

    # Reset on user with no persisted row succeeds cleanly
    no_row = preference_service.reset_learned_preferences("202499999")
    assert no_row.learned_overrides_json == {}


def test_automation_policy_gating_and_kill_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    erp_id = "202401020"
    p0 = preference_service.get_automation_policy(erp_id)
    assert p0.automation_level == AutomationLevel.SUGGEST_ONLY
    assert p0.effective_level == AutomationLevel.SUGGEST_ONLY
    assert p0.advanced_automation_allowed is False

    p2 = preference_service.set_automation_policy(erp_id, 2)
    assert p2.automation_level == AutomationLevel.LIMITED_APPROVED_AUTOMATION
    assert p2.effective_level == AutomationLevel.LIMITED_APPROVED_AUTOMATION

    # Level 3 blocked unless env flag == "true"
    with pytest.raises(AutomationPolicyError):
        preference_service.set_automation_policy(erp_id, 3)

    with pytest.raises(AutomationPolicyError):
        preference_service.set_automation_policy(erp_id, 99)

    monkeypatch.setenv("AURA_ALLOW_ADVANCED_AUTOMATION", "true")
    p3 = preference_service.set_automation_policy(erp_id, 3)
    assert p3.automation_level == AutomationLevel.ADVANCED_AUTOMATION
    assert p3.effective_level == AutomationLevel.ADVANCED_AUTOMATION
    assert p3.advanced_automation_allowed is True

    # If env flag is turned off later, effective_level clamps safely to 2
    monkeypatch.setenv("AURA_ALLOW_ADVANCED_AUTOMATION", "false")
    p3_clamped = preference_service.get_automation_policy(erp_id)
    assert p3_clamped.effective_level == AutomationLevel.LIMITED_APPROVED_AUTOMATION

    # Instant kill switch
    disabled = preference_service.disable_all_automation(erp_id)
    assert disabled.automation_disabled is True
    assert disabled.automation_level == AutomationLevel.SUGGEST_ONLY
    assert disabled.effective_level == AutomationLevel.SUGGEST_ONLY


# ---------------------------------------------------------------------------
# 4. Goal Store: CRUD, Caps, Transitions, Isolation, Revisions
# ---------------------------------------------------------------------------


def test_goal_creation_cap_and_cross_user_isolation() -> None:
    u1, u2 = "202401101", "202401102"
    created_ids: list[str] = []
    for idx in range(MAX_ACTIVE_GOALS_PER_USER):
        g = goal_store.create_goal(
            u1,
            {
                "title": f"Goal {idx + 1}",
                "target_minutes": 120,
                "priority": 3,
                "expires_at": _future_iso(10),
            },
        )
        created_ids.append(g.goal_id)

    # 6th active goal fails for u1, succeeds for u2
    with pytest.raises(GoalLimitExceededError):
        goal_store.create_goal(u1, {"title": "Overflow", "target_minutes": 60})
    u2_goal = goal_store.create_goal(u2, {"title": "User 2 Goal", "target_minutes": 60})

    # Pause one goal -> now u1 can create another active goal
    goal_store.transition_goal_status(created_ids[0], u1, GoalStatus.PAUSED, reason="User paused")
    new_active = goal_store.create_goal(u1, {"title": "Replacement", "target_minutes": 90})
    assert new_active.status == GoalStatus.ACTIVE

    # Attempting to resume paused goal while 5 are active enforces cap
    with pytest.raises(GoalLimitExceededError):
        goal_store.transition_goal_status(created_ids[0], u1, GoalStatus.ACTIVE)

    # Cross-user isolation
    assert goal_store.get_goal(u2_goal.goal_id, u1) is None
    assert goal_store.get_goal("", u1) is None
    with pytest.raises(GoalNotFoundError):
        goal_store.update_goal(u2_goal.goal_id, u1, {"title": "Hijack"})
    with pytest.raises(GoalNotFoundError):
        goal_store.transition_goal_status(u2_goal.goal_id, u1, GoalStatus.CANCELLED)
    with pytest.raises(GoalNotFoundError):
        goal_store.update_goal_progress(u2_goal.goal_id, u1, completed_minutes=30)

    assert len(goal_store.list_goals(u1, status=GoalStatus.ACTIVE)) == MAX_ACTIVE_GOALS_PER_USER
    assert len(goal_store.list_goals(u1, status=GoalStatus.PAUSED)) == 1
    assert len(goal_store.list_goals(u1)) == MAX_ACTIVE_GOALS_PER_USER + 1


def test_goal_updates_progress_transitions_and_expiry() -> None:
    u1 = "202401201"
    goal = goal_store.create_goal(
        u1,
        {"title": "OS Exam", "target_minutes": 180, "expires_at": _future_iso(5)},
    )
    updated = goal_store.update_goal(
        u1_id := goal.goal_id,
        u1,
        {
            "title": "OS Endsem",
            "constraints": {"avoid_friday": True},
            "automation_level": AutomationLevel.CONFIRM_EVERY_CHANGE,
            "event_refs": [{"google_event_id": "ev_1"}],
        },
    )
    assert updated.title == "OS Endsem"
    assert updated.constraints == {"avoid_friday": True}
    assert updated.automation_level == AutomationLevel.CONFIRM_EVERY_CHANGE

    # Empty patch returns unchanged
    assert goal_store.update_goal(u1_id, u1, {}).title == "OS Endsem"

    # Progress & auto-completion
    p1 = goal_store.update_goal_progress(u1_id, u1, scheduled_minutes=120, increment_completed_minutes=60)
    assert p1.completed_minutes == 60
    assert p1.scheduled_minutes == 120
    assert p1.status == GoalStatus.ACTIVE

    p2 = goal_store.update_goal_progress(u1_id, u1, completed_minutes=180)
    assert p2.status == GoalStatus.COMPLETED

    # Terminal goal rejects updates & transitions
    with pytest.raises(GoalStateError):
        goal_store.update_goal(u1_id, u1, {"title": "Late edit"})
    with pytest.raises(GoalStateError):
        goal_store.transition_goal_status(u1_id, u1, GoalStatus.ACTIVE)

    # Idempotent transition to same status
    assert goal_store.transition_goal_status(u1_id, u1, GoalStatus.COMPLETED).status == GoalStatus.COMPLETED

    # Expiry sweep marks overdue goal EXPIRED and expires pending revisions
    overdue = goal_store.create_goal(
        u1,
        {"title": "Overdue Goal", "target_minutes": 60, "expires_at": _past_iso(10)},
    )
    rev = goal_store.save_goal_revision(
        overdue.goal_id,
        u1,
        trigger_type="initial",
        status="PLAN_READY",
        approval_status="PENDING",
    )
    assert rev.revision == 1

    # Approving an overdue goal rejects with GoalExpiredError and expires it
    with pytest.raises(GoalExpiredError):
        goal_store.approve_goal_revision(overdue.goal_id, u1, expected_revision=1)
    assert goal_store.get_goal(overdue.goal_id, u1).status == GoalStatus.EXPIRED  # type: ignore[union-attr]
    revs = goal_store.list_goal_revisions(overdue.goal_id, u1)
    assert revs[0].approval_status == "EXPIRED"

    # Global expiry sweep
    overdue2 = goal_store.create_goal(
        u1,
        {"title": "Overdue 2", "target_minutes": 60, "expires_at": _past_iso(5)},
    )
    expired_count = goal_store.expire_overdue_goals()
    assert expired_count >= 1
    assert goal_store.get_goal(overdue2.goal_id, u1).status == GoalStatus.EXPIRED  # type: ignore[union-attr]


def test_goal_revision_binding_and_rejection() -> None:
    u1, u2 = "202401301", "202401302"
    goal = goal_store.create_goal(u1, {"title": "CN Revision", "target_minutes": 120, "expires_at": _future_iso(5)})

    r1 = goal_store.save_goal_revision(
        goal.goal_id,
        u1,
        trigger_type="initial",
        status="WAITING_FOR_CONFIRMATION",
        reason_summary="Initial 2-session plan",
        decision_metadata={"summary": "Matched morning preference"},
        plan_snapshot={"sessions": 2},
        approval_status="PENDING",
    )
    assert r1.revision == 1

    r2 = goal_store.save_goal_revision(
        goal.goal_id,
        u1,
        trigger_type="conflict_detected",
        status="WAITING_FOR_CONFIRMATION",
        reason_summary="Moved session due to new calendar event",
        plan_snapshot={"sessions": 2, "shifted": True},
        approval_status="PENDING",
        increment_replan_count=True,
    )
    assert r2.revision == 2
    refreshed = goal_store.get_goal(goal.goal_id, u1)
    assert refreshed is not None and refreshed.current_revision == 2 and refreshed.replan_count == 1

    # Stale revision 1 cannot be approved or rejected
    with pytest.raises(GoalRevisionMismatchError):
        goal_store.approve_goal_revision(goal.goal_id, u1, expected_revision=1)
    with pytest.raises(GoalRevisionMismatchError):
        goal_store.reject_goal_revision(goal.goal_id, u1, expected_revision=1)

    # Cross-user cannot approve
    with pytest.raises(GoalNotFoundError):
        goal_store.approve_goal_revision(goal.goal_id, u2, expected_revision=2)

    # Approve latest revision 2
    approved = goal_store.approve_goal_revision(goal.goal_id, u1, expected_revision=2)
    assert approved.approval_status == "APPROVED"
    assert approved.approved_at is not None

    # Double approve fails
    with pytest.raises(GoalStateError):
        goal_store.approve_goal_revision(goal.goal_id, u1, expected_revision=2)

    # Revision 3 rejected with reason
    r3 = goal_store.save_goal_revision(
        goal.goal_id,
        u1,
        trigger_type="manual_replan",
        status="WAITING_FOR_CONFIRMATION",
        approval_status="PENDING",
    )
    rejected = goal_store.reject_goal_revision(
        goal.goal_id, u1, expected_revision=r3.revision, reason="Too late in the evening"
    )
    assert rejected.approval_status == "REJECTED"
    assert rejected.decision_metadata["rejection_reason"] == "Too late in the evening"

    # Cancelled goal rejects revision creation & approval
    goal_store.transition_goal_status(goal.goal_id, u1, GoalStatus.CANCELLED)
    with pytest.raises(GoalStateError):
        goal_store.save_goal_revision(goal.goal_id, u1, trigger_type="x", status="y")
    with pytest.raises(GoalStateError):
        goal_store.approve_goal_revision(goal.goal_id, u1, expected_revision=r3.revision)


# ---------------------------------------------------------------------------
# 5. Monitoring Jobs & Stale Heartbeat Recovery
# ---------------------------------------------------------------------------


def test_monitoring_jobs_idempotency_concurrency_and_recovery() -> None:
    u1, u2 = "202401401", "202401402"
    g = goal_store.create_goal(u1, {"title": "Monitor Goal", "target_minutes": 120})

    created, j1 = goal_store.enqueue_monitoring_job(
        g.goal_id, u1, trigger_type="periodic_check", idempotency_key="check:g1:1", next_run_at=_past_iso(1)
    )
    assert created is True
    dup, j1_dup = goal_store.enqueue_monitoring_job(
        g.goal_id, u1, trigger_type="periodic_check", idempotency_key="check:g1:1"
    )
    assert dup is False
    assert j1_dup.job_id == j1.job_id

    # Future job is not claimed yet
    _, j_future = goal_store.enqueue_monitoring_job(
        g.goal_id, u1, trigger_type="future", idempotency_key="check:g1:future", next_run_at=_future_iso(1)
    )

    # Cross-user idempotency key collision & missing goal rejected
    with pytest.raises(GoalNotFoundError):
        goal_store.enqueue_monitoring_job(g.goal_id, u2, trigger_type="x", idempotency_key="k2")
    g2 = goal_store.create_goal(u2, {"title": "U2 Goal", "target_minutes": 60})
    with pytest.raises(GoalStateError):
        goal_store.enqueue_monitoring_job(g2.goal_id, u2, trigger_type="x", idempotency_key="check:g1:1")

    # Enqueue 4 more due jobs and claim concurrently across threads -> no duplicate claims
    for i in range(4):
        goal_store.enqueue_monitoring_job(
            g.goal_id, u1, trigger_type="batch", idempotency_key=f"batch:{i}", next_run_at=_past_iso(1)
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: goal_store.claim_due_monitoring_jobs(limit=2), range(4)))
    claimed_all = [job for batch in results for job in batch]
    claimed_ids = [job.job_id for job in claimed_all]
    assert len(claimed_ids) == 5
    assert len(set(claimed_ids)) == 5
    assert j_future.job_id not in claimed_ids

    # Heartbeat & complete
    assert goal_store.touch_monitoring_heartbeat(j1.job_id) is True
    done = goal_store.complete_monitoring_job(j1.job_id, status="COMPLETED")
    assert done.status == "COMPLETED"
    assert done.locked_until is None
    assert goal_store.touch_monitoring_heartbeat(j1.job_id) is False

    # Stale lease recovery: claim -> expired lease -> requeue until max_attempts -> FAILED
    _, j_stale = goal_store.enqueue_monitoring_job(
        g.goal_id, u1, trigger_type="stale_test", idempotency_key="stale:1", next_run_at=_past_iso(5)
    )
    now = datetime.datetime.now(datetime.timezone.utc)
    claimed = goal_store.claim_due_monitoring_jobs(limit=10, lease_seconds=30, now=now)
    assert any(j.job_id == j_stale.job_id and j.attempt == 1 for j in claimed)

    # Advance clock beyond lease -> recover to PENDING
    later = now + datetime.timedelta(seconds=60)
    rec1 = goal_store.recover_stale_monitoring_jobs(max_attempts=2, now=later)
    assert len(rec1) == 1
    assert rec1[0].status == "PENDING"

    # Claim attempt 2, let it expire again -> exceeds max_attempts=2 -> FAILED
    claimed2 = goal_store.claim_due_monitoring_jobs(limit=10, lease_seconds=30, now=later)
    assert any(j.job_id == j_stale.job_id and j.attempt == 2 for j in claimed2)
    rec2 = goal_store.recover_stale_monitoring_jobs(max_attempts=2, now=later + datetime.timedelta(seconds=60))
    assert len(rec2) == 1
    assert rec2[0].status == "FAILED"


# ---------------------------------------------------------------------------
# 6. Goal Notifications
# ---------------------------------------------------------------------------


def test_goal_notifications_idempotency_and_read_isolation() -> None:
    u1, u2 = "202401501", "202401502"
    g1 = goal_store.create_goal(u1, {"title": "Notify Goal", "target_minutes": 90})

    created, n1 = goal_store.record_notification(
        u1,
        goal_id=g1.goal_id,
        kind="replan_proposed",
        severity="warning",
        title="Schedule shifted",
        body="Moved OS prep to Friday",
        payload={"revision": 2},
        idempotency_key="notif:g1:rev2",
    )
    assert created is True
    dup, n1_dup = goal_store.record_notification(
        u1,
        goal_id=g1.goal_id,
        kind="replan_proposed",
        title="Schedule shifted",
        body="Moved OS prep to Friday",
        idempotency_key="notif:g1:rev2",
    )
    assert dup is False
    assert n1_dup.notification_id == n1.notification_id

    # Cross-user goal reference & key collision blocked
    with pytest.raises(GoalNotFoundError):
        goal_store.record_notification(
            u2, goal_id=g1.goal_id, kind="x", title="t", body="b", idempotency_key="u2:k"
        )
    with pytest.raises(GoalStateError):
        goal_store.record_notification(
            u2, goal_id=None, kind="x", title="t", body="b", idempotency_key="notif:g1:rev2"
        )

    assert len(goal_store.list_notifications(u1, unread_only=True, goal_id=g1.goal_id)) == 1
    assert goal_store.list_notifications(u2) == []

    with pytest.raises(GoalNotFoundError):
        goal_store.mark_notification_read(n1.notification_id, u2)

    read_n1 = goal_store.mark_notification_read(n1.notification_id, u1)
    assert read_n1.read_at is not None
    assert goal_store.list_notifications(u1, unread_only=True) == []


# ---------------------------------------------------------------------------
# 7. PostgreSQL branch verification (mocked PG connection)
# ---------------------------------------------------------------------------


def test_postgres_code_paths_execute_with_advisory_locks_and_skip_locked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executed: list[tuple[str, tuple[Any, ...]]] = []
    now_iso = _future_iso(0)
    future_iso = _future_iso(5)

    class _FakeCursor:
        def __init__(self, rows: list[dict[str, Any]] | None = None, rowcount: int = 1) -> None:
            self._rows = rows or []
            self.rowcount = rowcount

        def fetchone(self) -> Any:
            return self._rows[0] if self._rows else None

        def fetchall(self) -> list[Any]:
            return list(self._rows)

    class _FakeConn:
        def __init__(self) -> None:
            self.prefs_saved = False

        def __enter__(self) -> _FakeConn:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakeCursor:
            executed.append((sql, params))
            norm = " ".join(sql.split())
            if "INSERT INTO gcal_scheduling_preferences" in norm:
                self.prefs_saved = True
                return _FakeCursor([])
            if "FOR UPDATE SKIP LOCKED" in norm:
                return _FakeCursor([
                    {
                        "job_id": "mjob_pg_1",
                        "goal_id": "goal_pg_1",
                        "erp_id": "u_pg",
                        "trigger_type": "periodic",
                        "status": "RUNNING",
                        "idempotency_key": "pg:1",
                        "attempt": 1,
                        "next_run_at": now_iso,
                        "locked_until": future_iso,
                        "heartbeat_at": now_iso,
                        "last_error": None,
                        "created_at": now_iso,
                        "updated_at": now_iso,
                    }
                ])
            if "FROM gcal_scheduling_preferences" in norm:
                if not self.prefs_saved:
                    return _FakeCursor([])
                return _FakeCursor([
                    {
                        "erp_id": "u_pg",
                        "preferred_days": ["mon", "tue", "wed", "thu", "fri", "sat"],
                        "preferred_windows": [],
                        "morning_evening_bias": "balanced",
                        "min_break_minutes": 15,
                        "max_daily_study_minutes": 240,
                        "preferred_session_minutes": 60,
                        "max_sessions_per_day": 3,
                        "avoid_late_night": True,
                        "late_night_cutoff_hour": 22,
                        "lecture_buffer_minutes": 15,
                        "exam_priority_weight": 1.5,
                        "blocked_windows": [],
                        "learned_overrides_json": {},
                        "automation_level": 1,
                        "automation_disabled": False,
                        "created_at": now_iso,
                        "updated_at": now_iso,
                    }
                ])
            if "COUNT(*) AS cnt" in norm:
                return _FakeCursor([{"cnt": 0}])
            if "FROM gcal_scheduling_goals" in norm:
                return _FakeCursor([
                    {
                        "goal_id": "goal_pg_1",
                        "erp_id": "u_pg",
                        "title": "PG Goal",
                        "description": None,
                        "goal_type": "study",
                        "subject": None,
                        "start_date": None,
                        "deadline_at": None,
                        "target_minutes": 120,
                        "target_sessions": None,
                        "completed_minutes": 0,
                        "scheduled_minutes": 0,
                        "priority": 3,
                        "constraints_json": {},
                        "automation_level": 0,
                        "status": "ACTIVE",
                        "active_task_id": None,
                        "current_revision": 1,
                        "context_fingerprint": None,
                        "event_refs": [],
                        "decision_metadata": {},
                        "last_evaluated_at": None,
                        "next_evaluation_at": now_iso,
                        "last_replan_at": None,
                        "cooldown_until": None,
                        "replan_count": 0,
                        "expires_at": future_iso,
                        "created_at": now_iso,
                        "updated_at": now_iso,
                    }
                ])
            return _FakeCursor([])

    monkeypatch.setattr(token_vault, "uses_postgres", lambda: True)
    monkeypatch.setattr(token_vault, "_connect", lambda immediate=False: _FakeConn())

    preference_service.set_automation_policy("u_pg", 1)
    preference_service.upsert_preferences("u_pg", {"min_break_minutes": 20})
    preference_service.record_override_observation("u_pg", {"preferred_session_minutes": 45})
    goal_store.create_goal("u_pg", {"title": "PG Goal", "target_minutes": 120}, goal_id="goal_pg_1")
    claimed = goal_store.claim_due_monitoring_jobs(limit=5)
    assert len(claimed) == 1 and claimed[0].job_id == "mjob_pg_1"
    assert any("pg_advisory_xact_lock" in sql for sql, _ in executed)
    assert any("FOR UPDATE SKIP LOCKED" in sql for sql, _ in executed)


def test_additional_store_and_service_edge_cases() -> None:
    with pytest.raises(ValueError):
        preference_service.get_preferences("   ")
    with pytest.raises(ValueError):
        goal_store.create_goal("   ", {"title": "Bad", "target_minutes": 60})

    u1 = "202401601"
    g = goal_store.create_goal(u1, {"title": "Blocked Goal", "target_minutes": 120, "expires_at": _future_iso(5)})
    blocked = goal_store.transition_goal_status(g.goal_id, u1, GoalStatus.BLOCKED, reason="Calendar disconnected")
    assert blocked.status == GoalStatus.BLOCKED
    resumed = goal_store.transition_goal_status(g.goal_id, u1, GoalStatus.ACTIVE, reason="Reconnected")
    assert resumed.status == GoalStatus.ACTIVE

    # Transitioning an expired paused goal to ACTIVE marks it EXPIRED and raises GoalExpiredError
    g_exp = goal_store.create_goal(u1, {"title": "Paused Exp", "target_minutes": 60, "expires_at": _future_iso(1)})
    goal_store.transition_goal_status(g_exp.goal_id, u1, GoalStatus.PAUSED)
    goal_store.update_goal(g_exp.goal_id, u1, {"expires_at": _past_iso(5)})
    with pytest.raises(GoalExpiredError):
        goal_store.transition_goal_status(g_exp.goal_id, u1, GoalStatus.ACTIVE)
    assert goal_store.get_goal(g_exp.goal_id, u1).status == GoalStatus.EXPIRED  # type: ignore[union-attr]

    # Empty claim, missing job complete, retry reschedule, and invalid idempotency keys
    assert goal_store.claim_due_monitoring_jobs(limit=5) == []
    with pytest.raises(GoalNotFoundError):
        goal_store.complete_monitoring_job("nonexistent_job")
    with pytest.raises(ValueError):
        goal_store.enqueue_monitoring_job(g.goal_id, u1, trigger_type="x", idempotency_key="")
    with pytest.raises(ValueError):
        goal_store.record_notification(u1, kind="x", title="t", body="b", idempotency_key="")

    _, retry_job = goal_store.enqueue_monitoring_job(
        g.goal_id, u1, trigger_type="retry_test", idempotency_key="retry:1", next_run_at=_past_iso(1)
    )
    goal_store.claim_due_monitoring_jobs(limit=5)
    rescheduled = goal_store.complete_monitoring_job(
        retry_job.job_id, status="PENDING", last_error="Transient error", next_run_at=_future_iso(1)
    )
    assert rescheduled.status == "PENDING"
    assert rescheduled.last_error == "Transient error"

    # Missing revision approval
    with pytest.raises(GoalNotFoundError):
        goal_store.approve_goal_revision(g.goal_id, u1, expected_revision=1)

    # Helper edge branches in goal_store (_parse_dt, _to_iso_str, _parse_json_col, list/update errors)
    assert goal_store._parse_dt(None) is None
    assert goal_store._parse_dt(datetime.datetime(2026, 9, 24, 10, 0)).tzinfo is datetime.timezone.utc  # type: ignore[union-attr]
    assert goal_store._parse_dt("not-iso") is None
    assert goal_store._to_iso_str(None) is None
    assert goal_store._to_iso_str(datetime.date(2026, 9, 24)) == "2026-09-24"
    assert goal_store._to_iso_str("2026-09-24") == "2026-09-24"
    assert goal_store._parse_json_col(None, {}) == {}
    assert goal_store._parse_json_col([1, 2], []) == [1, 2]
    assert goal_store._parse_json_col("{bad-json", {"d": 1}) == {"d": 1}
    assert goal_store._parse_json_col(123, {"d": 1}) == {"d": 1}
    assert goal_store.get_goal("", u1) is None
    assert goal_store.expire_overdue_goals(u1) == 0

