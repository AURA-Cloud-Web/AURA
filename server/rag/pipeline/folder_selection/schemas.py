"""Typed Pydantic v2 contracts for AURA Node 12: Adaptive Hierarchical Retrieval Scope Planner (AHRSP)."""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from pipeline.ambiguity.schemas import AmbiguityResolutionResult, AssumptionRecord
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    ProtectedSpan,
    SemanticUnderstandingResult,
)


NODE12_SCHEMA_VERSION = "1.0"


# ── Core Enums ────────────────────────────────────────────────────────────


class FolderScopeStrategy(str, Enum):
    """Five primary retrieval scope strategies for Node 12."""

    FOCUSED_SOFT_BOOST = "focused_soft_boost"
    MULTI_FOLDER = "multi_folder"
    BROAD_AUTHORIZED = "broad_authorized"
    EXHAUSTIVE_RELEVANT = "exhaustive_relevant"
    DEPENDENCY_AWARE = "dependency_aware"


class PlanningCoverageStatus(str, Enum):
    """Per-requirement planning coverage readiness."""

    SUPPORTED = "supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    UNKNOWN = "unknown"
    DEFERRED = "deferred"
    BLOCKED = "blocked"


class SignalKind(str, Enum):
    """Five complementary candidate-generation and ranking signals."""

    ATTRIBUTE = "attribute"
    ENTITY = "entity"
    LEXICAL = "lexical"
    SEMANTIC = "semantic"
    RELATIONSHIP = "relationship"


class SignalSupportState(str, Enum):
    """Explicitly separates positive support, contradiction, unknown, N/A, and unavailable."""

    SUPPORTED = "supported"
    CONTRADICTED = "contradicted"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"
    UNAVAILABLE = "unavailable"


class CompletenessStatus(str, Enum):
    """Completeness tracking for complete-list / enumeration requirements."""

    COMPLETE_ENUMERABLE = "complete_enumerable"
    BOUNDED_PARTIAL = "bounded_partial"
    UNVERIFIED = "unverified"
    NOT_REQUIRED = "not_required"


class ExpansionTrigger(str, Enum):
    """Conditions that may trigger bounded controlled scope expansion."""

    ZERO_RESULTS = "zero_results"
    LOW_TOP_SCORE = "low_top_score"
    MISSING_REQUIRED_ATTRIBUTES = "missing_required_attributes"
    INCOMPLETE_ENUMERATION = "incomplete_enumeration"
    UNRESOLVED_DEPENDENCY_ENTITY = "unresolved_dependency_entity"
    CONTRADICTORY_EVIDENCE = "contradictory_evidence"


class ExpansionStopReason(str, Enum):
    """Deterministic termination reasons for controlled scope expansion."""

    MAX_ROUNDS_REACHED = "max_rounds_reached"
    ALL_AUTHORIZED_FOLDERS_EXHAUSTED = "all_authorized_folders_exhausted"
    NO_NEW_FOLDERS_AVAILABLE = "no_new_folders_available"
    SUFFICIENCY_MET = "sufficiency_met"
    EXPLICIT_RESTRICTION_BOUND = "explicit_restriction_bound"
    BUDGET_EXHAUSTED = "budget_exhausted"


class RegistryHealthStatus(str, Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


class RestrictionEnforceability(str, Enum):
    ENFORCEABLE = "enforceable"
    NON_ENFORCEABLE = "non_enforceable"
    CONTRADICTORY_UNAUTHORIZED = "contradictory_unauthorized"


# ── Stage 12.1: Normalized Requirement Input ──────────────────────────────


class ExplicitSourceRestriction(BaseModel):
    """User-stated inclusion or exclusion over folders/sources."""

    model_config = ConfigDict(frozen=True)

    restriction_id: str
    mode: Literal["include_only", "exclude"] = "include_only"
    raw_phrase: str
    target_folder_hints: tuple[str, ...] = ()
    resolved_folder_ids: tuple[str, ...] = ()
    enforceability: RestrictionEnforceability = RestrictionEnforceability.ENFORCEABLE
    reason: str = ""


class NormalizedRequirementInput(BaseModel):
    """Single InformationRequirement adapted from Node 11 / Nodes 7-10 for Node 12."""

    model_config = ConfigDict(frozen=True)

    requirement_id: str
    parent_question_id: str
    original_query: str
    resolved_query: str
    operation: str = "RETRIEVE"
    is_dispatchable_to_rag: bool = True
    non_dispatch_reason: str | None = None
    delegated_domain: str | None = None

    requested_attributes: tuple[str, ...] = ()
    entity_mentions: tuple[dict[str, Any], ...] = ()
    resolved_entity_ids: tuple[str, ...] = ()
    ambiguous_entity_mentions: tuple[str, ...] = ()
    preserved_candidate_ids: tuple[str, ...] = ()

    academic_years: tuple[str, ...] = ()
    admission_batches: tuple[str, ...] = ()
    semesters: tuple[str, ...] = ()
    programmes: tuple[str, ...] = ()
    course_codes: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()
    negated: bool = False
    protected_spans: tuple[ProtectedSpan, ...] = ()

    depends_on: tuple[str, ...] = ()
    dependency_bindings: tuple[dict[str, Any], ...] = ()
    produces: tuple[str, ...] = ()
    completeness_required: bool = False
    enumeration_target_type: str | None = None

    assumptions: tuple[AssumptionRecord, ...] = ()
    source_restrictions: tuple[ExplicitSourceRestriction, ...] = ()
    language_hint: str = "en"
    detected_scripts: frozenset[str] = frozenset({"latin"})
    reason_codes: tuple[str, ...] = ()


class FolderSelectionInput(BaseModel):
    """Immutable top-level input to Node 12 FolderSelectionEngine."""

    model_config = ConfigDict(frozen=True)

    request_id: str
    turn_id: str = ""
    original_query: str
    ambiguity_result: AmbiguityResolutionResult | None = None
    understanding_result: SemanticUnderstandingResult | None = None
    authorization_scope: AuthorizationScope = Field(default_factory=AuthorizationScope)
    academic_scope: AcademicScopeSnapshot | None = None
    domain_route_hint: str = "public_rag"
    language_hint: str = "en"
    detected_scripts: frozenset[str] = frozenset({"latin"})
    explicit_source_restrictions: tuple[ExplicitSourceRestriction, ...] = ()
    reference_date: str | None = None


# ── Stage 12.2: Authorized Hierarchical Folder Registry ───────────────────


class FolderMetadataMismatch(BaseModel):
    """Tracks discrepancies between filename/path cues and chunk metadata (e.g., Autumn2025 vs 2026-27)."""

    model_config = ConfigDict(frozen=True)

    folder_id: str
    relative_path: str
    field_name: str
    path_value: str
    metadata_value: str


class FolderProfile(BaseModel):
    """Immutable hierarchical folder profile derived programmatically from metadata.json."""

    model_config = ConfigDict(frozen=True)

    folder_id: str  # canonical POSIX relative path without leading 'data/', e.g. 'academics/course policies/autumn'
    top_level_category: str  # e.g. 'academics'
    parent_folder_id: str | None = None
    child_folder_ids: tuple[str, ...] = ()
    depth: int = 0
    display_name: str = ""

    # Authorized counts/metadata (scoped when materialized into an AuthorizedFolderView)
    chunk_count: int = 0
    document_count: int = 0
    allowed_roles: tuple[str, ...] = ()
    has_mixed_authorization: bool = False

    # Rich corpus-derived profile signals (only populated from authorized chunks in a view)
    categories: tuple[str, ...] = ()
    document_types: tuple[str, ...] = ()
    academic_years: tuple[str, ...] = ()
    semesters: tuple[str, ...] = ()
    program_names: tuple[str, ...] = ()
    course_codes: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    sample_titles: tuple[str, ...] = ()
    related_folder_ids: tuple[str, ...] = ()
    metadata_mismatches: tuple[FolderMetadataMismatch, ...] = ()


class RegistrySnapshotMetadata(BaseModel):
    model_config = ConfigDict(frozen=True)

    registry_version: str
    source_path: str
    loaded_at_epoch: float
    total_folders: int = 0
    total_documents: int = 0
    total_chunks: int = 0
    health: RegistryHealthStatus = RegistryHealthStatus.HEALTHY
    mismatch_count: int = 0
    notes: tuple[str, ...] = ()


class AuthorizedFolderView(BaseModel):
    """Authorization-filtered, leak-free view of the folder registry for a specific role scope."""

    model_config = ConfigDict(frozen=True)

    registry_version: str
    effective_role: str
    allowed_roles: tuple[str, ...]
    health: RegistryHealthStatus = RegistryHealthStatus.HEALTHY
    folders: dict[str, FolderProfile] = Field(default_factory=dict)
    top_level_folders: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def folder_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self.folders.keys()))


# ── Stage 12.3 & 12.4: Signals, Candidates & Multi-Signal Ranking ─────────


class SignalEvidence(BaseModel):
    """Evidence contributed by one of the 5 candidate/ranking signals."""

    model_config = ConfigDict(frozen=True)

    signal: SignalKind
    state: SignalSupportState = SignalSupportState.NOT_APPLICABLE
    raw_score: float = 0.0
    normalized_score: float = 0.0
    matched_terms: tuple[str, ...] = ()
    matched_entities: tuple[str, ...] = ()
    matched_attributes: tuple[str, ...] = ()
    hop_depth: int = 0
    detail: str = ""


class EligibilityDecision(BaseModel):
    """Records hard eligibility checks (authorization, explicit source restrictions, registry validity)."""

    model_config = ConfigDict(frozen=True)

    folder_id: str
    eligible: bool
    exclusion_reason: str | None = None
    restriction_applied: bool = False


class FolderCandidateScore(BaseModel):
    """Multi-signal ranked score for a single authorized folder."""

    model_config = ConfigDict(frozen=True)

    folder_id: str
    top_level_category: str
    parent_folder_id: str | None = None
    depth: int = 0
    eligible: bool = True
    exclusion_reason: str | None = None

    final_score: float = 0.0
    available_signal_weight: float = 0.0
    size_bias_factor: float = 1.0
    specificity_bonus: float = 0.0
    temporal_compatibility: SignalSupportState = SignalSupportState.UNKNOWN

    signals: dict[SignalKind, SignalEvidence] = Field(default_factory=dict)
    covered_attributes: tuple[str, ...] = ()
    covered_entities: tuple[str, ...] = ()
    provenance_tags: tuple[str, ...] = ()
    rank: int = 0


# ── Stage 12.5: Requirement Coverage Optimization ─────────────────────────


class RequirementCoverageAssessment(BaseModel):
    model_config = ConfigDict(frozen=True)

    requirement_id: str
    status: PlanningCoverageStatus
    selected_primary_folders: tuple[str, ...] = ()
    selected_secondary_folders: tuple[str, ...] = ()
    covered_attributes: tuple[str, ...] = ()
    uncovered_attributes: tuple[str, ...] = ()
    covered_entities: tuple[str, ...] = ()
    uncovered_entities: tuple[str, ...] = ()
    coverage_ratio: float = 0.0
    top_score: float = 0.0
    score_entropy: float = 0.0
    score_margin: float = 0.0
    fallback_to_broad: bool = False
    diagnostics: tuple[str, ...] = ()


class DeduplicatedRetrievalGroup(BaseModel):
    """Deduplicates identical folder-scope retrieval operations while preserving per-requirement attribution."""

    model_config = ConfigDict(frozen=True)

    group_id: str
    requirement_ids: tuple[str, ...]
    primary_folders: tuple[str, ...] = ()
    secondary_folders: tuple[str, ...] = ()
    strategy: FolderScopeStrategy = FolderScopeStrategy.FOCUSED_SOFT_BOOST


# ── Stage 12.6: Adaptive Scope, Enumeration, Expansion & Dependency ───────


class SoftBoostConfig(BaseModel):
    """Soft-priority retrieval weights — folders boost priority without hard-starving global recall."""

    model_config = ConfigDict(frozen=True)

    primary_boost: float = Field(default=1.35, ge=1.0, le=3.0)
    secondary_boost: float = Field(default=1.15, ge=1.0, le=2.5)
    global_retention_ratio: float = Field(default=0.25, ge=0.0, le=1.0)
    min_global_candidates: int = Field(default=5, ge=0, le=50)
    hard_restrict_to_folders: bool = False  # True ONLY when explicit enforceable user source restriction demands it


class EnumerationPolicy(BaseModel):
    """Independent completeness policy for complete-list / exhaustive enumeration queries."""

    model_config = ConfigDict(frozen=True)

    completeness_required: bool = False
    target_entity_type: str | None = None
    canonical_entity_count: int | None = None
    authorized_folders_to_cover: tuple[str, ...] = ()
    min_per_folder_recall_budget: int = 10
    status: CompletenessStatus = CompletenessStatus.NOT_REQUIRED
    notes: tuple[str, ...] = ()


class ExpansionPolicy(BaseModel):
    """Bounded controlled scope expansion policy (never relaxes auth or explicit constraints)."""

    model_config = ConfigDict(frozen=True)

    enabled: bool = True
    max_rounds: int = Field(default=2, ge=0, le=2)
    allowed_triggers: tuple[ExpansionTrigger, ...] = (
        ExpansionTrigger.ZERO_RESULTS,
        ExpansionTrigger.LOW_TOP_SCORE,
        ExpansionTrigger.MISSING_REQUIRED_ATTRIBUTES,
        ExpansionTrigger.INCOMPLETE_ENUMERATION,
        ExpansionTrigger.UNRESOLVED_DEPENDENCY_ENTITY,
    )
    low_score_threshold: float = Field(default=0.25, ge=0.0, le=1.0)
    fallback_order: tuple[str, ...] = ()  # Ordered candidate folders for Round 1 -> Round 2
    allow_broad_authorized_final_round: bool = True
    preserve_authorization_invariant: bool = True
    preserve_explicit_restrictions_invariant: bool = True
    preserve_temporal_constraints_invariant: bool = True
    preserve_negations_invariant: bool = True


class ExpansionRoundResult(BaseModel):
    """Deterministic output of executing one controlled scope expansion step."""

    model_config = ConfigDict(frozen=True)

    round_number: int
    trigger: ExpansionTrigger
    added_folders: tuple[str, ...] = ()
    expanded_to_broad_authorized: bool = False
    active_folders: tuple[str, ...] = ()
    stopped: bool = False
    stop_reason: ExpansionStopReason | None = None
    preserved_invariants: tuple[str, ...] = (
        "authorization",
        "explicit_source_restrictions",
        "temporal_constraints",
        "negations",
    )
    diagnostics: tuple[str, ...] = ()


class DeferredFolderPlan(BaseModel):
    """Typed template for a downstream requirement whose folder scope depends on an earlier hop's output."""

    model_config = ConfigDict(frozen=True)

    requirement_id: str
    depends_on_requirement_ids: tuple[str, ...]
    expected_binding_fields: tuple[str, ...] = ()
    expected_entity_types: tuple[str, ...] = ()
    provisional_folders: tuple[str, ...] = ()
    fallback_folders: tuple[str, ...] = ()
    binding_resolved: bool = False
    bound_values: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    resolved_folders: tuple[str, ...] = ()
    replan_required_after_hop: bool = True


# ── Stage 12.7: Final Structured Retrieval Plan Output ────────────────────


class RequirementFolderPlan(BaseModel):
    """Complete retrieval scope plan for one InformationRequirement."""

    model_config = ConfigDict(frozen=True)

    requirement_id: str
    parent_question_id: str
    original_query: str
    resolved_query: str
    dispatchable_to_rag: bool = True
    non_dispatch_reason: str | None = None
    delegated_domain: str | None = None

    strategy: FolderScopeStrategy
    coverage_status: PlanningCoverageStatus
    primary_folders: tuple[str, ...] = ()
    secondary_folders: tuple[str, ...] = ()
    excluded_folders: tuple[str, ...] = ()
    top_level_folders: tuple[str, ...] = ()  # Legacy-compatible top-level summary

    boost_config: SoftBoostConfig = Field(default_factory=SoftBoostConfig)
    enumeration_policy: EnumerationPolicy = Field(default_factory=EnumerationPolicy)
    expansion_policy: ExpansionPolicy = Field(default_factory=ExpansionPolicy)
    deferred_plan: DeferredFolderPlan | None = None
    source_restrictions: tuple[ExplicitSourceRestriction, ...] = ()

    ranked_candidates: tuple[FolderCandidateScore, ...] = ()
    coverage: RequirementCoverageAssessment | None = None
    preserved_constraints: dict[str, Any] = Field(default_factory=dict)
    assumptions: tuple[AssumptionRecord, ...] = ()
    reason_codes: tuple[str, ...] = ()


class FolderSelectionDiagnostics(BaseModel):
    model_config = ConfigDict(frozen=True)

    request_id: str
    registry_version: str = "unavailable"
    registry_health: RegistryHealthStatus = RegistryHealthStatus.HEALTHY
    authorized_folder_count: int = 0
    requirements_total: int = 0
    requirements_dispatchable: int = 0
    requirements_blocked: int = 0
    requirements_deferred: int = 0
    deduplicated_group_count: int = 0
    llm_calls: int = 0
    embedding_calls: int = 0
    latency_ms: float = 0.0
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)
    notes: tuple[str, ...] = ()


class FolderSelectionResult(BaseModel):
    """Authoritative output of Node 12 handed to Node 13 validation and planned_retrieval."""

    model_config = ConfigDict(frozen=True)

    schema_version: str = NODE12_SCHEMA_VERSION
    request_id: str
    effective_role: str = "public"
    allowed_roles: tuple[str, ...] = ("public",)
    registry_version: str = "unavailable"
    registry_health: RegistryHealthStatus = RegistryHealthStatus.HEALTHY

    requirement_plans: tuple[RequirementFolderPlan, ...] = ()
    deduplicated_groups: tuple[DeduplicatedRetrievalGroup, ...] = ()
    overall_strategy: FolderScopeStrategy = FolderScopeStrategy.BROAD_AUTHORIZED
    degraded: bool = False
    reason_codes: tuple[str, ...] = ()
    diagnostics: FolderSelectionDiagnostics

    @property
    def dispatchable_plans(self) -> tuple[RequirementFolderPlan, ...]:
        return tuple(p for p in self.requirement_plans if p.dispatchable_to_rag)

    @property
    def primary_folders_union(self) -> tuple[str, ...]:
        seen: list[str] = []
        for p in self.dispatchable_plans:
            for f in p.primary_folders:
                if f not in seen:
                    seen.append(f)
        return tuple(seen)

    @property
    def top_level_folders_union(self) -> tuple[str, ...]:
        seen: list[str] = []
        for p in self.dispatchable_plans:
            for f in p.top_level_folders:
                if f not in seen:
                    seen.append(f)
        return tuple(seen)
