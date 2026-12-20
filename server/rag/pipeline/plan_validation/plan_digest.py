"""Canonical SHA-256 plan digest and authorization fingerprint utilities for Node 13."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from pipeline.folder_selection.schemas import FolderSelectionResult
from pipeline.understanding.semantic_schemas import AcademicScopeSnapshot, AuthorizationScope

from .schemas import PlanIntegrityBinding


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def compute_plan_digest(plan: FolderSelectionResult | dict[str, Any] | None) -> str:
    """Compute a deterministic SHA-256 digest over all security- and execution-relevant plan fields.

    Excludes non-semantic timing/latency fields so identical semantic plans always produce identical digests.
    """
    if plan is None:
        return hashlib.sha256(b"__NONE_PLAN__").hexdigest()

    if isinstance(plan, FolderSelectionResult):
        req_payload = []
        for rp in plan.requirement_plans:
            deferred = None
            if rp.deferred_plan is not None:
                deferred = {
                    "depends_on": list(rp.deferred_plan.depends_on_requirement_ids),
                    "expected_binding_fields": list(rp.deferred_plan.expected_binding_fields),
                    "provisional_folders": list(rp.deferred_plan.provisional_folders),
                    "fallback_folders": list(rp.deferred_plan.fallback_folders),
                    "binding_resolved": rp.deferred_plan.binding_resolved,
                    "resolved_folders": list(rp.deferred_plan.resolved_folders),
                }
            req_payload.append(
                {
                    "requirement_id": rp.requirement_id,
                    "parent_question_id": rp.parent_question_id,
                    "resolved_query": rp.resolved_query,
                    "dispatchable_to_rag": rp.dispatchable_to_rag,
                    "non_dispatch_reason": rp.non_dispatch_reason,
                    "delegated_domain": rp.delegated_domain,
                    "strategy": rp.strategy.value if hasattr(rp.strategy, "value") else str(rp.strategy),
                    "coverage_status": (
                        rp.coverage_status.value
                        if hasattr(rp.coverage_status, "value")
                        else str(rp.coverage_status)
                    ),
                    "primary_folders": list(rp.primary_folders),
                    "secondary_folders": list(rp.secondary_folders),
                    "excluded_folders": list(rp.excluded_folders),
                    "boost_config": {
                        "primary_boost": rp.boost_config.primary_boost,
                        "secondary_boost": rp.boost_config.secondary_boost,
                        "global_retention_ratio": rp.boost_config.global_retention_ratio,
                        "min_global_candidates": rp.boost_config.min_global_candidates,
                        "hard_restrict_to_folders": rp.boost_config.hard_restrict_to_folders,
                    },
                    "enumeration_policy": {
                        "completeness_required": rp.enumeration_policy.completeness_required,
                        "target_entity_type": rp.enumeration_policy.target_entity_type,
                        "authorized_folders_to_cover": list(rp.enumeration_policy.authorized_folders_to_cover),
                        "min_per_folder_recall_budget": rp.enumeration_policy.min_per_folder_recall_budget,
                    },
                    "expansion_policy": {
                        "enabled": rp.expansion_policy.enabled,
                        "max_rounds": rp.expansion_policy.max_rounds,
                        "fallback_order": list(rp.expansion_policy.fallback_order),
                        "allow_broad_authorized_final_round": rp.expansion_policy.allow_broad_authorized_final_round,
                        "preserve_authorization_invariant": rp.expansion_policy.preserve_authorization_invariant,
                        "preserve_explicit_restrictions_invariant": rp.expansion_policy.preserve_explicit_restrictions_invariant,
                    },
                    "deferred_plan": deferred,
                    "preserved_constraints": rp.preserved_constraints,
                }
            )
        canonical = {
            "schema_version": plan.schema_version,
            "request_id": plan.request_id,
            "effective_role": plan.effective_role,
            "allowed_roles": sorted(plan.allowed_roles),
            "registry_version": plan.registry_version,
            "overall_strategy": (
                plan.overall_strategy.value
                if hasattr(plan.overall_strategy, "value")
                else str(plan.overall_strategy)
            ),
            "requirement_plans": req_payload,
        }
    else:
        canonical = plan

    return hashlib.sha256(_canonical_json(canonical).encode("utf-8")).hexdigest()


def compute_authorization_fingerprint(
    auth_scope: AuthorizationScope | None,
    academic_scope: AcademicScopeSnapshot | None = None,
) -> str:
    """Compute a deterministic SHA-256 fingerprint of trusted authorization & academic scope."""
    if auth_scope is None:
        return hashlib.sha256(b"__MISSING_AUTH__").hexdigest()

    payload = {
        "effective_role": (auth_scope.effective_role or "").strip().lower(),
        "allowed_roles": sorted(
            ("public" if str(r).strip().lower() == "guest" else str(r).strip().lower())
            for r in (auth_scope.allowed_roles or ())
            if str(r).strip()
        ),
        "user_id": auth_scope.user_id or "",
        "thread_id": auth_scope.thread_id or "",
        "authenticated": bool(auth_scope.authenticated),
        "privacy_status": (auth_scope.privacy_status or "clear").strip().lower(),
        "target_scope": (auth_scope.target_scope or "unknown").strip().lower(),
        "allow_personal_data": bool(auth_scope.allow_personal_data),
        "prohibited_actions": sorted(str(a).strip().lower() for a in (auth_scope.prohibited_actions or ())),
        "academic_scope": (
            {
                "programme_id": academic_scope.programme_id,
                "degree_level": academic_scope.degree_level,
                "branch_id": academic_scope.branch_id,
                "admission_year": academic_scope.admission_year,
                "current_semester": academic_scope.current_semester,
                "server_verified": academic_scope.server_verified,
            }
            if academic_scope is not None
            else None
        ),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def build_integrity_binding(
    *,
    request_id: str,
    plan_revision: int,
    plan: FolderSelectionResult | dict[str, Any] | None,
    auth_scope: AuthorizationScope | None,
    academic_scope: AcademicScopeSnapshot | None,
    registry_version: str,
    executor_capability_version: str,
) -> PlanIntegrityBinding:
    return PlanIntegrityBinding(
        request_id=request_id,
        plan_revision=plan_revision,
        plan_digest=compute_plan_digest(plan),
        authorization_fingerprint=compute_authorization_fingerprint(auth_scope, academic_scope),
        registry_version=registry_version or "unavailable",
        executor_capability_version=executor_capability_version,
    )
