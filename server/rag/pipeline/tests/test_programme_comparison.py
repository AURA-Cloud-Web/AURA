from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.generation.answer_generator import _answer_provider
from pipeline.guardrails.query_guardrail import Verdict
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.programme_comparison import comparison_context

QUERY = "What is the difference between MTech ICT and BTech ICT in terms of eligibility, curriculum and duration?"


def page(ident, title, heading, text, admission=False):
    folder = "admissions" if admission else "academics/programs_of_study"
    return dict(chunk_id=ident, relative_path=f"data/{folder}/{title}.md", title=title, h2=heading,
                text=text, authorization=["public"], start_line=1, end_line=10)


def catalogue():
    return [
        page("ug", "Undergraduate Admissions", "Intake", "B.Tech (ICT) and B.Tech (EVD)", True),
        page("entry", "Undergraduate Admissions", "Eligibility", "Passed Class XII with Mathematics and Physics.", True),
        page("pg", "M.Tech (ICT)", "Eligibility", "Qualifying degree with marks depending on the GATE route.", True),
        page("a", "M.Tech (ICT)", "Program Overview", "A two-year postgraduate programme."),
        page("b", "B.Tech (ICT)", "Program Overview", "A four-year undergraduate programme."),
        page("c", "B.Tech (ICT)", "Program Structure", "Foundation courses, electives and internships. " * 3),
        page("d", "M.Tech (ICT)", "Program Structure", "Specialization courses and major research projects. " * 3),
        page("e", "B.Tech (ICT)", "Registration", "Register for at least three courses."),
    ]


def pipeline(rows):
    return NS(retriever=NS(bm25=NS(chunks=rows)), builder=ContextBuilder(),
              planner=NS(plan_turn=Mock(side_effect=ValueError("bad JSON"))))


@pytest.mark.parametrize("unified", ["true", "false"])
def test_explicit_catalogue_comparison_survives_student_scope_and_planner_failure(monkeypatch, unified):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", unified)
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = pipeline(catalogue())
    graph.guardrail = NS(classify=lambda *a, **kw: Verdict.SAFE)
    graph.wellness = NS(check=lambda *a, **kw: False)
    graph.classifier = NS(classify=lambda *a, **kw: dict(type="PUBLIC", target=None, record_fields=[], intent="RAG"))
    graph.generator = NS(generate=Mock(return_value="Comparison [1]."))
    graph._graph = graph._build_graph()
    scope = NS(programme_id="btech-ict", branch_id="ICT", degree_level="UG", current_semester=6,
               admission_year=2024, document_is_eligible=lambda m: "M.Tech" not in m["title"])
    graph.chat(QUERY, request_context=NS(identity=NS(erp_id="202401001", role="student", dept=None, email=None),
               academic_scope=scope, effective_role="student", tracking_flags={}, pulse_write_only=False))
    call = graph.generator.generate.call_args.kwargs
    context = call["context"]
    assert call["query"] == QUERY
    assert _answer_provider(call["plan"], False, QUERY) == "gemini"
    assert all(s in context for s in ("two-year", "four-year", "Class XII", "GATE", "Foundation", "Specialization"))
    assert "Register" not in context
    assert len({s["path"] for s in call["evidence_sources"]}) == 4


def test_shared_admissions_need_explicit_membership_and_public_sources():
    rows = catalogue()
    for change in (dict(authorization=["student"]), dict(is_latest=False), dict(text="BTech EVD")):
        assert comparison_context(pipeline([{**rows[0], **change}, *rows[1:]]), QUERY) is None
    for extra in (" for Gujarat", " for 2025", " and my eligibility", " and fees"):
        assert comparison_context(pipeline(rows), QUERY[:-1] + extra) is None


def test_another_pair_and_subset_of_facets():
    rows = [page("x", "B.Tech (EVD)", "Overview", "A four-year programme."),
            page("y", "M.Sc (IT)", "Overview", "A two-year programme.")]
    result = comparison_context(pipeline(rows), "Compare the duration of MSc IT and BTech EVD.")
    assert [hit["id"] for hit in result["chunks"]] == ["y", "x"]


def test_schedule_span_requires_contiguous_headings_and_yields_to_explicit_duration():
    rows = [dict(page(str(i), "B.Tech (EVD)", "Courses", "Course details"), h3=f"Semester {i}")
            for i in ("I", "II", "III")]
    other = page("x", "M.Sc (IT)", "Overview", "A two-year programme.")
    query = "Compare BTech EVD vs MSc IT in terms of duration."
    assert comparison_context(pipeline([rows[0], rows[2], other]), query) is None
    assert "Published schedule headings" in comparison_context(pipeline([*rows, other]), query)["context"]
    stated = page("years", "B.Tech (EVD)", "Overview", "A four-year programme.")
    result = comparison_context(pipeline([*rows, other, stated]), query)
    assert "four-year" in result["context"] and "Published schedule" not in result["context"]
