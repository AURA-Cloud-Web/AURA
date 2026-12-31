"""Node 17: Unified Execution Routing and Grounded Response Engine — Core Schemas."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Set


NODE17_SCHEMA_VERSION = "17.0.0"


class ExecutionRoute(str, Enum):
    PUBLIC_RAG = "public_rag"
    PERSONAL_DATA = "personal_data"
    TIMETABLE = "timetable"
    CALENDAR = "calendar"
    CAMPUS_PULSE = "campus_pulse"
    TRANSFORMATION = "transformation"


class ExecutionSemantics(str, Enum):
    READ_ONLY = "read_only"
    PURE_TRANSFORMATION = "pure_transformation"
    IDEMPOTENT_MUTATION = "idempotent_mutation"
    NON_IDEMPOTENT_MUTATION = "non_idempotent_mutation"
    EXTERNALLY_OBSERVABLE_ACTION = "externally_observable_action"


class ExecutionStatus(str, Enum):
    SUCCESS = "success"
    PARTIAL = "partial"
    NO_EVIDENCE = "no_evidence"
    FAILED = "failed"
    DEFERRED = "deferred"
    BLOCKED = "blocked"
    BLOCKED_BY_DEPENDENCY = "blocked_by_dependency"
    CLARIFICATION_REQUIRED = "clarification_required"
    EXECUTION_UNCERTAIN = "execution_uncertain"
    OUT_OF_SCOPE = "out_of_scope"
    CANCELLED = "cancelled"


class SideEffectState(str, Enum):
    NOT_APPLICABLE = "not_applicable"
    NOT_STARTED = "not_started"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    IN_PROGRESS = "in_progress"
    CONFIRMED_SUCCESS = "confirmed_success"
    CONFIRMED_FAILURE = "confirmed_failure"
    UNKNOWN_OUTCOME = "unknown_outcome"


class CompletenessStatus(str, Enum):
    VERIFIED_COMPLETE = "verified_complete"
    BEST_EFFORT = "best_effort"
    INCOMPLETE = "incomplete"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class ApplicabilityStatus(str, Enum):
    APPLICABLE = "applicable"
    PARTIALLY_APPLICABLE = "partially_applicable"
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"
    CONFLICTING = "conflicting"


class EvidenceSupportStatus(str, Enum):
    SUPPORTED = "supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    UNSUPPORTED = "unsupported"
    CONTRADICTED = "contradicted"
    UNVERIFIABLE = "unverifiable"


class EvidenceSufficiencyStatus(str, Enum):
    SUFFICIENT = "sufficient"
    PARTIALLY_SUFFICIENT = "partially_sufficient"
    INSUFFICIENT = "insufficient"
    CONFLICTING = "conflicting"
    UNAVAILABLE = "unavailable"
    NOT_APPLICABLE = "not_applicable"


class ClaimSupportStatus(str, Enum):
    ENTAILED = "entailed"
    PARTIALLY_ENTAILED = "partially_entailed"
    CONTRADICTED = "contradicted"
    UNSUPPORTED = "unsupported"
    UNCERTAIN = "uncertain"


class GenerationMode(str, Enum):
    DETERMINISTIC_RENDERING = "deterministic_rendering"
    GROUNDED_SYNTHESIS = "grounded_synthesis"
    HYBRID_COMPOSITION = "hybrid_composition"


class ValidationSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class ResponseValidationStatus(str, Enum):
    VALID = "valid"
    VALID_WITH_WARNINGS = "valid_with_warnings"
    REPAIR_REQUIRED = "repair_required"
    SAFE_PARTIAL_REQUIRED = "safe_partial_required"
    SECURITY_BLOCKED = "security_blocked"
    FAILED = "failed"


class ResponseStatus(str, Enum):
    SUCCESS = "success"
    PARTIAL_SUCCESS = "partial_success"
    CLARIFICATION_REQUIRED = "clarification_required"
    OUT_OF_SCOPE = "out_of_scope"
    ACCESS_DENIED = "access_denied"
    EXECUTION_UNCERTAIN = "execution_uncertain"
    FAILED = "failed"
    CANCELLED = "cancelled"


# ---------------------------------------------------------------------------
# Stage 17.1 & 17.2: Contracts, Authorization & Integrity Gate
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AuthorizationScope:
    user_id: str
    role: str = "student"
    auth_fingerprint: str = ""
    authorized_folders: frozenset[str] = field(default_factory=frozenset)
    allow_personal_data: bool = True
    allow_calendar_write: bool = True
    allow_campus_pulse_write: bool = True
    target_user_id: Optional[str] = None
    verified_by_server: bool = True
    # Only the internal graph adapter supplies evidence after per-document
    # authorization. External adapters must provide explicit folder grants.
    prefiltered_corpus: bool = False

    def accepts_evidence(self, evidence) -> bool:
        if not evidence.authorized_at_runtime:
            return False
        if evidence.source_type != "kb_document" and not evidence.provenance.folder:
            return True
        return self.prefiltered_corpus or bool(
            evidence.provenance.folder and evidence.provenance.folder in self.authorized_folders
        )


@dataclass
class RequestBudget:
    remaining_model_calls: int = 3
    max_model_calls: int = 3
    remaining_tokens: int = 16000
    remaining_seconds: float = 30.0
    max_concurrency: int = 4
    semantic_verification_calls_used: int = 0
    max_semantic_verification_calls: int = 1
    response_repair_calls_used: int = 0
    max_response_repair_calls: int = 1
    cancelled: bool = False
    client_connected: bool = True


@dataclass(frozen=True)
class VariableBinding:
    name: str
    source_requirement_id: str
    source_field: str
    required: bool = True
    expected_type: str = "str"


@dataclass(frozen=True)
class ExecutionUnit:
    requirement_id: str
    parent_question_id: str
    text: str
    route: ExecutionRoute
    operation: str = "query"
    entity_refs: tuple[str, ...] = ()
    constraint_refs: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()
    input_bindings: tuple[VariableBinding, ...] = ()
    plan_revision: int = 1
    plan_digest: str = ""
    requires_confirmation: bool = False
    confirmed_by_user: bool = False
    confirmation_digest: str = ""
    completeness_required: bool = False
    execution_semantics: ExecutionSemantics = ExecutionSemantics.READ_ONLY
    target_user_id: Optional[str] = None
    selected_folders: tuple[str, ...] = ()
    academic_year: Optional[str] = None
    semester: Optional[str] = None
    admission_batch: Optional[str] = None
    programme: Optional[str] = None
    required_attributes: tuple[str, ...] = ()
    negations: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()
    comparison_targets: tuple[str, ...] = ()
    idempotency_key: Optional[str] = None
    action_parameters: Dict[str, Any] = field(default_factory=dict)
    dedup_key: Optional[str] = None


@dataclass(frozen=True)
class RequirementDisposition:
    requirement_id: str
    parent_question_id: str
    text: str
    executable: bool
    initial_status: ExecutionStatus
    reason: str = ""
    unit: Optional[ExecutionUnit] = None


@dataclass(frozen=True)
class TrustedPlanApproval:
    request_id: str
    thread_id: str
    user_id: str
    plan_revision: int
    plan_digest: str
    approved_requirement_ids: frozenset[str]
    node13_approved: bool = True
    node15_approved_ids: frozenset[str] = field(default_factory=frozenset)
    server_issued: bool = True


@dataclass(frozen=True)
class ExecutionInput:
    request_id: str
    thread_id: str
    original_query: str
    normalized_query: str
    authorization_scope: AuthorizationScope
    request_budget: RequestBudget
    dispositions: tuple[RequirementDisposition, ...]
    trusted_approval: Optional[TrustedPlanApproval] = None
    response_language: str = "en"
    output_format: str = "prose"
    prior_grounded_context: str = ""
    prior_grounded_authorized: bool = True
    recovery_result: Any = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    schema_version: str = NODE17_SCHEMA_VERSION


@dataclass(frozen=True)
class ExecutionContract:
    execution_input: ExecutionInput
    executable_units: tuple[ExecutionUnit, ...]
    non_executable_dispositions: tuple[RequirementDisposition, ...]
    all_requirement_ids: tuple[str, ...]
    plan_revision: int
    plan_digest: str
    created_at_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


@dataclass(frozen=True)
class GateCheckResult:
    approved: bool
    approved_unit_ids: frozenset[str] = field(default_factory=frozenset)
    rejected_units: Dict[str, tuple[ExecutionStatus, str]] = field(default_factory=dict)
    blocking_reasons: tuple[str, ...] = ()
    security_violation: bool = False
    latency_ms: float = 0.0


# ---------------------------------------------------------------------------
# Stage 17.3, 17.4 & 17.5: Routing, Scheduling & Execution Results
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ExecutorCapabilities:
    route: ExecutionRoute
    supported_operations: frozenset[str]
    supports_writes: bool = False
    requires_auth: bool = False
    requires_confirmation_for_writes: bool = True
    supports_dependency_bindings: bool = True
    supports_idempotency: bool = False
    supports_cancellation: bool = True
    retry_safe_reads: bool = True
    supports_structured_output: bool = True
    supports_authoritative_enumeration: bool = False


@dataclass
class ExecutionContext:
    request_id: str
    thread_id: str
    authorization_scope: AuthorizationScope
    budget: RequestBudget
    resolved_bindings: Dict[str, Any] = field(default_factory=dict)
    prior_grounded_context: str = ""
    prior_grounded_authorized: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EvidenceProvenance:
    source_type: str  # kb_document, structured_record, tool_result, prior_conversation, deterministic_derivation
    document_id: Optional[str] = None
    chunk_id: Optional[str] = None
    title: str = ""
    folder: Optional[str] = None
    source_url: Optional[str] = None
    url_verified: bool = False
    policy_version: Optional[str] = None
    authority_rank: int = 1  # Higher = more authoritative (e.g. official ordinance > notice)
    effective_from: Optional[str] = None
    effective_until: Optional[str] = None
    supersedes_id: Optional[str] = None


@dataclass
class EvidenceRecord:
    evidence_id: str
    requirement_id: str
    content: str
    source_type: str
    provenance: EvidenceProvenance
    entity_refs: List[str] = field(default_factory=list)
    supported_attributes: List[str] = field(default_factory=list)
    academic_year: Optional[str] = None
    semester: Optional[str] = None
    admission_batch: Optional[str] = None
    applicable_programmes: List[str] = field(default_factory=list)
    curriculum_version: Optional[str] = None
    applicability_status: ApplicabilityStatus = ApplicabilityStatus.UNKNOWN
    support_status: EvidenceSupportStatus = EvidenceSupportStatus.UNVERIFIABLE
    authorized_at_runtime: bool = False
    applicability_reasons: List[str] = field(default_factory=list)


@dataclass
class ExecutionResult:
    requirement_id: str
    parent_question_id: str
    route: Optional[ExecutionRoute]
    status: ExecutionStatus
    structured_data: Optional[Dict[str, Any]] = None
    evidence_records: List[EvidenceRecord] = field(default_factory=list)
    evidence_refs: List[str] = field(default_factory=list)
    produced_bindings: Dict[str, Any] = field(default_factory=dict)
    completeness: CompletenessStatus = CompletenessStatus.NOT_APPLICABLE
    side_effect_status: SideEffectState = SideEffectState.NOT_APPLICABLE
    failure_refs: List[str] = field(default_factory=list)
    user_notice: str = ""
    latency_ms: float = 0.0
    external_reference_id: Optional[str] = None


# ---------------------------------------------------------------------------
# Stage 17.6: Evidence Verification & Claim-Evidence Graph
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SourceConflict:
    requirement_id: str
    evidence_id_a: str
    evidence_id_b: str
    attribute: str
    description: str
    resolved_by_authority: bool = False
    winning_evidence_id: Optional[str] = None


@dataclass
class GroundedClaim:
    claim_id: str
    requirement_id: str
    claim_text: str
    evidence_refs: List[str] = field(default_factory=list)
    support_status: ClaimSupportStatus = ClaimSupportStatus.UNCERTAIN
    derivation_refs: List[str] = field(default_factory=list)
    is_factual: bool = True


@dataclass
class EvidenceVerificationReport:
    verified_evidence: Dict[str, EvidenceRecord] = field(default_factory=dict)
    rejected_evidence_ids: Dict[str, str] = field(default_factory=dict)
    sufficiency_by_requirement: Dict[str, EvidenceSufficiencyStatus] = field(default_factory=dict)
    completeness_by_requirement: Dict[str, CompletenessStatus] = field(default_factory=dict)
    conflicts: List[SourceConflict] = field(default_factory=list)
    recoverable_gaps: Dict[str, List[str]] = field(default_factory=dict)
    latency_ms: float = 0.0


# ---------------------------------------------------------------------------
# Stages 17.7 - 17.10: Response Plan, Citations, Validation, Final Output
# ---------------------------------------------------------------------------

@dataclass
class Citation:
    citation_id: str
    evidence_id: str
    title: str
    document_id: Optional[str] = None
    academic_year: Optional[str] = None
    policy_version: Optional[str] = None
    source_url: Optional[str] = None
    claim_ids: List[str] = field(default_factory=list)


@dataclass
class ResponseSection:
    section_id: str
    requirement_id: str
    parent_question_id: str
    title: str
    content: str
    status: ExecutionStatus
    generation_mode: GenerationMode
    evidence_refs: List[str] = field(default_factory=list)
    citation_ids: List[str] = field(default_factory=list)
    claims: List[GroundedClaim] = field(default_factory=list)
    completeness: CompletenessStatus = CompletenessStatus.NOT_APPLICABLE
    side_effect_status: SideEffectState = SideEffectState.NOT_APPLICABLE
    limitations: List[str] = field(default_factory=list)


@dataclass
class ResponsePlan:
    original_query: str
    response_language: str
    output_format: str
    sections: List[ResponseSection] = field(default_factory=list)
    clarification_refs: List[str] = field(default_factory=list)
    limitation_refs: List[str] = field(default_factory=list)
    citation_policy: str = "strict_authorized"
    completeness_status: CompletenessStatus = CompletenessStatus.NOT_APPLICABLE
    generation_mode: GenerationMode = GenerationMode.DETERMINISTIC_RENDERING
    allowed_evidence_ids: Set[str] = field(default_factory=set)
    assumptions: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class ResponseValidationIssue:
    issue_id: str
    code: str
    severity: ValidationSeverity
    message: str
    requirement_id: Optional[str] = None
    claim_id: Optional[str] = None
    citation_id: Optional[str] = None
    field_path: Optional[str] = None
    evidence_refs: tuple[str, ...] = ()
    blocking: bool = True
    repairable: bool = False


@dataclass
class ResponseValidationReport:
    status: ResponseValidationStatus
    issues: List[ResponseValidationIssue] = field(default_factory=list)
    semantic_verification_used: bool = False
    latency_ms: float = 0.0

    @property
    def blocking_issues(self) -> List[ResponseValidationIssue]:
        return [i for i in self.issues if i.blocking]


@dataclass(frozen=True)
class RequirementOutcome:
    requirement_id: str
    parent_question_id: str
    status: ExecutionStatus
    route: Optional[ExecutionRoute] = None
    completeness: CompletenessStatus = CompletenessStatus.NOT_APPLICABLE
    side_effect_status: SideEffectState = SideEffectState.NOT_APPLICABLE
    citation_ids: tuple[str, ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class ExecutionOutcome:
    requirement_id: str
    route: ExecutionRoute
    operation: str
    side_effect_status: SideEffectState
    external_reference_id: Optional[str] = None
    message: str = ""


@dataclass(frozen=True)
class ResponseLimitation:
    requirement_id: Optional[str]
    code: str
    message: str


@dataclass(frozen=True)
class ClarificationRequest:
    requirement_ids: tuple[str, ...]
    prompt: str


@dataclass(frozen=True)
class CacheEligibilityDecision:
    eligible: bool
    reason_codes: tuple[str, ...] = ()
    authorization_scope_fingerprint: Optional[str] = None
    evidence_version_refs: tuple[str, ...] = ()
    time_sensitive: bool = False
    contains_personal_data: bool = False
    contains_side_effect_result: bool = False


@dataclass
class ResponseDiagnostics:
    contract_latency_ms: float = 0.0
    gate_latency_ms: float = 0.0
    routing_latency_ms: float = 0.0
    scheduler_latency_ms: float = 0.0
    executor_latency_by_route_ms: Dict[str, float] = field(default_factory=dict)
    evidence_verification_latency_ms: float = 0.0
    generation_latency_ms: float = 0.0
    validation_latency_ms: float = 0.0
    repair_latency_ms: float = 0.0
    time_to_first_safe_content_ms: float = 0.0
    total_latency_ms: float = 0.0
    model_calls_used: int = 0
    routing_llm_calls: int = 0
    semantic_verification_calls: int = 0
    response_repair_calls: int = 0
    dependency_failures: int = 0
    recovery_invocations: int = 0
    citation_validation_failures: int = 0
    unsupported_claims_detected: int = 0
    duplicate_actions_prevented: int = 0
    generation_mode: str = GenerationMode.DETERMINISTIC_RENDERING.value
    schema_version: str = NODE17_SCHEMA_VERSION


@dataclass
class FinalResponse:
    request_id: str
    status: ResponseStatus
    answer: str
    sections: List[ResponseSection] = field(default_factory=list)
    citations: List[Citation] = field(default_factory=list)
    requirement_outcomes: List[RequirementOutcome] = field(default_factory=list)
    clarification: Optional[ClarificationRequest] = None
    execution_outcomes: List[ExecutionOutcome] = field(default_factory=list)
    limitations: List[ResponseLimitation] = field(default_factory=list)
    cache_eligibility: CacheEligibilityDecision = field(
        default_factory=lambda: CacheEligibilityDecision(eligible=False, reason_codes=("default_conservative",))
    )
    diagnostics: ResponseDiagnostics = field(default_factory=ResponseDiagnostics)
    schema_version: str = NODE17_SCHEMA_VERSION
    validation: Optional[ResponseValidationReport] = field(default=None, repr=False)

    def accounted_requirement_ids(self) -> Set[str]:
        return {o.requirement_id for o in self.requirement_outcomes}
