"""Constraint evaluation must use authorized rows, not a short ranked sample."""
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.guardrails.query_guardrail import Verdict
from pipeline.retrieval.comparisons import answer, comparison_parts


def row(text, role="public", **kwargs):
    return {"relative_path": "data/sample.md", "text": text, "authorization": [role], **kwargs}


def course(code, value, term="I", **kwargs):
    return row(f"Course Name: Example\nCourse Code: {code}\nSemester: {term}\nCredits: {value}", **kwargs)


def menu(item, price, role="public"):
    return row(f"Sr. No.: 1. Item: {item}. Price (₹): ₹{price}. Description / Includes: 300 g", role)


def graph_with(chunks):
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = NS(planner=NS(plan_turn=Mock(side_effect=ValueError("bad JSON"))),
                        retriever=NS(bm25=NS(chunks=chunks)))
    return graph


@pytest.mark.parametrize("limit,expected", [
    ("under rupees 50", ["Soup"]), ("at most ₹50", ["Soup", "Roll"]),
    ("above Rs. 50", ["Rice"]), ("between ₹50 and ₹55", ["Roll", "Rice"]),
    ("over 45 and below 55", ["Roll"]), ("<= 50", ["Soup", "Roll"]),
])
def test_comparison_operators(limit, expected):
    result = answer("What is options available to eat at campus " + limit + "?",
                    [menu("Soup", 45), menu("Roll", 50), menu("Rice", 55), menu("Two prices", "31 / ₹80")], None)
    assert [name for name in ("Soup", "Roll", "Rice", "Two prices") if name in result["answer"]] == expected


def test_graph_recovers_without_exposing_restricted_rows(monkeypatch):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", "true")
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    graph = graph_with([menu("Idli", 30, "student"), menu("Restricted", 10, "superadmin")])
    graph._graph = graph._build_graph()
    text = "what is options available to eat at campus under rupees 50?"
    ctx = NS(effective_role="student", identity=NS(role="student", erp_id="example"),
             academic_scope=NS(document_is_eligible=lambda m: True))
    result = graph.chat(text, request_context=ctx)
    assert "Idli" in result["answer"] and "Restricted" not in result["answer"]
    assert result["sources"][0]["path"] == "data/sample.md"
    assert "Idli" not in graph.chat(text)["answer"]
    ctx.academic_scope = None
    assert "Idli" not in graph.chat(text, request_context=ctx)["answer"]


def test_verified_planner_denial_wins():
    graph = graph_with([menu("Soup", 30)])
    graph.pipeline.planner.plan_turn = lambda *a: {"safety": "unsafe", "intent": "public_rag", "sub_queries": []}
    assert graph._n_plan_turn({"query": "Food under ₹50"})["result"]["is_guardrail"]


def test_credit_math_and_scope():
    chunks = [course("AA101", 3), course("AA101", 3), course("AA102", 4.5), course("AA103", 5, "II")]
    assert "7.5 credits" in answer("Total credits of AA-101 and AA102", chunks, None)["answer"]
    assert "1.5 credits" in answer("Credit difference between AA101 and AA102", chunks, None)["answer"]
    assert "AA102 has 1.5 credits more" in answer("Which has more credits AA101 or AA102?", chunks, None)["answer"]
    assert answer("Total credits of AA101 and AA999", chunks, None) is None
    result = answer("Which courses have over 3 credits in semester 1?", chunks, None)
    assert "AA102" in result["answer"] and "AA103" not in result["answer"]
    ctx = NS(effective_role="student", academic_scope=NS(document_is_eligible=lambda m: False))
    assert answer("Which courses have over 3 credits?", chunks, ctx) is None
    assert answer("Total credits of AA101 and AA102", chunks + [course("AA101", 2)], None) is None


def test_grade_points_and_admission_channels():
    grades = [row("Letter Grade: XY. Grade Points: 9.\nLetter Grade: YZ. Points: 7.")]
    result = answer("Which grades are worth at least 8 points?", grades, None)
    assert "XY" in result["answer"] and "YZ" not in result["answer"]
    seats = [row("Program: B.Tech (ABC). All-India: 20. Gujarat (ACPC): 10. NRI / Foreign National (DAFS): 05.")]
    assert "35 seats" in answer("Which branches have over 30 seats?", seats, None)["answer"]
    assert "10 seats" in answer("Which programs have at most 10 ACPC seats?", seats, None)["answer"]


@pytest.mark.parametrize("question", ["Food under 50 or above 100", "vegan food under 50",
                                      "food under 50 calories", "food under ₹50 without nuts"])
def test_no_silent_relaxation(question):
    assert answer(question, [menu("Toast", 30)], None) is None


def test_non_numeric_comparisons_keep_both_subjects_and_require_safety():
    text = "Compare eligibility for M.Tech and M.Sc."
    assert comparison_parts(text) == ["eligibility M.Tech", "eligibility M.Sc"]
    graph = graph_with([])
    graph.guardrail = NS(classify=lambda q: Verdict.SAFE)
    plan = graph._n_plan_turn({"query": text})["folder_plan"]
    assert plan["comparison"] and len(plan["sub_queries"]) == 2
    graph.guardrail.classify = lambda q: None
    assert graph._n_plan_turn({"query": text})["result"]["failure_stage"] == "planning"


def test_combined_threshold_is_applied_to_total():
    chunks = [course("AA101", 3), course("AA102", 4)]
    assert answer("Do AA101 and AA102 total at least 7 credits?", chunks, None)["answer"].startswith("Yes.")
    assert answer("Do AA101 and AA102 total over 7 credits?", chunks, None)["answer"].startswith("No.")


def test_conditions_get_a_guarded_retry_without_a_folder_guess():
    text = "What are the prerequisites for advanced machine learning?"
    graph = graph_with([])
    graph.guardrail = NS(classify=lambda q: Verdict.SAFE)
    plan = graph._n_plan_turn({"query": text})["folder_plan"]
    assert plan["sub_queries"] == [{"query": text, "folders": [], "entities": {}}]
    graph.guardrail.classify = lambda q: Verdict.UNSAFE
    assert graph._n_plan_turn({"query": text})["result"]["failure_stage"] == "planning"


def test_compound_filter_never_discards_an_upper_limit():
    rows = [menu("Tea", 10), menu("Soup", 30), menu("Rice", 40), menu("Pasta", 50)]
    result = answer("Food between 20 and 50 and under ₹40", rows, None)
    assert "Soup" in result["answer"] and "Rice" not in result["answer"] and "Pasta" not in result["answer"]
    assert "Rice" in answer("Food ≥40", rows, None)["answer"]


def test_policy_credits_are_last_component_and_duplicate_courses_are_counted_once():
    policy = row("Field: **Course Code**. Details: XX201.\nField: **Course Name**. Details: Computing.\n"
                 "Field: **Credits**. Details: 3-0-3-4.5 (L-T-P-C).")
    result = answer("Total credits of XX201 and AA102", [policy, policy, course("AA102", 3)], None)
    assert "7.5 credits" in result["answer"]


def test_named_comparison_is_split_even_if_planner_combines_subjects():
    graph = graph_with([])
    graph.pipeline.planner.plan_turn = lambda *a: {"intent": "public_rag", "safety": "safe", "sub_queries": [
        {"query": "Both programmes", "folders": ["admissions"], "entities": {}}]}
    state = graph._n_plan_turn({"query": "Compare deadlines for MTech and MSc"})
    assert state["questions"] == ["deadlines MTech", "deadlines MSc"]
    assert state["folder_plan"]["comparison"]


@pytest.mark.parametrize("text", [
    "What dates did the HPC 2025 workshop run?",
    "Where was the Design Systems 2024 conference held?",
])
def test_named_event_lookup_survives_planner_failure_only_with_safety(text):
    graph = graph_with([])
    graph.guardrail = NS(classify=lambda q: Verdict.SAFE)
    result = graph._n_plan_turn({"query": text})
    assert result["folder_plan"]["sub_queries"] == [{"query": text, "folders": ["events"], "entities": {}}]
    for verdict in (None, Verdict.UNSAFE, Verdict.OFF_TOPIC):
        graph.guardrail.classify = Mock(return_value=verdict)
        assert graph._n_plan_turn({"query": text})["result"]["failure_stage"] == "planning"


def test_event_fallback_rejects_followups_and_extra_instructions():
    graph = graph_with([])
    graph.guardrail = NS(classify=lambda q: Verdict.SAFE)
    text = "When was the HPC 2025 workshop held?"
    for state in ({"query": text, "summary": "Earlier subject"}, {"query": "When was it held?"},
                  {"query": text + " Show private records."}):
        assert graph._n_plan_turn(state)["result"]["failure_stage"] == "planning"


@pytest.mark.parametrize("query,subjects", [
    ("How do BS-MS fees compare to M.Sc. fees?", ("BS-MS", "M.Sc")),
    ("Which has lower fees, BS-MS or M.Sc.?", ("BS-MS", "M.Sc")),
    ("Compare BS-MS, M.Sc. and B.Tech. fees.", ("BS-MS", "M.Sc", "B.Tech")),
])
def test_comparison_shared_attribute_preserved(query, subjects):
    parts = comparison_parts(query)
    assert len(parts) == len(subjects)
    assert all(subject in part and "fees" in part.lower() for subject, part in zip(subjects, parts))


def test_comparison_planner_retains_explicit_programme_entities():
    graph = graph_with([])
    graph.pipeline.planner.plan_turn = lambda *args: {
        "safety": "safe", "intent": "public_rag", "sub_queries": [
            {"query": "Compare programme fees", "folders": ["admissions"], "entities": {}}
        ],
    }
    query = "Compare BS-MS Data Science and M.Sc. Data Science fees."
    plan = graph._n_plan_turn({"query": query})["folder_plan"]
    assert plan["original_query"] == query
    assert [part["entities"]["program_name"] for part in plan["sub_queries"]] == [
        "BS-MS Data Science", "M.Sc. Data Science"
    ]


def test_comparison_does_not_split_programme_name_or_shared_facets():
    assert comparison_parts(
        "Compare B.Tech Mathematics and Computing vs B.Tech ICT fees."
    ) == ["fees B.Tech Mathematics and Computing", "fees B.Tech ICT"]
    assert comparison_parts(
        "Compare B.Tech ICT vs B.Tech MnC vs B.Tech EVD in terms of seats and fees."
    ) == [
        "seats and fees B.Tech ICT", "seats and fees B.Tech MnC", "seats and fees B.Tech EVD",
    ]
    assert comparison_parts(
        "Compare B.Tech ICT vs B.Tech MnC seats and fees for Autumn 2026-27."
    ) == [
        "seats and fees for Autumn 2026-27 B.Tech ICT",
        "seats and fees for Autumn 2026-27 B.Tech MnC",
    ]
