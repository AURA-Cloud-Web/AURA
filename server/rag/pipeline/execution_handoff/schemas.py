"""Immutable, request-scoped descriptors. Resource access is enforced downstream."""

from dataclasses import dataclass, field
from enum import Enum

from pipeline.intent_planning import Domain, Intent
from pipeline.prechecks.schemas import ActionCandidate
from pipeline.understanding.schemas import EvidenceRef

VERSION = "2.2"


class Status(str, Enum):
    READY = "READY_FOR_HANDOFF"
    DEPENDENCY = "WAITING_FOR_DEPENDENCY"
    CONDITION = "WAITING_FOR_CONDITION"
    ALTERNATIVE = "WAITING_FOR_ALTERNATIVE_SELECTION"
    AUTHORIZATION = "REQUIRES_AUTHORIZATION"
    CONFIRMATION = "REQUIRES_CONFIRMATION"
    CLARIFICATION = "REQUIRES_CLARIFICATION"
    DENIED = "DENIED"
    SKIPPED = "SKIPPED"
    INVALID = "INVALID"


class OperationType(str, Enum):
    READ = "read"
    PROPOSAL = "proposal"
    TASK_DECISION = "task_decision"
    RESPONSE = "response"


class Condition(str, Enum):
    SATISFIED = "SATISFIED"
    NOT_SATISFIED = "NOT_SATISFIED"
    UNKNOWN = "UNKNOWN"
    INVALID = "INVALID"


class Prerequisite(str, Enum):
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True)
class RequestScope:
    owner: str | None = field(repr=False)
    thread: str | None = field(repr=False)
    role: str
    effective_role: str
    institution: str | None
    academic_scope: object = field(repr=False)
    policy_version: str
    calendar_enabled: bool
    pulse_enabled: bool


@dataclass(frozen=True)
class RuntimeEvidence:
    """Evidence supplied by the server orchestrator for this exact plan."""

    plan_id: str
    scope: RequestScope
    prerequisites: tuple[tuple[str, Prerequisite], ...] = ()
    conditions: tuple[tuple[str, Condition], ...] = ()
    alternatives: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class TaskBinding:
    task_id: str
    revision: int
    plan_hash: str
    expires_at: str
    decision: str
    idempotency_refs: tuple[str, ...] = field(repr=False)
    arguments: tuple[tuple[str, str | int], ...] = field(default=(), repr=False)

    def card(self):
        return {
            "taskId": self.task_id,
            "planRevision": self.revision,
            "planHash": self.plan_hash,
            "decision": self.decision,
            **dict(self.arguments),
        }


@dataclass(frozen=True)
class OperationHandoff:
    operation_id: str
    source_question_ids: tuple[str, ...]
    source_clause_ids: tuple[str, ...]
    query: str = field(repr=False)
    intent: Intent
    domains: tuple[Domain, ...]
    route: str | None
    operation_type: OperationType
    target_refs: tuple[tuple[str, str], ...] = field(repr=False)
    arguments: tuple[ActionCandidate, ...] = field(repr=False)
    evidence_refs: tuple[EvidenceRef, ...]
    folder_candidates: tuple[str, ...]
    dependency_ids: tuple[str, ...]
    condition_refs: tuple[str, ...]
    conditions: tuple[Condition, ...]
    alternative_group_id: str | None
    constraint_refs: tuple[str, ...]
    requires_authorization: bool
    requires_confirmation: bool
    confirmation: TaskBinding | None
    status: Status
    reason_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExecutionHandoff:
    raw_query: str = field(repr=False)
    plan_id: str
    scope: RequestScope = field(repr=False)
    operations: tuple[OperationHandoff, ...]
    dependency_order: tuple[str, ...]
    prohibited_actions: tuple[ActionCandidate, ...] = field(repr=False)
    global_constraint_refs: tuple[str, ...]
    terminal_status: str | None = None
    reason_codes: tuple[str, ...] = ()
    remaining_llm_calls: int | None = None
    llm_calls: int = 0
    version: str = VERSION

    @property
    def ready_operation_ids(self):
        return tuple(op.operation_id for op in self.operations if op.status is Status.READY)

    @property
    def deferred_operation_ids(self):
        return tuple(
            op.operation_id
            for op in self.operations
            if op.status
            in {
                Status.DEPENDENCY,
                Status.CONDITION,
                Status.ALTERNATIVE,
                Status.CONFIRMATION,
            }
        )

    @property
    def denied_operation_ids(self):
        return tuple(
            op.operation_id for op in self.operations if op.status in {Status.DENIED, Status.AUTHORIZATION}
        )

    @property
    def clarification_operation_ids(self):
        return tuple(
            op.operation_id for op in self.operations if op.status in {Status.INVALID, Status.CLARIFICATION}
        )

    @property
    def requires_clarification(self):
        return bool(self.clarification_operation_ids or self.terminal_status in {"clarification", "invalid"})

    @property
    def degraded(self):
        return self.terminal_status in {"degraded", "invalid"}
