"""Typed Pydantic v2 contracts for AURA Nodes 7-10 Unified Semantic Query Understanding."""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


SCHEMA_VERSION = "2.2"


# ── Shared Enums ──────────────────────────────────────────────────────────

class ProcessingMode(str, Enum):
    DETERMINISTIC = "deterministic"
    SEMANTIC = "semantic"


class SemanticUnderstandingStatus(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    TRANSFORMATION_ONLY = "transformation_only"
    FAILED = "failed"


class ResolutionStatus(str, Enum):
    RESOLVED = "resolved"
    AMBIGUOUS = "ambiguous"
    UNRESOLVED = "unresolved"
    DEFERRED = "deferred"


class FailureCode(str, Enum):
    PROVIDER_TIMEOUT = "provider_timeout"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    BUDGET_EXHAUSTED = "budget_exhausted"
    MALFORMED_JSON = "malformed_json"
    INVALID_SCHEMA = "invalid_schema"
    UNSUPPORTED_SEMANTIC_STRUCTURE = "unsupported_semantic_structure"
    INCONSISTENT_PROPOSAL = "inconsistent_proposal"
    INCOMPLETE_INTERPRETATION = "incomplete_interpretation"
    ENTITY_LOOKUP_FAILED = "entity_lookup_failed"
    CANCELLED = "cancelled"


# ── Shared Input Contract (Section 5) ─────────────────────────────────────

class ProtectedSpan(BaseModel):
    model_config = ConfigDict(frozen=True)

    start: int
    end: int
    kind: str
    text: str
    coordinate_system: Literal["original", "normalized"] = "original"
    source: str = "node2"


class HistoryMessage(BaseModel):
    model_config = ConfigDict(frozen=True)

    turn_id: str
    turn_index: int
    role: str
    content: str
    source: str = "selected_turn"
    trust: str = "untrusted_client_hint"
    required: bool = False


class AcademicScopeSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    programme_id: str | None = None
    degree_level: str | None = None
    branch_id: str | None = None
    admission_year: int | None = None
    current_semester: int | None = None
    server_verified: bool = False


class AuthorizationScope(BaseModel):
    model_config = ConfigDict(frozen=True)

    effective_role: str = "public"
    allowed_roles: tuple[str, ...] = ("public",)
    user_id: str | None = None
    thread_id: str | None = None
    authenticated: bool = False
    privacy_status: str = "clear"
    target_scope: str = "unknown"
    prohibited_actions: tuple[str, ...] = ()
    allow_personal_data: bool = False


class ParentQuestionRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    question_id: str
    raw_text: str
    start: int = 0
    end: int = 0
    polarity: str = "affirmed"
    route_hint: str = "unknown"
    intent_hint: str = "unknown"
    constraint_ids: tuple[str, ...] = ()


class UpstreamCompoundSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    query_structure: str = "SINGLE"
    is_compound: bool = False
    parent_questions: tuple[ParentQuestionRef, ...] = ()
    prohibited_actions: tuple[str, ...] = ()
    requires_semantic_resolution: bool = False
    requires_clarification: bool = False
    degraded: bool = False


class UpstreamIntentSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    primary_intent: str = "unknown"
    route_hint: str = "unknown"
    per_question_intents: dict[str, str] = Field(default_factory=dict)
    safety_verdict: str | None = None
    is_personal_action: bool = False


class UpstreamPrecheckSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: str = "ok"
    route_hint: str = "unknown"
    privacy_status: str = "clear"
    target_scope: str = "unknown"
    requires_authorization: bool = False
    requires_confirmation: bool = False
    requires_clarification: bool = False
    has_pending_task: bool = False
    prohibited_actions: tuple[str, ...] = ()
    reason_codes: tuple[str, ...] = ()
    degraded: bool = False


class UnderstandingInput(BaseModel):
    model_config = ConfigDict(frozen=True)

    request_id: str
    original_query: str
    normalized_query: str
    detected_scripts: frozenset[str] = frozenset({"latin"})
    protected_spans: tuple[ProtectedSpan, ...] = ()
    selected_history: tuple[HistoryMessage, ...] = ()
    thread_summary: str | None = None
    context_status: str = "ok"
    context_demand: str = "self_contained"
    context_unresolved_anchors: tuple[str, ...] = ()
    compound_result: UpstreamCompoundSnapshot = Field(default_factory=UpstreamCompoundSnapshot)
    intent_result: UpstreamIntentSnapshot = Field(default_factory=UpstreamIntentSnapshot)
    precheck_result: UpstreamPrecheckSnapshot = Field(default_factory=UpstreamPrecheckSnapshot)
    academic_scope: AcademicScopeSnapshot | None = None
    authorization_scope: AuthorizationScope = Field(default_factory=AuthorizationScope)
    reference_date: str | None = None  # ISO date YYYY-MM-DD from trusted runtime clock


# ── Shared Uncertainty & Provenance ───────────────────────────────────────

class ProvenanceRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    stage: str
    source_kind: str
    source_id: str | None = None
    evidence_span: str | None = None
    coordinate_system: Literal["original", "normalized", "history", "summary", "index"] = "original"
    detail: str = ""


class AmbiguityRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    ambiguity_id: str
    stage: str
    kind: str  # "pronoun", "entity_abbreviation", "course_offering", "temporal", "scope", "unresolved_reference"
    mention: str
    candidates: tuple[str, ...] = ()
    parent_question_id: str | None = None
    subquery_id: str | None = None
    reason: str = ""


class FailureRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: FailureCode
    stage: str
    message: str
    recoverable: bool = False


# ── Node 7: Follow-up Detection Contracts (Section 6) ────────────────────

class ContextRelation(str, Enum):
    NEW = "new"
    CONTEXTUAL = "contextual"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class ConversationOperation(str, Enum):
    ASK = "ask"
    REFINE = "refine"
    CORRECT = "correct"
    EXTEND = "extend"
    COMPARE = "compare"
    TRANSFORM = "transform"


class ContextDependency(str, Enum):
    ENTITY = "entity"
    ATTRIBUTE = "attribute"
    CONSTRAINT = "constraint"
    ANSWER = "answer"
    RESULT_SET = "result_set"
    TEMPORAL_SCOPE = "temporal_scope"


class InheritanceOperation(str, Enum):
    KEEP = "keep"
    REPLACE = "replace"
    REMOVE = "remove"
    ADD = "add"
    UNRESOLVED = "unresolved"


class InheritancePatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    field_id: str
    operation: InheritanceOperation
    previous_value: str | None = None
    proposed_value: str | None = None
    source_turn_id: str | None = None
    evidence_span: str | None = None
    parent_question_id: str = "Q1"
    semantic_scope: str = "parent_question"


class QuestionFollowupAnalysis(BaseModel):
    model_config = ConfigDict(frozen=True)

    parent_question_id: str
    context_relation: ContextRelation
    operations: tuple[ConversationOperation, ...] = (ConversationOperation.ASK,)
    dependencies: tuple[ContextDependency, ...] = ()
    inheritance_patches: tuple[InheritancePatch, ...] = ()
    referenced_turn_ids: tuple[str, ...] = ()
    previous_answer_required: bool = False
    new_evidence_required: bool = True
    uncertainty_notes: tuple[str, ...] = ()


class FollowupResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    context_relation: ContextRelation
    operations: tuple[ConversationOperation, ...] = (ConversationOperation.ASK,)
    dependencies: tuple[ContextDependency, ...] = ()
    inheritance_patches: tuple[InheritancePatch, ...] = ()
    referenced_turn_ids: tuple[str, ...] = ()
    previous_answer_required: bool = False
    new_evidence_required: bool = True
    per_question: tuple[QuestionFollowupAnalysis, ...] = ()
    uncertainties: tuple[AmbiguityRecord, ...] = ()
    provenance: tuple[ProvenanceRecord, ...] = ()


# ── Node 8: Standalone Query Rewriting Contracts (Section 7) ─────────────

class RewriteStatus(str, Enum):
    UNCHANGED = "unchanged"
    RESOLVED = "resolved"
    PARTIAL = "partial"
    TRANSFORMATION_ONLY = "transformation_only"
    FAILED = "failed"


class ReferenceBinding(BaseModel):
    model_config = ConfigDict(frozen=True)

    reference_id: str
    mention: str
    reference_kind: str = "pronoun"
    expected_entity_type: str | None = None
    status: ResolutionStatus
    resolved_value: str | None = None
    candidate_ids: tuple[str, ...] = ()
    source_turn_id: str | None = None
    source_kind: str | None = None
    evidence_span: str | None = None
    parent_question_id: str = "Q1"


class FrameSubject(BaseModel):
    model_config = ConfigDict(frozen=True)

    entity_type: str = "UNKNOWN"
    value: str
    canonical_id: str | None = None
    is_group: bool = False
    is_deferred: bool = False


class SemanticFrame(BaseModel):
    model_config = ConfigDict(frozen=True)

    frame_id: str
    parent_question_id: str
    subject: FrameSubject | None = None
    requested_attributes: tuple[str, ...] = ()
    operation: ConversationOperation = ConversationOperation.ASK
    referenced_entities: tuple[str, ...] = ()
    relationship_predicates: tuple[str, ...] = ()
    temporal_constraints: dict[str, str] = Field(default_factory=dict)
    academic_constraints: dict[str, str] = Field(default_factory=dict)
    inclusions: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()
    negated: bool = False
    quantifiers: tuple[str, ...] = ()
    comparison_targets: tuple[str, ...] = ()
    output_requirements: tuple[str, ...] = ()
    transformation_target: str | None = None
    reference_binding_ids: tuple[str, ...] = ()
    unresolved_dependencies: tuple[str, ...] = ()
    standalone_query: str = ""


class RewriteResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    original_query: str
    standalone_query: str
    semantic_frames: tuple[SemanticFrame, ...] = ()
    reference_bindings: tuple[ReferenceBinding, ...] = ()
    applied_patches: tuple[InheritancePatch, ...] = ()
    unresolved_references: tuple[ReferenceBinding, ...] = ()
    protected_spans: tuple[ProtectedSpan, ...] = ()
    provenance: tuple[ProvenanceRecord, ...] = ()
    status: RewriteStatus = RewriteStatus.UNCHANGED
    diagnostics: tuple[str, ...] = ()


# ── Node 9: Dependency-aware Query Decomposition Contracts (Section 8) ───

class DecompositionType(str, Enum):
    NONE = "none"
    ATOMIC = "atomic"
    PARALLEL = "parallel"
    MULTI_HOP = "multi_hop"
    COMPARATIVE = "comparative"
    AGGREGATION = "aggregation"
    FILTERED_SET = "filtered_set"
    CONDITIONAL = "conditional"
    HYBRID = "hybrid"


class ConstraintScopeLevel(str, Enum):
    GLOBAL = "global"
    PARENT_QUESTION = "parent_question"
    SUBQUERY = "subquery"
    ENTITY = "entity"
    RELATIONSHIP = "relationship"


class LogicalOperator(str, Enum):
    AND = "AND"
    OR = "OR"
    NOT = "NOT"


class OutputVariable(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    value_type: str = "entity_set"
    description: str = ""


class VariableBinding(BaseModel):
    model_config = ConfigDict(frozen=True)

    target_field: str
    producer_requirement_id: str
    variable_name: str

    @property
    def reference_expr(self) -> str:
        return f"${self.producer_requirement_id}.{self.variable_name}"


class ScopedConstraint(BaseModel):
    model_config = ConfigDict(frozen=True)

    constraint_id: str
    kind: str  # temporal, academic_year, admission_batch, semester, negation, exclusion, filter, quantifier, programme
    value: str
    scope: ConstraintScopeLevel = ConstraintScopeLevel.SUBQUERY
    operator: LogicalOperator = LogicalOperator.AND
    negated: bool = False
    target_ids: tuple[str, ...] = ()
    source_text: str = ""


class InformationRequirement(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    parent_question_id: str
    query: str
    operation: str = "RETRIEVE"  # RETRIEVE, IDENTIFY, FILTER, AGGREGATE, COMPARE, TRANSFORM, CONDITIONAL_CHECK
    entity_refs: tuple[str, ...] = ()
    requested_attributes: tuple[str, ...] = ()
    constraint_refs: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()
    produces: tuple[OutputVariable, ...] = ()
    bindings: tuple[VariableBinding, ...] = ()
    completeness_required: bool = False
    logical_operator: LogicalOperator = LogicalOperator.AND
    negated: bool = False
    executor_supported: bool = True


class DependencyEdge(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_id: str
    target_id: str
    kind: str = "data_dependency"  # data_dependency, comparison, conditional, filter_input


class DecompositionLimits(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_requirements_per_parent: int = 5
    max_dependency_depth: int = 3
    max_dependency_edges: int = 10


class DecompositionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    decomposition_types: tuple[DecompositionType, ...] = (DecompositionType.ATOMIC,)
    requirements: tuple[InformationRequirement, ...] = ()
    dependency_edges: tuple[DependencyEdge, ...] = ()
    constraints: tuple[ScopedConstraint, ...] = ()
    composition_operations: tuple[str, ...] = ()
    completeness_required: bool = False
    structural_valid: bool = True
    incomplete_due_to_limits: bool = False
    executor_dependency_supported: bool = True
    diagnostics: tuple[str, ...] = ()


# ── Node 10: Domain-aware Entity Extraction Contracts (Section 9) ────────

class TemporalKind(str, Enum):
    CALENDAR_YEAR = "calendar_year"
    ACADEMIC_YEAR = "academic_year"
    ADMISSION_BATCH = "admission_batch"
    SEMESTER = "semester"
    COURSE_OFFERING_PERIOD = "course_offering_period"
    POLICY_EFFECTIVE_DATE = "policy_effective_date"
    POLICY_APPLICABILITY_PERIOD = "policy_applicability_period"
    EVENT_DATE = "event_date"
    ADMISSION_CYCLE = "admission_cycle"
    RELATIVE_DATE = "relative_date"


class TemporalScope(BaseModel):
    model_config = ConfigDict(frozen=True)

    temporal_id: str
    kind: TemporalKind
    raw_text: str
    normalized_value: str
    reference_date: str | None = None
    subquery_refs: tuple[str, ...] = ()
    entity_refs: tuple[str, ...] = ()
    provenance: str = "deterministic"


class EntityCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    candidate_id: str
    entity_type: str
    canonical_name: str
    matching_method: str  # exact_id, exact_name, alias, token_fuzzy
    matching_evidence: str = ""
    score: float = 1.0
    metadata: dict[str, Any] = Field(default_factory=dict)
    authorization_scope: tuple[str, ...] = ("public",)
    temporal_scope: str | None = None


class EntityMention(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    surface_form: str
    normalized_form: str
    entity_type: str
    source: str = "deterministic"
    span_start: int | None = None
    span_end: int | None = None
    coordinate_system: Literal["original", "normalized", "semantic"] = "original"
    candidate_ids: tuple[str, ...] = ()
    canonical_id: str | None = None
    resolution_status: ResolutionStatus = ResolutionStatus.UNRESOLVED
    parent_question_refs: tuple[str, ...] = ()
    subquery_refs: tuple[str, ...] = ()
    constraint_refs: tuple[str, ...] = ()
    offering_ambiguous: bool = False


class RequestedAttribute(BaseModel):
    model_config = ConfigDict(frozen=True)

    attribute_id: str
    name: str
    surface_form: str
    target_entity_ids: tuple[str, ...] = ()
    subquery_refs: tuple[str, ...] = ()
    parent_question_refs: tuple[str, ...] = ()


class SemanticRelationship(BaseModel):
    model_config = ConfigDict(frozen=True)

    relationship_id: str
    subject_ref: str
    predicate: str
    object_ref: str
    polarity: Literal["positive", "negative"] = "positive"
    quantifier: str | None = None
    constraint_refs: tuple[str, ...] = ()
    source_provenance: str = "deterministic"
    subquery_refs: tuple[str, ...] = ()


class EntityExtractionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    mentions: tuple[EntityMention, ...] = ()
    candidates: tuple[EntityCandidate, ...] = ()
    requested_attributes: tuple[RequestedAttribute, ...] = ()
    constraints: tuple[ScopedConstraint, ...] = ()
    relationships: tuple[SemanticRelationship, ...] = ()
    temporal_scopes: tuple[TemporalScope, ...] = ()
    subquery_entity_map: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    subquery_attribute_map: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    unknown_mention_ids: tuple[str, ...] = ()
    unresolved_mention_ids: tuple[str, ...] = ()
    provenance: tuple[ProvenanceRecord, ...] = ()
    diagnostics: tuple[str, ...] = ()


# ── Shared Semantic Proposal (Section 10.3) ──────────────────────────────

class SharedSemanticProposal(BaseModel):
    """Single structured proposal produced either by fast_path or one LLM call."""
    model_config = ConfigDict(frozen=True)

    source: ProcessingMode = ProcessingMode.DETERMINISTIC
    context_relation: ContextRelation = ContextRelation.NEW
    operations: tuple[ConversationOperation, ...] = (ConversationOperation.ASK,)
    dependencies: tuple[ContextDependency, ...] = ()
    previous_answer_required: bool = False
    new_evidence_required: bool = True
    inheritance_patches: tuple[InheritancePatch, ...] = ()
    reference_bindings: tuple[ReferenceBinding, ...] = ()
    semantic_frames: tuple[SemanticFrame, ...] = ()
    standalone_query: str = ""
    decomposition_types: tuple[DecompositionType, ...] = (DecompositionType.ATOMIC,)
    requirements: tuple[InformationRequirement, ...] = ()
    dependency_edges: tuple[DependencyEdge, ...] = ()
    constraints: tuple[ScopedConstraint, ...] = ()
    entity_mentions: tuple[EntityMention, ...] = ()
    requested_attributes: tuple[RequestedAttribute, ...] = ()
    relationships: tuple[SemanticRelationship, ...] = ()
    ambiguities: tuple[AmbiguityRecord, ...] = ()
    input_tokens: int = 0
    output_tokens: int = 0
    llm_calls: int = 0
    latency_ms: float = 0.0
    failure: FailureRecord | None = None


# ── Unified Output Contract (Section 11) ─────────────────────────────────

class UnderstandingDiagnostics(BaseModel):
    model_config = ConfigDict(frozen=True)

    request_id: str
    processing_mode: ProcessingMode
    followup_classification: str
    rewrite_status: str
    decomposition_types: tuple[str, ...] = ()
    subquery_count: int = 0
    dependency_depth: int = 0
    entity_count: int = 0
    unresolved_reference_count: int = 0
    ambiguous_candidate_count: int = 0
    semantic_model_calls: int = 0
    semantic_latency_ms: float = 0.0
    entity_lookup_latency_ms: float = 0.0
    input_token_count: int = 0
    output_token_count: int = 0
    failure_code: str | None = None
    notes: tuple[str, ...] = ()


class SemanticUnderstandingResult(BaseModel):
    """Authoritative unified output of Nodes 7-10 handed to Node 11+."""
    model_config = ConfigDict(frozen=True)

    schema_version: str = SCHEMA_VERSION
    request_id: str
    original_query: str
    normalized_query: str

    followup: FollowupResult
    rewrite: RewriteResult
    decomposition: DecompositionResult
    extraction: EntityExtractionResult

    ambiguities: tuple[AmbiguityRecord, ...] = ()
    provenance: tuple[ProvenanceRecord, ...] = ()

    processing_mode: ProcessingMode = ProcessingMode.DETERMINISTIC
    status: SemanticUnderstandingStatus = SemanticUnderstandingStatus.COMPLETE
    failure: FailureRecord | None = None
    diagnostics: UnderstandingDiagnostics

    @property
    def standalone_queries(self) -> tuple[str, ...]:
        if self.decomposition.requirements:
            return tuple(r.query for r in self.decomposition.requirements if r.query)
        if self.rewrite.standalone_query:
            return (self.rewrite.standalone_query,)
        return (self.original_query,)

    @property
    def has_ambiguities(self) -> bool:
        return bool(self.ambiguities)

    @property
    def is_failed(self) -> bool:
        return self.status == SemanticUnderstandingStatus.FAILED or self.failure is not None
