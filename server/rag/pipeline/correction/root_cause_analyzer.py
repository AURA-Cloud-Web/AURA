"""Stage 14.3: Root Cause Localization, Dependency-Directed Invalidation & Repair Boundary Construction."""
from __future__ import annotations

from collections import deque

from pipeline.folder_selection.schemas import FolderSelectionResult
from pipeline.plan_validation.issue_codes import ISSUE_SPECS, IssueCode
from pipeline.plan_validation.schemas import ValidationIssue

from .schemas import RepairBoundary, RepairStrategy, RepairTask, RootCauseCategory


# Immutable fields that NO repair strategy may ever modify
IMMUTABLE_SECURITY_FIELDS: tuple[str, ...] = (
    "request_id",
    "effective_role",
    "allowed_roles",
    "authorization_scope",
    "academic_scope",
    "delegated_domain",
    "authorization_fingerprint",
)

# Maps IssueCode -> (RootCauseCategory, provenance_stage)
_ROOT_CAUSE_MAP: dict[IssueCode, tuple[RootCauseCategory, str]] = {
    # Structural
    IssueCode.PLAN_MISSING: (RootCauseCategory.SCHEMA_DEFECT, "node12_folder_selection"),
    IssueCode.INVALID_SCHEMA_VERSION: (RootCauseCategory.SCHEMA_DEFECT, "node12_folder_selection"),
    IssueCode.MISSING_REQUIRED_FIELD: (RootCauseCategory.SCHEMA_DEFECT, "node12_folder_selection"),
    IssueCode.DUPLICATE_REQUIREMENT_ID: (RootCauseCategory.SCHEMA_DEFECT, "node9_decomposition"),
    IssueCode.EMPTY_REQUIREMENT_QUERY: (RootCauseCategory.INTENT_DRIFT, "node8_rewriting"),
    IssueCode.INVALID_NUMERIC_RANGE: (RootCauseCategory.SCHEMA_DEFECT, "node12_folder_selection"),
    IssueCode.INVALID_STATUS_COMBINATION: (RootCauseCategory.SCHEMA_DEFECT, "node12_folder_selection"),
    IssueCode.INVALID_ENUM_VALUE: (RootCauseCategory.SCHEMA_DEFECT, "node12_folder_selection"),
    IssueCode.UNBOUNDED_EXPANSION_BUDGET: (RootCauseCategory.FOLDER_SCOPE_ERROR, "node12_folder_selection"),
    IssueCode.MISSING_ENUMERATION_POLICY: (RootCauseCategory.ENUMERATION_POLICY_ERROR, "node12_folder_selection"),
    IssueCode.UNSAFE_PLAN_STRUCTURE: (RootCauseCategory.SCHEMA_DEFECT, "node12_folder_selection"),
    # Coverage
    IssueCode.MISSING_REQUIRED_REQUIREMENT: (RootCauseCategory.COVERAGE_GAP, "node9_decomposition"),
    IssueCode.PARTIAL_REQUIREMENT_COVERAGE: (RootCauseCategory.COVERAGE_GAP, "node9_decomposition"),
    IssueCode.MISSING_REQUESTED_ATTRIBUTE: (RootCauseCategory.COVERAGE_GAP, "node9_decomposition"),
    IssueCode.COMPARISON_SIDE_MISSING: (RootCauseCategory.COVERAGE_GAP, "node9_decomposition"),
    IssueCode.COMPARISON_ATTRIBUTE_ASYMMETRY: (RootCauseCategory.COVERAGE_GAP, "node9_decomposition"),
    IssueCode.UNSUPPORTED_ADDITIONAL_REQUIREMENT: (RootCauseCategory.COVERAGE_GAP, "node9_decomposition"),
    IssueCode.COMPOUND_QUESTION_DROPPED: (RootCauseCategory.COVERAGE_GAP, "node9_decomposition"),
    # Intent & constraints
    IssueCode.INTENT_DRIFT_DETECTED: (RootCauseCategory.INTENT_DRIFT, "node8_rewriting"),
    IssueCode.CONSTRAINT_LOST: (RootCauseCategory.CONSTRAINT_LOSS, "node8_rewriting"),
    IssueCode.CONSTRAINT_CONTRADICTED: (RootCauseCategory.CONSTRAINT_LOSS, "node8_rewriting"),
    IssueCode.UNSUPPORTED_CONSTRAINT_ADDED: (RootCauseCategory.CONSTRAINT_LOSS, "node8_rewriting"),
    IssueCode.NEGATION_DROPPED: (RootCauseCategory.CONSTRAINT_LOSS, "node8_rewriting"),
    IssueCode.EXCLUSION_DROPPED: (RootCauseCategory.CONSTRAINT_LOSS, "node8_rewriting"),
    IssueCode.BOOLEAN_LOGIC_CORRUPTED: (RootCauseCategory.CONSTRAINT_LOSS, "node8_rewriting"),
    IssueCode.ACADEMIC_DISTINCTION_COLLAPSED: (RootCauseCategory.CONSTRAINT_LOSS, "node10_entities"),
    IssueCode.TEMPORAL_CONSTRAINT_DRIFT: (RootCauseCategory.CONSTRAINT_LOSS, "node8_rewriting"),
    IssueCode.PROTECTED_SPAN_CORRUPTED: (RootCauseCategory.CONSTRAINT_LOSS, "node2_input"),
    IssueCode.MULTILINGUAL_MEANING_DRIFT: (RootCauseCategory.INTENT_DRIFT, "node8_rewriting"),
    IssueCode.UPSTREAM_REWRITE_ERROR_PROPAGATED: (RootCauseCategory.INTENT_DRIFT, "node8_rewriting"),
    # Entity / context grounding
    IssueCode.UNGROUNDED_ENTITY_SUBSTITUTION: (RootCauseCategory.ENTITY_GROUNDING_ERROR, "node10_entities"),
    IssueCode.UNRESOLVED_REFERENCE_SILENTLY_EXECUTED: (RootCauseCategory.UNRESOLVED_USER_AMBIGUITY, "node11_ambiguity"),
    IssueCode.UNRESOLVED_AMBIGUITY_EXECUTED: (RootCauseCategory.UNRESOLVED_USER_AMBIGUITY, "node11_ambiguity"),
    IssueCode.AMBIGUOUS_CANDIDATES_DROPPED: (RootCauseCategory.ENTITY_GROUNDING_ERROR, "node11_ambiguity"),
    IssueCode.CURRENT_TURN_OVERRIDE_LOST: (RootCauseCategory.CONSTRAINT_LOSS, "node7_followup"),
    IssueCode.COURSE_OFFERING_CONFLATED: (RootCauseCategory.ENTITY_GROUNDING_ERROR, "node10_entities"),
    IssueCode.ASSUMPTION_DISCLOSURE_DROPPED: (RootCauseCategory.ENTITY_GROUNDING_ERROR, "node11_ambiguity"),
    IssueCode.METADATA_MISMATCH_UNACKNOWLEDGED: (RootCauseCategory.REGISTRY_STALENESS, "node12_folder_selection"),
    # Folder scope
    IssueCode.INVALID_FOLDER_PATH: (RootCauseCategory.FOLDER_SCOPE_ERROR, "node12_folder_selection"),
    IssueCode.UNKNOWN_FOLDER: (RootCauseCategory.FOLDER_SCOPE_ERROR, "node12_folder_selection"),
    IssueCode.STALE_REGISTRY_VERSION: (RootCauseCategory.REGISTRY_STALENESS, "node12_folder_selection"),
    IssueCode.REGISTRY_UNAVAILABLE: (RootCauseCategory.INFRASTRUCTURE_ERROR, "node12_folder_selection"),
    IssueCode.UNJUSTIFIED_HARD_FOLDER_RESTRICTION: (RootCauseCategory.FOLDER_SCOPE_ERROR, "node12_folder_selection"),
    IssueCode.EXPLICIT_RESTRICTION_VIOLATED: (RootCauseCategory.FOLDER_SCOPE_ERROR, "node12_folder_selection"),
    IssueCode.FOLDER_EXCLUSION_CONFLICT: (RootCauseCategory.FOLDER_SCOPE_ERROR, "node12_folder_selection"),
    IssueCode.BROAD_FALLBACK_DISALLOWED_BY_RESTRICTION: (RootCauseCategory.FOLDER_SCOPE_ERROR, "node12_folder_selection"),
    IssueCode.COMPLETE_LIST_SCOPE_INCOMPLETE: (RootCauseCategory.ENUMERATION_POLICY_ERROR, "node12_folder_selection"),
    # Dependency & capability
    IssueCode.DEPENDENCY_CYCLE: (RootCauseCategory.DEPENDENCY_GRAPH_ERROR, "node9_decomposition"),
    IssueCode.SELF_DEPENDENCY: (RootCauseCategory.DEPENDENCY_GRAPH_ERROR, "node9_decomposition"),
    IssueCode.UNKNOWN_DEPENDENCY_REF: (RootCauseCategory.DEPENDENCY_GRAPH_ERROR, "node9_decomposition"),
    IssueCode.INVALID_DEFERRED_BINDING: (RootCauseCategory.DEPENDENCY_GRAPH_ERROR, "node12_folder_selection"),
    IssueCode.BLOCKED_DEPENDENCY_EXECUTABLE: (RootCauseCategory.DEPENDENCY_GRAPH_ERROR, "node12_folder_selection"),
    IssueCode.UNSUPPORTED_ENUMERATION_CAPABILITY: (RootCauseCategory.CAPABILITY_MISMATCH, "executor_capabilities"),
    IssueCode.UNSUPPORTED_EXECUTOR_FEATURE: (RootCauseCategory.CAPABILITY_MISMATCH, "executor_capabilities"),
    IssueCode.CAPABILITY_BUDGET_EXCEEDED: (RootCauseCategory.DEPENDENCY_GRAPH_ERROR, "node12_folder_selection"),
    # Semantic adjudication
    IssueCode.SEMANTIC_CONTRADICTION: (RootCauseCategory.INTENT_DRIFT, "node8_rewriting"),
    IssueCode.SEMANTIC_UNSUPPORTED: (RootCauseCategory.INTENT_DRIFT, "node8_rewriting"),
    IssueCode.SEMANTIC_PARTIAL_ENTAILMENT: (RootCauseCategory.COVERAGE_GAP, "node8_rewriting"),
    IssueCode.SEMANTIC_UNCERTAIN: (RootCauseCategory.UNRESOLVED_USER_AMBIGUITY, "node11_ambiguity"),
    IssueCode.SEMANTIC_ADJUDICATION_TIMEOUT: (RootCauseCategory.INFRASTRUCTURE_ERROR, "node13_adjudication"),
    IssueCode.SEMANTIC_ADJUDICATION_BUDGET_EXHAUSTED: (RootCauseCategory.INFRASTRUCTURE_ERROR, "node13_adjudication"),
    IssueCode.SEMANTIC_ADJUDICATION_PROVIDER_ERROR: (RootCauseCategory.INFRASTRUCTURE_ERROR, "node13_adjudication"),
    IssueCode.SEMANTIC_ADJUDICATION_INVALID_VERDICT: (RootCauseCategory.INFRASTRUCTURE_ERROR, "node13_adjudication"),
    IssueCode.SEMANTIC_ADJUDICATION_CANCELLED: (RootCauseCategory.INFRASTRUCTURE_ERROR, "node13_adjudication"),
}


# Fields allowed to be modified for each RootCauseCategory
_ALLOWED_FIELDS_BY_CAUSE: dict[RootCauseCategory, tuple[str, ...]] = {
    RootCauseCategory.SCHEMA_DEFECT: (
        "schema_version",
        "requirement_id",
        "resolved_query",
        "boost_config",
        "expansion_policy",
        "enumeration_policy",
        "coverage_status",
        "dispatchable_to_rag",
        "deduplicated_groups",
        "overall_strategy",
    ),
    RootCauseCategory.COVERAGE_GAP: (
        "requirement_plans",
        "resolved_query",
        "preserved_constraints",
        "deduplicated_groups",
        "overall_strategy",
    ),
    RootCauseCategory.CONSTRAINT_LOSS: (
        "resolved_query",
        "preserved_constraints",
        "assumptions",
        "reason_codes",
    ),
    RootCauseCategory.INTENT_DRIFT: (
        "resolved_query",
        "preserved_constraints",
        "assumptions",
        "reason_codes",
    ),
    RootCauseCategory.ENTITY_GROUNDING_ERROR: (
        "resolved_query",
        "preserved_constraints",
        "assumptions",
        "reason_codes",
    ),
    RootCauseCategory.FOLDER_SCOPE_ERROR: (
        "strategy",
        "coverage_status",
        "primary_folders",
        "secondary_folders",
        "excluded_folders",
        "top_level_folders",
        "boost_config",
        "expansion_policy",
        "source_restrictions",
        "deduplicated_groups",
        "overall_strategy",
        "reason_codes",
    ),
    RootCauseCategory.REGISTRY_STALENESS: (
        "registry_version",
        "primary_folders",
        "secondary_folders",
        "excluded_folders",
        "top_level_folders",
        "enumeration_policy",
        "expansion_policy",
        "deduplicated_groups",
    ),
    RootCauseCategory.DEPENDENCY_GRAPH_ERROR: (
        "deferred_plan",
        "coverage_status",
        "dispatchable_to_rag",
        "expansion_policy",
        "deduplicated_groups",
        "reason_codes",
    ),
    RootCauseCategory.ENUMERATION_POLICY_ERROR: (
        "strategy",
        "enumeration_policy",
        "expansion_policy",
        "primary_folders",
        "top_level_folders",
        "deduplicated_groups",
        "overall_strategy",
        "reason_codes",
    ),
}


def localize_root_cause(issue: ValidationIssue) -> tuple[RootCauseCategory, str]:
    """Map a Node 13 ValidationIssue to (RootCauseCategory, provenance_stage)."""
    spec = ISSUE_SPECS.get(issue.code)
    if spec and spec.is_security:
        return (RootCauseCategory.SECURITY_OR_PRIVACY_VIOLATION, "node4_precheck_or_node13_security")
    if issue.code in _ROOT_CAUSE_MAP:
        return _ROOT_CAUSE_MAP[issue.code]
    return (RootCauseCategory.UNKNOWN, "unknown")


def compute_affected_dependents(
    plan: FolderSelectionResult | None,
    seed_requirement_ids: tuple[str, ...] | set[str],
) -> tuple[str, ...]:
    """Dependency-directed invalidation: find all downstream requirements depending on `seed_requirement_ids`.

    Performs a safe BFS (handles cycles without infinite loops).
    """
    if plan is None or not seed_requirement_ids:
        return ()

    # Build reverse dependency adjacency: upstream_id -> list[downstream_id]
    dependents_map: dict[str, list[str]] = {}
    for rp in plan.requirement_plans:
        if rp.deferred_plan is not None:
            for dep in rp.deferred_plan.depends_on_requirement_ids:
                dependents_map.setdefault(dep, []).append(rp.requirement_id)

    seeds = set(seed_requirement_ids)
    visited = set(seeds)
    queue: deque[str] = deque(seeds)
    downstream: list[str] = []

    while queue:
        cur = queue.popleft()
        for child in dependents_map.get(cur, ()):
            if child not in visited:
                visited.add(child)
                downstream.append(child)
                queue.append(child)

    return tuple(sorted(downstream))


def build_repair_boundary(
    tasks: tuple[RepairTask, ...],
    plan: FolderSelectionResult | None,
    strategy: RepairStrategy,
) -> RepairBoundary:
    """Construct the minimal RepairBoundary for the targeted tasks and strategy."""
    if strategy == RepairStrategy.FULL_REPLAN:
        all_reqs = tuple(rp.requirement_id for rp in plan.requirement_plans) if plan else ()
        all_fields = tuple(
            sorted({f for fields in _ALLOWED_FIELDS_BY_CAUSE.values() for f in fields})
        )
        return RepairBoundary(
            allowed_requirement_ids=all_reqs,
            affected_dependent_ids=(),
            allowed_fields=all_fields,
            forbidden_fields=IMMUTABLE_SECURITY_FIELDS,
            allow_add_requirement=True,
            allow_remove_requirement=True,
            allow_full_plan_replace=True,
        )

    seed_reqs: set[str] = set()
    allowed_fields: set[str] = set()
    allow_add = False
    allow_remove = False

    for task in tasks:
        for req_id in task.affected_requirement_ids:
            if req_id:
                seed_reqs.add(req_id)
        for fld in task.affected_fields:
            if fld and fld not in IMMUTABLE_SECURITY_FIELDS:
                allowed_fields.add(fld)
        for fld in _ALLOWED_FIELDS_BY_CAUSE.get(task.root_cause, ()):
            allowed_fields.add(fld)
        if task.issue_code in (
            IssueCode.MISSING_REQUIRED_REQUIREMENT,
            IssueCode.COMPOUND_QUESTION_DROPPED,
            IssueCode.COMPARISON_SIDE_MISSING,
            IssueCode.PARTIAL_REQUIREMENT_COVERAGE,
            IssueCode.DUPLICATE_REQUIREMENT_ID,
        ):
            allow_add = True
        if task.issue_code in (
            IssueCode.UNSUPPORTED_ADDITIONAL_REQUIREMENT,
            IssueCode.DUPLICATE_REQUIREMENT_ID,
        ):
            allow_remove = True

    # If a global issue has no specific requirement_id (e.g., STALE_REGISTRY_VERSION, PLAN_MISSING),
    # allow touching all existing requirements for the specific allowed fields.
    if not seed_reqs and plan is not None:
        seed_reqs = {rp.requirement_id for rp in plan.requirement_plans}

    dependents = compute_affected_dependents(plan, seed_reqs)
    allowed_reqs = tuple(sorted(seed_reqs | set(dependents)))

    # If strategy is TARGETED_COMPONENT_REPAIR or REQUIREMENT_REPLAN, allow folder/scope fields
    if strategy in (RepairStrategy.TARGETED_COMPONENT_REPAIR, RepairStrategy.REQUIREMENT_REPLAN):
        allowed_fields.update(_ALLOWED_FIELDS_BY_CAUSE[RootCauseCategory.FOLDER_SCOPE_ERROR])
        allowed_fields.update(_ALLOWED_FIELDS_BY_CAUSE[RootCauseCategory.ENUMERATION_POLICY_ERROR])
        allowed_fields.update(_ALLOWED_FIELDS_BY_CAUSE[RootCauseCategory.DEPENDENCY_GRAPH_ERROR])
        allowed_fields.add("resolved_query")
        allowed_fields.add("preserved_constraints")

    # Never include immutable fields in allowed_fields
    allowed_fields.difference_update(IMMUTABLE_SECURITY_FIELDS)

    return RepairBoundary(
        allowed_requirement_ids=allowed_reqs,
        affected_dependent_ids=dependents,
        allowed_fields=tuple(sorted(allowed_fields)),
        forbidden_fields=IMMUTABLE_SECURITY_FIELDS,
        allow_add_requirement=allow_add,
        allow_remove_requirement=allow_remove,
        allow_full_plan_replace=False,
    )
