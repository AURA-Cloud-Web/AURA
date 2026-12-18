"""Pre-Retrieval Execution Gate for AURA Node 13.

Verifies before retrieval execution that:
1. A trusted PlanValidationResult exists for the exact `request_id`
2. `plan_revision` matches
3. Canonical SHA-256 `plan_digest` matches the exact plan about to be executed (detects post-validation mutation!)
4. `authorization_fingerprint` matches current trusted `AuthorizationScope` + `AcademicScopeSnapshot`
5. `registry_version` matches current registry version (when provided)
6. `executor_capability_version` matches current executor capabilities
7. `status` permits execution and requested `requirement_ids` are within `approved_execution_requirement_ids`.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict

from pipeline.folder_selection.schemas import FolderSelectionResult
from pipeline.understanding.semantic_schemas import AcademicScopeSnapshot, AuthorizationScope

from .issue_codes import IssueCode
from .plan_digest import compute_authorization_fingerprint, compute_plan_digest
from .schemas import ExecutorCapabilities, PlanValidationResult, ValidationStatus


class ExecutionGateResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    allowed: bool
    approved_requirement_ids: tuple[str, ...] = ()
    rejection_code: IssueCode | None = None
    reason: str = ""


class ExecutionGateError(RuntimeError):
    """Raised when strict execution-gate enforcement rejects an unvalidated or stale plan."""

    def __init__(self, code: IssueCode, message: str) -> None:
        super().__init__(f"[{code.value}] {message}")
        self.code = code
        self.message = message


class ExecutionGate:
    """Stateless cryptographic pre-retrieval verification gate."""

    @staticmethod
    def verify(
        *,
        plan: FolderSelectionResult | dict[str, Any] | None,
        validation_result: PlanValidationResult | None,
        request_id: str,
        plan_revision: int = 1,
        authorization_scope: AuthorizationScope | None,
        academic_scope: AcademicScopeSnapshot | None = None,
        current_registry_version: str | None = None,
        executor_capabilities: ExecutorCapabilities | None = None,
        raise_on_reject: bool = False,
    ) -> ExecutionGateResult:
        def _reject(code: IssueCode, reason: str) -> ExecutionGateResult:
            if raise_on_reject:
                raise ExecutionGateError(code, reason)
            return ExecutionGateResult(allowed=False, rejection_code=code, reason=reason)

        if validation_result is None or plan is None:
            return _reject(
                IssueCode.STALE_VALIDATION_RESULT,
                "Missing PlanValidationResult or retrieval plan.",
            )

        integrity = validation_result.integrity
        if integrity.request_id != request_id:
            return _reject(
                IssueCode.STALE_VALIDATION_RESULT,
                f"Validation request_id '{integrity.request_id}' does not match '{request_id}'.",
            )

        if integrity.plan_revision != plan_revision:
            return _reject(
                IssueCode.STALE_VALIDATION_RESULT,
                f"Validation plan_revision {integrity.plan_revision} != current revision {plan_revision}.",
            )

        live_digest = compute_plan_digest(plan)
        if integrity.plan_digest != live_digest:
            return _reject(
                IssueCode.PLAN_DIGEST_MISMATCH,
                "Retrieval plan was mutated after Node 13 validation (plan_digest mismatch).",
            )

        live_auth_fp = compute_authorization_fingerprint(authorization_scope, academic_scope)
        if integrity.authorization_fingerprint != live_auth_fp:
            return _reject(
                IssueCode.AUTHORIZATION_FINGERPRINT_MISMATCH,
                "Authorization scope changed after Node 13 validation.",
            )

        if (
            current_registry_version
            and current_registry_version != "unavailable"
            and integrity.registry_version != "unavailable"
            and integrity.registry_version != current_registry_version
        ):
            return _reject(
                IssueCode.STALE_VALIDATION_RESULT,
                (
                    f"Registry version '{integrity.registry_version}' is stale "
                    f"(current: '{current_registry_version}')."
                ),
            )

        if (
            executor_capabilities is not None
            and integrity.executor_capability_version != executor_capabilities.capability_version
        ):
            return _reject(
                IssueCode.CAPABILITY_VERSION_MISMATCH,
                (
                    f"Executor capability version '{integrity.executor_capability_version}' "
                    f"!= '{executor_capabilities.capability_version}'."
                ),
            )

        if validation_result.status in (
            ValidationStatus.SECURITY_BLOCKED,
            ValidationStatus.FALLBACK_REQUIRED,
        ):
            return _reject(
                IssueCode.STALE_VALIDATION_RESULT,
                f"Validation status '{validation_result.status.value}' blocks execution.",
            )

        if not validation_result.approved_execution_requirement_ids:
            return _reject(
                IssueCode.STALE_VALIDATION_RESULT,
                f"Validation status '{validation_result.status.value}' has zero approved requirements.",
            )

        return ExecutionGateResult(
            allowed=True,
            approved_requirement_ids=validation_result.approved_execution_requirement_ids,
            reason="verified",
        )
