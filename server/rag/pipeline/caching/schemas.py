"""Stage 18.1: Strongly typed contracts, enums, and schemas for Node 18 Context-Aware Multi-Level Caching."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

NODE18_SCHEMA_VERSION = "18.0.0"


class CacheLayer(str, Enum):
    L1_EMBEDDING = "l1_embedding"
    L2_UNDERSTANDING = "l2_understanding"
    L3_PLANNING = "l3_planning"
    L4_RETRIEVAL = "l4_retrieval"
    L5_EVIDENCE = "l5_evidence"
    L6_FINAL_RESPONSE = "l6_final_response"
    L7_NEGATIVE_RETRIEVAL = "l7_negative_retrieval"


class CacheIsolationScope(str, Enum):
    PUBLIC_SHARED = "public_shared"
    AUTHORIZATION_COHORT = "authorization_cohort"
    USER_PRIVATE = "user_private"
    SESSION_PRIVATE = "session_private"
    NO_CACHE = "no_cache"


class CacheLookupStatus(str, Enum):
    HIT = "hit"
    MISS = "miss"
    BYPASSED = "bypassed"
    EXPIRED = "expired"
    INVALIDATED = "invalidated"
    VERSION_MISMATCH = "version_mismatch"
    AUTHORIZATION_MISMATCH = "authorization_mismatch"
    CONTEXT_MISMATCH = "context_mismatch"
    CORRUPTED_ENTRY = "corrupted_entry"
    SCHEMA_MISMATCH = "schema_mismatch"
    VALIDATION_FAILED = "validation_failed"
    REDIS_UNAVAILABLE = "redis_unavailable"


class CacheAdmissionStatus(str, Enum):
    ADMITTED = "admitted"
    REJECTED_INELIGIBLE = "rejected_ineligible"
    REJECTED_LOW_VALUE = "rejected_low_value"
    REJECTED_OVERSIZED = "rejected_oversized"
    REJECTED_UNSTABLE = "rejected_unstable"
    REJECTED_UNVALIDATED = "rejected_unvalidated"
    REJECTED_MEMORY_PRESSURE = "rejected_memory_pressure"


@dataclass(frozen=True)
class CacheConfig:
    """Centralized, validated Node 18 cache configuration."""

    enabled: bool = True
    environment: str = "prod"
    namespace_version: str = "v1"

    # Security & conservative defaults
    semantic_answer_cache_enabled: bool = False
    semantic_candidate_lookup_enabled: bool = False
    private_cache_enabled: bool = False
    stale_response_reuse_enabled: bool = False
    singleflight_enabled: bool = True

    # Layer toggles
    enabled_layers: FrozenSet[CacheLayer] = field(
        default_factory=lambda: frozenset(CacheLayer)
    )

    # Redis & reliability bounds
    connect_timeout_ms: int = 200
    operation_timeout_ms: int = 150
    max_retries: int = 1
    max_connections: int = 32
    circuit_breaker_failure_threshold: int = 3
    circuit_breaker_cooldown_seconds: float = 15.0

    # Adaptive TTL defaults (seconds)
    ttl_embedding_seconds: int = 604800
    ttl_understanding_seconds: int = 3600
    ttl_contextual_understanding_seconds: int = 600
    ttl_planning_seconds: int = 1800
    ttl_retrieval_seconds: int = 900
    ttl_evidence_seconds: int = 900
    ttl_public_response_seconds: int = 3600
    ttl_faculty_profile_seconds: int = 7200
    ttl_academic_calendar_seconds: int = 900
    ttl_admission_deadline_seconds: int = 600
    ttl_upcoming_event_seconds: int = 300
    ttl_negative_seconds: int = 60
    max_stale_seconds: int = 300

    # Payload & coordination limits
    max_entry_bytes: int = 262_144
    compression_threshold_bytes: int = 4096
    max_decompressed_bytes: int = 1_048_576
    max_reverse_index_members: int = 500
    ttl_jitter_ratio: float = 0.10
    singleflight_wait_ms: int = 1500
    distributed_lock_lease_ms: int = 5000

    # Security flags
    require_authorization_recheck: bool = True
    require_version_verification: bool = True
    allow_unvalidated_response_cache: bool = False
    hmac_secret: Optional[str] = None


@dataclass(frozen=True)
class CacheDependencyVersions:
    """Material dependency version vector (only layer-relevant fields are hashed per layer)."""

    cache_schema: str = NODE18_SCHEMA_VERSION
    knowledge_base: Optional[str] = None
    vector_index: Optional[str] = None
    lexical_index: Optional[str] = None
    entity_index: Optional[str] = None
    folder_registry: Optional[str] = None
    normalization: Optional[str] = None
    understanding: Optional[str] = None
    planner: Optional[str] = None
    retrieval: Optional[str] = None
    reranker: Optional[str] = None
    embedding_model: Optional[str] = None
    embedding_dimensions: Optional[int] = None
    generation_model: Optional[str] = None
    generation_prompt: Optional[str] = None
    authorization_policy: Optional[str] = None
    scope_policy: Optional[str] = None
    response_validator: Optional[str] = None

    def select_for_layer(self, layer: CacheLayer) -> Dict[str, str]:
        """Return only dependency versions that materially affect the target cache layer."""
        mapping: Dict[CacheLayer, Tuple[str, ...]] = {
            CacheLayer.L1_EMBEDDING: (
                "cache_schema",
                "normalization",
                "embedding_model",
                "embedding_dimensions",
            ),
            CacheLayer.L2_UNDERSTANDING: (
                "cache_schema",
                "normalization",
                "understanding",
                "scope_policy",
            ),
            CacheLayer.L3_PLANNING: (
                "cache_schema",
                "planner",
                "folder_registry",
                "entity_index",
                "authorization_policy",
            ),
            CacheLayer.L4_RETRIEVAL: (
                "cache_schema",
                "knowledge_base",
                "vector_index",
                "lexical_index",
                "entity_index",
                "retrieval",
                "reranker",
                "authorization_policy",
            ),
            CacheLayer.L5_EVIDENCE: (
                "cache_schema",
                "knowledge_base",
                "vector_index",
                "entity_index",
                "authorization_policy",
                "response_validator",
            ),
            CacheLayer.L6_FINAL_RESPONSE: (
                "cache_schema",
                "knowledge_base",
                "authorization_policy",
                "scope_policy",
                "generation_model",
                "generation_prompt",
                "response_validator",
            ),
            CacheLayer.L7_NEGATIVE_RETRIEVAL: (
                "cache_schema",
                "knowledge_base",
                "vector_index",
                "lexical_index",
                "entity_index",
                "retrieval",
                "authorization_policy",
            ),
        }
        out: Dict[str, str] = {}
        for field_name in mapping.get(layer, ("cache_schema",)):
            val = getattr(self, field_name, None)
            if val is not None:
                out[field_name] = str(val)
        return out


@dataclass(frozen=True)
class AuthorizationContext:
    """Server-verified authorization context (never trust client-supplied fingerprints)."""

    user_id: str = "guest"
    tenant_id: str = "dau"
    role: str = "guest"
    effective_permissions: FrozenSet[str] = field(default_factory=frozenset)
    authorized_folders: FrozenSet[str] = field(default_factory=frozenset)
    programme_restrictions: FrozenSet[str] = field(default_factory=frozenset)
    entitlement_version: str = "v1"
    server_verified: bool = True
    is_public_only: bool = True


@dataclass(frozen=True)
class ContextFingerprintInput:
    """Material context dependencies from Nodes 7–10 (never hashes irrelevant chat history)."""

    standalone_query: str = ""
    resolved_entities: Tuple[str, ...] = ()
    referenced_turn_digests: Tuple[str, ...] = ()
    inherited_constraints: Tuple[Tuple[str, str], ...] = ()
    academic_year: Optional[str] = None
    semester: Optional[str] = None
    admission_batch: Optional[str] = None
    programme: Optional[str] = None
    course_offering: Optional[str] = None
    section: Optional[str] = None
    requested_attributes: Tuple[str, ...] = ()
    exclusions: Tuple[str, ...] = ()
    negations: Tuple[str, ...] = ()
    quantifiers: Tuple[str, ...] = ()
    comparison_targets: Tuple[str, ...] = ()
    output_language: str = "en"
    output_format: str = "prose"
    completeness_required: bool = False
    profile_scope_digest: Optional[str] = None
    resolved_date: Optional[str] = None  # ISO YYYY-MM-DD for relative dates
    timezone_name: str = "Asia/Kolkata"
    producer_bindings: Tuple[Tuple[str, str], ...] = ()  # Multi-hop verified bindings
    producer_evidence_versions: Tuple[str, ...] = ()
    context_reliable: bool = True


@dataclass(frozen=True)
class ContextFingerprint:
    version: str
    digest: str
    is_context_dependent: bool
    material_fields: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CacheEligibilityContext:
    """Trusted upstream signals used by Stage 18.2 to evaluate read/write eligibility."""

    is_personal_data: bool = False
    is_private_record: bool = False
    is_side_effecting_action: bool = False
    has_side_effect_result: bool = False
    is_pending_confirmation: bool = False
    is_pending_clarification: bool = False
    is_uncertain_outcome: bool = False
    is_unsafe_request: bool = False
    is_provider_failure: bool = False
    is_auth_failure: bool = False
    is_incomplete_stream: bool = False
    contains_secrets: bool = False
    response_validated: bool = True
    is_context_dependent: bool = False
    is_restricted_cohort: bool = False
    is_public_information: bool = True
    is_negative_confirmed_absence: bool = False
    information_category: str = "public_academic"  # e.g. admission_deadline, upcoming_event, academic_calendar, faculty_profile
    hard_expiry_utc: Optional[datetime] = None
    source_validity_utc: Optional[datetime] = None
    auth_validity_utc: Optional[datetime] = None
    completeness_status: str = "not_applicable"
    node17_eligible: Optional[bool] = None
    node17_reason_codes: Tuple[str, ...] = ()
    client_supplied_auth_fingerprint: bool = False


@dataclass(frozen=True)
class CacheEligibilityDecision:
    read_allowed: bool
    write_allowed: bool
    cache_layer: CacheLayer
    isolation_scope: CacheIsolationScope
    reason_codes: Tuple[str, ...] = ()
    ttl_policy: Optional[str] = None
    required_versions: Tuple[str, ...] = ()
    requires_revalidation: bool = False


@dataclass(frozen=True)
class CacheRequest:
    request_id: str
    cache_layer: CacheLayer
    operation: str
    normalized_input: str
    authorization: AuthorizationContext = field(default_factory=AuthorizationContext)
    context_input: ContextFingerprintInput = field(default_factory=ContextFingerprintInput)
    eligibility_context: CacheEligibilityContext = field(default_factory=CacheEligibilityContext)
    dependency_versions: Optional[CacheDependencyVersions] = None
    configuration_fingerprint: str = "default"
    requirement_id: Optional[str] = None
    schema_version: str = NODE18_SCHEMA_VERSION
    allow_stale_fallback: bool = False
    expected_cost_ms: float = 100.0
    estimated_tokens_saved: int = 0
    estimated_llm_calls_saved: int = 0
    estimated_retrievals_saved: int = 0


@dataclass
class CacheEntry:
    schema_version: str
    cache_layer: CacheLayer
    isolation_scope: CacheIsolationScope
    key_fingerprint: str
    payload: Dict[str, Any]
    payload_digest: str
    created_at: str  # ISO UTC
    expires_at: str  # ISO UTC
    dependency_versions: Dict[str, str]
    context_fingerprint: str
    authorization_fingerprint: str
    provenance_refs: List[str] = field(default_factory=list)
    document_ids: List[str] = field(default_factory=list)
    completeness_status: str = "not_applicable"
    validation_status: str = "valid"
    academic_year: Optional[str] = None
    admission_batch: Optional[str] = None
    programme: Optional[str] = None
    hard_expiry_utc: Optional[str] = None
    hmac_tag: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "cache_layer": self.cache_layer.value,
            "isolation_scope": self.isolation_scope.value,
            "key_fingerprint": self.key_fingerprint,
            "payload": self.payload,
            "payload_digest": self.payload_digest,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "dependency_versions": dict(self.dependency_versions),
            "context_fingerprint": self.context_fingerprint,
            "authorization_fingerprint": self.authorization_fingerprint,
            "provenance_refs": list(self.provenance_refs),
            "document_ids": list(self.document_ids),
            "completeness_status": self.completeness_status,
            "validation_status": self.validation_status,
            "academic_year": self.academic_year,
            "admission_batch": self.admission_batch,
            "programme": self.programme,
            "hard_expiry_utc": self.hard_expiry_utc,
            "hmac_tag": self.hmac_tag,
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "CacheEntry":
        return cls(
            schema_version=str(raw["schema_version"]),
            cache_layer=CacheLayer(raw["cache_layer"]),
            isolation_scope=CacheIsolationScope(raw["isolation_scope"]),
            key_fingerprint=str(raw["key_fingerprint"]),
            payload=dict(raw["payload"]),
            payload_digest=str(raw["payload_digest"]),
            created_at=str(raw["created_at"]),
            expires_at=str(raw["expires_at"]),
            dependency_versions=dict(raw.get("dependency_versions") or {}),
            context_fingerprint=str(raw["context_fingerprint"]),
            authorization_fingerprint=str(raw["authorization_fingerprint"]),
            provenance_refs=list(raw.get("provenance_refs") or []),
            document_ids=list(raw.get("document_ids") or []),
            completeness_status=str(raw.get("completeness_status", "not_applicable")),
            validation_status=str(raw.get("validation_status", "valid")),
            academic_year=raw.get("academic_year"),
            admission_batch=raw.get("admission_batch"),
            programme=raw.get("programme"),
            hard_expiry_utc=raw.get("hard_expiry_utc"),
            hmac_tag=raw.get("hmac_tag"),
        )


@dataclass(frozen=True)
class CacheLookupResult:
    status: CacheLookupStatus
    payload: Optional[Dict[str, Any]]
    cache_layer: CacheLayer
    reason_codes: Tuple[str, ...] = ()
    requires_revalidation: bool = False
    age_seconds: Optional[float] = None
    entry: Optional[CacheEntry] = None
    is_stale: bool = False
    lookup_latency_ms: float = 0.0

    @property
    def reusable(self) -> bool:
        return self.status == CacheLookupStatus.HIT and self.payload is not None


@dataclass(frozen=True)
class CacheWriteResult:
    admission_status: CacheAdmissionStatus
    stored: bool
    cache_layer: CacheLayer
    key: Optional[str] = None
    ttl_seconds: int = 0
    payload_bytes: int = 0
    reason_codes: Tuple[str, ...] = ()
    write_latency_ms: float = 0.0


@dataclass(frozen=True)
class InvalidationEvent:
    invalidation_type: str  # version | document | index | authorization | config | admin
    target_id: str
    keys_invalidated: int = 0
    version_bumped: Optional[str] = None
    timestamp_utc: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    latency_ms: float = 0.0


@dataclass
class LayerMetrics:
    lookups: int = 0
    raw_hits: int = 0
    validated_hits: int = 0
    useful_hits: int = 0
    misses: int = 0
    bypasses: int = 0
    expired: int = 0
    invalidated: int = 0
    context_mismatches: int = 0
    authorization_mismatches: int = 0
    version_mismatches: int = 0
    corrupted_entries: int = 0
    schema_mismatches: int = 0
    validation_failures: int = 0
    redis_failures: int = 0
    write_attempts: int = 0
    writes_succeeded: int = 0
    admission_rejections: int = 0
    coalesced_requests: int = 0
    lock_contentions: int = 0
    lock_timeouts: int = 0
    total_lookup_latency_ms: float = 0.0
    total_write_latency_ms: float = 0.0
    total_invalidation_latency_ms: float = 0.0
    total_entry_bytes: int = 0
    avoided_llm_calls: int = 0
    avoided_retrievals: int = 0
    avoided_tokens: int = 0

    @property
    def eligible_lookups(self) -> int:
        return max(0, self.lookups - self.bypasses)

    @property
    def eligible_hit_rate(self) -> float:
        el = self.eligible_lookups
        return (self.validated_hits / el) if el > 0 else 0.0

    @property
    def useful_hit_rate(self) -> float:
        el = self.eligible_lookups
        return (self.useful_hits / el) if el > 0 else 0.0

    @property
    def admission_rate(self) -> float:
        return (self.writes_succeeded / self.write_attempts) if self.write_attempts > 0 else 0.0


@dataclass(frozen=True)
class CacheDiagnostics:
    """Privacy-safe telemetry snapshot exposed to Node 19."""

    schema_version: str
    overall_cache_benefit_rate: float
    coalescing_efficiency: float
    total_lookups: int
    total_useful_hits: int
    total_avoided_llm_calls: int
    total_avoided_retrievals: int
    total_avoided_tokens: int
    circuit_breaker_open: bool
    by_layer: Dict[str, Dict[str, Any]]
