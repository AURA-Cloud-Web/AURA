"""Stage 14.5: Deterministic Grounded Plan Repair Engine (0 LLM calls).

Applies allowlisted, evidence-grounded structural, coverage, constraint, entity,
folder-scope, enumeration, and dependency-graph patches to a transactional copy
of `FolderSelectionResult`.
"""
from __future__ import annotations

import re
from typing import Any

from pipeline.folder_selection.coverage_optimizer import deduplicate_retrieval_groups
from pipeline.folder_selection.retrieval_adapter import (
    summarize_overall_strategy,
    top_level_categories_for_folders,
)
from pipeline.folder_selection.schemas import (
    CompletenessStatus,
    EnumerationPolicy,
    ExpansionPolicy,
    FolderScopeStrategy,
    FolderSelectionResult,
    NODE12_SCHEMA_VERSION,
    PlanningCoverageStatus,
    RequirementFolderPlan,
    RestrictionEnforceability,
    SoftBoostConfig,
)
from pipeline.plan_validation.issue_codes import IssueCode

from ..patch_safety import clone_plan_for_transaction
from ..schemas import (
    CorrectionInput,
    CorrectionPatch,
    PatchOperation,
    PatchOperationType,
    RepairPlan,
    RepairStrategy,
    RepairTask,
)


def _append_missing_token(query: str, token: str) -> str:
    """Append a missing constraint/attribute token cleanly if not already present."""
    tok = (token or "").strip()
    if not tok:
        return query
    if tok.lower() in (query or "").lower():
        return query
    base = (query or "").strip()
    return f"{base} {tok}".strip()


def _replace_or_append_pattern(query: str, pattern: re.Pattern[str], desired: str) -> str:
    """Replace a mismatched pattern (e.g., wrong academic year) or append desired token."""
    if desired.lower() in (query or "").lower():
        return query
    if pattern.search(query or ""):
        return pattern.sub(desired, query, count=1)
    return _append_missing_token(query, desired)


_YEAR_RE = re.compile(r"\b20\d{2}(?:[-–]\d{2,4})?\b")
_SEM_RE = re.compile(r"\b(?:autumn|winter|summer|monsoon|spring)\s*(?:20\d{2})?\b|\bsem(?:ester)?\s*[1-8]\b", re.IGNORECASE)


def _select_target_reqs(
    req_plans: list[RequirementFolderPlan],
    task: RepairTask,
    boundary_req_ids: set[str],
) -> list[int]:
    """Return indices of RequirementFolderPlans targeted by `task` within `boundary_req_ids`."""
    if task.affected_requirement_ids:
        target_ids = set(task.affected_requirement_ids)
        if boundary_req_ids:
            target_ids &= boundary_req_ids
        return [i for i, rp in enumerate(req_plans) if rp.requirement_id in target_ids]
    # Global task: apply to all dispatchable requirements within boundary
    return [
        i
        for i, rp in enumerate(req_plans)
        if rp.dispatchable_to_rag and (not boundary_req_ids or rp.requirement_id in boundary_req_ids)
    ]


def _build_grounded_requirement_plan(
    *,
    req_id: str,
    query_text: str,
    corr_input: CorrectionInput,
    template_rp: RequirementFolderPlan | None,
) -> RequirementFolderPlan:
    """Construct a grounded RequirementFolderPlan for a missing requirement or comparison side."""
    auth_view = corr_input.validation_input.authorized_folder_view
    auth_folders = tuple(sorted(auth_view.folders.keys())) if (auth_view and auth_view.folders) else ()
    if template_rp is not None and template_rp.primary_folders:
        primary = tuple(f for f in template_rp.primary_folders if not auth_folders or f in auth_folders)
    else:
        primary = auth_folders[:3]

    sig = corr_input.validation_result.intent_signature
    protected_texts = tuple(ps.text for ps in corr_input.validation_input.protected_spans)
    constraints: dict[str, Any] = {
        "academic_years": sig.academic_years,
        "admission_batches": sig.admission_batches,
        "semesters": sig.semesters,
        "programmes": sig.programmes,
        "course_codes": sig.course_codes,
        "exclusions": sig.exclusion_terms,
        "negated": bool(sig.negation_markers),
        "protected_spans": protected_texts,
    }
    return RequirementFolderPlan(
        requirement_id=req_id,
        parent_question_id=template_rp.parent_question_id if template_rp else "q1",
        original_query=corr_input.original_query,
        resolved_query=query_text.strip() or corr_input.original_query,
        dispatchable_to_rag=True,
        strategy=(
            FolderScopeStrategy.FOCUSED_SOFT_BOOST
            if primary
            else FolderScopeStrategy.BROAD_AUTHORIZED
        ),
        coverage_status=PlanningCoverageStatus.SUPPORTED,
        primary_folders=primary,
        secondary_folders=(),
        excluded_folders=(),
        top_level_folders=top_level_categories_for_folders(primary),
        boost_config=SoftBoostConfig(
            primary_boost=1.35,
            secondary_boost=1.15,
            global_retention_ratio=0.25,
            min_global_candidates=5,
            hard_restrict_to_folders=False,
        ),
        enumeration_policy=EnumerationPolicy(
            completeness_required=sig.completeness_required,
            authorized_folders_to_cover=auth_folders if sig.completeness_required else (),
            status=(
                CompletenessStatus.COMPLETE_ENUMERABLE
                if sig.completeness_required
                else CompletenessStatus.NOT_REQUIRED
            ),
        ),
        expansion_policy=ExpansionPolicy(enabled=True, max_rounds=2),
        preserved_constraints=constraints,
        reason_codes=("NODE14_RESTORED_REQUIREMENT",),
    )


def run_deterministic_repair(
    *,
    base_plan: FolderSelectionResult,
    corr_input: CorrectionInput,
    tasks: tuple[RepairTask, ...],
    repair_plan: RepairPlan,
    base_revision: int,
    target_revision: int,
) -> tuple[FolderSelectionResult, CorrectionPatch]:
    """Apply allowlisted deterministic grounded repairs (0 LLM calls) to a deep copy of `base_plan`."""
    working = clone_plan_for_transaction(base_plan)
    req_plans = list(working.requirement_plans)
    ops: list[PatchOperation] = []
    op_counter = 0

    def _add_op(
        op_type: PatchOperationType,
        field_path: str,
        before: Any,
        after: Any,
        req_id: str | None = None,
        evidence_ref: str = "",
        rationale: str = "",
    ) -> None:
        nonlocal op_counter
        op_counter += 1
        ops.append(
            PatchOperation(
                op_id=f"det_op_{op_counter:02d}",
                op_type=op_type,
                target_requirement_id=req_id,
                field_path=field_path,
                before_value=before,
                after_value=after,
                evidence_ref=evidence_ref,
                rationale=rationale,
            )
        )

    target_task_ids = set(repair_plan.target_task_ids)
    active_tasks = [t for t in tasks if t.task_id in target_task_ids]
    boundary_reqs = set(repair_plan.boundary.allowed_requirement_ids)

    sig = corr_input.validation_result.intent_signature
    auth_view = corr_input.validation_input.authorized_folder_view
    auth_folder_set = set(auth_view.folders.keys()) if (auth_view and auth_view.folders) else set()
    exec_cap = corr_input.executor_capabilities or corr_input.validation_input.executor_capabilities

    # Top-level mutable fields
    new_schema_version = working.schema_version
    new_registry_version = working.registry_version

    # Build lookup of upstream expected requirements from understanding / ambiguity
    upstream_reqs: dict[str, str] = {}
    amb = corr_input.validation_input.ambiguity_result
    und = corr_input.validation_input.understanding_result
    if amb is not None:
        for req in amb.requirement_resolutions:
            rid = getattr(req, "requirement_id", None) or getattr(req, "id", None)
            q = getattr(req, "resolved_query", None) or getattr(req, "query", None)
            if rid and q:
                upstream_reqs[str(rid)] = str(q)
    if und is not None:
        decomp = getattr(und, "decomposition", None)
        for req in getattr(decomp, "requirements", ()) or ():
            rid = getattr(req, "id", None) or getattr(req, "requirement_id", None)
            q = getattr(req, "query", None) or getattr(req, "text", None)
            if rid and q and str(rid) not in upstream_reqs:
                upstream_reqs[str(rid)] = str(q)

    for task in active_tasks:
        code = task.issue_code

        # ── 1. Schema fixes ──────────────────────────────────────────────
        if code == IssueCode.INVALID_SCHEMA_VERSION:
            if new_schema_version != NODE12_SCHEMA_VERSION:
                _add_op(
                    PatchOperationType.FIX_SCHEMA_FIELD,
                    "schema_version",
                    new_schema_version,
                    NODE12_SCHEMA_VERSION,
                    evidence_ref="NODE12_SCHEMA_VERSION",
                    rationale="Restore valid Node 12 schema version.",
                )
                new_schema_version = NODE12_SCHEMA_VERSION

        elif code == IssueCode.DUPLICATE_REQUIREMENT_ID:
            seen_ids: set[str] = set()
            for idx, rp in enumerate(req_plans):
                if rp.requirement_id in seen_ids:
                    suffix = 2
                    new_id = f"{rp.requirement_id}__dup{suffix}"
                    while new_id in seen_ids:
                        suffix += 1
                        new_id = f"{rp.requirement_id}__dup{suffix}"
                    _add_op(
                        PatchOperationType.FIX_SCHEMA_FIELD,
                        "requirement_id",
                        rp.requirement_id,
                        new_id,
                        req_id=rp.requirement_id,
                        rationale="Deduplicate duplicate requirement_id.",
                    )
                    req_plans[idx] = rp.model_copy(update={"requirement_id": new_id})
                    seen_ids.add(new_id)
                else:
                    seen_ids.add(rp.requirement_id)

        elif code in (IssueCode.INVALID_NUMERIC_RANGE, IssueCode.UNBOUNDED_EXPANSION_BUDGET, IssueCode.CAPABILITY_BUDGET_EXCEEDED):
            max_allowed_rounds = min(2, exec_cap.max_expansion_rounds) if exec_cap else 2
            for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                rp = req_plans[idx]
                bc = rp.boost_config
                ep = rp.expansion_policy
                new_bc = bc.model_copy(
                    update={
                        "primary_boost": min(3.0, max(1.0, bc.primary_boost)),
                        "secondary_boost": min(2.5, max(1.0, bc.secondary_boost)),
                        "global_retention_ratio": min(1.0, max(0.0, bc.global_retention_ratio)),
                        "min_global_candidates": min(50, max(0, bc.min_global_candidates)),
                    }
                )
                new_ep = ep.model_copy(
                    update={"max_rounds": min(max_allowed_rounds, max(0, ep.max_rounds))}
                )
                if new_bc != bc or new_ep != ep:
                    _add_op(
                        PatchOperationType.FIX_SCHEMA_FIELD,
                        "expansion_policy",
                        {"max_rounds": ep.max_rounds, "primary_boost": bc.primary_boost},
                        {"max_rounds": new_ep.max_rounds, "primary_boost": new_bc.primary_boost},
                        req_id=rp.requirement_id,
                        rationale="Clamp numeric boost and expansion budgets to safe bounds.",
                    )
                    req_plans[idx] = rp.model_copy(
                        update={"boost_config": new_bc, "expansion_policy": new_ep}
                    )

        elif code == IssueCode.EMPTY_REQUIREMENT_QUERY:
            for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                rp = req_plans[idx]
                if not (rp.resolved_query or "").strip():
                    restored_q = (
                        upstream_reqs.get(rp.requirement_id)
                        or (rp.original_query or "").strip()
                        or corr_input.original_query.strip()
                    )
                    if restored_q:
                        _add_op(
                            PatchOperationType.REWRITE_REQUIREMENT_QUERY,
                            "resolved_query",
                            rp.resolved_query,
                            restored_q,
                            req_id=rp.requirement_id,
                            evidence_ref="original_query",
                            rationale="Restore empty resolved_query from grounded upstream query.",
                        )
                        req_plans[idx] = rp.model_copy(update={"resolved_query": restored_q})

        elif code == IssueCode.INVALID_STATUS_COMBINATION:
            for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                rp = req_plans[idx]
                if rp.dispatchable_to_rag and rp.coverage_status == PlanningCoverageStatus.BLOCKED:
                    new_cov = (
                        PlanningCoverageStatus.DEFERRED
                        if (rp.deferred_plan and not rp.deferred_plan.binding_resolved)
                        else PlanningCoverageStatus.SUPPORTED
                    )
                    _add_op(
                        PatchOperationType.FIX_SCHEMA_FIELD,
                        "coverage_status",
                        rp.coverage_status.value,
                        new_cov.value,
                        req_id=rp.requirement_id,
                        rationale="Align coverage_status with dispatchable_to_rag.",
                    )
                    req_plans[idx] = rp.model_copy(update={"coverage_status": new_cov})

        # ── 2. Requirement coverage & comparison restoration ─────────────
        elif code in (
            IssueCode.MISSING_REQUIRED_REQUIREMENT,
            IssueCode.COMPOUND_QUESTION_DROPPED,
            IssueCode.COMPARISON_SIDE_MISSING,
            IssueCode.PARTIAL_REQUIREMENT_COVERAGE,
        ):
            existing_ids = {rp.requirement_id for rp in req_plans}
            existing_queries_lower = " ".join(rp.resolved_query.lower() for rp in req_plans)
            template = next((rp for rp in req_plans if rp.dispatchable_to_rag), None)

            added_any = False
            # 2a. Restore missing upstream requirements by ID
            for up_id, up_q in upstream_reqs.items():
                if up_id not in existing_ids:
                    new_rp = _build_grounded_requirement_plan(
                        req_id=up_id,
                        query_text=up_q,
                        corr_input=corr_input,
                        template_rp=template,
                    )
                    req_plans.append(new_rp)
                    existing_ids.add(up_id)
                    added_any = True
                    _add_op(
                        PatchOperationType.RESTORE_REQUIREMENT,
                        "requirement_plans",
                        None,
                        up_id,
                        req_id=up_id,
                        evidence_ref="upstream_requirements",
                        rationale=f"Restore dropped upstream requirement {up_id}.",
                    )

            # 2b. Restore missing comparison targets
            for target in sig.comparison_targets:
                if target.lower() not in existing_queries_lower:
                    new_id = f"req_cmp_{len(req_plans) + 1}"
                    while new_id in existing_ids:
                        new_id = f"{new_id}_x"
                    attrs = " ".join(sig.requested_attributes)
                    q_text = f"{target} {attrs}".strip() if attrs else f"{target} ({corr_input.original_query})"
                    new_rp = _build_grounded_requirement_plan(
                        req_id=new_id,
                        query_text=q_text,
                        corr_input=corr_input,
                        template_rp=template,
                    )
                    req_plans.append(new_rp)
                    existing_ids.add(new_id)
                    existing_queries_lower += " " + q_text.lower()
                    added_any = True
                    _add_op(
                        PatchOperationType.RESTORE_COMPARISON_TARGET,
                        "requirement_plans",
                        None,
                        new_id,
                        req_id=new_id,
                        evidence_ref=f"comparison_target:{target}",
                        rationale=f"Restore dropped comparison target '{target}'.",
                    )

            # 2c. Fallback: if compound question dropped and no upstream_reqs matched, restore from original_query
            if not added_any and req_plans:
                idx = 0
                rp = req_plans[idx]
                if corr_input.original_query.lower() not in rp.resolved_query.lower():
                    merged_q = corr_input.original_query.strip()
                    _add_op(
                        PatchOperationType.RESTORE_REQUIREMENT,
                        "resolved_query",
                        rp.resolved_query,
                        merged_q,
                        req_id=rp.requirement_id,
                        evidence_ref="original_query",
                        rationale="Restore full compound query coverage from original_query.",
                    )
                    req_plans[idx] = rp.model_copy(update={"resolved_query": merged_q})

        elif code == IssueCode.UNSUPPORTED_ADDITIONAL_REQUIREMENT:
            if repair_plan.boundary.allow_remove_requirement:
                to_remove = set(task.affected_requirement_ids) - set(upstream_reqs.keys())
                if to_remove and len(req_plans) > len(to_remove):
                    kept: list[RequirementFolderPlan] = []
                    for rp in req_plans:
                        if rp.requirement_id in to_remove:
                            _add_op(
                                PatchOperationType.REMOVE_UNSUPPORTED_REQUIREMENT,
                                "requirement_plans",
                                rp.requirement_id,
                                None,
                                req_id=rp.requirement_id,
                                evidence_ref="intent_signature",
                                rationale=f"Remove unsupported hallucinated requirement {rp.requirement_id}.",
                            )
                        else:
                            kept.append(rp)
                    req_plans = kept

        elif code in (IssueCode.MISSING_REQUESTED_ATTRIBUTE, IssueCode.COMPARISON_ATTRIBUTE_ASYMMETRY):
            indices = _select_target_reqs(req_plans, task, boundary_reqs)
            if not indices and req_plans:
                indices = [i for i, rp in enumerate(req_plans) if rp.dispatchable_to_rag]
            for idx in indices:
                rp = req_plans[idx]
                updated_q = rp.resolved_query
                for attr in sig.requested_attributes:
                    updated_q = _append_missing_token(updated_q, attr)
                if updated_q != rp.resolved_query:
                    _add_op(
                        PatchOperationType.RESTORE_ATTRIBUTE,
                        "resolved_query",
                        rp.resolved_query,
                        updated_q,
                        req_id=rp.requirement_id,
                        evidence_ref="intent_signature.requested_attributes",
                        rationale="Restore missing requested attributes to requirement query.",
                    )
                    req_plans[idx] = rp.model_copy(update={"resolved_query": updated_q})

        # ── 3. Constraints, temporal, academic distinctions, protected spans ──
        elif code in (
            IssueCode.CONSTRAINT_LOST,
            IssueCode.CONSTRAINT_CONTRADICTED,
            IssueCode.TEMPORAL_CONSTRAINT_DRIFT,
            IssueCode.ACADEMIC_DISTINCTION_COLLAPSED,
            IssueCode.CURRENT_TURN_OVERRIDE_LOST,
            IssueCode.PROTECTED_SPAN_CORRUPTED,
            IssueCode.UNGROUNDED_ENTITY_SUBSTITUTION,
            IssueCode.COURSE_OFFERING_CONFLATED,
            IssueCode.INTENT_DRIFT_DETECTED,
            IssueCode.UPSTREAM_REWRITE_ERROR_PROPAGATED,
        ):
            protected_texts = tuple(ps.text for ps in corr_input.validation_input.protected_spans)
            for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                rp = req_plans[idx]
                updated_q = rp.resolved_query
                constraints = dict(rp.preserved_constraints or {})
                changed = False

                if sig.academic_years:
                    constraints["academic_years"] = sig.academic_years
                    for yr in sig.academic_years:
                        updated_q = _replace_or_append_pattern(updated_q, _YEAR_RE, yr)
                    changed = True

                if sig.admission_batches:
                    constraints["admission_batches"] = sig.admission_batches
                    for b in sig.admission_batches:
                        updated_q = _append_missing_token(updated_q, f"batch {b}")
                    changed = True

                if sig.semesters:
                    constraints["semesters"] = sig.semesters
                    for sem in sig.semesters:
                        updated_q = _replace_or_append_pattern(updated_q, _SEM_RE, sem)
                    changed = True

                if sig.programmes:
                    constraints["programmes"] = sig.programmes
                    for prog in sig.programmes:
                        updated_q = _append_missing_token(updated_q, prog)
                    changed = True

                if sig.course_codes:
                    constraints["course_codes"] = sig.course_codes
                    for cc in sig.course_codes:
                        updated_q = _append_missing_token(updated_q, cc)
                    changed = True

                if protected_texts:
                    constraints["protected_spans"] = protected_texts
                    for sp in protected_texts:
                        updated_q = _append_missing_token(updated_q, sp)
                    changed = True

                if code in (IssueCode.UNGROUNDED_ENTITY_SUBSTITUTION, IssueCode.INTENT_DRIFT_DETECTED):
                    # Re-anchor to original_query if drift/hallucinated entity occurred
                    if corr_input.original_query.strip():
                        updated_q = corr_input.original_query.strip()
                        changed = True

                if changed and (updated_q != rp.resolved_query or constraints != rp.preserved_constraints):
                    op_type = (
                        PatchOperationType.FIX_ENTITY_GROUNDING
                        if code in (IssueCode.UNGROUNDED_ENTITY_SUBSTITUTION, IssueCode.COURSE_OFFERING_CONFLATED)
                        else PatchOperationType.RESTORE_CONSTRAINT
                    )
                    _add_op(
                        op_type,
                        "preserved_constraints",
                        rp.preserved_constraints,
                        constraints,
                        req_id=rp.requirement_id,
                        evidence_ref="intent_signature",
                        rationale=f"Restore grounded constraints/entities for {code.value}.",
                    )
                    req_plans[idx] = rp.model_copy(
                        update={"resolved_query": updated_q, "preserved_constraints": constraints}
                    )

        elif code == IssueCode.UNSUPPORTED_CONSTRAINT_ADDED:
            for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                rp = req_plans[idx]
                constraints = dict(rp.preserved_constraints or {})
                orig_lower = corr_input.original_query.lower()
                new_constraints = dict(constraints)
                new_q = rp.resolved_query
                for key, sig_vals in (
                    ("academic_years", sig.academic_years),
                    ("admission_batches", sig.admission_batches),
                    ("semesters", sig.semesters),
                    ("programmes", sig.programmes),
                    ("course_codes", sig.course_codes),
                ):
                    cur_vals = tuple(constraints.get(key) or ())
                    sig_set = {v.lower() for v in sig_vals}
                    filtered = tuple(
                        v for v in cur_vals if v.lower() in sig_set or v.lower() in orig_lower
                    )
                    if filtered != cur_vals:
                        removed = [v for v in cur_vals if v not in filtered]
                        new_constraints[key] = filtered
                        for rem in removed:
                            new_q = re.sub(re.escape(rem), "", new_q, flags=re.IGNORECASE).strip()
                            new_q = re.sub(r"\s{2,}", " ", new_q)
                if new_constraints != constraints or new_q != rp.resolved_query:
                    _add_op(
                        PatchOperationType.REMOVE_UNSUPPORTED_CONSTRAINT,
                        "preserved_constraints",
                        constraints,
                        new_constraints,
                        req_id=rp.requirement_id,
                        evidence_ref="original_query",
                        rationale="Remove unsupported constraints not grounded in user query.",
                    )
                    req_plans[idx] = rp.model_copy(
                        update={"resolved_query": new_q or corr_input.original_query, "preserved_constraints": new_constraints}
                    )

        elif code in (IssueCode.NEGATION_DROPPED, IssueCode.BOOLEAN_LOGIC_CORRUPTED):
            for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                rp = req_plans[idx]
                constraints = dict(rp.preserved_constraints or {})
                constraints["negated"] = True
                updated_q = rp.resolved_query
                for neg in sig.negation_markers:
                    updated_q = _append_missing_token(updated_q, neg)
                if not sig.negation_markers and "not " not in updated_q.lower():
                    updated_q = corr_input.original_query.strip()
                _add_op(
                    PatchOperationType.RESTORE_NEGATION,
                    "preserved_constraints",
                    rp.preserved_constraints,
                    constraints,
                    req_id=rp.requirement_id,
                    evidence_ref="intent_signature.negation_markers",
                    rationale="Restore dropped negation/boolean scope.",
                )
                req_plans[idx] = rp.model_copy(
                    update={"resolved_query": updated_q, "preserved_constraints": constraints}
                )

        elif code == IssueCode.EXCLUSION_DROPPED:
            for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                rp = req_plans[idx]
                constraints = dict(rp.preserved_constraints or {})
                constraints["exclusions"] = sig.exclusion_terms
                updated_q = rp.resolved_query
                for excl in sig.exclusion_terms:
                    updated_q = _append_missing_token(updated_q, f"excluding {excl}")
                _add_op(
                    PatchOperationType.RESTORE_EXCLUSION,
                    "preserved_constraints",
                    rp.preserved_constraints,
                    constraints,
                    req_id=rp.requirement_id,
                    evidence_ref="intent_signature.exclusions",
                    rationale="Restore dropped exclusion constraint.",
                )
                req_plans[idx] = rp.model_copy(
                    update={"resolved_query": updated_q, "preserved_constraints": constraints}
                )

        elif code == IssueCode.AMBIGUOUS_CANDIDATES_DROPPED:
            if amb is not None:
                for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                    rp = req_plans[idx]
                    cands = tuple(
                        cid for req in amb.requirement_resolutions if req.requirement_id == rp.requirement_id
                        for cid in req.preserved_candidate_ids
                    )
                    constraints = dict(rp.preserved_constraints or {})
                    if cands:
                        constraints["preserved_candidate_ids"] = cands
                        _add_op(
                            PatchOperationType.FIX_ENTITY_GROUNDING,
                            "preserved_constraints",
                            rp.preserved_constraints,
                            constraints,
                            req_id=rp.requirement_id,
                            evidence_ref="ambiguity_result.preserved_candidates",
                            rationale="Restore preserved ambiguous candidate IDs.",
                        )
                        req_plans[idx] = rp.model_copy(update={"preserved_constraints": constraints})

        elif code == IssueCode.ASSUMPTION_DISCLOSURE_DROPPED:
            if amb is not None:
                assumptions = tuple(getattr(amb, "assumptions", ()) or ())
                if assumptions:
                    for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                        rp = req_plans[idx]
                        _add_op(
                            PatchOperationType.FIX_ENTITY_GROUNDING,
                            "assumptions",
                            len(rp.assumptions),
                            len(assumptions),
                            req_id=rp.requirement_id,
                            evidence_ref="ambiguity_result.assumptions",
                            rationale="Restore Node 11 assumption disclosures.",
                        )
                        req_plans[idx] = rp.model_copy(update={"assumptions": assumptions})

        # ── 4. Folder scope, registry & enumeration fixes ────────────────
        elif code == IssueCode.STALE_REGISTRY_VERSION:
            fresh_ver = corr_input.current_registry_version or (
                auth_view.registry_version if auth_view else None
            )
            if fresh_ver and fresh_ver != "unavailable" and new_registry_version != fresh_ver:
                _add_op(
                    PatchOperationType.REFRESH_REGISTRY_VERSION,
                    "registry_version",
                    new_registry_version,
                    fresh_ver,
                    evidence_ref="current_registry_version",
                    rationale="Refresh stale registry_version to current authorized snapshot.",
                )
                new_registry_version = fresh_ver

        elif code in (IssueCode.UNKNOWN_FOLDER, IssueCode.INVALID_FOLDER_PATH):
            if auth_folder_set:
                for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                    rp = req_plans[idx]
                    new_prim = tuple(f for f in rp.primary_folders if f in auth_folder_set)
                    new_sec = tuple(f for f in rp.secondary_folders if f in auth_folder_set)
                    new_excl = tuple(f for f in rp.excluded_folders if f in auth_folder_set)
                    new_fb = tuple(f for f in rp.expansion_policy.fallback_order if f in auth_folder_set)
                    new_enum_cov = tuple(
                        f for f in rp.enumeration_policy.authorized_folders_to_cover if f in auth_folder_set
                    )
                    new_strat = rp.strategy
                    if not new_prim and new_strat != FolderScopeStrategy.BROAD_AUTHORIZED:
                        new_strat = FolderScopeStrategy.BROAD_AUTHORIZED
                    updates: dict[str, Any] = {
                        "primary_folders": new_prim,
                        "secondary_folders": new_sec,
                        "excluded_folders": new_excl,
                        "top_level_folders": top_level_categories_for_folders(new_prim),
                        "strategy": new_strat,
                        "expansion_policy": rp.expansion_policy.model_copy(
                            update={"fallback_order": new_fb}
                        ),
                        "enumeration_policy": rp.enumeration_policy.model_copy(
                            update={"authorized_folders_to_cover": new_enum_cov}
                        ),
                    }
                    if rp.deferred_plan is not None:
                        updates["deferred_plan"] = rp.deferred_plan.model_copy(
                            update={
                                "provisional_folders": tuple(
                                    f for f in rp.deferred_plan.provisional_folders if f in auth_folder_set
                                ),
                                "fallback_folders": tuple(
                                    f for f in rp.deferred_plan.fallback_folders if f in auth_folder_set
                                ),
                                "resolved_folders": tuple(
                                    f for f in rp.deferred_plan.resolved_folders if f in auth_folder_set
                                ),
                            }
                        )
                    _add_op(
                        PatchOperationType.FIX_FOLDER_SCOPE,
                        "primary_folders",
                        rp.primary_folders,
                        new_prim,
                        req_id=rp.requirement_id,
                        evidence_ref="authorized_view",
                        rationale="Remove unknown/invalid folder references using authorized registry view.",
                    )
                    req_plans[idx] = rp.model_copy(update=updates)

        elif code == IssueCode.UNJUSTIFIED_HARD_FOLDER_RESTRICTION:
            for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                rp = req_plans[idx]
                if rp.boost_config.hard_restrict_to_folders:
                    new_bc = rp.boost_config.model_copy(
                        update={
                            "hard_restrict_to_folders": False,
                            "global_retention_ratio": max(0.25, rp.boost_config.global_retention_ratio),
                            "min_global_candidates": max(5, rp.boost_config.min_global_candidates),
                        }
                    )
                    _add_op(
                        PatchOperationType.RELAX_HARD_RESTRICTION,
                        "boost_config",
                        {"hard_restrict_to_folders": True},
                        {"hard_restrict_to_folders": False},
                        req_id=rp.requirement_id,
                        evidence_ref="no_enforceable_include_only_restriction",
                        rationale="Relax unjustified hard folder restriction to soft-boost.",
                    )
                    req_plans[idx] = rp.model_copy(update={"boost_config": new_bc})

        elif code in (
            IssueCode.EXPLICIT_RESTRICTION_VIOLATED,
            IssueCode.FOLDER_EXCLUSION_CONFLICT,
            IssueCode.BROAD_FALLBACK_DISALLOWED_BY_RESTRICTION,
        ):
            for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                rp = req_plans[idx]
                include_only: set[str] = set()
                exclude_set: set[str] = set(rp.excluded_folders)
                for sr in rp.source_restrictions:
                    if sr.enforceability == RestrictionEnforceability.ENFORCEABLE:
                        if sr.mode == "include_only":
                            include_only.update(sr.resolved_folder_ids)
                        elif sr.mode == "exclude":
                            exclude_set.update(sr.resolved_folder_ids)

                new_prim = tuple(
                    f
                    for f in rp.primary_folders
                    if f not in exclude_set and (not include_only or f in include_only)
                )
                if include_only and not new_prim:
                    new_prim = tuple(sorted(f for f in include_only if f not in exclude_set))
                new_sec = tuple(
                    f
                    for f in rp.secondary_folders
                    if f not in exclude_set and (not include_only or f in include_only)
                )
                new_fb = tuple(
                    f
                    for f in rp.expansion_policy.fallback_order
                    if f not in exclude_set and (not include_only or f in include_only)
                )
                new_bc = rp.boost_config.model_copy(
                    update={"hard_restrict_to_folders": bool(include_only)}
                )
                new_ep = rp.expansion_policy.model_copy(
                    update={
                        "fallback_order": new_fb,
                        "allow_broad_authorized_final_round": False
                        if include_only
                        else rp.expansion_policy.allow_broad_authorized_final_round,
                    }
                )
                _add_op(
                    PatchOperationType.FIX_FOLDER_SCOPE,
                    "primary_folders",
                    rp.primary_folders,
                    new_prim,
                    req_id=rp.requirement_id,
                    evidence_ref="source_restrictions",
                    rationale=f"Enforce explicit user source restrictions ({code.value}).",
                )
                req_plans[idx] = rp.model_copy(
                    update={
                        "primary_folders": new_prim,
                        "secondary_folders": new_sec,
                        "excluded_folders": tuple(sorted(exclude_set)),
                        "top_level_folders": top_level_categories_for_folders(new_prim),
                        "boost_config": new_bc,
                        "expansion_policy": new_ep,
                    }
                )

        elif code in (IssueCode.COMPLETE_LIST_SCOPE_INCOMPLETE, IssueCode.MISSING_ENUMERATION_POLICY):
            all_auth_folders = tuple(sorted(auth_folder_set)) if auth_folder_set else ()
            for idx in _select_target_reqs(req_plans, task, boundary_reqs):
                rp = req_plans[idx]
                cov_folders = all_auth_folders or rp.primary_folders
                new_enum = rp.enumeration_policy.model_copy(
                    update={
                        "completeness_required": True,
                        "authorized_folders_to_cover": cov_folders,
                        "min_per_folder_recall_budget": max(10, rp.enumeration_policy.min_per_folder_recall_budget),
                        "status": CompletenessStatus.COMPLETE_ENUMERABLE,
                    }
                )
                _add_op(
                    PatchOperationType.RESTORE_ENUMERATION_POLICY,
                    "enumeration_policy",
                    rp.enumeration_policy.completeness_required,
                    True,
                    req_id=rp.requirement_id,
                    evidence_ref="intent_signature.completeness_required",
                    rationale="Restore exhaustive enumeration policy for complete-list query.",
                )
                req_plans[idx] = rp.model_copy(
                    update={
                        "strategy": FolderScopeStrategy.EXHAUSTIVE_RELEVANT,
                        "enumeration_policy": new_enum,
                    }
                )

        # ── 5. Dependency graph fixes ────────────────────────────────────
        elif code in (
            IssueCode.SELF_DEPENDENCY,
            IssueCode.UNKNOWN_DEPENDENCY_REF,
            IssueCode.DEPENDENCY_CYCLE,
            IssueCode.INVALID_DEFERRED_BINDING,
            IssueCode.BLOCKED_DEPENDENCY_EXECUTABLE,
        ):
            valid_ids = {rp.requirement_id for rp in req_plans}
            blocked_ids = {rp.requirement_id for rp in req_plans if not rp.dispatchable_to_rag}
            seen_order: set[str] = set()

            for idx, rp in enumerate(req_plans):
                dp = rp.deferred_plan
                if dp is None:
                    seen_order.add(rp.requirement_id)
                    continue
                if boundary_reqs and rp.requirement_id not in boundary_reqs:
                    seen_order.add(rp.requirement_id)
                    continue

                orig_deps = tuple(dp.depends_on_requirement_ids)
                cleaned_deps = [
                    d for d in orig_deps if d != rp.requirement_id and d in valid_ids
                ]

                # Break cycles deterministically: only allow depending on earlier requirements
                if code == IssueCode.DEPENDENCY_CYCLE:
                    cleaned_deps = [d for d in cleaned_deps if d in seen_order]

                if code == IssueCode.BLOCKED_DEPENDENCY_EXECUTABLE and any(
                    d in blocked_ids for d in cleaned_deps
                ):
                    _add_op(
                        PatchOperationType.FIX_DEPENDENCY_GRAPH,
                        "dispatchable_to_rag",
                        rp.dispatchable_to_rag,
                        False,
                        req_id=rp.requirement_id,
                        rationale="Block downstream requirement whose upstream dependency is blocked.",
                    )
                    req_plans[idx] = rp.model_copy(
                        update={
                            "dispatchable_to_rag": False,
                            "coverage_status": PlanningCoverageStatus.BLOCKED,
                            "non_dispatch_reason": "blocked_upstream_dependency",
                        }
                    )
                    blocked_ids.add(rp.requirement_id)
                    seen_order.add(rp.requirement_id)
                    continue

                if not cleaned_deps:
                    _add_op(
                        PatchOperationType.FIX_DEPENDENCY_GRAPH,
                        "deferred_plan",
                        orig_deps,
                        None,
                        req_id=rp.requirement_id,
                        rationale=f"Clear invalid/cyclic deferred dependency ({code.value}).",
                    )
                    req_plans[idx] = rp.model_copy(
                        update={
                            "deferred_plan": None,
                            "coverage_status": PlanningCoverageStatus.SUPPORTED,
                        }
                    )
                else:
                    new_fields = dp.expected_binding_fields or ("entity_id",)
                    new_dp = dp.model_copy(
                        update={
                            "depends_on_requirement_ids": tuple(cleaned_deps),
                            "expected_binding_fields": new_fields,
                        }
                    )
                    if new_dp != dp:
                        _add_op(
                            PatchOperationType.FIX_DEPENDENCY_GRAPH,
                            "deferred_plan",
                            orig_deps,
                            tuple(cleaned_deps),
                            req_id=rp.requirement_id,
                            rationale=f"Repair dependency graph ({code.value}).",
                        )
                        req_plans[idx] = rp.model_copy(update={"deferred_plan": new_dp})
                seen_order.add(rp.requirement_id)

    plans_tuple = tuple(req_plans)
    top_updates: dict[str, Any] = {
        "schema_version": new_schema_version,
        "registry_version": new_registry_version,
        "requirement_plans": plans_tuple,
    }
    if working.deduplicated_groups or "deduplicated_groups" in repair_plan.boundary.allowed_fields:
        top_updates["deduplicated_groups"] = deduplicate_retrieval_groups(plans_tuple)
    if "overall_strategy" in repair_plan.boundary.allowed_fields or len(plans_tuple) != len(working.requirement_plans):
        top_updates["overall_strategy"] = summarize_overall_strategy(plans_tuple)
    candidate_plan = working.model_copy(update=top_updates)

    patch = CorrectionPatch(
        patch_id=f"det_patch_r{base_revision}_to_r{target_revision}",
        strategy=RepairStrategy.DETERMINISTIC_PATCH,
        base_revision=base_revision,
        target_revision=target_revision,
        operations=tuple(ops),
        rationale=f"Applied {len(ops)} deterministic grounded repair operation(s).",
        llm_generated=False,
    )
    return candidate_plan, patch
