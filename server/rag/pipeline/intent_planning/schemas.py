"""Node 7 plans describe proposed operations. They never confer authority."""

from dataclasses import dataclass
from enum import Enum

from pipeline.compound_detection.schemas import ClauseRelationship, ConstraintReference
from pipeline.prechecks.schemas import PreCheckResult
from pipeline.understanding import UnderstandingResult


class Intent(str, Enum):
    PUBLIC = "public_rag"
    PERSONAL = "personal"
    TIMETABLE = "timetable"
    GREETING = "greeting"
    REWORK = "transform_previous"
    PULSE = "pulse_query"
    CONTRIBUTE = "pulse_contribute"
    HYBRID = "hybrid_rag_pulse"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class Domain(str, Enum):
    ADMISSIONS = "admissions"
    PROGRAM = "program"
    COURSE = "course"
    EXAM = "exam"
    ATTENDANCE = "attendance"
    REGULATIONS = "regulations"
    FACULTY = "faculty"
    PLACEMENTS = "placements"
    SCHOLARSHIPS = "scholarships"
    FEES = "fees"
    HOSTEL = "hostel"
    LIBRARY = "library"
    FACILITIES = "infrastructure"
    TIMETABLE = "timetable"
    RECORDS = "personal"
    CALENDAR = "calendar"
    CAMPUS = "campus"
    RESEARCH = "research"
    ALUMNI = "alumni"


class Scope(str, Enum):
    ACCEPTED = "accepted"
    OFF_TOPIC = "off_topic"
    UNSAFE = "unsafe"
    RESTRICTED = "privacy_restricted"
    UNKNOWN = "unresolved"


class Source(str, Enum):
    UNIFIED = "REUSED_UNIFIED_PLAN"
    RULES = "DETERMINISTIC"
    MODEL = "SEMANTIC"
    REPAIR = "REPAIRED"
    FALLBACK = "DEGRADED_FALLBACK"


@dataclass(frozen=True)
class PlannedQuestion:
    question_id: str
    source_clause_ids: tuple[str, ...]
    standalone_query: str
    intent: Intent
    domains: tuple[Domain, ...]
    entity_refs: tuple[tuple[str, str], ...]
    folder_candidates: tuple[str, ...]
    route: str | None
    scope_status: Scope
    depends_on: tuple[str, ...]
    condition_refs: tuple[str, ...]
    constraint_refs: tuple[str, ...]
    alternative_group_id: str | None
    requires_authorization: bool
    requires_confirmation: bool
    requires_clarification: bool
    reason_codes: tuple[str, ...]


@dataclass(frozen=True)
class ValidatedIntentPlan:
    understanding: UnderstandingResult
    policy: PreCheckResult
    questions: tuple[PlannedQuestion, ...]
    relationships: tuple[ClauseRelationship, ...]
    constraints: tuple[ConstraintReference, ...]
    global_constraint_refs: tuple[str, ...]
    classification_source: Source
    llm_calls: int
    terminal_status: str | None = None
    reason_codes: tuple[str, ...] = ()
    version: str = "2.2"

    @property
    def raw_query(self):
        return self.understanding.raw_query

    @property
    def primary_intent(self):
        intents = {q.intent for q in self.questions}
        return Intent.MIXED if len(intents) > 1 else next(iter(intents), Intent.UNKNOWN)

    @property
    def is_mixed_domain(self):
        return len({domain for q in self.questions for domain in q.domains}) > 1

    @property
    def prohibited_actions(self):
        return self.policy.prohibited_actions

    @property
    def dependency_graph(self):
        return {q.question_id: q.depends_on for q in self.questions}

    @property
    def excluded_questions(self):
        return tuple(q for q in self.questions if q.scope_status != Scope.ACCEPTED)

    @property
    def unresolved_questions(self):
        return tuple(q for q in self.questions if q.requires_clarification)

    @property
    def requires_clarification(self):
        return bool(self.unresolved_questions or self.terminal_status in ("clarification", "degraded"))

    @property
    def degraded(self):
        return self.classification_source == Source.FALLBACK
