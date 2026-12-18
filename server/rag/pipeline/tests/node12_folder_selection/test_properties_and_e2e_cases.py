"""Property/metamorphic invariants, 20 mandatory E2E Cases (A-T), and AuraChatGraph integration tests."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from pipeline.ambiguity.schemas import (
    RequirementResolution,
    RequirementStatus,
    ResolutionDecision,
)
from pipeline.folder_selection import (
    AuthorizedFolderRegistry,
    FolderScopeStrategy,
    FolderSelectionEngine,
    PlanningCoverageStatus,
    RegistryHealthStatus,
    RestrictionEnforceability,
    build_folder_selection_input,
    folder_matches_or_descendant,
)
from pipeline.understanding.semantic_schemas import (
    AcademicScopeSnapshot,
    AuthorizationScope,
    EntityMention,
    InformationRequirement,
    ResolutionStatus,
)

from .conftest import make_ambiguity_result, make_understanding


# ── Property / Metamorphic Invariants ─────────────────────────────────────


class TestMetamorphicAndPropertyInvariants:
    @pytest.mark.parametrize(
        "query",
        [
            "What is the grading policy for CT437 in autumn?",
            "List all programmes offered at DAU",
            "What are the hostel fees and placement statistics?",
            "Only from policies, what is the attendance rule?",
            "Tell me about Prof. Hemant Patil",
        ],
    )
    def test_determinism_and_zero_llm_calls(self, sample_engine: FolderSelectionEngine, query: str):
        fs_input = build_folder_selection_input(
            request_id="req-det",
            original_query=query,
            authorization_scope=AuthorizationScope(
                effective_role="student", allowed_roles=("public", "student")
            ),
        )
        r1 = sample_engine.plan(fs_input)
        r2 = sample_engine.plan(fs_input)
        assert r1.diagnostics.llm_calls == 0
        assert r1.overall_strategy == r2.overall_strategy
        assert [p.primary_folders for p in r1.requirement_plans] == [p.primary_folders for p in r2.requirement_plans]
        assert [p.secondary_folders for p in r1.requirement_plans] == [p.secondary_folders for p in r2.requirement_plans]

    def test_authorization_monotonicity_and_no_unauthorized_leak(
        self, sample_registry: AuthorizedFolderRegistry
    ):
        pub_view = sample_registry.get_authorized_view("public", ("public",))
        stu_view = sample_registry.get_authorized_view("student", ("public", "student"))
        fac_view = sample_registry.get_authorized_view("faculty", ("public", "student", "faculty"))
        sup_view = sample_registry.get_authorized_view("superadmin", ("public", "student", "faculty", "superadmin"))

        assert set(pub_view.folder_ids) <= set(stu_view.folder_ids)
        assert set(stu_view.folder_ids) <= set(fac_view.folder_ids)
        assert set(fac_view.folder_ids) <= set(sup_view.folder_ids)

    def test_selected_folders_always_subset_of_authorized_view(
        self, sample_engine: FolderSelectionEngine, sample_registry: AuthorizedFolderRegistry
    ):
        pub_view = sample_registry.get_authorized_view("public", ("public",))
        for q in (
            "What is the internal HR faculty leave policy?",
            "What is CT437 grading policy?",
            "Only from internal policies, show leave rules",
            "List all faculty members and all programmes",
        ):
            fs_input = build_folder_selection_input(
                request_id="req-sub",
                original_query=q,
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
            res = sample_engine.plan(fs_input)
            for p in res.requirement_plans:
                for fid in (*p.primary_folders, *p.secondary_folders):
                    assert fid in pub_view.folders


# ── 20 Mandatory End-to-End Cases (A-T) ───────────────────────────────────


class TestTwentyMandatoryE2ECases:
    def test_case_a_specific_course_policy_nested_folder(self, sample_engine: FolderSelectionEngine):
        fs_input = build_folder_selection_input(
            request_id="case-a",
            original_query="What is the CT437 Speech Communication grading policy for Autumn?",
            authorization_scope=AuthorizationScope(effective_role="student", allowed_roles=("public", "student")),
        )
        res = sample_engine.plan(fs_input)
        assert "academics/course policies/autumn" in res.requirement_plans[0].primary_folders

    def test_case_b_cross_domain_compound_query(self, sample_engine: FolderSelectionEngine):
        q = "What are the hostel fees and what are the placement statistics?"
        und = make_understanding(
            q,
            requirements=(
                InformationRequirement(id="R1", parent_question_id="Q1", query="What are the hostel fees?"),
                InformationRequirement(id="R2", parent_question_id="Q2", query="What are the placement statistics?"),
            ),
        )
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-b",
                original_query=q,
                ambiguity_result=make_ambiguity_result(und),
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        assert "student_services" in res.requirement_plans[0].primary_folders
        assert "placements" in res.requirement_plans[1].primary_folders

    def test_case_c_complete_list_programmes(self, sample_engine: FolderSelectionEngine):
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-c",
                original_query="List all undergraduate and postgraduate programmes offered at DAU",
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        assert res.requirement_plans[0].strategy == FolderScopeStrategy.EXHAUSTIVE_RELEVANT
        assert res.requirement_plans[0].enumeration_policy.completeness_required is True

    def test_case_d_complete_list_faculty(self, sample_engine: FolderSelectionEngine):
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-d",
                original_query="List every faculty member at DAU",
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        assert res.requirement_plans[0].strategy == FolderScopeStrategy.EXHAUSTIVE_RELEVANT
        assert "faculty/regular" in res.requirement_plans[0].primary_folders
        assert "faculty/adjunct" in res.requirement_plans[0].primary_folders

    def test_case_e_explicit_include_only_restriction(self, sample_engine: FolderSelectionEngine):
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-e",
                original_query="Only from policies, what are the attendance rules?",
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        p = res.requirement_plans[0]
        assert p.primary_folders == ("policies",)
        assert p.boost_config.hard_restrict_to_folders is True

    def test_case_f_explicit_exclude_restriction(self, sample_engine: FolderSelectionEngine):
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-f",
                original_query="Tell me about upcoming events and announcements, exclude notices",
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        p = res.requirement_plans[0]
        assert "notices" not in p.primary_folders
        assert "notices" not in p.secondary_folders

    def test_case_g_unauthorized_explicit_restriction_fails_closed(self, sample_engine: FolderSelectionEngine):
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-g",
                original_query="Only from internal policies, what is the faculty leave rule?",
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        p = res.requirement_plans[0]
        assert p.primary_folders == ()
        assert p.boost_config.hard_restrict_to_folders is True
        assert any(
            r.enforceability == RestrictionEnforceability.CONTRADICTORY_UNAUTHORIZED
            for r in p.source_restrictions
        )

    def test_case_h_authorized_faculty_accesses_internal_policies(self, sample_engine: FolderSelectionEngine):
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-h",
                original_query="What is the internal HR faculty leave policy?",
                authorization_scope=AuthorizationScope(
                    effective_role="faculty", allowed_roles=("public", "student", "faculty")
                ),
            )
        )
        assert "internal_policies" in res.requirement_plans[0].primary_folders

    def test_case_i_blocked_node11_clarification_never_dispatched(self, sample_engine: FolderSelectionEngine):
        q = "What is his office room?"
        und = make_understanding(q)
        amb = make_ambiguity_result(
            und,
            overall_decision=ResolutionDecision.ASK_CLARIFICATION,
            req_resolutions=(
                RequirementResolution(
                    requirement_id="R1",
                    parent_question_id="Q1",
                    original_query=q,
                    resolved_query=q,
                    status=RequirementStatus.BLOCKED_BY_AMBIGUITY,
                    decision=ResolutionDecision.ASK_CLARIFICATION,
                ),
            ),
        )
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-i",
                original_query=q,
                ambiguity_result=amb,
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        assert len(res.dispatchable_plans) == 0
        assert res.requirement_plans[0].coverage_status == PlanningCoverageStatus.BLOCKED

    def test_case_j_delegated_calendar_domain_never_dispatched(self, sample_engine: FolderSelectionEngine):
        q = "Sync my timetable to Google Calendar"
        und = make_understanding(q)
        amb = make_ambiguity_result(
            und,
            overall_decision=ResolutionDecision.DELEGATE_DOMAIN,
            delegated_domain="calendar",
        )
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-j",
                original_query=q,
                ambiguity_result=amb,
                authorization_scope=AuthorizationScope(effective_role="student", allowed_roles=("public", "student")),
            )
        )
        assert len(res.dispatchable_plans) == 0
        assert res.requirement_plans[0].delegated_domain == "calendar"

    def test_case_k_partial_continue_compound_query(self, sample_engine: FolderSelectionEngine):
        q = "What are the placement statistics and what is his office?"
        und = make_understanding(
            q,
            requirements=(
                InformationRequirement(id="R1", parent_question_id="Q1", query="What are the placement statistics?"),
                InformationRequirement(id="R2", parent_question_id="Q2", query="What is his office?"),
            ),
        )
        amb = make_ambiguity_result(
            und,
            overall_decision=ResolutionDecision.PARTIAL_CONTINUE,
            req_resolutions=(
                RequirementResolution(
                    requirement_id="R1",
                    parent_question_id="Q1",
                    original_query=q,
                    resolved_query="What are the placement statistics?",
                    status=RequirementStatus.READY,
                    decision=ResolutionDecision.PROCEED_UNCHANGED,
                ),
                RequirementResolution(
                    requirement_id="R2",
                    parent_question_id="Q2",
                    original_query=q,
                    resolved_query="What is his office?",
                    status=RequirementStatus.BLOCKED_BY_AMBIGUITY,
                    decision=ResolutionDecision.ASK_CLARIFICATION,
                ),
            ),
        )
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-k",
                original_query=q,
                ambiguity_result=amb,
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        assert len(res.dispatchable_plans) == 1
        assert res.dispatchable_plans[0].requirement_id == "R1"
        assert "placements" in res.dispatchable_plans[0].primary_folders
        assert res.requirement_plans[1].dispatchable_to_rag is False

    def test_case_l_multi_hop_dependency_query(self, sample_engine: FolderSelectionEngine):
        q = "Who teaches IT314 and what is their research area?"
        und = make_understanding(
            q,
            requirements=(
                InformationRequirement(id="R1", parent_question_id="Q1", query="Who teaches IT314?"),
                InformationRequirement(id="R2", parent_question_id="Q1", query="What is their research area?", depends_on=("R1",)),
            ),
        )
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-l",
                original_query=q,
                ambiguity_result=make_ambiguity_result(und),
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        assert res.overall_strategy == FolderScopeStrategy.DEPENDENCY_AWARE
        assert res.requirement_plans[1].deferred_plan is not None

    def test_case_m_filename_vs_metadata_mismatch_never_hard_excluded(self, sample_engine: FolderSelectionEngine):
        # CT437 file has Autumn2025 in filename but academic_year='2026-27' in metadata; asking for 2025-26 must NOT hard-exclude it
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-m",
                original_query="CT437 course policy for 2025-26 autumn",
                authorization_scope=AuthorizationScope(effective_role="student", allowed_roles=("public", "student")),
            )
        )
        assert "academics/course policies/autumn" in res.requirement_plans[0].primary_folders

    def test_case_n_multilingual_gujarati_query(self, sample_engine: FolderSelectionEngine):
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-n",
                original_query="DAU માં હોસ્ટેલ અને ફી વિશે માહિતી આપો",
                language_hint="gu",
                detected_scripts=frozenset({"latin", "gujarati"}),
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        prim = set(res.requirement_plans[0].primary_folders)
        assert prim.intersection({"student_services", "admissions", "admissions/undergraduate"})

    def test_case_o_multilingual_hindi_query(self, sample_engine: FolderSelectionEngine):
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-o",
                original_query="IT314 का सिलेबस क्या है?",
                language_hint="hi",
                detected_scripts=frozenset({"latin", "devanagari"}),
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        assert "academics/course policies/winter" in res.requirement_plans[0].primary_folders

    def test_case_p_ambiguous_entity_preserved_without_re_resolution(self, sample_engine: FolderSelectionEngine):
        q = "What courses does Prof. Patel teach?"
        und = make_understanding(
            q,
            requirements=(
                InformationRequirement(id="R1", parent_question_id="Q1", query=q, entity_refs=("E1",)),
            ),
            mentions=(
                EntityMention(
                    id="E1",
                    surface_form="Prof. Patel",
                    normalized_form="patel",
                    entity_type="FACULTY",
                    resolution_status=ResolutionStatus.AMBIGUOUS,
                    candidate_ids=("fac_1", "fac_2"),
                ),
            ),
        )
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-p",
                original_query=q,
                ambiguity_result=make_ambiguity_result(und, overall_decision=ResolutionDecision.PRESERVE_MULTIPLE),
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        p = res.requirement_plans[0]
        assert "Prof. Patel" in p.preserved_constraints["ambiguous_entity_mentions"]
        assert any(folder_matches_or_descendant(f, "faculty") for f in p.primary_folders)

    def test_case_q_academic_scope_programme_signal(self, sample_engine: FolderSelectionEngine):
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-q",
                original_query="What are my graduation credit requirements?",
                academic_scope=AcademicScopeSnapshot(programme_id="B.Tech ICT", admission_year=2023, server_verified=True),
                authorization_scope=AuthorizationScope(effective_role="student", allowed_roles=("public", "student")),
            )
        )
        assert "academics/academic_requirements" in res.requirement_plans[0].primary_folders
        assert "B.Tech ICT" in res.requirement_plans[0].preserved_constraints["programmes"]

    def test_case_r_transformation_only_no_retrieval_dispatch(self, sample_engine: FolderSelectionEngine):
        q = "Summarize that in 3 bullet points"
        und = make_understanding(
            q,
            requirements=(
                InformationRequirement(id="R1", parent_question_id="Q1", query=q, operation="TRANSFORM"),
            ),
        )
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-r",
                original_query=q,
                understanding_result=und,
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        assert len(res.dispatchable_plans) == 0
        assert res.requirement_plans[0].non_dispatch_reason == "transformation_only_no_retrieval"

    def test_case_s_degraded_unavailable_registry_safe_fallback(self):
        engine = FolderSelectionEngine(registry=AuthorizedFolderRegistry.unavailable(reason="corrupt_file"))
        res = engine.plan(
            build_folder_selection_input(
                request_id="case-s",
                original_query="What is the B.Tech ICT curriculum?",
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        assert res.degraded is True
        assert res.registry_health == RegistryHealthStatus.UNAVAILABLE
        assert res.overall_strategy == FolderScopeStrategy.BROAD_AUTHORIZED
        assert res.requirement_plans[0].boost_config.hard_restrict_to_folders is False

    def test_case_t_comparative_cross_folder_query(self, sample_engine: FolderSelectionEngine):
        res = sample_engine.plan(
            build_folder_selection_input(
                request_id="case-t",
                original_query="Compare B.Tech ICT graduation requirements with M.Tech ICT admissions eligibility",
                authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
            )
        )
        p = res.requirement_plans[0]
        assert p.strategy == FolderScopeStrategy.MULTI_FOLDER
        assert len(p.primary_folders) >= 2


# ── AuraChatGraph Integration Test ────────────────────────────────────────


class TestAuraChatGraphNode12Integration:
    def test_n_understand_attaches_folder_selection_and_handles_soft_failure(
        self, sample_engine: FolderSelectionEngine
    ):
        from pipeline.aura_chat_graph import AuraChatGraph
        from pipeline.understanding import QueryUnderstandingEngine

        graph_stub = AuraChatGraph.__new__(AuraChatGraph)
        graph_stub.understander = None
        graph_stub.semantic_engine = QueryUnderstandingEngine()
        graph_stub.ambiguity_engine = None
        graph_stub.folder_selection_engine = sample_engine
        graph_stub.pipeline = MagicMock()

        state = {
            "query": "What are the placement statistics at DAU?",
            "history": [],
            "handoff_turn_id": "turn-1",
        }
        out = AuraChatGraph._n_understand(graph_stub, state)
        assert out.get("folder_selection") is not None
        assert "placements" in out["folder_selection"].primary_folders_union

        # Soft-failure resilience: if folder_selection_engine raises, _n_understand still succeeds
        broken = MagicMock()
        broken.plan.side_effect = RuntimeError("simulated_node12_failure")
        graph_stub.folder_selection_engine = broken
        state2 = {"query": "What are the hostel fees?", "history": [], "handoff_turn_id": "turn-2"}
        out2 = AuraChatGraph._n_understand(graph_stub, state2)
        assert out2.get("questions")
        assert out2.get("result") is None
