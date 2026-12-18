"""Stage 14.4: Lowest-Cost Repair Strategy Selection & Escalation Planner."""
from __future__ import annotations

from pipeline.folder_selection.schemas import FolderSelectionResult

from .root_cause_analyzer import build_repair_boundary
from .schemas import (
    CorrectionBudget,
    CorrectionConfig,
    Repairability,
    RepairPlan,
    RepairStrategy,
    RepairTask,
)


def _has_budget_for(strategy: RepairStrategy, budget: CorrectionBudget, config: CorrectionConfig) -> bool:
    if budget.used_total_attempts >= budget.max_total_attempts:
        return False
    if budget.elapsed_ms >= budget.max_latency_ms:
        return False
    if strategy == RepairStrategy.DETERMINISTIC_PATCH:
        return budget.used_deterministic_attempts < budget.max_deterministic_attempts
    if strategy == RepairStrategy.TARGETED_COMPONENT_REPAIR:
        return budget.used_component_attempts < budget.max_component_attempts
    if strategy == RepairStrategy.SEMANTIC_PATCH:
        return (
            config.allow_semantic_llm_repair
            and budget.used_semantic_llm_calls < budget.max_semantic_llm_calls
        )
    if strategy in (RepairStrategy.REQUIREMENT_REPLAN, RepairStrategy.FULL_REPLAN):
        if strategy == RepairStrategy.FULL_REPLAN and not config.allow_full_replan:
            return False
        return budget.used_replan_attempts < budget.max_replan_attempts
    return False


def select_repair_plan(
    *,
    tasks: tuple[RepairTask, ...],
    plan: FolderSelectionResult | None,
    budget: CorrectionBudget,
    config: CorrectionConfig,
    failed_strategies_by_fp_set: dict[frozenset[str], set[RepairStrategy]],
    has_folder_selection_input: bool,
    has_semantic_repair_fn: bool,
) -> RepairPlan | None:
    """Select the lowest-cost safe RepairStrategy for the current blocking RepairTasks.

    Escalation order:
    1. DETERMINISTIC_PATCH (0 LLM calls)
    2. TARGETED_COMPONENT_REPAIR (0 LLM calls, Node 12 component)
    3. SEMANTIC_PATCH (max 1 bounded structured LLM call)
    4. REQUIREMENT_REPLAN (replan affected requirements + dependents via Node 12)
    5. FULL_REPLAN (last resort, bounded, only when plan is missing or global replan needed)
    """
    blocking_tasks = tuple(t for t in tasks if t.blocking)
    if not blocking_tasks:
        return None

    active_fps = frozenset(t.semantic_fingerprint for t in blocking_tasks)
    already_failed = failed_strategies_by_fp_set.get(active_fps, set())

    # Special case: plan is None -> must FULL_REPLAN if possible
    if plan is None:
        if (
            has_folder_selection_input
            and RepairStrategy.FULL_REPLAN not in already_failed
            and _has_budget_for(RepairStrategy.FULL_REPLAN, budget, config)
        ):
            return RepairPlan(
                strategy=RepairStrategy.FULL_REPLAN,
                target_task_ids=tuple(t.task_id for t in blocking_tasks),
                boundary=build_repair_boundary(blocking_tasks, None, RepairStrategy.FULL_REPLAN),
                rationale="Retrieval plan is missing; invoking bounded full replan via Node 12.",
                estimated_llm_calls=0,
            )
        return None

    # Partition tasks by repairability
    det_tasks = tuple(t for t in blocking_tasks if t.repairability == Repairability.DETERMINISTIC)
    comp_tasks = tuple(t for t in blocking_tasks if t.repairability == Repairability.COMPONENT_REPAIR)
    sem_tasks = tuple(t for t in blocking_tasks if t.repairability == Repairability.SEMANTIC)
    replan_tasks = tuple(t for t in blocking_tasks if t.repairability == Repairability.REPLAN_REQUIRED)

    # 1. Deterministic patch first whenever any deterministic-repairable task exists
    if (
        det_tasks
        and RepairStrategy.DETERMINISTIC_PATCH not in already_failed
        and _has_budget_for(RepairStrategy.DETERMINISTIC_PATCH, budget, config)
    ):
        return RepairPlan(
            strategy=RepairStrategy.DETERMINISTIC_PATCH,
            target_task_ids=tuple(t.task_id for t in det_tasks),
            boundary=build_repair_boundary(det_tasks, plan, RepairStrategy.DETERMINISTIC_PATCH),
            rationale=f"Deterministic grounded patch targeting {len(det_tasks)} issue(s) with 0 LLM calls.",
            estimated_llm_calls=0,
        )

    # 2. Targeted component repair (Node 12 on affected requirements only)
    if (
        (comp_tasks or det_tasks)
        and has_folder_selection_input
        and RepairStrategy.TARGETED_COMPONENT_REPAIR not in already_failed
        and _has_budget_for(RepairStrategy.TARGETED_COMPONENT_REPAIR, budget, config)
    ):
        target = comp_tasks if comp_tasks else det_tasks
        return RepairPlan(
            strategy=RepairStrategy.TARGETED_COMPONENT_REPAIR,
            target_task_ids=tuple(t.task_id for t in target),
            boundary=build_repair_boundary(target, plan, RepairStrategy.TARGETED_COMPONENT_REPAIR),
            rationale=f"Targeted Node 12 component repair for {len(target)} scope/coverage issue(s).",
            estimated_llm_calls=0,
        )

    # 3. Bounded structured semantic patch (max 1 LLM call)
    if (
        (sem_tasks or det_tasks)
        and has_semantic_repair_fn
        and RepairStrategy.SEMANTIC_PATCH not in already_failed
        and _has_budget_for(RepairStrategy.SEMANTIC_PATCH, budget, config)
    ):
        target = sem_tasks if sem_tasks else det_tasks
        return RepairPlan(
            strategy=RepairStrategy.SEMANTIC_PATCH,
            target_task_ids=tuple(t.task_id for t in target),
            boundary=build_repair_boundary(target, plan, RepairStrategy.SEMANTIC_PATCH),
            rationale=f"Bounded structured semantic patch for {len(target)} semantic drift issue(s).",
            estimated_llm_calls=1,
        )

    # 4. Requirement-level replan (affected requirements + dependents)
    if (
        has_folder_selection_input
        and RepairStrategy.REQUIREMENT_REPLAN not in already_failed
        and _has_budget_for(RepairStrategy.REQUIREMENT_REPLAN, budget, config)
    ):
        target = replan_tasks or blocking_tasks
        return RepairPlan(
            strategy=RepairStrategy.REQUIREMENT_REPLAN,
            target_task_ids=tuple(t.task_id for t in target),
            boundary=build_repair_boundary(target, plan, RepairStrategy.REQUIREMENT_REPLAN),
            rationale=f"Requirement-level replan via Node 12 for {len(target)} unresolved issue(s).",
            estimated_llm_calls=0,
        )

    # 5. Last resort: Full replan
    if (
        has_folder_selection_input
        and RepairStrategy.FULL_REPLAN not in already_failed
        and _has_budget_for(RepairStrategy.FULL_REPLAN, budget, config)
    ):
        return RepairPlan(
            strategy=RepairStrategy.FULL_REPLAN,
            target_task_ids=tuple(t.task_id for t in blocking_tasks),
            boundary=build_repair_boundary(blocking_tasks, plan, RepairStrategy.FULL_REPLAN),
            rationale="Last-resort bounded full replan via Node 12.",
            estimated_llm_calls=0,
        )

    return None
