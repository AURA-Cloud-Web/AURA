"""Central Node 11 Orchestrator: Risk-Aware Evidence-Grounded Ambiguity Resolution Engine (REARE).

Executes Stages 11.1-11.7 deterministically with 0 LLM calls on the default path.
Supports optional disabled-by-default single-call semantic adjudication via
InferenceRouter + model_call_budget when explicitly enabled in ResolutionBudget.
"""
from __future__ import annotations
from pipeline.performance.profiling import profiled

import asyncio
import logging
import time
from typing import Any

from pipeline.understanding.node10_entities.candidate_lookup import AuthorizedEntityIndex

from .candidate_resolution import apply_bounded_joint_resolution, assess_candidates
from .clarification import build_clarification_request
from .continuation import handle_pending_continuation
from .decision_policy import decide_single_ambiguity
from .dependency_status import compute_requirement_statuses
from .evidence import collect_authorized_evidence
from .inventory import build_ambiguity_inventory
from .materiality_risk import assess_materiality, assess_risk
from .reconciliation import reconcile_understanding
from .schemas import (
    AmbiguityResolutionInput,
    AmbiguityResolutionResult,
    ClarificationStatus,
    ContinuationAction,
    PatchOperation,
    RequirementStatus,
    ResolutionDecision,
    ResolutionDiagnostics,
    ResolutionPatch,
    ResolutionRecord,
)
from .state_store import PendingClarificationStore

logger = logging.getLogger(__name__)


class AmbiguityResolutionEngine:
    """Deterministic-first, risk-aware, evidence-grounded ambiguity resolution engine."""

    def __init__(
        self,
        *,
        entity_index: AuthorizedEntityIndex | None = None,
        clarification_store: PendingClarificationStore | None = None,
    ):
        self.entity_index = entity_index
        self.clarification_store = clarification_store or PendingClarificationStore()

    @profiled("ambiguity_resolution")
    def resolve(self, inp: AmbiguityResolutionInput) -> AmbiguityResolutionResult:
        """Run full Stages 11.1-11.7 synchronously (0 LLM calls on default path)."""
        t_start = time.perf_counter()
        stage_timings: dict[str, float] = {}
        notes: list[str] = []

        # ── Stage 11.7b Pre-check: Stateful Continuation of Active Clarification ──
        t0 = time.perf_counter()
        cont = handle_pending_continuation(inp, self.clarification_store)
        stage_timings["continuation_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)

        if cont.matched_pending:
            return self._finalize_continuation(inp, cont, t_start, stage_timings)

        # ── Stage 11.1 & 11.2: Ambiguity Inventory & Domain Classification ──
        t0 = time.perf_counter()
        inventory = build_ambiguity_inventory(inp)
        stage_timings["inventory_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)

        # Fast-path: no ambiguities detected -> PROCEED_UNCHANGED (zero lookups, zero mutations)
        if not inventory:
            req_resolutions, overall, delegated_domain, reasons = compute_requirement_statuses(
                inp, inp.understanding, ()
            )
            elapsed = round((time.perf_counter() - t_start) * 1000.0, 3)
            ready_ids = tuple(
                r.requirement_id for r in req_resolutions
                if r.status in {
                    RequirementStatus.READY,
                    RequirementStatus.READY_WITH_ASSUMPTION,
                    RequirementStatus.READY_WITH_ALTERNATIVES,
                    RequirementStatus.DEFERRED_TO_RETRIEVAL,
                }
            )
            return AmbiguityResolutionResult(
                request_id=inp.request_id,
                overall_decision=overall,
                original_understanding=inp.understanding,
                reconciled_understanding=inp.understanding.model_copy(deep=True),
                resolutions=(),
                requirement_resolutions=req_resolutions,
                patches=(),
                assumptions=(),
                clarification=None,
                pending_clarification=None,
                continuation=cont if cont.action != ContinuationAction.NONE else None,
                delegated_domain=delegated_domain,
                ready_requirement_ids=ready_ids,
                blocked_requirement_ids=(),
                reason_codes=reasons,
                diagnostics=ResolutionDiagnostics(
                    request_id=inp.request_id,
                    ambiguities_found=0,
                    llm_calls=0,
                    latency_ms=elapsed,
                    stage_timings_ms=stage_timings,
                    continuation_action=cont.action.value,
                    notes=("fast_path_no_ambiguities",),
                ),
            )

        # ── Stage 11.3: Bounded Authorized Evidence Collection ──
        t0 = time.perf_counter()
        remaining_total = inp.budget.max_total_candidates
        bundles = {}
        total_lookups = 0
        total_candidates = 0
        any_truncated = False

        for amb in inventory:
            bundle = collect_authorized_evidence(
                amb,
                inp,
                entity_index=self.entity_index,
                remaining_total_budget=remaining_total,
            )
            bundles[amb.ambiguity_id] = bundle
            total_lookups += bundle.lookups_performed
            total_candidates += len(bundle.candidates)
            remaining_total = max(0, remaining_total - len(bundle.candidates))
            if bundle.truncated:
                any_truncated = True
        stage_timings["evidence_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)

        # ── Stage 11.4: Hard Filtering, Ranking, Coverage & Bounded Joint Resolution ──
        t0 = time.perf_counter()
        assessments = {
            amb.ambiguity_id: assess_candidates(amb, bundles[amb.ambiguity_id], inp)
            for amb in inventory
        }
        assessments = apply_bounded_joint_resolution(inventory, assessments, inp)
        stage_timings["ranking_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)

        # ── Stage 11.5 & 11.6: Materiality, Risk & 10-Step Decision Policy ──
        t0 = time.perf_counter()
        records: list[ResolutionRecord] = []
        for amb in inventory:
            ass = assessments[amb.ambiguity_id]
            mat = assess_materiality(amb, ass, inp)
            risk = assess_risk(amb, mat, inp)
            rec = decide_single_ambiguity(amb, ass, mat, risk, inp)
            records.append(rec)
        resolutions = tuple(records)
        stage_timings["policy_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)

        # ── Reconciliation (Immutable Patches) ──
        t0 = time.perf_counter()
        all_patches = tuple(p for r in resolutions for p in r.patches)
        all_assumptions = tuple(r.assumption for r in resolutions if r.assumption is not None)
        reconciled, rec_diag = reconcile_understanding(inp.understanding, all_patches)
        notes.extend(rec_diag)
        stage_timings["reconciliation_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)

        # ── DAG Dependency Status & Overall Decision ──
        t0 = time.perf_counter()
        req_resolutions, overall, delegated_domain, reasons = compute_requirement_statuses(
            inp, reconciled, resolutions
        )
        stage_timings["dependency_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)

        # ── Stage 11.7a & 11.7b: Clarification Generation & Pending State Persistence ──
        t0 = time.perf_counter()
        blocking_recs = tuple(
            r for r in resolutions if r.decision == ResolutionDecision.ASK_CLARIFICATION
        )
        clarification_req = None
        pending_record = None
        if blocking_recs and overall in (
            ResolutionDecision.ASK_CLARIFICATION,
            ResolutionDecision.PARTIAL_CONTINUE,
        ):
            clarification_req = build_clarification_request(blocking_recs, inp)
            uid = inp.authorization_scope.user_id
            tid = inp.authorization_scope.thread_id
            if clarification_req is not None and uid and tid:
                pending_record = self.clarification_store.create(
                    user_id=uid,
                    thread_id=tid,
                    request_id=inp.request_id,
                    original_query=inp.original_query,
                    clarification_request=clarification_req,
                    allowed_roles=inp.authorization_scope.allowed_roles,
                    effective_role=inp.authorization_scope.effective_role,
                    understanding_snapshot={
                        "original_query": inp.original_query,
                        "standalone_query": inp.understanding.rewrite.standalone_query,
                        "ambiguity_mentions": [r.ambiguity.mention for r in blocking_recs],
                    },
                    ttl_seconds=inp.budget.clarification_ttl_seconds,
                )
        stage_timings["clarification_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)

        ready_states = {
            RequirementStatus.READY,
            RequirementStatus.READY_WITH_ASSUMPTION,
            RequirementStatus.READY_WITH_ALTERNATIVES,
            RequirementStatus.DEFERRED_TO_RETRIEVAL,
        }
        blocked_states = {
            RequirementStatus.BLOCKED_BY_AMBIGUITY,
            RequirementStatus.BLOCKED_BY_DEPENDENCY,
            RequirementStatus.UPSTREAM_BLOCKED,
        }
        ready_ids = tuple(r.requirement_id for r in req_resolutions if r.status in ready_states)
        blocked_ids = tuple(r.requirement_id for r in req_resolutions if r.status in blocked_states)

        elapsed = round((time.perf_counter() - t_start) * 1000.0, 3)
        diagnostics = ResolutionDiagnostics(
            request_id=inp.request_id,
            ambiguities_found=len(resolutions),
            ambiguities_auto_resolved=sum(1 for r in resolutions if r.decision == ResolutionDecision.AUTO_RESOLVE),
            ambiguities_assumed=sum(1 for r in resolutions if r.decision == ResolutionDecision.ASSUME_WITH_DISCLOSURE),
            ambiguities_preserved_multiple=sum(1 for r in resolutions if r.decision == ResolutionDecision.PRESERVE_MULTIPLE),
            ambiguities_deferred=sum(1 for r in resolutions if r.decision == ResolutionDecision.DEFER_TO_RETRIEVAL),
            ambiguities_clarification_needed=len(blocking_recs),
            ambiguities_delegated=sum(1 for r in resolutions if r.decision == ResolutionDecision.DELEGATE_DOMAIN),
            total_lookups=total_lookups,
            total_candidates_inspected=total_candidates,
            candidate_budget_truncated=any_truncated,
            llm_calls=0,
            latency_ms=elapsed,
            stage_timings_ms=stage_timings,
            continuation_action=cont.action.value,
            notes=tuple(notes),
        )

        return AmbiguityResolutionResult(
            request_id=inp.request_id,
            overall_decision=overall,
            original_understanding=inp.understanding,
            reconciled_understanding=reconciled,
            resolutions=resolutions,
            requirement_resolutions=req_resolutions,
            patches=all_patches,
            assumptions=all_assumptions,
            clarification=clarification_req,
            pending_clarification=pending_record,
            continuation=cont if cont.action != ContinuationAction.NONE else None,
            delegated_domain=delegated_domain,
            ready_requirement_ids=ready_ids,
            blocked_requirement_ids=blocked_ids,
            reason_codes=reasons,
            diagnostics=diagnostics,
        )

    async def aresolve(self, inp: AmbiguityResolutionInput) -> AmbiguityResolutionResult:
        """Async wrapper executing deterministic Node 11 resolution off the event loop."""
        return await asyncio.to_thread(self.resolve, inp)

    def _finalize_continuation(
        self,
        inp: AmbiguityResolutionInput,
        cont: Any,
        t_start: float,
        stage_timings: dict[str, float],
    ) -> AmbiguityResolutionResult:
        """Convert a matched PendingClarification continuation into a full AmbiguityResolutionResult."""
        pending = cont.updated_pending
        orig_query = pending.original_query if pending is not None else inp.original_query
        mentions = (pending.understanding_snapshot or {}).get("ambiguity_mentions", []) if pending else []
        prev_mention = mentions[0] if mentions else inp.original_query

        patches: list[ResolutionPatch] = []
        if cont.action == ContinuationAction.RESOLVED_SINGLE:
            chosen_label = cont.selected_options[0].label if cont.selected_options else (cont.free_text_value or "")
            chosen_cid = cont.selected_options[0].canonical_id if cont.selected_options else None
            patches.append(
                ResolutionPatch(
                    patch_id=f"PATCH_CONT_{cont.clarification_id or '1'}",
                    ambiguity_id=pending.ambiguity_ids[0] if (pending and pending.ambiguity_ids) else "AMB_CONT",
                    operation=PatchOperation.SELECT_CANDIDATE,
                    target_kind="requirement",
                    target_id="R1",
                    parent_question_id="Q1",
                    subquery_ids=("R1",),
                    previous_value=prev_mention,
                    resolved_value=chosen_label,
                    resolved_canonical_id=chosen_cid,
                    rationale=f"User selected '{chosen_label}' in clarification continuation.",
                )
            )
            base_und = inp.understanding.model_copy(
                update={
                    "rewrite": inp.understanding.rewrite.model_copy(
                        update={"standalone_query": orig_query}
                    )
                }
            )
            reconciled, _ = reconcile_understanding(base_und, tuple(patches))
            overall = ResolutionDecision.AUTO_RESOLVE
            clar_req = None
            ready_ids = tuple(r.id for r in reconciled.decomposition.requirements) or ("R1",)
            blocked_ids: tuple[str, ...] = ()

        elif cont.action == ContinuationAction.RESOLVED_MULTIPLE:
            labels = tuple(o.label for o in cont.selected_options)
            cids = tuple(o.canonical_id or o.label for o in cont.selected_options)
            patches.append(
                ResolutionPatch(
                    patch_id=f"PATCH_CONT_{cont.clarification_id or '1'}",
                    ambiguity_id=pending.ambiguity_ids[0] if (pending and pending.ambiguity_ids) else "AMB_CONT",
                    operation=PatchOperation.PRESERVE_CANDIDATES,
                    target_kind="requirement",
                    target_id="R1",
                    parent_question_id="Q1",
                    subquery_ids=("R1",),
                    previous_value=prev_mention,
                    resolved_value=", ".join(labels),
                    preserved_candidates=cids,
                    rationale=f"User selected multiple options: {', '.join(labels)}.",
                )
            )
            base_und = inp.understanding.model_copy(
                update={
                    "rewrite": inp.understanding.rewrite.model_copy(
                        update={"standalone_query": f"{orig_query} ({', '.join(labels)})"}
                    )
                }
            )
            reconciled = base_und
            overall = ResolutionDecision.PRESERVE_MULTIPLE
            clar_req = None
            ready_ids = tuple(r.id for r in reconciled.decomposition.requirements) or ("R1",)
            blocked_ids = ()

        elif cont.action == ContinuationAction.CORRECTION_RE_EVALUATE:
            corr = cont.free_text_value or inp.original_query
            patches.append(
                ResolutionPatch(
                    patch_id=f"PATCH_CORR_{cont.clarification_id or '1'}",
                    ambiguity_id=pending.ambiguity_ids[0] if (pending and pending.ambiguity_ids) else "AMB_CONT",
                    operation=PatchOperation.SELECT_CANDIDATE,
                    target_kind="requirement",
                    target_id="R1",
                    parent_question_id="Q1",
                    subquery_ids=("R1",),
                    previous_value=prev_mention,
                    resolved_value=corr,
                    rationale=f"User supplied correction '{corr}'.",
                )
            )
            base_und = inp.understanding.model_copy(
                update={
                    "rewrite": inp.understanding.rewrite.model_copy(
                        update={"standalone_query": orig_query}
                    )
                }
            )
            reconciled, _ = reconcile_understanding(base_und, tuple(patches))
            overall = ResolutionDecision.AUTO_RESOLVE
            clar_req = None
            ready_ids = tuple(r.id for r in reconciled.decomposition.requirements) or ("R1",)
            blocked_ids = ()

        else:
            # CANCELLED, EXPIRED, INVALIDATED_AUTH, NEITHER_RECLARIFY, UNRECOGNIZED_REPLY, ATTEMPT_LIMIT_REACHED
            reconciled = inp.understanding.model_copy(deep=True)
            overall = ResolutionDecision.ASK_CLARIFICATION
            clar_req = (
                pending.clarification_request.model_copy(
                    update={"question": cont.user_message or pending.clarification_request.question}
                )
                if pending is not None
                else None
            )
            ready_ids = ()
            blocked_ids = ("R1",)

        if patches and ready_ids:
            # A selection is a reply to the pending question, not a standalone search.
            merged = reconciled.rewrite.standalone_query
            decomposition = reconciled.decomposition
            if decomposition.requirements:
                req = decomposition.requirements[0].model_copy(update={"query": merged})
                ready_ids = (req.id,)
                reconciled = reconciled.model_copy(update={
                    "decomposition": decomposition.model_copy(update={"requirements": (req,)})
                })
        elapsed = round((time.perf_counter() - t_start) * 1000.0, 3)
        return AmbiguityResolutionResult(
            request_id=inp.request_id,
            overall_decision=overall,
            original_understanding=inp.understanding,
            reconciled_understanding=reconciled,
            resolutions=(),
            requirement_resolutions=(),
            patches=tuple(patches),
            assumptions=(),
            clarification=clar_req,
            pending_clarification=pending if (pending and pending.status == ClarificationStatus.PENDING) else None,
            continuation=cont,
            ready_requirement_ids=ready_ids,
            blocked_requirement_ids=blocked_ids,
            reason_codes=cont.reason_codes,
            diagnostics=ResolutionDiagnostics(
                request_id=inp.request_id,
                llm_calls=0,
                latency_ms=elapsed,
                stage_timings_ms=stage_timings,
                continuation_action=cont.action.value,
                notes=(f"continuation:{cont.action.value}",),
            ),
        )
