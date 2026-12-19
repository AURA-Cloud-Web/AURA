"""Immutable contracts for deterministic Node 5 query structure analysis."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ClauseCandidate:
    clause_id: str
    start: int
    end: int
    raw_text: str
    goal_hint: str = "unknown"
    route_hint: str = "unknown"
    target_refs: tuple[str, ...] = ()
    polarity: str = "affirmed"
    constraint_ids: tuple[str, ...] = ()
    requires_resolution: bool = False


@dataclass(frozen=True)
class ClauseRelationship:
    source_id: str
    target_id: str
    relationship: str
    evidence_span: tuple[int, int] | None = None


@dataclass(frozen=True)
class ConstraintReference:
    constraint_id: str
    start: int
    end: int
    text: str
    kind: str
    scope: str = "unresolved"
    source: str = "node2"
    target_clause_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class CompoundAnalysis:
    query_structure: str
    is_compound: bool | None
    original_query: str
    clauses: tuple[ClauseCandidate, ...] = ()
    relationships: tuple[ClauseRelationship, ...] = ()
    global_constraint_ids: tuple[str, ...] = ()
    constraints: tuple[ConstraintReference, ...] = ()
    prohibited_actions: tuple[str, ...] = ()
    requires_semantic_resolution: bool = False
    requires_clarification: bool = False
    terminal_status: str | None = None
    reason_codes: tuple[str, ...] = ()
    degraded: bool = False
    llm_calls: int = 0
    version: str = "2.2"
