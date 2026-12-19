"""Tests for Node 14 Stages 14.1–14.4: Feedback Normalization, Repairability, Root Cause & Strategy Selection."""
from __future__ import annotations

from pipeline.correction import (
    CorrectionBudget,
    CorrectionConfig,
    RepairStrategy,
    Repairability,
    RootCauseCategory,
    classify_repairability,
    compute_affected_dependents,
    compute_issue_semantic_fingerprint,
    localize_root_cause,
    normalize_validation_feedback,
    sanitize_feedback_text,
    select_repair_plan,
)
from pipeline.folder_selection.schemas import (
    DeferredFolderPlan,
    FolderScopeStrategy,
    PlanningCoverageStatus,
)
from pipeline.plan_validation.issue_codes import IssueCode, RepairCategory
from pipeline.plan_validation.schemas import ValidationIssue, ValidationSeverity
from pipeline.understanding.semantic_schemas import InformationRequirement

from .conftest import (
    build_validated_bundle,
    make_folder_selection,
    make_req_plan,
    make_understanding,
)


class TestStage141FeedbackNormalization:
    def test_semantic_fingerprint_stable_across_wording(self):
        i1 = ValidationIssue(
            issue_id="iss-1",
            code=IssueCode.CONSTRAINT_LOST,
            severity=ValidationSeverity.ERROR,
            layer="constraint_preservation",
            blocking=True,
            repairable=True,
            suggested_repair_type=RepairCategory.RESTORE_CONSTRAINT,
            requirement_ids=("req-1",),
            field_path="preserved_constraints",
            message="Constraint 2025-26 was dropped from req-1",
        )
        i2 = ValidationIssue(
            issue_id="iss-2",
            code=IssueCode.CONSTRAINT_LOST,
            severity=ValidationSeverity.ERROR,
            layer="constraint_preservation",
            blocking=True,
            repairable=True,
            suggested_repair_type=RepairCategory.RESTORE_CONSTRAINT,
            requirement_ids=("req-1",),
            field_path="preserved_constraints",
            message="Different phrasing: missing constraint in req-1",
        )
        assert compute_issue_semantic_fingerprint(i1) == compute_issue_semantic_fingerprint(i2)

    def test_sanitize_feedback_text_redacts_restricted_and_pii(self):
        raw = "Unauthorized folder faculty/confidential leaked student 202301099 email foo@dau.ac.in"
        sanitized = sanitize_feedback_text(raw, restricted_folder_ids={"faculty/confidential"})
        assert "faculty/confidential" not in sanitized
        assert "202301099" not in sanitized
        assert "foo@dau.ac.in" not in sanitized
        assert "[REDACTED_RESTRICTED_FOLDER]" in sanitized

    def test_deduplication_and_deterministic_ordering(self, validator):
        bad_plan = make_folder_selection(
            registry_version="v0-stale",
            requirement_plans=(
                make_req_plan(primary_folders=("nonexistent/folder",), secondary_folders=()),
            ),
        )
        _, _, corr_input = build_validated_bundle(
            validator=validator,
            plan=bad_plan,
            current_registry_version="v1-test-001",
        )
        tasks = normalize_validation_feedback(corr_input)
        assert len(tasks) >= 2
        fps = [t.semantic_fingerprint for t in tasks]
        assert len(fps) == len(set(fps))
        assert [t.semantic_fingerprint for t in normalize_validation_feedback(corr_input)] == fps


class TestStage142RepairabilityClassification:
    def test_evidence_grounded_security_never_repairable(self, validator):
        _, _, corr_input = build_validated_bundle(validator=validator)
        sec_issue = ValidationIssue(
            issue_id="iss-sec",
            code=IssueCode.UNAUTHORIZED_FOLDER,
            severity=ValidationSeverity.CRITICAL,
            layer="authorization_security",
            blocking=True,
            repairable=False,
            suggested_repair_type=RepairCategory.ENFORCE_SECURITY_SCOPE,
            requirement_ids=("req-1",),
            message="Unauthorized folder",
            is_security=True,
        )
        assert classify_repairability(sec_issue, corr_input) == Repairability.SECURITY_BLOCKED

    def test_evidence_grounded_missing_requirement_with_source_is_deterministic(self, validator):
        und = make_understanding(
            original_query="What are B.Tech ICT fees and hostel rules?",
            requirements=(
                InformationRequirement(id="req-1", parent_question_id="q-1", query="What are B.Tech ICT fees?", operation="RETRIEVE"),
                InformationRequirement(id="req-2", parent_question_id="q-2", query="What are hostel rules?", operation="RETRIEVE"),
            ),
        )
        _, _, corr_input = build_validated_bundle(
            validator=validator,
            original_query="What are B.Tech ICT fees and hostel rules?",
            understanding=und,
        )
        issue = ValidationIssue(
            issue_id="iss-miss",
            code=IssueCode.MISSING_REQUIRED_REQUIREMENT,
            severity=ValidationSeverity.ERROR,
            layer="requirement_coverage",
            blocking=True,
            repairable=True,
            suggested_repair_type=RepairCategory.ADD_REQUIREMENT,
            requirement_ids=("req-2",),
            message="Missing req-2",
        )
        assert classify_repairability(issue, corr_input) == Repairability.DETERMINISTIC

    def test_evidence_grounded_clarification_preserved(self, validator):
        _, _, corr_input = build_validated_bundle(validator=validator)
        issue = ValidationIssue(
            issue_id="iss-clar",
            code=IssueCode.UNRESOLVED_AMBIGUITY_EXECUTED,
            severity=ValidationSeverity.ERROR,
            layer="ambiguity_continuity",
            blocking=True,
            repairable=False,
            suggested_repair_type=RepairCategory.REQUEST_CLARIFICATION,
            message="Clarification suppressed",
            requires_clarification=True,
        )
        assert classify_repairability(issue, corr_input) == Repairability.CLARIFICATION_REQUIRED

    def test_registry_degraded_is_infrastructure_failure(self, validator):
        _, _, corr_input = build_validated_bundle(validator=validator)
        issue = ValidationIssue(
            issue_id="iss-reg",
            code=IssueCode.REGISTRY_UNAVAILABLE,
            severity=ValidationSeverity.ERROR,
            layer="executability_compatibility",
            blocking=True,
            repairable=False,
            suggested_repair_type=RepairCategory.FALLBACK_EXECUTION,
            message="Registry degraded",
            requires_fallback=True,
        )
        assert classify_repairability(issue, corr_input) == Repairability.INFRASTRUCTURE_FAILURE


class TestStage143RootCauseAndDependencyBoundary:
    def test_localize_root_cause_categories(self):
        rc_folder, stage_f = localize_root_cause(
            ValidationIssue(
                issue_id="iss-f",
                code=IssueCode.UNKNOWN_FOLDER,
                severity=ValidationSeverity.ERROR,
                layer="folder_scope",
                blocking=True,
                repairable=True,
                suggested_repair_type=RepairCategory.RELAX_FOLDER_SCOPE,
                message="Unknown folder",
            )
        )
        assert rc_folder == RootCauseCategory.FOLDER_SCOPE_ERROR
        assert stage_f == "node12_folder_selection"

        rc_const, stage_c = localize_root_cause(
            ValidationIssue(
                issue_id="iss-c",
                code=IssueCode.CONSTRAINT_LOST,
                severity=ValidationSeverity.ERROR,
                layer="constraint_preservation",
                blocking=True,
                repairable=True,
                suggested_repair_type=RepairCategory.RESTORE_CONSTRAINT,
                message="Constraint dropped",
            )
        )
        assert rc_const == RootCauseCategory.CONSTRAINT_LOSS
        assert stage_c == "node8_rewriting"

    def test_dependency_directed_invalidation_propagates_transitively(self):
        plan = make_folder_selection(
            requirement_plans=(
                make_req_plan(requirement_id="req-1"),
                make_req_plan(
                    requirement_id="req-2",
                    deferred_plan=DeferredFolderPlan(
                        requirement_id="req-2",
                        depends_on_requirement_ids=("req-1",),
                    ),
                ),
                make_req_plan(
                    requirement_id="req-3",
                    deferred_plan=DeferredFolderPlan(
                        requirement_id="req-3",
                        depends_on_requirement_ids=("req-2",),
                    ),
                ),
                make_req_plan(requirement_id="req-independent"),
            )
        )
        deps = compute_affected_dependents(plan, ("req-1",))
        assert set(deps) == {"req-2", "req-3"}
        assert "req-independent" not in deps


class TestStage144StrategySelection:
    def test_lowest_cost_deterministic_selected_first(self, validator):
        bad_plan = make_folder_selection(registry_version="v0-stale")
        _, _, corr_input = build_validated_bundle(
            validator=validator,
            plan=bad_plan,
            current_registry_version="v1-test-001",
        )
        tasks = normalize_validation_feedback(corr_input)
        rp = select_repair_plan(
            tasks=tasks,
            plan=bad_plan,
            budget=CorrectionBudget(),
            config=CorrectionConfig(),
            failed_strategies_by_fp_set={},
            has_folder_selection_input=True,
            has_semantic_repair_fn=True,
        )
        assert rp is not None
        assert rp.strategy == RepairStrategy.DETERMINISTIC_PATCH
        assert rp.estimated_llm_calls == 0

    def test_strategy_escalates_when_deterministic_failed_for_same_fingerprint(self, validator):
        bad_plan = make_folder_selection(
            requirement_plans=(
                make_req_plan(
                    primary_folders=("bogus/folder",),
                    secondary_folders=(),
                    strategy=FolderScopeStrategy.FOCUSED_SOFT_BOOST,
                    coverage_status=PlanningCoverageStatus.SUPPORTED,
                ),
            )
        )
        _, _, corr_input = build_validated_bundle(validator=validator, plan=bad_plan)
        tasks = normalize_validation_feedback(corr_input)
        fp_set = frozenset(t.semantic_fingerprint for t in tasks if t.blocking)
        rp = select_repair_plan(
            tasks=tasks,
            plan=bad_plan,
            budget=CorrectionBudget(),
            config=CorrectionConfig(),
            failed_strategies_by_fp_set={fp_set: {RepairStrategy.DETERMINISTIC_PATCH}},
            has_folder_selection_input=True,
            has_semantic_repair_fn=False,
        )
        assert rp is not None
        assert rp.strategy in (
            RepairStrategy.TARGETED_COMPONENT_REPAIR,
            RepairStrategy.REQUIREMENT_REPLAN,
            RepairStrategy.FULL_REPLAN,
        )
