"""Stage 14.2: Evidence-Grounded Repairability Classification.

Classifies each validation issue using BOTH the issue code AND available upstream evidence
(Nodes 2–12 artifacts, authorization scope, registry health, executor capabilities) — never
relying on issue code alone.
"""
from __future__ import annotations

from pipeline.plan_validation.issue_codes import ISSUE_SPECS, IssueCode
from pipeline.plan_validation.schemas import ValidationIssue, ValidationStatus

from .schemas import CorrectionInput, Repairability


# Issues that are always deterministic when upstream grounding evidence exists
_DETERMINISTIC_GROUNDABLE_CODES: frozenset[IssueCode] = frozenset(
    {
        IssueCode.INVALID_SCHEMA_VERSION,
        IssueCode.MISSING_REQUIRED_FIELD,
        IssueCode.DUPLICATE_REQUIREMENT_ID,
        IssueCode.INVALID_NUMERIC_RANGE,
        IssueCode.INVALID_STATUS_COMBINATION,
        IssueCode.INVALID_ENUM_VALUE,
        IssueCode.UNBOUNDED_EXPANSION_BUDGET,
        IssueCode.MISSING_ENUMERATION_POLICY,
        IssueCode.UNSAFE_PLAN_STRUCTURE,
        IssueCode.MISSING_REQUIRED_REQUIREMENT,
        IssueCode.PARTIAL_REQUIREMENT_COVERAGE,
        IssueCode.MISSING_REQUESTED_ATTRIBUTE,
        IssueCode.COMPARISON_SIDE_MISSING,
        IssueCode.COMPARISON_ATTRIBUTE_ASYMMETRY,
        IssueCode.UNSUPPORTED_ADDITIONAL_REQUIREMENT,
        IssueCode.COMPOUND_QUESTION_DROPPED,
        IssueCode.CONSTRAINT_LOST,
        IssueCode.CONSTRAINT_CONTRADICTED,
        IssueCode.UNSUPPORTED_CONSTRAINT_ADDED,
        IssueCode.NEGATION_DROPPED,
        IssueCode.EXCLUSION_DROPPED,
        IssueCode.BOOLEAN_LOGIC_CORRUPTED,
        IssueCode.ACADEMIC_DISTINCTION_COLLAPSED,
        IssueCode.TEMPORAL_CONSTRAINT_DRIFT,
        IssueCode.PROTECTED_SPAN_CORRUPTED,
        IssueCode.CURRENT_TURN_OVERRIDE_LOST,
        IssueCode.AMBIGUOUS_CANDIDATES_DROPPED,
        IssueCode.COURSE_OFFERING_CONFLATED,
        IssueCode.ASSUMPTION_DISCLOSURE_DROPPED,
        IssueCode.INVALID_FOLDER_PATH,
        IssueCode.UNKNOWN_FOLDER,
        IssueCode.STALE_REGISTRY_VERSION,
        IssueCode.UNJUSTIFIED_HARD_FOLDER_RESTRICTION,
        IssueCode.EXPLICIT_RESTRICTION_VIOLATED,
        IssueCode.FOLDER_EXCLUSION_CONFLICT,
        IssueCode.BROAD_FALLBACK_DISALLOWED_BY_RESTRICTION,
        IssueCode.COMPLETE_LIST_SCOPE_INCOMPLETE,
        IssueCode.DEPENDENCY_CYCLE,
        IssueCode.SELF_DEPENDENCY,
        IssueCode.UNKNOWN_DEPENDENCY_REF,
        IssueCode.INVALID_DEFERRED_BINDING,
        IssueCode.BLOCKED_DEPENDENCY_EXECUTABLE,
        IssueCode.CAPABILITY_BUDGET_EXCEEDED,
    }
)

_INFRASTRUCTURE_CODES: frozenset[IssueCode] = frozenset(
    {
        IssueCode.REGISTRY_UNAVAILABLE,
        IssueCode.SEMANTIC_ADJUDICATION_TIMEOUT,
        IssueCode.SEMANTIC_ADJUDICATION_BUDGET_EXHAUSTED,
        IssueCode.SEMANTIC_ADJUDICATION_PROVIDER_ERROR,
        IssueCode.SEMANTIC_ADJUDICATION_CANCELLED,
    }
)

_NON_REPAIRABLE_CAPABILITY_CODES: frozenset[IssueCode] = frozenset(
    {
        IssueCode.UNSUPPORTED_ENUMERATION_CAPABILITY,
        IssueCode.UNSUPPORTED_EXECUTOR_FEATURE,
        IssueCode.CAPABILITY_VERSION_MISMATCH,
    }
)

_SEMANTIC_DRIFT_CODES: frozenset[IssueCode] = frozenset(
    {
        IssueCode.INTENT_DRIFT_DETECTED,
        IssueCode.MULTILINGUAL_MEANING_DRIFT,
        IssueCode.UPSTREAM_REWRITE_ERROR_PROPAGATED,
        IssueCode.UNGROUNDED_ENTITY_SUBSTITUTION,
        IssueCode.SEMANTIC_CONTRADICTION,
        IssueCode.SEMANTIC_UNSUPPORTED,
        IssueCode.SEMANTIC_PARTIAL_ENTAILMENT,
        IssueCode.EMPTY_REQUIREMENT_QUERY,
    }
)


def _has_upstream_grounding(corr_input: CorrectionInput) -> bool:
    """Check whether trusted upstream query/understanding/ambiguity evidence exists."""
    vi = corr_input.validation_input
    return bool(
        (corr_input.original_query and corr_input.original_query.strip())
        or vi.understanding_result is not None
        or vi.ambiguity_result is not None
    )


def _is_genuine_user_ambiguity(issue: ValidationIssue, corr_input: CorrectionInput) -> bool:
    """Distinguish genuine user-side ambiguity (requires clarification) from planner omission."""
    if issue.code in (
        IssueCode.UNRESOLVED_REFERENCE_SILENTLY_EXECUTED,
        IssueCode.UNRESOLVED_AMBIGUITY_EXECUTED,
    ):
        return True
    if issue.code == IssueCode.SEMANTIC_UNCERTAIN:
        return True
    # Check if Node 11 explicitly flagged clarification
    amb = corr_input.validation_input.ambiguity_result
    if amb is not None and getattr(amb, "requires_clarification", False):
        return True
    return False


def classify_repairability(issue: ValidationIssue, corr_input: CorrectionInput) -> Repairability:
    """Classify an issue into its evidence-grounded Repairability category."""
    spec = ISSUE_SPECS.get(issue.code)

    # 1. Hard security / privacy / authorization invariants are NEVER repairable by Node 14
    if (
        (spec and spec.is_security)
        or corr_input.validation_result.status == ValidationStatus.SECURITY_BLOCKED
    ):
        if spec and spec.is_security:
            return Repairability.SECURITY_BLOCKED

    # 2. Infrastructure failures (timeouts, provider errors, unavailable registry)
    if issue.code in _INFRASTRUCTURE_CODES:
        return Repairability.INFRASTRUCTURE_FAILURE

    # 3. Genuine user ambiguity -> Clarification (never guess!)
    if _is_genuine_user_ambiguity(issue, corr_input):
        return Repairability.CLARIFICATION_REQUIRED

    # 4. Executor capability mismatches -> Non-repairable (must route to Node 16 fallback)
    if issue.code in _NON_REPAIRABLE_CAPABILITY_CODES:
        return Repairability.NON_REPAIRABLE

    # 5. Missing plan entirely -> Replan required (if folder_selection_input is available)
    if issue.code == IssueCode.PLAN_MISSING:
        if corr_input.folder_selection_input is not None:
            return Repairability.REPLAN_REQUIRED
        return Repairability.NON_REPAIRABLE

    # 6. Metadata mismatch warning is informational / non-blocking
    if issue.code == IssueCode.METADATA_MISMATCH_UNACKNOWLEDGED:
        return Repairability.NON_REPAIRABLE

    # 7. Folder-scope issues when registry is healthy and Node 12 input is available
    if issue.code in (IssueCode.UNKNOWN_FOLDER, IssueCode.INVALID_FOLDER_PATH, IssueCode.STALE_REGISTRY_VERSION):
        if corr_input.validation_input.authorized_folder_view is not None:
            return Repairability.DETERMINISTIC
        if corr_input.folder_selection_input is not None:
            return Repairability.COMPONENT_REPAIR
        return Repairability.NON_REPAIRABLE

    # 8. Deterministic groundable defects
    if issue.code in _DETERMINISTIC_GROUNDABLE_CODES:
        if _has_upstream_grounding(corr_input):
            return Repairability.DETERMINISTIC
        if corr_input.folder_selection_input is not None:
            return Repairability.COMPONENT_REPAIR
        return Repairability.NON_REPAIRABLE

    # 9. Semantic / rewrite / entity substitution issues
    if issue.code in _SEMANTIC_DRIFT_CODES:
        # Empty query or clear original_query anchor can often be repaired deterministically first
        if issue.code == IssueCode.EMPTY_REQUIREMENT_QUERY and _has_upstream_grounding(corr_input):
            return Repairability.DETERMINISTIC
        if issue.code == IssueCode.UNGROUNDED_ENTITY_SUBSTITUTION and _has_upstream_grounding(corr_input):
            return Repairability.DETERMINISTIC
        if corr_input.config.allow_semantic_llm_repair and corr_input.semantic_repair_fn is not None:
            return Repairability.SEMANTIC
        if _has_upstream_grounding(corr_input):
            return Repairability.DETERMINISTIC
        return Repairability.NON_REPAIRABLE

    # 10. Default fallback
    if spec and spec.requires_clarification:
        return Repairability.CLARIFICATION_REQUIRED
    if spec and spec.requires_fallback:
        return Repairability.NON_REPAIRABLE
    return Repairability.NON_REPAIRABLE
