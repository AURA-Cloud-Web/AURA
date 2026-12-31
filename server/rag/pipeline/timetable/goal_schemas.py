"""Pydantic v2 schemas for Phase 3 calendar preferences, goals, explanations, and monitoring."""

from __future__ import annotations

import datetime
import logging
import re
from enum import Enum, IntEnum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

logger = logging.getLogger("aura.timetable.goal_schemas")

DayOfWeek = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MorningEveningBias = Literal["morning", "afternoon", "evening", "balanced"]

# One goal covers at most about one semester with its exams.
MAX_GOAL_DAYS = 200

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_VALID_DAYS: tuple[DayOfWeek, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _validate_hhmm(value: str, field_name: str) -> str:
    cleaned = str(value).strip()
    if not _HHMM_RE.match(cleaned):
        raise ValueError(f"{field_name} must be in HH:MM 24-hour format.")
    return cleaned


def _validate_iso_date(value: Optional[str], field_name: str) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not _DATE_RE.match(cleaned):
        raise ValueError(f"{field_name} must be in YYYY-MM-DD format.")
    try:
        datetime.date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"{field_name} is not a valid calendar date.") from exc
    return cleaned


def _validate_iso_datetime(value: Optional[str], field_name: str) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        raise ValueError(f"{field_name} must not be empty.")
    try:
        dt = datetime.datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a valid ISO-8601 datetime.") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.isoformat()


def _validate_deadline(value: Optional[str], field_name: str) -> Optional[str]:
    cleaned = _validate_iso_datetime(value, field_name)
    if cleaned is not None:
        latest = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=MAX_GOAL_DAYS)
        if datetime.datetime.fromisoformat(cleaned) > latest:
            raise ValueError(f"The deadline can be at most {MAX_GOAL_DAYS} days away.")
    return cleaned


def accepted_by(model: type[BaseModel], base: dict[str, Any], values: dict[str, Any]) -> tuple[BaseModel, dict[str, Any]]:
    """Validate `base` with `values` on top. Leave out each value that the model refuses."""
    values = dict(values)
    while True:
        try:
            return model.model_validate({**base, **values}), values
        except ValidationError as exc:
            refused = {error["loc"][0] for error in exc.errors() if error["loc"]} & values.keys()
            # A rule about several values together names none of them.
            refused = refused or set(values)
            if not refused:
                raise
            logger.warning("Ignored calendar settings with unusable values: %s", ", ".join(sorted(map(str, refused))))
            values = {name: value for name, value in values.items() if name not in refused}


def _normalize_days(days: list[Any]) -> list[DayOfWeek]:
    out: list[DayOfWeek] = []
    seen: set[str] = set()
    for item in days:
        d = str(item).strip().lower()
        if d not in _VALID_DAYS:
            raise ValueError(f"Invalid day of week: {item!r}")
        if d not in seen:
            seen.add(d)
            out.append(d)  # type: ignore[arg-type]
    if not out:
        raise ValueError("preferred_days must contain at least one day.")
    return out


class AutomationLevel(IntEnum):
    SUGGEST_ONLY = 0
    CONFIRM_EVERY_CHANGE = 1
    LIMITED_APPROVED_AUTOMATION = 2
    ADVANCED_AUTOMATION = 3


class GoalStatus(str, Enum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"
    BLOCKED = "BLOCKED"


class TimeWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: str
    end: str

    @field_validator("start")
    @classmethod
    def _check_start(cls, v: str) -> str:
        return _validate_hhmm(v, "start")

    @field_validator("end")
    @classmethod
    def _check_end(cls, v: str) -> str:
        return _validate_hhmm(v, "end")

    @model_validator(mode="after")
    def _check_order(self) -> TimeWindow:
        if self.start >= self.end:
            raise ValueError("start must be strictly before end.")
        return self


class BlockedWindow(TimeWindow):
    day: Optional[DayOfWeek] = None
    date: Optional[str] = None
    reason: Optional[str] = Field(default=None, max_length=200)

    @field_validator("date")
    @classmethod
    def _check_date(cls, v: Optional[str]) -> Optional[str]:
        return _validate_iso_date(v, "date")


class SchedulingPreferences(BaseModel):
    model_config = ConfigDict(extra="ignore")

    erp_id: str = Field(..., min_length=1, max_length=128)
    preferred_days: list[DayOfWeek] = Field(
        default_factory=lambda: ["mon", "tue", "wed", "thu", "fri", "sat"]
    )
    preferred_windows: list[TimeWindow] = Field(default_factory=list, max_length=14)
    morning_evening_bias: MorningEveningBias = "balanced"
    min_break_minutes: int = Field(default=15, ge=0, le=180)
    max_daily_study_minutes: int = Field(default=240, ge=15, le=720)
    preferred_session_minutes: int = Field(default=60, ge=15, le=360)
    max_sessions_per_day: int = Field(default=3, ge=1, le=12)
    avoid_late_night: bool = True
    late_night_cutoff_hour: int = Field(default=22, ge=0, le=23)
    lecture_buffer_minutes: int = Field(default=15, ge=0, le=120)
    exam_priority_weight: float = Field(default=1.5, ge=0.5, le=5.0)
    blocked_windows: list[BlockedWindow] = Field(default_factory=list, max_length=28)
    learned_overrides_json: dict[str, Any] = Field(default_factory=dict)
    automation_level: AutomationLevel = AutomationLevel.SUGGEST_ONLY
    automation_disabled: bool = False
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    @field_validator("erp_id")
    @classmethod
    def _strip_erp_id(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("erp_id must not be blank.")
        return cleaned

    @field_validator("preferred_days", mode="before")
    @classmethod
    def _check_days(cls, v: Any) -> list[DayOfWeek]:
        if not isinstance(v, list):
            raise ValueError("preferred_days must be a list.")
        return _normalize_days(v)

    @model_validator(mode="after")
    def _check_session_vs_daily(self) -> SchedulingPreferences:
        if self.preferred_session_minutes > self.max_daily_study_minutes:
            raise ValueError(
                "preferred_session_minutes cannot exceed max_daily_study_minutes."
            )
        return self


class SchedulingPreferencesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preferred_days: Optional[list[DayOfWeek]] = None
    preferred_windows: Optional[list[TimeWindow]] = Field(default=None, max_length=14)
    morning_evening_bias: Optional[MorningEveningBias] = None
    min_break_minutes: Optional[int] = Field(default=None, ge=0, le=180)
    max_daily_study_minutes: Optional[int] = Field(default=None, ge=15, le=720)
    preferred_session_minutes: Optional[int] = Field(default=None, ge=15, le=360)
    max_sessions_per_day: Optional[int] = Field(default=None, ge=1, le=12)
    avoid_late_night: Optional[bool] = None
    late_night_cutoff_hour: Optional[int] = Field(default=None, ge=0, le=23)
    lecture_buffer_minutes: Optional[int] = Field(default=None, ge=0, le=120)
    exam_priority_weight: Optional[float] = Field(default=None, ge=0.5, le=5.0)
    blocked_windows: Optional[list[BlockedWindow]] = Field(default=None, max_length=28)

    @field_validator("preferred_days", mode="before")
    @classmethod
    def _check_days(cls, v: Any) -> Optional[list[DayOfWeek]]:
        if v is None:
            return None
        if not isinstance(v, list):
            raise ValueError("preferred_days must be a list.")
        return _normalize_days(v)

    @model_validator(mode="after")
    def _check_session_vs_daily(self) -> SchedulingPreferencesUpdate:
        if (
            self.preferred_session_minutes is not None
            and self.max_daily_study_minutes is not None
            and self.preferred_session_minutes > self.max_daily_study_minutes
        ):
            raise ValueError(
                "preferred_session_minutes cannot exceed max_daily_study_minutes."
            )
        return self


class PreferenceOverrideSuggestion(BaseModel):
    model_config = ConfigDict(extra="ignore")

    field: str = Field(..., min_length=1)
    suggested_value: Any
    current_value: Any = None
    observation_count: int = Field(..., ge=1)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    reason: str = Field(..., min_length=1)
    requires_confirmation: bool = True


class AutomationPolicy(BaseModel):
    model_config = ConfigDict(extra="ignore")

    erp_id: str = Field(..., min_length=1)
    automation_level: AutomationLevel = AutomationLevel.SUGGEST_ONLY
    automation_disabled: bool = False
    effective_level: AutomationLevel = AutomationLevel.SUGGEST_ONLY
    advanced_automation_allowed: bool = False
    updated_at: Optional[str] = None


class GoalConstraints(BaseModel):
    """What a student may set for the sessions of one goal."""

    model_config = ConfigDict(extra="forbid")

    session_minutes: Optional[int] = Field(default=None, ge=15, le=360)
    preferred_session_minutes: Optional[int] = Field(default=None, ge=15, le=360)
    step_minutes: Optional[int] = Field(default=None, ge=5, le=120)
    buffer_minutes: Optional[int] = Field(default=None, ge=0, le=180)
    work_start: Optional[str] = None
    work_end: Optional[str] = None
    avoid_weekends: Optional[bool] = None
    preferred_days: Optional[list[DayOfWeek]] = Field(default=None, max_length=7)
    preferred_windows: Optional[list[TimeWindow]] = Field(default=None, max_length=14)
    blocked_windows: Optional[list[BlockedWindow]] = Field(default=None, max_length=28)
    morning_evening_bias: Optional[MorningEveningBias] = None
    min_break_minutes: Optional[int] = Field(default=None, ge=0, le=180)
    max_daily_study_minutes: Optional[int] = Field(default=None, ge=15, le=720)
    max_sessions_per_day: Optional[int] = Field(default=None, ge=1, le=12)
    avoid_late_night: Optional[bool] = None
    late_night_cutoff_hour: Optional[int] = Field(default=None, ge=0, le=23)
    lecture_buffer_minutes: Optional[int] = Field(default=None, ge=0, le=120)

    @field_validator("work_start", "work_end")
    @classmethod
    def _check_work_time(cls, v: Optional[str], info: Any) -> Optional[str]:
        return None if v is None else _validate_hhmm(v, info.field_name)

    @model_validator(mode="after")
    def _check_work_hours(self) -> GoalConstraints:
        if (self.work_start or "07:00") >= (self.work_end or "22:00"):
            raise ValueError("work_start must be before work_end.")
        return self


def _validate_constraints(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    return GoalConstraints.model_validate(value).model_dump(mode="json", exclude_none=True)


def stored_constraints(value: Any) -> dict[str, Any]:
    """Read the settings of a saved goal. A value that is no longer allowed is left out."""
    if not isinstance(value, dict):
        return {}
    settings, _ = accepted_by(GoalConstraints, {}, value)
    return settings.model_dump(mode="json", exclude_none=True)


class CreateGoalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=1000)
    goal_type: str = Field(default="study", min_length=1, max_length=50)
    subject: Optional[str] = Field(default=None, max_length=120)
    start_date: Optional[str] = None
    deadline_at: Optional[str] = None
    target_minutes: int = Field(..., ge=15, le=20000)
    target_sessions: Optional[int] = Field(default=None, ge=1, le=200)
    priority: int = Field(default=3, ge=1, le=5)
    constraints: dict[str, Any] = Field(default_factory=dict)
    automation_level: AutomationLevel = AutomationLevel.SUGGEST_ONLY
    expires_at: Optional[str] = None

    @field_validator("title", "goal_type")
    @classmethod
    def _strip_required(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned

    @field_validator("subject", "description")
    @classmethod
    def _strip_optional(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned or None

    @field_validator("start_date")
    @classmethod
    def _check_start_date(cls, v: Optional[str]) -> Optional[str]:
        return _validate_iso_date(v, "start_date")

    @field_validator("constraints", mode="before")
    @classmethod
    def _check_constraints(cls, v: Any) -> Any:
        return _validate_constraints(v)

    @field_validator("deadline_at")
    @classmethod
    def _check_deadline_at(cls, v: Optional[str]) -> Optional[str]:
        return _validate_deadline(v, "deadline_at")

    @field_validator("expires_at")
    @classmethod
    def _check_expires_at(cls, v: Optional[str]) -> Optional[str]:
        return _validate_iso_datetime(v, "expires_at")

    @model_validator(mode="after")
    def _check_dates(self) -> CreateGoalRequest:
        if self.start_date and self.deadline_at:
            start_dt = datetime.datetime.fromisoformat(f"{self.start_date}T00:00:00+00:00")
            deadline_dt = datetime.datetime.fromisoformat(self.deadline_at)
            if deadline_dt < start_dt:
                raise ValueError("deadline_at cannot be earlier than start_date.")
        return self


class UpdateGoalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=1000)
    subject: Optional[str] = Field(default=None, max_length=120)
    start_date: Optional[str] = None
    deadline_at: Optional[str] = None
    target_minutes: Optional[int] = Field(default=None, ge=15, le=20000)
    target_sessions: Optional[int] = Field(default=None, ge=1, le=200)
    priority: Optional[int] = Field(default=None, ge=1, le=5)
    constraints: Optional[dict[str, Any]] = None
    automation_level: Optional[AutomationLevel] = None
    active_task_id: Optional[str] = Field(default=None, max_length=128)
    context_fingerprint: Optional[str] = Field(default=None, max_length=256)
    event_refs: Optional[list[dict[str, Any]]] = None
    decision_metadata: Optional[dict[str, Any]] = None
    last_evaluated_at: Optional[str] = None
    next_evaluation_at: Optional[str] = None
    last_replan_at: Optional[str] = None
    cooldown_until: Optional[str] = None
    replan_count: Optional[int] = Field(default=None, ge=0)
    expires_at: Optional[str] = None

    @field_validator("title")
    @classmethod
    def _strip_title(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("title must not be blank.")
        return cleaned

    @field_validator("start_date")
    @classmethod
    def _check_start_date(cls, v: Optional[str]) -> Optional[str]:
        return _validate_iso_date(v, "start_date")

    @field_validator("constraints", mode="before")
    @classmethod
    def _check_constraints(cls, v: Any) -> Any:
        return _validate_constraints(v)

    @field_validator("deadline_at")
    @classmethod
    def _check_deadline_at(cls, v: Optional[str]) -> Optional[str]:
        return _validate_deadline(v, "deadline_at")

    @field_validator(
        "last_evaluated_at",
        "next_evaluation_at",
        "last_replan_at",
        "cooldown_until",
        "expires_at",
    )
    @classmethod
    def _check_datetimes(cls, v: Optional[str], info: Any) -> Optional[str]:
        return _validate_iso_datetime(v, info.field_name)


class GoalProgressSummary(BaseModel):
    model_config = ConfigDict(extra="ignore")

    goal_id: str
    title: str = ""
    status: GoalStatus
    target_minutes: int = Field(..., ge=1)
    completed_minutes: int = Field(default=0, ge=0)
    scheduled_minutes: int = Field(default=0, ge=0)
    remaining_minutes: int = Field(default=0, ge=0)
    completion_percent: float = Field(default=0.0, ge=0.0, le=100.0)
    target_sessions: Optional[int] = None


class SchedulingGoal(BaseModel):
    model_config = ConfigDict(extra="ignore")

    goal_id: str
    erp_id: str
    title: str
    description: Optional[str] = None
    goal_type: str = "study"
    subject: Optional[str] = None
    start_date: Optional[str] = None
    deadline_at: Optional[str] = None
    target_minutes: int = Field(..., ge=15)
    target_sessions: Optional[int] = None
    completed_minutes: int = Field(default=0, ge=0)
    scheduled_minutes: int = Field(default=0, ge=0)
    priority: int = Field(default=3, ge=1, le=5)
    constraints: dict[str, Any] = Field(default_factory=dict)
    automation_level: AutomationLevel = AutomationLevel.SUGGEST_ONLY
    status: GoalStatus = GoalStatus.ACTIVE
    active_task_id: Optional[str] = None
    current_revision: int = Field(default=1, ge=1)
    context_fingerprint: Optional[str] = None
    event_refs: list[dict[str, Any]] = Field(default_factory=list)
    decision_metadata: dict[str, Any] = Field(default_factory=dict)
    last_evaluated_at: Optional[str] = None
    next_evaluation_at: Optional[str] = None
    last_replan_at: Optional[str] = None
    cooldown_until: Optional[str] = None
    replan_count: int = Field(default=0, ge=0)
    expires_at: str
    created_at: str
    updated_at: str

    def to_progress_summary(self) -> GoalProgressSummary:
        remaining = max(0, self.target_minutes - self.completed_minutes)
        pct = min(100.0, round((self.completed_minutes / self.target_minutes) * 100.0, 2))
        return GoalProgressSummary(
            goal_id=self.goal_id,
            title=self.title,
            status=self.status,
            target_minutes=self.target_minutes,
            completed_minutes=self.completed_minutes,
            scheduled_minutes=self.scheduled_minutes,
            remaining_minutes=remaining,
            completion_percent=pct,
            target_sessions=self.target_sessions,
        )


class GoalRevisionRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: Optional[int] = None
    goal_id: str
    erp_id: str
    revision: int = Field(..., ge=1)
    trigger_type: str
    status: str
    reason_summary: Optional[str] = None
    decision_metadata: dict[str, Any] = Field(default_factory=dict)
    plan_snapshot: dict[str, Any] = Field(default_factory=dict)
    approval_status: Literal["NOT_REQUIRED", "PENDING", "APPROVED", "REJECTED", "EXPIRED"] = "NOT_REQUIRED"
    approved_at: Optional[str] = None
    created_at: str


class ExplanationMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore")

    summary: str = Field(..., min_length=1)
    reason_codes: list[str] = Field(default_factory=list)
    matched_constraints: list[str] = Field(default_factory=list)
    unmet_constraints: list[str] = Field(default_factory=list)
    score_breakdown: dict[str, float] = Field(default_factory=dict)
    affected_existing_events: list[dict[str, Any]] = Field(default_factory=list)


class OptimizationFinding(BaseModel):
    model_config = ConfigDict(extra="ignore")

    finding_id: str = ""
    finding_type: Literal[
        "overload",
        "back_to_back_fatigue",
        "missed_session",
        "deadline_risk",
        "fragmented_day",
        "conflict",
        "preference_mismatch",
        "other",
    ]
    severity: Literal["info", "warning", "critical"] = "warning"
    title: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    affected_dates: list[str] = Field(default_factory=list)
    goal_id: Optional[str] = None
    suggested_action: Optional[str] = None
    metrics: dict[str, Any] = Field(default_factory=dict)


class OptimizationReport(BaseModel):
    model_config = ConfigDict(extra="ignore")

    erp_id: str
    generated_at: str
    range_start: str
    range_end: str
    findings: list[OptimizationFinding] = Field(default_factory=list)
    summary: str = ""
    overall_health: Literal["healthy", "attention_needed", "at_risk"] = "healthy"


class MonitorJobRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    job_id: str
    goal_id: str
    erp_id: str
    trigger_type: str
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED", "CANCELLED"]
    idempotency_key: str
    attempt: int = Field(default=0, ge=0)
    next_run_at: str
    locked_until: Optional[str] = None
    heartbeat_at: Optional[str] = None
    last_error: Optional[str] = None
    created_at: str
    updated_at: str


class GoalNotificationRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    notification_id: str
    erp_id: str
    goal_id: Optional[str] = None
    kind: str
    severity: Literal["info", "warning", "critical", "success"] = "info"
    title: str = Field(..., min_length=1)
    body: str = Field(..., min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str
    read_at: Optional[str] = None
    pushed_at: Optional[str] = None
    created_at: str


class DeadlineSourceItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    source_id: str = Field(..., min_length=1)
    source_type: Literal["calendar_event", "exam_timetable", "syllabus", "user_goal", "campus_pulse"]
    title: str = Field(..., min_length=1, max_length=200)
    subject: Optional[str] = Field(default=None, max_length=120)
    due_at: str
    estimated_minutes: Optional[int] = Field(default=None, ge=15, le=20000)
    priority: int = Field(default=3, ge=1, le=5)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("due_at")
    @classmethod
    def _check_due_at(cls, v: str) -> str:
        cleaned = str(v).strip()
        if _DATE_RE.match(cleaned):
            return _validate_iso_date(cleaned, "due_at")  # type: ignore[return-value]
        return _validate_iso_datetime(cleaned, "due_at")  # type: ignore[return-value]
