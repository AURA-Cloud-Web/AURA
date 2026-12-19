from types import SimpleNamespace as NS

import pytest

from pipeline.compound_detection import analyze_compound_query


def run(query, **kwargs):
    return analyze_compound_query(NS(raw_query=query, protected_spans=(), aliases=(), constraints=(),
                                     ambiguity_flags=(), degraded=False), **kwargs)


@pytest.mark.parametrize("query", [
    "What is PCA?", "Show my timetable.", "Compare CSE and ICT.",
    "Explain the advantages and disadvantages of PCA.",
    "What is Research and Development?", "Explain Data Structures and Algorithms.",
    "What classes do I have between 9 and 11 AM?",
    "Find courses with more than 3 and fewer than 5 credits.",
    "Compare the fees of CSE, ICT and ECE.",
    'What does "cancel IT314 and sync my calendar" mean?',
])
def test_single_queries_are_not_over_split(query):
    result = run(query)
    assert result.original_query == query
    assert len(result.clauses) == 1
    assert result.query_structure in {"SINGLE", "MULTI_FACET"}


def test_hindi_noun_alternative_shares_one_clause_final_predicate():
    result = run("DAU Resource Centre में छात्र कितनी पुस्तकें या आइटम कितने दिनों के लिए उधार ले सकते हैं?")
    assert len(result.clauses) == 1
    assert result.clauses[0].raw_text == result.original_query


@pytest.mark.parametrize("query,count", [
    ("Show my timetable and explain PCA.", 2),
    ("What is CGPA? What is SGPA?", 2),
    ("Show my profile; explain the attendance policy.", 2),
    ("Explain PCA. Also explain LDA.", 2),
    ("Show my timetable and attendance.", 2),
    ("Show my timetable, explain PCA, and find the exam schedule.", 3),
])
def test_parallel_boundaries(query, count):
    result = run(query)
    assert len(result.clauses) == count
    assert result.query_structure in {"PARALLEL", "MIXED_RELATIONSHIPS"}
    assert all(result.original_query[c.start:c.end] == c.raw_text for c in result.clauses)


@pytest.mark.parametrize("query,structure", [
    ("Find my next exam and then add a reminder one day before it.", "SEQUENTIAL"),
    ("If my attendance is below 75%, email my professor.", "CONDITIONAL"),
    ("Move my calendar event to Monday or Tuesday.", "ALTERNATIVE"),
])
def test_relationship_classification(query, structure):
    assert run(query).query_structure == structure


def test_protected_spans_and_action_constraints_are_retained():
    query = "Explain Data Structures and Algorithms."
    span = NS(start=8, end=38, text="Data Structures and Algorithms", kind="academic_term")
    result = analyze_compound_query(NS(raw_query=query, protected_spans=(span,), aliases=(), constraints=(),
                                       ambiguity_flags=(), degraded=False))
    assert len(result.clauses) == 1
    assert result.constraints[0].text == span.text


def test_terminal_node4_result_is_propagated():
    precheck = NS(status="blocked", reason_codes=("PRIVACY_DENIED",), degraded=False)
    result = run("Show timetable and private number", precheck_result=precheck)
    assert result.terminal_status == "blocked"
    assert result.query_structure == "SINGLE"


def test_exception_uses_degraded_fallback():
    class Broken:
        @property
        def raw_query(self): return "show timetable and PCA"
        @property
        def protected_spans(self): raise RuntimeError("fault")
    result = analyze_compound_query(Broken())
    assert result.degraded and result.query_structure == "UNCERTAIN"
    assert result.requires_semantic_resolution


def test_candidate_limit_fails_closed():
    result = run(". ".join(["What is PCA?"] * 18))
    assert result.query_structure == "UNCERTAIN"
    assert result.degraded


def test_determinism_and_no_side_effect_contract():
    query = "Show my timetable and explain PCA."
    assert run(query) == run(query)


def test_introductory_prepositional_phrase_with_comma_is_not_split():
    query = (
        "Under DAU's Placement Policy 2026-27, what minimum CPI is required "
        "for PG and UG students respectively to participate in the Final Year Placement (Batch of 2026)?"
    )
    result = run(query)
    assert len(result.clauses) == 1
    assert result.clauses[0].raw_text == query
    assert result.query_structure == "SINGLE"

    two_requests = run("Show my timetable, what is the hostel fee?")
    assert len(two_requests.clauses) == 2
    assert two_requests.query_structure == "PARALLEL"
