from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.guardrails.query_guardrail import Verdict
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.course_policy_comparison import policy_context

CODES = "IT559 IT549 IT567 IT568 IT504 IE406 IE411 IT595".split()
QUERY = ("Compare the course policies of IT559, IT549, IT567, IT568, IT504, IE406, IE411 "
         "and IT595, including assessment weightage and recommended textbooks.")


def rows(code, term="winter/2026-27"):
    path = f"data/academics/course policies/{term}/{code}.md"
    base = dict(relative_path=path, title=code, course_code=code, applicability_scope="course",
                authorization=["student", "faculty"], h1=code)
    return [
        dict(base, chunk_id=path + "a", h2="Evaluation / Grading Scheme", start_line=5, end_line=9,
             text=f"Tentative\nComponent: {code} project. Weightage: 20 marks."),
        dict(base, chunk_id=path + "b", h2="Textbooks and References", start_line=11, end_line=14,
             text=f"{code} book for {term}"),
    ]


def pipeline(chunks):
    return NS(builder=ContextBuilder(), retriever=NS(bm25=NS(chunks=chunks)),
              planner=NS(plan_turn=Mock(side_effect=ValueError("bad JSON"))))


def scope():
    return NS(programme_id="btech-ict", branch_id="ICT", degree_level="UG", current_semester=6,
              admission_year=2024, document_is_eligible=lambda m: m["applicability_scope"] == "course")


@pytest.mark.parametrize("unified", ["false", "true"])
def test_original_codes_reach_generator_after_planner_failure(monkeypatch, unified):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", unified)
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = pipeline(rows("IT559", "autumn/2026-27") + [
        m for code in reversed(CODES) for m in rows(code, "winter/2025-26" if code == "IT568" else "winter/2026-27")])
    graph.guardrail = NS(classify=lambda *a, **kw: Verdict.SAFE)
    graph.wellness = NS(check=lambda *a, **kw: False)
    graph.classifier = NS(classify=lambda *a, **kw: dict(type="PUBLIC", target=None, record_fields=[], intent="RAG"))
    graph.generator = NS(generate=Mock(return_value="Course policies [1]."))
    graph._graph = graph._build_graph()
    graph.chat(QUERY, request_context=NS(identity=NS(erp_id="202401010", role="student", dept=None, email=None),
               academic_scope=scope(), effective_role="student", tracking_flags={}, pulse_write_only=False))
    call = graph.generator.generate.call_args.kwargs
    assert call["query"] == QUERY and call["plan"]["requires_complete_list"]
    assert len({s["path"] for s in call["evidence_sources"]}) == 8
    context = call["context"]
    assert context.count("<doc ") == 8 and "autumn" not in context
    assert "IT568 — Winter 2025-26" in context
    assert context.count("Tentative") == 8
    for i, code in enumerate(CODES):
        doc = context.split("<doc ")[i + 1]
        assert code + " project. Weightage: 20 marks" in doc and code + " book" in doc


def test_course_policy_access_and_year():
    p = pipeline(rows("AA123") + rows("BB234") + rows("BB234", "winter/2024-25"))
    query = "Textbooks for AA-123 and BB 234"
    assert policy_context(p, query, "guest", None) is None
    assert policy_context(p, query, "student", None) is None
    assert policy_context(p, query, "student", NS(document_is_eligible=lambda m: False)) is None
    assert policy_context(p, query + " in Winter 2025-26", "student", scope()) is None
    result = policy_context(p, query + " in Winter 2024-25", "student", scope())
    assert "BB234 book" in result["context"] and "AA123" not in result["context"]
    assert result["citation_map"] == {1: 0}
    assert result["sources"][0]["start_line"] == 11
    assert policy_context(p, "Compare AA123 and BB234 reviews", "student", scope()) is None
    assert policy_context(p, "Textbooks for AA123", "student", scope()) is None
