from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.guardrails.query_guardrail import Verdict
from pipeline.retrieval.academic_guidance import attendance_answer, attendance_policy, attendance_request, recommend_electives

ADVICE = "Which electives should I choose if I want to pursue a career in artificial intelligence and machine learning?"
ATTENDANCE = "I have attended 18 out of 26 lectures. How many consecutive lectures must I attend to meet the minimum attendance requirement?"


def slot(code, name, category="Technical Elective", year="2026-27"):
    return dict(relative_path=f"data/academics/timetable/winter/{year}/Slot_5.md",
                title="Winter electives", start_line=2, end_line=5,
                authorization=["faculty", "student"], applicability_scope="global",
                text=f"Course code: {code}. Course: {name}. Category: {category}. Instructor(s): Example.")


def student():
    return NS(identity=NS(erp_id="202401010", role="student", dept=None, email=None),
              academic_scope=NS(document_is_eligible=lambda m: m["applicability_scope"] == "global"),
              effective_role="student", tracking_flags={}, pulse_write_only=False)


@pytest.mark.parametrize("planner", ["true", "false"])
def test_approved_academic_questions_work_without_provider(monkeypatch, planner):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", planner)
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    monkeypatch.setenv("CURRENT_SEMESTER_LABEL", "Winter 2026-27")
    graph = AuraChatGraph.__new__(AuraChatGraph)
    rows = [slot("AA111", "Machine Learning"), slot("AA112", "Machine Learning", "Core"),
            slot("AA113", "Deep Learning", year="2025-26"), slot("AA114", "Thermodynamics")]
    graph.pipeline = NS(planner=NS(plan_turn=Mock(side_effect=ValueError("bad JSON"))),
                        retriever=NS(bm25=NS(chunks=rows)))
    graph.guardrail = NS(classify=lambda *a, **kw: Verdict.SAFE)
    graph.wellness = NS(check=lambda *a, **kw: False)
    graph.classifier = NS(classify=lambda *a, **kw: dict(type="PUBLIC", target=None, record_fields=[], intent="RAG"))
    graph._graph = graph._build_graph()
    result = graph.chat(ADVICE, request_context=student())
    assert "AA111" in result["answer"] and result["sources"]
    assert all(code not in result["answer"] for code in ("AA112", "AA113", "AA114"))
    answer = graph.chat(ATTENDANCE, request_context=student())["answer"]
    assert "1 class" in answer and "19/27" in answer and "70.37%" in answer
    hypothetical = "If I attended 18 out of 26 classes, how many more classes do I need to attend?"
    assert "19/27" in graph.chat(hypothetical, request_context=student())["answer"]


def test_elective_scope_and_other_subjects(monkeypatch):
    monkeypatch.setenv("CURRENT_SEMESTER_LABEL", "Winter 2026-27")
    rows = [slot("AB123", "Network Security"), slot("AB124", "Deep Learning")]
    question = "Suggest electives for cybersecurity"
    assert recommend_electives(question, rows, None) is None
    ctx = student()
    result = recommend_electives(question, rows, ctx)
    assert "AB123" in result["answer"] and "AB124" not in result["answer"]
    rows[0]["applicability_scope"] = "curriculum"
    assert recommend_electives(question, rows, ctx) is None
    ctx.academic_scope = None
    assert recommend_electives(ADVICE, rows, ctx) is None


@pytest.mark.parametrize("q,expected", [
    ("18/26 attended. How many more classes for 80%?", "14 classes"),
    ("Attendance 18/26. How many to reach 75 percent?", "6 classes"),
    ("Attendance 7/10. How many to reach 70%?", "already meet"),
    ("Attendance 1/3. How many more classes do I need?", "4 classes"),
    ("Attendance 36/50. How many more classes do I need?", "20 classes"),
    ("Attendance 36/50. How many more classes do I need?", "already meet the 70% target"),
    ("Attendance 36/50. How many more classes do I need?", "F grade"),
])
def test_attendance(q, expected):
    assert expected in attendance_answer(q)["answer"]


@pytest.mark.parametrize("q", ["How many more for SC435 if attendance is 18/26?",
                              "Attendance 18/26 how many can I skip?", "Attendance 4/3 how many more?",
                              "What is my attendance?", "Attendance 18/26 how many to reach 75% or 80%?",
                              "I missed 18/26 classes. How many more do I need to attend?"])
def test_other_questions_stay_on_normal_path(q):
    assert attendance_answer(q) is None


@pytest.mark.parametrize("q", ["What is the attendance policy?", "What is the minimum attendance required at DAU?",
                               "attendance rules"])
def test_the_rule_itself_comes_from_the_documents(q):
    assert attendance_policy(q) and attendance_request(q)
    assert attendance_answer(q) is None


def test_a_question_about_a_students_own_record_is_not_the_rule():
    assert not attendance_request("What is my attendance?")
