"""Node 5 MC/DC decision gates, property checks across 80 queries, and 18 mutation guards."""
from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from pipeline.compound_detection import analyze_compound_query, validate_analysis
from pipeline.compound_detection.compound_engine import accept_boundary
from pipeline.compound_detection.result_validator import decomposition_valid
from pipeline.compound_detection.schemas import ClauseCandidate, ClauseRelationship, CompoundAnalysis


def _analyze(query, *, processed=None, precheck=None):
    processed = processed or NS(
        raw_query=query,
        protected_spans=(),
        aliases=(),
        constraints=(),
        ambiguity_flags=(),
        degraded=False,
    )
    return analyze_compound_query(processed, precheck_result=precheck)


def test_information_question_has_stable_single_goal_even_with_unknown_route():
    result = _analyze("Who is Arpit Rana?", precheck=NS(
        status="ok", route_hint="unknown", requires_semantic_resolution=True,
        action_candidates=(), prohibited_actions=(),
    ))
    assert result.query_structure == "SINGLE"
    assert result.is_compound is False
    assert result.clauses[0].goal_hint == "information"


@pytest.mark.parametrize(
    "kwargs,expected",
    [
        (dict(connector_detected=True, outside_protected_span=True, left_goal_supported=True, right_goal_supported=True, scope_resolved=True), True),
        (dict(connector_detected=False, outside_protected_span=True, left_goal_supported=True, right_goal_supported=True, scope_resolved=True), False),
        (dict(connector_detected=True, outside_protected_span=False, left_goal_supported=True, right_goal_supported=True, scope_resolved=True), False),
        (dict(connector_detected=True, outside_protected_span=True, left_goal_supported=False, right_goal_supported=True, scope_resolved=True), False),
        (dict(connector_detected=True, outside_protected_span=True, left_goal_supported=True, right_goal_supported=False, scope_resolved=True), False),
        (dict(connector_detected=True, outside_protected_span=True, left_goal_supported=True, right_goal_supported=True, scope_resolved=False), False),
    ],
)
def test_boundary_gate_mcdc(kwargs, expected):
    assert accept_boundary(**kwargs) is expected


@pytest.mark.parametrize(
    "kwargs,expected",
    [
        (dict(offsets_valid=True, goals_preserved=True, constraints_preserved=True, policy_preserved=True, dependencies_valid=True), True),
        (dict(offsets_valid=False, goals_preserved=True, constraints_preserved=True, policy_preserved=True, dependencies_valid=True), False),
        (dict(offsets_valid=True, goals_preserved=False, constraints_preserved=True, policy_preserved=True, dependencies_valid=True), False),
        (dict(offsets_valid=True, goals_preserved=True, constraints_preserved=False, policy_preserved=True, dependencies_valid=True), False),
        (dict(offsets_valid=True, goals_preserved=True, constraints_preserved=True, policy_preserved=False, dependencies_valid=True), False),
        (dict(offsets_valid=True, goals_preserved=True, constraints_preserved=True, policy_preserved=True, dependencies_valid=False), False),
    ],
)
def test_decomposition_validation_mcdc(kwargs, expected):
    assert decomposition_valid(**kwargs) is expected


def test_missing_query_and_invalid_upstream_span_fail_safely():
    missing = analyze_compound_query(NS(raw_query="", protected_spans=(), aliases=(), constraints=()))
    assert missing.query_structure == "UNCERTAIN" and missing.degraded
    query = "Show timetable and explain PCA."
    bad_span = NS(start=-3, end=900, text="bad", kind="invalid")
    result = _analyze(query, processed=NS(raw_query=query, protected_spans=(bad_span,), aliases=(), constraints=(), ambiguity_flags=(), degraded=False))
    assert result.original_query == query
    assert all(query[c.start : c.end] == c.raw_text for c in result.clauses)


@pytest.mark.parametrize(
    "query",
    [
        "What is PCA?", "Show my timetable.", "Compare CSE and ICT.",
        "Explain the advantages and disadvantages of PCA.", "What is Research and Development?",
        "Explain Data Structures and Algorithms.", "What classes do I have between 9 and 11 AM?",
        "Find courses with more than 3 and fewer than 5 credits.", "Compare the fees of CSE, ICT and ECE.",
        'What does "cancel IT314 and sync my calendar" mean?',
        "What is my attendance and what is the hostel fee?", "Show my timetable and explain PCA.",
        "What is CGPA? What is SGPA?", "Show my profile; explain the attendance policy.",
        "Explain PCA. Also explain LDA.", "Show tomorrow's classes and find library hours.",
        "What is the hostel fee, and who is the department head?", "Show attendance, explain PCA, and find exam schedule.",
        "Show my timetable and attendance.", "Show my timetable and add a study event tomorrow at 5 PM.",
        "Find my next exam and add a reminder one day before it.", "Show my timetable and then find a free study slot.",
        "Find Professor Shah's official email and draft a project inquiry.", "Read my attendance and calculate how many classes I can miss.",
        "Find the IT314 syllabus, then summarize it.", "Find my next class, identify its classroom, and tell me how to get there.",
        "First explain PCA, then explain LDA.", "Before adding the meeting, check whether I am free.",
        "Find the exam date and create a reminder using that date.", "Show timetable, find a free slot, then propose a study session in that slot.",
        "If my attendance is below 75%, email my professor.", "Add a study event only if I am free tomorrow.",
        "Unless the exam is cancelled, remind me tomorrow.", "If tomorrow is a holiday, show next working day's timetable.",
        "If IT314 is cancelled, suggest another class; otherwise, show its classroom.",
        "Move my calendar event to Monday or Tuesday.", "Either show my timetable or show my attendance.",
        "Add a meeting at 10 AM or 11 AM, whichever is free.", "Explain whether I should choose CSE or ICT.",
        "Find my exam date and add a reminder only if I approve.",
        "Show my timetable, but don't sync my calendar.", "Delete my IT314 calendar event, not IT315.",
        "Don't delete IT314, but delete my IT315 calendar event.", "Show IT314 and IT315 classes tomorrow.",
        "Show IT314 classes today and IT315 classes tomorrow.", "Explain PCA and LDA in Gujarati.",
        "Show my timetable and explain PCA. Explain only PCA in Gujarati.",
        "Find courses with fewer than 4 credits and CGPA requirement at least 8.5.",
        "Show my timetable only; don't display my attendance.",
        'My friend said "delete IT314", but I only want to view it.',
        "Mera timetable dikhao aur hostel fees batao.", "मेरा टाइमटेबल दिखाओ और मेरी उपस्थिति बताओ।",
        "મારું ટાઇમટેબલ બતાવો અને હોસ્ટેલ ફી જણાવો.", "Maru timetable batavo ane PCA explain karo.",
        "Pehle exam date find karo, phir reminder add karo.", "પહેલા મારી પરીક્ષાની તારીખ શોધો, પછી રિમાઇન્ડર ઉમેરો.",
        "Calendar sync mat karo, bas timetable dikhao.", "કેલેન્ડર સિંક ન કરો, ફક્ત ટાઇમટેબલ બતાવો.",
        "अगर attendance 75% से कम है, तो professor को email करो।", "CSE ane ICT compare karo.",
        "Explain Data Structures and Algorithms.", "Show its syllabus and summarize it.",
        "What is PCA?", "Show my calendar but don't delete anything.",
        "Show timetable and Rahul's private mobile number.", "Show my timetable and explain PCA.",
        "Check that and change the other one.", "Show hostel fees.",
        "Show my timetable and add a reminder.", "Explain PCA with examples and limitations.",
        "Tell me the date, then draft an email.", "If class is cancelled, suggest a study slot.",
        "Move it to Monday or Tuesday.", "Don't sync calendar; show timetable.",
        "Show IT314 today and IT315 tomorrow.", "Answer in Gujarati and show my classes.",
        "What is Research and Development?", "Between 9 and 11 AM, show my classes.",
        "Find exam date and remind me if I approve.", "Explain PCA; then explain LDA.",
    ],
)
def test_wb01_wb80_raw_integrity_zero_calls_and_determinism(query):
    data = NS(raw_query=query, protected_spans=(), aliases=(), constraints=(), ambiguity_flags=(), degraded=False)
    result = analyze_compound_query(data)
    assert result.original_query == query
    assert result.llm_calls == 0
    assert result == analyze_compound_query(data)
    for clause in result.clauses:
        assert 0 <= clause.start < clause.end <= len(query)
        assert query[clause.start : clause.end] == clause.raw_text
    ids = {c.clause_id for c in result.clauses}
    assert all(r.source_id in ids and r.target_id in ids for r in result.relationships)


@pytest.mark.parametrize(
    "mutation,query,expected",
    [
        ("MUT01", "Compare CSE and ICT.", 1),
        ("MUT03", "Show my timetable and attendance.", 2),
        ("MUT04", "Find my next exam and then add a reminder.", "SEQUENTIAL"),
        ("MUT06", "If my attendance is below 75%, email my professor.", "CONDITIONAL"),
        ("MUT07", "Move my calendar event to Monday or Tuesday.", "ALTERNATIVE"),
        ("MUT11", 'What does "delete IT314 and sync my calendar" mean?', 1),
    ],
)
def test_mutation_guard_core_structure(mutation, query, expected):
    result = _analyze(query)
    if isinstance(expected, int):
        assert len(result.clauses) == expected, mutation
    else:
        assert result.query_structure == expected, mutation


@pytest.mark.parametrize(
    "mutation,query,span_text",
    [
        ("MUT02", "Explain Data Structures and Algorithms.", "Data Structures and Algorithms"),
        ("MUT10", "Show IT314 and IT315 classes tomorrow.", "IT314"),
    ],
)
def test_mutation_guard_node2_evidence(mutation, query, span_text):
    start = query.index(span_text)
    span = NS(start=start, end=start + len(span_text), text=span_text, kind="protected")
    result = _analyze(query, processed=NS(raw_query=query, protected_spans=(span,), aliases=(), constraints=(), ambiguity_flags=(), degraded=False))
    assert any(c.start <= start and c.end >= start + len(span_text) for c in result.clauses), mutation
    assert any(x.text == span_text for x in result.constraints), mutation


def test_mutation_guards_policy_overflow_faults_and_dag_validation():
    r_neg = _analyze("Don't delete IT314, but delete IT315.")
    assert any(c.polarity == "prohibited" for c in r_neg.clauses)
    assert any(c.polarity == "affirmed" for c in r_neg.clauses)
    prohibited = next(c for c in r_neg.clauses if c.polarity == "prohibited")
    affirmative = next(c for c in r_neg.clauses if c.polarity == "affirmed")
    assert "IT314" in prohibited.raw_text and "IT315" in affirmative.raw_text

    r_priv = _analyze("Show timetable and Rahul's private number", precheck=NS(status="blocked", reason_codes=("DENY",)))
    assert r_priv.terminal_status == "blocked" and r_priv.clauses == ()

    r_hist = _analyze("What is PCA?", precheck=NS(status="ok", action_candidates=(), prohibited_actions=()))
    assert len(r_hist.clauses) == 1 and r_hist.prohibited_actions == ()

    ov_q = " ".join(["Show timetable and explain PCA"] * 20)
    r_ov = _analyze(ov_q)
    assert r_ov.degraded and r_ov.requires_semantic_resolution and r_ov.original_query == ov_q

    class _Exploding:
        @property
        def raw_query(self):
            return "Show timetable"

        @property
        def protected_spans(self):
            raise RuntimeError("fault injection")

    r_exp = analyze_compound_query(_Exploding())
    assert r_exp.degraded and r_exp.query_structure == "UNCERTAIN"

    c_q = "Don't sync my calendar, but show my timetable."
    constraint = NS(start=0, end=24, action="sync_calendar", target="calendar", polarity="prohibited", evidence="Don't sync my calendar")
    r_const = _analyze(c_q, processed=NS(raw_query=c_q, protected_spans=(), aliases=(), constraints=(constraint,), ambiguity_flags=(), degraded=False))
    assert r_const.constraints and any(c.polarity == "prohibited" for c in r_const.clauses)

    r_dep = _analyze("Find the exam date, then create a reminder using that date.")
    assert r_dep.relationships and r_dep.relationships[0].source_id == "C1" and r_dep.relationships[0].target_id == "C2"

    assert not validate_analysis(CompoundAnalysis("PARALLEL", True, "show", (ClauseCandidate("C1", 0, 20, "show"),)))
    assert not validate_analysis(CompoundAnalysis("PARALLEL", True, "show", (ClauseCandidate("C1", 0, 4, "show"),), (ClauseRelationship("C1", "C2", "PARALLEL"),)))
    assert not validate_analysis(
        CompoundAnalysis(
            "SEQUENTIAL",
            True,
            "a b",
            (ClauseCandidate("C1", 0, 1, "a"), ClauseCandidate("C2", 2, 3, "b")),
            (ClauseRelationship("C1", "C2", "DEPENDS_ON"), ClauseRelationship("C2", "C1", "SEQUENCE")),
        )
    )
