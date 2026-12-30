from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.generation.answer_generator import _answer_provider
from pipeline.guardrails.query_guardrail import Verdict
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.registration_evidence import registration_context, registration_request

QUERY = "I failed one compulsory course in semester 5. Can I register for all semester 6 courses?"


def policy(programme="btech-ict", **extra):
    return [dict(chunk_id=str(i), authorization=["public"], applicability_scope="curriculum",
                 programme_id=programme, title="Academic Requirements", h2="Course Load", h3=heading, text=text,
                 relative_path=programme + ".md", start_line=i, end_line=i + 1, **extra)
            for i, (heading, text) in enumerate([
                ("1.2 Eligibility for Course Registration", "A backlog may change the prescribed course set."),
                ("5.1 Repeating a Failed Course", "A failed course is a backlog and must be repeated."),
                ("3.1 Regular Semesters", "Regular semester load limits apply."),
                ("3.2 Summer Semester", "Summer rules apply."),
            ], 1)]


def pipeline(rows):
    return NS(retriever=NS(bm25=NS(chunks=rows)), builder=ContextBuilder(),
              planner=NS(plan_turn=Mock(side_effect=ValueError("bad JSON"))))


@pytest.mark.parametrize("unified", ["true", "false"])
@pytest.mark.parametrize("planner_error", [False, True])
def test_registration_reaches_generation(monkeypatch, unified, planner_error):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", unified)
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = pipeline(policy())
    if not planner_error:
        graph.pipeline.planner.plan_turn = Mock(return_value={
            "intent": "public_rag", "safety": "safe", "sub_queries": [
                {"query": QUERY, "folders": ["academics"], "entities": {}}]})
    graph.guardrail = NS(classify=lambda *a, **kw: Verdict.SAFE)
    graph.wellness = NS(check=lambda *a, **kw: False)
    graph.classifier = NS(classify=lambda *a, **kw: dict(type="PUBLIC", target=None, record_fields=[], intent="RAG"))
    graph.generator = NS(generate=Mock(return_value="Registration [1]."))
    graph._graph = graph._build_graph()
    scope = NS(programme_id="btech-ict", branch_id="ICT", degree_level="UG", current_semester=6,
               admission_year=2024, document_is_eligible=lambda m: "M.Tech" not in m["title"])
    graph.chat(QUERY, request_context=NS(identity=NS(erp_id="202401001", role="student", dept=None, email=None),
               academic_scope=scope, effective_role="student", tracking_flags={}, pulse_write_only=False))
    call = graph.generator.generate.call_args.kwargs
    context = call["context"]
    assert call["query"] == QUERY
    assert _answer_provider(call["plan"], False, QUERY) == "gemini"
    assert all(x in context for x in ("prescribed course set", "must be repeated", "load limits"))
    assert "Summer rules" not in context


@pytest.mark.parametrize("query", [
    "Can I take all my courses with a backlog?",
    "I'm on probation. Can I enroll in next semester's subjects?",
    "If I get an F grade can I register for the full load?",
])
def test_applicable_policy_only(query):
    scope = NS(programme_id="btech-evd", document_is_eligible=lambda m: m.get("eligible", True))
    result = registration_context(pipeline(policy() + policy("btech-evd")), query, scope)
    assert {h["metadata"]["programme_id"] for h in result["chunks"]} == {"btech-evd"}
    for change in (dict(is_latest=False), dict(eligible=False), dict(authorization=["faculty"])):
        rows = policy("btech-evd")
        rows[0].update(change)
        assert registration_context(pipeline(rows), query, scope) is None
    assert registration_context(pipeline(policy()), query, None) is None


@pytest.mark.parametrize("query", [
    "I failed to register for a course this semester.",
    "Can I register for summer courses with a backlog?",
    "How many courses do I take in semester 5?",
    "I failed to register for the placement exams this semester",
])
def test_unrelated_requests_keep_normal_search(query):
    assert not registration_request(query)
