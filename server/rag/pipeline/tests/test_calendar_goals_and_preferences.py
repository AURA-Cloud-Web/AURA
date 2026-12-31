"""Consolidated calendar Phase 3 goals, preferences/optimizer, and monitor recovery tests."""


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
from zoneinfo import ZoneInfo
from pipeline.google_calendar import audit_log, token_vault
from pipeline.timetable import (
    calendar_mcp_client,
    context_retriever,
    goal_engine,
    goal_store,
    plan_builder,
    plan_executor,
    plan_verifier,
    preference_service,
    service,
    slot_engine,
    task_store,
)
from pipeline.timetable.goal_schemas import (
    AutomationLevel,
    BlockedWindow,
    CreateGoalRequest,
    GoalStatus,
    SchedulingPreferences,
    TimeWindow,
)
from pipeline.timetable.planning_schemas import (
    ActionPlan,
    ActionType,
    CalendarIntentType,
    ConflictItem,
    ContextBundle,
    ExtractedIntent,
    PlanStatus,
    PlannedAction,
    SlotSearchRequest,
)
from pipeline.timetable.task_store import TaskStateError
import time
from api import deps
from pipeline import redis_client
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




# ── test_calendar_phase3_goals ──

def _future_iso(days: int = 7) -> str:
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=days)).isoformat()

def _past_iso(minutes: int = 30) -> str:
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes)).isoformat()

class TestCalendarPhase3Goals:
    @pytest.fixture(autouse=True)
    def _isolated_vault_db(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        db_path = tmp_path / "phase3_goals_test.db"
        monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(db_path))
        monkeypatch.delenv("AUTH_DB_URL", raising=False)
        monkeypatch.delenv("AURA_ALLOW_ADVANCED_AUTOMATION", raising=False)
        preference_service._INITIALIZED_DBS.clear()
        goal_store._INITIALIZED_DBS.clear()
        token_vault._initialized_sqlite_files.clear()
        return db_path

    def test_migration_024_declares_all_phase3_tables_and_grants(self, ) -> None:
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

    def test_schema_time_and_blocked_window_validation(self, ) -> None:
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

    def test_schema_preferences_validation_bounds_and_cross_field(self, ) -> None:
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

    def test_schema_goal_requests_progress_explanation_and_deadlines(self, ) -> None:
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

    def test_preferences_crud_and_partial_merge(self, ) -> None:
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

    def test_override_learning_threshold_and_reset(self, ) -> None:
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

    def test_automation_policy_gating_and_kill_switch(self, monkeypatch: pytest.MonkeyPatch) -> None:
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

    def test_goal_creation_cap_and_cross_user_isolation(self, ) -> None:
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

    def test_goal_updates_progress_transitions_and_expiry(self, ) -> None:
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
                "constraints": {"avoid_weekends": True},
                "automation_level": AutomationLevel.CONFIRM_EVERY_CHANGE,
                "event_refs": [{"google_event_id": "ev_1"}],
            },
        )
        assert updated.title == "OS Endsem"
        dated = goal_store.update_goal(u1_id, u1, {"deadline_at": _future_iso(2)})
        assert goal_store.update_goal(u1_id, u1, {"priority": 2}).deadline_at == dated.deadline_at
        cleared = goal_store.update_goal(u1_id, u1, {"deadline_at": None})
        assert cleared.deadline_at is None and cleared.expires_at != dated.expires_at
        assert updated.constraints == {"avoid_weekends": True}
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
        goal_store.expire_overdue_goals()
        notices = [n for n in goal_store.list_notifications(u1) if n.goal_id == overdue2.goal_id]
        assert [n.kind for n in notices] == ["goal_expired"]
        assert goal_store.get_goal(overdue2.goal_id, u1).status == GoalStatus.EXPIRED  # type: ignore[union-attr]

    def test_goal_revision_binding_and_rejection(self, ) -> None:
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

    def test_monitoring_jobs_idempotency_concurrency_and_recovery(self, ) -> None:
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

    def test_goal_notifications_idempotency_and_read_isolation(self, ) -> None:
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

    def test_postgres_code_paths_execute_with_advisory_locks_and_skip_locked(self, 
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

    def test_additional_store_and_service_edge_cases(self, ) -> None:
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


# ── test_calendar_phase3_preferences_optimizer ──

IST = ZoneInfo("Asia/Kolkata")

_cale_phas_pref_opti_FIXED_NOW = datetime.datetime(2026, 9, 24, 9, 0, tzinfo=IST)  # Thursday

def _student(erp_id: str = "STU2024") -> dict:
    return {
        "erp_id": erp_id,
        "role": "student",
        "dept": "ICT",
        "current_year": 3,
        "current_sem": 5,
        "current_sec": "A",
    }

def _faculty(erp_id: str = "FAC101") -> dict:
    return {"erp_id": erp_id, "role": "faculty", "dept": "ICT"}

def _sample_slots() -> list[dict]:
    return [
        {
            "id": "slot-thu-1",
            "day_of_week": 3,  # Thursday
            "day": "Thursday",
            "start_time": "10:00",
            "end_time": "12:00",
            "course_code": "IT301",
            "course_name": "Operating Systems",
            "session_type": "lecture",
            "room": "LT-1",
        },
        {
            "id": "slot-fri-1",
            "day_of_week": 4,  # Friday
            "day": "Friday",
            "start_time": "14:00",
            "end_time": "16:00",
            "course_code": "IT302",
            "course_name": "Machine Learning",
            "session_type": "lecture",
            "room": "LT-2",
        },
    ]

def _cale_phas_pref_opti__make_ctx(
    *,
    erp_id: str = "STU2024",
    range_start: str = "2026-09-24T09:00:00+05:30",
    range_end: str = "2026-09-28T23:59:00+05:30",
    calendar_events: list[dict] | None = None,
    calendar_complete: bool = True,
    prefs: SchedulingPreferences | None = None,
    slots: list[dict] | None = None,
    holidays: list[str] | None = None,
) -> ContextBundle:
    tt = _sample_slots() if slots is None else slots
    evs = calendar_events or []
    fp = context_retriever.compute_context_fingerprint(
        erp_id=erp_id,
        role="student",
        range_start_iso=range_start,
        range_end_iso=range_end,
        timetable_available=True,
        timetable_slots=tt,
        calendar_status="ok" if calendar_complete else "not_connected",
        calendar_events=evs,
        holidays=holidays or [],
        scheduling_preferences=prefs,
    )
    return ContextBundle(
        erp_id=erp_id,
        role="student",
        timezone="Asia/Kolkata",
        range_start_iso=range_start,
        range_end_iso=range_end,
        timetable_slots=tt,
        timetable_available=True,
        calendar_preferences={"calendar_id": "primary", "timezone": "Asia/Kolkata", "reminders": [15]},
        calendar_status="ok" if calendar_complete else "not_connected",
        calendar_complete=calendar_complete,
        calendar_linked=calendar_complete,
        has_write_scope=calendar_complete,
        calendars_checked=["primary"] if calendar_complete else [],
        calendar_events=evs,
        holidays=holidays or [],
        context_fingerprint=fp,
        scheduling_preferences=prefs,
    )

class TestCalendarPhase3PreferencesOptimizer:
    @pytest.fixture(autouse=True)
    def _isolated_vault(self, tmp_path, monkeypatch):
        db_file = tmp_path / "phase3_w2a.db"
        monkeypatch.delenv("AUTH_DB_URL", raising=False)
        monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(db_file))
        monkeypatch.delenv("AURA_ALLOW_ADVANCED_AUTOMATION", raising=False)
        task_store._INITIALIZED_DBS.clear()
        goal_store._INITIALIZED_DBS.clear()
        preference_service._INITIALIZED_DBS.clear()
        token_vault._initialized_sqlite_files.clear()

    def test_context_retriever_loads_prefs_goals_and_deadlines_when_unlinked(self, monkeypatch):
        preference_service.upsert_preferences(
            "STU2024",
            {
                "preferred_days": ["mon", "thu", "fri"],
                "morning_evening_bias": "evening",
                "lecture_buffer_minutes": 20,
            },
        )
        goal = goal_store.create_goal(
            "STU2024",
            CreateGoalRequest(
                title="DBMS Prep",
                subject="DBMS",
                deadline_at="2026-09-28T23:59:00+05:30",
                target_minutes=180,
            ),
        )

        monkeypatch.setattr(token_vault, "is_linked", lambda _erp: False)
        monkeypatch.setattr(
            service,
            "get_effective_timetable",
            lambda _ident: {"timetable": _sample_slots(), "cohort": {"year": 3, "sem": 5, "sec": "A"}},
        )
        monkeypatch.setattr(service, "list_my_changes", lambda _ident: [])
        monkeypatch.setattr(
            context_retriever,
            "_call_reader_list_events",
            lambda _erp, _s, _e: {
                "status": "not_connected",
                "events": [
                    {
                        "id": "ex-1",
                        "calendar_id": "primary",
                        "summary": "DBMS Mid-Sem Exam",
                        "start": "2026-09-27T10:00:00+05:30",
                        "end": "2026-09-27T12:00:00+05:30",
                        "aura_kind": "exam",
                    }
                ],
                "calendars_checked": [],
                "warnings": [],
            },
        )

        class _FailingProvider:
            def get_deadlines(self, *_args, **_kwargs):
                raise RuntimeError("boom")

        ctx = context_retriever.retrieve_planning_context(
            _student(),
            _cale_phas_pref_opti_FIXED_NOW,
            _cale_phas_pref_opti_FIXED_NOW + datetime.timedelta(days=4),
            deadline_providers=[
                context_retriever.GoalDeadlineProvider(),
                context_retriever.ExamCalendarDeadlineProvider(),
                _FailingProvider(),
            ],
        )
        assert ctx.calendar_linked is False
        assert ctx.scheduling_preferences is not None
        assert ctx.scheduling_preferences.morning_evening_bias == "evening"
        assert len(ctx.active_goals) == 1
        assert ctx.active_goals[0].goal_id == goal.goal_id
        source_ids = {d.source_id for d in ctx.deadlines}
        assert f"goal:{goal.goal_id}" in source_ids
        assert "cal:ex-1" in source_ids
        assert any("Deadline source _FailingProvider unavailable" in w for w in ctx.calendar_warnings)

        # Changing preferences changes context_fingerprint.
        fp_before = ctx.context_fingerprint
        updated_prefs = preference_service.upsert_preferences("STU2024", {"min_break_minutes": 45})
        fp_after = context_retriever.compute_context_fingerprint(
            erp_id="STU2024",
            role="student",
            range_start_iso=ctx.range_start_iso,
            range_end_iso=ctx.range_end_iso,
            timetable_available=True,
            timetable_slots=ctx.timetable_slots,
            calendar_status=ctx.calendar_status,
            calendar_events=ctx.calendar_events,
            holidays=ctx.holidays,
            scheduling_preferences=updated_prefs,
            deadlines=ctx.deadlines,
        )
        assert fp_before != fp_after

    def test_slot_engine_respects_saved_prefs_overrides_and_caps(self):
        prefs = SchedulingPreferences(
            erp_id="STU2024",
            preferred_days=["fri"],
            preferred_windows=[TimeWindow(start="17:00", end="20:00")],
            morning_evening_bias="evening",
            min_break_minutes=30,
            max_daily_study_minutes=120,
            preferred_session_minutes=60,
            max_sessions_per_day=2,
            avoid_late_night=True,
            late_night_cutoff_hour=21,
            lecture_buffer_minutes=30,
            blocked_windows=[
                BlockedWindow(day="thu", start="17:00", end="19:00", reason="Club meet"),
                BlockedWindow(date="2026-09-25", start="09:00", end="10:00", reason="Errand"),
            ],
        )
        existing_events = [
            {
                "id": "study-prev",
                "calendar_id": "primary",
                "summary": "Prev Study",
                "start": "2026-09-25T16:30:00+05:30",
                "end": "2026-09-25T17:30:00+05:30",
                "aura_managed": True,
                "aura_kind": "study_session",
            }
        ]
        ctx = _cale_phas_pref_opti__make_ctx(prefs=prefs, calendar_events=existing_events)

        req = SlotSearchRequest(
            range_start_iso="2026-09-24T09:00:00+05:30",
            range_end_iso="2026-09-25T23:59:00+05:30",
            duration_minutes=60,
            max_options=30,
        )
        disc = slot_engine.find_free_slots(ctx, req)
        assert disc.options
        for opt in disc.options:
            st = datetime.datetime.fromisoformat(opt.start_iso)
            en = datetime.datetime.fromisoformat(opt.end_iso)
            # Late-night cutoff (21:00) enforced
            assert en.time() <= datetime.time(21, 0)
            # Blocked windows enforced
            if opt.date == "2026-09-24":
                assert not (st.time() < datetime.time(19, 0) and en.time() > datetime.time(17, 0))
            if opt.date == "2026-09-25":
                assert not (st.time() < datetime.time(10, 0) and en.time() > datetime.time(9, 0))
                # Lecture buffer 30m around Fri 14:00-16:00 -> 13:30-16:30 blocked
                assert not (st.time() < datetime.time(16, 30) and en.time() > datetime.time(13, 30))
                # Min break 30m around existing study_session 16:30-17:30 -> 16:00-18:00 blocked
                assert not (st.time() < datetime.time(18, 0) and en.time() > datetime.time(16, 0))
            assert opt.explanation is not None
            assert opt.score_breakdown["base"] == 50.0

        # Top-ranked slot on Friday evening (18:00-19:00 / 19:00-20:00) matches preferred day & window.
        top = disc.options[0]
        assert top.date == "2026-09-25"
        assert "preferred_day" in top.matched_constraints
        assert "preferred_window" in top.matched_constraints
        assert "preferred_session_length" in top.matched_constraints

        # Daily study cap: Friday already has 60m -> only 1 more 60m session fits on Friday (max 120m).
        picked = slot_engine.pick_non_overlapping_slots(
            disc.options,
            count=3,
            tz_name="Asia/Kolkata",
            min_gap_minutes=30,
            max_daily_study_minutes=120,
            max_sessions_per_day=2,
            existing_study_load_by_date=slot_engine.compute_existing_study_load(
                ctx,
                datetime.datetime.fromisoformat("2026-09-24T09:00:00+05:30"),
                datetime.datetime.fromisoformat("2026-09-25T23:59:00+05:30"),
            ),
        )
        fri_picked = [p for p in picked if p.date == "2026-09-25"]
        assert len(fri_picked) <= 1

        # Override request: ignore_saved_preferences + late-night explicit window
        override_req = SlotSearchRequest(
            range_start_iso="2026-09-24T20:00:00+05:30",
            range_end_iso="2026-09-24T23:30:00+05:30",
            duration_minutes=60,
            preferred_window_start="21:00",
            preferred_window_end="23:00",
            ignore_saved_preferences=True,
        )
        disc_ov = slot_engine.find_free_slots(ctx, override_req)
        assert any(o.start_iso.endswith("21:00:00+05:30") or "T21:00" in o.start_iso for o in disc_ov.options)

    def test_slot_engine_time_of_day_biases(self):
        for bias, expected_tag in (
            ("morning", "morning_preference"),
            ("afternoon", "afternoon_preference"),
            ("evening", "evening_preference"),
        ):
            prefs = SchedulingPreferences(erp_id="STU2024", morning_evening_bias=bias, avoid_late_night=False)
            ctx = _cale_phas_pref_opti__make_ctx(prefs=prefs, slots=[])
            disc = slot_engine.find_free_slots(
                ctx,
                SlotSearchRequest(
                    range_start_iso="2026-09-24T07:00:00+05:30",
                    range_end_iso="2026-09-24T21:00:00+05:30",
                    duration_minutes=60,
                    max_options=20,
                ),
            )
            assert any(expected_tag in o.matched_constraints for o in disc.options)

    def test_goal_lifecycle_create_evaluate_and_complete(self, monkeypatch):
        ctx = _cale_phas_pref_opti__make_ctx()
        req = CreateGoalRequest(
            title="ML Revision",
            subject="Machine Learning",
            deadline_at="2026-09-28T23:59:00+05:30",
            target_minutes=120,
            priority=4,
            constraints={"session_minutes": 60},
        )
        goal, rev, plan = goal_engine.validate_and_create_goal(
            _student(), req, context=ctx, now_ist=_cale_phas_pref_opti_FIXED_NOW
        )
        assert goal.status == GoalStatus.ACTIVE
        assert goal.active_task_id is not None
        assert goal.scheduled_minutes == 120
        assert rev.approval_status == "PENDING"
        assert plan.status == PlanStatus.WAITING_FOR_CONFIRMATION
        assert plan.goal_id == goal.goal_id
        assert plan.explanation is not None

        # Role guard & past deadline & level 3 flag checks
        with pytest.raises(goal_engine.GoalValidationError):
            goal_engine.validate_and_create_goal(_faculty(), req, context=ctx, now_ist=_cale_phas_pref_opti_FIXED_NOW)
        with pytest.raises(goal_engine.GoalValidationError):
            goal_engine.validate_and_create_goal(
                _student(),
                CreateGoalRequest(
                    title="Past",
                    deadline_at="2026-09-20T10:00:00+05:30",
                    target_minutes=60,
                ),
                context=ctx,
                now_ist=_cale_phas_pref_opti_FIXED_NOW,
            )
        with pytest.raises(preference_service.AutomationPolicyError):
            goal_engine.validate_and_create_goal(
                _student(),
                CreateGoalRequest(
                    title="Auto3",
                    deadline_at="2026-09-28T23:59:00+05:30",
                    target_minutes=60,
                    automation_level=AutomationLevel.ADVANCED_AUTOMATION,
                ),
                context=ctx,
                now_ist=_cale_phas_pref_opti_FIXED_NOW,
            )

        # Simulate 1 session completed (in the past) + 1 upcoming valid session
        past_ref = {
            "action_id": "a1",
            "calendar_id": "primary",
            "google_event_id": "ev-done",
            "summary": "ML Revision (Session 1)",
            "start_iso": "2026-09-24T07:00:00+05:30",
            "end_iso": "2026-09-24T08:00:00+05:30",
        }
        future_ref = {
            "action_id": "a2",
            "calendar_id": "primary",
            "google_event_id": "ev-upcoming",
            "summary": "ML Revision (Session 2)",
            "start_iso": "2026-09-26T10:00:00+05:30",
            "end_iso": "2026-09-26T11:00:00+05:30",
        }
        goal_store.update_goal(goal.goal_id, "STU2024", {"event_refs": [past_ref, future_ref]})
        ctx_eval = _cale_phas_pref_opti__make_ctx(
            calendar_events=[
                {"id": "ev-done", "calendar_id": "primary", "status": "confirmed", "summary": "ML Revision (Session 1)", "start": past_ref["start_iso"], "end": past_ref["end_iso"], "aura_managed": True, "aura_kind": "goal_session"},
                {"id": "ev-upcoming", "calendar_id": "primary", "status": "confirmed", "summary": "ML Revision (Session 2)", "start": future_ref["start_iso"], "end": future_ref["end_iso"], "aura_managed": True, "aura_kind": "goal_session"},
            ]
        )
        updated_goal, summary, diag = goal_engine.evaluate_goal_progress(
            goal.goal_id, _student(), context=ctx_eval, now_ist=_cale_phas_pref_opti_FIXED_NOW
        )
        assert updated_goal.completed_minutes == 60
        assert updated_goal.scheduled_minutes == 60
        assert summary.remaining_minutes == 60
        assert diag["feasible"] is True
        assert diag["needs_replan"] is False

        # Advance clock past second session -> auto-completes goal
        after_all = datetime.datetime(2026, 9, 26, 12, 0, tzinfo=IST)
        done_goal, done_summary, done_diag = goal_engine.evaluate_goal_progress(
            goal.goal_id, _student(), context=ctx_eval, now_ist=after_all
        )
        assert done_goal.status == GoalStatus.COMPLETED
        assert done_summary.completion_percent == 100.0
        assert done_diag["feasible"] is True

    def test_goal_expiry_and_infeasible_blocked(self):
        ctx = _cale_phas_pref_opti__make_ctx()
        g_exp, _, _ = goal_engine.validate_and_create_goal(
            _student(),
            CreateGoalRequest(
                title="Short Window",
                deadline_at="2026-09-24T20:00:00+05:30",
                target_minutes=60,
            ),
            context=ctx,
            now_ist=_cale_phas_pref_opti_FIXED_NOW,
        )
        late_now = datetime.datetime(2026, 9, 25, 10, 0, tzinfo=IST)
        expired_g, _, exp_diag = goal_engine.evaluate_goal_progress(g_exp, _student(), context=ctx, now_ist=late_now)
        assert expired_g.status == GoalStatus.EXPIRED
        assert exp_diag["feasible"] is False

        # Huge target in tiny remaining window -> BLOCKED
        tiny_ctx = _cale_phas_pref_opti__make_ctx(
            range_start="2026-09-24T09:00:00+05:30",
            range_end="2026-09-24T13:00:00+05:30",
        )
        g_blk, _, blk_plan = goal_engine.validate_and_create_goal(
            _student(),
            CreateGoalRequest(
                title="Impossible Sprint",
                deadline_at="2026-09-24T13:00:00+05:30",
                target_minutes=300,
            ),
            context=tiny_ctx,
            now_ist=_cale_phas_pref_opti_FIXED_NOW,
        )
        assert blk_plan.status == PlanStatus.WAITING_FOR_CLARIFICATION
        blk_g, _, blk_diag = goal_engine.evaluate_goal_progress(g_blk, _student(), context=tiny_ctx, now_ist=_cale_phas_pref_opti_FIXED_NOW)
        assert blk_g.status == GoalStatus.BLOCKED
        assert blk_diag["feasible"] is False

    def test_schedule_optimizer_detects_overload_fatigue_mismatch_conflict_and_deadline_risk(self):
        prefs = SchedulingPreferences(
            erp_id="STU2024",
            preferred_windows=[TimeWindow(start="17:00", end="20:00")],
            min_break_minutes=30,
            max_daily_study_minutes=90,
            max_sessions_per_day=1,
            avoid_late_night=True,
            late_night_cutoff_hour=21,
            lecture_buffer_minutes=20,
        )
        events = [
            # Right next to Thu 10:00-12:00 lecture -> violates 20m lecture buffer AND overlaps nothing
            {
                "id": "s1",
                "calendar_id": "primary",
                "status": "confirmed",
                "summary": "Study 1",
                "start": "2026-09-24T12:05:00+05:30",
                "end": "2026-09-24T13:05:00+05:30",
                "aura_managed": True,
                "aura_kind": "study_session",
            },
            # Back-to-back within 10m of s1 + makes Thu 120m / 2 sessions (overload)
            {
                "id": "s2",
                "calendar_id": "primary",
                "status": "confirmed",
                "summary": "Study 2",
                "start": "2026-09-24T13:15:00+05:30",
                "end": "2026-09-24T14:15:00+05:30",
                "aura_managed": True,
                "aura_kind": "study_session",
            },
            # Overlaps Fri lecture 14:00-16:00 AND outside preferred window
            {
                "id": "s3",
                "calendar_id": "primary",
                "status": "confirmed",
                "summary": "Study 3",
                "start": "2026-09-25T15:00:00+05:30",
                "end": "2026-09-25T16:00:00+05:30",
                "aura_managed": True,
                "aura_kind": "goal_session",
            },
            # Late-night violation
            {
                "id": "s4",
                "calendar_id": "primary",
                "status": "confirmed",
                "summary": "Study 4",
                "start": "2026-09-26T21:00:00+05:30",
                "end": "2026-09-26T22:00:00+05:30",
                "aura_managed": True,
                "aura_kind": "study_session",
            },
        ]
        goal = goal_store.create_goal(
            "STU2024",
            CreateGoalRequest(
                title="DBMS Prep",
                deadline_at="2026-09-25T23:59:00+05:30",
                target_minutes=180,
            ),
        )
        ctx = _cale_phas_pref_opti__make_ctx(prefs=prefs, calendar_events=events)
        report = goal_engine.analyze_schedule_optimization(
            _student(), context=ctx, goals=[goal], range_days=5, now_ist=_cale_phas_pref_opti_FIXED_NOW
        )
        types = {f.finding_type for f in report.findings}
        assert {"overload", "back_to_back_fatigue", "conflict", "preference_mismatch", "deadline_risk"}.issubset(types)
        assert report.overall_health == "at_risk"

    def test_adaptive_replan_preserves_completed_enforces_cooldown_and_daily_cap(self):
        ctx = _cale_phas_pref_opti__make_ctx()
        goal, _, _ = goal_engine.validate_and_create_goal(
            _student(),
            CreateGoalRequest(
                title="DSA Prep",
                subject="DSA",
                deadline_at="2026-09-28T23:59:00+05:30",
                target_minutes=180,
                constraints={"session_minutes": 60},
            ),
            context=ctx,
            now_ist=_cale_phas_pref_opti_FIXED_NOW,
        )
        done_ref = {
            "action_id": "done1",
            "calendar_id": "primary",
            "google_event_id": "g-done-1",
            "summary": "DSA Prep (Session 1)",
            "start_iso": "2026-09-24T07:00:00+05:30",
            "end_iso": "2026-09-24T08:00:00+05:30",
        }
        valid_ref = {
            "action_id": "ok1",
            "calendar_id": "primary",
            "google_event_id": "g-valid-1",
            "summary": "DSA Prep (Session 2)",
            "start_iso": "2026-09-26T10:00:00+05:30",
            "end_iso": "2026-09-26T11:00:00+05:30",
        }
        conflict_ref = {
            "action_id": "bad1",
            "calendar_id": "primary",
            "google_event_id": "g-bad-1",
            "summary": "DSA Prep (Session 3)",
            "start_iso": "2026-09-27T10:00:00+05:30",
            "end_iso": "2026-09-27T11:00:00+05:30",
        }
        goal_store.update_goal(goal.goal_id, "STU2024", {"event_refs": [done_ref, valid_ref, conflict_ref]})

        # External event overlaps g-bad-1 on 2026-09-27 10:00-11:00
        events = [
            {"id": "g-done-1", "calendar_id": "primary", "status": "confirmed", "start": done_ref["start_iso"], "end": done_ref["end_iso"], "aura_managed": True, "aura_kind": "goal_session"},
            {"id": "g-valid-1", "calendar_id": "primary", "status": "confirmed", "start": valid_ref["start_iso"], "end": valid_ref["end_iso"], "aura_managed": True, "aura_kind": "goal_session"},
            {"id": "g-bad-1", "calendar_id": "primary", "status": "confirmed", "start": conflict_ref["start_iso"], "end": conflict_ref["end_iso"], "aura_managed": True, "aura_kind": "goal_session"},
            {"id": "ext-clash", "calendar_id": "primary", "status": "confirmed", "summary": "Club Event", "start": "2026-09-27T10:00:00+05:30", "end": "2026-09-27T11:30:00+05:30"},
        ]
        ctx_clash = _cale_phas_pref_opti__make_ctx(calendar_events=events)
        res1 = goal_engine.replan_goal(goal.goal_id, _student(), context=ctx_clash, now_ist=_cale_phas_pref_opti_FIXED_NOW)
        assert res1.replanned is True
        assert res1.status == "replanned"
        assert res1.plan is not None
        # Preserved done + valid (120 min), so only 1 delete (g-bad-1) + 1 create (60 min)
        mut_actions = [a for a in res1.plan.planned_actions if a.action_type in (ActionType.DELETE_CALENDAR_EVENT, ActionType.CREATE_CALENDAR_EVENT)]
        assert [a.action_type for a in mut_actions] == [ActionType.DELETE_CALENDAR_EVENT, ActionType.CREATE_CALENDAR_EVENT]
        assert mut_actions[0].input_params["event_id"] == "g-bad-1"
        assert len(res1.preserved_event_refs) == 2

        # Immediate second replan hits 15-min cooldown
        res_cd = goal_engine.replan_goal(goal.goal_id, _student(), context=ctx_clash, now_ist=_cale_phas_pref_opti_FIXED_NOW + datetime.timedelta(minutes=5))
        assert res_cd.replanned is False
        assert res_cd.status == "cooldown_blocked"

        # Bypass cooldown works up to daily cap, then normal call after cooldown hits MAX_REPLANS_PER_DAY
        for i in range(3):
            goal_engine.replan_goal(
                goal.goal_id,
                _student(),
                context=ctx_clash,
                now_ist=_cale_phas_pref_opti_FIXED_NOW + datetime.timedelta(minutes=20 * (i + 1)),
                bypass_cooldown=True,
            )
        res_cap = goal_engine.replan_goal(
            goal.goal_id,
            _student(),
            context=ctx_clash,
            now_ist=_cale_phas_pref_opti_FIXED_NOW + datetime.timedelta(minutes=120),
        )
        assert res_cap.replanned is False
        assert res_cap.status == "cooldown_blocked"

    def test_executor_automation_levels_and_scope_enforcement(self, monkeypatch):
        ctx = _cale_phas_pref_opti__make_ctx()
        # Set global policy to Level 2 (Limited Approved Automation)
        preference_service.set_automation_policy("STU2024", AutomationLevel.LIMITED_APPROVED_AUTOMATION)

        goal = goal_store.create_goal(
            "STU2024",
            CreateGoalRequest(
                title="OS Revision",
                subject="OS",
                deadline_at="2026-09-28T23:59:00+05:30",
                expires_at="2030-01-01T00:00:00+00:00",
                target_minutes=60,
                automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION,
            ),
        )
        plan = plan_builder.build_goal_action_plan(
            goal,
            _student(),
            ctx,
            remaining_minutes=60,
            revision=1,
            effective_automation_level=2,
            now_ist=_cale_phas_pref_opti_FIXED_NOW,
        )
        assert plan.confirmation_required is False
        task = task_store.create_task(plan)

        created_calls: list[dict] = []

        def _fake_mcp(tool_name, ident, args, *, confirmed=False):
            created_calls.append({"tool": tool_name, "args": args, "confirmed": confirmed})
            return {
                "status": "created",
                "event_id": "g-auto-1",
                "calendar_id": "primary",
                "etag": '"e1"',
            }

        monkeypatch.setattr(calendar_mcp_client, "execute_phase2_mcp_tool", _fake_mcp)
        monkeypatch.setattr(
            plan_verifier,
            "_verify_google_event",
            lambda _erp, _cal, eid: {
                "id": eid,
                "status": "confirmed",
                "summary": "OS",
                "start": {"dateTime": plan.planned_actions[-1].input_params["start_iso"]},
                "end": {"dateTime": plan.planned_actions[-1].input_params["end_iso"]},
            },
        )

        # Scoped staleness: unrelated Google Calendar event added far away from chosen slot still executes!
        unrelated_ctx = _cale_phas_pref_opti__make_ctx(
            calendar_events=[
                {
                    "id": "ext-far",
                    "calendar_id": "primary",
                    "status": "confirmed",
                    "summary": "Lunch",
                    "start": "2026-09-28T13:00:00+05:30",
                    "end": "2026-09-28T13:30:00+05:30",
                }
            ]
        )
        res = plan_executor.execute_plan(
            task,
            _student(),
            context_refresher=lambda _i, _s, _e: unrelated_ctx,
            scoped_staleness=True,
        )
        assert res.overall_status == PlanStatus.COMPLETED
        assert len(created_calls) == 1
        assert created_calls[0]["confirmed"] is True
        assert any(h["action"] == "phase3_goal_auto_execute" for h in audit_log.get_history("STU2024"))

        # Disabling automation blocks unconfirmed Level 2 execution on a fresh task!
        preference_service.disable_all_automation("STU2024")
        plan2 = plan_builder.build_goal_action_plan(
            goal,
            _student(),
            ctx,
            remaining_minutes=60,
            revision=2,
            effective_automation_level=2,
            now_ist=_cale_phas_pref_opti_FIXED_NOW,
        )
        task2 = task_store.create_task(plan2)
        with pytest.raises(TaskStateError, match="disabled"):
            plan_executor.execute_plan(task2, _student(), strict_staleness=False)

        # Re-enable Level 2, but attempt to delete an EXTERNAL (non-goal) event -> blocked!
        preference_service.set_automation_policy("STU2024", AutomationLevel.LIMITED_APPROVED_AUTOMATION)
        ext_del_act = PlannedAction(
            action_id="del_ext",
            action_type=ActionType.DELETE_CALENDAR_EVENT,
            tool_name="calendar_delete_event",
            description="Delete external event",
            input_params={"calendar_id": "primary", "event_id": "external-not-owned"},
            expected_result="deleted",
            changes_external_state=True,
            requires_confirmation=False,
            verification_method="google_event_absent",
            status=PlanStatus.READY,
        )
        bad_plan = plan_builder._finalize_plan(
            ActionPlan(
                task_id="bad-ext-task",
                erp_id="STU2024",
                user_role="student",
                intent=CalendarIntentType.CREATE_GOAL,
                objective="Bad delete",
                date_range_start=ctx.range_start_iso,
                date_range_end=ctx.range_end_iso,
                planned_actions=[ext_del_act],
                confirmation_required=False,
                status=PlanStatus.READY,
                goal_id=goal.goal_id,
                goal_revision=1,
                automation_level=2,
            )
        )
        bad_task = task_store.create_task(bad_plan)
        with pytest.raises(TaskStateError, match="outside the approved goal scope"):
            plan_executor.execute_plan(bad_task, _student(), strict_staleness=False)

    def test_executor_scoped_staleness_blocks_real_conflict_and_classifies_auth_failure(self, monkeypatch):
        ctx = _cale_phas_pref_opti__make_ctx()
        preference_service.set_automation_policy("STU2024", AutomationLevel.LIMITED_APPROVED_AUTOMATION)
        goal = goal_store.create_goal(
            "STU2024",
            CreateGoalRequest(
                title="CN Prep",
                subject="CN",
                deadline_at="2026-09-28T23:59:00+05:30",
                expires_at="2030-01-01T00:00:00+00:00",
                target_minutes=60,
                automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION,
            ),
        )
        plan = plan_builder.build_goal_action_plan(
            goal,
            _student(),
            ctx,
            remaining_minutes=60,
            revision=1,
            effective_automation_level=2,
            now_ist=_cale_phas_pref_opti_FIXED_NOW,
        )
        create_act = next(a for a in plan.planned_actions if a.action_type == ActionType.CREATE_CALENDAR_EVENT)
        task = task_store.create_task(plan)

        # Fresh context has a conflicting event right inside the planned slot -> scoped staleness aborts!
        clash_ctx = _cale_phas_pref_opti__make_ctx(
            calendar_events=[
                {
                    "id": "clash-1",
                    "calendar_id": "primary",
                    "status": "confirmed",
                    "summary": "Sudden Quiz",
                    "start": create_act.input_params["start_iso"],
                    "end": create_act.input_params["end_iso"],
                }
            ]
        )
        stale_res = plan_executor.execute_plan(
            task,
            _student(),
            context_refresher=lambda _i, _s, _e: clash_ctx,
            scoped_staleness=True,
        )
        assert stale_res.overall_status == PlanStatus.FAILED
        assert "conflicts with Sudden Quiz" in stale_res.summary

        # Failure classification & OAuth expiry surfacing
        assert plan_executor.classify_execution_failure("token_expired", {"status_code": 401}) == "auth_expired"
        assert plan_executor.classify_execution_failure("rate limit 429") == "rate_limited"
        assert plan_executor.classify_execution_failure("etag_conflict 412") == "conflict_or_etag"
        assert plan_executor.classify_execution_failure("503 timeout") == "transient"
        assert plan_executor.classify_execution_failure("weird error") == "permanent"

        monkeypatch.setattr(
            calendar_mcp_client,
            "execute_phase2_mcp_tool",
            lambda *_a, **_kw: {"status": "error", "error": "token_expired", "status_code": 401, "message": "Token expired"},
        )
        auth_res = plan_executor.execute_plan(
            task, _student(), context_refresher=lambda _i, _s, _e: ctx, strict_staleness=False
        )
        assert auth_res.overall_status == PlanStatus.FAILED
        assert any("oauth_reauth_required" in w for w in auth_res.warnings)

    def test_plan_verifier_verify_goal_events_state(self, monkeypatch):
        refs = [
            {"google_event_id": "e-ok", "calendar_id": "primary", "summary": "S1", "start_iso": "2026-09-25T10:00:00+05:30", "end_iso": "2026-09-25T11:00:00+05:30"},
            {"google_event_id": "e-del", "calendar_id": "primary", "summary": "S2", "start_iso": "2026-09-25T12:00:00+05:30", "end_iso": "2026-09-25T13:00:00+05:30"},
            {"google_event_id": "e-mod", "calendar_id": "primary", "summary": "S3", "start_iso": "2026-09-26T10:00:00+05:30", "end_iso": "2026-09-26T11:00:00+05:30"},
            {"summary": "Missing ID"},
        ]
        observed = [
            {"id": "e-ok", "status": "confirmed", "summary": "S1", "start": "2026-09-25T10:00:00+05:30", "end": "2026-09-25T11:00:00+05:30"},
            {"id": "e-del", "status": "cancelled", "summary": "S2"},
            {"id": "e-mod", "status": "confirmed", "summary": "S3 Renamed", "start": "2026-09-26T10:00:00+05:30", "end": "2026-09-26T11:00:00+05:30"},
        ]
        res = plan_verifier.verify_goal_events_state("STU2024", refs, observed_events=observed)
        assert len(res["present"]) == 1
        assert len(res["missing"]) == 1
        assert len(res["modified"]) == 1
        assert len(res["unverified"]) == 1

        # Also test live fallback branch
        def _fake_verify(_erp, _cal, eid):
            if eid == "e-ok":
                return observed[0]
            raise RuntimeError("network")

        monkeypatch.setattr(plan_verifier, "_verify_google_event", _fake_verify)
        res_live = plan_verifier.verify_goal_events_state("STU2024", refs[:2])
        assert len(res_live["present"]) == 1
        assert len(res_live["unverified"]) == 1

    def test_goal_engine_edge_branches_and_recovery(self, monkeypatch):
        ctx = _cale_phas_pref_opti__make_ctx()
        # Non-existent & validation guards
        with pytest.raises(goal_engine.GoalValidationError):
            goal_engine.evaluate_goal_progress("g1", {"erp_id": "", "role": "student"}, context=ctx)
        with pytest.raises(goal_engine.GoalNotFoundError):
            goal_engine.evaluate_goal_progress("missing", _student(), context=ctx)
        with pytest.raises(goal_engine.GoalValidationError):
            goal_engine.analyze_schedule_optimization({"erp_id": "", "role": "student"}, context=ctx)
        with pytest.raises(goal_engine.GoalNotFoundError):
            goal_engine.replan_goal("missing", _student(), context=ctx)

        # Healthy optimization report (zero findings)
        healthy = goal_engine.analyze_schedule_optimization(_student(), context=ctx, goals=[], range_days=3, now_ist=_cale_phas_pref_opti_FIXED_NOW)
        assert healthy.overall_health == "healthy"
        assert healthy.findings == []

        # Paused goal short-circuits evaluation
        g = goal_store.create_goal(
            "STU2024",
            CreateGoalRequest(
                title="Paused Goal",
                deadline_at="2026-09-28T23:59:00+05:30",
                expires_at="2030-01-01T00:00:00+00:00",
                target_minutes=60,
            ),
        )
        goal_store.transition_goal_status(g.goal_id, "STU2024", GoalStatus.PAUSED)
        paused_g, _, paused_diag = goal_engine.evaluate_goal_progress(g, _student(), context=ctx, now_ist=_cale_phas_pref_opti_FIXED_NOW)
        assert paused_g.status == GoalStatus.PAUSED
        assert paused_diag["needs_replan"] is False

        # Resume -> missing event triggers replan -> no_change when fully covered -> infeasible replan -> BLOCKED -> recovery
        goal_store.transition_goal_status(g.goal_id, "STU2024", GoalStatus.ACTIVE)
        missing_ref = {
            "action_id": "m1",
            "calendar_id": "primary",
            "google_event_id": "gone-1",
            "summary": "Paused Goal",
            "start_iso": "2026-09-26T10:00:00+05:30",
            "end_iso": "2026-09-26T11:00:00+05:30",
        }
        goal_store.update_goal(g.goal_id, "STU2024", {"event_refs": [missing_ref]})
        _, _, miss_diag = goal_engine.evaluate_goal_progress(g.goal_id, _student(), context=ctx, now_ist=_cale_phas_pref_opti_FIXED_NOW)
        assert miss_diag["needs_replan"] is True
        assert len(miss_diag["missing_events"]) == 1

        rep_miss = goal_engine.replan_goal(g.goal_id, _student(), context=ctx, now_ist=_cale_phas_pref_opti_FIXED_NOW)
        assert rep_miss.replanned is True
        assert "missing on Google Calendar" in rep_miss.explanation.summary

        # When event_refs cover full target without conflict -> no_change
        valid_ctx = _cale_phas_pref_opti__make_ctx(
            calendar_events=[
                {
                    "id": "ok-full",
                    "calendar_id": "primary",
                    "status": "confirmed",
                    "summary": "Paused Goal",
                    "start": "2026-09-26T10:00:00+05:30",
                    "end": "2026-09-26T11:00:00+05:30",
                    "aura_managed": True,
                    "aura_kind": "goal_session",
                }
            ]
        )
        goal_store.update_goal(
            g.goal_id,
            "STU2024",
            {
                "event_refs": [
                    {
                        "action_id": "okf",
                        "calendar_id": "primary",
                        "google_event_id": "ok-full",
                        "summary": "Paused Goal",
                        "start_iso": "2026-09-26T10:00:00+05:30",
                        "end_iso": "2026-09-26T11:00:00+05:30",
                    }
                ]
            },
        )
        rep_ok = goal_engine.replan_goal(g.goal_id, _student(), context=valid_ctx, now_ist=_cale_phas_pref_opti_FIXED_NOW, bypass_cooldown=True)
        assert rep_ok.replanned is False
        assert rep_ok.status == "no_change"

        # Infeasible replan transitions ACTIVE -> BLOCKED; later extended deadline/context restores BLOCKED -> ACTIVE
        goal_store.update_goal(
            g.goal_id,
            "STU2024",
            {"target_minutes": 600, "deadline_at": "2026-09-24T13:00:00+05:30", "event_refs": []},
        )
        tiny_ctx = _cale_phas_pref_opti__make_ctx(range_start="2026-09-24T09:00:00+05:30", range_end="2026-09-24T13:00:00+05:30")
        rep_inf = goal_engine.replan_goal(g.goal_id, _student(), context=tiny_ctx, now_ist=_cale_phas_pref_opti_FIXED_NOW, bypass_cooldown=True)
        assert rep_inf.status == "infeasible"
        assert rep_inf.goal.status == GoalStatus.BLOCKED

        goal_store.update_goal(
            g.goal_id,
            "STU2024",
            # The dates are fixed, so only an expiry of its own keeps the goal alive today.
            {"target_minutes": 60, "deadline_at": "2026-09-28T23:59:00+05:30", "expires_at": _future_iso()},
        )
        rep_rec = goal_engine.replan_goal(g.goal_id, _student(), context=ctx, now_ist=_cale_phas_pref_opti_FIXED_NOW, bypass_cooldown=True)
        assert rep_rec.replanned is True
        assert rep_rec.goal.status == GoalStatus.ACTIVE

        # Cancelled goal cannot be replanned
        goal_store.transition_goal_status(g.goal_id, "STU2024", GoalStatus.CANCELLED)
        with pytest.raises(goal_store.GoalStateError):
            goal_engine.replan_goal(g.goal_id, _student(), context=ctx, now_ist=_cale_phas_pref_opti_FIXED_NOW, bypass_cooldown=True)

    def test_executor_policy_edge_cases_and_partial_recovery(self, monkeypatch):
        ctx = _cale_phas_pref_opti__make_ctx()
        preference_service.set_automation_policy("STU2024", AutomationLevel.LIMITED_APPROVED_AUTOMATION)

        goal = goal_store.create_goal(
            "STU2024",
            CreateGoalRequest(
                title="Multi Recovery",
                subject="DBMS",
                deadline_at="2026-09-28T23:59:00+05:30",
                expires_at="2030-01-01T00:00:00+00:00",
                target_minutes=120,
                automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION,
            ),
        )
        plan = plan_builder.build_goal_action_plan(
            goal,
            _student(),
            ctx,
            remaining_minutes=120,
            revision=1,
            effective_automation_level=2,
            now_ist=_cale_phas_pref_opti_FIXED_NOW,
        )
        task = task_store.create_task(plan)
        muts = [a for a in plan.planned_actions if a.action_type == ActionType.CREATE_CALENDAR_EVENT]
        assert len(muts) == 2

        # First execution: action 1 succeeds, action 2 fails with 500 -> PARTIAL
        call_counter = {"n": 0}

        def _partial_mcp(tool_name, ident, args, *, confirmed=False):
            call_counter["n"] += 1
            if args["aura_action_id"].endswith(muts[0].action_id):
                return {"status": "created", "event_id": "g-part-1", "calendar_id": "primary", "etag": '"p1"'}
            return {"status": "error", "error": "503 temporary", "status_code": 503}

        monkeypatch.setattr(calendar_mcp_client, "execute_phase2_mcp_tool", _partial_mcp)
        monkeypatch.setattr(
            plan_verifier,
            "_verify_google_event",
            lambda _erp, _cal, eid: {
                "id": eid,
                "status": "confirmed",
                "summary": muts[0].input_params["summary"] if eid == "g-part-1" else muts[1].input_params["summary"],
                "start": {"dateTime": muts[0].input_params["start_iso"] if eid == "g-part-1" else muts[1].input_params["start_iso"]},
                "end": {"dateTime": muts[0].input_params["end_iso"] if eid == "g-part-1" else muts[1].input_params["end_iso"]},
            },
        )
        res_part = plan_executor.execute_plan(
            task, _student(), context_refresher=lambda _i, _s, _e: ctx, strict_staleness=False
        )
        assert res_part.overall_status == PlanStatus.PARTIAL
        assert len(res_part.event_refs) == 1

        # Retry execution on PARTIAL task: action 1 replays from idempotency receipt (NOT re-called!), action 2 now succeeds!
        replayed_calls: list[str] = []

        def _recover_mcp(tool_name, ident, args, *, confirmed=False):
            replayed_calls.append(args["aura_action_id"])
            return {"status": "created", "event_id": "g-part-2", "calendar_id": "primary", "etag": '"p2"'}

        monkeypatch.setattr(calendar_mcp_client, "execute_phase2_mcp_tool", _recover_mcp)
        res_rec = plan_executor.execute_plan(
            task.task_id, _student(), context_refresher=lambda _i, _s, _e: ctx, strict_staleness=False
        )
        assert res_rec.overall_status == PlanStatus.COMPLETED
        assert len(replayed_calls) == 1
        assert replayed_calls[0].endswith(muts[1].action_id)
        assert len(res_rec.event_refs) == 2

        # Test daily auto-exec cap & Level < 2 rejection & PAUSED goal rejection & UPDATE scoped staleness
        preference_service.set_automation_policy("STU2024", AutomationLevel.CONFIRM_EVERY_CHANGE)
        plan_l1 = plan_builder.build_goal_action_plan(
            goal, _student(), ctx, remaining_minutes=60, revision=2, effective_automation_level=2, now_ist=_cale_phas_pref_opti_FIXED_NOW
        )
        t_l1 = task_store.create_task(plan_l1)
        with pytest.raises(TaskStateError, match="Level < 2"):
            plan_executor.execute_plan(t_l1, _student(), strict_staleness=False)

        preference_service.set_automation_policy("STU2024", AutomationLevel.LIMITED_APPROVED_AUTOMATION)
        with monkeypatch.context() as m:
            m.setattr(plan_executor, "_count_today_auto_executions", lambda _erp: plan_executor.MAX_AUTO_EXECUTIONS_PER_DAY)
            with pytest.raises(TaskStateError, match="Daily automated"):
                plan_executor.execute_plan(t_l1, _student(), strict_staleness=False)

        # Scoped staleness checks for UPDATE_CALENDAR_EVENT (etag mismatch + deleted)
        upd_act = PlannedAction(
            action_id="upd_g",
            action_type=ActionType.UPDATE_CALENDAR_EVENT,
            tool_name="calendar_update_event",
            description="Move goal event",
            input_params={
                "calendar_id": "primary",
                "event_id": "g-part-1",
                "summary": "DBMS",
                "start_iso": "2026-09-26T10:00:00+05:30",
                "end_iso": "2026-09-26T11:00:00+05:30",
                "expected_etag": '"p1"',
            },
            expected_result="updated",
            changes_external_state=True,
            requires_confirmation=False,
            verification_method="google_event_get",
            status=PlanStatus.READY,
        )
        upd_plan = plan_builder._finalize_plan(
            ActionPlan(
                task_id="upd-goal-task",
                erp_id="STU2024",
                user_role="student",
                intent=CalendarIntentType.CREATE_GOAL,
                objective="Move goal",
                date_range_start=ctx.range_start_iso,
                date_range_end=ctx.range_end_iso,
                planned_actions=[upd_act],
                confirmation_required=False,
                status=PlanStatus.READY,
                goal_id=goal.goal_id,
                goal_revision=1,
                automation_level=2,
                context_fingerprint="old-fp",
            )
        )
        upd_task = task_store.create_task(upd_plan)
        goal_store.update_goal(goal.goal_id, "STU2024", {"event_refs": [{"google_event_id": "g-part-1", "calendar_id": "primary"}]})
        etag_ctx = _cale_phas_pref_opti__make_ctx(calendar_events=[{"id": "g-part-1", "calendar_id": "primary", "status": "confirmed", "etag": '"changed"'}])
        etag_res = plan_executor.execute_plan(upd_task, _student(), context_refresher=lambda _i, _s, _e: etag_ctx, scoped_staleness=True)
        assert etag_res.overall_status == PlanStatus.FAILED
        assert "modified externally" in etag_res.summary

        # Paused goal rejects automated execution
        goal_store.transition_goal_status(goal.goal_id, "STU2024", GoalStatus.PAUSED)
        with pytest.raises(TaskStateError, match="PAUSED"):
            plan_executor.execute_plan(t_l1, _student(), strict_staleness=False)

        # _count_today_auto_executions parses today's audit records
        assert plan_executor._count_today_auto_executions("STU2024") >= 1

        # Additional _authorize_goal_automation & _scoped_staleness_conflicts branches
        goal_store.transition_goal_status(goal.goal_id, "STU2024", GoalStatus.ACTIVE)

        non_goal_create = PlannedAction(
            action_id="c_nong",
            action_type=ActionType.CREATE_CALENDAR_EVENT,
            tool_name="calendar_create_event",
            description="Non-goal create",
            input_params={
                "calendar_id": "primary",
                "summary": "Adhoc",
                "start_iso": "2026-09-26T10:00:00+05:30",
                "end_iso": "2026-09-26T11:00:00+05:30",
                "aura_kind": "study_session",
            },
            expected_result="created",
            changes_external_state=True,
            requires_confirmation=False,
            verification_method="google_event_get",
            status=PlanStatus.READY,
        )
        bad_ng_plan = plan_builder._finalize_plan(
            ActionPlan(
                task_id="bad-ng-task",
                erp_id="STU2024",
                user_role="student",
                intent=CalendarIntentType.CREATE_GOAL,
                objective="Bad kind",
                date_range_start=ctx.range_start_iso,
                date_range_end=ctx.range_end_iso,
                planned_actions=[non_goal_create],
                confirmation_required=False,
                status=PlanStatus.READY,
                goal_id=goal.goal_id,
                goal_revision=1,
                automation_level=2,
            )
        )
        with pytest.raises(TaskStateError, match="restricted to goal_session"):
            plan_executor._authorize_goal_automation(bad_ng_plan, "STU2024")

        sync_act = PlannedAction(
            action_id="s_auto",
            action_type=ActionType.SYNC_TIMETABLE,
            tool_name="sync_timetable_to_calendar",
            description="Sync",
            input_params={},
            expected_result="synced",
            changes_external_state=True,
            requires_confirmation=False,
            verification_method="sync_map_check",
            status=PlanStatus.READY,
        )
        bad_sync_plan = plan_builder._finalize_plan(
            ActionPlan(
                task_id="bad-sync-task",
                erp_id="STU2024",
                user_role="student",
                intent=CalendarIntentType.CREATE_GOAL,
                objective="Bad sync",
                date_range_start=ctx.range_start_iso,
                date_range_end=ctx.range_end_iso,
                planned_actions=[sync_act],
                confirmation_required=False,
                status=PlanStatus.READY,
                goal_id=goal.goal_id,
                goal_revision=1,
                automation_level=2,
            )
        )
        with pytest.raises(TaskStateError, match="cannot run automatically"):
            plan_executor._authorize_goal_automation(bad_sync_plan, "STU2024")

        missing_goal_plan = bad_sync_plan.model_copy(update={"goal_id": "missing-gid", "planned_actions": []})
        with pytest.raises(TaskStateError, match="not found"):
            plan_executor._authorize_goal_automation(missing_goal_plan, "STU2024")

        exp_goal = goal_store.create_goal(
            "STU2024",
            CreateGoalRequest(
                title="Expired Auto",
                deadline_at="2026-09-25T23:59:00+05:30",
                expires_at="2026-09-25T23:59:00+05:30",
                target_minutes=60,
                automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION,
            ),
        )
        exp_plan = bad_sync_plan.model_copy(update={"goal_id": exp_goal.goal_id, "planned_actions": []})
        with pytest.raises(TaskStateError, match="expired"):
            plan_executor._authorize_goal_automation(exp_plan, "STU2024")

        del_ctx = _cale_phas_pref_opti__make_ctx(calendar_events=[])
        issues_del = plan_executor._scoped_staleness_conflicts(upd_plan, del_ctx)
        assert any("no longer exists" in i for i in issues_del)

        clash_upd_ctx = _cale_phas_pref_opti__make_ctx(
            calendar_events=[
                {"id": "g-part-1", "calendar_id": "primary", "status": "confirmed", "etag": '"p1"'},
                {"id": "other", "calendar_id": "primary", "status": "confirmed", "summary": "Meeting", "start": "2026-09-26T10:00:00+05:30", "end": "2026-09-26T11:00:00+05:30"},
            ]
        )
        issues_clash = plan_executor._scoped_staleness_conflicts(upd_plan, clash_upd_ctx)
        assert any("Rescheduled slot now conflicts" in i for i in issues_clash)

    def test_goal_engine_context_retrieval_and_blocked_recovery(self, monkeypatch):
        ctx = _cale_phas_pref_opti__make_ctx()
        monkeypatch.setattr(
            context_retriever,
            "retrieve_planning_context",
            lambda *_a, **_kw: ctx,
        )
        preference_service.disable_all_automation("STU2024")
        g, rev, plan = goal_engine.validate_and_create_goal(
            _student(),
            CreateGoalRequest(
                title="Auto Capped",
                start_date="2026-09-24",
                deadline_at="2026-09-28T23:59:00+05:30",
                expires_at="2030-01-01T00:00:00+00:00",
                target_minutes=60,
                automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION,
            ),
            now_ist=_cale_phas_pref_opti_FIXED_NOW,
        )
        assert g.automation_level == AutomationLevel.SUGGEST_ONLY
        assert rev.approval_status == "PENDING"
        assert plan.status == PlanStatus.WAITING_FOR_CONFIRMATION

        goal_store.transition_goal_status(g.goal_id, "STU2024", GoalStatus.BLOCKED)
        goal_store.update_goal(
            g.goal_id,
            "STU2024",
            {
                "event_refs": [
                    {
                        "action_id": "c1",
                        "calendar_id": "primary",
                        "google_event_id": "g-conf-1",
                        "summary": "Auto Capped",
                        "start_iso": "2026-09-25T14:30:00+05:30",
                        "end_iso": "2026-09-25T15:30:00+05:30",
                    }
                ]
            },
        )
        monkeypatch.setattr(
            context_retriever,
            "retrieve_planning_context",
            lambda *_a, **_kw: _cale_phas_pref_opti__make_ctx(
                calendar_events=[
                    {
                        "id": "g-conf-1",
                        "calendar_id": "primary",
                        "status": "confirmed",
                        "summary": "Auto Capped",
                        "start": "2026-09-25T14:30:00+05:30",
                        "end": "2026-09-25T15:30:00+05:30",
                        "aura_managed": True,
                        "aura_kind": "goal_session",
                    }
                ]
            ),
        )
        rec_g, _, diag = goal_engine.evaluate_goal_progress(g.goal_id, _student(), now_ist=_cale_phas_pref_opti_FIXED_NOW)
        assert rec_g.status == GoalStatus.ACTIVE
        assert len(diag["conflicted_events"]) == 1
        assert diag["needs_replan"] is True

        opt_rep = goal_engine.analyze_schedule_optimization(_student(), now_ist=_cale_phas_pref_opti_FIXED_NOW)
        assert opt_rep.erp_id == "STU2024"

    def test_context_retriever_and_goal_engine_branch_coverage(self, monkeypatch):
        # context_retriever: GoalDeadlineProvider skips missing/invalid/out-of-range deadlines & parses naive iso
        g_none = goal_store.create_goal("STU2024", CreateGoalRequest(title="No dl", target_minutes=60))
        g_bad = g_none.model_copy(update={"deadline_at": "not-an-iso"})
        g_old = g_none.model_copy(update={"deadline_at": "2020-01-01T10:00:00+05:30"})
        g_naive = g_none.model_copy(update={"deadline_at": "2026-09-25T18:00:00"})
        items = context_retriever.GoalDeadlineProvider().get_deadlines(
            _student(),
            _cale_phas_pref_opti_FIXED_NOW,
            _cale_phas_pref_opti_FIXED_NOW + datetime.timedelta(days=5),
            active_goals=[g_none, g_bad, g_old, g_naive],
        )
        assert len(items) == 1 and items[0].title == "No dl"

        # context_retriever: faculty timetable, unknown calendar status, allow_db_errors=False re-raise
        monkeypatch.setattr(
            service,
            "get_faculty_timetable",
            lambda _i: {"faculty": "FAC1", "timetable": [{"day_of_week": 0, "start_time": "10:00", "end_time": "11:00", "course_code": "CS1", "course_name": "X"}]},
        )
        monkeypatch.setattr(
            context_retriever,
            "_call_reader_list_events",
            lambda *_a, **_kw: {"status": "weird_unknown", "events": [], "calendars_checked": [], "warnings": ["w"], "error": "err"},
        )
        f_ctx = context_retriever.retrieve_planning_context(
            {"erp_id": "FAC1", "role": "faculty"}, _cale_phas_pref_opti_FIXED_NOW, _cale_phas_pref_opti_FIXED_NOW + datetime.timedelta(days=2), include_calendar=True
        )
        assert f_ctx.calendar_status == "fetch_failed"
        assert len(f_ctx.timetable_slots) == 1

        monkeypatch.setattr(service, "get_effective_timetable", lambda _i: (_ for _ in ()).throw(service.TimetableError("no cohort")))
        with pytest.raises(service.TimetableError):
            context_retriever.retrieve_planning_context(_student(), _cale_phas_pref_opti_FIXED_NOW, _cale_phas_pref_opti_FIXED_NOW + datetime.timedelta(days=2), allow_db_errors=False)

        monkeypatch.setattr(service, "get_effective_timetable", lambda _i: (_ for _ in ()).throw(RuntimeError("db down")))
        with pytest.raises(RuntimeError):
            context_retriever.retrieve_planning_context(_student(), _cale_phas_pref_opti_FIXED_NOW, _cale_phas_pref_opti_FIXED_NOW + datetime.timedelta(days=2), allow_db_errors=False)

        err_ctx = context_retriever.retrieve_planning_context(_student(), _cale_phas_pref_opti_FIXED_NOW, _cale_phas_pref_opti_FIXED_NOW + datetime.timedelta(days=2), include_calendar=False, allow_db_errors=True)
        assert err_ctx.timetable_available is False

        # goal_engine: _now_utc(naive), _parse_iso invalid, _require_student_identity non-student, _goal_window_bounds bad date, invalid deadline
        assert goal_engine._now_utc(datetime.datetime(2026, 9, 24, 10, 0)).tzinfo is datetime.timezone.utc
        assert goal_engine._parse_iso("bad", IST) is None
        assert goal_engine._parse_iso(None, IST) is None
        with pytest.raises(goal_engine.GoalValidationError):
            goal_engine.validate_and_create_goal({"erp_id": "FAC1", "role": "faculty"}, {"title": "Fac", "target_minutes": 60})
        with pytest.raises((goal_engine.GoalValidationError, ValueError)):
            goal_engine.validate_and_create_goal(_student(), {"title": "Bad DL", "target_minutes": 60, "deadline_at": "invalid-dl"})
        with pytest.raises(goal_engine.GoalValidationError):
            goal_engine._parse_iso("bad-dl", IST) or (_ for _ in ()).throw(goal_engine.GoalValidationError("bad"))
        s_b, e_b = goal_engine._goal_window_bounds(start_date="bad-date", deadline_at=None, now_local=_cale_phas_pref_opti_FIXED_NOW, tz=IST)
        assert e_b > s_b
        assert goal_engine._duration_minutes_from_span("bad", "bad", IST) == 0

        # analyze_schedule_optimization skips cancelled, non-managed, non-study, invalid timestamps, and out-of-range events
        # plus checks disabled lecture_buffer_minutes & empty preferred_windows branches
        preference_service.upsert_preferences(
            "STU2024",
            {"lecture_buffer_minutes": 0, "avoid_late_night": False, "preferred_windows": []},
        )
        opt_ctx = _cale_phas_pref_opti__make_ctx(
            calendar_events=[
                {"id": "c1", "status": "cancelled", "aura_managed": True, "aura_kind": "study_session", "start": "2026-09-25T10:00:00+05:30", "end": "2026-09-25T11:00:00+05:30"},
                {"id": "c2", "status": "confirmed", "aura_managed": False, "start": "2026-09-25T10:00:00+05:30", "end": "2026-09-25T11:00:00+05:30"},
                {"id": "c3", "status": "confirmed", "aura_managed": True, "aura_kind": "other_kind", "start": "2026-09-25T10:00:00+05:30", "end": "2026-09-25T11:00:00+05:30"},
                {"id": "c4", "status": "confirmed", "aura_managed": True, "aura_kind": "study_session", "start": "bad", "end": "bad"},
                {"id": "c5", "status": "confirmed", "aura_managed": True, "aura_kind": "study_session", "start": "2026-09-01T10:00:00+05:30", "end": "2026-09-01T11:00:00+05:30"},
                {"id": "c6", "status": "confirmed", "aura_managed": True, "aura_kind": "study_session", "start": "2026-09-26T14:00:00+05:30", "end": "2026-09-26T15:00:00+05:30"},
            ]
        )
        rep = goal_engine.analyze_schedule_optimization(_student(), context=opt_ctx, goals=[], now_ist=_cale_phas_pref_opti_FIXED_NOW)
        assert rep.overall_health == "healthy"


# ── test_calendar_phase3_monitor_recovery ──

_IST = ZoneInfo("Asia/Kolkata")

_cale_phas_moni_reco_FIXED_NOW = datetime.datetime(2026, 9, 24, 9, 0, tzinfo=_IST)

def _cale_phas_moni_reco__make_ctx(
    *,
    erp_id: str = "STU_MON",
    calendar_status: str = "ok",
    calendar_complete: bool = True,
    calendar_linked: bool = True,
    has_write_scope: bool = True,
    calendar_events: list[dict[str, Any]] | None = None,
    timetable_slots: list[dict[str, Any]] | None = None,
    now_dt: datetime.datetime = _cale_phas_moni_reco_FIXED_NOW,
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
    start_d = (_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(days=start_days)).date().isoformat()
    g = goal_store.create_goal(
        erp_id,
        CreateGoalRequest(
            title=title,
            subject="ML",
            start_date=start_d,
            deadline_at=_utc_iso(_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(days=deadline_days)),
            expires_at=expires_at_iso,
            target_minutes=target_minutes,
            automation_level=automation_level,
        ),
    )
    if next_eval_iso is not None:
        g = goal_store.update_goal(g.goal_id, erp_id, {"next_evaluation_at": next_eval_iso})
    return g

class TestCalendarPhase3MonitorRecovery:
    @pytest.fixture(autouse=True)
    def _isolated_env(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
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

    def test_monitor_config_and_deps_lifecycle(self, monkeypatch: pytest.MonkeyPatch) -> None:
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

    def test_monitor_evaluates_active_and_skips_inactive_goals(self, monkeypatch: pytest.MonkeyPatch) -> None:
        erp_id = "STU_STATUS"
        past_iso = _utc_iso(_cale_phas_moni_reco_FIXED_NOW - datetime.timedelta(minutes=5))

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
            expires_at_iso=_utc_iso(_cale_phas_moni_reco_FIXED_NOW - datetime.timedelta(days=1)),
            next_eval_iso=past_iso,
        )

        # Enqueue explicit jobs for all inactive goals to ensure claimed inactive jobs are cleanly skipped
        for idx, g in enumerate([g_paused, g_cancelled, g_completed, g_oauth_blocked]):
            goal_store.enqueue_monitoring_job(
                g.goal_id, erp_id, trigger_type="manual", idempotency_key=f"inactive:{idx}", next_run_at=past_iso
            )

        evaluated_ids: list[str] = []

        def _fake_ctx(ident, s_dt, e_dt, **kwargs):
            return _cale_phas_moni_reco__make_ctx(erp_id=erp_id)

        orig_eval = goal_engine.evaluate_goal_progress

        def _spy_eval(goal_or_id, ident, **kwargs):
            gid = goal_or_id if isinstance(goal_or_id, str) else goal_or_id.goal_id
            evaluated_ids.append(gid)
            return orig_eval(goal_or_id, ident, **kwargs)

        monkeypatch.setattr(context_retriever, "retrieve_planning_context", _fake_ctx)
        monkeypatch.setattr(goal_engine, "evaluate_goal_progress", _spy_eval)

        res = goal_monitor.run_monitoring_tick(batch_limit=20, now=_cale_phas_moni_reco_FIXED_NOW)
        assert res["status"] == "ok"
        assert res["expired"] >= 1
        assert res["enqueued"] == 1  # only g_active was ACTIVE & due
        assert res["skipped"] == 4
        assert evaluated_ids == [g_active.goal_id]
        assert goal_store.get_goal(g_overdue.goal_id, erp_id).status == GoalStatus.EXPIRED  # type: ignore[union-attr]

    def test_redis_tick_dedup_and_offline_fallback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        erp_id = "STU_REDIS"
        _create_goal(erp_id, title="Redis Goal", next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat())
        monkeypatch.setattr(
            context_retriever,
            "retrieve_planning_context",
            lambda *_a, **_kw: _cale_phas_moni_reco__make_ctx(erp_id=erp_id),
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

        r1 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW)
        r2 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW)
        assert r1["status"] == "ok" and r1["enqueued"] == 1
        assert r2["status"] == "skipped" and r2["reason"] == "tick_already_claimed"

        # 2. When Redis raises or is unavailable, gracefully falls back to DB idempotency keys
        monkeypatch.setattr(redis_client, "available", lambda: (_ for _ in ()).throw(RuntimeError("redis down")))
        r3 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW)
        assert r3["status"] == "ok"
        # Same bucket already enqueued in r1 -> duplicate job is NOT created
        assert r3["enqueued"] == 0

    def test_multi_worker_contention_and_stale_lease_recovery(self, monkeypatch: pytest.MonkeyPatch) -> None:
        erp_id = "STU_MULTI"
        goals = [
            _create_goal(erp_id, title=f"Goal {i}", target_minutes=60, next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat())
            for i in range(4)
        ]
        monkeypatch.setattr(
            context_retriever,
            "retrieve_planning_context",
            lambda *_a, **_kw: _cale_phas_moni_reco__make_ctx(erp_id=erp_id),
        )

        # Simulate an already-crashed RUNNING job whose lease expired
        stale_started = _cale_phas_moni_reco_FIXED_NOW - datetime.timedelta(minutes=20)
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
            results = list(pool.map(lambda _: goal_monitor.run_monitoring_tick(batch_limit=10, now=_cale_phas_moni_reco_FIXED_NOW), range(2)))

        total_processed = sum(r["processed"] for r in results)
        total_recovered = sum(r["recovered"] for r in results)
        assert total_recovered == 1
        assert total_processed == 4  # 1 recovered job for goals[0] + 3 due active jobs, zero duplicates

    def test_db_unavailable_and_non_student_resilience(self, monkeypatch: pytest.MonkeyPatch) -> None:
        with monkeypatch.context() as m:
            m.setattr(
                goal_store,
                "expire_overdue_goals",
                lambda **_kw: (_ for _ in ()).throw(RuntimeError("db connection lost")),
            )
            res = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW)
            assert res["status"] == "error"
            assert res["error"] == "RuntimeError"

        # Non-student role blocked cleanly
        erp_id = "FAC_01"
        _create_goal(erp_id, title="Faculty Hijack", next_eval_iso=_utc_iso(_cale_phas_moni_reco_FIXED_NOW))
        monkeypatch.setattr(
            goal_monitor,
            "_resolve_background_identity",
            lambda eid: {"erp_id": eid, "role": "faculty"},
        )
        res2 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW)
        assert res2["failed"] == 1

    def test_automation_levels_0_1_2_3_and_policy_downgrade(self, monkeypatch: pytest.MonkeyPatch) -> None:
        ctx_events: list[dict[str, Any]] = []
        monkeypatch.setattr(
            context_retriever,
            "retrieve_planning_context",
            lambda *_a, **_kw: _cale_phas_moni_reco__make_ctx(erp_id="STU_POL", calendar_events=ctx_events),
        )

        # Level 0 (Suggest Only): zero calendar writes, notification recorded
        g0 = _create_goal("STU_POL", title="Level 0 Goal", target_minutes=60, automation_level=AutomationLevel.SUGGEST_ONLY, next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat())
        mcp_calls: list[str] = []
        monkeypatch.setattr(
            calendar_mcp_client,
            "execute_phase2_mcp_tool",
            lambda tool, ident, args, *, confirmed=False: mcp_calls.append(tool) or {"status": "created", "event_id": "e1"},
        )

        r0 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW)
        assert r0["replanned"] == 1 and r0["executed"] == 0
        assert mcp_calls == []
        notifs0 = goal_store.list_notifications("STU_POL", goal_id=g0.goal_id)
        assert any(n.kind == "recommendation_ready" for n in notifs0)

        # Pause g0 so next tests isolate g1
        goal_store.transition_goal_status(g0.goal_id, "STU_POL", GoalStatus.PAUSED)

        # Level 1 (Confirm Every Change): pending approval notification, zero writes
        preference_service.set_automation_policy("STU_POL", AutomationLevel.CONFIRM_EVERY_CHANGE)
        g1 = _create_goal("STU_POL", title="Level 1 Goal", target_minutes=60, automation_level=AutomationLevel.CONFIRM_EVERY_CHANGE, next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat())
        r1 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=10))
        assert r1["replanned"] == 1 and r1["executed"] == 0
        assert mcp_calls == []
        revs1 = goal_store.list_goal_revisions(g1.goal_id, "STU_POL")
        assert revs1[0].approval_status == "PENDING"
        notifs1 = goal_store.list_notifications("STU_POL", goal_id=g1.goal_id)
        assert any(n.kind == "approval_required" for n in notifs1)
        goal_store.transition_goal_status(g1.goal_id, "STU_POL", GoalStatus.PAUSED)

        # Level 2 (Limited Approved Automation): executes & verifies goal_session writes
        preference_service.set_automation_policy("STU_POL", AutomationLevel.LIMITED_APPROVED_AUTOMATION)
        g2 = _create_goal("STU_POL", title="Level 2 Goal", target_minutes=60, automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION, next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat())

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

        r2 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=20))
        assert r2["executed"] == 1
        assert len(mcp_calls) == 1
        refreshed_g2 = goal_store.get_goal(g2.goal_id, "STU_POL")
        assert refreshed_g2 is not None and len(refreshed_g2.event_refs) == 1
        assert any(n.kind == "goal_auto_executed" for n in goal_store.list_notifications("STU_POL", goal_id=g2.goal_id))
        goal_store.transition_goal_status(g2.goal_id, "STU_POL", GoalStatus.PAUSED)

        # Mid-flight policy disable blocks Level 2 execution even if goal.automation_level == 2
        g_dis = _create_goal("STU_POL", title="Disabled Policy", target_minutes=60, automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION, next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat())
        preference_service.disable_all_automation("STU_POL")
        mcp_calls.clear()
        r_dis = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=30))
        assert r_dis["executed"] == 0
        assert mcp_calls == []
        goal_store.transition_goal_status(g_dis.goal_id, "STU_POL", GoalStatus.PAUSED)

        # Level 3 requires AURA_ALLOW_ADVANCED_AUTOMATION=true
        monkeypatch.setenv("AURA_ALLOW_ADVANCED_AUTOMATION", "true")
        preference_service.set_automation_policy("STU_POL", AutomationLevel.ADVANCED_AUTOMATION)
        g3 = _create_goal("STU_POL", title="Level 3 Goal", target_minutes=60, automation_level=AutomationLevel.ADVANCED_AUTOMATION, next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat())
        r3 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=40))
        assert r3["executed"] == 1
        assert len(mcp_calls) == 1

        # Daily automation execution cap blocks excess automated writes
        goal_store.transition_goal_status(g3.goal_id, "STU_POL", GoalStatus.PAUSED)
        g_cap = _create_goal("STU_POL", title="Cap Goal", target_minutes=60, automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION, next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat())
        monkeypatch.setattr(plan_executor, "_count_today_auto_executions", lambda _e: plan_executor.MAX_AUTO_EXECUTIONS_PER_DAY)
        mcp_calls.clear()
        r_cap = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=50))
        assert r_cap["executed"] == 0
        assert mcp_calls == []
        assert any(n.kind == "auto_limit_reached" for n in goal_store.list_notifications("STU_POL", goal_id=g_cap.goal_id))

    def test_calendar_rate_limit_retries_with_backoff_and_exhausts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        erp_id = "STU_429"
        g = _create_goal(erp_id, title="Rate Limit Goal", target_minutes=60, next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat())
        monkeypatch.setattr(
            context_retriever,
            "retrieve_planning_context",
            lambda *_a, **_kw: _cale_phas_moni_reco__make_ctx(erp_id=erp_id, calendar_status="rate_limited", calendar_complete=False),
        )

        # Attempt 1 -> retried with backoff
        t1 = _cale_phas_moni_reco_FIXED_NOW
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

    def test_expired_oauth_pauses_goal_and_sends_push_alert(self, monkeypatch: pytest.MonkeyPatch) -> None:
        erp_id = "STU_OAUTH"
        preference_service.set_automation_policy(erp_id, AutomationLevel.LIMITED_APPROVED_AUTOMATION)
        g = _create_goal(
            erp_id,
            title="OAuth Goal",
            target_minutes=60,
            automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION,
            next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat(),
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
            lambda *_a, **_kw: _cale_phas_moni_reco__make_ctx(erp_id=erp_id, calendar_status="token_expired", calendar_complete=False, calendar_linked=False),
        )

        res = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW)
        assert res["processed"] == 1
        blocked = goal_store.get_goal(g.goal_id, erp_id)
        assert blocked is not None and blocked.status == GoalStatus.BLOCKED
        assert blocked.decision_metadata.get("blocked_reason") == "oauth_reauth_required"
        assert len(push_sent) == 1
        notifs = goal_store.list_notifications(erp_id, goal_id=g.goal_id)
        assert any(n.kind == "oauth_reauth_required" and n.pushed_at is not None for n in notifs)

    def test_partial_execution_recovery_preserves_events_without_duplicates(self, monkeypatch: pytest.MonkeyPatch) -> None:
        erp_id = "STU_PARTIAL"
        preference_service.set_automation_policy(erp_id, AutomationLevel.LIMITED_APPROVED_AUTOMATION)
        g = _create_goal(
            erp_id,
            title="Partial Recovery",
            target_minutes=120,
            automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION,
            next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat(),
        )

        created_calls: list[dict[str, Any]] = []
        live_events: list[dict[str, Any]] = []

        def _ctx_fn(*_a, **_kw):
            return _cale_phas_moni_reco__make_ctx(erp_id=erp_id, calendar_events=list(live_events))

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
        r1 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW)
        assert r1["retried"] == 1
        g_after_part = goal_store.get_goal(g.goal_id, erp_id)
        assert g_after_part is not None
        assert [ref["google_event_id"] for ref in g_after_part.event_refs] == ["g-part-1"]
        assert any(n.kind == "partial_execution" for n in goal_store.list_notifications(erp_id, goal_id=g.goal_id))

        # Tick 2 (after retry backoff): schedules ONLY remaining 60 min without recreating g-part-1
        t2 = _cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=20)
        r2 = goal_monitor.run_monitoring_tick(now=t2)
        assert r2["executed"] == 1
        assert len(created_calls) == 4  # 1 initial create + 2 failed attempts + 1 recovery create (never duplicated g-part-1)
        g_final = goal_store.get_goal(g.goal_id, erp_id)
        assert g_final is not None
        assert [ref["google_event_id"] for ref in g_final.event_refs] == ["g-part-1", "g-part-2"]

    def test_monitor_additional_branches_and_error_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        erp_id = "STU_BRANCH"

        # 1. Completed notification path & 24h deadline warning + optimization finding
        g_done = _create_goal(erp_id, title="Done Goal", target_minutes=60, next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat())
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
                        "start_iso": (_cale_phas_moni_reco_FIXED_NOW - datetime.timedelta(hours=2)).isoformat(),
                        "end_iso": (_cale_phas_moni_reco_FIXED_NOW - datetime.timedelta(hours=1)).isoformat(),
                    }
                ]
            },
        )
        past_ev = {
            "id": "past_1",
            "calendar_id": "primary",
            "status": "confirmed",
            "summary": "Done",
            "start": (_cale_phas_moni_reco_FIXED_NOW - datetime.timedelta(hours=2)).isoformat(),
            "end": (_cale_phas_moni_reco_FIXED_NOW - datetime.timedelta(hours=1)).isoformat(),
        }
        monkeypatch.setattr(
            context_retriever,
            "retrieve_planning_context",
            lambda *_a, **_kw: _cale_phas_moni_reco__make_ctx(erp_id=erp_id, calendar_events=[past_ev]),
        )
        r_done = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW)
        assert r_done["processed"] == 1
        assert goal_store.get_goal(g_done.goal_id, erp_id).status == GoalStatus.COMPLETED  # type: ignore[union-attr]
        assert any(n.kind == "goal_completed" for n in goal_store.list_notifications(erp_id, goal_id=g_done.goal_id))

        # 2. 24h approaching deadline + on-track + optimization finding (overload)
        g_soon = _create_goal(
            erp_id,
            title="Soon Goal",
            target_minutes=60,
            deadline_days=1,
            next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat(),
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
            "start": (_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(hours=2)).isoformat(),
            "end": (_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(hours=3)).isoformat(),
        }
        up_ev2 = {
            "id": "up_2",
            "calendar_id": "primary",
            "status": "confirmed",
            "aura_managed": True,
            "aura_kind": "study_session",
            "summary": "Extra Study",
            "start": (_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(hours=5)).isoformat(),
            "end": (_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(hours=6)).isoformat(),
        }
        goal_store.update_goal(
            g_soon.goal_id,
            erp_id,
            {
                "deadline_at": (_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(hours=18)).isoformat(),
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
            lambda *_a, **_kw: _cale_phas_moni_reco__make_ctx(erp_id=erp_id, calendar_events=[up_ev1, up_ev2]),
        )
        r_soon = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=10))
        assert r_soon["processed"] == 1
        soon_notifs = goal_store.list_notifications(erp_id, goal_id=g_soon.goal_id)
        assert any(n.kind == "deadline_approaching" for n in soon_notifs)
        assert any(n.kind == "optimization_finding" for n in soon_notifs)
        goal_store.transition_goal_status(g_soon.goal_id, erp_id, GoalStatus.PAUSED)

        # 3. Infeasible / BLOCKED goal notification
        g_inf = _create_goal(erp_id, title="Impossible", target_minutes=600, deadline_days=1, next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat())
        goal_store.update_goal(g_inf.goal_id, erp_id, {"deadline_at": (_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(hours=2)).isoformat()})
        monkeypatch.setattr(
            context_retriever,
            "retrieve_planning_context",
            lambda *_a, **_kw: _cale_phas_moni_reco__make_ctx(erp_id=erp_id, calendar_events=[]),
        )
        goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=20))
        assert goal_store.get_goal(g_inf.goal_id, erp_id).status == GoalStatus.BLOCKED  # type: ignore[union-attr]
        assert any(n.kind == "goal_infeasible" for n in goal_store.list_notifications(erp_id, goal_id=g_inf.goal_id))

        # 4. Unexpected exception inside job processing triggers retry then fail
        g_err = _create_goal(erp_id, title="Crash Job", target_minutes=60, next_eval_iso=_cale_phas_moni_reco_FIXED_NOW.isoformat())
        monkeypatch.setattr(
            context_retriever,
            "retrieve_planning_context",
            lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        r_err1 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=30))
        assert r_err1["retried"] == 1
        r_err2 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=40))
        assert r_err2["retried"] == 1
        r_err3 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=50))
        assert r_err3["failed"] == 1
        goal_store.transition_goal_status(g_err.goal_id, erp_id, GoalStatus.PAUSED)

    def test_handle_execution_result_auth_permanent_and_task_sync_edges(self, monkeypatch: pytest.MonkeyPatch) -> None:
        erp_id = "STU_EXEC_EDGE"
        g = _create_goal(erp_id, title="Edge Goal", target_minutes=60)
        ctx = _cale_phas_moni_reco__make_ctx(erp_id=erp_id)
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
            claimed, g, {"erp_id": erp_id, "role": "student"}, ctx, auth_fail, now_utc=_cale_phas_moni_reco_FIXED_NOW, now_local=_cale_phas_moni_reco_FIXED_NOW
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
            claimed2, g, {"erp_id": erp_id, "role": "student"}, ctx, perm_fail, now_utc=_cale_phas_moni_reco_FIXED_NOW, now_local=_cale_phas_moni_reco_FIXED_NOW
        )
        assert out_perm == "failed"
        assert any(n.kind == "execution_failed" for n in goal_store.list_notifications(erp_id, goal_id=g.goal_id))

    def test_crash_sync_cooldown_infeasible_deadline_expired_and_pg_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # 1. Crash recovery syncs active_task.event_refs onto goal before evaluation
        erp_id = "STU_CRASH_SYNC"
        g_sync = _create_goal(erp_id, title="Crash Sync", target_minutes=60, next_eval_iso=_utc_iso(_cale_phas_moni_reco_FIXED_NOW))
        p_sync = plan_builder.build_goal_action_plan(
            g_sync, {"erp_id": erp_id, "role": "student"}, _cale_phas_moni_reco__make_ctx(erp_id=erp_id),
            remaining_minutes=60, revision=1, now_ist=_cale_phas_moni_reco_FIXED_NOW,
        )
        t_sync = task_store.create_task(p_sync)
        past_start = (_cale_phas_moni_reco_FIXED_NOW - datetime.timedelta(hours=2)).isoformat()
        past_end = (_cale_phas_moni_reco_FIXED_NOW - datetime.timedelta(hours=1)).isoformat()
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
            lambda *_a, **_kw: _cale_phas_moni_reco__make_ctx(
                erp_id=erp_id,
                calendar_events=[{"id": "crash_ev_1", "calendar_id": "primary", "status": "confirmed", "start": past_start, "end": past_end}],
            ),
        )
        r_sync = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW)
        assert r_sync["processed"] == 1
        g_synced = goal_store.get_goal(g_sync.goal_id, erp_id)
        assert g_synced is not None and g_synced.status == GoalStatus.COMPLETED
        assert any(ref.get("google_event_id") == "crash_ev_1" for ref in g_synced.event_refs)

        # 2. Deadline passed (while expires_at is future) -> EXPIRED inside _process_monitoring_job
        g_dl_exp = _create_goal(
            erp_id, title="Deadline Passed", target_minutes=60, start_days=-5, deadline_days=-1, next_eval_iso=_utc_iso(_cale_phas_moni_reco_FIXED_NOW)
        )
        r_dl = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=10))
        assert r_dl["processed"] == 1
        assert goal_store.get_goal(g_dl_exp.goal_id, erp_id).status == GoalStatus.EXPIRED  # type: ignore[union-attr]
        assert any(n.kind == "goal_expired" for n in goal_store.list_notifications(erp_id, goal_id=g_dl_exp.goal_id))

        # 3. Cooldown blocked & replan infeasible & TaskStateError paths
        g_cd = _create_goal(erp_id, title="Cooldown Goal", target_minutes=60, next_eval_iso=_utc_iso(_cale_phas_moni_reco_FIXED_NOW))
        goal_store.update_goal(g_cd.goal_id, erp_id, {"cooldown_until": _utc_iso(_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(hours=1))})
        monkeypatch.setattr(context_retriever, "retrieve_planning_context", lambda *_a, **_kw: _cale_phas_moni_reco__make_ctx(erp_id=erp_id))
        r_cd = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=20))
        assert r_cd["processed"] == 1 and r_cd["replanned"] == 0
        goal_store.transition_goal_status(g_cd.goal_id, erp_id, GoalStatus.PAUSED)

        g_rinf = _create_goal(erp_id, title="Replan Infeasible", target_minutes=120, next_eval_iso=_utc_iso(_cale_phas_moni_reco_FIXED_NOW))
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
            r_rinf = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=30))
            assert r_rinf["processed"] == 1
            assert any(n.kind == "goal_infeasible" for n in goal_store.list_notifications(erp_id, goal_id=g_rinf.goal_id))
        goal_store.transition_goal_status(g_rinf.goal_id, erp_id, GoalStatus.PAUSED)

        # TaskStateError from plan_executor.execute_plan is handled gracefully
        preference_service.set_automation_policy(erp_id, AutomationLevel.LIMITED_APPROVED_AUTOMATION)
        g_tse = _create_goal(
            erp_id, title="TSE Goal", target_minutes=60, automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION, next_eval_iso=_utc_iso(_cale_phas_moni_reco_FIXED_NOW)
        )
        with monkeypatch.context() as m:
            m.setattr(
                plan_executor,
                "execute_plan",
                lambda *_a, **_kw: (_ for _ in ()).throw(task_store.TaskStateError("blocked by test")),
            )
            r_tse = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=40))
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
                claimed_pp, g_tse, {"erp_id": erp_id, "role": "student"}, _cale_phas_moni_reco__make_ctx(erp_id=erp_id), perm_part, now_utc=_cale_phas_moni_reco_FIXED_NOW, now_local=_cale_phas_moni_reco_FIXED_NOW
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
            due_pg = goal_monitor._find_due_active_goals(_cale_phas_moni_reco_FIXED_NOW, 10)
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
            goal_monitor._pause_for_auth_failure(g_tmp, "u_auth_err", reason="401", now_utc=_cale_phas_moni_reco_FIXED_NOW)

        assert goal_monitor._get_push_subscriptions_for_user("u_sqlite") == []

        # Cover goal_monitor cooldown_blocked READY task auto-exec + TaskStateError + Level 1 notification branches
        erp_mon = "STU_MON_L2_RDY"
        preference_service.set_automation_policy(erp_mon, AutomationLevel.LIMITED_APPROVED_AUTOMATION)
        g_rdy = _create_goal(
            erp_mon,
            title="Ready Cooldown",
            target_minutes=60,
            automation_level=AutomationLevel.LIMITED_APPROVED_AUTOMATION,
            next_eval_iso=_utc_iso(_cale_phas_moni_reco_FIXED_NOW),
        )
        p_rdy = plan_builder.build_goal_action_plan(
            g_rdy,
            {"erp_id": erp_mon, "role": "student"},
            _cale_phas_moni_reco__make_ctx(erp_id=erp_mon),
            remaining_minutes=60,
            revision=1,
            effective_automation_level=2,
            now_ist=_cale_phas_moni_reco_FIXED_NOW,
        )
        t_rdy = task_store.create_task(p_rdy)
        goal_store.update_goal(
            g_rdy.goal_id,
            erp_mon,
            {"active_task_id": t_rdy.task_id, "cooldown_until": _utc_iso(_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(hours=1))},
        )
        with monkeypatch.context() as m:
            m.setattr(context_retriever, "retrieve_planning_context", lambda *_a, **_kw: _cale_phas_moni_reco__make_ctx(erp_id=erp_mon))
            m.setattr(
                plan_executor,
                "execute_plan",
                lambda *_a, **_kw: (_ for _ in ()).throw(task_store.TaskStateError("simulated tse")),
            )
            res_skip = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=5))
            assert res_skip["skipped"] == 1

        # Also test Level 1 pending-approval notification inside monitor tick
        g_l1 = _create_goal(
            erp_mon,
            title="Level 1 Replan",
            target_minutes=60,
            automation_level=AutomationLevel.CONFIRM_EVERY_CHANGE,
            next_eval_iso=_utc_iso(_cale_phas_moni_reco_FIXED_NOW),
        )
        with monkeypatch.context() as m:
            m.setattr(context_retriever, "retrieve_planning_context", lambda *_a, **_kw: _cale_phas_moni_reco__make_ctx(erp_id=erp_mon))
            res_l1 = goal_monitor.run_monitoring_tick(now=_cale_phas_moni_reco_FIXED_NOW + datetime.timedelta(minutes=15))
            assert res_l1["processed"] >= 1
            assert any(n.kind == "approval_required" for n in goal_store.list_notifications(erp_mon, goal_id=g_l1.goal_id))


def test_completed_last_session_does_not_expire_pending_revisions():
    from unittest.mock import MagicMock, patch
    from pipeline.timetable import goal_store

    conn = MagicMock()
    conn.execute.return_value.fetchall.side_effect = [[{"goal_id": "completed"}], []]
    with patch.object(goal_store, "_count_last_sessions") as credit:
        count = goal_store._expire_overdue_in_conn(conn, erp_id="student", now_iso="2030-05-01T00:00:00+00:00")
    credit.assert_called_once()
    assert count == 0
    assert not any("gcal_goal_revisions" in call.args[0] for call in conn.execute.call_args_list)
