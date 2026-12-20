"""Central Orchestration Engine for AURA Nodes 7-10 Unified Semantic Query Understanding."""
from __future__ import annotations

import logging
import time

from .fast_path import DeterministicFastPath
from .node7_followup import FollowupDetector
from .node8_rewriting import StandaloneRewriter
from .node9_decomposition import QueryDecomposer, compute_dependency_depth
from .node10_entities import AuthorizedEntityIndex, EntityExtractor
from .schemas import (
    EvidenceRef,
    FollowUpType,
    ResolvedQuestion,
)
from .schemas import (
    UnderstandingResult as LegacyUnderstandingResult,
)
from .schemas import (
    UnderstandingStatus as LegacyUnderstandingStatus,
)
from .semantic_analyzer import SemanticAnalyzer
from .semantic_schemas import (
    AmbiguityRecord,
    ContextRelation,
    ConversationOperation,
    DecompositionLimits,
    FailureCode,
    FailureRecord,
    ProcessingMode,
    ProvenanceRecord,
    ResolutionStatus,
    RewriteStatus,
    SemanticUnderstandingResult,
    SemanticUnderstandingStatus,
    UnderstandingDiagnostics,
    UnderstandingInput,
)
from .signals import analyze_signals

logger = logging.getLogger(__name__)


class QueryUnderstandingEngine:
    """Hybrid neuro-symbolic orchestrator for Nodes 7-10.

    Processing flow:
      UnderstandingInput -> Deterministic Signal Extraction ->
      FastPath (0 LLM calls) | SemanticAnalyzer (1 LLM call) ->
      Node 7 (Follow-up) -> Node 8 (Rewriting) -> Node 9 (Decomposition) ->
      Node 10 (Entity Extraction) -> Local Structural Checks -> SemanticUnderstandingResult
    """

    def __init__(
        self,
        *,
        entity_index: AuthorizedEntityIndex | None = None,
        semantic_analyzer: SemanticAnalyzer | None = None,
        fast_path: DeterministicFastPath | None = None,
        decomposition_limits: DecompositionLimits | None = None,
        model: str | None = None,
    ):
        self.fast_path = fast_path or DeterministicFastPath()
        self.semantic_analyzer = semantic_analyzer or SemanticAnalyzer(model=model)
        self.node7 = FollowupDetector()
        self.node8 = StandaloneRewriter()
        self.node9 = QueryDecomposer(limits=decomposition_limits)
        self.node10 = EntityExtractor(index=entity_index)

    def understand(self, request: UnderstandingInput) -> SemanticUnderstandingResult:
        t0 = time.perf_counter()
        signals = analyze_signals(request)

        if self.fast_path.is_eligible(request, signals):
            mode = ProcessingMode.DETERMINISTIC
            proposal = self.fast_path.build(request, signals)
        else:
            mode = ProcessingMode.SEMANTIC
            proposal = self.semantic_analyzer.analyze(request, signals)

        # Execute the 4 logical nodes (none of them invoke the LLM independently)
        followup = self.node7.process(request, signals, proposal)
        rewrite = self.node8.process(request, signals, followup, proposal)
        decomposition = self.node9.process(request, signals, rewrite, proposal)
        extraction, lookup_ms = self.node10.process(request, signals, rewrite, decomposition, proposal)

        # Aggregate ambiguities from all stages for Node 11 handoff
        ambiguities: list[AmbiguityRecord] = list(followup.uncertainties)
        for ref in rewrite.unresolved_references:
            ambiguities.append(
                AmbiguityRecord(
                    ambiguity_id=f"amb_n8_{ref.reference_id}",
                    stage="node8_rewriting",
                    kind=ref.reference_kind if ref.status == ResolutionStatus.AMBIGUOUS else "unresolved_reference",
                    mention=ref.mention,
                    candidates=ref.candidate_ids,
                    parent_question_id=ref.parent_question_id,
                    reason=f"Reference status={ref.status.value}",
                )
            )
        for ment in extraction.mentions:
            if ment.resolution_status == ResolutionStatus.AMBIGUOUS:
                ambiguities.append(
                    AmbiguityRecord(
                        ambiguity_id=f"amb_n10_{ment.id}",
                        stage="node10_entities",
                        kind="entity_abbreviation" if len(ment.surface_form) <= 5 else "entity_ambiguity",
                        mention=ment.surface_form,
                        candidates=ment.candidate_ids,
                        parent_question_id=ment.parent_question_refs[0] if ment.parent_question_refs else None,
                        subquery_id=ment.subquery_refs[0] if ment.subquery_refs else None,
                        reason="Multiple authorized candidates or approximate match requires Node 11 resolution.",
                    )
                )
            elif ment.offering_ambiguous:
                ambiguities.append(
                    AmbiguityRecord(
                        ambiguity_id=f"amb_n10_offering_{ment.id}",
                        stage="node10_entities",
                        kind="course_offering",
                        mention=ment.surface_form,
                        candidates=tuple(c for c in ment.candidate_ids if ":" in c),
                        parent_question_id=ment.parent_question_refs[0] if ment.parent_question_refs else None,
                        subquery_id=ment.subquery_refs[0] if ment.subquery_refs else None,
                        reason="Multiple course offerings/instructors exist for this course code.",
                    )
                )

        # Determine unified failure & status
        failure: FailureRecord | None = proposal.failure
        if failure is None and not decomposition.structural_valid:
            failure = FailureRecord(
                code=FailureCode.UNSUPPORTED_SEMANTIC_STRUCTURE,
                stage="node9_decomposition",
                message="; ".join(decomposition.diagnostics) or "Invalid dependency graph.",
                recoverable=False,
            )

        if failure is not None:
            status = SemanticUnderstandingStatus.FAILED
        elif rewrite.status == RewriteStatus.TRANSFORMATION_ONLY:
            status = SemanticUnderstandingStatus.TRANSFORMATION_ONLY
        elif (
            rewrite.status == RewriteStatus.PARTIAL
            or decomposition.incomplete_due_to_limits
            or followup.context_relation == ContextRelation.UNKNOWN
        ):
            status = SemanticUnderstandingStatus.PARTIAL
        else:
            status = SemanticUnderstandingStatus.COMPLETE

        provenance: tuple[ProvenanceRecord, ...] = (
            *followup.provenance,
            *rewrite.provenance,
            *extraction.provenance,
        )

        total_ms = (time.perf_counter() - t0) * 1000.0
        dep_depth = compute_dependency_depth(decomposition.requirements) if decomposition.structural_valid else 0

        # Privacy-safe diagnostics (NEVER log raw private history or restricted candidates)
        diag_notes = (*signals.notes, *rewrite.diagnostics, *decomposition.diagnostics, *extraction.diagnostics)
        diagnostics = UnderstandingDiagnostics(
            request_id=request.request_id,
            processing_mode=mode,
            followup_classification=followup.context_relation.value,
            rewrite_status=rewrite.status.value,
            decomposition_types=tuple(d.value for d in decomposition.decomposition_types),
            subquery_count=len(decomposition.requirements),
            dependency_depth=dep_depth,
            entity_count=len(extraction.mentions),
            unresolved_reference_count=len(rewrite.unresolved_references),
            ambiguous_candidate_count=len(ambiguities),
            semantic_model_calls=proposal.llm_calls,
            semantic_latency_ms=round(proposal.latency_ms if proposal.llm_calls else total_ms, 3),
            entity_lookup_latency_ms=round(lookup_ms, 3),
            input_token_count=proposal.input_tokens,
            output_token_count=proposal.output_tokens,
            failure_code=failure.code.value if failure else None,
            notes=tuple(dict.fromkeys(diag_notes)),
        )

        logger.debug(
            "understanding_engine req=%s mode=%s status=%s rel=%s subq=%d ents=%d calls=%d ms=%.2f",
            request.request_id,
            mode.value,
            status.value,
            followup.context_relation.value,
            len(decomposition.requirements),
            len(extraction.mentions),
            proposal.llm_calls,
            total_ms,
        )

        return SemanticUnderstandingResult(
            request_id=request.request_id,
            original_query=request.original_query,
            normalized_query=request.normalized_query,
            followup=followup,
            rewrite=rewrite,
            decomposition=decomposition,
            extraction=extraction,
            ambiguities=tuple(ambiguities),
            provenance=provenance,
            processing_mode=mode,
            status=status,
            failure=failure,
            diagnostics=diagnostics,
        )

    @staticmethod
    def to_legacy_result(result: SemanticUnderstandingResult) -> LegacyUnderstandingResult:
        """Compatibility adapter converting SemanticUnderstandingResult -> existing Node 6 UnderstandingResult."""
        ops = set(result.followup.operations)
        if result.status == SemanticUnderstandingStatus.TRANSFORMATION_ONLY:
            ftype = FollowUpType.TRANSFORMATION
        elif ConversationOperation.CORRECT in ops:
            ftype = FollowUpType.CORRECTION
        elif ConversationOperation.COMPARE in ops:
            ftype = FollowUpType.COMPARISON
        elif ConversationOperation.REFINE in ops:
            ftype = FollowUpType.REFINEMENT
        elif result.followup.context_relation == ContextRelation.NEW:
            ftype = FollowUpType.NEW
        elif result.followup.context_relation == ContextRelation.UNKNOWN:
            ftype = FollowUpType.UNCERTAIN
        else:
            ftype = FollowUpType.CONTINUATION

        unresolved_mentions = tuple(r.mention for r in result.rewrite.unresolved_references)
        questions: list[ResolvedQuestion] = []
        if result.decomposition.requirements:
            for i, req in enumerate(result.decomposition.requirements, start=1):
                questions.append(
                    ResolvedQuestion(
                        question_id=f"Q{i}",
                        source_clause_ids=(req.parent_question_id,),
                        original_text=result.original_query,
                        standalone_query=req.query,
                        followup_type=ftype,
                        evidence_refs=tuple(
                            EvidenceRef(source="selected_turn", source_id=tid)
                            for tid in result.followup.referenced_turn_ids
                        ),
                        depends_on=req.depends_on,
                        unresolved_references=unresolved_mentions,
                        standalone_resolved=not unresolved_mentions and not result.is_failed,
                    )
                )
        else:
            questions.append(
                ResolvedQuestion(
                    question_id="Q1",
                    source_clause_ids=("Q1",),
                    original_text=result.original_query,
                    standalone_query=result.rewrite.standalone_query or result.original_query,
                    followup_type=ftype,
                    unresolved_references=unresolved_mentions,
                    standalone_resolved=not unresolved_mentions and not result.is_failed,
                )
            )

        if result.is_failed:
            lstatus = LegacyUnderstandingStatus.DEGRADED
        elif unresolved_mentions or result.followup.context_relation == ContextRelation.UNKNOWN:
            lstatus = LegacyUnderstandingStatus.NEEDS_CLARIFICATION
        else:
            lstatus = LegacyUnderstandingStatus.RESOLVED

        reason_codes = (
            (result.failure.code.value.upper(),)
            if result.failure
            else ("SEMANTIC_ENGINE_DETERMINISTIC",)
            if result.processing_mode == ProcessingMode.DETERMINISTIC
            else ("SEMANTIC_ENGINE_LLM",)
        )

        return LegacyUnderstandingResult(
            raw_query=result.original_query,
            question_records=tuple(questions),
            followup_type=ftype,
            status=lstatus,
            standalone_resolved=(lstatus == LegacyUnderstandingStatus.RESOLVED),
            is_compound=len(questions) > 1,
            requires_clarification=(lstatus == LegacyUnderstandingStatus.NEEDS_CLARIFICATION),
            clarification_question=(
                "Could you clarify which specific course, person, or item you mean?"
                if lstatus == LegacyUnderstandingStatus.NEEDS_CLARIFICATION
                else None
            ),
            reason_codes=reason_codes,
            degraded=result.is_failed,
            llm_calls=result.diagnostics.semantic_model_calls,
        )
