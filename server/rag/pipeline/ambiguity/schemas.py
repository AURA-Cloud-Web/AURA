"""Typed Pydantic v2 contracts for AURA Node 11: Risk-Aware Evidence-Grounded Ambiguity Resolution Engine (REARE)."""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    HistoryMessage,
    ProtectedSpan,
    SemanticUnderstandingResult,
)


NODE11_SCHEMA_VERSION = "1.0"


# ── Core Enums ────────────────────────────────────────────────────────────


class UnresolvedCondition(str, Enum):
    """Distinguishes true intent ambiguity from missing info, unknown entities, or retrieval dependencies."""

    USER_INTENT_AMBIGUITY = "user_intent_ambiguity"
    MISSING_REQUIRED_USER_INFORMATION = "missing_required_user_information"
    UNKNOWN_ENTITY = "unknown_entity"
    MISSING_KNOWLEDGE_EVIDENCE = "missing_knowledge_evidence"
    DEFERRED_RETRIEVAL_DEPENDENCY = "deferred_retrieval_dependency"
    SOURCE_CONTRADICTION = "source_contradiction"
    INVALID_UPSTREAM_STRUCTURE = "invalid_upstream_structure"


class AmbiguityType(str, Enum):
    """University-domain ambiguity taxonomy for Stage 11.2."""

    REFERENTIAL = "referential"
    FACULTY_IDENTITY = "faculty_identity"
    COURSE_IDENTITY = "course_identity"
    COURSE_OFFERING = "course_offering"
    PROGRAMME = "programme"
    SPECIALIZATION = "specialization"
    ACADEMIC_YEAR = "academic_year"
    ADMISSION_BATCH = "admission_batch"
    SEMESTER = "semester"
    TEMPORAL = "temporal"
    POLICY_VERSION = "policy_version"
    POLICY_APPLICABILITY = "policy_applicability"
    ATTRIBUTE = "attribute"
    RELATIONSHIP = "relationship"
    CONSTRAINT_SCOPE = "constraint_scope"
    RESULT_SET = "result_set"
    COMPARISON_TARGET = "comparison_target"
    OUTPUT_TARGET = "output_target"
    MISSING_REQUIRED_FIELD = "missing_required_field"
    CONFLICTING_CONTEXT = "conflicting_context"
    UNKNOWN = "unknown"


class EvidenceRelation(str, Enum):
    SUPPORTS = "supports"
    CONFLICTS = "conflicts"
    COMPATIBLE = "compatible"
    INCOMPATIBLE = "incompatible"
    UNKNOWN = "unknown"


class CandidateCompatibility(str, Enum):
    COMPATIBLE = "compatible"
    INCOMPATIBLE = "incompatible"
    UNKNOWN = "unknown"


class CandidateCoverage(str, Enum):
    """Open-world coverage semantics: never conflate 1 known candidate with verified uniqueness."""

    VERIFIED_UNIQUE_MATCH = "verified_unique_match"
    SINGLE_KNOWN_CANDIDATE = "single_known_candidate"
    MULTIPLE_CANDIDATES = "multiple_candidates"
    NO_KNOWN_CANDIDATES = "no_known_candidates"
    INCOMPLETE_CANDIDATE_SET = "incomplete_candidate_set"


class Materiality(str, Enum):
    NON_MATERIAL = "non_material"
    MATERIAL = "material"
    UNKNOWN = "unknown"


class ResolutionRisk(str, Enum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    ACTION_SENSITIVE = "action_sensitive"
    SECURITY_SENSITIVE = "security_sensitive"


class ResolutionDecision(str, Enum):
    """All 8 resolution strategies supported by REARE."""

    AUTO_RESOLVE = "auto_resolve"
    PROCEED_UNCHANGED = "proceed_unchanged"
    ASSUME_WITH_DISCLOSURE = "assume_with_disclosure"
    PRESERVE_MULTIPLE = "preserve_multiple"
    DEFER_TO_RETRIEVAL = "defer_to_retrieval"
    ASK_CLARIFICATION = "ask_clarification"
    PARTIAL_CONTINUE = "partial_continue"
    DELEGATE_DOMAIN = "delegate_domain"


class RequirementStatus(str, Enum):
    """Per-requirement downstream readiness status."""

    READY = "ready"
    READY_WITH_ASSUMPTION = "ready_with_assumption"
    READY_WITH_ALTERNATIVES = "ready_with_alternatives"
    DEFERRED_TO_RETRIEVAL = "deferred_to_retrieval"
    BLOCKED_BY_AMBIGUITY = "blocked_by_ambiguity"
    BLOCKED_BY_DEPENDENCY = "blocked_by_dependency"
    DELEGATED = "delegated"
    UPSTREAM_BLOCKED = "upstream_blocked"


class ClarificationStatus(str, Enum):
    """Lifecycle states of a stateful PendingClarification."""

    PENDING = "pending"
    RESOLVED = "resolved"
    CANCELLED = "cancelled"
    SUPERSEDED = "superseded"
    EXPIRED = "expired"
    INVALIDATED = "invalidated"
    COMPLETED = "completed"


class PatchOperation(str, Enum):
    BIND_REFERENCE = "bind_reference"
    SELECT_CANDIDATE = "select_candidate"
    SET_SCOPE = "set_scope"
    PRESERVE_CANDIDATES = "preserve_candidates"
    APPLY_ASSUMPTION = "apply_assumption"


# ── Configuration / Budgets ───────────────────────────────────────────────


class ResolutionBudget(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_lookups_per_ambiguity: int = Field(default=3, ge=1, le=20)
    max_candidates_per_ambiguity: int = Field(default=20, ge=1, le=100)
    max_total_candidates: int = Field(default=50, ge=1, le=250)
    max_clarification_options: int = Field(default=5, ge=2, le=10)
    max_preserve_multiple: int = Field(default=3, ge=2, le=5)
    max_clarification_attempts: int = Field(default=2, ge=1, le=5)
    clarification_ttl_seconds: int = Field(default=900, ge=30, le=86400)
    allow_semantic_adjudication: bool = False
    max_llm_calls: int = Field(default=1, ge=0, le=1)
    auto_resolve_min_score: float = Field(default=0.80, ge=0.0, le=1.0)
    auto_resolve_min_margin: float = Field(default=0.18, ge=0.0, le=1.0)


# ── Input Contract ────────────────────────────────────────────────────────


class AmbiguityResolutionInput(BaseModel):
    """Immutable input handed to Node 11 from Nodes 1-10 and runtime context."""

    model_config = ConfigDict(frozen=True)

    request_id: str
    turn_id: str = ""
    original_query: str
    normalized_query: str
    understanding: SemanticUnderstandingResult
    detected_scripts: frozenset[str] = frozenset({"latin"})
    language_hint: str = "en"
    protected_spans: tuple[ProtectedSpan, ...] = ()
    selected_history: tuple[HistoryMessage, ...] = ()
    thread_summary: str | None = None
    academic_scope: AcademicScopeSnapshot | None = None
    authorization_scope: AuthorizationScope = Field(default_factory=AuthorizationScope)
    domain_route_hint: str = "public_rag"
    is_calendar_domain: bool = False
    is_pulse_domain: bool = False
    has_pending_calendar_task: bool = False
    has_action_intent: bool = False
    privacy_status: str = "clear"
    prohibited_actions: tuple[str, ...] = ()
    precheck_reason_codes: tuple[str, ...] = ()
    reference_date: str | None = None
    faculty_initials_choices: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    budget: ResolutionBudget = Field(default_factory=ResolutionBudget)


# ── Stage 11.1 & 11.2: Inventory & Classification ─────────────────────────


class InventoryAmbiguityRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    ambiguity_id: str
    source_stage: str
    condition: UnresolvedCondition
    ambiguity_type: AmbiguityType
    mention: str
    normalized_mention: str
    parent_question_id: str = "Q1"
    subquery_ids: tuple[str, ...] = ()
    entity_mention_id: str | None = None
    reference_id: str | None = None
    upstream_candidates: tuple[str, ...] = ()
    requested_attributes: tuple[str, ...] = ()
    reason: str = ""
    is_blocking_candidate: bool = True


# ── Stage 11.3 & 11.4: Evidence, Candidates & Ranking ─────────────────────


class ResolutionEvidence(BaseModel):
    model_config = ConfigDict(frozen=True)

    evidence_id: str
    source_kind: str  # "explicit_query", "academic_scope", "selected_history", "thread_summary", "entity_index", "faculty_initials", "course_metadata", "joint_constraint"
    source_id: str | None = None
    relation: EvidenceRelation = EvidenceRelation.COMPATIBLE
    weight: float = 0.0
    detail: str = ""
    verified: bool = False


class RankedCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    candidate_id: str
    entity_type: str
    canonical_name: str
    display_label: str = ""
    compatibility: CandidateCompatibility = CandidateCompatibility.COMPATIBLE
    score: float = 0.0
    evidence_tier: int = 5  # 1=explicit_query, 2=verified_scope, 3=prior_turn, 4=index_exact_alias, 5=fuzzy/weak
    matching_method: str = "unknown"
    authorization_scope: tuple[str, ...] = ("public",)
    metadata: dict[str, Any] = Field(default_factory=dict)
    evidence: tuple[ResolutionEvidence, ...] = ()
    incompatibility_reasons: tuple[str, ...] = ()
    unknown_constraints: tuple[str, ...] = ()


class CandidateSetAssessment(BaseModel):
    model_config = ConfigDict(frozen=True)

    ambiguity_id: str
    candidates: tuple[RankedCandidate, ...] = ()
    compatible_candidates: tuple[RankedCandidate, ...] = ()
    coverage: CandidateCoverage = CandidateCoverage.NO_KNOWN_CANDIDATES
    top_score: float = 0.0
    second_score: float = 0.0
    score_margin: float = 0.0
    truncated: bool = False
    lookups_performed: int = 0
    total_authorized_found: int = 0
    joint_constrained: bool = False
    diagnostics: tuple[str, ...] = ()


# ── Stage 11.5 & 11.6: Materiality, Risk, Decision & Patches ─────────────


class ResolutionPatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    patch_id: str
    ambiguity_id: str
    operation: PatchOperation
    target_kind: Literal["reference", "entity_mention", "requirement", "scope", "frame"]
    target_id: str
    parent_question_id: str = "Q1"
    subquery_ids: tuple[str, ...] = ()
    previous_value: str | None = None
    resolved_value: str | None = None
    resolved_canonical_id: str | None = None
    preserved_candidates: tuple[str, ...] = ()
    rationale: str = ""


class AssumptionRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    assumption_id: str
    ambiguity_id: str
    parent_question_id: str = "Q1"
    subquery_ids: tuple[str, ...] = ()
    assumed_value: str
    assumed_canonical_id: str | None = None
    disclosure_text: str
    alternatives_noted: tuple[str, ...] = ()
    reason_codes: tuple[str, ...] = ()


class ResolutionRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    ambiguity_id: str
    ambiguity: InventoryAmbiguityRecord
    assessment: CandidateSetAssessment
    materiality: Materiality = Materiality.UNKNOWN
    risk: ResolutionRisk = ResolutionRisk.MODERATE
    decision: ResolutionDecision
    selected_candidate: RankedCandidate | None = None
    preserved_candidates: tuple[RankedCandidate, ...] = ()
    patches: tuple[ResolutionPatch, ...] = ()
    assumption: AssumptionRecord | None = None
    delegated_domain: str | None = None
    reason_codes: tuple[str, ...] = ()
    rationale: str = ""


# ── Stage 11.7: Clarification & Stateful Continuation ────────────────────


class ClarificationOption(BaseModel):
    model_config = ConfigDict(frozen=True)

    option_id: str  # e.g. "opt_1"
    index: int
    label: str
    canonical_id: str | None = None
    entity_type: str = "UNKNOWN"
    aliases: tuple[str, ...] = ()
    description: str = ""
    is_partition_group: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class ClarificationRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    clarification_id: str
    ambiguity_ids: tuple[str, ...] = ()
    parent_question_ids: tuple[str, ...] = ()
    language: str = "en"
    question: str
    options: tuple[ClarificationOption, ...] = ()
    allow_free_text: bool = True
    allow_multiple_selection: bool = False
    is_partitioned: bool = False
    reason_codes: tuple[str, ...] = ()
    attempt_number: int = 1
    max_attempts: int = 2


class PendingClarification(BaseModel):
    model_config = ConfigDict(frozen=True)

    clarification_id: str
    user_id: str
    thread_id: str
    request_id: str
    original_query: str
    status: ClarificationStatus = ClarificationStatus.PENDING
    state_version: int = 1
    attempt_count: int = 1
    max_attempts: int = 2
    allowed_roles_snapshot: tuple[str, ...] = ("public",)
    effective_role_snapshot: str = "public"
    ambiguity_ids: tuple[str, ...] = ()
    clarification_request: ClarificationRequest
    understanding_snapshot: dict[str, Any] = Field(default_factory=dict)
    created_at_epoch: float
    expires_at_epoch: float
    updated_at_epoch: float
    resolved_selection: tuple[str, ...] = ()
    resolution_note: str = ""


class ContinuationAction(str, Enum):
    NONE = "none"
    RESOLVED_SINGLE = "resolved_single"
    RESOLVED_MULTIPLE = "resolved_multiple"
    NEITHER_RECLARIFY = "neither_reclarify"
    CORRECTION_RE_EVALUATE = "correction_re_evaluate"
    CANCELLED = "cancelled"
    SUPERSEDED_TOPIC_CHANGE = "superseded_topic_change"
    EXPIRED = "expired"
    INVALIDATED_AUTH = "invalidated_auth"
    REPLAY_REJECTED = "replay_rejected"
    UNRECOGNIZED_REPLY = "unrecognized_reply"
    ATTEMPT_LIMIT_REACHED = "attempt_limit_reached"


class ContinuationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    matched_pending: bool = False
    action: ContinuationAction = ContinuationAction.NONE
    clarification_id: str | None = None
    selected_options: tuple[ClarificationOption, ...] = ()
    free_text_value: str | None = None
    updated_pending: PendingClarification | None = None
    user_message: str | None = None
    reason_codes: tuple[str, ...] = ()


# ── Per-Requirement & Final Output Contract ───────────────────────────────


class RequirementResolution(BaseModel):
    model_config = ConfigDict(frozen=True)

    requirement_id: str
    parent_question_id: str
    original_query: str
    resolved_query: str
    status: RequirementStatus
    decision: ResolutionDecision
    risk: ResolutionRisk = ResolutionRisk.LOW
    blocking_ambiguity_ids: tuple[str, ...] = ()
    blocking_dependency_ids: tuple[str, ...] = ()
    applied_patch_ids: tuple[str, ...] = ()
    assumptions: tuple[AssumptionRecord, ...] = ()
    preserved_candidate_ids: tuple[str, ...] = ()
    delegated_domain: str | None = None
    reason_codes: tuple[str, ...] = ()


class ResolutionDiagnostics(BaseModel):
    model_config = ConfigDict(frozen=True)

    request_id: str
    ambiguities_found: int = 0
    ambiguities_auto_resolved: int = 0
    ambiguities_assumed: int = 0
    ambiguities_preserved_multiple: int = 0
    ambiguities_deferred: int = 0
    ambiguities_clarification_needed: int = 0
    ambiguities_delegated: int = 0
    total_lookups: int = 0
    total_candidates_inspected: int = 0
    candidate_budget_truncated: bool = False
    llm_calls: int = 0
    latency_ms: float = 0.0
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)
    continuation_action: str = "none"
    notes: tuple[str, ...] = ()


class AmbiguityResolutionResult(BaseModel):
    """Authoritative output of Node 11 handed to Node 12+ and AuraChatGraph."""

    model_config = ConfigDict(frozen=True)

    schema_version: str = NODE11_SCHEMA_VERSION
    request_id: str
    overall_decision: ResolutionDecision
    original_understanding: SemanticUnderstandingResult
    reconciled_understanding: SemanticUnderstandingResult
    resolutions: tuple[ResolutionRecord, ...] = ()
    requirement_resolutions: tuple[RequirementResolution, ...] = ()
    patches: tuple[ResolutionPatch, ...] = ()
    assumptions: tuple[AssumptionRecord, ...] = ()
    clarification: ClarificationRequest | None = None
    pending_clarification: PendingClarification | None = None
    continuation: ContinuationResult | None = None
    delegated_domain: str | None = None
    ready_requirement_ids: tuple[str, ...] = ()
    blocked_requirement_ids: tuple[str, ...] = ()
    reason_codes: tuple[str, ...] = ()
    diagnostics: ResolutionDiagnostics

    @property
    def needs_clarification(self) -> bool:
        return self.clarification is not None and self.overall_decision in (
            ResolutionDecision.ASK_CLARIFICATION,
            ResolutionDecision.PARTIAL_CONTINUE,
        )

    @property
    def is_blocked(self) -> bool:
        return self.overall_decision == ResolutionDecision.ASK_CLARIFICATION and not self.ready_requirement_ids

    @property
    def has_ready_requirements(self) -> bool:
        return bool(self.ready_requirement_ids)
