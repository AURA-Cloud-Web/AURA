"""Comprehensive deterministic tests for Phase 3 preferences, goal engine, optimizer, replanning, and policy execution."""

from __future__ import annotations

import datetime
import json
from zoneinfo import ZoneInfo

import pytest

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

IST = ZoneInfo("Asia/Kolkata")
FIXED_NOW = datetime.datetime(2026, 9, 24, 9, 0, tzinfo=IST)  # Thursday


@pytest.fixture(autouse=True)
def _isolated_vault(tmp_path, monkeypatch):
    db_file = tmp_path / "phase3_w2a.db"
    monkeypatch.delenv("AUTH_DB_URL", raising=False)
    monkeypatch.setenv("GOOGLE_CALENDAR_VAULT_DB", str(db_file))
    monkeypatch.delenv("AURA_ALLOW_ADVANCED_AUTOMATION", raising=False)
    task_store._INITIALIZED_DBS.clear()
    goal_store._INITIALIZED_DBS.clear()
    preference_service._INITIALIZED_DBS.clear()
    token_vault._initialized_sqlite_files.clear()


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


def _make_ctx(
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


# ── 1. Context Retriever & Deadline Providers ────────────────────────────────


def test_context_retriever_loads_prefs_goals_and_deadlines_when_unlinked(monkeypatch):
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
        FIXED_NOW,
        FIXED_NOW + datetime.timedelta(days=4),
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


# ── 2. Slot Engine Preferences, Caps & Grounded Scoring ──────────────────────


def test_slot_engine_respects_saved_prefs_overrides_and_caps():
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
    ctx = _make_ctx(prefs=prefs, calendar_events=existing_events)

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


def test_slot_engine_time_of_day_biases():
    for bias, expected_tag in (
        ("morning", "morning_preference"),
        ("afternoon", "afternoon_preference"),
        ("evening", "evening_preference"),
    ):
        prefs = SchedulingPreferences(erp_id="STU2024", morning_evening_bias=bias, avoid_late_night=False)
        ctx = _make_ctx(prefs=prefs, slots=[])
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


# ── 3. Goal Creation, Progress Evaluation, Optimization & Replanning ─────────


def test_goal_lifecycle_create_evaluate_and_complete(monkeypatch):
    ctx = _make_ctx()
    req = CreateGoalRequest(
        title="ML Revision",
        subject="Machine Learning",
        deadline_at="2026-09-28T23:59:00+05:30",
        target_minutes=120,
        priority=4,
        constraints={"session_minutes": 60},
    )
    goal, rev, plan = goal_engine.validate_and_create_goal(
        _student(), req, context=ctx, now_ist=FIXED_NOW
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
        goal_engine.validate_and_create_goal(_faculty(), req, context=ctx, now_ist=FIXED_NOW)
    with pytest.raises(goal_engine.GoalValidationError):
        goal_engine.validate_and_create_goal(
            _student(),
            CreateGoalRequest(
                title="Past",
                deadline_at="2026-09-20T10:00:00+05:30",
                target_minutes=60,
            ),
            context=ctx,
            now_ist=FIXED_NOW,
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
            now_ist=FIXED_NOW,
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
    ctx_eval = _make_ctx(
        calendar_events=[
            {"id": "ev-done", "calendar_id": "primary", "status": "confirmed", "summary": "ML Revision (Session 1)", "start": past_ref["start_iso"], "end": past_ref["end_iso"], "aura_managed": True, "aura_kind": "goal_session"},
            {"id": "ev-upcoming", "calendar_id": "primary", "status": "confirmed", "summary": "ML Revision (Session 2)", "start": future_ref["start_iso"], "end": future_ref["end_iso"], "aura_managed": True, "aura_kind": "goal_session"},
        ]
    )
    updated_goal, summary, diag = goal_engine.evaluate_goal_progress(
        goal.goal_id, _student(), context=ctx_eval, now_ist=FIXED_NOW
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


def test_goal_expiry_and_infeasible_blocked():
    ctx = _make_ctx()
    g_exp, _, _ = goal_engine.validate_and_create_goal(
        _student(),
        CreateGoalRequest(
            title="Short Window",
            deadline_at="2026-09-24T20:00:00+05:30",
            target_minutes=60,
        ),
        context=ctx,
        now_ist=FIXED_NOW,
    )
    late_now = datetime.datetime(2026, 9, 25, 10, 0, tzinfo=IST)
    expired_g, _, exp_diag = goal_engine.evaluate_goal_progress(g_exp, _student(), context=ctx, now_ist=late_now)
    assert expired_g.status == GoalStatus.EXPIRED
    assert exp_diag["feasible"] is False

    # Huge target in tiny remaining window -> BLOCKED
    tiny_ctx = _make_ctx(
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
        now_ist=FIXED_NOW,
    )
    assert blk_plan.status == PlanStatus.WAITING_FOR_CLARIFICATION
    blk_g, _, blk_diag = goal_engine.evaluate_goal_progress(g_blk, _student(), context=tiny_ctx, now_ist=FIXED_NOW)
    assert blk_g.status == GoalStatus.BLOCKED
    assert blk_diag["feasible"] is False


def test_schedule_optimizer_detects_overload_fatigue_mismatch_conflict_and_deadline_risk():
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
    ctx = _make_ctx(prefs=prefs, calendar_events=events)
    report = goal_engine.analyze_schedule_optimization(
        _student(), context=ctx, goals=[goal], range_days=5, now_ist=FIXED_NOW
    )
    types = {f.finding_type for f in report.findings}
    assert {"overload", "back_to_back_fatigue", "conflict", "preference_mismatch", "deadline_risk"}.issubset(types)
    assert report.overall_health == "at_risk"


def test_adaptive_replan_preserves_completed_enforces_cooldown_and_daily_cap():
    ctx = _make_ctx()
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
        now_ist=FIXED_NOW,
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
    ctx_clash = _make_ctx(calendar_events=events)
    res1 = goal_engine.replan_goal(goal.goal_id, _student(), context=ctx_clash, now_ist=FIXED_NOW)
    assert res1.replanned is True
    assert res1.status == "replanned"
    assert res1.plan is not None
    # Preserved done + valid (120 min), so only 1 delete (g-bad-1) + 1 create (60 min)
    mut_actions = [a for a in res1.plan.planned_actions if a.action_type in (ActionType.DELETE_CALENDAR_EVENT, ActionType.CREATE_CALENDAR_EVENT)]
    assert [a.action_type for a in mut_actions] == [ActionType.DELETE_CALENDAR_EVENT, ActionType.CREATE_CALENDAR_EVENT]
    assert mut_actions[0].input_params["event_id"] == "g-bad-1"
    assert len(res1.preserved_event_refs) == 2

    # Immediate second replan hits 15-min cooldown
    res_cd = goal_engine.replan_goal(goal.goal_id, _student(), context=ctx_clash, now_ist=FIXED_NOW + datetime.timedelta(minutes=5))
    assert res_cd.replanned is False
    assert res_cd.status == "cooldown_blocked"

    # Bypass cooldown works up to daily cap, then normal call after cooldown hits MAX_REPLANS_PER_DAY
    for i in range(3):
        goal_engine.replan_goal(
            goal.goal_id,
            _student(),
            context=ctx_clash,
            now_ist=FIXED_NOW + datetime.timedelta(minutes=20 * (i + 1)),
            bypass_cooldown=True,
        )
    res_cap = goal_engine.replan_goal(
        goal.goal_id,
        _student(),
        context=ctx_clash,
        now_ist=FIXED_NOW + datetime.timedelta(minutes=120),
    )
    assert res_cap.replanned is False
    assert res_cap.status == "cooldown_blocked"


# ── 4. Automation Policy Gate, Scoped Staleness, Recovery & Verifier ─────────


def test_executor_automation_levels_and_scope_enforcement(monkeypatch):
    ctx = _make_ctx()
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
        now_ist=FIXED_NOW,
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
    unrelated_ctx = _make_ctx(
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
        now_ist=FIXED_NOW,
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


def test_executor_scoped_staleness_blocks_real_conflict_and_classifies_auth_failure(monkeypatch):
    ctx = _make_ctx()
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
        now_ist=FIXED_NOW,
    )
    create_act = next(a for a in plan.planned_actions if a.action_type == ActionType.CREATE_CALENDAR_EVENT)
    task = task_store.create_task(plan)

    # Fresh context has a conflicting event right inside the planned slot -> scoped staleness aborts!
    clash_ctx = _make_ctx(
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


def test_plan_verifier_verify_goal_events_state(monkeypatch):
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


def test_goal_engine_edge_branches_and_recovery(monkeypatch):
    ctx = _make_ctx()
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
    healthy = goal_engine.analyze_schedule_optimization(_student(), context=ctx, goals=[], range_days=3, now_ist=FIXED_NOW)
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
    paused_g, _, paused_diag = goal_engine.evaluate_goal_progress(g, _student(), context=ctx, now_ist=FIXED_NOW)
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
    _, _, miss_diag = goal_engine.evaluate_goal_progress(g.goal_id, _student(), context=ctx, now_ist=FIXED_NOW)
    assert miss_diag["needs_replan"] is True
    assert len(miss_diag["missing_events"]) == 1

    rep_miss = goal_engine.replan_goal(g.goal_id, _student(), context=ctx, now_ist=FIXED_NOW)
    assert rep_miss.replanned is True
    assert "missing on Google Calendar" in rep_miss.explanation.summary

    # When event_refs cover full target without conflict -> no_change
    valid_ctx = _make_ctx(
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
    rep_ok = goal_engine.replan_goal(g.goal_id, _student(), context=valid_ctx, now_ist=FIXED_NOW, bypass_cooldown=True)
    assert rep_ok.replanned is False
    assert rep_ok.status == "no_change"

    # Infeasible replan transitions ACTIVE -> BLOCKED; later extended deadline/context restores BLOCKED -> ACTIVE
    goal_store.update_goal(
        g.goal_id,
        "STU2024",
        {"target_minutes": 600, "deadline_at": "2026-09-24T13:00:00+05:30", "event_refs": []},
    )
    tiny_ctx = _make_ctx(range_start="2026-09-24T09:00:00+05:30", range_end="2026-09-24T13:00:00+05:30")
    rep_inf = goal_engine.replan_goal(g.goal_id, _student(), context=tiny_ctx, now_ist=FIXED_NOW, bypass_cooldown=True)
    assert rep_inf.status == "infeasible"
    assert rep_inf.goal.status == GoalStatus.BLOCKED

    goal_store.update_goal(
        g.goal_id,
        "STU2024",
        {"target_minutes": 60, "deadline_at": "2026-09-28T23:59:00+05:30"},
    )
    rep_rec = goal_engine.replan_goal(g.goal_id, _student(), context=ctx, now_ist=FIXED_NOW, bypass_cooldown=True)
    assert rep_rec.replanned is True
    assert rep_rec.goal.status == GoalStatus.ACTIVE

    # Cancelled goal cannot be replanned
    goal_store.transition_goal_status(g.goal_id, "STU2024", GoalStatus.CANCELLED)
    with pytest.raises(goal_store.GoalStateError):
        goal_engine.replan_goal(g.goal_id, _student(), context=ctx, now_ist=FIXED_NOW, bypass_cooldown=True)


def test_executor_policy_edge_cases_and_partial_recovery(monkeypatch):
    ctx = _make_ctx()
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
        now_ist=FIXED_NOW,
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
        goal, _student(), ctx, remaining_minutes=60, revision=2, effective_automation_level=2, now_ist=FIXED_NOW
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
    etag_ctx = _make_ctx(calendar_events=[{"id": "g-part-1", "calendar_id": "primary", "status": "confirmed", "etag": '"changed"'}])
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

    del_ctx = _make_ctx(calendar_events=[])
    issues_del = plan_executor._scoped_staleness_conflicts(upd_plan, del_ctx)
    assert any("no longer exists" in i for i in issues_del)

    clash_upd_ctx = _make_ctx(
        calendar_events=[
            {"id": "g-part-1", "calendar_id": "primary", "status": "confirmed", "etag": '"p1"'},
            {"id": "other", "calendar_id": "primary", "status": "confirmed", "summary": "Meeting", "start": "2026-09-26T10:00:00+05:30", "end": "2026-09-26T11:00:00+05:30"},
        ]
    )
    issues_clash = plan_executor._scoped_staleness_conflicts(upd_plan, clash_upd_ctx)
    assert any("Rescheduled slot now conflicts" in i for i in issues_clash)


def test_goal_engine_context_retrieval_and_blocked_recovery(monkeypatch):
    ctx = _make_ctx()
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
        now_ist=FIXED_NOW,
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
        lambda *_a, **_kw: _make_ctx(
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
    rec_g, _, diag = goal_engine.evaluate_goal_progress(g.goal_id, _student(), now_ist=FIXED_NOW)
    assert rec_g.status == GoalStatus.ACTIVE
    assert len(diag["conflicted_events"]) == 1
    assert diag["needs_replan"] is True

    opt_rep = goal_engine.analyze_schedule_optimization(_student(), now_ist=FIXED_NOW)
    assert opt_rep.erp_id == "STU2024"


def test_context_retriever_and_goal_engine_branch_coverage(monkeypatch):
    # context_retriever: GoalDeadlineProvider skips missing/invalid/out-of-range deadlines & parses naive iso
    g_none = goal_store.create_goal("STU2024", CreateGoalRequest(title="No dl", target_minutes=60))
    g_bad = g_none.model_copy(update={"deadline_at": "not-an-iso"})
    g_old = g_none.model_copy(update={"deadline_at": "2020-01-01T10:00:00+05:30"})
    g_naive = g_none.model_copy(update={"deadline_at": "2026-09-25T18:00:00"})
    items = context_retriever.GoalDeadlineProvider().get_deadlines(
        _student(),
        FIXED_NOW,
        FIXED_NOW + datetime.timedelta(days=5),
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
        {"erp_id": "FAC1", "role": "faculty"}, FIXED_NOW, FIXED_NOW + datetime.timedelta(days=2), include_calendar=True
    )
    assert f_ctx.calendar_status == "fetch_failed"
    assert len(f_ctx.timetable_slots) == 1

    monkeypatch.setattr(service, "get_effective_timetable", lambda _i: (_ for _ in ()).throw(service.TimetableError("no cohort")))
    with pytest.raises(service.TimetableError):
        context_retriever.retrieve_planning_context(_student(), FIXED_NOW, FIXED_NOW + datetime.timedelta(days=2), allow_db_errors=False)

    monkeypatch.setattr(service, "get_effective_timetable", lambda _i: (_ for _ in ()).throw(RuntimeError("db down")))
    with pytest.raises(RuntimeError):
        context_retriever.retrieve_planning_context(_student(), FIXED_NOW, FIXED_NOW + datetime.timedelta(days=2), allow_db_errors=False)

    err_ctx = context_retriever.retrieve_planning_context(_student(), FIXED_NOW, FIXED_NOW + datetime.timedelta(days=2), include_calendar=False, allow_db_errors=True)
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
    s_b, e_b = goal_engine._goal_window_bounds(start_date="bad-date", deadline_at=None, now_local=FIXED_NOW, tz=IST)
    assert e_b > s_b
    assert goal_engine._duration_minutes_from_span("bad", "bad", IST) == 0

    # analyze_schedule_optimization skips cancelled, non-managed, non-study, invalid timestamps, and out-of-range events
    # plus checks disabled lecture_buffer_minutes & empty preferred_windows branches
    preference_service.upsert_preferences(
        "STU2024",
        {"lecture_buffer_minutes": 0, "avoid_late_night": False, "preferred_windows": []},
    )
    opt_ctx = _make_ctx(
        calendar_events=[
            {"id": "c1", "status": "cancelled", "aura_managed": True, "aura_kind": "study_session", "start": "2026-09-25T10:00:00+05:30", "end": "2026-09-25T11:00:00+05:30"},
            {"id": "c2", "status": "confirmed", "aura_managed": False, "start": "2026-09-25T10:00:00+05:30", "end": "2026-09-25T11:00:00+05:30"},
            {"id": "c3", "status": "confirmed", "aura_managed": True, "aura_kind": "other_kind", "start": "2026-09-25T10:00:00+05:30", "end": "2026-09-25T11:00:00+05:30"},
            {"id": "c4", "status": "confirmed", "aura_managed": True, "aura_kind": "study_session", "start": "bad", "end": "bad"},
            {"id": "c5", "status": "confirmed", "aura_managed": True, "aura_kind": "study_session", "start": "2026-09-01T10:00:00+05:30", "end": "2026-09-01T11:00:00+05:30"},
            {"id": "c6", "status": "confirmed", "aura_managed": True, "aura_kind": "study_session", "start": "2026-09-26T14:00:00+05:30", "end": "2026-09-26T15:00:00+05:30"},
        ]
    )
    rep = goal_engine.analyze_schedule_optimization(_student(), context=opt_ctx, goals=[], now_ist=FIXED_NOW)
    assert rep.overall_health == "healthy"


