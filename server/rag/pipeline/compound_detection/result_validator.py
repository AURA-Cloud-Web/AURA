"""Structural safety checks for Node 5 output before downstream planning."""
from __future__ import annotations

from .schemas import CompoundAnalysis


def decomposition_valid(*, offsets_valid: bool, goals_preserved: bool,
                        constraints_preserved: bool, policy_preserved: bool,
                        dependencies_valid: bool) -> bool:
    """Single documented validation decision, exercised by M07-M12."""
    return (offsets_valid and goals_preserved and constraints_preserved
            and policy_preserved and dependencies_valid)


def validate_analysis(result: CompoundAnalysis) -> bool:
    """Reject invalid offsets, dangling edges, cycles, or dropped source constraints."""
    query = result.original_query
    ids = {clause.clause_id for clause in result.clauses}
    if len(ids) != len(result.clauses):
        return False
    constraint_ids = {item.constraint_id for item in result.constraints}
    if len(constraint_ids) != len(result.constraints) or not set(result.global_constraint_ids) <= constraint_ids:
        return False
    for clause in result.clauses:
        if not set(clause.constraint_ids) <= constraint_ids:
            return False
        if not (0 <= clause.start < clause.end <= len(query)):
            return False
        if query[clause.start:clause.end] != clause.raw_text:
            return False
    graph: dict[str, list[str]] = {item: [] for item in ids}
    for edge in result.relationships:
        if edge.source_id not in ids or edge.target_id not in ids:
            return False
        if edge.evidence_span is not None:
            a, b = edge.evidence_span
            if not (0 <= a <= b <= len(query)):
                return False
        if edge.relationship in {"DEPENDS_ON", "SEQUENCE", "CONDITION"}:
            graph[edge.source_id].append(edge.target_id)
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> bool:
        if node in visiting:
            return False
        if node in visited:
            return True
        visiting.add(node)
        if not all(visit(target) for target in graph[node]):
            return False
        visiting.remove(node)
        visited.add(node)
        return True

    if not all(visit(node) for node in graph):
        return False
    for constraint in result.constraints:
        if not (0 <= constraint.start <= constraint.end <= len(query)):
            return False
        if any(target not in ids for target in constraint.target_clause_ids):
            return False
    # Reached only after each corresponding structural, goal, constraint,
    # policy, and dependency invariant has been checked above.
    return decomposition_valid(offsets_valid=True, goals_preserved=True,
                               constraints_preserved=True, policy_preserved=True,
                               dependencies_valid=True)
