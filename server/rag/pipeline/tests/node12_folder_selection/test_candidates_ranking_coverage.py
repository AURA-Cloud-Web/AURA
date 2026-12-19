"""Stages 12.3-12.5 tests: 5-signal candidate generation, multi-signal ranking, and coverage optimization."""
from __future__ import annotations

from pipeline.folder_selection import (
    AuthorizedFolderRegistry,
    FolderSelectionConfig,
    FolderSelectionEngine,
    PlanningCoverageStatus,
    SignalKind,
    SignalSupportState,
    build_folder_selection_input,
)
from pipeline.understanding.semantic_schemas import (
    AuthorizationScope,
    InformationRequirement,
)

from .conftest import make_ambiguity_result, make_understanding


class TestHybridCandidateGenerationAndRanking:
    def test_five_signals_union_and_semantic_unavailable_normalization(
        self, sample_engine: FolderSelectionEngine
    ):
        fs_input = build_folder_selection_input(
            request_id="req-sig",
            original_query="What is the grading policy for CT437 in autumn?",
            authorization_scope=AuthorizationScope(
                effective_role="student", allowed_roles=("public", "student")
            ),
        )
        res = sample_engine.plan(fs_input)
        plan = res.requirement_plans[0]
        assert "academics/course policies/autumn" in plan.primary_folders
        top = plan.ranked_candidates[0]
        assert top.folder_id == "academics/course policies/autumn"
        assert top.signals[SignalKind.ATTRIBUTE].state == SignalSupportState.SUPPORTED
        assert top.signals[SignalKind.ENTITY].state == SignalSupportState.SUPPORTED
        assert top.signals[SignalKind.SEMANTIC].state == SignalSupportState.UNAVAILABLE
        # Semantic weight (0.10) must be excluded from available_signal_weight denominator
        assert top.available_signal_weight == 0.90
        assert res.diagnostics.llm_calls == 0
        assert res.diagnostics.embedding_calls == 0

    def test_optional_semantic_embedding_signal_when_enabled(
        self, sample_registry: AuthorizedFolderRegistry
    ):
        def fake_embed(texts):
            # Give highest cosine similarity to the 'placements' folder text
            vecs = []
            for idx, t in enumerate(texts):
                if idx == 0 or "placements" in t.lower():
                    vecs.append([1.0, 0.0])
                else:
                    vecs.append([0.0, 1.0])
            return vecs

        engine = FolderSelectionEngine(
            registry=sample_registry,
            config=FolderSelectionConfig(enable_semantic_embeddings=True),
            embed_fn=fake_embed,
        )
        fs_input = build_folder_selection_input(
            request_id="req-emb",
            original_query="Tell me about campus career outcomes",
            authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
        )
        res = engine.plan(fs_input)
        assert res.diagnostics.embedding_calls == 1
        assert "placements" in res.requirement_plans[0].primary_folders
        top = res.requirement_plans[0].ranked_candidates[0]
        assert top.signals[SignalKind.SEMANTIC].state == SignalSupportState.SUPPORTED

    def test_folder_size_bias_control_prevents_mega_folder_dominance(
        self, sample_engine: FolderSelectionEngine
    ):
        # 'administration' has 30 chunks containing word 'Policy', whereas 'policies' has 1 public chunk
        fs_input = build_folder_selection_input(
            request_id="req-bias",
            original_query="What is the student attendance policy?",
            authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
        )
        res = sample_engine.plan(fs_input)
        top = res.requirement_plans[0].ranked_candidates[0]
        assert top.folder_id == "policies"
        admin_cand = next((c for c in res.requirement_plans[0].ranked_candidates if c.folder_id == "administration"), None)
        if admin_cand is not None:
            assert admin_cand.size_bias_factor < 1.0
            assert top.final_score > admin_cand.final_score

    def test_relationship_signal_bounded_depth_and_cooccurrence(
        self, sample_engine: FolderSelectionEngine
    ):
        # Prof. Hemant Patil co-occurs in faculty/regular, research, and academics/course policies/autumn
        fs_input = build_folder_selection_input(
            request_id="req-rel",
            original_query="Tell me about Prof. Hemant Patil",
            authorization_scope=AuthorizationScope(
                effective_role="student", allowed_roles=("public", "student")
            ),
        )
        res = sample_engine.plan(fs_input)
        cands_by_id = {c.folder_id: c for c in res.requirement_plans[0].ranked_candidates}
        assert "faculty/regular" in cands_by_id
        # Relationship signal hop depth never exceeds 2
        for c in res.requirement_plans[0].ranked_candidates:
            rel_sig = c.signals.get(SignalKind.RELATIONSHIP)
            if rel_sig and rel_sig.state == SignalSupportState.SUPPORTED:
                assert 1 <= rel_sig.hop_depth <= 2

    def test_deduplicated_retrieval_groups_preserve_per_requirement_attribution(
        self, sample_engine: FolderSelectionEngine
    ):
        q = "What is the attendance policy and what are the medical leave rules?"
        und = make_understanding(
            q,
            requirements=(
                InformationRequirement(id="R1", parent_question_id="Q1", query="What is the attendance policy?"),
                InformationRequirement(id="R2", parent_question_id="Q2", query="What are the medical leave rules?"),
            ),
        )
        amb = make_ambiguity_result(und)
        fs_input = build_folder_selection_input(
            request_id="req-dedup",
            original_query=q,
            ambiguity_result=amb,
            authorization_scope=AuthorizationScope(effective_role="public", allowed_roles=("public",)),
        )
        res = sample_engine.plan(fs_input)
        assert len(res.requirement_plans) == 2
        # Both map to identical folder scope -> collapsed into 1 deduplicated retrieval group with both IDs
        assert len(res.deduplicated_groups) == 1
        assert res.deduplicated_groups[0].requirement_ids == ("R1", "R2")
        assert all(p.coverage_status in (PlanningCoverageStatus.SUPPORTED, PlanningCoverageStatus.PARTIALLY_SUPPORTED) for p in res.requirement_plans)
