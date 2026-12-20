"""Stage 16.3: Checkpoint Validation and Dependency-Directed State Invalidation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .schemas import RecoveryCheckpoint, RecoveryInput


# Canonical stage ordering in the AURA pipeline
PIPELINE_STAGE_ORDER: Tuple[str, ...] = (
    "node1_ingest",
    "node2_context",
    "node3_context_select",
    "node4_intent",
    "node5_decompose",
    "node6_entities",
    "node7_constraints",
    "node8_dependencies",
    "node9_plan_draft",
    "node10_query_rewrite",
    "node11_ambiguity",
    "node12_folder_scope",
    "node13_plan_validation",
    "node14_plan_correction",
    "node15_scope_recheck",
    "retrieval_execution",
    "tool_execution",
    "node17_generation",
)

# Dependency-directed invalidation matrix:
# When a stage or artifact mutates during recovery, which downstream stages MUST be invalidated?
INVALIDATION_MATRIX: Dict[str, Tuple[str, ...]] = {
    "provider_failover_same_plan": (),
    "structured_output_repair_plan": (
        "node13_plan_validation",
        "node15_scope_recheck",
        "retrieval_execution",
        "node17_generation",
    ),
    "node11_ambiguity": (
        "node12_folder_scope",
        "node13_plan_validation",
        "node14_plan_correction",
        "node15_scope_recheck",
        "retrieval_execution",
        "tool_execution",
        "node17_generation",
    ),
    "node12_folder_scope": (
        "node13_plan_validation",
        "node15_scope_recheck",
        "retrieval_execution",
        "node17_generation",
    ),
    "node14_plan_correction": (
        "node13_plan_validation",
        "node15_scope_recheck",
        "retrieval_execution",
        "tool_execution",
        "node17_generation",
    ),
    "node15_scope_recheck": (
        "retrieval_execution",
        "tool_execution",
        "node17_generation",
    ),
    "retrieval_degradation": (
        "node17_generation",
    ),
    "bounded_scope_expansion": (
        "node15_scope_recheck",
        "retrieval_execution",
        "node17_generation",
    ),
    "auth_or_policy_change": (
        "node11_ambiguity",
        "node12_folder_scope",
        "node13_plan_validation",
        "node14_plan_correction",
        "node15_scope_recheck",
        "retrieval_execution",
        "tool_execution",
        "node17_generation",
    ),
}


@dataclass
class CheckpointValidationResult:
    """Outcome of strict multi-factor checkpoint verification."""

    valid: bool
    rejection_reasons: List[str] = field(default_factory=list)
    preserved_requirement_ids: List[str] = field(default_factory=list)
    preserved_results: Dict[str, Any] = field(default_factory=dict)


class CheckpointManager:
    """Validates checkpoints and computes dependency-directed invalidation sets."""

    def validate(
        self,
        checkpoint: Optional[RecoveryCheckpoint],
        recovery_input: RecoveryInput,
        *,
        strict: bool = True,
    ) -> CheckpointValidationResult:
        """Strictly verify checkpoint identity, auth, digests, and version compatibility."""
        if checkpoint is None:
            return CheckpointValidationResult(
                valid=False, rejection_reasons=["no_checkpoint_provided"]
            )

        reasons: List[str] = []

        # Identity & tenancy boundaries (always enforced — never weaken)
        if checkpoint.request_id != recovery_input.request_id:
            reasons.append("request_id_mismatch")
        if checkpoint.thread_id != recovery_input.thread_id:
            reasons.append("thread_id_mismatch")
        if checkpoint.user_id != recovery_input.user_id:
            reasons.append("user_id_mismatch")
        if checkpoint.auth_fingerprint != recovery_input.auth_fingerprint:
            reasons.append("auth_fingerprint_mismatch")

        # Policy, metadata, and capability versions
        if checkpoint.scope_policy_version != recovery_input.scope_policy_version:
            reasons.append("scope_policy_version_mismatch")
        if checkpoint.metadata_version != recovery_input.metadata_version:
            reasons.append("metadata_version_mismatch")
        if checkpoint.capability_version != recovery_input.capability_version:
            reasons.append("capability_version_mismatch")

        # Plan and semantic digests
        if strict:
            if (
                recovery_input.current_plan_digest
                and checkpoint.plan_digest
                and checkpoint.plan_digest != recovery_input.current_plan_digest
            ):
                reasons.append("plan_digest_mismatch")
            if (
                recovery_input.current_semantic_digest
                and checkpoint.semantic_digest
                and checkpoint.semantic_digest != recovery_input.current_semantic_digest
            ):
                reasons.append("semantic_digest_mismatch")

        if reasons:
            return CheckpointValidationResult(valid=False, rejection_reasons=reasons)

        preserved_ids, preserved_results = self.filter_valid_completed_results(
            checkpoint=checkpoint,
            recovery_input=recovery_input,
        )
        return CheckpointValidationResult(
            valid=True,
            rejection_reasons=[],
            preserved_requirement_ids=preserved_ids,
            preserved_results=preserved_results,
        )

    def filter_valid_completed_results(
        self,
        *,
        checkpoint: RecoveryCheckpoint,
        recovery_input: RecoveryInput,
    ) -> Tuple[List[str], Dict[str, Any]]:
        """Preserve only completed requirement results that are authorized, in-scope, and unaffected."""
        req_by_id = {r.requirement_id: r for r in recovery_input.requirements}
        affected = set(recovery_input.failure_event.affected_requirement_ids)

        preserved_ids: List[str] = []
        preserved_results: Dict[str, Any] = {}

        for req_id in checkpoint.completed_requirement_ids:
            if req_id in affected:
                continue
            spec = req_by_id.get(req_id)
            if spec is not None and (not spec.authorized or not spec.in_scope):
                continue
            if req_id in checkpoint.completed_results:
                preserved_ids.append(req_id)
                preserved_results[req_id] = checkpoint.completed_results[req_id]

        return preserved_ids, preserved_results

    def compute_invalidation(
        self,
        changed_keys: Sequence[str],
    ) -> List[str]:
        """Compute ordered deduplicated list of downstream stages to invalidate."""
        invalidated: Set[str] = set()
        for key in changed_keys:
            invalidated.update(INVALIDATION_MATRIX.get(key, ()))
        # Return in canonical pipeline order
        ordered = [s for s in PIPELINE_STAGE_ORDER if s in invalidated]
        extras = sorted(s for s in invalidated if s not in PIPELINE_STAGE_ORDER)
        return ordered + extras
