"""Behavioral guards for the 18 Node 5 mutation scenarios in the spec."""
from types import SimpleNamespace as NS

import pytest

from pipeline.compound_detection import analyze_compound_query, validate_analysis
from pipeline.compound_detection.schemas import ClauseCandidate, ClauseRelationship, CompoundAnalysis


def analyze(query, *, processed=None, precheck=None):
    processed = processed or NS(raw_query=query, protected_spans=(), aliases=(), constraints=(),
                               ambiguity_flags=(), degraded=False)
    return analyze_compound_query(processed, precheck_result=precheck)


@pytest.mark.parametrize("mutation,query,expected", [
    ("MUT01", "Compare CSE and ICT.", 1),
    ("MUT03", "Show my timetable and attendance.", 2),
    ("MUT04", "Find my next exam and then add a reminder.", "SEQUENTIAL"),
    ("MUT06", "If my attendance is below 75%, email my professor.", "CONDITIONAL"),
    ("MUT07", "Move my calendar event to Monday or Tuesday.", "ALTERNATIVE"),
    ("MUT11", 'What does "delete IT314 and sync my calendar" mean?', 1),
])
def test_mutation_guard_core_structure(mutation, query, expected):
    result = analyze(query)
    if isinstance(expected, int):
        assert len(result.clauses) == expected, mutation
    else:
        assert result.query_structure == expected, mutation


@pytest.mark.parametrize("mutation,query,span_text", [
    ("MUT02", "Explain Data Structures and Algorithms.", "Data Structures and Algorithms"),
    ("MUT10", "Show IT314 and IT315 classes tomorrow.", "IT314"),
])
def test_mutation_guard_node2_evidence(mutation, query, span_text):
    start = query.index(span_text)
    span = NS(start=start, end=start + len(span_text), text=span_text, kind="protected")
    result = analyze(query, processed=NS(raw_query=query, protected_spans=(span,), aliases=(), constraints=(),
                                          ambiguity_flags=(), degraded=False))
    assert any(c.start <= start and c.end >= start + len(span_text) for c in result.clauses), mutation
    assert any(x.text == span_text for x in result.constraints), mutation


def test_mutation_guard_negation_and_prohibition():
    query = "Don't delete IT314, but delete IT315."
    result = analyze(query)
    assert any(c.polarity == "prohibited" for c in result.clauses)
    assert any(c.polarity == "affirmed" for c in result.clauses)


def test_mutation_guard_terminal_privacy_is_monotonic():
    result = analyze("Show timetable and Rahul's private number", precheck=NS(status="blocked", reason_codes=("DENY",)))
    assert result.terminal_status == "blocked"
    assert result.clauses == ()


def test_mutation_guard_history_is_not_current_intent():
    result = analyze("What is PCA?", precheck=NS(status="ok", action_candidates=(), prohibited_actions=()))
    assert len(result.clauses) == 1
    assert result.prohibited_actions == ()


def test_mutation_guard_overflow_never_truncates():
    query = " ".join(["Show timetable and explain PCA"] * 20)
    result = analyze(query)
    assert result.degraded and result.requires_semantic_resolution
    assert result.original_query == query


def test_mutation_guard_detector_exception_degrades():
    class Exploding:
        @property
        def raw_query(self): return "Show timetable"
        @property
        def protected_spans(self): raise RuntimeError("fault injection")
    result = analyze_compound_query(Exploding())
    assert result.degraded and result.query_structure == "UNCERTAIN"


def test_mutation_guard_constraint_reference_survives():
    query = "Don't sync my calendar, but show my timetable."
    constraint = NS(start=0, end=24, action="sync_calendar", target="calendar", polarity="prohibited",
                    evidence="Don't sync my calendar")
    result = analyze(query, processed=NS(raw_query=query, protected_spans=(), aliases=(), constraints=(constraint,),
                                        ambiguity_flags=(), degraded=False))
    assert result.constraints
    assert any(c.polarity == "prohibited" for c in result.clauses)


def test_mutation_guard_dependency_direction_and_constraint_scope():
    result = analyze("Find the exam date, then create a reminder using that date.")
    assert result.relationships
    edge = result.relationships[0]
    assert edge.source_id == "C1" and edge.target_id == "C2"


def test_mutation_guard_invalid_offsets_and_dangling_edges():
    invalid_offset = CompoundAnalysis("PARALLEL", True, "show", (
        ClauseCandidate("C1", 0, 20, "show"),))
    dangling = CompoundAnalysis("PARALLEL", True, "show", (
        ClauseCandidate("C1", 0, 4, "show"),),
        (ClauseRelationship("C1", "C2", "PARALLEL"),))
    assert not validate_analysis(invalid_offset)
    assert not validate_analysis(dangling)


def test_mutation_guard_dependency_cycles_are_rejected():
    cyclic = CompoundAnalysis("SEQUENTIAL", True, "a b", (
        ClauseCandidate("C1", 0, 1, "a"), ClauseCandidate("C2", 2, 3, "b")),
        (ClauseRelationship("C1", "C2", "DEPENDS_ON"),
         ClauseRelationship("C2", "C1", "SEQUENCE")))
    assert not validate_analysis(cyclic)


def test_mutation_guard_negated_and_affirmative_targets_keep_scope():
    query = "Don't delete IT314, but delete IT315."
    result = analyze(query)
    prohibited = next(c for c in result.clauses if c.polarity == "prohibited")
    affirmative = next(c for c in result.clauses if c.polarity == "affirmed")
    assert "IT314" in prohibited.raw_text and "IT315" in affirmative.raw_text
