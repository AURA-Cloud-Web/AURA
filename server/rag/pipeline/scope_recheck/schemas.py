"""Typed Pydantic v2 contracts for AURA Node 15: Requirement-Level Context-Aware Scope Revalidation Engine (RCSRE)."""
from __future__ import annotations

from enum import Enum
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from pipeline.ambiguity.schemas import AmbiguityResolutionResult
from pipeline.correction.schemas import CorrectionResult
from pipeline.folder_selection.schemas import AuthorizedFolderView, FolderSelectionResult
from pipeline.plan_validation.schemas import PlanValidationInput, PlanValidationResult
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    HistoryMessage,
    ProtectedSpan,
    SemanticUnderstandingResult,
    UpstreamPrecheckSnapshot,
)


NODE15_SCHEMA_VERSION = "1.0"
SCOPE_POLICY_VERSION = "1.0.0"


# ── Core Enums ────────────────────────────────────────────────────────────


class ScopeVerdict(str, Enum):
    """Domain-scope verdict strictly separated from safety, auth, and capability (Stage 15.4)."""

    IN_SCOPE = "in_scope"
    OUT_OF_SCOPE = "out_of_scope"
    UNKNOWN = "unknown"


class InstitutionalRelation(str, Enum):
    """Semantic relation between a requirement and AURA's institutional domain (Stage 15.3)."""

    DIRECT = "direct"  # Directly asks about DAU academics, policies, faculty, campus, etc.
    CONTEXTUAL = "contextual"  # Grounded follow-up inheriting institutional subject from prior turns
    PERSONAL_SERVICE = "personal_service"  # Authenticated timetable/calendar/profile/Campus Pulse
    ASSISTANT_OPERATION = "assistant_operation"  # Transform previous valid answer / AURA capabilities
    INCIDENTAL = "incidental"  # Mentions DAU/student as framing for an off-topic task
    NONE = "none"  # Unrelated external domain (crypto, weather, general coding, recipes, etc.)
    UNKNOWN = "unknown"  # Ambiguous or insufficient deterministic evidence


class DependencyEdgeType(str, Enum):
    """Typed dependency edge semantics reused from Node 9 (Stage 15.6)."""

    MANDATORY = "mandatory"
    OPTIONAL = "optional"
    CONDITIONAL = "conditional"
    ALTERNATIVE = "alternative"
    SHARED = "shared"


class ScopeDependencyStatus(str, Enum):
    """Dependency propagation status for a requirement (Stage 15.6)."""

    SATISFIED = "satisfied"
    BLOCKED_BY_DEPENDENCY = "blocked_by_dependency"
    DEGRADED_OPTIONAL = "degraded_optional"
    DEFERRED_ON_PRODUCER = "deferred_on_producer"
    ALTERNATIVE_SATISFIED = "alternative_satisfied"
    CYCLE_BLOCKED = "cycle_blocked"


class RequirementDisposition(str, Enum):
    """Mutually exclusive primary disposition per requirement (Stage 15.7 — 100% accounting)."""

    READY_FOR_EXECUTION = "ready_for_execution"
    DELEGATED_SPECIALIZED = "delegated_specialized"
    DEFERRED_DEPENDENCY = "deferred_dependency"
    OUT_OF_SCOPE = "out_of_scope"
    UNKNOWN_SCOPE = "unknown_scope"
    BLOCKED_DEPENDENCY = "blocked_dependency"
    BLOCKED_SAFETY = "blocked_safety"
    BLOCKED_AUTHORIZATION = "blocked_authorization"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"
    NEEDS_CLARIFICATION = "needs_clarification"
    BLOCKED_VALIDATION = "blocked_validation"
    CANCELLED = "cancelled"


class OverallScopeStatus(str, Enum):
    """Top-level turn scope outcome (Stage 15.7)."""

    ALL_IN_SCOPE = "all_in_scope"
    PARTIAL_IN_SCOPE = "partial_in_scope"
    ALL_OUT_OF_SCOPE = "all_out_of_scope"
    BLOCKED_SECURITY = "blocked_security"
    CLARIFICATION_REQUIRED = "clarification_required"
    UNKNOWN_FALLBACK_REQUIRED = "unknown_fallback_required"
    CANCELLED = "cancelled"


class ExecutionReadinessStatus(str, Enum):
    """Independent execution readiness state (separate from domain scope)."""

    EXECUTABLE = "executable"
    PARTIALLY_EXECUTABLE = "partially_executable"
    NOT_EXECUTABLE = "not_executable"
    REQUIRES_NODE16_FALLBACK = "requires_node16_fallback"
    CANCELLED = "cancelled"


class ScopeDecisionSource(str, Enum):
    """Provenance of a requirement's scope decision (Stage 15.9)."""

    DETERMINISTIC_REGISTRY = "deterministic_registry"
    DETERMINISTIC_CONTEXTUAL = "deterministic_contextual"
    DETERMINISTIC_INCIDENTAL = "deterministic_incidental"
    DETERMINISTIC_TRANSFORMATION = "deterministic_transformation"
    TRUSTED_UPSTREAM_POLICY = "trusted_upstream_policy"
    BATCHED_SEMANTIC_ADJUDICATOR = "batched_semantic_adjudicator"
    DEPENDENCY_PROPAGATION = "dependency_propagation"
    FAIL_CLOSED_UNKNOWN = "fail_closed_unknown"


class AdjudicationFailureReason(str, Enum):
    """Typed failure modes for Stage 15.5 batched semantic adjudication."""

    DISABLED = "disabled"
    BUDGET_EXHAUSTED = "budget_exhausted"
    TIMEOUT = "timeout"
    PROVIDER_ERROR = "provider_error"
    MALFORMED_OUTPUT = "malformed_output"
    HALLUCINATED_ID = "hallucinated_id"
    INJECTION_DETECTED = "injection_detected"
    CANCELLED = "cancelled"


class ScopeDirectiveKind(str, Enum):
    """Structured response directive categories handed to Node 17."""

    ANSWER_APPROVED_SUBSET = "answer_approved_subset"
    EXPLAIN_OUT_OF_SCOPE = "explain_out_of_scope"
    EXPLAIN_DEPENDENCY_BLOCK = "explain_dependency_block"
    EXPLAIN_AUTHORIZATION_BLOCK = "explain_authorization_block"
    EXPLAIN_UNSUPPORTED_CAPABILITY = "explain_unsupported_capability"
    ASK_CLARIFICATION = "ask_clarification"
    EXPLAIN_UNKNOWN_SCOPE = "explain_unknown_scope"
    EXPLAIN_SAFETY_BLOCK = "explain_safety_block"
    EXPLAIN_PARTIAL_PARENT_QUESTION = "explain_partial_parent_question"


# ── Stage 15.1 & 15.2 Contracts ───────────────────────────────────────────


class DependencyLink(BaseModel):
    """Typed directed dependency edge between two requirements."""

    model_config = ConfigDict(frozen=True)

    source_requirement_id: str  # Producer requirement
    target_requirement_id: str  # Consumer requirement
    edge_type: DependencyEdgeType = DependencyEdgeType.MANDATORY
    binding_field: str = ""
    description: str = ""


class ScopeRequirement(BaseModel):
    """Complete inventory record for one information requirement (Stage 15.1)."""

    model_config = ConfigDict(frozen=True)

    requirement_id: str
    parent_question_id: str = "Q1"
    original_text: str
    resolved_text: str
    operation: str = "RETRIEVE"
    route_hint: str = "public_rag"
    is_transformation_only: bool = False
    has_grounded_previous_answer: bool = False

    # Grounded signals inherited from Nodes 7-11 (never re-decomposed)
    entity_mentions: tuple[dict[str, Any], ...] = ()
    resolved_entity_ids: tuple[str, ...] = ()
    resolved_entity_types: tuple[str, ...] = ()
    inherited_context_entities: tuple[str, ...] = ()
    requested_attributes: tuple[str, ...] = ()
    course_codes: tuple[str, ...] = ()
    programmes: tuple[str, ...] = ()
    academic_years: tuple[str, ...] = ()
    semesters: tuple[str, ...] = ()
    protected_spans: tuple[ProtectedSpan, ...] = ()

    # Dependency links
    depends_on: tuple[str, ...] = ()
    dependency_links: tuple[DependencyLink, ...] = ()
    produces: tuple[str, ...] = ()

    # Upstream trusted status flags (preserved strictly separate from domain scope)
    upstream_safety_blocked: bool = False
    upstream_safety_reason: str | None = None
    upstream_auth_blocked: bool = False
    upstream_auth_reason: str | None = None
    upstream_needs_clarification: bool = False
    upstream_clarification_question: str | None = None
    upstream_unsupported_capability: bool = False
    upstream_capability_reason: str | None = None
    upstream_validation_blocked: bool = False
    upstream_validation_reason: str | None = None
    upstream_deferred: bool = False
    upstream_delegated_domain: str | None = None
    recovered_from_missing_plan: bool = False

    # Language & script metadata
    language_hint: str = "en"
    detected_scripts: frozenset[str] = frozenset({"latin"})
    is_private_or_sensitive_text: bool = False


class DomainPolicy(BaseModel):
    """Single server-controlled domain scope policy entry (Stage 15.2)."""

    model_config = ConfigDict(frozen=True)

    domain_id: str
    category: Literal["supported_institutional", "supported_service", "unsupported_external"]
    description: str
    mapped_folders: tuple[str, ...] = ()
    allowed_operations: tuple[str, ...] = ("RETRIEVE", "COMPARE", "ENUMERATE", "VERIFY", "EXPLAIN")
    requires_authentication: bool = False
    capability_backed: bool = True
    keywords: tuple[str, ...] = ()
    multilingual_keywords: tuple[str, ...] = ()


class DomainScopeSnapshot(BaseModel):
    """Immutable versioned snapshot of the server-controlled Domain Scope Registry."""

    model_config = ConfigDict(frozen=True)

    policy_version: str = SCOPE_POLICY_VERSION
    policy_digest: str
    supported_domains: tuple[str, ...] = ()
    unsupported_domains: tuple[str, ...] = ()


# ── Stage 15.3–15.5 Relevance & Adjudication Contracts ────────────────────


class ContextualRelevanceAssessment(BaseModel):
    """Output of Stage 15.3 institutional relevance analysis for one requirement."""

    model_config = ConfigDict(frozen=True)

    requirement_id: str
    relation: InstitutionalRelation
    matched_supported_domains: tuple[str, ...] = ()
    matched_unsupported_domains: tuple[str, ...] = ()
    institutional_cues: tuple[str, ...] = ()
    external_cues: tuple[str, ...] = ()
    incidental_framing_detected: bool = False
    unknown_institutional_entity_detected: bool = False
    context_inherited: bool = False
    injection_attempt_detected: bool = False
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    rationale: str = ""


class SemanticScopeProposal(BaseModel):
    """Single requirement verdict proposed by Stage 15.5 batched LLM adjudicator."""

    model_config = ConfigDict(frozen=True)

    requirement_id: str
    verdict: ScopeVerdict
    relation: InstitutionalRelation = InstitutionalRelation.UNKNOWN
    domain_id: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    rationale: str = ""


class SemanticScopeBatchResult(BaseModel):
    """Audit record of Stage 15.5 batched semantic adjudication (<=1 LLM call)."""

    model_config = ConfigDict(frozen=True)

    invoked: bool = False
    eligible_requirement_ids: tuple[str, ...] = ()
    proposals: dict[str, SemanticScopeProposal] = Field(default_factory=dict)
    rejected_requirement_ids: tuple[str, ...] = ()
    llm_calls_used: int = 0
    latency_ms: float = 0.0
    failure_reason: AdjudicationFailureReason | None = None
    error_detail: str = ""


# ── Stage 15.6–15.9 Final Decision, Projection & Handoff Contracts ────────


class RequirementScopeDecision(BaseModel):
    """Authoritative per-requirement scope + execution decision (Stage 15.9)."""

    model_config = ConfigDict(frozen=True)

    requirement_id: str
    parent_question_id: str = "Q1"
    scope_verdict: ScopeVerdict
    relation: InstitutionalRelation
    disposition: RequirementDisposition
    dependency_status: ScopeDependencyStatus = ScopeDependencyStatus.SATISFIED
    decision_source: ScopeDecisionSource
    matched_domain: str | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    blocked_by_requirement_ids: tuple[str, ...] = ()
    public_safe_label: str = ""  # Privacy-safe short label for user-facing notices
    reason_codes: tuple[str, ...] = ()
    rationale: str = ""

    # Separate explicit flags confirming dimension isolation
    is_executable: bool = False
    is_safety_blocked: bool = False
    is_authorization_blocked: bool = False
    is_capability_blocked: bool = False
    requires_clarification: bool = False


class ParentQuestionAccounting(BaseModel):
    """Completeness accounting for each original parent question (Stage 15.7)."""

    model_config = ConfigDict(frozen=True)

    parent_question_id: str
    requirement_ids: tuple[str, ...] = ()
    ready_requirement_ids: tuple[str, ...] = ()
    excluded_requirement_ids: tuple[str, ...] = ()
    completeness: Literal["complete", "partial", "excluded", "blocked"] = "complete"


class ExecutionProjection(BaseModel):
    """Isolated projected execution subset + Node 13 revalidation metadata (Stage 15.8)."""

    model_config = ConfigDict(frozen=True)

    projected: bool = False
    source_plan_revision: int = 1
    projected_plan_revision: int = 1
    projected_plan_digest: str = ""
    approved_requirement_ids: tuple[str, ...] = ()
    excluded_requirement_ids: tuple[str, ...] = ()
    projected_plan: FolderSelectionResult | None = None
    projected_validation: PlanValidationResult | None = None
    revalidation_passed: bool = True
    revalidation_reason: str = ""


class ScopeResponseDirective(BaseModel):
    """Privacy-safe structured response directive handed to Node 17 (Stage 15.9)."""

    model_config = ConfigDict(frozen=True)

    directive_id: str
    kind: ScopeDirectiveKind
    requirement_ids: tuple[str, ...] = ()
    parent_question_ids: tuple[str, ...] = ()
    safe_user_notice: str
    preserve_privacy: bool = True
    reason_codes: tuple[str, ...] = ()


class Node16ScopeHandoff(BaseModel):
    """Structured fallback handoff to Node 16 for unresolved/unknown scope cases."""

    model_config = ConfigDict(frozen=True)

    request_id: str
    trigger_status: OverallScopeStatus
    unknown_requirement_ids: tuple[str, ...] = ()
    blocked_requirement_ids: tuple[str, ...] = ()
    approved_requirement_ids: tuple[str, ...] = ()
    recommended_fallback_mode: str = "clarify_scope_or_safe_refusal"
    safe_user_message: str = ""
    reason_codes: tuple[str, ...] = ()


class ScopeDiagnostics(BaseModel):
    model_config = ConfigDict(frozen=True)

    request_id: str
    policy_version: str = SCOPE_POLICY_VERSION
    policy_digest: str = ""
    total_requirements: int = 0
    in_scope_count: int = 0
    out_of_scope_count: int = 0
    unknown_count: int = 0
    approved_execution_count: int = 0
    delegated_count: int = 0
    deferred_count: int = 0
    blocked_dependency_count: int = 0
    blocked_security_count: int = 0
    initial_guardrail_verdict: str | None = None
    initial_verdict_overridden: bool = False
    bidirectional_correction: Literal["none", "recovered_false_negative", "caught_false_positive", "both"] = "none"
    adjudication_invoked: bool = False
    llm_calls_used: int = 0
    accounting_invariant_verified: bool = True
    latency_ms: float = 0.0
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)
    notes: tuple[str, ...] = ()


# ── Configuration, Input & Output Contracts ───────────────────────────────


class ScopeRecheckConfig(BaseModel):
    """Configurable guardrails for Node 15 RCSRE."""

    model_config = ConfigDict(frozen=True)

    allow_semantic_adjudication: bool = True
    max_semantic_llm_calls: int = Field(default=1, ge=0, le=1)
    adjudication_timeout_seconds: float = Field(default=4.0, gt=0.1, le=30.0)
    min_adjudication_confidence: float = Field(default=0.65, ge=0.0, le=1.0)
    revalidate_projected_plan: bool = True
    max_revalidation_cycles: int = Field(default=1, ge=0, le=2)
    allow_partial_execution: bool = True
    fail_closed_on_unknown: bool = True


class ScopeRecheckInput(BaseModel):
    """Complete immutable input to Node 15 ScopeRecheckEngine."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    request_id: str
    turn_id: str = ""
    original_query: str
    initial_guardrail_verdict: str | None = None  # "safe" | "off_topic" | "unsafe" | None
    safety_blocked: bool = False
    safety_reason: str | None = None

    # Upstream artifacts (read-only; never mutated in place)
    understanding_result: Any = None
    ambiguity_result: Any = None
    folder_selection: FolderSelectionResult | None = None
    plan_validation: PlanValidationResult | None = None
    plan_validation_input: PlanValidationInput | None = None
    plan_correction: CorrectionResult | None = None
    precheck_result: UpstreamPrecheckSnapshot | None = None

    # Context & authorization
    authorization_scope: AuthorizationScope = Field(default_factory=AuthorizationScope)
    academic_scope: AcademicScopeSnapshot | None = None
    authorized_folder_view: AuthorizedFolderView | None = None
    selected_history: tuple[HistoryMessage, ...] = ()
    has_previous_assistant_answer: bool = False
    fallback_questions: tuple[str, ...] = ()
    followup_type: str = "new"
    language_hint: str = "en"
    detected_scripts: frozenset[str] = frozenset({"latin"})
    protected_spans: tuple[ProtectedSpan, ...] = ()

    # Budget, config & injectable hooks
    remaining_llm_budget: int = Field(default=1, ge=0)
    config: ScopeRecheckConfig = Field(default_factory=ScopeRecheckConfig)
    # Optional injectable batched semantic adjudicator callback:
    # (payload: dict[str, Any]) -> dict[str, Any] | list[dict[str, Any]] | None
    semantic_adjudicator_fn: Callable[[dict[str, Any]], Any] | None = None
    # Optional cooperative cancellation check returning True if cancelled/disconnected
    cancellation_check: Callable[[], bool] | None = None


class ScopeRecheckResult(BaseModel):
    """Authoritative output of Node 15 RCSRE."""

    model_config = ConfigDict(frozen=True)

    schema_version: str = NODE15_SCHEMA_VERSION
    request_id: str
    policy_version: str = SCOPE_POLICY_VERSION
    overall_status: OverallScopeStatus
    execution_status: ExecutionReadinessStatus

    # Complete per-requirement decisions (100% accounting)
    requirements: tuple[ScopeRequirement, ...] = ()
    decisions: tuple[RequirementScopeDecision, ...] = ()
    parent_question_accounting: tuple[ParentQuestionAccounting, ...] = ()

    # Disjoint disposition partitions (every requirement ID appears in exactly one)
    approved_requirement_ids: tuple[str, ...] = ()
    delegated_requirement_ids: tuple[str, ...] = ()
    deferred_requirement_ids: tuple[str, ...] = ()
    out_of_scope_requirement_ids: tuple[str, ...] = ()
    unknown_requirement_ids: tuple[str, ...] = ()
    blocked_dependency_requirement_ids: tuple[str, ...] = ()
    blocked_safety_requirement_ids: tuple[str, ...] = ()
    blocked_authorization_requirement_ids: tuple[str, ...] = ()
    unsupported_capability_requirement_ids: tuple[str, ...] = ()
    clarification_requirement_ids: tuple[str, ...] = ()
    blocked_validation_requirement_ids: tuple[str, ...] = ()
    cancelled_requirement_ids: tuple[str, ...] = ()

    # Approved standalone questions for downstream graph compatibility
    approved_questions: tuple[str, ...] = ()

    # Execution projection & downstream handoffs
    projection: ExecutionProjection = Field(default_factory=ExecutionProjection)
    adjudication: SemanticScopeBatchResult = Field(default_factory=SemanticScopeBatchResult)
    response_directives: tuple[ScopeResponseDirective, ...] = ()
    node16_handoff: Node16ScopeHandoff | None = None
    reason_codes: tuple[str, ...] = ()
    diagnostics: ScopeDiagnostics

    @property
    def has_executable_work(self) -> bool:
        return bool(
            self.approved_requirement_ids
            or self.delegated_requirement_ids
            or self.deferred_requirement_ids
        )

    @property
    def decision_map(self) -> dict[str, RequirementScopeDecision]:
        return {d.requirement_id: d for d in self.decisions}
