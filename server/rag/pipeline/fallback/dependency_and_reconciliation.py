"""Stage 16.7 & Side-Effect Safety: Dependency-Aware Partial Recovery, Reconciliation, and Streaming."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from .schemas import (
    DependencyKind,
    EvidenceSufficiency,
    ExecutionRecord,
    OperationKind,
    RequirementRecoveryResult,
    RequirementRecoveryStatus,
    RequirementSpec,
    SideEffectStatus,
)


# ---------------------------------------------------------------------------
# 1. Dependency-Aware Partial Recovery (100% Requirement Accounting)
# ---------------------------------------------------------------------------

_SATISFIED_STATUSES = frozenset(
    {
        RequirementRecoveryStatus.SUCCEEDED_BEFORE_FAILURE,
        RequirementRecoveryStatus.RECOVERED,
        RequirementRecoveryStatus.RECOVERED_DEGRADED,
    }
)


def resolve_requirement_dependencies(
    requirements: Sequence[RequirementSpec],
    initial_statuses: Dict[str, RequirementRecoveryStatus],
    initial_payloads: Dict[str, Any],
    *,
    degraded_ids: Optional[Set[str]] = None,
    evidence_map: Optional[Dict[str, EvidenceSufficiency]] = None,
    side_effect_map: Optional[Dict[str, SideEffectStatus]] = None,
) -> Dict[str, RequirementRecoveryResult]:
    """Propagate dependency failures topologically and guarantee 100% requirement accounting.

    Handles:
    - Independent requirements (preserved cleanly even when sibling fails)
    - Mandatory & transitive dependencies (downstream marked BLOCKED_BY_DEPENDENCY)
    - Optional dependencies (downstream preserved with notice)
    - Alternative dependency groups (satisfied if any member succeeds)
    - Shared dependencies (all dependents blocked cleanly if shared parent fails)
    - Atomic comparison groups (all members must succeed; if one fails, comparison is incomplete)
    """
    degraded_ids = degraded_ids or set()
    evidence_map = evidence_map or {}
    side_effect_map = side_effect_map or {}

    req_by_id = {r.requirement_id: r for r in requirements}
    statuses: Dict[str, RequirementRecoveryStatus] = {}
    blocked_by: Dict[str, List[str]] = {r.requirement_id: [] for r in requirements}
    notices: Dict[str, str] = {r.requirement_id: "" for r in requirements}

    # Seed every requirement so 100% accounting is guaranteed
    for r in requirements:
        if not r.authorized or not r.in_scope:
            statuses[r.requirement_id] = RequirementRecoveryStatus.BLOCKED_BY_AUTH_OR_POLICY
            notices[r.requirement_id] = (
                "Blocked by authorization policy." if not r.authorized else "Outside supported scope."
            )
        else:
            statuses[r.requirement_id] = initial_statuses.get(
                r.requirement_id, RequirementRecoveryStatus.FAILED_UNRECOVERABLE
            )

    # Topological order via iterative fixed-point propagation (handles arbitrary DAG depth & guards cycles)
    max_passes = max(len(requirements) + 1, 2)
    for _ in range(max_passes):
        changed = False
        for r in requirements:
            rid = r.requirement_id
            cur = statuses[rid]
            if cur in (
                RequirementRecoveryStatus.BLOCKED_BY_AUTH_OR_POLICY,
                RequirementRecoveryStatus.CANCELLED,
                RequirementRecoveryStatus.REQUIRES_CLARIFICATION,
                RequirementRecoveryStatus.REQUIRES_CONFIRMATION,
                RequirementRecoveryStatus.UNCERTAIN_SIDE_EFFECT,
            ):
                continue

            # Check mandatory / transitive dependencies
            missing_mandatory: List[str] = []
            missing_optional: List[str] = []
            alt_deps: List[str] = []

            for dep_id in r.depends_on:
                dep_kind = r.dependency_kinds.get(dep_id, DependencyKind.MANDATORY)
                dep_status = statuses.get(dep_id)
                is_ok = dep_status in _SATISFIED_STATUSES
                if dep_kind in (DependencyKind.MANDATORY, DependencyKind.ATOMIC_COMPARISON):
                    if not is_ok:
                        missing_mandatory.append(dep_id)
                elif dep_kind == DependencyKind.OPTIONAL:
                    if not is_ok:
                        missing_optional.append(dep_id)
                elif dep_kind == DependencyKind.ALTERNATIVE:
                    alt_deps.append(dep_id)

            if alt_deps and not any(statuses.get(d) in _SATISFIED_STATUSES for d in alt_deps):
                missing_mandatory.extend(alt_deps)

            if missing_mandatory:
                if cur != RequirementRecoveryStatus.BLOCKED_BY_DEPENDENCY or set(blocked_by[rid]) != set(missing_mandatory):
                    statuses[rid] = RequirementRecoveryStatus.BLOCKED_BY_DEPENDENCY
                    blocked_by[rid] = sorted(set(missing_mandatory))
                    notices[rid] = f"Dependent on unavailable prerequisite(s): {', '.join(blocked_by[rid])}."
                    changed = True
            elif missing_optional and cur in _SATISFIED_STATUSES:
                degraded_ids.add(rid)
                statuses[rid] = RequirementRecoveryStatus.RECOVERED_DEGRADED
                notices[rid] = (
                    f"Completed without optional enrichment from: {', '.join(sorted(missing_optional))}."
                )

        if not changed:
            break

    # Atomic comparison group check: if any member of a comparison_group failed/blocked,
    # flag sibling comparison members so Node 17 does not synthesize a misleading partial comparison.
    comp_groups: Dict[str, List[RequirementSpec]] = {}
    for r in requirements:
        if r.comparison_group:
            comp_groups.setdefault(r.comparison_group, []).append(r)

    for group_name, members in comp_groups.items():
        if len(members) < 2:
            continue
        failed_members = [
            m.requirement_id
            for m in members
            if statuses[m.requirement_id] not in _SATISFIED_STATUSES
        ]
        if failed_members:
            for m in members:
                if statuses[m.requirement_id] in _SATISFIED_STATUSES:
                    # Keep the individual retrieved payload, but mark degraded + explicit notice
                    degraded_ids.add(m.requirement_id)
                    statuses[m.requirement_id] = RequirementRecoveryStatus.RECOVERED_DEGRADED
                    notices[m.requirement_id] = (
                        f"Retrieved individually, but atomic comparison '{group_name}' is incomplete "
                        f"because {', '.join(failed_members)} could not be completed."
                    )

    results: Dict[str, RequirementRecoveryResult] = {}
    for r in requirements:
        rid = r.requirement_id
        st = statuses[rid]
        payload = initial_payloads.get(rid) if st in _SATISFIED_STATUSES else None
        results[rid] = RequirementRecoveryResult(
            requirement_id=rid,
            status=st,
            parent_question_id=r.parent_question_id,
            result_payload=payload,
            degraded=(rid in degraded_ids or st == RequirementRecoveryStatus.RECOVERED_DEGRADED),
            evidence_sufficiency=evidence_map.get(rid),
            blocked_by=blocked_by[rid],
            user_notice=notices[rid],
            side_effect_status=side_effect_map.get(rid, SideEffectStatus.NO_SIDE_EFFECT),
        )

    return results


# ---------------------------------------------------------------------------
# 2. Side-Effect Reconciliation (Calendar & Campus Pulse safety)
# ---------------------------------------------------------------------------

@dataclass
class ReconciliationOutcome:
    """Result of reconciling an uncertain side-effecting tool execution."""

    execution_id: str
    requirement_id: str
    tool_name: str
    final_status: SideEffectStatus
    safe_to_retry: bool
    confirmation_preserved: bool
    external_reference_id: Optional[str] = None
    user_guidance: str = ""


class ExecutionReconciler:
    """Reconciles uncertain writes (e.g., Google Calendar, Campus Pulse) without blind replay."""

    def __init__(
        self,
        reconcilers: Optional[Dict[str, Callable[[ExecutionRecord], Dict[str, Any]]]] = None,
    ) -> None:
        self._reconcilers = reconcilers or {}

    def reconcile(
        self,
        record: ExecutionRecord,
        *,
        cancelled_after_dispatch: bool = False,
    ) -> ReconciliationOutcome:
        """Inspect execution record and probe authoritative read-only state if available."""
        # Confirmation-gated write that was never confirmed must NEVER auto-execute
        if (
            record.operation_kind == OperationKind.CONFIRMATION_GATED_WRITE
            and not record.confirmed_by_user
        ):
            return ReconciliationOutcome(
                execution_id=record.execution_id,
                requirement_id=record.requirement_id,
                tool_name=record.tool_name,
                final_status=SideEffectStatus.NOT_DISPATCHED,
                safe_to_retry=False,
                confirmation_preserved=True,
                user_guidance="This action still requires your explicit confirmation before it can run.",
            )

        # If not dispatched at all and not cancelled
        if not record.dispatched and record.side_effect_status == SideEffectStatus.NOT_DISPATCHED:
            return ReconciliationOutcome(
                execution_id=record.execution_id,
                requirement_id=record.requirement_id,
                tool_name=record.tool_name,
                final_status=SideEffectStatus.NOT_DISPATCHED,
                safe_to_retry=(not cancelled_after_dispatch),
                confirmation_preserved=True,
                user_guidance="The operation had not been sent yet.",
            )

        # Already confirmed committed
        if record.side_effect_status in (
            SideEffectStatus.DISPATCHED_CONFIRMED,
            SideEffectStatus.RECONCILED_COMMITTED,
        ):
            return ReconciliationOutcome(
                execution_id=record.execution_id,
                requirement_id=record.requirement_id,
                tool_name=record.tool_name,
                final_status=SideEffectStatus.RECONCILED_COMMITTED,
                safe_to_retry=False,
                confirmation_preserved=True,
                external_reference_id=record.external_reference_id,
                user_guidance=(
                    "The action had already completed before interruption; it was not repeated."
                    if cancelled_after_dispatch
                    else "The action is already recorded; no duplicate write was performed."
                ),
            )

        # Probe read-only reconciler for uncertain writes (e.g., lookup by idempotency_key)
        probe = self._reconcilers.get(record.tool_name)
        if probe is not None:
            try:
                probe_res = probe(record) or {}
                if probe_res.get("exists") is True or probe_res.get("status") in ("committed", "confirmed_committed"):
                    return ReconciliationOutcome(
                        execution_id=record.execution_id,
                        requirement_id=record.requirement_id,
                        tool_name=record.tool_name,
                        final_status=SideEffectStatus.RECONCILED_COMMITTED,
                        safe_to_retry=False,
                        confirmation_preserved=True,
                        external_reference_id=probe_res.get("external_reference_id"),
                        user_guidance="Verified that the action already succeeded; prevented a duplicate write.",
                    )
                if probe_res.get("exists") is False:
                    can_retry = (
                        not cancelled_after_dispatch
                        and record.operation_kind == OperationKind.IDEMPOTENT_WRITE
                    )
                    return ReconciliationOutcome(
                        execution_id=record.execution_id,
                        requirement_id=record.requirement_id,
                        tool_name=record.tool_name,
                        final_status=SideEffectStatus.RECONCILED_NOT_COMMITTED,
                        safe_to_retry=can_retry,
                        confirmation_preserved=True,
                        user_guidance=(
                            "Verified the action was not applied."
                            if not can_retry
                            else "Verified the action was not applied; safe to retry idempotently."
                        ),
                    )
                if probe_res.get("conflict"):
                    return ReconciliationOutcome(
                        execution_id=record.execution_id,
                        requirement_id=record.requirement_id,
                        tool_name=record.tool_name,
                        final_status=SideEffectStatus.RECONCILED_CONFLICT,
                        safe_to_retry=False,
                        confirmation_preserved=True,
                        user_guidance="A conflicting record was detected; please review before retrying.",
                    )
            except Exception:
                # Reconciler failure keeps status uncertain — NEVER blindly retry
                pass

        # Default safe invariant: NEVER blindly replay uncertain write
        return ReconciliationOutcome(
            execution_id=record.execution_id,
            requirement_id=record.requirement_id,
            tool_name=record.tool_name,
            final_status=SideEffectStatus.DISPATCHED_UNCERTAIN,
            safe_to_retry=False,
            confirmation_preserved=True,
            user_guidance=(
                f"I could not verify whether the {record.tool_name} update completed. "
                "To avoid creating a duplicate, I did not automatically retry it—please check your records before trying again."
            ),
        )


# ---------------------------------------------------------------------------
# 3. Streaming Delivery Recovery Helper
# ---------------------------------------------------------------------------

@dataclass
class StreamRecoveryPlan:
    """How to handle recovery when response streaming has already started."""

    can_replace_silently: bool
    requires_inline_correction_notice: bool
    notice_text: str


def plan_stream_recovery(
    *,
    stream_started: bool,
    stream_tokens_emitted: int,
    recovered: bool,
) -> StreamRecoveryPlan:
    """Determine safe streaming behavior when a failure occurs mid-stream."""
    if not stream_started or stream_tokens_emitted == 0:
        return StreamRecoveryPlan(
            can_replace_silently=True,
            requires_inline_correction_notice=False,
            notice_text="",
        )
    if recovered:
        return StreamRecoveryPlan(
            can_replace_silently=False,
            requires_inline_correction_notice=True,
            notice_text="Note: Part of the response was interrupted and resumed using a fallback path.",
        )
    return StreamRecoveryPlan(
        can_replace_silently=False,
        requires_inline_correction_notice=True,
        notice_text="Note: The response was interrupted before completion; earlier completed details remain valid.",
    )
