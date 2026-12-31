"""Pydantic v2 schemas for Phase 4 multi-user coordination, bookings, rules, events, and notifications."""

from __future__ import annotations

import datetime
import re
from enum import Enum
from typing import Any, Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .goal_schemas import DayOfWeek, _normalize_days, _validate_hhmm, _validate_iso_date, _validate_iso_datetime

_DEFAULT_TZ = "Asia/Kolkata"
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _validate_tz(value: str) -> str:
    cleaned = str(value or "").strip() or _DEFAULT_TZ
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        raise ValueError(f"Unknown timezone: {value!r}") from exc
    return cleaned


class BookingStatus(str, Enum):
    PROPOSED = "PROPOSED"
    PENDING_CONFIRMATION = "PENDING_CONFIRMATION"
    CONFIRMING = "CONFIRMING"
    CONFIRMED = "CONFIRMED"
    RESCHEDULED = "RESCHEDULED"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"


class BookingType(str, Enum):
    FACULTY_APPOINTMENT = "faculty_appointment"
    OFFICE_HOURS = "office_hours"
    GROUP_MEETING = "group_meeting"
    ADVISING = "advising"


class ParticipantRole(str, Enum):
    ORGANIZER = "organizer"
    HOST = "host"
    REQUIRED = "required"
    OPTIONAL = "optional"


class ParticipantRSVP(str, Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    TENTATIVE = "tentative"
    CANCELLED = "cancelled"


RuleKind = Literal["recurring_office_hours", "one_time_available", "unavailable_block"]
MeetingMode = Literal["in_person", "online", "either"]
SharedEventType = Literal[
    "seminar",
    "club_meeting",
    "project_meeting",
    "office_hours",
    "academic_event",
    "student_group",
    "workshop",
    "committee_meeting",
]
SharedEventVisibility = Literal["university", "department", "cohort", "invite_only"]
SharedEventRSVPStatus = Literal["going", "interested", "declined"]
NotificationDeliveryStatus = Literal["PENDING", "DELIVERED", "RETRYING", "FAILED", "IN_APP_ONLY"]


class FacultyAvailabilityRule(BaseModel):
    model_config = ConfigDict(extra="ignore")

    rule_id: str = ""
    faculty_erp_id: str = Field(..., min_length=1, max_length=128)
    rule_kind: RuleKind = "recurring_office_hours"
    day_of_week: Optional[int] = Field(default=None, ge=0, le=6)
    specific_date: Optional[str] = None
    start_time: str
    end_time: str
    timezone: str = _DEFAULT_TZ
    location: Optional[str] = Field(default=None, max_length=256)
    meeting_mode: MeetingMode = "either"
    slot_duration_minutes: int = Field(default=30, ge=10, le=240)
    min_notice_minutes: Optional[int] = Field(default=None, ge=0, le=43200)
    max_horizon_days: Optional[int] = Field(default=None, ge=1, le=365)
    buffer_minutes: Optional[int] = Field(default=None, ge=0, le=120)
    auto_confirm_office_hours: bool = False
    effective_from: Optional[str] = None
    effective_until: Optional[str] = None
    note: Optional[str] = Field(default=None, max_length=500)
    is_active: bool = True
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    @field_validator("faculty_erp_id")
    @classmethod
    def _strip_faculty_id(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("faculty_erp_id must not be empty.")
        return cleaned

    @field_validator("start_time", "end_time")
    @classmethod
    def _check_time(cls, v: str, info: Any) -> str:
        return _validate_hhmm(v, info.field_name)

    @field_validator("specific_date", "effective_from", "effective_until")
    @classmethod
    def _check_dates(cls, v: Optional[str], info: Any) -> Optional[str]:
        return _validate_iso_date(v, info.field_name)

    @field_validator("timezone")
    @classmethod
    def _check_tz(cls, v: str) -> str:
        return _validate_tz(v)

    @model_validator(mode="after")
    def _validate_rule_consistency(self) -> FacultyAvailabilityRule:
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be strictly before end_time.")
        if self.rule_kind == "recurring_office_hours" and self.day_of_week is None:
            raise ValueError("recurring_office_hours requires day_of_week (0=Mon..6=Sun).")
        if self.rule_kind == "one_time_available" and not self.specific_date:
            raise ValueError("one_time_available requires specific_date (YYYY-MM-DD).")
        if self.rule_kind == "unavailable_block" and self.day_of_week is None and not self.specific_date:
            raise ValueError("unavailable_block requires either specific_date or day_of_week.")
        if self.effective_from and self.effective_until and self.effective_from > self.effective_until:
            raise ValueError("effective_from cannot be after effective_until.")
        return self


class AvailabilityRuleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_id: Optional[str] = Field(default=None, max_length=128)
    rule_kind: RuleKind = "recurring_office_hours"
    day_of_week: Optional[int] = Field(default=None, ge=0, le=6)
    specific_date: Optional[str] = None
    start_time: str
    end_time: str
    timezone: str = _DEFAULT_TZ
    location: Optional[str] = Field(default=None, max_length=256)
    meeting_mode: MeetingMode = "either"
    slot_duration_minutes: int = Field(default=30, ge=10, le=240)
    min_notice_minutes: Optional[int] = Field(default=None, ge=0, le=43200)
    max_horizon_days: Optional[int] = Field(default=None, ge=1, le=365)
    buffer_minutes: Optional[int] = Field(default=None, ge=0, le=120)
    auto_confirm_office_hours: bool = False
    effective_from: Optional[str] = None
    effective_until: Optional[str] = None
    note: Optional[str] = Field(default=None, max_length=500)
    is_active: bool = True

    @field_validator("start_time", "end_time")
    @classmethod
    def _check_time(cls, v: str, info: Any) -> str:
        return _validate_hhmm(v, info.field_name)

    @field_validator("specific_date", "effective_from", "effective_until")
    @classmethod
    def _check_dates(cls, v: Optional[str], info: Any) -> Optional[str]:
        return _validate_iso_date(v, info.field_name)

    @field_validator("timezone")
    @classmethod
    def _check_tz(cls, v: str) -> str:
        return _validate_tz(v)

    @model_validator(mode="after")
    def _validate_rule_consistency(self) -> AvailabilityRuleUpdate:
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be strictly before end_time.")
        if self.rule_kind == "recurring_office_hours" and self.day_of_week is None:
            raise ValueError("recurring_office_hours requires day_of_week (0=Mon..6=Sun).")
        if self.rule_kind == "one_time_available" and not self.specific_date:
            raise ValueError("one_time_available requires specific_date (YYYY-MM-DD).")
        if self.rule_kind == "unavailable_block" and self.day_of_week is None and not self.specific_date:
            raise ValueError("unavailable_block requires either specific_date or day_of_week.")
        if self.effective_from and self.effective_until and self.effective_from > self.effective_until:
            raise ValueError("effective_from cannot be after effective_until.")
        return self


class BookingPolicy(BaseModel):
    model_config = ConfigDict(extra="ignore")

    policy_scope: str = "university:default"
    scope_type: Literal["university", "department", "faculty"] = "university"
    scope_id: str = "default"
    working_days: list[DayOfWeek] = Field(default_factory=lambda: ["mon", "tue", "wed", "thu", "fri"])
    work_start_hhmm: str = "09:00"
    work_end_hhmm: str = "18:00"
    timezone: str = _DEFAULT_TZ
    min_duration_minutes: int = Field(default=15, ge=5, le=480)
    max_duration_minutes: int = Field(default=120, ge=15, le=480)
    default_duration_minutes: int = Field(default=30, ge=15, le=480)
    slot_step_minutes: int = Field(default=15, ge=5, le=120)
    min_notice_minutes: int = Field(default=60, ge=0, le=43200)
    max_horizon_days: int = Field(default=30, ge=1, le=365)
    buffer_minutes: int = Field(default=10, ge=0, le=120)
    cancellation_cutoff_minutes: int = Field(default=60, ge=0, le=43200)
    require_faculty_approval: bool = True
    auto_confirm_office_hours: bool = False
    allowed_booking_types: list[BookingType] = Field(
        default_factory=lambda: [
            BookingType.FACULTY_APPOINTMENT,
            BookingType.OFFICE_HOURS,
            BookingType.GROUP_MEETING,
            BookingType.ADVISING,
        ]
    )
    allowed_departments: list[str] = Field(default_factory=list)
    updated_by_erp_id: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    @field_validator("working_days", mode="before")
    @classmethod
    def _check_working_days(cls, v: Any) -> list[DayOfWeek]:
        if not isinstance(v, list):
            raise ValueError("working_days must be a list.")
        return _normalize_days(v)

    @field_validator("work_start_hhmm", "work_end_hhmm")
    @classmethod
    def _check_work_time(cls, v: str, info: Any) -> str:
        return _validate_hhmm(v, info.field_name)

    @field_validator("timezone")
    @classmethod
    def _check_tz(cls, v: str) -> str:
        return _validate_tz(v)

    @model_validator(mode="after")
    def _check_bounds(self) -> BookingPolicy:
        if self.work_start_hhmm >= self.work_end_hhmm:
            raise ValueError("work_start_hhmm must be strictly before work_end_hhmm.")
        if self.min_duration_minutes > self.max_duration_minutes:
            raise ValueError("min_duration_minutes cannot exceed max_duration_minutes.")
        if not (self.min_duration_minutes <= self.default_duration_minutes <= self.max_duration_minutes):
            raise ValueError("default_duration_minutes must be within [min_duration_minutes, max_duration_minutes].")
        return self


class BookingPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    working_days: Optional[list[DayOfWeek]] = None
    work_start_hhmm: Optional[str] = None
    work_end_hhmm: Optional[str] = None
    timezone: Optional[str] = None
    min_duration_minutes: Optional[int] = Field(default=None, ge=5, le=480)
    max_duration_minutes: Optional[int] = Field(default=None, ge=15, le=480)
    default_duration_minutes: Optional[int] = Field(default=None, ge=15, le=480)
    slot_step_minutes: Optional[int] = Field(default=None, ge=5, le=120)
    min_notice_minutes: Optional[int] = Field(default=None, ge=0, le=43200)
    max_horizon_days: Optional[int] = Field(default=None, ge=1, le=365)
    buffer_minutes: Optional[int] = Field(default=None, ge=0, le=120)
    cancellation_cutoff_minutes: Optional[int] = Field(default=None, ge=0, le=43200)
    require_faculty_approval: Optional[bool] = None
    auto_confirm_office_hours: Optional[bool] = None
    allowed_booking_types: Optional[list[BookingType]] = None
    allowed_departments: Optional[list[str]] = None

    @field_validator("working_days", mode="before")
    @classmethod
    def _check_working_days(cls, v: Any) -> Optional[list[DayOfWeek]]:
        if v is None:
            return None
        if not isinstance(v, list):
            raise ValueError("working_days must be a list.")
        return _normalize_days(v)

    @field_validator("work_start_hhmm", "work_end_hhmm")
    @classmethod
    def _check_work_time(cls, v: Optional[str], info: Any) -> Optional[str]:
        if v is None:
            return None
        return _validate_hhmm(v, info.field_name)

    @field_validator("timezone")
    @classmethod
    def _check_tz(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return _validate_tz(v)


class DirectoryParticipant(BaseModel):
    model_config = ConfigDict(extra="ignore")

    erp_id: str = Field(..., min_length=1, max_length=128)
    role: Literal["student", "faculty", "admin"]
    display_name: str = Field(..., min_length=1, max_length=200)
    email: Optional[str] = Field(default=None, max_length=320)
    department: Optional[str] = Field(default=None, max_length=128)
    faculty_initials: Optional[str] = Field(default=None, max_length=32)
    courses_taught: list[str] = Field(default_factory=list)
    relationship_tags: list[str] = Field(default_factory=list)
    calendar_linked: bool = False
    has_write_scope: bool = False
    has_office_hours: bool = False


class BookingParticipantInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    participant_erp_id: str = Field(..., min_length=1, max_length=128)
    participant_role: ParticipantRole = ParticipantRole.REQUIRED
    is_required: bool = True

    @field_validator("participant_erp_id")
    @classmethod
    def _strip_pid(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("participant_erp_id must not be blank.")
        return cleaned


class BookingParticipantRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    booking_id: str
    participant_erp_id: str
    participant_email: Optional[str] = None
    display_name: Optional[str] = None
    participant_role: ParticipantRole
    is_required: bool = True
    rsvp_status: ParticipantRSVP = ParticipantRSVP.PENDING
    start_at: str
    end_at: str
    active_status: BookingStatus
    responded_at: Optional[str] = None


class AppointmentRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    booking_id: str
    booking_type: BookingType
    organizer_erp_id: str
    host_erp_id: Optional[str] = None
    title: str
    description: Optional[str] = None
    location: Optional[str] = None
    meeting_link: Optional[str] = None
    create_meet_link: bool = False
    start_at: str
    end_at: str
    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        return _validate_tz(value)

    timezone: str = _DEFAULT_TZ
    status: BookingStatus = BookingStatus.PROPOSED
    revision: int = Field(default=1, ge=1)
    idempotency_key: Optional[str] = None
    task_id: Optional[str] = None
    google_calendar_id: Optional[str] = None
    google_event_id: Optional[str] = None
    google_etag: Optional[str] = None
    calendar_write_owner_erp_id: Optional[str] = None
    verification_status: Literal["unverified", "verified", "mismatch", "failed", "local_only"] = "unverified"
    last_verified_at: Optional[str] = None
    expires_at: Optional[str] = None
    cancelled_at: Optional[str] = None
    cancellation_reason: Optional[str] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    participants: list[BookingParticipantRecord] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class OpaqueBusySpan(BaseModel):
    """Strict privacy-preserving busy interval (zero private event titles/descriptions)."""

    model_config = ConfigDict(extra="forbid")

    start_utc: str
    end_utc: str
    availability_state: Literal["busy", "tentative"] = "busy"


class ParticipantAvailability(BaseModel):
    model_config = ConfigDict(extra="ignore")

    erp_id: str
    role: Literal["student", "faculty", "admin"]
    timezone: str = _DEFAULT_TZ
    calendar_source_status: str = "not_connected"
    completeness: Literal["complete", "partial", "calendar_unlinked", "unavailable"] = "calendar_unlinked"
    timetable_available: bool = True
    office_hours_configured: bool = False
    busy_spans: list[OpaqueBusySpan] = Field(default_factory=list)
    allowed_windows: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class GroupSlotCandidate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    slot_index: int = Field(default=0, ge=0)
    date: str
    start_iso: str
    end_iso: str
    start_time: str
    end_time: str
    duration_minutes: int = Field(..., ge=5)
    timezone: str = _DEFAULT_TZ
    score: float
    all_required_available: bool = True
    available_participant_count: int = Field(default=0, ge=0)
    total_participant_count: int = Field(default=0, ge=0)
    available_required_count: int = Field(default=0, ge=0)
    total_required_count: int = Field(default=0, ge=0)
    available_optional_count: int = Field(default=0, ge=0)
    total_optional_count: int = Field(default=0, ge=0)
    unavailable_participants: list[str] = Field(default_factory=list)
    participant_states: dict[str, Literal["free", "busy", "tentative", "unknown"]] = Field(default_factory=dict)
    office_hours_aligned: bool = False
    working_hours_aligned: bool = True
    reason_codes: list[str] = Field(default_factory=list)
    explanation: str = ""
    location: Optional[str] = None
    meeting_mode: Optional[str] = None


class SharedEventRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    event_id: str
    title: str = Field(..., min_length=1, max_length=250)
    description: Optional[str] = Field(default=None, max_length=2000)
    event_type: SharedEventType = "seminar"
    visibility_scope: SharedEventVisibility = "university"
    department: Optional[str] = Field(default=None, max_length=128)
    target_year: Optional[int] = Field(default=None, ge=1, le=6)
    target_sem: Optional[int] = Field(default=None, ge=1, le=12)
    target_sec: Optional[str] = Field(default=None, max_length=16)
    organizer_erp_id: str
    organizer_name: Optional[str] = None
    location: Optional[str] = Field(default=None, max_length=256)
    meeting_link: Optional[str] = Field(default=None, max_length=1024)
    start_at: str
    end_at: str
    timezone: str = _DEFAULT_TZ
    max_participants: Optional[int] = Field(default=None, ge=1, le=5000)
    status: Literal["ACTIVE", "UPDATED", "CANCELLED"] = "ACTIVE"
    google_event_id: Optional[str] = None
    going_count: int = Field(default=0, ge=0)
    interested_count: int = Field(default=0, ge=0)
    my_rsvp: Optional[SharedEventRSVPStatus] = None
    conflict_detected: bool = False
    conflict_summary: Optional[str] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    @field_validator("start_at", "end_at")
    @classmethod
    def _check_dt(cls, v: str, info: Any) -> str:
        return _validate_iso_datetime(v, info.field_name)  # type: ignore[return-value]

    @field_validator("timezone")
    @classmethod
    def _check_tz(cls, v: str) -> str:
        return _validate_tz(v)

    @model_validator(mode="after")
    def _check_order(self) -> SharedEventRecord:
        s_dt = datetime.datetime.fromisoformat(self.start_at.replace("Z", "+00:00"))
        e_dt = datetime.datetime.fromisoformat(self.end_at.replace("Z", "+00:00"))
        if e_dt <= s_dt:
            raise ValueError("end_at must be strictly after start_at.")
        return self


class SharedEventRSVP(BaseModel):
    model_config = ConfigDict(extra="ignore")

    event_id: str
    erp_id: str
    rsvp_status: SharedEventRSVPStatus = "going"
    google_event_id: Optional[str] = None
    updated_at: Optional[str] = None


class UnifiedNotificationRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    notification_id: str
    erp_id: str
    booking_id: Optional[str] = None
    goal_id: Optional[str] = None
    shared_event_id: Optional[str] = None
    kind: str
    severity: Literal["info", "warning", "critical", "success"] = "info"
    title: str = Field(..., min_length=1)
    body: str = Field(..., min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str
    delivery_status: NotificationDeliveryStatus = "PENDING"
    attempt: int = Field(default=0, ge=0)
    next_retry_at: Optional[str] = None
    last_error: Optional[str] = None
    read_at: Optional[str] = None
    pushed_at: Optional[str] = None
    verified_at: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
