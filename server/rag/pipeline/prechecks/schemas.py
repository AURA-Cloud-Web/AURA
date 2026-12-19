"""Data contracts for AURA Node 4 deterministic pre-checks."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class PreCheckStatus(str, Enum):
    OK = "ok"
    BLOCKED = "blocked"
    CLARIFICATION = "clarification"
    DEGRADED = "degraded"


class RouteHint(str, Enum):
    PUBLIC_CANDIDATE = "public_candidate"
    PERSONAL_READ = "personal_read"
    TIMETABLE_READ = "timetable_read"
    CALENDAR_ACTION = "calendar_action"
    PENDING_ACTION = "pending_action"
    CAMPUS_PULSE = "campus_pulse"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class PrivacyStatus(str, Enum):
    CLEAR = "clear"
    RESTRICTED = "restricted"
    REVIEW = "review"


class TargetScope(str, Enum):
    SELF = "self"
    OTHER = "other"
    PUBLIC = "public"
    UNKNOWN = "unknown"


class PendingTaskStatus(str, Enum):
    NONE = "none"
    VALID = "valid"
    INVALID = "invalid"


@dataclass(frozen=True)
class ActionCandidate:
    action: str
    target: str
    polarity: str
    evidence: str
    conditions: tuple[str, ...] = ()
    restrictions: tuple[str, ...] = ()
    start: int = 0
    end: int = 0


@dataclass(frozen=True)
class PendingTaskRef:
    task_id: str
    status: str
    revision: int
    plan_hash: str
    expires_at: str


@dataclass(frozen=True)
class PreCheckResult:
    status: PreCheckStatus = PreCheckStatus.OK
    route_hint: RouteHint = RouteHint.UNKNOWN
    action_candidates: tuple[ActionCandidate, ...] = ()
    prohibited_actions: tuple[ActionCandidate, ...] = ()
    privacy_status: PrivacyStatus = PrivacyStatus.CLEAR
    target_scope: TargetScope = TargetScope.UNKNOWN
    pending_task_status: PendingTaskStatus = PendingTaskStatus.NONE
    pending_task_ref: PendingTaskRef | None = None
    requires_authorization: bool = False
    requires_confirmation: bool = False
    requires_semantic_resolution: bool = False
    requires_clarification: bool = False
    missing_fields: tuple[str, ...] = ()
    reason_codes: tuple[str, ...] = ()
    matched_rule_ids: tuple[str, ...] = ()
    degraded: bool = False
    llm_calls: int = 0
    version: str = "2.2"


@dataclass(frozen=True)
class PreCheckRequest:
    query: str
    processed_query: Any = None
    identity: Any = None
    thread_id: str | None = None
    pending_task: Any = None  # Must come from the server-side task store.
    privacy_blocked: bool = False
    privacy_review: bool = False
    campus_pulse_candidate: bool = False
    pending_action_turn: bool = False
    safety_blocked: bool = False
    privacy_check_failed: bool = False
    pending_task_store_failed: bool = False
    now: Any = None
    expected_task_id: str | None = None
    expected_task_revision: int | None = None
    expected_task_hash: str | None = None
