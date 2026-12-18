"""Schemas and contracts for Node 16: Failure-Aware Adaptive Recovery Engine (FAARE)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple


NODE16_SCHEMA_VERSION = "16.0.0"


class FailureType(str, Enum):
    """Structured failure taxonomy distinguishing infra, semantic, and policy outcomes."""

    # Provider / LLM / Inference
    PROVIDER_RATE_LIMIT = "provider_rate_limit"
    PROVIDER_TIMEOUT = "provider_timeout"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_AUTH_FAILURE = "provider_auth_failure"
    PROVIDER_CONTEXT_OVERFLOW = "provider_context_overflow"
    PROVIDER_ALL_EXHAUSTED = "provider_all_exhausted"

    # Structured Output / Parsing
    MALFORMED_JSON = "malformed_json"
    SCHEMA_MISMATCH = "schema_mismatch"
    TRUNCATED_OUTPUT = "truncated_output"
    DUPLICATE_OR_AMBIGUOUS_PAYLOAD = "duplicate_or_ambiguous_payload"

    # Planning / Validation / Correction / Scope
    PLAN_VALIDATION_UNRECOVERABLE = "plan_validation_unrecoverable"
    CORRECTION_EXHAUSTED = "correction_exhausted"
    CORRECTION_OSCILLATION = "correction_oscillation"
    SCOPE_RECHECK_ALL_REJECTED = "scope_recheck_all_rejected"
    SCOPE_RECHECK_PARTIAL_REJECTED = "scope_recheck_partial_rejected"

    # Retrieval / Search / Knowledge Base
    DENSE_RETRIEVAL_FAILURE = "dense_retrieval_failure"
    LEXICAL_RETRIEVAL_FAILURE = "lexical_retrieval_failure"
    RERANKER_FAILURE = "reranker_failure"
    EMPTY_RETRIEVAL_RESULT = "empty_retrieval_result"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    ENUMERATION_INCOMPLETE = "enumeration_incomplete"

    # External Tools / Side-Effecting Executors
    TOOL_TRANSIENT_FAILURE = "tool_transient_failure"
    TOOL_PERMANENT_FAILURE = "tool_permanent_failure"
    SIDE_EFFECT_UNCERTAIN = "side_effect_uncertain"

    # Budgets / Deadlines / Cancellation / Streaming
    MODEL_BUDGET_EXCEEDED = "model_budget_exceeded"
    TOKEN_BUDGET_EXCEEDED = "token_budget_exceeded"
    REQUEST_DEADLINE_EXCEEDED = "request_deadline_exceeded"
    CLIENT_CANCELLED = "client_cancelled"
    STREAM_INTERRUPTED = "stream_interrupted"

    # Security / Policy / Clarification (Normal policy outcomes, not infra bugs)
    AUTHORIZATION_DENIED = "authorization_denied"
    SAFETY_BLOCKED = "safety_blocked"
    CLARIFICATION_REQUIRED = "clarification_required"
    CONFIRMATION_REQUIRED = "confirmation_required"

    # Infrastructure / Cache / Unknown
    CACHE_BACKEND_FAILURE = "cache_backend_failure"
    UNKNOWN_PIPELINE_FAILURE = "unknown_pipeline_failure"


class FailureDomain(str, Enum):
    """High-level domain classification separating infra, semantic, and policy."""

    INFRASTRUCTURE = "infrastructure"
    SEMANTIC = "semantic"
    POLICY_OUTCOME = "policy_outcome"
    EXECUTION_UNCERTAINTY = "execution_uncertainty"
    BUDGET_OR_CANCELLATION = "budget_or_cancellation"


class Retryability(str, Enum):
    """Whether and how a failure may be retried."""

    TRANSIENT_RETRYABLE = "transient_retryable"
    CONDITIONALLY_RETRYABLE = "conditionally_retryable"
    NON_RETRYABLE = "non_retryable"
    RECONCILE_ONLY = "reconcile_only"


class SideEffectStatus(str, Enum):
    """Observed or inferred state of a potentially side-effecting operation."""

    NO_SIDE_EFFECT = "no_side_effect"
    NOT_DISPATCHED = "not_dispatched"
    DISPATCHED_CONFIRMED = "dispatched_confirmed"
    DISPATCHED_UNCERTAIN = "dispatched_uncertain"
    RECONCILED_COMMITTED = "reconciled_committed"
    RECONCILED_NOT_COMMITTED = "reconciled_not_committed"
    RECONCILED_CONFLICT = "reconciled_conflict"


class OperationKind(str, Enum):
    """Read vs. side-effecting classification of a failed operation."""

    READ_ONLY = "read_only"
    IDEMPOTENT_WRITE = "idempotent_write"
    NON_IDEMPOTENT_WRITE = "non_idempotent_write"
    CONFIRMATION_GATED_WRITE = "confirmation_gated_write"


class Recoverability(str, Enum):
    """Stage 16.4 recoverability verdict."""

    RECOVERABLE = "recoverable"
    CONDITIONALLY_RECOVERABLE = "conditionally_recoverable"
    PARTIALLY_RECOVERABLE = "partially_recoverable"
    REQUIRES_CLARIFICATION = "requires_clarification"
    REQUIRES_RECONCILIATION = "requires_reconciliation"
    NON_RECOVERABLE = "non_recoverable"


class RecoveryStrategy(str, Enum):
    """Deterministic recovery strategies selected by Stage 16.5."""

    PROVIDER_FAILOVER = "provider_failover"
    STRUCTURED_OUTPUT_REPAIR = "structured_output_repair"
    HANDOFF_NODE14_CORRECTION = "handoff_node14_correction"
    DETERMINISTIC_DIRECT_LOOKUP = "deterministic_direct_lookup"
    RETRIEVAL_DEGRADATION = "retrieval_degradation"
    BOUNDED_SCOPE_EXPANSION = "bounded_scope_expansion"
    CHECKPOINT_RESUME = "checkpoint_resume"
    PARTIAL_RESULT_PRESERVATION = "partial_result_preservation"
    RECONCILE_SIDE_EFFECT = "reconcile_side_effect"
    REQUEST_CLARIFICATION = "request_clarification"
    PRESERVE_CONFIRMATION_GATE = "preserve_confirmation_gate"
    IGNORE_OPTIONAL_BACKEND = "ignore_optional_backend"
    CONTROLLED_TERMINAL_FAILURE = "controlled_terminal_failure"
    ABORT_CANCELLED = "abort_cancelled"


class RequirementRecoveryStatus(str, Enum):
    """Per-requirement final accounting status (100% accounting invariant)."""

    SUCCEEDED_BEFORE_FAILURE = "succeeded_before_failure"
    RECOVERED = "recovered"
    RECOVERED_DEGRADED = "recovered_degraded"
    BLOCKED_BY_DEPENDENCY = "blocked_by_dependency"
    BLOCKED_BY_AUTH_OR_POLICY = "blocked_by_auth_or_policy"
    REQUIRES_CLARIFICATION = "requires_clarification"
    REQUIRES_CONFIRMATION = "requires_confirmation"
    UNCERTAIN_SIDE_EFFECT = "uncertain_side_effect"
    FAILED_UNRECOVERABLE = "failed_unrecoverable"
    CANCELLED = "cancelled"


class RecoveryStatus(str, Enum):
    """Overall Node 16 recovery outcome."""

    RECOVERED = "recovered"
    RECOVERED_DEGRADED = "recovered_degraded"
    PARTIALLY_RECOVERED = "partially_recovered"
    CLARIFICATION_REQUIRED = "clarification_required"
    CONFIRMATION_REQUIRED = "confirmation_required"
    RECONCILIATION_PENDING = "reconciliation_pending"
    POLICY_BLOCKED = "policy_blocked"
    TERMINAL_FAILURE = "terminal_failure"
    CANCELLED = "cancelled"


class EvidenceSufficiency(str, Enum):
    """Distinguishes missing KB evidence from retrieval/search engine failure."""

    SUFFICIENT = "sufficient"
    PARTIAL = "partial"
    EMPTY_KB_NO_MATCH = "empty_kb_no_match"
    SEARCH_BACKEND_FAILED = "search_backend_failed"
    ENUMERATION_TRUNCATED = "enumeration_truncated"


class CacheEligibility(str, Enum):
    """Cache eligibility metadata exported to Node 18."""

    ELIGIBLE = "eligible"
    SHORT_TTL_ONLY = "short_ttl_only"
    DO_NOT_CACHE = "do_not_cache"


class DependencyKind(str, Enum):
    """Dependency relationship kinds between requirements."""

    MANDATORY = "mandatory"
    OPTIONAL = "optional"
    ALTERNATIVE = "alternative"
    ATOMIC_COMPARISON = "atomic_comparison"


@dataclass
class FailureEvent:
    """Normalized representation of a failure captured from any pipeline stage."""

    failure_id: str
    stage: str
    failure_type: FailureType
    domain: FailureDomain
    retryability: Retryability
    sanitized_message: str
    exception_class: str = ""
    http_status: Optional[int] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    affected_requirement_ids: List[str] = field(default_factory=list)
    operation_kind: OperationKind = OperationKind.READ_ONLY
    side_effect_status: SideEffectStatus = SideEffectStatus.NO_SIDE_EFFECT
    is_policy_outcome: bool = False
    is_cancelled: bool = False
    raw_output_excerpt: Optional[str] = None
    attempt_index: int = 1
    prior_providers: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    timestamp_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


@dataclass
class RecoveryCheckpoint:
    """Validated intermediate pipeline state snapshot for partial/stage resume."""

    checkpoint_id: str
    stage: str
    request_id: str
    thread_id: str
    user_id: str
    auth_fingerprint: str
    plan_digest: str
    semantic_digest: str
    scope_policy_version: str
    metadata_version: str
    capability_version: str
    completed_requirement_ids: List[str] = field(default_factory=list)
    completed_results: Dict[str, Any] = field(default_factory=dict)
    retrieval_folders: List[str] = field(default_factory=list)
    pending_confirmations: List[Dict[str, Any]] = field(default_factory=list)
    stream_tokens_emitted: int = 0
    created_at_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    payload: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ExecutionRecord:
    """Audit record for a potentially side-effecting tool dispatch."""

    execution_id: str
    requirement_id: str
    tool_name: str
    operation_kind: OperationKind
    idempotency_key: str
    target_resource: str
    side_effect_status: SideEffectStatus
    confirmation_token: Optional[str] = None
    confirmed_by_user: bool = False
    dispatched: bool = False
    external_reference_id: Optional[str] = None
    reconciled: bool = False
    reconciliation_detail: str = ""


@dataclass
class RequirementSpec:
    """Minimal requirement descriptor needed for dependency-aware recovery."""

    requirement_id: str
    text: str
    parent_question_id: Optional[str] = None
    depends_on: List[str] = field(default_factory=list)
    dependency_kinds: Dict[str, DependencyKind] = field(default_factory=dict)
    alternative_group: Optional[str] = None
    comparison_group: Optional[str] = None
    requires_complete_enumeration: bool = False
    authorized: bool = True
    in_scope: bool = True
    operation_kind: OperationKind = OperationKind.READ_ONLY
    explicit_entities: List[str] = field(default_factory=list)
    has_unresolved_pronoun: bool = False
    intent_type: str = "general"


@dataclass
class RecoveryBudgetView:
    """Snapshot of request-wide model, token, latency, and transition budgets."""

    remaining_model_calls: int = 3
    physical_attempts_used: int = 0
    hard_attempt_limit: int = 6
    remaining_tokens: int = 16000
    remaining_seconds: float = 30.0
    recovery_transitions_used: int = 0
    max_recovery_transitions: int = 2
    client_connected: bool = True


@dataclass
class RecoveryAction:
    """Concrete recovery plan chosen by Stage 16.5."""

    strategy: RecoveryStrategy
    target_stage: str
    target_requirement_ids: List[str] = field(default_factory=list)
    preserve_requirement_ids: List[str] = field(default_factory=list)
    invalidated_stages: List[str] = field(default_factory=list)
    degraded_mode: Optional[str] = None
    expansion_folders: List[str] = field(default_factory=list)
    selected_provider: Optional[str] = None
    requires_revalidation: bool = False
    requires_scope_recheck: bool = False
    estimated_model_calls: int = 0
    rationale: str = ""


@dataclass
class RecoveryAttempt:
    """Record of a single executed recovery attempt."""

    attempt_number: int
    strategy: RecoveryStrategy
    signature: str
    succeeded: bool
    semantic_progress: bool
    provider_used: Optional[str] = None
    model_calls_consumed: int = 0
    degraded: bool = False
    detail: str = ""


@dataclass
class RequirementRecoveryResult:
    """Final accounted status for one information requirement."""

    requirement_id: str
    status: RequirementRecoveryStatus
    parent_question_id: Optional[str] = None
    result_payload: Any = None
    degraded: bool = False
    evidence_sufficiency: Optional[EvidenceSufficiency] = None
    blocked_by: List[str] = field(default_factory=list)
    user_notice: str = ""
    side_effect_status: SideEffectStatus = SideEffectStatus.NO_SIDE_EFFECT


@dataclass
class RecoveryResponseDirective:
    """Structured guidance consumed by Node 17 response synthesis."""

    mode: str  # "normal", "degraded", "partial", "clarify", "confirm", "reconcile", "policy_refusal", "terminal_error", "cancelled"
    user_safe_notice: str
    disclose_degradation: bool = False
    disclose_partial_coverage: bool = False
    disclose_incomplete_enumeration: bool = False
    disclose_uncertain_side_effect: bool = False
    missing_requirement_ids: List[str] = field(default_factory=list)
    preserved_requirement_ids: List[str] = field(default_factory=list)
    clarification_prompt: Optional[str] = None
    confirmation_required_ids: List[str] = field(default_factory=list)
    reconciliation_guidance: Optional[str] = None
    streaming_correction_required: bool = False


@dataclass
class RecoveryDiagnostics:
    """Privacy-safe telemetry emitted for Node 19 observability."""

    failure_type: str
    failure_domain: str
    recoverability: str
    selected_strategies: List[str] = field(default_factory=list)
    checkpoint_reused: bool = False
    checkpoint_rejection_reason: Optional[str] = None
    invalidated_stages: List[str] = field(default_factory=list)
    revalidation_passed: Optional[bool] = None
    scope_recheck_passed: Optional[bool] = None
    loop_guard_triggered: bool = False
    budget_exhausted: bool = False
    total_recovery_attempts: int = 0
    total_model_calls_used_by_recovery: int = 0
    recovery_latency_ms: float = 0.0
    schema_version: str = NODE16_SCHEMA_VERSION


@dataclass
class RecoveryConfig:
    """Configuration for AdaptiveRecoveryEngine."""

    max_recovery_transitions_per_request: int = 2
    max_identical_recovery_repetitions: int = 0
    min_remaining_seconds_for_retry: float = 2.0
    max_scope_expansion_folders: int = 4
    allow_deterministic_fallback: bool = True
    allow_retrieval_degradation: bool = True
    allow_bounded_scope_expansion: bool = True
    strict_checkpoint_validation: bool = True
    require_revalidation_on_plan_change: bool = True
    require_scope_recheck_on_scope_change: bool = True
    privacy_safe_providers: Tuple[str, ...] = ("gemini", "groq")


@dataclass
class RecoveryInput:
    """Complete input contract to Node 16 AdaptiveRecoveryEngine."""

    request_id: str
    thread_id: str
    user_id: str
    auth_fingerprint: str
    failure_event: FailureEvent
    requirements: List[RequirementSpec] = field(default_factory=list)
    checkpoint: Optional[RecoveryCheckpoint] = None
    execution_records: List[ExecutionRecord] = field(default_factory=list)
    current_plan_digest: str = ""
    current_semantic_digest: str = ""
    scope_policy_version: str = "v1"
    metadata_version: str = "v1"
    capability_version: str = "v1"
    available_folders: List[str] = field(default_factory=list)
    selected_folders: List[str] = field(default_factory=list)
    authorized_folders: Optional[Set[str]] = None
    requires_privacy_tier: bool = False
    required_capabilities: Set[str] = field(default_factory=set)
    prior_recovery_signatures: List[str] = field(default_factory=list)
    recovery_transitions_used: int = 0
    stream_started: bool = False
    stream_tokens_emitted: int = 0
    user_query: str = ""
    raw_model_output: Optional[str] = None
    expected_json_schema_keys: List[str] = field(default_factory=list)
    budget_view: Optional[RecoveryBudgetView] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RecoveryResult:
    """Final Node 16 output contract."""

    status: RecoveryStatus
    failure_event: FailureEvent
    recoverability: Recoverability
    actions_taken: List[RecoveryAction] = field(default_factory=list)
    attempts: List[RecoveryAttempt] = field(default_factory=list)
    requirement_results: Dict[str, RequirementRecoveryResult] = field(
        default_factory=dict
    )
    recovered_payload: Any = None
    reused_checkpoint_id: Optional[str] = None
    invalidated_stages: List[str] = field(default_factory=list)
    response_directive: Optional[RecoveryResponseDirective] = None
    cache_eligibility: CacheEligibility = CacheEligibility.DO_NOT_CACHE
    diagnostics: Optional[RecoveryDiagnostics] = None
    handoff_to_node14: Optional[Dict[str, Any]] = None
    schema_version: str = NODE16_SCHEMA_VERSION

    def accounted_requirement_ids(self) -> Set[str]:
        """Return set of all requirement IDs accounted for in this result."""
        return set(self.requirement_results.keys())
