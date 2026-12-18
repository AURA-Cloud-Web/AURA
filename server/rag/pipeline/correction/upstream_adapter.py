"""Upstream adapter and input-invariant verification for AURA Node 14."""
from __future__ import annotations

from typing import Any, Callable

from pipeline.folder_selection.schemas import FolderSelectionInput, FolderSelectionResult
from pipeline.plan_validation.plan_digest import (
    compute_authorization_fingerprint,
    compute_plan_digest,
)
from pipeline.plan_validation.schemas import (
    ExecutorCapabilities,
    PlanValidationInput,
    PlanValidationResult,
)
from pipeline.understanding.semantic_schemas import AcademicScopeSnapshot, AuthorizationScope

from .schemas import CorrectionConfig, CorrectionInput


def build_correction_input(
    *,
    request_id: str,
    original_query: str,
    current_plan: FolderSelectionResult | None,
    validation_result: PlanValidationResult,
    validation_input: PlanValidationInput,
    folder_selection_input: FolderSelectionInput | None = None,
    authorization_scope: AuthorizationScope | None = None,
    academic_scope: AcademicScopeSnapshot | None = None,
    current_registry_version: str | None = None,
    executor_capabilities: ExecutorCapabilities | None = None,
    config: CorrectionConfig | None = None,
    semantic_repair_fn: Callable[[dict[str, Any]], Any] | None = None,
    cancellation_check: Callable[[], bool] | None = None,
) -> CorrectionInput:
    """Build a strongly typed CorrectionInput from upstream pipeline artifacts."""
    auth = authorization_scope or validation_input.authorization_scope
    acad = academic_scope if academic_scope is not None else validation_input.academic_scope
    reg_ver = (
        current_registry_version
        if current_registry_version is not None
        else validation_input.current_registry_version
    )
    exec_cap = executor_capabilities or validation_input.executor_capabilities
    return CorrectionInput(
        request_id=request_id,
        original_query=original_query,
        current_plan=current_plan,
        validation_result=validation_result,
        validation_input=validation_input,
        folder_selection_input=folder_selection_input,
        authorization_scope=auth,
        academic_scope=acad,
        current_registry_version=reg_ver,
        executor_capabilities=exec_cap,
        config=config or CorrectionConfig(),
        semantic_repair_fn=semantic_repair_fn,
        cancellation_check=cancellation_check,
    )


def verify_correction_input_invariants(corr_input: CorrectionInput) -> tuple[bool, tuple[str, ...]]:
    """Fail-closed verification that Node 14 received consistent, untampered upstream inputs.

    Checks:
    1. `request_id` matches `validation_result.request_id` and `validation_result.integrity.request_id`.
    2. `compute_plan_digest(current_plan)` matches `validation_result.integrity.plan_digest`.
    3. `compute_authorization_fingerprint(auth_scope, academic_scope)` matches `validation_result.integrity.authorization_fingerprint`.
    """
    violations: list[str] = []
    val = corr_input.validation_result
    integrity = val.integrity

    if not corr_input.request_id:
        violations.append("MISSING_REQUEST_ID")
    if val.request_id != corr_input.request_id or integrity.request_id != corr_input.request_id:
        violations.append("REQUEST_ID_MISMATCH")

    live_digest = compute_plan_digest(corr_input.current_plan)
    if integrity.plan_digest and integrity.plan_digest != live_digest:
        violations.append("INPUT_PLAN_DIGEST_MISMATCH")

    live_auth_fp = compute_authorization_fingerprint(
        corr_input.authorization_scope,
        corr_input.academic_scope,
    )
    if integrity.authorization_fingerprint and integrity.authorization_fingerprint != live_auth_fp:
        violations.append("INPUT_AUTHORIZATION_FINGERPRINT_MISMATCH")

    return (len(violations) == 0, tuple(violations))
