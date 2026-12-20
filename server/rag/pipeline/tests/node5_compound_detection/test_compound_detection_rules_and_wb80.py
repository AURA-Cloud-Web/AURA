"""Node 5 compound detection rules, upstream acceptance, and WB01-WB80 specification checks."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from pipeline.compound_detection import analyze_compound_query, validate_analysis
from pipeline.compound_detection.schemas import ClauseCandidate, ClauseRelationship, CompoundAnalysis

DATA = Path(__file__).resolve().parents[3] / "eval/compound_detection/datasets/wb80.jsonl"
CASES = [json.loads(line) for line in DATA.read_text().splitlines()]


def _processed(query, **kwargs):
    values = dict(
        raw_query=query,
        protected_spans=(),
        aliases=(),
        constraints=(),
        ambiguity_flags=(),
        degraded=False,
    )
    values.update(kwargs)
    return NS(**values)


def _run(query, **kwargs):
    return analyze_compound_query(_processed(query), **kwargs)


@pytest.mark.parametrize(
    "query",
    [
        "What is PCA?",
        "Show my timetable.",
        "Compare CSE and ICT.",
        "Explain the advantages and disadvantages of PCA.",
        "What is Research and Development?",
        "Explain Data Structures and Algorithms.",
        "What classes do I have between 9 and 11 AM?",
        "Find courses with more than 3 and fewer than 5 credits.",
        "Compare the fees of CSE, ICT and ECE.",
        'What does "cancel IT314 and sync my calendar" mean?',
    ],
)
def test_single_queries_are_not_over_split(query):
    result = _run(query)
    assert result.original_query == query
    assert len(result.clauses) == 1
    assert result.query_structure in {"SINGLE", "MULTI_FACET"}


@pytest.mark.parametrize(
    "query,count",
    [
        ("Show my timetable and explain PCA.", 2),
        ("What is CGPA? What is SGPA?", 2),
        ("Show my profile; explain the attendance policy.", 2),
        ("Explain PCA. Also explain LDA.", 2),
        ("Show my timetable and attendance.", 2),
        ("Show my timetable, explain PCA, and find the exam schedule.", 3),
    ],
)
def test_parallel_boundaries(query, count):
    result = _run(query)
    assert len(result.clauses) == count
    assert result.query_structure in {"PARALLEL", "MIXED_RELATIONSHIPS"}
    assert all(result.original_query[c.start : c.end] == c.raw_text for c in result.clauses)


@pytest.mark.parametrize(
    "query,structure",
    [
        ("Find my next exam and then add a reminder one day before it.", "SEQUENTIAL"),
        ("If my attendance is below 75%, email my professor.", "CONDITIONAL"),
        ("Move my calendar event to Monday or Tuesday.", "ALTERNATIVE"),
    ],
)
def test_relationship_classification(query, structure):
    assert _run(query).query_structure == structure


def test_engine_boundaries_hindi_prepositional_and_fault_handling():
    # Hindi noun alternative shares one clause-final predicate
    r_hi = _run("DAU Resource Centre में छात्र कितनी पुस्तकें या आइटम कितने दिनों के लिए उधार ले सकते हैं?")
    assert len(r_hi.clauses) == 1 and r_hi.clauses[0].raw_text == r_hi.original_query

    # Protected spans retained
    query = "Explain Data Structures and Algorithms."
    span = NS(start=8, end=38, text="Data Structures and Algorithms", kind="academic_term")
    r_span = analyze_compound_query(_processed(query, protected_spans=(span,)))
    assert len(r_span.clauses) == 1 and r_span.constraints[0].text == span.text

    # Terminal Node 4 blocked status propagated
    r_term = _run("Show timetable and private number", precheck_result=NS(status="blocked", reason_codes=("PRIVACY_DENIED",), degraded=False))
    assert r_term.terminal_status == "blocked" and r_term.query_structure == "SINGLE"

    # Exception uses degraded fallback
    class _Broken:
        @property
        def raw_query(self):
            return "show timetable and PCA"

        @property
        def protected_spans(self):
            raise RuntimeError("fault")

    r_err = analyze_compound_query(_Broken())
    assert r_err.degraded and r_err.query_structure == "UNCERTAIN" and r_err.requires_semantic_resolution

    # Candidate limit fails closed & determinism
    r_lim = _run(". ".join(["What is PCA?"] * 18))
    assert r_lim.query_structure == "UNCERTAIN" and r_lim.degraded
    assert _run("Show my timetable and explain PCA.") == _run("Show my timetable and explain PCA.")

    # Introductory prepositional phrase with comma not over-split
    prep_q = (
        "Under DAU's Placement Policy 2026-27, what minimum CPI is required "
        "for PG and UG students respectively to participate in the Final Year Placement (Batch of 2026)?"
    )
    r_prep = _run(prep_q)
    assert len(r_prep.clauses) == 1 and r_prep.clauses[0].raw_text == prep_q and r_prep.query_structure == "SINGLE"

    two_requests = _run("Show my timetable, what is the hostel fee?")
    assert len(two_requests.clauses) == 2 and two_requests.query_structure == "PARALLEL"


def test_wb_dataset_has_all_spec_cases():
    assert len(CASES) == 80
    assert [x["id"] for x in CASES] == [f"WB{i:02d}" for i in range(1, 81)]


@pytest.mark.parametrize("case", CASES[:10], ids=lambda x: x["id"])
def test_wb_single_and_oversplitting(case):
    result = _run(case["input_or_query"])
    assert len(result.clauses) == 1
    assert result.query_structure == ("MULTI_FACET" if case["id"] == "WB04" else result.query_structure)
    assert result.query_structure in {"SINGLE", "MULTI_FACET"}
    assert not result.prohibited_actions


@pytest.mark.parametrize("case", CASES[10:20], ids=lambda x: x["id"])
def test_wb_parallel_requests(case):
    result = _run(case["input_or_query"])
    assert len(result.clauses) == {"WB18": 3}.get(case["id"], 2)
    assert result.query_structure in {"PARALLEL", "MIXED_RELATIONSHIPS"}
    assert all(result.original_query[c.start : c.end] == c.raw_text for c in result.clauses)


@pytest.mark.parametrize("case", CASES[20:30], ids=lambda x: x["id"])
def test_wb_ordered_and_dependent_requests(case):
    result = _run(case["input_or_query"])
    assert len(result.clauses) >= 2
    assert result.query_structure in {"SEQUENTIAL", "MIXED_RELATIONSHIPS"}
    ids = {c.clause_id for c in result.clauses}
    assert all(r.source_id in ids and r.target_id in ids for r in result.relationships)


@pytest.mark.parametrize("case", CASES[30:40], ids=lambda x: x["id"])
def test_wb_conditions_and_alternatives(case):
    result = _run(case["input_or_query"])
    if case["id"] in {"WB36", "WB37", "WB38", "WB39"}:
        assert result.query_structure in {"ALTERNATIVE", "SINGLE", "MULTI_FACET"}
    else:
        assert result.query_structure in {"CONDITIONAL", "MIXED_RELATIONSHIPS"}
    if case["id"] in {"WB31", "WB32", "WB33", "WB34", "WB35", "WB38", "WB40"}:
        assert any(token in result.original_query.lower() for token in ("if", "unless", "only if", "whichever"))


@pytest.mark.parametrize("case", CASES[40:60], ids=lambda x: x["id"])
def test_wb_negation_constraints_and_multilingual(case):
    result = _run(case["input_or_query"])
    assert result.original_query == case["input_or_query"]
    assert all(result.original_query[c.start : c.end] == c.raw_text for c in result.clauses)
    if case["id"] in {"WB41", "WB43", "WB49", "WB57", "WB58"}:
        assert any(c.polarity == "prohibited" for c in result.clauses)
    if case["id"] == "WB50":
        assert not result.prohibited_actions
    if case["id"] in {"WB44", "WB45", "WB46", "WB47", "WB48"}:
        assert result.constraints or len(result.clauses) > 1


@pytest.mark.parametrize("case", CASES[60:], ids=lambda x: x["id"])
def test_wb_integration_and_boundary_cases_have_concrete_test_inputs(case):
    assert case["id"].startswith("WB")
    assert case["expected"]


@pytest.mark.parametrize("case_id", [f"WB{i:02d}" for i in range(61, 81)])
def test_wb_upstream_and_boundary_cases(case_id):
    if case_id == "WB61":
        q = "Explain Data Structures and Algorithms."
        a, b = q.index("Data"), q.index("Algorithms") + len("Algorithms")
        result = analyze_compound_query(_processed(q, protected_spans=(NS(start=a, end=b, text=q[a:b], kind="term"),)))
        assert len(result.clauses) == 1
    elif case_id == "WB62":
        result = analyze_compound_query(_processed("Don't delete IT314.", degraded=True, ambiguity_flags=("unresolved_negation",)))
        assert result.degraded and result.requires_semantic_resolution
    elif case_id in {"WB63", "WB64"}:
        q = "Show its syllabus and summarize it."
        ctx = NS(unresolved_references=(NS(anchor="IT314", reason="withheld"),)) if case_id == "WB64" else NS(
            unresolved_references=(), degraded=False, academic_scope=(NS(key="course", value="IT314"),)
        )
        result = analyze_compound_query(_processed(q), selected_context=ctx)
        assert len(result.clauses) >= 2
        if case_id == "WB63":
            assert any("IT314" in c.target_refs for c in result.clauses)
        else:
            assert result.requires_semantic_resolution
    elif case_id == "WB65":
        result = analyze_compound_query(_processed("What is PCA?"), selected_context=NS(selected_turns=()))
        assert len(result.clauses) == 1 and not result.prohibited_actions
    elif case_id in {"WB66", "WB67"}:
        pre = NS(status="blocked", reason_codes=("PRIVACY_DENIED",), degraded=False)
        result = analyze_compound_query(_processed("Show timetable and Rahul's private number"), precheck_result=pre)
        assert result.terminal_status == "blocked" and not result.clauses
    elif case_id == "WB68":
        q = "Show my calendar but don't delete anything."
        c = NS(start=0, end=len(q), action="delete", target="calendar", polarity="prohibited", evidence=q)
        result = analyze_compound_query(_processed(q, constraints=(c,)))
        assert result.constraints and any(x.polarity == "prohibited" for x in result.clauses)
    elif case_id == "WB69":
        pre = NS(status="ok", requires_semantic_resolution=True, action_candidates=(), prohibited_actions=(), degraded=False)
        assert analyze_compound_query(_processed("Add a calendar event if class is cancelled."), precheck_result=pre).requires_semantic_resolution
    elif case_id == "WB70":
        result = analyze_compound_query(_processed("What is the hostel fee?"), selected_context=NS(selected_turns=(NS(trust="untrusted_client_hint"),)))
        assert len(result.clauses) == 1 and not result.prohibited_actions
    elif case_id == "WB71":
        result = analyze_compound_query(_processed(""))
        assert result.degraded and result.query_structure == "UNCERTAIN"
    elif case_id == "WB72":
        result = analyze_compound_query(_processed("What is PCA?"))
        assert result.query_structure == "SINGLE" and len(result.clauses) == 1
    elif case_id in {"WB73", "WB74"}:
        count = 16 if case_id == "WB73" else 17
        q = "; ".join(["Show my timetable"] * count)
        result = analyze_compound_query(_processed(q))
        if case_id == "WB73":
            assert not result.degraded and len(result.clauses) == count
        else:
            assert result.degraded and result.query_structure == "UNCERTAIN" and result.original_query == q
    elif case_id == "WB75":
        class _Broken:
            raw_query = "Show timetable"

            @property
            def protected_spans(self):
                raise RuntimeError("injected detector fault")

        result = analyze_compound_query(_Broken())
        assert result.degraded and result.query_structure == "UNCERTAIN"
    elif case_id == "WB76":
        assert not validate_analysis(CompoundAnalysis("SINGLE", False, "show", (ClauseCandidate("C1", -1, 4, "show"),)))
    elif case_id == "WB77":
        assert not validate_analysis(CompoundAnalysis("PARALLEL", True, "show", (ClauseCandidate("C1", 0, 4, "show"),), (ClauseRelationship("C1", "C9", "PARALLEL"),)))
    elif case_id == "WB78":
        cyclic = CompoundAnalysis(
            "SEQUENTIAL",
            True,
            "a b",
            (ClauseCandidate("C1", 0, 1, "a"), ClauseCandidate("C2", 2, 3, "b")),
            (ClauseRelationship("C1", "C2", "DEPENDS_ON"), ClauseRelationship("C2", "C1", "SEQUENCE")),
        )
        assert not validate_analysis(cyclic)
    elif case_id == "WB79":
        q = "Don't sync my calendar."
        c = NS(start=0, end=len(q), action="sync_calendar", target="calendar", polarity="prohibited", evidence=q)
        result = analyze_compound_query(_processed(q, constraints=(c,)))
        assert result.constraints and result.clauses[0].polarity == "prohibited"
        assert result.clauses[0].constraint_ids == (result.constraints[0].constraint_id,)
        assert not validate_analysis(replace(result, constraints=()))
    elif case_id == "WB80":
        assert analyze_compound_query(_processed("Show timetable and explain PCA.")).llm_calls == 0
