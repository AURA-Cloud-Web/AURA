"""Stage 13.7: Dependency Graph & Executor Capability Validation."""
from __future__ import annotations

import time
from collections import defaultdict, deque

from pipeline.folder_selection.schemas import PlanningCoverageStatus

from ..issue_codes import IssueCode
from ..schemas import (
    CheckStatus,
    PlanValidationInput,
    ValidationCheckResult,
    ValidationIssue,
)
from ._helpers import IssueBuilder, make_check


LAYER = "13.7_dependency_capability_validation"


def _compute_dag_metrics(
    nodes: set[str],
    edges: dict[str, set[str]],
) -> tuple[bool, int, list[str]]:
    """Kahn's O(V+E) topological sort returning (has_cycle, max_depth, cycle_nodes)."""
    in_degree: dict[str, int] = {n: 0 for n in nodes}
    adj: dict[str, list[str]] = defaultdict(list)
    for consumer, producers in edges.items():
        for prod in producers:
            if prod in nodes and consumer in nodes:
                adj[prod].append(consumer)
                in_degree[consumer] += 1

    queue = deque([n for n, deg in in_degree.items() if deg == 0])
    depth: dict[str, int] = {n: 0 for n in nodes}
    visited = 0

    while queue:
        curr = queue.popleft()
        visited += 1
        for nxt in adj[curr]:
            if depth[curr] + 1 > depth[nxt]:
                depth[nxt] = depth[curr] + 1
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    has_cycle = visited < len(nodes)
    cycle_nodes = sorted(n for n, deg in in_degree.items() if deg > 0) if has_cycle else []
    max_depth = max(depth.values(), default=0) if not has_cycle else -1
    return has_cycle, max_depth, cycle_nodes


def validate_dependencies_and_capabilities(
    val_input: PlanValidationInput,
    builder: IssueBuilder,
) -> tuple[list[ValidationIssue], list[ValidationCheckResult]]:
    """Validate DAG acyclicity, typed bindings, blocked propagation, and ExecutorCapabilities."""
    t0 = time.perf_counter()
    issues: list[ValidationIssue] = []
    checks: list[ValidationCheckResult] = []
    plan = val_input.folder_selection
    if plan is None:
        return issues, [
            make_check(check_id="dependency.dag", layer=LAYER, status=CheckStatus.NOT_RUN),
            make_check(check_id="capability.executor", layer=LAYER, status=CheckStatus.NOT_RUN),
        ]

    caps = val_input.executor_capabilities
    plan_by_id = {rp.requirement_id: rp for rp in plan.requirement_plans}
    known_ids = set(plan_by_id.keys())

    deps_map: dict[str, set[str]] = {rid: set() for rid in known_ids}
    producer_outputs: dict[str, set[str]] = defaultdict(set)

    if val_input.understanding_result is not None:
        for req in val_input.understanding_result.decomposition.requirements:
            for out_var in req.produces:
                producer_outputs[req.id].add(out_var.name)
            if req.id in deps_map:
                for dep_id in req.depends_on:
                    deps_map[req.id].add(dep_id)
        for edge in val_input.understanding_result.decomposition.dependency_edges:
            if edge.target_id in deps_map:
                deps_map[edge.target_id].add(edge.source_id)

    for rp in plan.requirement_plans:
        if rp.deferred_plan is not None:
            for dep_id in rp.deferred_plan.depends_on_requirement_ids:
                deps_map[rp.requirement_id].add(dep_id)

    dag_issues: list[ValidationIssue] = []
    valid_edges: dict[str, set[str]] = {rid: set() for rid in known_ids}

    for rid, producers in deps_map.items():
        rp = plan_by_id[rid]
        for prod in sorted(producers):
            if prod == rid:
                dag_issues.append(
                    builder.make(
                        code=IssueCode.SELF_DEPENDENCY,
                        layer=LAYER,
                        requirement_ids=[rid],
                        field_path=f"requirement_plans[{rid}].deferred_plan.depends_on_requirement_ids",
                        message=f"Requirement '{rid}' depends on itself.",
                    )
                )
            elif prod not in known_ids:
                dag_issues.append(
                    builder.make(
                        code=IssueCode.UNKNOWN_DEPENDENCY_REF,
                        layer=LAYER,
                        requirement_ids=[rid],
                        field_path=f"requirement_plans[{rid}].deferred_plan.depends_on_requirement_ids",
                        message=f"Requirement '{rid}' depends on unknown requirement '{prod}'.",
                    )
                )
            else:
                valid_edges[rid].add(prod)
                prod_rp = plan_by_id[prod]
                if (
                    (not prod_rp.dispatchable_to_rag or prod_rp.coverage_status == PlanningCoverageStatus.BLOCKED)
                    and rp.dispatchable_to_rag
                    and rp.coverage_status != PlanningCoverageStatus.BLOCKED
                ):
                    dag_issues.append(
                        builder.make(
                            code=IssueCode.BLOCKED_DEPENDENCY_EXECUTABLE,
                            layer=LAYER,
                            requirement_ids=[rid, prod],
                            field_path=f"requirement_plans[{rid}]",
                            message=(
                                f"Executable requirement '{rid}' depends on blocked producer "
                                f"requirement '{prod}'."
                            ),
                        )
                    )

        if rp.deferred_plan is not None:
            dp = rp.deferred_plan
            if not dp.depends_on_requirement_ids:
                dag_issues.append(
                    builder.make(
                        code=IssueCode.INVALID_DEFERRED_BINDING,
                        layer=LAYER,
                        requirement_ids=[rid],
                        field_path=f"requirement_plans[{rid}].deferred_plan",
                        message=f"Deferred plan for '{rid}' has empty depends_on_requirement_ids.",
                    )
                )
            if val_input.understanding_result is not None and dp.expected_binding_fields:
                available_outputs: set[str] = set()
                for prod in dp.depends_on_requirement_ids:
                    available_outputs.update(producer_outputs.get(prod, set()))
                if available_outputs:
                    for fld in dp.expected_binding_fields:
                        if fld not in available_outputs:
                            dag_issues.append(
                                builder.make(
                                    code=IssueCode.INVALID_DEFERRED_BINDING,
                                    layer=LAYER,
                                    requirement_ids=[rid],
                                    field_path=f"requirement_plans[{rid}].deferred_plan.expected_binding_fields",
                                    message=(
                                        f"Deferred binding field '{fld}' on '{rid}' is not produced "
                                        f"by dependencies {dp.depends_on_requirement_ids}."
                                    ),
                                )
                            )

    has_cycle, max_depth, cycle_nodes = _compute_dag_metrics(known_ids, valid_edges)
    if has_cycle:
        dag_issues.append(
            builder.make(
                code=IssueCode.DEPENDENCY_CYCLE,
                layer=LAYER,
                requirement_ids=cycle_nodes,
                field_path="dependency_graph",
                message=f"Circular dependency detected among requirements: {', '.join(cycle_nodes)}.",
            )
        )

    issues.extend(dag_issues)
    checks.append(
        make_check(
            check_id="dependency.dag_and_bindings",
            layer=LAYER,
            status=CheckStatus.FAIL if dag_issues else CheckStatus.PASS,
            issues=dag_issues,
            detail=f"nodes={len(known_ids)}, max_depth={max_depth}, has_cycle={has_cycle}",
        )
    )

    cap_issues: list[ValidationIssue] = []
    dispatchable = [rp for rp in plan.requirement_plans if rp.dispatchable_to_rag]

    if len(dispatchable) > caps.max_subqueries:
        cap_issues.append(
            builder.make(
                code=IssueCode.CAPABILITY_BUDGET_EXCEEDED,
                layer=LAYER,
                requirement_ids=[rp.requirement_id for rp in dispatchable],
                field_path="folder_selection.requirement_plans",
                message=(
                    f"Plan dispatches {len(dispatchable)} subqueries, exceeding executor "
                    f"max_subqueries={caps.max_subqueries}."
                ),
            )
        )

    if not has_cycle and max_depth > caps.max_dependency_depth:
        cap_issues.append(
            builder.make(
                code=IssueCode.CAPABILITY_BUDGET_EXCEEDED,
                layer=LAYER,
                requirement_ids=list(known_ids),
                field_path="dependency_graph",
                message=(
                    f"Dependency depth {max_depth} exceeds executor "
                    f"max_dependency_depth={caps.max_dependency_depth}."
                ),
            )
        )

    total_ops = sum(
        1 + (rp.expansion_policy.max_rounds if rp.expansion_policy.enabled else 0)
        for rp in dispatchable
    )
    if total_ops > caps.max_total_operations:
        cap_issues.append(
            builder.make(
                code=IssueCode.CAPABILITY_BUDGET_EXCEEDED,
                layer=LAYER,
                requirement_ids=[rp.requirement_id for rp in dispatchable],
                field_path="folder_selection.requirement_plans",
                message=(
                    f"Estimated total retrieval operations ({total_ops}) exceeds executor "
                    f"max_total_operations={caps.max_total_operations}."
                ),
            )
        )

    for rp in dispatchable:
        rid = rp.requirement_id
        if rp.enumeration_policy.completeness_required:
            if not caps.supports_complete_enumeration:
                cap_issues.append(
                    builder.make(
                        code=IssueCode.UNSUPPORTED_ENUMERATION_CAPABILITY,
                        layer=LAYER,
                        requirement_ids=[rid],
                        field_path=f"requirement_plans[{rid}].enumeration_policy",
                        message="Executor does not support complete enumeration.",
                    )
                )
            elif (
                rp.enumeration_policy.target_entity_type
                and rp.enumeration_policy.target_entity_type.lower()
                not in {t.lower() for t in caps.supported_enumeration_types}
            ):
                cap_issues.append(
                    builder.make(
                        code=IssueCode.UNSUPPORTED_ENUMERATION_CAPABILITY,
                        layer=LAYER,
                        requirement_ids=[rid],
                        field_path=f"requirement_plans[{rid}].enumeration_policy.target_entity_type",
                        message=(
                            f"Executor does not support complete enumeration for target type "
                            f"'{rp.enumeration_policy.target_entity_type}'."
                        ),
                    )
                )

        if not caps.supports_hierarchical_folders and any("/" in f for f in rp.primary_folders):
            cap_issues.append(
                builder.make(
                    code=IssueCode.UNSUPPORTED_EXECUTOR_FEATURE,
                    layer=LAYER,
                    requirement_ids=[rid],
                    field_path=f"requirement_plans[{rid}].primary_folders",
                    message="Executor does not support hierarchical subfolder paths.",
                )
            )

        if rp.boost_config.hard_restrict_to_folders and not caps.supports_hard_restriction:
            cap_issues.append(
                builder.make(
                    code=IssueCode.UNSUPPORTED_EXECUTOR_FEATURE,
                    layer=LAYER,
                    requirement_ids=[rid],
                    field_path=f"requirement_plans[{rid}].boost_config.hard_restrict_to_folders",
                    message="Executor does not support hard folder restrictions.",
                )
            )

        if rp.deferred_plan is not None and not caps.supports_deferred_binding:
            cap_issues.append(
                builder.make(
                    code=IssueCode.UNSUPPORTED_EXECUTOR_FEATURE,
                    layer=LAYER,
                    requirement_ids=[rid],
                    field_path=f"requirement_plans[{rid}].deferred_plan",
                    message="Executor does not support deferred multi-hop bindings.",
                )
            )

    issues.extend(cap_issues)
    checks.append(
        make_check(
            check_id="capability.executor_limits",
            layer=LAYER,
            status=CheckStatus.FAIL if cap_issues else CheckStatus.PASS,
            issues=cap_issues,
            detail=f"dispatchable={len(dispatchable)}/{caps.max_subqueries}, total_ops={total_ops}/{caps.max_total_operations}",
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )
    )

    return issues, checks
