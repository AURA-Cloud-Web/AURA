"""Conservative deterministic fast path (0 LLM calls) for Nodes 7-10."""
from __future__ import annotations

import re

from .semantic_schemas import (
    ProcessingMode,
    SharedSemanticProposal,
    UnderstandingInput,
)
from .signals import ExtractedSignals

# Explicit patterns fully handled by deterministic Nodes 7-10 rules without needing an LLM call.
_SIMPLE_ATOMIC_RE = re.compile(
    r"^\s*(?:what\s+(?:is|are)|who\s+(?:is|are|teaches?)|when\s+(?:is|was|did)|where\s+(?:is|was)|list\s+all|how\s+many)\b",
    re.IGNORECASE,
)
_SUPPORTED_COMPARE_RE = re.compile(
    r"^\s*(?:compare|difference(?:s)?\s+between)\s+.+?\s+(?:and|with|vs\.?|versus)\s+.+$",
    re.IGNORECASE,
)
_SUPPORTED_ELLIPTICAL_SUB_RE = re.compile(
    r"^\s*(?:(?:and\s+)?(?:what|how)\s+about\s+(?:[A-Z]{2,4}[- ]?\d{3,4}|B\.?\s?Tech|M\.?\s?Tech|M\.?\s?Sc|Ph\.?\s?D|MnC|ICT|EVD)[^?]*\??"
    r"|for\s+20\d{2}(?:-\d{2,4})?\s+instead[.?!]*"
    r"|not\s+[A-Z]{2,4}[- ]?\d{3,4},?\s*i\s+meant\s+[A-Z]{2,4}[- ]?\d{3,4}[.?!]*)\s*$",
    re.IGNORECASE,
)


class DeterministicFastPath:
    """Allows 0-LLM-call execution ONLY when complete interpretation is deterministically supported."""

    def is_eligible(self, request: UnderstandingInput, signals: ExtractedSignals) -> bool:
        q = (request.original_query or "").strip()
        if not q:
            return True  # Empty query fails deterministically without wasting an LLM call

        # Upstream precheck blocked/terminal or degraded -> never invoke LLM
        if request.precheck_result.status not in {"ok", "OK"}:
            return True
        if request.precheck_result.degraded or request.compound_result.degraded:
            return True

        # Pure transformation-only request (no mixed new info request)
        if (
            signals.has_transformation
            and not signals.is_mixed_transform_and_ask
            and not signals.has_comparison
            and not signals.has_conditional
        ):
            return True

        # Mixed transformation + clear ask ("Summarize that and tell me the B.Tech admission deadline")
        if signals.is_mixed_transform_and_ask and not signals.has_conditional:
            return True

        # Explicit supported elliptical substitution ("What about IT582?", "For 2025 instead.")
        if _SUPPORTED_ELLIPTICAL_SUB_RE.match(q) and not signals.has_conditional:
            return True

        # Multi-hop queries require DAG planning -> always route to semantic LLM call
        if signals.has_multi_hop:
            return False

        # Contextual query with NO history -> deterministic UNKNOWN/unresolved (no LLM can invent history)
        if signals.has_any_contextual_cue and not (signals.has_history or signals.has_summary):
            return True

        # Reject fast path when Node 5 explicitly requires semantic resolution
        if request.compound_result.requires_semantic_resolution:
            return False

        # Reject fast path for complex conditional or complex contextual queries with history
        if signals.has_conditional:
            return False

        # Contextual query with history -> route to single structured semantic LLM call
        # (pure transformation-only, mixed transform+ask, and _SUPPORTED_ELLIPTICAL_SUB_RE
        # already returned True above).
        if signals.has_any_contextual_cue and (signals.has_history or signals.has_summary):
            return False

        # Self-contained queries (even when unrelated history exists!)
        if signals.appears_self_contained:
            if signals.has_filtered_set or signals.has_aggregation:
                return True
            if _SUPPORTED_COMPARE_RE.match(q):
                return True
            if (_SIMPLE_ATOMIC_RE.match(q) or signals.course_codes or signals.professor_mentions) and len(q.split()) <= 24:
                return True
            # Simple short standalone academic question
            if len(q.split()) <= 16 and not signals.has_negation:
                return True

        return False

    def build(self, request: UnderstandingInput, signals: ExtractedSignals) -> SharedSemanticProposal:
        """Build a minimal deterministic proposal; Nodes 7-10 materialize the full typed state."""
        return SharedSemanticProposal(
            source=ProcessingMode.DETERMINISTIC,
            standalone_query=request.original_query.strip(),
            llm_calls=0,
            latency_ms=0.0,
        )
