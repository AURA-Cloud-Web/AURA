"""Pydantic v2 schemas for Phase 2 calendar intent, planning, execution, and verification."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from .goal_schemas import (
    AutomationPolicy,
    BlockedWindow,
    DayOfWeek,
    DeadlineSourceItem,
    ExplanationMetadata,
    MorningEveningBias,
    OptimizationFinding,
    SchedulingGoal,
    SchedulingPreferences,
    TimeWindow,
)


class CalendarIntentType(str, Enum):
    GET_MY_SCHEDULE = "GET_MY_SCHEDULE"
    GET_NEXT_CLASS = "GET_NEXT_CLASS"
    FIND_FREE_TIME = "FIND_FREE_TIME"
    CHECK_CONFLICTS = "CHECK_CONFLICTS"
    CREATE_STUDY_PLAN = "CREATE_STUDY_PLAN"
    SCHEDULE_STUDY_SESSION = "SCHEDULE_STUDY_SESSION"
    RESCHEDULE_EVENT = "RESCHEDULE_EVENT"
    CANCEL_EVENT = "CANCEL_EVENT"
    CREATE_REMINDER = "CREATE_REMINDER"
    SYNC_TIMETABLE = "SYNC_TIMETABLE"
    UNSYNC_TIMETABLE = "UNSYNC_TIMETABLE"
    UPDATE_TIMETABLE = "UPDATE_TIMETABLE"
    MULTI_STEP_SCHEDULING = "MULTI_STEP_SCHEDULING"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    UNSUPPORTED_REQUEST = "UNSUPPORTED_REQUEST"
    MANAGE_PREFERENCES = "MANAGE_PREFERENCES"
    CONFIGURE_AUTOMATION = "CONFIGURE_AUTOMATION"
    CREATE_GOAL = "CREATE_GOAL"
    MANAGE_GOAL = "MANAGE_GOAL"
    OPTIMIZE_SCHEDULE = "OPTIMIZE_SCHEDULE"
    REPLAN_GOAL = "REPLAN_GOAL"
    BOOK_APPOINTMENT = "BOOK_APPOINTMENT"
    FIND_FACULTY_AVAILABILITY = "FIND_FACULTY_AVAILABILITY"
    SCHEDULE_GROUP_MEETING = "SCHEDULE_GROUP_MEETING"
    FIND_COMMON_SLOTS = "FIND_COMMON_SLOTS"
    MANAGE_APPOINTMENT = "MANAGE_APPOINTMENT"
    MANAGE_FACULTY_AVAILABILITY = "MANAGE_FACULTY_AVAILABILITY"
    LIST_SHARED_EVENTS = "LIST_SHARED_EVENTS"
    CREATE_SHARED_EVENT = "CREATE_SHARED_EVENT"


class PlanStatus(str, Enum):
    PENDING = "PENDING"
    READY = "READY"
    WAITING_FOR_CLARIFICATION = "WAITING_FOR_CLARIFICATION"
    WAITING_FOR_CONFIRMATION = "WAITING_FOR_CONFIRMATION"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"
    PARTIAL = "PARTIAL"


class CalendarPhaseState(str, Enum):
    PLANNING = "Planning"
    RETRIEVING_CONTEXT = "Retrieving calendar context"
    CHECKING_CONFLICTS = "Checking conflicts"
    PLAN_READY = "Plan ready"
    WAITING_FOR_CLARIFICATION = "Waiting for clarification"
    WAITING_FOR_CONFIRMATION = "Waiting for confirmation"
    EXECUTING = "Executing"
    VERIFYING = "Verifying"
    COMPLETED = "Completed"
    PARTIALLY_COMPLETED = "Partially completed"
    FAILED = "Failed"
    CANCELLED = "Cancelled"
    GOAL_CREATED = "goal_created"
    EVALUATING = "evaluating"
    RECOMMENDATION_READY = "recommendation_ready"
    REPLANNING = "replanning"
    PARTIAL_FAILURE = "partial_failure"
    GOAL_PROGRESS_UPDATED = "goal_progress_updated"
    APPROVAL_REQUIRED = "approval_required"
    ACTION_COMPLETED = "action_completed"
    VERIFICATION_COMPLETED = "verification_completed"
    WARNING = "warning"
    BOOKING_PROPOSED = "booking_proposed"
    CHECKING_AVAILABILITY = "checking_availability"
    BOOKING_CONFIRMED = "booking_confirmed"
    BOOKING_RESCHEDULED = "booking_rescheduled"
    BOOKING_CANCELLED = "booking_cancelled"
    FINDING_COMMON_SLOTS = "finding_common_slots"


class ActionType(str, Enum):
    FETCH_TIMETABLE = "fetch_timetable"
    LIST_CALENDAR_EVENTS = "list_calendar_events"
    FIND_FREE_SLOTS = "find_free_slots"
    CHECK_CONFLICTS = "check_conflicts"
    CREATE_CALENDAR_EVENT = "create_calendar_event"
    UPDATE_CALENDAR_EVENT = "update_calendar_event"
    DELETE_CALENDAR_EVENT = "delete_calendar_event"
    CREATE_REMINDER_EVENT = "create_reminder_event"
    SYNC_TIMETABLE = "sync_timetable"
    UNSYNC_TIMETABLE = "unsync_timetable"
    UPDATE_TIMETABLE_OVERRIDE = "update_timetable_override"
    UNDO_TIMETABLE_OVERRIDE = "undo_timetable_override"
    SAVE_ELECTIVES = "save_electives"
    SET_COHORT = "set_cohort"
    GET_FACULTY_AVAILABILITY = "get_faculty_availability"
    FIND_COMMON_SLOTS = "find_common_slots"
    PROPOSE_APPOINTMENT = "propose_appointment"
    CONFIRM_APPOINTMENT = "confirm_appointment"
    RESCHEDULE_APPOINTMENT = "reschedule_appointment"
    CANCEL_APPOINTMENT = "cancel_appointment"
    CREATE_GROUP_MEETING = "create_group_meeting"
    GET_BOOKING_STATUS = "get_booking_status"
    GET_SHARED_EVENTS = "get_shared_events"
    CREATE_SHARED_EVENT = "create_shared_event"
    RSVP_SHARED_EVENT = "rsvp_shared_event"
    SET_AVAILABILITY_RULES = "set_availability_rules"


ACTION_TO_TOOL_NAME: dict[ActionType, str] = {
    ActionType.FETCH_TIMETABLE: "get_my_timetable",
    ActionType.LIST_CALENDAR_EVENTS: "calendar_list_events",
    ActionType.FIND_FREE_SLOTS: "find_free_slots",
    ActionType.CHECK_CONFLICTS: "check_conflicts",
    ActionType.CREATE_CALENDAR_EVENT: "calendar_create_event",
    ActionType.UPDATE_CALENDAR_EVENT: "calendar_update_event",
    ActionType.DELETE_CALENDAR_EVENT: "calendar_delete_event",
    ActionType.CREATE_REMINDER_EVENT: "calendar_create_event",
    ActionType.SYNC_TIMETABLE: "sync_timetable_to_calendar",
    ActionType.UNSYNC_TIMETABLE: "unsync_timetable_from_calendar",
    ActionType.UPDATE_TIMETABLE_OVERRIDE: "update_my_timetable",
    ActionType.UNDO_TIMETABLE_OVERRIDE: "undo_timetable_change",
    ActionType.SAVE_ELECTIVES: "save_my_elective_selections",
    ActionType.SET_COHORT: "set_my_cohort",
    ActionType.GET_FACULTY_AVAILABILITY: "get_faculty_availability",
    ActionType.FIND_COMMON_SLOTS: "find_common_meeting_slots",
    ActionType.PROPOSE_APPOINTMENT: "propose_appointment",
    ActionType.CONFIRM_APPOINTMENT: "confirm_appointment",
    ActionType.RESCHEDULE_APPOINTMENT: "reschedule_appointment",
    ActionType.CANCEL_APPOINTMENT: "cancel_appointment",
    ActionType.CREATE_GROUP_MEETING: "create_group_meeting",
    ActionType.GET_BOOKING_STATUS: "get_booking_status",
    ActionType.GET_SHARED_EVENTS: "get_shared_events",
    ActionType.CREATE_SHARED_EVENT: "create_shared_event",
    ActionType.RSVP_SHARED_EVENT: "rsvp_shared_event",
    ActionType.SET_AVAILABILITY_RULES: "set_availability_rules",
}

MUTATING_ACTION_TYPES: frozenset[ActionType] = frozenset({
    ActionType.CREATE_CALENDAR_EVENT,
    ActionType.UPDATE_CALENDAR_EVENT,
    ActionType.DELETE_CALENDAR_EVENT,
    ActionType.CREATE_REMINDER_EVENT,
    ActionType.SYNC_TIMETABLE,
    ActionType.UNSYNC_TIMETABLE,
    ActionType.UPDATE_TIMETABLE_OVERRIDE,
    ActionType.UNDO_TIMETABLE_OVERRIDE,
    ActionType.SAVE_ELECTIVES,
    ActionType.SET_COHORT,
    ActionType.PROPOSE_APPOINTMENT,
    ActionType.CONFIRM_APPOINTMENT,
    ActionType.RESCHEDULE_APPOINTMENT,
    ActionType.CANCEL_APPOINTMENT,
    ActionType.CREATE_GROUP_MEETING,
    ActionType.CREATE_SHARED_EVENT,
    ActionType.RSVP_SHARED_EVENT,
    ActionType.SET_AVAILABILITY_RULES,
})

EXTERNAL_CALENDAR_WRITE_ACTIONS: frozenset[ActionType] = frozenset({
    ActionType.CREATE_CALENDAR_EVENT,
    ActionType.UPDATE_CALENDAR_EVENT,
    ActionType.DELETE_CALENDAR_EVENT,
    ActionType.CREATE_REMINDER_EVENT,
    ActionType.SYNC_TIMETABLE,
    ActionType.UNSYNC_TIMETABLE,
})

READ_ONLY_INTENTS: frozenset[CalendarIntentType] = frozenset({
    CalendarIntentType.GET_MY_SCHEDULE,
    CalendarIntentType.GET_NEXT_CLASS,
    CalendarIntentType.FIND_FREE_TIME,
    CalendarIntentType.CHECK_CONFLICTS,
    CalendarIntentType.CLARIFICATION_REQUIRED,
    CalendarIntentType.OPTIMIZE_SCHEDULE,
    CalendarIntentType.FIND_FACULTY_AVAILABILITY,
    CalendarIntentType.FIND_COMMON_SLOTS,
    CalendarIntentType.LIST_SHARED_EVENTS,
})


class ExtractedIntent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    intent: CalendarIntentType
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    objective: str = ""
    followup_action: Optional[
        Literal[
            "new",
            "confirm",
            "cancel",
            "modify",
            "alternatives",
            "show_plan",
            "clarify_answer",
            "narrow_options",
            "select_slot",
            "reschedule",
            "status",
            "approve",
            "reject",
        ]
    ] = "new"
    target_reference: Optional[str] = None
    date_range_start: Optional[str] = None
    date_range_end: Optional[str] = None
    target_date: Optional[str] = None
    preferred_time_start: Optional[str] = None
    preferred_time_end: Optional[str] = None
    duration_minutes: Optional[int] = Field(default=None, ge=5, le=720)
    session_count: Optional[int] = Field(default=None, ge=1, le=20)
    subject_or_title: Optional[str] = None
    exam_date: Optional[str] = None
    new_date: Optional[str] = None
    new_start_time: Optional[str] = None
    new_end_time: Optional[str] = None
    delta_duration_minutes: Optional[int] = Field(default=None, ge=-360, le=360)
    buffer_minutes: Optional[int] = Field(default=None, ge=0, le=180)
    reminder_minutes: Optional[int] = Field(default=None, ge=0, le=10080)
    save_to_google_calendar: Optional[bool] = None
    avoid_class_overlap: bool = True
    missing_fields: list[str] = Field(default_factory=list)
    clarification_question: Optional[str] = None
    timetable_edit: Optional[dict[str, Any]] = None
    preference_patch: Optional[dict[str, Any]] = None
    ignore_saved_preferences: bool = False
    goal_action: Optional[
        Literal["create", "pause", "resume", "cancel", "status", "update", "replan", "approve", "reject"]
    ] = None
    goal_ref: Optional[str] = None
    automation_level: Optional[int] = Field(default=None, ge=0, le=3)
    deadline_iso: Optional[str] = None
    target_duration_minutes: Optional[int] = Field(default=None, ge=15, le=20000)
    target_sessions: Optional[int] = Field(default=None, ge=1, le=200)
    goal_priority: Optional[int] = Field(default=None, ge=1, le=5)
    faculty_query: Optional[str] = None
    participant_queries: list[str] = Field(default_factory=list)
    optional_participant_queries: list[str] = Field(default_factory=list)
    appointment_id: Optional[str] = None
    booking_action: Optional[
        Literal["propose", "confirm", "reschedule", "cancel", "status", "create_group"]
    ] = None
    slot_filter_day: Optional[str] = None
    slot_filter_period: Optional[Literal["morning", "afternoon", "evening", "any"]] = None
    selected_time_hhmm: Optional[str] = None
    selected_slot_index: Optional[int] = Field(default=None, ge=0)
    meeting_mode: Optional[Literal["in_person", "online", "either"]] = None
    reason: Optional[str] = None
    shared_event_id: Optional[str] = None
    shared_event_action: Optional[Literal["list", "create", "rsvp", "cancel"]] = None
    rsvp_status: Optional[Literal["going", "interested", "declined"]] = None
    validation_error: Optional[str] = None
    source: Literal["llm", "deterministic", "fallback"] = "llm"


class ConflictItem(BaseModel):
    source: Literal[
        "timetable",
        "google_calendar",
        "holiday",
        "planned_sibling",
        "calendar_unavailable",
        "preference_restriction",
    ]
    title: str
    start_iso: str
    end_iso: str
    calendar_id: Optional[str] = None
    event_id: Optional[str] = None
    course_code: Optional[str] = None
    detail: str = ""


class ContextBundle(BaseModel):
    erp_id: str
    role: str
    timezone: str = "Asia/Kolkata"
    range_start_iso: str
    range_end_iso: str
    cohort: dict[str, Any] = Field(default_factory=dict)
    timetable_slots: list[dict[str, Any]] = Field(default_factory=list)
    timetable_available: bool = True
    timetable_error: Optional[str] = None
    timetable_overrides: list[dict[str, Any]] = Field(default_factory=list)
    synced_event_map: dict[str, str] = Field(default_factory=dict)
    calendar_preferences: dict[str, Any] = Field(default_factory=dict)
    calendar_status: Literal[
        "ok",
        "not_connected",
        "token_expired",
        "vault_error",
        "rate_limited",
        "fetch_failed",
        "partial",
        "skipped",
    ] = "skipped"
    calendar_complete: bool = False
    calendar_linked: bool = False
    has_write_scope: bool = False
    calendars_checked: list[str] = Field(default_factory=list)
    calendar_events: list[dict[str, Any]] = Field(default_factory=list)
    calendar_warnings: list[str] = Field(default_factory=list)
    holidays: list[str] = Field(default_factory=list)
    context_fingerprint: str = ""
    scheduling_preferences: Optional[SchedulingPreferences] = None
    automation_policy: Optional[AutomationPolicy] = None
    active_goals: list[SchedulingGoal] = Field(default_factory=list)
    deadlines: list[DeadlineSourceItem] = Field(default_factory=list)


class SlotSearchRequest(BaseModel):
    range_start_iso: str
    range_end_iso: str
    duration_minutes: int = Field(..., ge=5, le=720)
    min_duration_minutes: Optional[int] = Field(default=None, ge=5, le=720)
    max_duration_minutes: Optional[int] = Field(default=None, ge=5, le=720)
    preferred_window_start: Optional[str] = None
    preferred_window_end: Optional[str] = None
    buffer_minutes: int = Field(default=0, ge=0, le=180)
    work_start: str = "07:00"
    work_end: str = "22:00"
    step_minutes: int = Field(default=30, ge=5, le=120)
    max_options: int = Field(default=10, ge=1, le=50)
    require_complete_calendar: bool = False
    avoid_weekends: bool = False
    preferred_days: Optional[list[DayOfWeek]] = None
    preferred_windows: list[TimeWindow] = Field(default_factory=list)
    blocked_windows: list[BlockedWindow] = Field(default_factory=list)
    morning_evening_bias: MorningEveningBias = "balanced"
    min_break_minutes: int = Field(default=0, ge=0, le=180)
    max_daily_study_minutes: Optional[int] = Field(default=None, ge=15, le=720)
    max_sessions_per_day: Optional[int] = Field(default=None, ge=1, le=12)
    avoid_late_night: bool = False
    late_night_cutoff_hour: int = Field(default=22, ge=0, le=23)
    lecture_buffer_minutes: int = Field(default=0, ge=0, le=120)
    ignore_saved_preferences: bool = False
    existing_study_load_by_date: dict[str, tuple[int, int]] = Field(default_factory=dict)


class FreeSlotOption(BaseModel):
    slot_id: str
    date: str
    start_iso: str
    end_iso: str
    duration_minutes: int
    score: float
    reason: str
    preferred_window_match: bool = False
    buffer_ok: bool = True
    conflicts_checked_complete: bool = False
    explanation: Optional[ExplanationMetadata] = None
    score_breakdown: dict[str, float] = Field(default_factory=dict)
    matched_constraints: list[str] = Field(default_factory=list)
    unmet_constraints: list[str] = Field(default_factory=list)


class SlotDiscoveryResult(BaseModel):
    options: list[FreeSlotOption] = Field(default_factory=list)
    conflicts_found: list[ConflictItem] = Field(default_factory=list)
    calendar_complete: bool = False
    warnings: list[str] = Field(default_factory=list)
    searched_range: dict[str, str] = Field(default_factory=dict)


class PlannedAction(BaseModel):
    action_id: str
    action_type: ActionType
    tool_name: str
    description: str
    input_params: dict[str, Any] = Field(default_factory=dict)
    expected_result: str
    preconditions: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    changes_external_state: bool = False
    requires_confirmation: bool = False
    reversible: bool = True
    verification_method: Literal[
        "google_event_get",
        "google_event_absent",
        "effective_timetable_check",
        "sync_map_check",
        "booking_record_check",
        "shared_event_check",
        "none",
    ] = "none"
    status: PlanStatus = PlanStatus.PENDING
    preview_detail: Optional[dict[str, Any]] = None


class BookingDraft(BaseModel):
    """Structured multi-turn Phase 4 booking/meeting draft carried on ActionPlan."""

    model_config = ConfigDict(extra="ignore")

    booking_type: Literal["faculty_appointment", "group_meeting", "shared_event"] = "faculty_appointment"
    booking_id: Optional[str] = None
    booking_revision: Optional[int] = None
    host_erp_id: Optional[str] = None
    host_name: Optional[str] = None
    faculty_name: Optional[str] = None
    participant_erp_ids: list[str] = Field(default_factory=list)
    optional_erp_ids: list[str] = Field(default_factory=list)
    participants: list[dict[str, Any]] = Field(default_factory=list)
    title: Optional[str] = None
    start_at: Optional[str] = None
    end_at: Optional[str] = None
    duration_minutes: int = 30
    location: Optional[str] = None
    meeting_link: Optional[str] = None
    meeting_mode: Literal["in_person", "online", "either"] = "either"
    create_meet_link: bool = True
    availability_summary: Optional[dict[str, Any]] = None
    slot_filter_day: Optional[str] = None
    slot_filter_period: Optional[str] = None


class ActionPlan(BaseModel):
    task_id: str
    erp_id: str
    user_role: str
    intent: CalendarIntentType
    objective: str
    date_range_start: str
    date_range_end: str
    required_data_sources: list[str] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    planned_actions: list[PlannedAction] = Field(default_factory=list)
    action_dependencies: dict[str, list[str]] = Field(default_factory=dict)
    conflict_check_required: bool = True
    conflict_check_passed: bool = False
    conflicts: list[ConflictItem] = Field(default_factory=list)
    clarification_needed: bool = False
    clarification_question: Optional[str] = None
    confirmation_required: bool = False
    status: PlanStatus = PlanStatus.PENDING
    verification_requirements: list[str] = Field(default_factory=list)
    failure_recovery_strategy: str = "stop_on_critical_and_report_partial"
    revision: int = 1
    plan_hash: str = ""
    context_fingerprint: str = ""
    alternatives: list[FreeSlotOption] = Field(default_factory=list)
    affected_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    goal_id: Optional[str] = None
    goal_revision: Optional[int] = None
    automation_level: Optional[int] = None
    explanation: Optional[ExplanationMetadata] = None
    recommendations: list[OptimizationFinding] = Field(default_factory=list)
    booking_draft: Optional[BookingDraft] = None

    def to_preview_payload(self) -> dict[str, Any]:
        """Build the structured Feature H plan-preview payload for SSE/UI rendering."""
        plan_items: list[dict[str, Any]] = []
        for action in self.planned_actions:
            if action.preview_detail:
                plan_items.append({"action_id": action.action_id, "status": action.status.value, **action.preview_detail})
        clarification = (
            {
                "missing_fields": [],
                "prompt": str(
                    self.clarification_question
                    or "Please provide the missing details so I can finalize the plan."
                ),
            }
            if (self.clarification_needed or self.clarification_question)
            else None
        )
        payload: dict[str, Any] = {
            "type": "calendar_plan",
            "task_id": self.task_id,
            "plan_revision": self.revision,
            "plan_hash": self.plan_hash,
            "status": self.status.value,
            "objective": self.objective,
            "affected_count": self.affected_count,
            "confirmation_required": self.confirmation_required,
            "clarification_needed": self.clarification_needed,
            "clarification": clarification,
            "conflict_check_passed": self.conflict_check_passed,
            "conflicts": [c.model_dump() for c in self.conflicts],
            "plan_items": plan_items,
            "alternatives": [alt.model_dump() for alt in self.alternatives],
            "warnings": list(self.warnings),
            "goal_id": self.goal_id,
            "goal_revision": self.goal_revision,
            "automation_level": self.automation_level,
            "explanation": self.explanation.model_dump() if self.explanation else None,
            "recommendations": [r.model_dump() for r in self.recommendations],
        }
        if self.booking_draft is not None:
            bd = self.booking_draft
            payload.update(
                {
                    "booking_id": bd.booking_id,
                    "booking_revision": bd.booking_revision,
                    "booking_type": bd.booking_type,
                    "faculty_name": bd.faculty_name or bd.host_name,
                    "host_erp_id": bd.host_erp_id,
                    "participants": list(bd.participants),
                    "location": bd.location,
                    "meeting_link": bd.meeting_link,
                    "availability_summary": bd.availability_summary,
                    "booking_draft": bd.model_dump(),
                }
            )
        return payload


class TaskRecord(BaseModel):
    task_id: str
    erp_id: str
    thread_id: Optional[str] = None
    intent: CalendarIntentType
    objective: str
    status: PlanStatus
    current_revision: int = 1
    plan_hash: str
    current_plan: ActionPlan
    previous_plan: Optional[ActionPlan] = None
    execution_results: list[dict[str, Any]] = Field(default_factory=list)
    confirmation_status: Literal["NOT_REQUIRED", "PENDING", "CONFIRMED", "CANCELLED", "EXPIRED"] = "NOT_REQUIRED"
    confirmed_revision: Optional[int] = None
    confirmed_plan_hash: Optional[str] = None
    confirmed_at: Optional[str] = None
    context_fingerprint: str = ""
    relevant_event_ids: list[str] = Field(default_factory=list)
    event_refs: list[dict[str, Any]] = Field(default_factory=list)
    pending_actions: list[str] = Field(default_factory=list)
    last_verified_at: Optional[str] = None
    expires_at: str
    created_at: str
    updated_at: str


class VerificationOutcome(BaseModel):
    action_id: str
    verified: bool
    status: Literal["verified", "mismatch", "unverified", "skipped", "failed"]
    authoritative_source: str
    observed_state: dict[str, Any] = Field(default_factory=dict)
    discrepancies: list[str] = Field(default_factory=list)
    checked_at: str


class ActionExecutionOutcome(BaseModel):
    action_id: str
    action_type: ActionType
    status: PlanStatus
    idempotency_key: str
    calendar_id: Optional[str] = None
    google_event_id: Optional[str] = None
    etag: Optional[str] = None
    result: dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None
    verification: Optional[VerificationOutcome] = None


class PlanExecutionResult(BaseModel):
    task_id: str
    revision: int
    plan_hash: str
    overall_status: PlanStatus
    action_outcomes: list[ActionExecutionOutcome] = Field(default_factory=list)
    completed_count: int = 0
    failed_count: int = 0
    skipped_count: int = 0
    verified_count: int = 0
    summary: str
    warnings: list[str] = Field(default_factory=list)
    event_refs: list[dict[str, Any]] = Field(default_factory=list)


class CalendarStatusEvent(BaseModel):
    type: Literal["calendar-status"] = "calendar-status"
    phase: CalendarPhaseState
    label: str
    task_id: Optional[str] = None
    plan_revision: Optional[int] = None
