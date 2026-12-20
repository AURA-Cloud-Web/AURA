"""AURA Node 13: Multi-Layer Semantic Plan Validation Engine (MSPVE).

Orchestrates Stages 13.1 -> 13.10 deterministically (0 LLM calls by default; max 1 bounded
semantic adjudication call only when enabled and uncertain):
  13.1 Input Contract & Independent Intent Signature
  13.2 Structural Schema Validation (with safe_to_inspect gate)
  13.8 Early Deterministic Security & Privacy Gate (fail-closed, non-overridable)
  13.3 Semantic Requirement Coverage & Traceability Matrix
  13.4 Intent & Constraint Preservation (validated independently against original_query)
  13.5 Context & Entity Grounding (Node 11 preservation & reference provenance)
  13.6 Folder & Retrieval Scope Validation (against AuthorizedFolderView)
  13.7 Dependency Graph (O(V+E) DAG) & Executor Capability Validation
  13.9 Optional Bounded Semantic Adjudication
  13.10 Decision Engine, Sanitized Node 14 Handoff & SHA-256 PlanIntegrityBinding

NEVER mutates the input plan.
"""
from __future__ import annotations

import time

from .decision_engine import decide_validation_outcome, sanitize_feedback_text
from .plan_digest import build_integrity_binding
from .schemas import (
    CheckStatus,
    PlanValidationConfig,
    PlanValidationInput,
    PlanValidationResult,
    RequirementTrace,
    SemanticAdjudicationOutcome,
    ValidationCheckResult,
    ValidationDiagnostics,
    ValidationIssue,
)
from .semantic.adjudicator import AdjudicatorFn, SemanticAdjudicator
from .upstream_adapter import extract_original_intent_signature
from .validators import (
    validate_context_and_entities,
    validate_dependencies_and_capabilities,
    validate_folder_scope,
    validate_intent_and_constraints,
    validate_requirement_coverage,
    validate_security_and_privacy,
    validate_structural_schema,
)
from .validators._helpers import IssueBuilder, make_check


class PlanValidationEngine:
    """Production-grade Multi-Layer Semantic Plan Validation Engine (Node 13)."""

    def __init__(
        self,
        *,
        config: PlanValidationConfig | None = None,
        adjudicator_fn: AdjudicatorFn | None = None,
    ) -> None:
        self.config = config if config is not None else PlanValidationConfig()
        self.adjudicator = SemanticAdjudicator(provider_fn=adjudicator_fn)

    def _resolve_live_authorized_view(self, val_input: PlanValidationInput) -> PlanValidationInput:
        """Lazily bind live AuthorizedFolderView when omitted for a plan built against the live KB."""
        if (
            val_input.authorized_folder_view is not None
            or val_input.authorization_scope is None
            or val_input.folder_selection is None
        ):
            return val_input
        plan_reg_ver = (val_input.folder_selection.registry_version or "").strip()
        if not plan_reg_ver:
            return val_input
        try:
            from pipeline.folder_selection.registry import AuthorizedFolderRegistry

            live_reg = getattr(self, "_cached_live_registry", None)
            if live_reg is None:
                live_reg = AuthorizedFolderRegistry.from_vector_store()
                self._cached_live_registry = live_reg
            if plan_reg_ver == live_reg.version:
                view = live_reg.get_authorized_view(
                    effective_role=val_input.authorization_scope.effective_role,
                    allowed_roles=val_input.authorization_scope.allowed_roles,
                )
                return val_input.model_copy(update={"authorized_folder_view": view})
        except Exception:
            pass
        return val_input

    def validate(self, val_input: PlanValidationInput) -> PlanValidationResult:
        """Run all verification layers synchronously without mutating `val_input`."""
        t0 = time.perf_counter()
        val_input = self._resolve_live_authorized_view(val_input)
        stage_timings: dict[str, float] = {}
        builder = IssueBuilder()
        all_issues: list[ValidationIssue] = []
        all_checks: list[ValidationCheckResult] = []
        traces: list[RequirementTrace] = []
        notes: list[str] = []

        # ── Stage 13.1: Independent Intent Signature ─────────────────────
        s1_t0 = time.perf_counter()
        intent_sig = extract_original_intent_signature(val_input)
        stage_timings["stage_13_1_intent_signature"] = round((time.perf_counter() - s1_t0) * 1000.0, 3)

        # ── Stage 13.2: Structural Schema Validation ─────────────────────
        s2_t0 = time.perf_counter()
        safe_to_inspect, s2_issues, s2_checks = validate_structural_schema(val_input, self.config, builder)
        all_issues.extend(s2_issues)
        all_checks.extend(s2_checks)
        stage_timings["stage_13_2_schema"] = round((time.perf_counter() - s2_t0) * 1000.0, 3)

        # ── Stage 13.8: Early Deterministic Security & Privacy Gate ──────
        s8_t0 = time.perf_counter()
        security_passed, s8_issues, s8_checks = validate_security_and_privacy(
            val_input, intent_sig, self.config, builder
        )
        all_issues.extend(s8_issues)
        all_checks.extend(s8_checks)
        stage_timings["stage_13_8_security"] = round((time.perf_counter() - s8_t0) * 1000.0, 3)

        # ── Stages 13.3 - 13.7 (gated by safe_to_inspect) ────────────────
        if safe_to_inspect:
            s3_t0 = time.perf_counter()
            traces, s3_issues, s3_checks = validate_requirement_coverage(val_input, intent_sig, builder)
            all_issues.extend(s3_issues)
            all_checks.extend(s3_checks)
            stage_timings["stage_13_3_requirements"] = round((time.perf_counter() - s3_t0) * 1000.0, 3)

            s4_t0 = time.perf_counter()
            constraint_statuses, s4_issues, s4_checks = validate_intent_and_constraints(
                val_input, intent_sig, builder
            )
            all_issues.extend(s4_issues)
            all_checks.extend(s4_checks)
            stage_timings["stage_13_4_constraints"] = round((time.perf_counter() - s4_t0) * 1000.0, 3)

            # Attach constraint statuses onto traces without mutating frozen models
            if constraint_statuses and traces:
                traces = [
                    t.model_copy(update={"constraint_statuses": dict(constraint_statuses)})
                    for t in traces
                ]

            s5_t0 = time.perf_counter()
            s5_issues, s5_checks = validate_context_and_entities(val_input, builder)
            all_issues.extend(s5_issues)
            all_checks.extend(s5_checks)
            stage_timings["stage_13_5_context_entities"] = round((time.perf_counter() - s5_t0) * 1000.0, 3)

            s6_t0 = time.perf_counter()
            s6_issues, s6_checks = validate_folder_scope(val_input, intent_sig, self.config, builder)
            all_issues.extend(s6_issues)
            all_checks.extend(s6_checks)
            stage_timings["stage_13_6_folder_scope"] = round((time.perf_counter() - s6_t0) * 1000.0, 3)

            s7_t0 = time.perf_counter()
            s7_issues, s7_checks = validate_dependencies_and_capabilities(val_input, builder)
            all_issues.extend(s7_issues)
            all_checks.extend(s7_checks)
            stage_timings["stage_13_7_dependency_capability"] = round((time.perf_counter() - s7_t0) * 1000.0, 3)
        else:
            notes.append("dependent_layers_skipped_unsafe_structure")
            for layer_name in (
                "13.3_requirement_coverage",
                "13.4_intent_constraint_preservation",
                "13.5_context_entity_grounding",
                "13.6_folder_scope_validation",
                "13.7_dependency_capability_validation",
            ):
                all_checks.append(
                    make_check(
                        check_id=f"{layer_name}.skipped",
                        layer=layer_name,
                        status=CheckStatus.NOT_RUN,
                        detail="Skipped because structural safety check failed.",
                    )
                )

        # ── Stage 13.9: Optional Bounded Semantic Adjudication ───────────
        s9_t0 = time.perf_counter()
        has_det_blocking = any(i.blocking for i in all_issues)
        adjudication, s9_issues, s9_check = self.adjudicator.adjudicate(
            val_input=val_input,
            intent_sig=intent_sig,
            config=self.config,
            has_deterministic_blocking_issue=has_det_blocking,
            has_security_failure=not security_passed,
            builder=builder,
        )
        all_issues.extend(s9_issues)
        all_checks.append(s9_check)
        stage_timings["stage_13_9_adjudication"] = round((time.perf_counter() - s9_t0) * 1000.0, 3)

        # Sanitize all issue messages before final packaging
        sanitized_issues = [
            iss.model_copy(
                update={
                    "message": sanitize_feedback_text(iss.message),
                    "evidence_summary": sanitize_feedback_text(iss.evidence_summary),
                }
            )
            for iss in all_issues
        ]

        # ── Stage 13.10: Decision Engine & Integrity Binding ─────────────
        s10_t0 = time.perf_counter()
        status, approved_ids, blocked_ids, repair_handoff = decide_validation_outcome(
            val_input=val_input,
            issues=sanitized_issues,
            config=self.config,
        )

        reg_ver = (
            val_input.current_registry_version
            or (val_input.authorized_folder_view.registry_version if val_input.authorized_folder_view else None)
            or (val_input.folder_selection.registry_version if val_input.folder_selection else "unavailable")
        )
        integrity = build_integrity_binding(
            request_id=val_input.request_id,
            plan_revision=val_input.plan_revision,
            plan=val_input.folder_selection,
            auth_scope=val_input.authorization_scope,
            academic_scope=val_input.academic_scope,
            registry_version=reg_ver,
            executor_capability_version=val_input.executor_capabilities.capability_version,
        )
        stage_timings["stage_13_10_decision"] = round((time.perf_counter() - s10_t0) * 1000.0, 3)

        total_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        diagnostics = ValidationDiagnostics(
            request_id=val_input.request_id,
            plan_revision=val_input.plan_revision,
            total_checks=len(all_checks),
            checks_passed=sum(1 for c in all_checks if c.status == CheckStatus.PASS),
            checks_failed=sum(1 for c in all_checks if c.status == CheckStatus.FAIL),
            checks_unknown=sum(1 for c in all_checks if c.status == CheckStatus.UNKNOWN),
            checks_not_applicable=sum(1 for c in all_checks if c.status == CheckStatus.NOT_APPLICABLE),
            checks_not_run=sum(1 for c in all_checks if c.status == CheckStatus.NOT_RUN),
            safe_to_inspect=safe_to_inspect,
            security_gate_passed=security_passed,
            semantic_adjudication_invoked=adjudication.invoked,
            llm_calls=adjudication.llm_calls,
            latency_ms=total_ms,
            stage_timings_ms=stage_timings,
            notes=tuple(notes),
        )

        reason_codes = tuple(dict.fromkeys(i.code.value for i in sanitized_issues))
        return PlanValidationResult(
            request_id=val_input.request_id,
            plan_revision=val_input.plan_revision,
            status=status,
            integrity=integrity,
            intent_signature=intent_sig,
            approved_execution_requirement_ids=approved_ids,
            blocked_requirement_ids=blocked_ids,
            requirement_traces=tuple(traces),
            issues=tuple(sanitized_issues),
            checks=tuple(all_checks),
            adjudication=adjudication,
            repair_handoff=repair_handoff,
            reason_codes=reason_codes,
            diagnostics=diagnostics,
        )

    async def avalidate(self, val_input: PlanValidationInput) -> PlanValidationResult:
        """Async wrapper around PlanValidationEngine.validate()."""
        return self.validate(val_input)
