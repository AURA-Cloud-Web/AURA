"""Node 12 Stages 12.2-12.7: Registry, Path Safety, RBAC, Hybrid Ranking, Scope Policy, Expansion & Dependencies."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from pipeline.folder_selection import (
    AuthorizedFolderRegistry,
    CompletenessStatus,
    ExpansionStopReason,
    ExpansionTrigger,
    FolderScopeStrategy,
    FolderSelectionConfig,
    FolderSelectionEngine,
    PlanningCoverageStatus,
    RegistryHealthStatus,
    SignalKind,
    SignalSupportState,
    ancestor_folder_ids,
    bind_deferred_folder_plan,
    build_folder_selection_input,
    canonicalize_folder_path,
    execute_expansion_round,
    folder_matches_or_descendant,
    is_safe_folder_path,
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


class TestStage122RegistryAndPathSafety:
    def test_path_safety_canonicalization_prefix_bypass_and_ancestors(self):
        assert canonicalize_folder_path("data/academics/course policies/autumn/CT437.md", strip_filename=True) == "academics/course policies/autumn"
        assert canonicalize_folder_path("data/announcements/ગુજરાતી_નોટિસ/Notice.md", strip_filename=True) == "announcements/ગુજરાતી_નોટિસ"
        assert canonicalize_folder_path("data/student&faculty/clubs.md", strip_filename=True) == "student_faculty"

        for bp in ["../etc/passwd", "academics/../../internal_policies", "/etc/passwd", "C:\\Windows\\System32", "academics\x00/secret", "academics/\nsecret", ""]:
            assert not is_safe_folder_path(bp) and canonicalize_folder_path(bp) is None

        assert folder_matches_or_descendant("academics/course policies/autumn", "academics/course policies")
        assert not folder_matches_or_descendant("academics/course policies_old", "academics/course policies")
        assert not folder_matches_or_descendant("academics/course policies_old/legacy", "academics/course policies")
        assert ancestor_folder_ids("academics/course policies/autumn") == ("academics", "academics/course policies")
        assert ancestor_folder_ids("policies") == ()

    def test_hierarchy_rbac_zero_leak_and_metadata_mismatches(self, sample_registry: AuthorizedFolderRegistry):
        admin_view = sample_registry.get_authorized_view("superadmin", ("public", "student", "faculty", "superadmin"))
        assert {"academics/course policies/autumn", "academics/course policies", "academics", "internal_policies"} <= set(admin_view.folders)
        assert admin_view.folders["academics/course policies/autumn"].parent_folder_id == "academics/course policies"
        assert admin_view.folders["academics/course policies/autumn"].depth == 2
        assert admin_view.folders["policies"].document_count == 2

        pub_view = sample_registry.get_authorized_view("public", ("public",))
        assert "internal_policies" not in pub_view.folders and "academics/course policies/autumn" not in pub_view.folders
        pol = pub_view.folders["policies"]
        assert pol.has_mixed_authorization and pol.document_count == 1 and pol.chunk_count == 1
        assert all("SUPERSECRET" not in t for t in pol.sample_titles) and all("supersecret" not in kw for kw in pol.keywords)

        student_view = sample_registry.get_authorized_view("student", ("public", "student"))
        mm = student_view.folders["academics/course policies/autumn"].metadata_mismatches[0]
        assert (mm.field_name, mm.path_value, mm.metadata_value) == ("academic_year", "2025", "2026-27")

    def test_fail_closed_unavailable_registry_and_atomic_reload(self, sample_engine: FolderSelectionEngine, tmp_path: Path):
        res_na = sample_engine.plan(build_folder_selection_input(request_id="req-no-auth", original_query="attendance?", authorization_scope=AuthorizationScope(effective_role="", allowed_roles=())))
        assert res_na.degraded and "FAIL_CLOSED_MISSING_AUTHORIZATION" in res_na.reason_codes and len(res_na.dispatchable_plans) == 0 and res_na.requirement_plans[0].coverage_status == PlanningCoverageStatus.BLOCKED

        res_un = FolderSelectionEngine(registry=AuthorizedFolderRegistry.unavailable(reason="disk_io_error")).plan(build_folder_selection_input(request_id="req-unavail", original_query="placements?", authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",))))
        assert res_un.degraded and res_un.registry_health == RegistryHealthStatus.UNAVAILABLE and res_un.overall_strategy == FolderScopeStrategy.BROAD_AUTHORIZED and not res_un.requirement_plans[0].boost_config.hard_restrict_to_folders

        meta_file = tmp_path / "metadata.json"
        meta_file.write_text(json.dumps([{"chunk_id": "1", "relative_path": "data/placements/p1.md", "authorization": ["public"], "title": "P1"}]), encoding="utf-8")
        reg = AuthorizedFolderRegistry.from_vector_store(meta_file)
        v1 = reg.version
        assert "placements" in reg.get_authorized_view("public", ("public",)).folders

        meta_file.write_text(json.dumps([{"chunk_id": "1", "relative_path": "data/placements/p1.md", "authorization": ["public"], "title": "P1"}, {"chunk_id": "2", "relative_path": "data/events/e1.md", "authorization": ["public"], "title": "E1"}]), encoding="utf-8")
        reg.reload()
        v2 = reg.version
        assert v2 != v1 and "events" in reg.get_authorized_view("public", ("public",)).folders

        meta_file.write_text("{broken json", encoding="utf-8")
        reg.reload()
        assert reg.version == v2 and reg.health == RegistryHealthStatus.HEALTHY


class TestStages123To125RankingAndCoverage:
    def test_five_signals_semantic_embeddings_size_bias_relationship_and_dedup(
        self, sample_engine: FolderSelectionEngine, sample_registry: AuthorizedFolderRegistry
    ):
        # 1. 5-signal union & semantic unavailable normalization
        res_sig = sample_engine.plan(build_folder_selection_input(request_id="req-sig", original_query="What is the grading policy for CT437 in autumn?", authorization_scope=AuthorizationScope(effective_role="student", allowed_roles=("public", "student"))))
        top_sig = res_sig.requirement_plans[0].ranked_candidates[0]
        assert "academics/course policies/autumn" in res_sig.requirement_plans[0].primary_folders
        assert top_sig.folder_id == "academics/course policies/autumn" and top_sig.signals[SignalKind.ATTRIBUTE].state == SignalSupportState.SUPPORTED and top_sig.signals[SignalKind.ENTITY].state == SignalSupportState.SUPPORTED and top_sig.signals[SignalKind.SEMANTIC].state == SignalSupportState.UNAVAILABLE and top_sig.available_signal_weight == 0.90
        assert res_sig.diagnostics.llm_calls == 0 and res_sig.diagnostics.embedding_calls == 0

        # 2. Optional semantic embedding signal
        eng_emb = FolderSelectionEngine(
            registry=sample_registry,
            config=FolderSelectionConfig(enable_semantic_embeddings=True),
            embed_fn=lambda texts: [[1.0, 0.0] if (i == 0 or "placements" in t.lower()) else [0.0, 1.0] for i, t in enumerate(texts)],
        )
        res_emb = eng_emb.plan(build_folder_selection_input(request_id="req-emb", original_query="Tell me about campus career outcomes", authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",))))
        assert res_emb.diagnostics.embedding_calls == 1 and "placements" in res_emb.requirement_plans[0].primary_folders and res_emb.requirement_plans[0].ranked_candidates[0].signals[SignalKind.SEMANTIC].state == SignalSupportState.SUPPORTED

        # 3. Folder size bias control
        res_bias = sample_engine.plan(build_folder_selection_input(request_id="req-bias", original_query="What is the student attendance policy?", authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",))))
        top_bias = res_bias.requirement_plans[0].ranked_candidates[0]
        assert top_bias.folder_id == "policies"
        admin_cand = next((c for c in res_bias.requirement_plans[0].ranked_candidates if c.folder_id == "administration"), None)
        if admin_cand is not None:
            assert admin_cand.size_bias_factor < 1.0 and top_bias.final_score > admin_cand.final_score

        # 4. Relationship signal bounded depth <= 2
        res_rel = sample_engine.plan(build_folder_selection_input(request_id="req-rel", original_query="Tell me about Prof. Hemant Patil", authorization_scope=AuthorizationScope(effective_role="student", allowed_roles=("public", "student"))))
        assert "faculty/regular" in {c.folder_id for c in res_rel.requirement_plans[0].ranked_candidates}
        for c in res_rel.requirement_plans[0].ranked_candidates:
            rel_sig = c.signals.get(SignalKind.RELATIONSHIP)
            if rel_sig and rel_sig.state == SignalSupportState.SUPPORTED:
                assert 1 <= rel_sig.hop_depth <= 2

        # 5. Deduplicated retrieval groups preserve per-requirement attribution
        q = "What is the attendance policy and what are the medical leave rules?"
        und = make_understanding(q, requirements=(InformationRequirement(id="R1", parent_question_id="Q1", query="What is the attendance policy?"), InformationRequirement(id="R2", parent_question_id="Q2", query="What are the medical leave rules?")))
        res_ded = sample_engine.plan(build_folder_selection_input(request_id="req-dedup", original_query=q, ambiguity_result=make_ambiguity_result(und), authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",))))
        assert len(res_ded.requirement_plans) == 2 and len(res_ded.deduplicated_groups) == 1 and res_ded.deduplicated_groups[0].requirement_ids == ("R1", "R2")


class TestStages126And127ScopeExpansionDependenciesAndEnumeration:
    def test_scope_strategies_hierarchical_fuse_and_broad_fallback(self, sample_engine: FolderSelectionEngine):
        res_foc = sample_engine.plan(build_folder_selection_input(request_id="req-focused", original_query="What are the placement statistics and highest package?", authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",))))
        p_foc = res_foc.requirement_plans[0]
        assert p_foc.strategy == FolderScopeStrategy.FOCUSED_SOFT_BOOST and p_foc.primary_folders == ("placements",) and not p_foc.boost_config.hard_restrict_to_folders and p_foc.boost_config.global_retention_ratio > 0.0

        pools = [[
            {"id": "c_other", "metadata": {"relative_path": "data/events/e1.md"}},
            {"id": "c_autumn", "metadata": {"relative_path": "data/academics/course policies/autumn/CT437.md"}},
            {"id": "c_winter", "metadata": {"relative_path": "data/academics/course policies/winter/IT314.md"}},
            {"id": "c_trap", "metadata": {"relative_path": "data/academics/course policies_old/OLD101.md"}},
        ]]
        fused_soft = fuse(pools, ["academics"], 1.35, hierarchical_folders=("academics/course policies/autumn",), secondary_folders=("academics/course policies/winter",), secondary_boost=1.15, hard_restrict=False)
        assert set(c["id"] for c in fused_soft) == {"c_other", "c_autumn", "c_winter", "c_trap"} and fused_soft[0]["id"] == "c_autumn"
        assert next(c["multi_query_score"] for c in fused_soft if c["id"] == "c_autumn") > next(c["multi_query_score"] for c in fused_soft if c["id"] == "c_trap")
        assert [c["id"] for c in fuse(pools, ["academics"], 1.35, hierarchical_folders=("academics/course policies/autumn",), hard_restrict=True)] == ["c_autumn"]
        assert "c_other" not in [c["id"] for c in fuse(pools, ["academics"], 1.35, excluded_folders=("events",), hard_restrict=False)]

        res_broad = sample_engine.plan(build_folder_selection_input(request_id="req-broad", original_query="Tell me about campus life and general information", authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",))))
        assert res_broad.requirement_plans[0].strategy == FolderScopeStrategy.BROAD_AUTHORIZED and res_broad.requirement_plans[0].boost_config.global_retention_ratio == 1.0

    def test_controlled_expansion_and_explicit_restriction_bounds(self, sample_engine: FolderSelectionEngine, sample_registry: AuthorizedFolderRegistry):
        view = sample_registry.get_authorized_view("public", ("public",))
        plan = sample_engine.plan(build_folder_selection_input(request_id="req-exp", original_query="What are the placement statistics?", authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)))).requirement_plans[0]
        assert plan.expansion_policy.max_rounds == 2
        r1 = execute_expansion_round(policy=plan.expansion_policy, current_round=1, trigger=ExpansionTrigger.ZERO_RESULTS, already_searched_folders=plan.primary_folders, view=view, resolved_restrictions=plan.source_restrictions)
        r2 = execute_expansion_round(policy=plan.expansion_policy, current_round=2, trigger=ExpansionTrigger.LOW_TOP_SCORE, already_searched_folders=r1.active_folders, view=view, resolved_restrictions=plan.source_restrictions)
        r3 = execute_expansion_round(policy=plan.expansion_policy, current_round=3, trigger=ExpansionTrigger.ZERO_RESULTS, already_searched_folders=r2.active_folders, view=view, resolved_restrictions=plan.source_restrictions)
        assert "internal_policies" not in r1.active_folders and "internal_policies" not in r2.active_folders and r3.stopped and r3.stop_reason == ExpansionStopReason.MAX_ROUNDS_REACHED

        plan_r = sample_engine.plan(build_folder_selection_input(request_id="req-exp-restr", original_query="Search only from policies for attendance rules", authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)))).requirement_plans[0]
        assert not plan_r.expansion_policy.allow_broad_authorized_final_round
        r_restr = execute_expansion_round(policy=plan_r.expansion_policy, current_round=1, trigger=ExpansionTrigger.ZERO_RESULTS, already_searched_folders=plan_r.primary_folders, view=view, resolved_restrictions=plan_r.source_restrictions)
        assert r_restr.stopped and r_restr.stop_reason == ExpansionStopReason.EXPLICIT_RESTRICTION_BOUND and set(r_restr.active_folders) == {"policies"}

    def test_deferred_multihop_binding_exhaustive_enumeration_and_bridge(self, sample_engine: FolderSelectionEngine, sample_registry: AuthorizedFolderRegistry):
        q = "Who teaches CT437 and what are their research interests?"
        und = make_understanding(q, requirements=(
            InformationRequirement(id="R1", parent_question_id="Q1", query="Who teaches CT437?", produces=(OutputVariable(name="instructor", value_type="entity"),)),
            InformationRequirement(id="R2", parent_question_id="Q1", query="What are $R1.instructor research interests?", depends_on=("R1",), bindings=(VariableBinding(target_field="faculty_name", producer_requirement_id="R1", variable_name="instructor"),)),
        ))
        res_hop = sample_engine.plan(build_folder_selection_input(request_id="req-hop", original_query=q, ambiguity_result=make_ambiguity_result(und), authorization_scope=AuthorizationScope(effective_role="student", allowed_roles=("public", "student"))))
        p2 = res_hop.requirement_plans[1]
        assert p2.strategy == FolderScopeStrategy.DEPENDENCY_AWARE and p2.coverage_status == PlanningCoverageStatus.DEFERRED and not p2.deferred_plan.binding_resolved

        bound = bind_deferred_folder_plan(p2.deferred_plan, {"faculty_name": ["Prof. Hemant Patil"]}, sample_registry.get_authorized_view("student", ("public", "student")), sample_registry)
        assert bound.binding_resolved and "faculty/regular" in bound.resolved_folders and "research" in bound.resolved_folders

        fs_enum = build_folder_selection_input(request_id="req-enum", original_query="List all programmes offered at DAU", authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)))
        res_enum = sample_engine.plan(fs_enum)
        p_enum = res_enum.requirement_plans[0]
        assert p_enum.strategy == FolderScopeStrategy.EXHAUSTIVE_RELEVANT and p_enum.enumeration_policy.completeness_required and p_enum.enumeration_policy.target_entity_type == "PROGRAMME" and p_enum.enumeration_policy.status in (CompletenessStatus.COMPLETE_ENUMERABLE, CompletenessStatus.BOUNDED_PARTIAL)
        assert {"academics/programs_of_study/undergraduate_programs", "academics/programs_of_study/postgraduate_programs", "academics/programs_of_study/doctoral_programs"} <= set(p_enum.primary_folders)

        pr_plan = to_planned_retrieval_plan(res_enum)
        assert pr_plan["intent"] == "public_rag" and pr_plan["source"] == "node12_ahrsp" and pr_plan["sub_queries"][0]["completeness_required"]
        assert asyncio.run(sample_engine.aplan(fs_enum)).requirement_plans[0].primary_folders == p_enum.primary_folders
