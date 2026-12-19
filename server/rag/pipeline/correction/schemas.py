"""Typed Pydantic v2 contracts for AURA Node 14: Validation-Guided Adaptive Plan Correction Engine (VGAPCE)."""
from __future__ import annotations

from enum import Enum
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field

from pipeline.folder_selection.schemas import FolderSelectionInput, FolderSelectionResult
from pipeline.plan_validation.issue_codes import IssueCode, RepairCategory
from pipeline.plan_validation.schemas import (
    ExecutorCapabilities,
    PlanValidationInput,
    PlanValidationResult,
    ValidationStatus,
)
from pipeline.understanding.semantic_schemas import AcademicScopeSnapshot, AuthorizationScope


NODE14_SCHEMA_VERSION = "1.0"


# ── Core Enums ────────────────────────────────────────────────────────────


class Repairability(str, Enum):
    """Evidence-grounded repairability classification (Stage 14.2)."""

    DETERMINISTIC = "deterministic"
    COMPONENT_REPAIR = "component_repair"
    SEMANTIC = "semantic"
    REPLAN_REQUIRED = "replan_required"
    CLARIFICATION_REQUIRED = "clarification_required"
    NON_REPAIRABLE = "non_repairable"
    SECURITY_BLOCKED = "security_blocked"
    INFRASTRUCTURE_FAILURE = "infrastructure_failure"


class RootCauseCategory(str, Enum):
    """Localized root-cause categories (Stage 14.3)."""

    SCHEMA_DEFECT = "schema_defect"
    COVERAGE_GAP = "coverage_gap"
    CONSTRAINT_LOSS = "constraint_loss"
    INTENT_DRIFT = "intent_drift"
    ENTITY_GROUNDING_ERROR = "entity_grounding_error"
    FOLDER_SCOPE_ERROR = "folder_scope_error"
    REGISTRY_STALENESS = "registry_staleness"
    DEPENDENCY_GRAPH_ERROR = "dependency_graph_error"
    ENUMERATION_POLICY_ERROR = "enumeration_policy_error"
    SECURITY_OR_PRIVACY_VIOLATION = "security_or_privacy_violation"
    UNRESOLVED_USER_AMBIGUITY = "unresolved_user_ambiguity"
    CAPABILITY_MISMATCH = "capability_mismatch"
    INFRASTRUCTURE_ERROR = "infrastructure_error"
    UNKNOWN = "unknown"


class RepairStrategy(str, Enum):
    """Lowest-cost-first ordered correction strategies (Stage 14.4)."""

    DETERMINISTIC_PATCH = "deterministic_patch"
    TARGETED_COMPONENT_REPAIR = "targeted_component_repair"
    SEMANTIC_PATCH = "semantic_patch"
    REQUIREMENT_REPLAN = "requirement_replan"
    FULL_REPLAN = "full_replan"


class PatchOperationType(str, Enum):
    """Allowlisted atomic patch operations (Stage 14.7)."""

    FIX_SCHEMA_FIELD = "fix_schema_field"
    RESTORE_REQUIREMENT = "restore_requirement"
    REMOVE_UNSUPPORTED_REQUIREMENT = "remove_unsupported_requirement"
    RESTORE_ATTRIBUTE = "restore_attribute"
    RESTORE_CONSTRAINT = "restore_constraint"
    REMOVE_UNSUPPORTED_CONSTRAINT = "remove_unsupported_constraint"
    RESTORE_NEGATION = "restore_negation"
    RESTORE_EXCLUSION = "restore_exclusion"
    RESTORE_COMPARISON_TARGET = "restore_comparison_target"
    RESTORE_ENUMERATION_POLICY = "restore_enumeration_policy"
    FIX_ENTITY_GROUNDING = "fix_entity_grounding"
    FIX_FOLDER_SCOPE = "fix_folder_scope"
    RELAX_HARD_RESTRICTION = "relax_hard_restriction"
    REFRESH_REGISTRY_VERSION = "refresh_registry_version"
    FIX_DEPENDENCY_GRAPH = "fix_dependency_graph"
    REWRITE_REQUIREMENT_QUERY = "rewrite_requirement_query"
    REPLACE_REQUIREMENT_PLAN = "replace_requirement_plan"
    REPLACE_FULL_PLAN = "replace_full_plan"


class RepairProgress(str, Enum):
    """Outcome of comparing Node 13 revalidation before vs. after a repair attempt (Stage 14.8)."""

    RESOLVED = "resolved"
    IMPROVED = "improved"
    UNCHANGED = "unchanged"
    REGRESSED = "regressed"
    OSCILLATING = "oscillating"
    UNSAFE_PATCH = "unsafe_patch"


class RetryDecision(str, Enum):
    """Adaptive retry controller decisions (Stage 14.9)."""

    STOP_VALID = "stop_valid"
    STOP_PARTIAL_VALID = "stop_partial_valid"
    CONTINUE_DETERMINISTIC = "continue_deterministic"
    CONTINUE_COMPONENT_REPAIR = "continue_component_repair"
    CONTINUE_SEMANTIC_REPAIR = "continue_semantic_repair"
    CONTINUE_REQUIREMENT_REPLAN = "continue_requirement_replan"
    CONTINUE_FULL_REPLAN = "continue_full_replan"
    STOP_CLARIFICATION = "stop_clarification"
    STOP_SECURITY_BLOCKED = "stop_security_blocked"
    STOP_NON_REPAIRABLE = "stop_non_repairable"
    STOP_BUDGET_EXHAUSTED = "stop_budget_exhausted"
    STOP_NO_PROGRESS = "stop_no_progress"
    STOP_OSCILLATION = "stop_oscillation"
    STOP_FALLBACK_NODE16 = "stop_fallback_node16"


class CorrectionStatus(str, Enum):
    """Final Node 14 outcome returned to the pipeline (Stage 14.10)."""

    NO_CORRECTION_NEEDED = "no_correction_needed"
    CORRECTED = "corrected"
    PARTIAL = "partial"
    CLARIFICATION_REQUIRED = "clarification_required"
    SECURITY_BLOCKED = "security_blocked"
    NON_REPAIRABLE = "non_repairable"
    RETRY_EXHAUSTED = "retry_exhausted"
    FAILED = "failed"


# ── Configuration & Budget Models ─────────────────────────────────────────


class CorrectionConfig(BaseModel):
    """Configurable guardrails for Node 14."""

    model_config = ConfigDict(frozen=True)

    max_total_attempts: int = Field(default=4, ge=1, le=8)
    max_deterministic_attempts: int = Field(default=2, ge=0, le=4)
    max_component_attempts: int = Field(default=2, ge=0, le=4)
    max_semantic_llm_calls: int = Field(default=1, ge=0, le=2)
    max_replan_attempts: int = Field(default=1, ge=0, le=2)
    max_latency_ms: float = Field(default=8000.0, gt=0.0)
    max_semantic_tokens: int = Field(default=1200, ge=0)
    allow_partial_result: bool = True
    allow_semantic_llm_repair: bool = True
    allow_full_replan: bool = True
    enable_oscillation_detection: bool = True


class CorrectionBudget(BaseModel):
    """Live budget snapshot subordinate to request-wide model_call_budget."""

    model_config = ConfigDict(frozen=True)

    max_total_attempts: int = 4
    max_deterministic_attempts: int = 2
    max_component_attempts: int = 2
    max_semantic_llm_calls: int = 1
    max_replan_attempts: int = 1
    max_latency_ms: float = 8000.0
    max_semantic_tokens: int = 1200

    used_total_attempts: int = 0
    used_deterministic_attempts: int = 0
    used_component_attempts: int = 0
    used_semantic_llm_calls: int = 0
    used_replan_attempts: int = 0
    used_semantic_tokens: int = 0
    elapsed_ms: float = 0.0


# ── Stage 14.1–14.4 Planning & Localization Contracts ─────────────────────


class RepairTask(BaseModel):
    """Normalized, deduplicated, privacy-sanitized repair unit (Stage 14.1–14.3)."""

    model_config = ConfigDict(frozen=True)

    task_id: str
    semantic_fingerprint: str
    issue_code: IssueCode
    repair_category: RepairCategory
    severity: str
    blocking: bool
    repairability: Repairability
    root_cause: RootCauseCategory
    provenance_stage: str = "unknown"
    affected_requirement_ids: tuple[str, ...] = ()
    affected_fields: tuple[str, ...] = ()
    evidence_summary: str = ""
    recommended_action: str = ""
    source_issue_codes: tuple[IssueCode, ...] = ()
    is_security: bool = False
    requires_clarification: bool = False
    conflicts_with: tuple[str, ...] = ()


class RepairBoundary(BaseModel):
    """Strict structural boundary that a patch must not exceed (Stage 14.3 & 14.7)."""

    model_config = ConfigDict(frozen=True)

    allowed_requirement_ids: tuple[str, ...] = ()
    affected_dependent_ids: tuple[str, ...] = ()
    allowed_fields: tuple[str, ...] = ()
    forbidden_fields: tuple[str, ...] = ()
    allow_add_requirement: bool = False
    allow_remove_requirement: bool = False
    allow_full_plan_replace: bool = False


class RepairPlan(BaseModel):
    """Selected strategy and repair boundary for a single correction iteration (Stage 14.4)."""

    model_config = ConfigDict(frozen=True)

    strategy: RepairStrategy
    target_task_ids: tuple[str, ...] = ()
    boundary: RepairBoundary
    rationale: str = ""
    estimated_llm_calls: int = 0


# ── Stage 14.5–14.8 Patch, Safety & Progress Contracts ────────────────────


class PatchOperation(BaseModel):
    """Single allowlisted atomic repair operation."""

    model_config = ConfigDict(frozen=True)

    op_id: str
    op_type: PatchOperationType
    target_requirement_id: str | None = None
    field_path: str
    before_value: Any = None
    after_value: Any = None
    evidence_ref: str = ""
    rationale: str = ""


class CorrectionPatch(BaseModel):
    """Structured transactional patch applied to a plan copy."""

    model_config = ConfigDict(frozen=True)

    patch_id: str
    strategy: RepairStrategy
    base_revision: int
    target_revision: int
    operations: tuple[PatchOperation, ...] = ()
    rationale: str = ""
    llm_generated: bool = False
    prompt_tokens: int = 0
    completion_tokens: int = 0


class PatchSafetyReport(BaseModel):
    """Result of actual structural diff verification against immutable/protected/boundary rules."""

    model_config = ConfigDict(frozen=True)

    safe: bool
    material_change: bool = False
    violations: tuple[str, ...] = ()
    modified_requirement_ids: tuple[str, ...] = ()
    modified_fields: tuple[str, ...] = ()
    touched_immutable_fields: tuple[str, ...] = ()
    touched_protected_fields: tuple[str, ...] = ()
    outside_boundary_changes: tuple[str, ...] = ()


class ProgressReport(BaseModel):
    """Comparison of Node 13 validation state before and after an attempt (Stage 14.8)."""

    model_config = ConfigDict(frozen=True)

    progress: RepairProgress
    hard_invariant_regressed: bool = False
    security_regressed: bool = False
    resolved_fingerprints: tuple[str, ...] = ()
    remaining_fingerprints: tuple[str, ...] = ()
    new_fingerprints: tuple[str, ...] = ()
    before_blocking_count: int = 0
    after_blocking_count: int = 0
    before_warning_count: int = 0
    after_warning_count: int = 0
    summary: str = ""


class CorrectionAttempt(BaseModel):
    """Immutable audit record for one correction iteration."""

    model_config = ConfigDict(frozen=True)

    attempt_number: int
    strategy: RepairStrategy
    base_revision: int
    candidate_revision: int
    base_digest: str
    candidate_digest: str
    patch: CorrectionPatch | None = None
    safety_report: PatchSafetyReport | None = None
    applied: bool = False
    rolled_back: bool = False
    rollback_reason: str = ""
    revalidation_status: ValidationStatus | None = None
    progress: ProgressReport | None = None
    retry_decision: RetryDecision | None = None
    llm_calls_used: int = 0
    latency_ms: float = 0.0
    error: str | None = None


class Node16FallbackHandoff(BaseModel):
    """Structured handoff payload routed to Node 16 when safe repair cannot complete."""

    model_config = ConfigDict(frozen=True)

    request_id: str
    trigger_status: CorrectionStatus
    reason_codes: tuple[str, ...] = ()
    unresolved_issue_codes: tuple[IssueCode, ...] = ()
    unresolved_requirement_ids: tuple[str, ...] = ()
    approved_requirement_ids: tuple[str, ...] = ()
    best_valid_or_partial_revision: int | None = None
    attempt_count: int = 0
    recommended_fallback_mode: str = "safe_broad_or_clarify"
    safe_user_message: str = ""
    diagnostics_summary: str = ""


class CorrectionDiagnostics(BaseModel):
    model_config = ConfigDict(frozen=True)

    request_id: str
    total_attempts: int = 0
    deterministic_attempts: int = 0
    component_attempts: int = 0
    semantic_llm_calls: int = 0
    replan_attempts: int = 0
    rollbacks: int = 0
    oscillations_detected: int = 0
    initial_status: ValidationStatus = ValidationStatus.REPAIR_REQUIRED
    final_status: ValidationStatus = ValidationStatus.REPAIR_REQUIRED
    initial_blocking_issues: int = 0
    final_blocking_issues: int = 0
    latency_ms: float = 0.0
    stage_timings_ms: dict[str, float] = Field(default_factory=dict)
    termination_reason: str = ""
    notes: tuple[str, ...] = ()


# ── Top-Level Input & Output Contracts ────────────────────────────────────


class CorrectionInput(BaseModel):
    """Complete immutable input for Node 14 PlanCorrectionEngine."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    request_id: str
    original_query: str
    current_plan: FolderSelectionResult | None = None
    validation_result: PlanValidationResult
    validation_input: PlanValidationInput
    folder_selection_input: FolderSelectionInput | None = None
    authorization_scope: AuthorizationScope = Field(default_factory=AuthorizationScope)
    academic_scope: AcademicScopeSnapshot | None = None
    current_registry_version: str | None = None
    executor_capabilities: ExecutorCapabilities | None = None
    config: CorrectionConfig = Field(default_factory=CorrectionConfig)
    # Optional injectable bounded semantic repair callback:
    # (prompt_payload: dict[str, Any]) -> dict[str, Any] | CorrectionPatch | None
    semantic_repair_fn: Callable[[dict[str, Any]], Any] | None = None
    # Optional cooperative cancellation check returning True if cancelled/disconnected
    cancellation_check: Callable[[], bool] | None = None


class CorrectionResult(BaseModel):
    """Authoritative output of Node 14 VGAPCE."""

    model_config = ConfigDict(frozen=True)

    schema_version: str = NODE14_SCHEMA_VERSION
    request_id: str
    status: CorrectionStatus
    initial_revision: int = 1
    final_revision: int = 1
    initial_plan_digest: str = ""
    final_plan_digest: str = ""
    corrected_plan: FolderSelectionResult | None = None
    final_validation: PlanValidationResult
    approved_requirement_ids: tuple[str, ...] = ()
    blocked_requirement_ids: tuple[str, ...] = ()
    attempts: tuple[CorrectionAttempt, ...] = ()
    repair_tasks: tuple[RepairTask, ...] = ()
    node16_handoff: Node16FallbackHandoff | None = None
    clarification_questions: tuple[str, ...] = ()
    reason_codes: tuple[str, ...] = ()
    diagnostics: CorrectionDiagnostics
