"""Typed Pydantic v2 contracts for AURA Node 13: Multi-Layer Semantic Plan Validation Engine (MSPVE)."""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from pipeline.ambiguity.schemas import AmbiguityResolutionResult
from pipeline.folder_selection.schemas import AuthorizedFolderView, FolderSelectionResult
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    HistoryMessage,
    ProtectedSpan,
    SemanticUnderstandingResult,
    UpstreamCompoundSnapshot,
    UpstreamIntentSnapshot,
    UpstreamPrecheckSnapshot,
)

from .issue_codes import IssueCode, RepairCategory


NODE13_SCHEMA_VERSION = "1.0"
DEFAULT_CAPABILITY_VERSION = "planned_retrieval_v1"


# ── Core Enums ────────────────────────────────────────────────────────────


class CheckStatus(str, Enum):
    """Explicit tri-state + applicability status for every validation check."""

    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"
    NOT_RUN = "not_run"


class ValidationStatus(str, Enum):
    """Final validation decision ordered by strict security/safety precedence."""

    VALID = "valid"
    VALID_WITH_WARNINGS = "valid_with_warnings"
    REPAIR_REQUIRED = "repair_required"
    CLARIFICATION_REQUIRED = "clarification_required"
    SECURITY_BLOCKED = "security_blocked"
    FALLBACK_REQUIRED = "fallback_required"


class ValidationSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class RequirementCoverageStatus(str, Enum):
    COVERED = "covered"
    PARTIALLY_COVERED = "partially_covered"
    MISSING = "missing"
    BLOCKED = "blocked"
    DEFERRED = "deferred"
    DELEGATED = "delegated"
    UNVERIFIABLE = "unverifiable"


class ConstraintPreservationStatus(str, Enum):
    PRESERVED = "preserved"
    EQUIVALENT = "equivalent"
    REPLACED_BY_USER = "replaced_by_user"
    REMOVED_BY_USER = "removed_by_user"
    LOST = "lost"
    CONTRADICTED = "contradicted"
    UNSUPPORTED_ADDITION = "unsupported_addition"
    UNVERIFIABLE = "unverifiable"


class SemanticRelation(str, Enum):
    ENTAILED = "entailed"
    CONTRADICTED = "contradicted"
    PARTIALLY_ENTAILED = "partially_entailed"
    UNSUPPORTED = "unsupported"
    UNCERTAIN = "uncertain"


# ── Executor Capabilities & Config ────────────────────────────────────────


class ExecutorCapabilities(BaseModel):
    """Grounded runtime capabilities of AURA's retrieval executor (`planned_retrieval.py`)."""

    model_config = ConfigDict(frozen=True)

    capability_version: str = DEFAULT_CAPABILITY_VERSION
    max_subqueries: int = Field(default=6, ge=1, le=20)
    max_dependency_depth: int = Field(default=3, ge=0, le=10)
    max_expansion_rounds: int = Field(default=2, ge=0, le=5)
    max_total_operations: int = Field(default=12, ge=1, le=50)
    supports_hierarchical_folders: bool = True
    supports_hard_restriction: bool = True
    supports_deferred_binding: bool = True
    supports_complete_enumeration: bool = True
    supported_enumeration_types: tuple[str, ...] = (
        "programme",
        "program",
        "course",
        "faculty",
        "policy",
        "event",
        "club",
        "facility",
        "general",
    )
    supports_graph_lite: bool = True
    supports_hybrid_rerank: bool = True


class PlanValidationConfig(BaseModel):
    """Runtime configuration for Node 13 PlanValidationEngine."""

    model_config = ConfigDict(frozen=True)

    allow_semantic_adjudication: bool = False
    max_llm_calls: int = Field(default=1, ge=0, le=1)
    adjudication_timeout_seconds: float = Field(default=4.0, gt=0.1, le=30.0)
    strict_registry_version: bool = True
    allow_partial_continuation: bool = True
    fail_closed_on_missing_auth: bool = True
    max_primary_boost: float = Field(default=3.0, ge=1.0, le=10.0)
    max_secondary_boost: float = Field(default=2.5, ge=1.0, le=10.0)
    min_lexical_overlap_for_entailment: float = Field(default=0.22, ge=0.0, le=1.0)


# ── Stage 13.1: Input Contract ────────────────────────────────────────────


class IntentSignature(BaseModel):
    """Independent semantic signature derived from original user query + Nodes 2-6."""

    model_config = ConfigDict(frozen=True)

    primary_intent: str = "public_rag"
    domain_route: str = "public_rag"
    action_polarity: Literal["read", "write", "transform", "unknown"] = "read"
    target_scope: str = "public"
    is_personal_target: bool = False
    is_compound: bool = False
    is_comparison: bool = False
    completeness_required: bool = False
    comparison_targets: tuple[str, ...] = ()
    requested_attributes: tuple[str, ...] = ()
    negation_markers: tuple[str, ...] = ()
    exclusion_terms: tuple[str, ...] = ()
    boolean_operators: tuple[str, ...] = ()
    academic_years: tuple[str, ...] = ()
    admission_batches: tuple[str, ...] = ()
    calendar_years: tuple[str, ...] = ()
    semesters: tuple[str, ...] = ()
    course_codes: tuple[str, ...] = ()
    programmes: tuple[str, ...] = ()
    language_hint: str = "en"
    detected_scripts: frozenset[str] = frozenset({"latin"})


class PlanValidationInput(BaseModel):
    """Immutable input handed to Node 13 PlanValidationEngine."""

    model_config = ConfigDict(frozen=True)

    request_id: str
    turn_id: str = ""
    plan_revision: int = Field(default=1, ge=1)
    original_query: str
    normalized_query: str = ""
    language_hint: str = "en"
    detected_scripts: frozenset[str] = frozenset({"latin"})
    protected_spans: tuple[ProtectedSpan, ...] = ()
    selected_history: tuple[HistoryMessage, ...] = ()

    # Independent upstream references (Nodes 2-11)
    compound_result: UpstreamCompoundSnapshot = Field(default_factory=UpstreamCompoundSnapshot)
    intent_result: UpstreamIntentSnapshot = Field(default_factory=UpstreamIntentSnapshot)
    precheck_result: UpstreamPrecheckSnapshot = Field(default_factory=UpstreamPrecheckSnapshot)
    understanding_result: SemanticUnderstandingResult | None = None
    ambiguity_result: AmbiguityResolutionResult | None = None

    # Candidate retrieval plan (Node 12)
    folder_selection: FolderSelectionResult | None = None

    # Trusted runtime state
    authorization_scope: AuthorizationScope | None = None
    academic_scope: AcademicScopeSnapshot | None = None
    authorized_folder_view: AuthorizedFolderView | None = None
    current_registry_version: str | None = None
    executor_capabilities: ExecutorCapabilities = Field(default_factory=ExecutorCapabilities)
    reference_date: str | None = None
    has_pending_calendar_task: bool = False
    remaining_llm_budget: int = Field(default=1, ge=0)


# ── Per-Requirement Trace, Issues & Check Results ─────────────────────────


class RequirementTrace(BaseModel):
    """Per-requirement semantic traceability matrix entry (Stage 13.3)."""

    model_config = ConfigDict(frozen=True)

    requirement_id: str
    parent_question_id: str = "Q1"
    coverage_status: RequirementCoverageStatus
    is_mandatory: bool = True
    is_supporting_retrieval: bool = False
    mapped_plan_requirement_ids: tuple[str, ...] = ()
    covered_attributes: tuple[str, ...] = ()
    missing_attributes: tuple[str, ...] = ()
    covered_entities: tuple[str, ...] = ()
    missing_entities: tuple[str, ...] = ()
    constraint_statuses: dict[str, ConstraintPreservationStatus] = Field(default_factory=dict)
    provenance_note: str = ""


class ValidationIssue(BaseModel):
    """Structured, actionable, privacy-safe validation finding."""

    model_config = ConfigDict(frozen=True)

    issue_id: str
    code: IssueCode
    layer: str
    severity: ValidationSeverity
    blocking: bool
    repairable: bool
    suggested_repair_type: RepairCategory = RepairCategory.NONE
    requirement_ids: tuple[str, ...] = ()
    field_path: str = ""
    message: str
    evidence_summary: str = ""
    is_security: bool = False
    requires_clarification: bool = False
    requires_fallback: bool = False


class ValidationCheckResult(BaseModel):
    """Outcome of a single named validation check in one of the 8 verification layers."""

    model_config = ConfigDict(frozen=True)

    check_id: str
    layer: str
    status: CheckStatus
    issue_ids: tuple[str, ...] = ()
    detail: str = ""
    latency_ms: float = 0.0


class SemanticAdjudicationOutcome(BaseModel):
    """Structured result of optional Stage 13.9 bounded semantic adjudication."""

    model_config = ConfigDict(frozen=True)

    invoked: bool = False
    eligible: bool = False
    skip_reason: str | None = None
    relation: SemanticRelation | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    contradicted_clauses: tuple[str, ...] = ()
    unsupported_additions: tuple[str, ...] = ()
    missing_clauses: tuple[str, ...] = ()
    reasoning_summary: str = ""
    llm_calls: int = 0
    latency_ms: float = 0.0
    failure_code: IssueCode | None = None


class PlanIntegrityBinding(BaseModel):
    """Cryptographic binding verified by ExecutionGate prior to retrieval execution."""

    model_config = ConfigDict(frozen=True)

    request_id: str
    plan_revision: int
    plan_digest: str
    authorization_fingerprint: str
    registry_version: str
    executor_capability_version: str


class Node14RepairHandoff(BaseModel):
    """Structured non-mutating repair handoff for downstream Node 14."""

    model_config = ConfigDict(frozen=True)

    repair_required: bool = False
    priority_categories: tuple[RepairCategory, ...] = ()
    affected_requirement_ids: tuple[str, ...] = ()
    approved_subset_ids: tuple[str, ...] = ()
    blocking_issue_codes: tuple[str, ...] = ()
    non_negotiable_invariants: tuple[str, ...] = (
        "authorization_scope",
        "personal_target_isolation",
        "action_polarity",
        "protected_spans",
        "explicit_user_constraints",
    )
    sanitized_guidance: tuple[str, ...] = ()


class ValidationDiagnostics(BaseModel):
    model_config = ConfigDict(frozen=True)

    request_id: str
    plan_revision: int = 1
    total_checks: int = 0
    checks_passed: int = 0
    checks_failed: int = 0
    checks_unknown: int = 0
    checks_not_applicable: int = 0
    checks_not_run: int = 0
    safe_to_inspect: bool = True
    security_gate_passed: bool = True
    semantic_adjudication_invoked: bool = False
    llm_calls: int = 0
    latency_ms: float = 0.0
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)
    notes: tuple[str, ...] = ()


class PlanValidationResult(BaseModel):
    """Authoritative output of Node 13 MSPVE handed to ExecutionGate and Node 14."""

    model_config = ConfigDict(frozen=True)

    schema_version: str = NODE13_SCHEMA_VERSION
    request_id: str
    plan_revision: int = 1
    status: ValidationStatus
    integrity: PlanIntegrityBinding
    intent_signature: IntentSignature
    approved_execution_requirement_ids: tuple[str, ...] = ()
    blocked_requirement_ids: tuple[str, ...] = ()
    requirement_traces: tuple[RequirementTrace, ...] = ()
    issues: tuple[ValidationIssue, ...] = ()
    checks: tuple[ValidationCheckResult, ...] = ()
    adjudication: SemanticAdjudicationOutcome = Field(default_factory=SemanticAdjudicationOutcome)
    repair_handoff: Node14RepairHandoff = Field(default_factory=Node14RepairHandoff)
    reason_codes: tuple[str, ...] = ()
    diagnostics: ValidationDiagnostics

    @property
    def is_executable(self) -> bool:
        return self.status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS) or (
            bool(self.approved_execution_requirement_ids)
            and self.status in (ValidationStatus.CLARIFICATION_REQUIRED, ValidationStatus.REPAIR_REQUIRED)
        )

    @property
    def is_fully_valid(self) -> bool:
        return self.status in (ValidationStatus.VALID, ValidationStatus.VALID_WITH_WARNINGS)

    @property
    def blocking_issues(self) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.blocking)
