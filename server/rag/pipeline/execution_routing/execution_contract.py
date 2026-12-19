"""Stages 17.1 & 17.2: Unified Execution Contract and Fail-Closed Execution Integrity Gate."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from typing import Any

from .idempotency_store import (
    ConfirmationReplayStore,
    IdempotencyStoreError,
    InMemoryIdempotencyStore,
)
from .schemas import (
    AuthorizationScope,
    ExecutionContract,
    ExecutionInput,
    ExecutionRoute,
    ExecutionSemantics,
    ExecutionStatus,
    ExecutionUnit,
    ExecutorCapabilities,
    GateCheckResult,
    RequirementDisposition,
)


def compute_confirmation_digest(
    *,
    route: ExecutionRoute,
    operation: str,
    target_user_id: str | None,
    action_parameters: dict[str, Any],
) -> str:
    """Deterministic digest binding user confirmation to exact action, target, and parameters."""
    payload = {
        "route": route.value,
        "operation": operation,
        "target_user_id": target_user_id or "",
        "params": action_parameters or {},
    }
    raw = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class ExecutionContractBuilder:
    """Stage 17.1: Builds an immutable ExecutionContract preserving 100% of original requirements."""

    def build(self, execution_input: ExecutionInput) -> ExecutionContract:
        executable: list[ExecutionUnit] = []
        non_executable: list[RequirementDisposition] = []
        all_ids: list[str] = []
        seen_ids: set[str] = set()

        for disp in execution_input.dispositions:
            if disp.requirement_id in seen_ids:
                continue
            seen_ids.add(disp.requirement_id)
            all_ids.append(disp.requirement_id)
            if disp.executable and disp.unit is not None:
                executable.append(disp.unit)
            else:
                non_executable.append(disp)

        plan_rev = (
            execution_input.trusted_approval.plan_revision
            if execution_input.trusted_approval is not None
            else (executable[0].plan_revision if executable else 1)
        )
        plan_dig = (
            execution_input.trusted_approval.plan_digest
            if execution_input.trusted_approval is not None
            else (executable[0].plan_digest if executable else "")
        )

        return ExecutionContract(
            execution_input=execution_input,
            executable_units=tuple(executable),
            non_executable_dispositions=tuple(non_executable),
            all_requirement_ids=tuple(all_ids),
            plan_revision=plan_rev,
            plan_digest=plan_dig,
        )


# Authorizer callback signature: (AuthorizationScope, ExecutionUnit) -> tuple[bool, str]
LiveAuthorizerFn = Callable[[AuthorizationScope, ExecutionUnit], tuple[bool, str]]


class ExecutionIntegrityGate:
    """Stage 17.2: Deterministic fail-closed execution integrity and authorization gate.

    Verifies all 15 mandatory integrity checks before any retrieval, personal-data
    access, or external side effect is dispatched.
    """

    def __init__(
        self,
        *,
        capabilities_lookup: Callable[[ExecutionRoute], ExecutorCapabilities | None] | None = None,
        live_authorizer: LiveAuthorizerFn | None = None,
        confirmation_store: ConfirmationReplayStore | None = None,
    ) -> None:
        self._capabilities_lookup = capabilities_lookup
        self._live_authorizer = live_authorizer
        self._confirmation_store: ConfirmationReplayStore = (
            confirmation_store if confirmation_store is not None else InMemoryIdempotencyStore()
        )

    def verify(
        self,
        contract: ExecutionContract,
        *,
        live_authorizer: LiveAuthorizerFn | None = None,
    ) -> GateCheckResult:
        t0 = time.perf_counter()
        inp = contract.execution_input
        auth = inp.authorization_scope
        budget = inp.request_budget
        approval = inp.trusted_approval

        blocking_reasons: list[str] = []
        rejected: dict[str, tuple[ExecutionStatus, str]] = {}
        approved_ids: set[str] = set()
        security_violation = False
        effective_authorizer = live_authorizer if live_authorizer is not None else self._live_authorizer

        # 1. Cancellation & deadline checks
        if budget.cancelled or not budget.client_connected:
            for u in contract.executable_units:
                rejected[u.requirement_id] = (ExecutionStatus.CANCELLED, "request_cancelled_or_disconnected")
            return GateCheckResult(
                approved=False,
                approved_unit_ids=frozenset(),
                rejected_units=rejected,
                blocking_reasons=("request_cancelled_or_disconnected",),
                security_violation=False,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        if budget.remaining_seconds <= 0.0:
            for u in contract.executable_units:
                rejected[u.requirement_id] = (ExecutionStatus.FAILED, "request_deadline_exceeded")
            return GateCheckResult(
                approved=False,
                approved_unit_ids=frozenset(),
                rejected_units=rejected,
                blocking_reasons=("request_deadline_exceeded",),
                security_violation=False,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 2. Server-verified authentication & identity check (never trust client-supplied approval)
        if not auth.verified_by_server or not auth.user_id:
            security_violation = True
            blocking_reasons.append("unverified_user_identity")
            for u in contract.executable_units:
                rejected[u.requirement_id] = (ExecutionStatus.BLOCKED, "unverified_user_identity")
            return GateCheckResult(
                approved=False,
                approved_unit_ids=frozenset(),
                rejected_units=rejected,
                blocking_reasons=tuple(blocking_reasons),
                security_violation=True,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
            )

        # 3. Trusted server-side Node 13 approval, request/thread/user binding, plan revision & digest
        if contract.executable_units:
            if approval is None or not approval.server_issued or not approval.node13_approved:
                security_violation = True
                blocking_reasons.append("missing_or_untrusted_node13_approval")
            else:
                if approval.request_id != inp.request_id:
                    security_violation = True
                    blocking_reasons.append("cross_request_approval_reuse")
                if approval.thread_id and inp.thread_id and approval.thread_id != inp.thread_id:
                    security_violation = True
                    blocking_reasons.append("cross_thread_approval_mismatch")
                if approval.user_id != auth.user_id:
                    security_violation = True
                    blocking_reasons.append("approval_user_identity_mismatch")

            if blocking_reasons:
                for u in contract.executable_units:
                    rejected[u.requirement_id] = (ExecutionStatus.BLOCKED, blocking_reasons[0])
                return GateCheckResult(
                    approved=False,
                    approved_unit_ids=frozenset(),
                    rejected_units=rejected,
                    blocking_reasons=tuple(blocking_reasons),
                    security_violation=True,
                    latency_ms=(time.perf_counter() - t0) * 1000.0,
                )

        # Track non-executable blocked IDs so dependency bindings cannot reintroduce them
        blocked_or_non_exec_ids = {d.requirement_id for d in contract.non_executable_dispositions}

        # 4. Per-unit verification
        for unit in contract.executable_units:
            reason, status, is_sec = self._verify_unit(
                unit=unit,
                contract=contract,
                blocked_or_non_exec_ids=blocked_or_non_exec_ids,
                live_authorizer=effective_authorizer,
            )
            if reason is not None:
                rejected[unit.requirement_id] = (status, reason)
                if is_sec:
                    security_violation = True
                    blocking_reasons.append(f"{unit.requirement_id}:{reason}")
            else:
                approved_ids.add(unit.requirement_id)

        # 5. If no executable units existed (e.g., pure clarification / out-of-scope), gate approves controlled path
        overall_approved = (len(approved_ids) > 0) or (len(contract.executable_units) == 0)

        return GateCheckResult(
            approved=overall_approved,
            approved_unit_ids=frozenset(approved_ids),
            rejected_units=rejected,
            blocking_reasons=tuple(blocking_reasons),
            security_violation=security_violation,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
        )

    def _verify_unit(
        self,
        *,
        unit: ExecutionUnit,
        contract: ExecutionContract,
        blocked_or_non_exec_ids: set[str],
        live_authorizer: LiveAuthorizerFn | None = None,
    ) -> tuple[str | None, ExecutionStatus, bool]:
        inp = contract.execution_input
        auth = inp.authorization_scope
        approval = inp.trusted_approval

        # Plan revision & digest exact match
        if approval is not None:
            if unit.plan_revision != approval.plan_revision:
                return "stale_plan_revision", ExecutionStatus.BLOCKED, True
            if approval.plan_digest and unit.plan_digest != approval.plan_digest:
                return "plan_digest_mismatch", ExecutionStatus.BLOCKED, True
            if unit.requirement_id not in approval.approved_requirement_ids:
                return "requirement_not_in_node13_approved_set", ExecutionStatus.BLOCKED, True
            if approval.node15_approved_ids is not None and unit.requirement_id not in approval.node15_approved_ids:
                return "requirement_not_in_node15_approved_scope", ExecutionStatus.OUT_OF_SCOPE, True

        # Cross-user personal data target check
        if unit.target_user_id and unit.target_user_id != auth.user_id and auth.role not in ("admin",):
            return "unauthorized_target_user", ExecutionStatus.BLOCKED, True
        if auth.target_user_id and auth.target_user_id != auth.user_id and auth.role not in ("admin",):
            return "unauthorized_scope_target_user", ExecutionStatus.BLOCKED, True

        # Route-specific authorization checks
        if unit.route in (ExecutionRoute.PERSONAL_DATA, ExecutionRoute.TIMETABLE) and not auth.allow_personal_data:
            return "personal_data_authorization_denied", ExecutionStatus.BLOCKED, True

        is_write = unit.execution_semantics in (
            ExecutionSemantics.IDEMPOTENT_MUTATION,
            ExecutionSemantics.NON_IDEMPOTENT_MUTATION,
            ExecutionSemantics.EXTERNALLY_OBSERVABLE_ACTION,
        )
        if unit.route == ExecutionRoute.CALENDAR and is_write and not auth.allow_calendar_write:
            return "calendar_write_authorization_denied", ExecutionStatus.BLOCKED, True
        if unit.route == ExecutionRoute.CAMPUS_PULSE and is_write and not auth.allow_campus_pulse_write:
            return "campus_pulse_write_authorization_denied", ExecutionStatus.BLOCKED, True

        # Public RAG must never execute writes or unauthorized folders
        if unit.route == ExecutionRoute.PUBLIC_RAG:
            if is_write:
                return "public_rag_mutation_forbidden", ExecutionStatus.BLOCKED, True
            if auth.authorized_folders and unit.selected_folders:
                unauthorized = [f for f in unit.selected_folders if f not in auth.authorized_folders]
                if unauthorized:
                    return f"unauthorized_folders:{','.join(sorted(unauthorized))}", ExecutionStatus.BLOCKED, True

        # Executor capability verification
        if self._capabilities_lookup is not None:
            caps = self._capabilities_lookup(unit.route)
            if caps is None:
                return f"unsupported_route:{unit.route.value}", ExecutionStatus.FAILED, False
            if unit.operation not in caps.supported_operations:
                return f"unsupported_operation:{unit.operation}", ExecutionStatus.FAILED, False
            if is_write and not caps.supports_writes:
                return "read_only_executor_cannot_mutate", ExecutionStatus.BLOCKED, True

        # Confirmation enforcement, expiry, replay & parameter binding verification
        if unit.requires_confirmation or (is_write and unit.route in (ExecutionRoute.CALENDAR, ExecutionRoute.CAMPUS_PULSE)):
            if not unit.confirmed_by_user:
                return "confirmation_required", ExecutionStatus.DEFERRED, False
            params = unit.action_parameters or {}
            expires_at = params.get("confirmation_expires_at")
            exp_ts: float | None = None
            if expires_at is not None:
                from datetime import datetime, timezone

                now_ts = time.time()
                if isinstance(expires_at, (int, float)):
                    exp_ts = float(expires_at)
                elif isinstance(expires_at, str):
                    try:
                        dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        exp_ts = dt.timestamp()
                    except ValueError:
                        return "confirmation_expiry_malformed", ExecutionStatus.DEFERRED, True
                if exp_ts is not None and exp_ts <= now_ts:
                    return "confirmation_expired", ExecutionStatus.DEFERRED, True
            expected_digest = compute_confirmation_digest(
                route=unit.route,
                operation=unit.operation,
                target_user_id=unit.target_user_id,
                action_parameters=params,
            )
            if unit.confirmation_digest and unit.confirmation_digest != expected_digest:
                return "confirmation_invalidated_by_parameter_change", ExecutionStatus.DEFERRED, True
            conf_token = params.get("confirmation_token")
            if isinstance(conf_token, str) and conf_token.strip():
                ttl_seconds = max(1.0, exp_ts - time.time()) if exp_ts is not None else 3600.0
                try:
                    accepted = self._confirmation_store.check_and_consume(
                        token=conf_token,
                        user_id=auth.user_id,
                        confirmation_digest=expected_digest,
                        request_id=inp.request_id,
                        ttl_seconds=ttl_seconds,
                    )
                except (IdempotencyStoreError, RuntimeError, ValueError, OSError):
                    return "confirmation_store_unavailable", ExecutionStatus.DEFERRED, True
                if not accepted:
                    return "confirmation_token_replay_mismatch", ExecutionStatus.DEFERRED, True

        # Dependency binding must never reintroduce a blocked/non-executable requirement
        for binding in unit.input_bindings:
            if binding.source_requirement_id in blocked_or_non_exec_ids:
                return f"blocked_dependency_binding:{binding.source_requirement_id}", ExecutionStatus.BLOCKED_BY_DEPENDENCY, True

        # Live runtime authorization recheck (fail closed if authorization infrastructure fails)
        authorizer = live_authorizer if live_authorizer is not None else self._live_authorizer
        if authorizer is not None:
            try:
                ok_auth, auth_reason = authorizer(auth, unit)
            except Exception:  # noqa: BLE001
                return "authorization_service_unavailable_fail_closed", ExecutionStatus.BLOCKED, True
            if not ok_auth:
                return auth_reason or "live_authorization_denied", ExecutionStatus.BLOCKED, True

        return None, ExecutionStatus.SUCCESS, False
