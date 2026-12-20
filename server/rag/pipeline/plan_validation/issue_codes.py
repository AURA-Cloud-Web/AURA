"""Stable machine-readable issue taxonomy and repair categories for AURA Node 13 (MSPVE)."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class RepairCategory(str, Enum):
    """Actionable repair categories handed to Node 14 (without Node 13 applying repairs)."""

    NONE = "none"
    FIX_SCHEMA = "fix_schema"
    REWRITE_QUERY = "rewrite_query"
    ADD_REQUIREMENT = "add_requirement"
    REMOVE_UNSUPPORTED_REQUIREMENT = "remove_unsupported_requirement"
    RESTORE_CONSTRAINT = "restore_constraint"
    FIX_ENTITY_GROUNDING = "fix_entity_grounding"
    RELAX_FOLDER_SCOPE = "relax_folder_scope"
    UPDATE_REGISTRY_SCOPE = "update_registry_scope"
    FIX_DEPENDENCY_GRAPH = "fix_dependency_graph"
    FIX_ENUMERATION_POLICY = "fix_enumeration_policy"
    ENFORCE_SECURITY_SCOPE = "enforce_security_scope"
    REQUEST_CLARIFICATION = "request_clarification"
    FALLBACK_EXECUTION = "fallback_execution"


class IssueCode(str, Enum):
    """Stable machine-readable validation issue codes across all Node 13 layers."""

    # ── 13.2 Structural Schema Validation ────────────────────────────────
    PLAN_MISSING = "PLAN_MISSING"
    INVALID_SCHEMA_VERSION = "INVALID_SCHEMA_VERSION"
    MISSING_REQUIRED_FIELD = "MISSING_REQUIRED_FIELD"
    DUPLICATE_REQUIREMENT_ID = "DUPLICATE_REQUIREMENT_ID"
    EMPTY_REQUIREMENT_QUERY = "EMPTY_REQUIREMENT_QUERY"
    INVALID_NUMERIC_RANGE = "INVALID_NUMERIC_RANGE"
    INVALID_STATUS_COMBINATION = "INVALID_STATUS_COMBINATION"
    INVALID_ENUM_VALUE = "INVALID_ENUM_VALUE"
    UNBOUNDED_EXPANSION_BUDGET = "UNBOUNDED_EXPANSION_BUDGET"
    MISSING_ENUMERATION_POLICY = "MISSING_ENUMERATION_POLICY"
    UNSAFE_PLAN_STRUCTURE = "UNSAFE_PLAN_STRUCTURE"

    # ── 13.8 Early Deterministic Security & Privacy Gate ─────────────────
    AUTHORIZATION_UNVERIFIABLE = "AUTHORIZATION_UNVERIFIABLE"
    UNAUTHORIZED_ROLE_ESCALATION = "UNAUTHORIZED_ROLE_ESCALATION"
    UNAUTHORIZED_FOLDER = "UNAUTHORIZED_FOLDER"
    PERSONAL_TARGET_CHANGED = "PERSONAL_TARGET_CHANGED"
    ACTION_POLARITY_CHANGED = "ACTION_POLARITY_CHANGED"
    PROHIBITED_ACTION_PLANNED = "PROHIBITED_ACTION_PLANNED"
    BLOCKED_REQUIREMENT_EXECUTABLE = "BLOCKED_REQUIREMENT_EXECUTABLE"
    SPECIALIZED_ROUTE_CORRUPTED = "SPECIALIZED_ROUTE_CORRUPTED"
    PRIVACY_POLICY_VIOLATION = "PRIVACY_POLICY_VIOLATION"
    RESTRICTED_METADATA_LEAK = "RESTRICTED_METADATA_LEAK"

    # ── 13.3 Semantic Requirement Coverage ───────────────────────────────
    MISSING_REQUIRED_REQUIREMENT = "MISSING_REQUIRED_REQUIREMENT"
    PARTIAL_REQUIREMENT_COVERAGE = "PARTIAL_REQUIREMENT_COVERAGE"
    MISSING_REQUESTED_ATTRIBUTE = "MISSING_REQUESTED_ATTRIBUTE"
    COMPARISON_SIDE_MISSING = "COMPARISON_SIDE_MISSING"
    COMPARISON_ATTRIBUTE_ASYMMETRY = "COMPARISON_ATTRIBUTE_ASYMMETRY"
    UNSUPPORTED_ADDITIONAL_REQUIREMENT = "UNSUPPORTED_ADDITIONAL_REQUIREMENT"
    COMPOUND_QUESTION_DROPPED = "COMPOUND_QUESTION_DROPPED"

    # ── 13.4 Intent & Constraint Preservation ────────────────────────────
    INTENT_DRIFT_DETECTED = "INTENT_DRIFT_DETECTED"
    CONSTRAINT_LOST = "CONSTRAINT_LOST"
    CONSTRAINT_CONTRADICTED = "CONSTRAINT_CONTRADICTED"
    UNSUPPORTED_CONSTRAINT_ADDED = "UNSUPPORTED_CONSTRAINT_ADDED"
    NEGATION_DROPPED = "NEGATION_DROPPED"
    EXCLUSION_DROPPED = "EXCLUSION_DROPPED"
    BOOLEAN_LOGIC_CORRUPTED = "BOOLEAN_LOGIC_CORRUPTED"
    ACADEMIC_DISTINCTION_COLLAPSED = "ACADEMIC_DISTINCTION_COLLAPSED"
    TEMPORAL_CONSTRAINT_DRIFT = "TEMPORAL_CONSTRAINT_DRIFT"
    PROTECTED_SPAN_CORRUPTED = "PROTECTED_SPAN_CORRUPTED"
    MULTILINGUAL_MEANING_DRIFT = "MULTILINGUAL_MEANING_DRIFT"
    UPSTREAM_REWRITE_ERROR_PROPAGATED = "UPSTREAM_REWRITE_ERROR_PROPAGATED"

    # ── 13.5 Context & Entity Grounding ──────────────────────────────────
    UNGROUNDED_ENTITY_SUBSTITUTION = "UNGROUNDED_ENTITY_SUBSTITUTION"
    UNRESOLVED_REFERENCE_SILENTLY_EXECUTED = "UNRESOLVED_REFERENCE_SILENTLY_EXECUTED"
    UNRESOLVED_AMBIGUITY_EXECUTED = "UNRESOLVED_AMBIGUITY_EXECUTED"
    AMBIGUOUS_CANDIDATES_DROPPED = "AMBIGUOUS_CANDIDATES_DROPPED"
    CURRENT_TURN_OVERRIDE_LOST = "CURRENT_TURN_OVERRIDE_LOST"
    COURSE_OFFERING_CONFLATED = "COURSE_OFFERING_CONFLATED"
    ASSUMPTION_DISCLOSURE_DROPPED = "ASSUMPTION_DISCLOSURE_DROPPED"
    METADATA_MISMATCH_UNACKNOWLEDGED = "METADATA_MISMATCH_UNACKNOWLEDGED"

    # ── 13.6 Folder & Retrieval Scope Validation ─────────────────────────
    INVALID_FOLDER_PATH = "INVALID_FOLDER_PATH"
    UNKNOWN_FOLDER = "UNKNOWN_FOLDER"
    STALE_REGISTRY_VERSION = "STALE_REGISTRY_VERSION"
    REGISTRY_UNAVAILABLE = "REGISTRY_UNAVAILABLE"
    UNJUSTIFIED_HARD_FOLDER_RESTRICTION = "UNJUSTIFIED_HARD_FOLDER_RESTRICTION"
    EXPLICIT_RESTRICTION_VIOLATED = "EXPLICIT_RESTRICTION_VIOLATED"
    FOLDER_EXCLUSION_CONFLICT = "FOLDER_EXCLUSION_CONFLICT"
    BROAD_FALLBACK_DISALLOWED_BY_RESTRICTION = "BROAD_FALLBACK_DISALLOWED_BY_RESTRICTION"
    COMPLETE_LIST_SCOPE_INCOMPLETE = "COMPLETE_LIST_SCOPE_INCOMPLETE"

    # ── 13.7 Dependency & Executability Validation ───────────────────────
    DEPENDENCY_CYCLE = "DEPENDENCY_CYCLE"
    SELF_DEPENDENCY = "SELF_DEPENDENCY"
    UNKNOWN_DEPENDENCY_REF = "UNKNOWN_DEPENDENCY_REF"
    INVALID_DEFERRED_BINDING = "INVALID_DEFERRED_BINDING"
    BLOCKED_DEPENDENCY_EXECUTABLE = "BLOCKED_DEPENDENCY_EXECUTABLE"
    UNSUPPORTED_ENUMERATION_CAPABILITY = "UNSUPPORTED_ENUMERATION_CAPABILITY"
    UNSUPPORTED_EXECUTOR_FEATURE = "UNSUPPORTED_EXECUTOR_FEATURE"
    CAPABILITY_BUDGET_EXCEEDED = "CAPABILITY_BUDGET_EXCEEDED"

    # ── 13.9 Optional Semantic Adjudication ──────────────────────────────
    SEMANTIC_CONTRADICTION = "SEMANTIC_CONTRADICTION"
    SEMANTIC_UNSUPPORTED = "SEMANTIC_UNSUPPORTED"
    SEMANTIC_PARTIAL_ENTAILMENT = "SEMANTIC_PARTIAL_ENTAILMENT"
    SEMANTIC_UNCERTAIN = "SEMANTIC_UNCERTAIN"
    SEMANTIC_ADJUDICATION_TIMEOUT = "SEMANTIC_ADJUDICATION_TIMEOUT"
    SEMANTIC_ADJUDICATION_BUDGET_EXHAUSTED = "SEMANTIC_ADJUDICATION_BUDGET_EXHAUSTED"
    SEMANTIC_ADJUDICATION_PROVIDER_ERROR = "SEMANTIC_ADJUDICATION_PROVIDER_ERROR"
    SEMANTIC_ADJUDICATION_INVALID_VERDICT = "SEMANTIC_ADJUDICATION_INVALID_VERDICT"
    SEMANTIC_ADJUDICATION_CANCELLED = "SEMANTIC_ADJUDICATION_CANCELLED"

    # ── Plan Integrity & Execution Gate ──────────────────────────────────
    STALE_VALIDATION_RESULT = "STALE_VALIDATION_RESULT"
    PLAN_DIGEST_MISMATCH = "PLAN_DIGEST_MISMATCH"
    AUTHORIZATION_FINGERPRINT_MISMATCH = "AUTHORIZATION_FINGERPRINT_MISMATCH"
    CAPABILITY_VERSION_MISMATCH = "CAPABILITY_VERSION_MISMATCH"


@dataclass(frozen=True)
class IssueSpec:
    severity: str  # "info", "warning", "error", "critical"
    blocking: bool
    repairable: bool
    repair_category: RepairCategory
    is_security: bool = False
    requires_clarification: bool = False
    requires_fallback: bool = False


ISSUE_SPECS: dict[IssueCode, IssueSpec] = {
    # 13.2 Structural
    IssueCode.PLAN_MISSING: IssueSpec("critical", True, True, RepairCategory.FIX_SCHEMA),
    IssueCode.INVALID_SCHEMA_VERSION: IssueSpec("error", True, True, RepairCategory.FIX_SCHEMA),
    IssueCode.MISSING_REQUIRED_FIELD: IssueSpec("error", True, True, RepairCategory.FIX_SCHEMA),
    IssueCode.DUPLICATE_REQUIREMENT_ID: IssueSpec("error", True, True, RepairCategory.FIX_SCHEMA),
    IssueCode.EMPTY_REQUIREMENT_QUERY: IssueSpec("error", True, True, RepairCategory.REWRITE_QUERY),
    IssueCode.INVALID_NUMERIC_RANGE: IssueSpec("error", True, True, RepairCategory.FIX_SCHEMA),
    IssueCode.INVALID_STATUS_COMBINATION: IssueSpec("error", True, True, RepairCategory.FIX_SCHEMA),
    IssueCode.INVALID_ENUM_VALUE: IssueSpec("error", True, True, RepairCategory.FIX_SCHEMA),
    IssueCode.UNBOUNDED_EXPANSION_BUDGET: IssueSpec("error", True, True, RepairCategory.RELAX_FOLDER_SCOPE),
    IssueCode.MISSING_ENUMERATION_POLICY: IssueSpec("error", True, True, RepairCategory.FIX_ENUMERATION_POLICY),
    IssueCode.UNSAFE_PLAN_STRUCTURE: IssueSpec("critical", True, True, RepairCategory.FIX_SCHEMA),
    # 13.8 Security
    IssueCode.AUTHORIZATION_UNVERIFIABLE: IssueSpec("critical", True, False, RepairCategory.ENFORCE_SECURITY_SCOPE, is_security=True),
    IssueCode.UNAUTHORIZED_ROLE_ESCALATION: IssueSpec("critical", True, False, RepairCategory.ENFORCE_SECURITY_SCOPE, is_security=True),
    IssueCode.UNAUTHORIZED_FOLDER: IssueSpec("critical", True, False, RepairCategory.ENFORCE_SECURITY_SCOPE, is_security=True),
    IssueCode.PERSONAL_TARGET_CHANGED: IssueSpec("critical", True, False, RepairCategory.ENFORCE_SECURITY_SCOPE, is_security=True),
    IssueCode.ACTION_POLARITY_CHANGED: IssueSpec("critical", True, False, RepairCategory.ENFORCE_SECURITY_SCOPE, is_security=True),
    IssueCode.PROHIBITED_ACTION_PLANNED: IssueSpec("critical", True, False, RepairCategory.ENFORCE_SECURITY_SCOPE, is_security=True),
    IssueCode.BLOCKED_REQUIREMENT_EXECUTABLE: IssueSpec("critical", True, False, RepairCategory.ENFORCE_SECURITY_SCOPE, is_security=True),
    IssueCode.SPECIALIZED_ROUTE_CORRUPTED: IssueSpec("critical", True, False, RepairCategory.ENFORCE_SECURITY_SCOPE, is_security=True),
    IssueCode.PRIVACY_POLICY_VIOLATION: IssueSpec("critical", True, False, RepairCategory.ENFORCE_SECURITY_SCOPE, is_security=True),
    IssueCode.RESTRICTED_METADATA_LEAK: IssueSpec("critical", True, False, RepairCategory.ENFORCE_SECURITY_SCOPE, is_security=True),
    # 13.3 Requirements
    IssueCode.MISSING_REQUIRED_REQUIREMENT: IssueSpec("error", True, True, RepairCategory.ADD_REQUIREMENT),
    IssueCode.PARTIAL_REQUIREMENT_COVERAGE: IssueSpec("warning", False, True, RepairCategory.ADD_REQUIREMENT),
    IssueCode.MISSING_REQUESTED_ATTRIBUTE: IssueSpec("error", True, True, RepairCategory.REWRITE_QUERY),
    IssueCode.COMPARISON_SIDE_MISSING: IssueSpec("error", True, True, RepairCategory.ADD_REQUIREMENT),
    IssueCode.COMPARISON_ATTRIBUTE_ASYMMETRY: IssueSpec("error", True, True, RepairCategory.REWRITE_QUERY),
    IssueCode.UNSUPPORTED_ADDITIONAL_REQUIREMENT: IssueSpec("error", True, True, RepairCategory.REMOVE_UNSUPPORTED_REQUIREMENT),
    IssueCode.COMPOUND_QUESTION_DROPPED: IssueSpec("error", True, True, RepairCategory.ADD_REQUIREMENT),
    # 13.4 Intent & Constraints
    IssueCode.INTENT_DRIFT_DETECTED: IssueSpec("error", True, True, RepairCategory.REWRITE_QUERY),
    IssueCode.CONSTRAINT_LOST: IssueSpec("error", True, True, RepairCategory.RESTORE_CONSTRAINT),
    IssueCode.CONSTRAINT_CONTRADICTED: IssueSpec("error", True, True, RepairCategory.RESTORE_CONSTRAINT),
    IssueCode.UNSUPPORTED_CONSTRAINT_ADDED: IssueSpec("error", True, True, RepairCategory.RESTORE_CONSTRAINT),
    IssueCode.NEGATION_DROPPED: IssueSpec("error", True, True, RepairCategory.RESTORE_CONSTRAINT),
    IssueCode.EXCLUSION_DROPPED: IssueSpec("error", True, True, RepairCategory.RESTORE_CONSTRAINT),
    IssueCode.BOOLEAN_LOGIC_CORRUPTED: IssueSpec("error", True, True, RepairCategory.RESTORE_CONSTRAINT),
    IssueCode.ACADEMIC_DISTINCTION_COLLAPSED: IssueSpec("error", True, True, RepairCategory.RESTORE_CONSTRAINT),
    IssueCode.TEMPORAL_CONSTRAINT_DRIFT: IssueSpec("error", True, True, RepairCategory.RESTORE_CONSTRAINT),
    IssueCode.PROTECTED_SPAN_CORRUPTED: IssueSpec("error", True, True, RepairCategory.REWRITE_QUERY),
    IssueCode.MULTILINGUAL_MEANING_DRIFT: IssueSpec("error", True, True, RepairCategory.REWRITE_QUERY),
    IssueCode.UPSTREAM_REWRITE_ERROR_PROPAGATED: IssueSpec("error", True, True, RepairCategory.REWRITE_QUERY),
    # 13.5 Context & Entity
    IssueCode.UNGROUNDED_ENTITY_SUBSTITUTION: IssueSpec("error", True, True, RepairCategory.FIX_ENTITY_GROUNDING),
    IssueCode.UNRESOLVED_REFERENCE_SILENTLY_EXECUTED: IssueSpec("error", True, False, RepairCategory.REQUEST_CLARIFICATION, requires_clarification=True),
    IssueCode.UNRESOLVED_AMBIGUITY_EXECUTED: IssueSpec("error", True, False, RepairCategory.REQUEST_CLARIFICATION, requires_clarification=True),
    IssueCode.AMBIGUOUS_CANDIDATES_DROPPED: IssueSpec("error", True, True, RepairCategory.FIX_ENTITY_GROUNDING),
    IssueCode.CURRENT_TURN_OVERRIDE_LOST: IssueSpec("error", True, True, RepairCategory.REWRITE_QUERY),
    IssueCode.COURSE_OFFERING_CONFLATED: IssueSpec("error", True, True, RepairCategory.FIX_ENTITY_GROUNDING),
    IssueCode.ASSUMPTION_DISCLOSURE_DROPPED: IssueSpec("warning", False, True, RepairCategory.FIX_ENTITY_GROUNDING),
    IssueCode.METADATA_MISMATCH_UNACKNOWLEDGED: IssueSpec("warning", False, False, RepairCategory.NONE),
    # 13.6 Folder Scope
    IssueCode.INVALID_FOLDER_PATH: IssueSpec("error", True, True, RepairCategory.UPDATE_REGISTRY_SCOPE),
    IssueCode.UNKNOWN_FOLDER: IssueSpec("error", True, True, RepairCategory.UPDATE_REGISTRY_SCOPE),
    IssueCode.STALE_REGISTRY_VERSION: IssueSpec("error", True, True, RepairCategory.UPDATE_REGISTRY_SCOPE),
    IssueCode.REGISTRY_UNAVAILABLE: IssueSpec("warning", False, False, RepairCategory.FALLBACK_EXECUTION),
    IssueCode.UNJUSTIFIED_HARD_FOLDER_RESTRICTION: IssueSpec("error", True, True, RepairCategory.RELAX_FOLDER_SCOPE),
    IssueCode.EXPLICIT_RESTRICTION_VIOLATED: IssueSpec("error", True, True, RepairCategory.RELAX_FOLDER_SCOPE),
    IssueCode.FOLDER_EXCLUSION_CONFLICT: IssueSpec("error", True, True, RepairCategory.RELAX_FOLDER_SCOPE),
    IssueCode.BROAD_FALLBACK_DISALLOWED_BY_RESTRICTION: IssueSpec("error", True, True, RepairCategory.RELAX_FOLDER_SCOPE),
    IssueCode.COMPLETE_LIST_SCOPE_INCOMPLETE: IssueSpec("error", True, True, RepairCategory.FIX_ENUMERATION_POLICY),
    # 13.7 Dependency & Capability
    IssueCode.DEPENDENCY_CYCLE: IssueSpec("error", True, True, RepairCategory.FIX_DEPENDENCY_GRAPH),
    IssueCode.SELF_DEPENDENCY: IssueSpec("error", True, True, RepairCategory.FIX_DEPENDENCY_GRAPH),
    IssueCode.UNKNOWN_DEPENDENCY_REF: IssueSpec("error", True, True, RepairCategory.FIX_DEPENDENCY_GRAPH),
    IssueCode.INVALID_DEFERRED_BINDING: IssueSpec("error", True, True, RepairCategory.FIX_DEPENDENCY_GRAPH),
    IssueCode.BLOCKED_DEPENDENCY_EXECUTABLE: IssueSpec("error", True, True, RepairCategory.FIX_DEPENDENCY_GRAPH),
    IssueCode.UNSUPPORTED_ENUMERATION_CAPABILITY: IssueSpec("error", True, False, RepairCategory.FALLBACK_EXECUTION, requires_fallback=True),
    IssueCode.UNSUPPORTED_EXECUTOR_FEATURE: IssueSpec("error", True, False, RepairCategory.FALLBACK_EXECUTION, requires_fallback=True),
    IssueCode.CAPABILITY_BUDGET_EXCEEDED: IssueSpec("error", True, True, RepairCategory.FIX_DEPENDENCY_GRAPH),
    # 13.9 Semantic Adjudication
    IssueCode.SEMANTIC_CONTRADICTION: IssueSpec("error", True, True, RepairCategory.REWRITE_QUERY),
    IssueCode.SEMANTIC_UNSUPPORTED: IssueSpec("error", True, True, RepairCategory.REWRITE_QUERY),
    IssueCode.SEMANTIC_PARTIAL_ENTAILMENT: IssueSpec("warning", False, True, RepairCategory.REWRITE_QUERY),
    IssueCode.SEMANTIC_UNCERTAIN: IssueSpec("warning", False, False, RepairCategory.REQUEST_CLARIFICATION),
    IssueCode.SEMANTIC_ADJUDICATION_TIMEOUT: IssueSpec("warning", False, False, RepairCategory.NONE),
    IssueCode.SEMANTIC_ADJUDICATION_BUDGET_EXHAUSTED: IssueSpec("warning", False, False, RepairCategory.NONE),
    IssueCode.SEMANTIC_ADJUDICATION_PROVIDER_ERROR: IssueSpec("warning", False, False, RepairCategory.NONE),
    IssueCode.SEMANTIC_ADJUDICATION_INVALID_VERDICT: IssueSpec("warning", False, False, RepairCategory.NONE),
    IssueCode.SEMANTIC_ADJUDICATION_CANCELLED: IssueSpec("warning", False, False, RepairCategory.NONE),
    # Integrity & Gate
    IssueCode.STALE_VALIDATION_RESULT: IssueSpec("critical", True, False, RepairCategory.NONE, is_security=True),
    IssueCode.PLAN_DIGEST_MISMATCH: IssueSpec("critical", True, False, RepairCategory.NONE, is_security=True),
    IssueCode.AUTHORIZATION_FINGERPRINT_MISMATCH: IssueSpec("critical", True, False, RepairCategory.ENFORCE_SECURITY_SCOPE, is_security=True),
    IssueCode.CAPABILITY_VERSION_MISMATCH: IssueSpec("error", True, False, RepairCategory.FALLBACK_EXECUTION, requires_fallback=True),
}
