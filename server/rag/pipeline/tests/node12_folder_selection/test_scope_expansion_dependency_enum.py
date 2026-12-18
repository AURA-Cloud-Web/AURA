"""Stages 12.6-12.7 tests: Scope Policy (5 strategies), Soft Boosting, Expansion, Dependencies, Enumeration."""
from __future__ import annotations

import asyncio

from pipeline.folder_selection import (
    AuthorizedFolderRegistry,
    CompletenessStatus,
    ExpansionStopReason,
    ExpansionTrigger,
    FolderScopeStrategy,
    FolderSelectionEngine,
    PlanningCoverageStatus,
    RestrictionEnforceability,
    bind_deferred_folder_plan,
    build_folder_selection_input,
    execute_expansion_round,
    to_planned_retrieval_plan,
)
from pipeline.retrieval.planned_retrieval import fuse
from pipeline.understanding.semantic_schemas import (
    AuthorizationScope,
    InformationRequirement,
    OutputVariable,
    VariableBinding,
)

from .conftest import make_ambiguity_result, make_understanding


class TestScopeStrategiesAndSoftBoosting:
    def test_focused_soft_boost_never_hard_restricts_by_default(
        self, sample_engine: FolderSelectionEngine
    ):
        fs_input = build_folder_selection_input(
            request_id="req-focused",
            original_query="What are the placement statistics and highest package?",
            authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
        )
        res = sample_engine.plan(fs_input)
        plan = res.requirement_plans[0]
        assert plan.strategy == FolderScopeStrategy.FOCUSED_SOFT_BOOST
        assert plan.primary_folders == ("placements",)
        assert plan.boost_config.hard_restrict_to_folders is False
        assert plan.boost_config.global_retention_ratio > 0.0

    def test_hierarchical_fuse_soft_boost_and_global_retention(self):
        pools = [[
            {"id": "c_other", "metadata": {"relative_path": "data/events/e1.md"}},
            {"id": "c_autumn", "metadata": {"relative_path": "data/academics/course policies/autumn/CT437.md"}},
            {"id": "c_winter", "metadata": {"relative_path": "data/academics/course policies/winter/IT314.md"}},
            {"id": "c_trap", "metadata": {"relative_path": "data/academics/course policies_old/OLD101.md"}},
        ]]
        # Soft boost: autumn boosted 1.35, winter boosted 1.15, global c_other & c_trap still retained (not starved)
        fused_soft = fuse(
            pools,
            ["academics"],
            1.35,
            hierarchical_folders=("academics/course policies/autumn",),
            secondary_folders=("academics/course policies/winter",),
            secondary_boost=1.15,
            hard_restrict=False,
        )
        ids_soft = [c["id"] for c in fused_soft]
        assert set(ids_soft) == {"c_other", "c_autumn", "c_winter", "c_trap"}
        assert ids_soft[0] == "c_autumn"
        # Prefix-bypass trap must NOT receive the primary boost
        trap_score = next(c["multi_query_score"] for c in fused_soft if c["id"] == "c_trap")
        autumn_score = next(c["multi_query_score"] for c in fused_soft if c["id"] == "c_autumn")
        assert autumn_score > trap_score

        # Explicit hard_restrict=True + excluded_folders
        fused_hard = fuse(
            pools,
            ["academics"],
            1.35,
            hierarchical_folders=("academics/course policies/autumn",),
            hard_restrict=True,
        )
        assert [c["id"] for c in fused_hard] == ["c_autumn"]

        fused_excl = fuse(
            pools,
            ["academics"],
            1.35,
            excluded_folders=("events",),
            hard_restrict=False,
        )
        assert "c_other" not in [c["id"] for c in fused_excl]

    def test_broad_authorized_fallback_for_underspecified_query(
        self, sample_engine: FolderSelectionEngine
    ):
        fs_input = build_folder_selection_input(
            request_id="req-broad",
            original_query="Tell me about campus life and general information",
            authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
        )
        res = sample_engine.plan(fs_input)
        assert res.requirement_plans[0].strategy == FolderScopeStrategy.BROAD_AUTHORIZED
        assert res.requirement_plans[0].boost_config.global_retention_ratio == 1.0


class TestControlledScopeExpansion:
    def test_bounded_two_round_expansion_and_invariants(
        self, sample_engine: FolderSelectionEngine, sample_registry: AuthorizedFolderRegistry
    ):
        fs_input = build_folder_selection_input(
            request_id="req-exp",
            original_query="What are the placement statistics?",
            authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
        )
        res = sample_engine.plan(fs_input)
        plan = res.requirement_plans[0]
        view = sample_registry.get_authorized_view("public", ("public",))

        assert plan.expansion_policy.max_rounds == 2

        r1 = execute_expansion_round(
            policy=plan.expansion_policy,
            current_round=1,
            trigger=ExpansionTrigger.ZERO_RESULTS,
            already_searched_folders=plan.primary_folders,
            view=view,
            resolved_restrictions=plan.source_restrictions,
        )
        assert r1.round_number == 1
        assert "internal_policies" not in r1.active_folders

        r2 = execute_expansion_round(
            policy=plan.expansion_policy,
            current_round=2,
            trigger=ExpansionTrigger.LOW_TOP_SCORE,
            already_searched_folders=r1.active_folders,
            view=view,
            resolved_restrictions=plan.source_restrictions,
        )
        assert r2.round_number == 2
        assert "internal_policies" not in r2.active_folders

        # Round 3 MUST stop immediately with MAX_ROUNDS_REACHED
        r3 = execute_expansion_round(
            policy=plan.expansion_policy,
            current_round=3,
            trigger=ExpansionTrigger.ZERO_RESULTS,
            already_searched_folders=r2.active_folders,
            view=view,
            resolved_restrictions=plan.source_restrictions,
        )
        assert r3.stopped is True
        assert r3.stop_reason == ExpansionStopReason.MAX_ROUNDS_REACHED

    def test_expansion_never_relaxes_explicit_include_only_restriction(
        self, sample_engine: FolderSelectionEngine, sample_registry: AuthorizedFolderRegistry
    ):
        fs_input = build_folder_selection_input(
            request_id="req-exp-restr",
            original_query="Search only from policies for attendance rules",
            authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
        )
        res = sample_engine.plan(fs_input)
        plan = res.requirement_plans[0]
        view = sample_registry.get_authorized_view("public", ("public",))

        assert plan.expansion_policy.allow_broad_authorized_final_round is False
        r1 = execute_expansion_round(
            policy=plan.expansion_policy,
            current_round=1,
            trigger=ExpansionTrigger.ZERO_RESULTS,
            already_searched_folders=plan.primary_folders,
            view=view,
            resolved_restrictions=plan.source_restrictions,
        )
        assert r1.stopped is True
        assert r1.stop_reason == ExpansionStopReason.EXPLICIT_RESTRICTION_BOUND
        assert set(r1.active_folders) == {"policies"}


class TestMultiHopDependencyAndEnumeration:
    def test_deferred_folder_plan_and_runtime_binding(
        self, sample_engine: FolderSelectionEngine, sample_registry: AuthorizedFolderRegistry
    ):
        q = "Who teaches CT437 and what are their research interests?"
        und = make_understanding(
            q,
            requirements=(
                InformationRequirement(
                    id="R1",
                    parent_question_id="Q1",
                    query="Who teaches CT437?",
                    produces=(OutputVariable(name="instructor", value_type="entity"),),
                ),
                InformationRequirement(
                    id="R2",
                    parent_question_id="Q1",
                    query="What are $R1.instructor research interests?",
                    depends_on=("R1",),
                    bindings=(
                        VariableBinding(
                            target_field="faculty_name",
                            producer_requirement_id="R1",
                            variable_name="instructor",
                        ),
                    ),
                ),
            ),
        )
        amb = make_ambiguity_result(und)
        fs_input = build_folder_selection_input(
            request_id="req-hop",
            original_query=q,
            ambiguity_result=amb,
            authorization_scope=AuthorizationScope(
                effective_role="student", allowed_roles=("public", "student")
            ),
        )
        res = sample_engine.plan(fs_input)
        p2 = res.requirement_plans[1]
        assert p2.strategy == FolderScopeStrategy.DEPENDENCY_AWARE
        assert p2.coverage_status == PlanningCoverageStatus.DEFERRED
        assert p2.deferred_plan is not None
        assert p2.deferred_plan.binding_resolved is False

        # Runtime binding after Hop 1 identifies Prof. Hemant Patil
        view = sample_registry.get_authorized_view("student", ("public", "student"))
        bound = bind_deferred_folder_plan(
            p2.deferred_plan,
            {"faculty_name": ["Prof. Hemant Patil"]},
            view,
            sample_registry,
        )
        assert bound.binding_resolved is True
        assert "faculty/regular" in bound.resolved_folders
        assert "research" in bound.resolved_folders

    def test_exhaustive_enumeration_and_planned_retrieval_bridge(
        self, sample_engine: FolderSelectionEngine
    ):
        fs_input = build_folder_selection_input(
            request_id="req-enum",
            original_query="List all programmes offered at DAU",
            authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
        )
        res = sample_engine.plan(fs_input)
        plan = res.requirement_plans[0]
        assert plan.strategy == FolderScopeStrategy.EXHAUSTIVE_RELEVANT
        assert plan.enumeration_policy.completeness_required is True
        assert plan.enumeration_policy.target_entity_type == "PROGRAMME"
        assert plan.enumeration_policy.status in (
            CompletenessStatus.COMPLETE_ENUMERABLE,
            CompletenessStatus.BOUNDED_PARTIAL,
        )
        # Must cover UG, PG, and Doctoral folders
        covered = set(plan.primary_folders)
        assert "academics/programs_of_study/undergraduate_programs" in covered
        assert "academics/programs_of_study/postgraduate_programs" in covered
        assert "academics/programs_of_study/doctoral_programs" in covered

        # Planned retrieval bridge & async entrypoint
        pr_plan = to_planned_retrieval_plan(res)
        assert pr_plan["intent"] == "public_rag"
        assert pr_plan["source"] == "node12_ahrsp"
        assert len(pr_plan["sub_queries"]) == 1
        assert pr_plan["sub_queries"][0]["completeness_required"] is True

        async_res = asyncio.run(sample_engine.aplan(fs_input))
        assert async_res.requirement_plans[0].primary_folders == plan.primary_folders
