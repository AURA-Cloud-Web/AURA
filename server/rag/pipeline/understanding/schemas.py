"""Typed Node 6 contextual understanding contracts."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class FollowUpType(str, Enum):
    NEW = "NEW"
    CONTINUATION = "CONTINUATION"
    ENTITY_SUBSTITUTION = "ENTITY_SUBSTITUTION"
    REFINEMENT = "REFINEMENT"
    CORRECTION = "CORRECTION"
    COMPARISON = "COMPARISON"
    EXPANSION = "EXPANSION"
    TRANSFORMATION = "TRANSFORMATION"
    REPEAT = "REPEAT"
    CONFIRMATION = "CONFIRMATION"
    UNCERTAIN = "UNCERTAIN"


class UnderstandingStatus(str, Enum):
    RESOLVED = "resolved"
    PARTIAL = "partial"
    NEEDS_CLARIFICATION = "needs_clarification"
    TERMINAL = "terminal"
    DEGRADED = "degraded"


@dataclass(frozen=True)
class EvidenceRef:
    source: str
    source_id: str
    start: int | None = None
    end: int | None = None


@dataclass(frozen=True)
class ResolvedQuestion:
    question_id: str
    source_clause_ids: tuple[str, ...]
    original_text: str
    standalone_query: str
    followup_type: FollowUpType
    evidence_refs: tuple[EvidenceRef, ...] = ()
    inherited_constraint_ids: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()
    unresolved_references: tuple[str, ...] = ()
    standalone_resolved: bool = True


@dataclass(frozen=True)
class UnderstandingResult:
    raw_query: str
    question_records: tuple[ResolvedQuestion, ...]
    followup_type: FollowUpType
    status: UnderstandingStatus = UnderstandingStatus.RESOLVED
    standalone_resolved: bool = True
    is_compound: bool | None = False
    prohibited_actions: tuple[object, ...] = ()
    requires_clarification: bool = False
    requires_confirmation: bool = False
    clarification_question: str | None = None
    terminal_status: str | None = None
    reason_codes: tuple[str, ...] = ()
    degraded: bool = False
    llm_calls: int = 0
    version: str = "2.2"

    @property
    def questions(self) -> tuple[str, ...]:
        return tuple(q.standalone_query for q in self.question_records)

    @property
    def resolved_questions(self) -> tuple[ResolvedQuestion, ...]:
        return self.question_records

    @property
    def legacy_questions(self) -> tuple[str, ...]:
        return self.questions

    @property
    def resolved(self) -> bool:
        return self.standalone_resolved

    @property
    def used_llm(self) -> bool:
        return self.llm_calls > 0

    @property
    def is_compound_query(self) -> bool:
        return bool(self.is_compound)

    @property
    def primary(self) -> str:
        return self.questions[0] if self.questions else self.raw_query

    @property
    def legacy_followup_type(self) -> str:
        if self.followup_type == FollowUpType.TRANSFORMATION:
            return "transform_previous"
        if self.followup_type == FollowUpType.NEW:
            return "new"
        return "follow_up"
