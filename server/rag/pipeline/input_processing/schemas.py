"""Immutable data contracts for the input-processing boundary."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class InputValidationError(ValueError):
    """The request is invalid or exceeds Node 2's conservative limits."""


@dataclass(frozen=True)
class InputEnvelope:
    query: str
    history: tuple[dict[str, Any], ...] = ()
    summary: str | None = None
    identity_context: dict[str, Any] | None = None
    calendar_action: dict[str, Any] | None = None


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    kind: str
    text: str
    source: str = "query"


@dataclass(frozen=True)
class AliasCandidate:
    start: int
    end: int
    surface: str
    canonical: str
    entity_type: str
    confidence: str = "unambiguous"
    alternatives: tuple[str, ...] = ()


@dataclass(frozen=True)
class ActionConstraint:
    start: int
    end: int
    action: str
    target: str
    polarity: str
    evidence: str
    confidence: str = "lexical"
    conditions: tuple[str, ...] = ()
    restrictions: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceRecord:
    channel: str
    trust: str
    item_index: int | None = None
    role: str | None = None


@dataclass(frozen=True)
class OffsetMap:
    """Character-start mapping from each view back to original raw_query."""
    model_to_raw: tuple[int, ...]
    model_to_raw_end: tuple[int, ...]
    match_to_raw: tuple[int, ...]
    match_to_raw_end: tuple[int, ...]

    def raw_offset_for_model(self, index: int) -> int:
        return self.model_to_raw[min(max(index, 0), len(self.model_to_raw) - 1)] if self.model_to_raw else 0

    def raw_offset_for_match(self, index: int) -> int:
        return self.match_to_raw[min(max(index, 0), len(self.match_to_raw) - 1)] if self.match_to_raw else 0


@dataclass(frozen=True)
class ProcessedQuery:
    raw_query: str
    model_text: str
    match_text: str
    protected_spans: tuple[Span, ...]
    aliases: tuple[AliasCandidate, ...]
    constraints: tuple[ActionConstraint, ...]
    ambiguity_flags: tuple[str, ...]
    source_provenance: tuple[SourceRecord, ...]
    detected_scripts: frozenset[str]
    offset_map: OffsetMap
    normalization_log: tuple[str, ...]
    degraded: bool
    version: str = "2.2"
    llm_calls: int = 0
    processing_latency_ms: float = 0.0
    diagnostics: tuple[str, ...] = ()
