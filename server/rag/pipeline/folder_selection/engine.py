"""AURA Node 12: Adaptive Hierarchical Retrieval Scope Planner (AHRSP) Engine.

Orchestrates Stages 12.1 -> 12.7 deterministically with 0 generative LLM calls by default.
Provides both synchronous `plan()` and asynchronous `aplan()` entrypoints.
"""
from __future__ import annotations

from pipeline.performance.profiling import profiled

import time
from typing import Any

from .candidate_generator import EmbedFn, generate_folder_candidates
from .config import FolderSelectionConfig
from .coverage_optimizer import deduplicate_retrieval_groups, optimize_requirement_coverage
from .folder_ranker import rank_folder_candidates, resolve_restrictions_against_view
from .registry import AuthorizedFolderRegistry
from .retrieval_adapter import summarize_overall_strategy, top_level_categories_for_folders
from .schemas import (
    EnumerationPolicy,
    ExpansionPolicy,
    FolderScopeStrategy,
    FolderSelectionDiagnostics,
    FolderSelectionInput,
    FolderSelectionResult,
    PlanningCoverageStatus,
    RegistryHealthStatus,
    RequirementFolderPlan,
    SoftBoostConfig,
)
from .scope_policy import select_scope_policy
from .upstream_adapter import adapt_requirements


class FolderSelectionEngine:
    """Production-grade deterministic-first Adaptive Hierarchical Retrieval Scope Planner."""

    def __init__(
        self,
        *,
        registry: AuthorizedFolderRegistry | None = None,
        entity_index: Any = None,
        config: FolderSelectionConfig | None = None,
        embed_fn: EmbedFn | None = None,
    ) -> None:
        self.registry = registry if registry is not None else AuthorizedFolderRegistry.from_vector_store()
        self.entity_index = entity_index
        self.config = config if config is not None else FolderSelectionConfig()
        self.embed_fn = embed_fn

    @profiled("folder_selection")
    def plan(self, fs_input: FolderSelectionInput) -> FolderSelectionResult:
        """Run Stages 12.1 -> 12.7 synchronously and return a validated FolderSelectionResult."""
        t0 = time.perf_counter()
        stage_timings: dict[str, float] = {}
        notes: list[str] = []
        reason_codes: list[str] = []
        total_embedding_calls = 0

        # ── Stage 12.1: Requirement Adapter ──────────────────────────────
        s1_t0 = time.perf_counter()
        requirements = adapt_requirements(fs_input)
        stage_timings["stage_12_1_adapt"] = round((time.perf_counter() - s1_t0) * 1000.0, 3)

        # ── Stage 12.2: Authorized Hierarchical Folder View ──────────────
        s2_t0 = time.perf_counter()
        auth = fs_input.authorization_scope
        view = self.registry.get_authorized_view(
            effective_role=auth.effective_role,
            allowed_roles=auth.allowed_roles,
        )
        stage_timings["stage_12_2_registry_view"] = round((time.perf_counter() - s2_t0) * 1000.0, 3)

        degraded = view.health != RegistryHealthStatus.HEALTHY or bool(
            "fail_closed_missing_authorization" in view.notes
        )
        if view.notes:
            notes.extend(view.notes)
        if "fail_closed_missing_authorization" in view.notes:
            reason_codes.append("FAIL_CLOSED_MISSING_AUTHORIZATION")
        elif view.health == RegistryHealthStatus.UNAVAILABLE:
            reason_codes.append("REGISTRY_UNAVAILABLE_BROAD_FALLBACK")

        # ── Stages 12.3 -> 12.6 per requirement ──────────────────────────
        plans: list[RequirementFolderPlan] = []
        t_cand = 0.0
        t_rank = 0.0
        t_cov = 0.0
        t_pol = 0.0

        auth_missing = "fail_closed_missing_authorization" in view.notes

        for req in requirements:
            if not req.is_dispatchable_to_rag or auth_missing:
                block_reason = (
                    "fail_closed_missing_authorization"
                    if auth_missing
                    else (req.non_dispatch_reason or "non_dispatchable")
                )
                plans.append(
                    RequirementFolderPlan(
                        requirement_id=req.requirement_id,
                        parent_question_id=req.parent_question_id,
                        original_query=req.original_query,
                        resolved_query=req.resolved_query,
                        dispatchable_to_rag=False,
                        non_dispatch_reason=block_reason,
                        delegated_domain=req.delegated_domain,
                        strategy=FolderScopeStrategy.BROAD_AUTHORIZED,
                        coverage_status=PlanningCoverageStatus.BLOCKED,
                        boost_config=SoftBoostConfig(
                            primary_boost=1.0,
                            secondary_boost=1.0,
                            global_retention_ratio=0.0,
                            min_global_candidates=0,
                            hard_restrict_to_folders=True,
                        ),
                        enumeration_policy=EnumerationPolicy(),
                        expansion_policy=ExpansionPolicy(enabled=False, max_rounds=0),
                        assumptions=req.assumptions,
                        reason_codes=(*req.reason_codes, block_reason),
                    )
                )
                continue

            # Resolve user source restrictions against authorized view
            resolved_restrictions = resolve_restrictions_against_view(req.source_restrictions, view)

            # Stage 12.3: Hybrid 5-signal candidate generation
            c_t0 = time.perf_counter()
            candidate_signals, emb_calls = generate_folder_candidates(
                req,
                view,
                self.registry,
                self.config,
                entity_index=self.entity_index,
                embed_fn=self.embed_fn,
            )
            total_embedding_calls += emb_calls
            t_cand += (time.perf_counter() - c_t0) * 1000.0

            # Stage 12.4: Multi-signal ranking
            r_t0 = time.perf_counter()
            ranked_candidates, excluded_folders = rank_folder_candidates(
                req,
                candidate_signals,
                view,
                self.config,
                resolved_restrictions,
            )
            t_rank += (time.perf_counter() - r_t0) * 1000.0

            # Stage 12.5: Requirement coverage optimization
            v_t0 = time.perf_counter()
            coverage = optimize_requirement_coverage(req, ranked_candidates, self.config)
            t_cov += (time.perf_counter() - v_t0) * 1000.0

            # Stage 12.6: Adaptive scope policy
            p_t0 = time.perf_counter()
            (
                strategy,
                primary_folders,
                secondary_folders,
                boost_cfg,
                enum_pol,
                exp_pol,
                def_plan,
                pol_reasons,
            ) = select_scope_policy(
                req=req,
                coverage=coverage,
                ranked_candidates=ranked_candidates,
                view=view,
                resolved_restrictions=resolved_restrictions,
                config=self.config,
                entity_index=self.entity_index,
            )
            t_pol += (time.perf_counter() - p_t0) * 1000.0

            preserved_constraints = {
                "academic_years": req.academic_years,
                "admission_batches": req.admission_batches,
                "semesters": req.semesters,
                "programmes": req.programmes,
                "course_codes": req.course_codes,
                "exclusions": req.exclusions,
                "negated": req.negated,
                "protected_spans": tuple(s.text for s in req.protected_spans),
                "preserved_candidate_ids": req.preserved_candidate_ids,
                "ambiguous_entity_mentions": req.ambiguous_entity_mentions,
            }

            plans.append(
                RequirementFolderPlan(
                    requirement_id=req.requirement_id,
                    parent_question_id=req.parent_question_id,
                    original_query=req.original_query,
                    resolved_query=req.resolved_query,
                    dispatchable_to_rag=True,
                    strategy=strategy,
                    coverage_status=coverage.status,
                    primary_folders=primary_folders,
                    secondary_folders=secondary_folders,
                    excluded_folders=excluded_folders,
                    top_level_folders=top_level_categories_for_folders(primary_folders),
                    boost_config=boost_cfg,
                    enumeration_policy=enum_pol,
                    expansion_policy=exp_pol,
                    deferred_plan=def_plan,
                    source_restrictions=resolved_restrictions,
                    ranked_candidates=ranked_candidates[:10],
                    coverage=coverage,
                    preserved_constraints=preserved_constraints,
                    assumptions=req.assumptions,
                    reason_codes=tuple(dict.fromkeys((*req.reason_codes, *pol_reasons))),
                )
            )

        stage_timings["stage_12_3_candidates"] = round(t_cand, 3)
        stage_timings["stage_12_4_ranking"] = round(t_rank, 3)
        stage_timings["stage_12_5_coverage"] = round(t_cov, 3)
        stage_timings["stage_12_6_policy"] = round(t_pol, 3)

        # ── Stage 12.7: Final Plan Assembly & Deduplication ──────────────
        s7_t0 = time.perf_counter()
        plans_tuple = tuple(plans)
        dedup_groups = deduplicate_retrieval_groups(plans_tuple)
        overall_strategy = summarize_overall_strategy(plans_tuple)
        stage_timings["stage_12_7_assembly"] = round((time.perf_counter() - s7_t0) * 1000.0, 3)

        total_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        dispatchable_count = sum(1 for p in plans_tuple if p.dispatchable_to_rag)
        blocked_count = sum(1 for p in plans_tuple if p.coverage_status == PlanningCoverageStatus.BLOCKED)
        deferred_count = sum(1 for p in plans_tuple if p.coverage_status == PlanningCoverageStatus.DEFERRED)

        diagnostics = FolderSelectionDiagnostics(
            request_id=fs_input.request_id,
            registry_version=view.registry_version,
            registry_health=view.health,
            authorized_folder_count=len(view.folders),
            requirements_total=len(plans_tuple),
            requirements_dispatchable=dispatchable_count,
            requirements_blocked=blocked_count,
            requirements_deferred=deferred_count,
            deduplicated_group_count=len(dedup_groups),
            llm_calls=0,
            embedding_calls=total_embedding_calls,
            latency_ms=total_ms,
            stage_timings_ms=stage_timings,
            notes=tuple(notes),
        )

        return FolderSelectionResult(
            request_id=fs_input.request_id,
            effective_role=view.effective_role,
            allowed_roles=view.allowed_roles,
            registry_version=view.registry_version,
            registry_health=view.health,
            requirement_plans=plans_tuple,
            deduplicated_groups=dedup_groups,
            overall_strategy=overall_strategy,
            degraded=degraded,
            reason_codes=tuple(dict.fromkeys(reason_codes)),
            diagnostics=diagnostics,
        )

    async def aplan(self, fs_input: FolderSelectionInput) -> FolderSelectionResult:
        """Async wrapper around deterministic plan()."""
        return self.plan(fs_input)
