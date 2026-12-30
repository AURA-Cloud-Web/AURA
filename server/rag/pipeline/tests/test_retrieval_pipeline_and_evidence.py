"""Tests for retrieval pipeline, curriculum/faculty evidence, comparisons, multi-question merging, and LangChain adapters."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.guardrails.query_guardrail import Verdict
from pipeline.langchain_runtime import AuraChatModel, invoke_provider
from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.retrieval import artifacts, multi_query, retrieval_pipeline as rp
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.comparisons import answer, comparison_parts
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.langchain_retrievers import (
    HybridRetriever,
    compress_candidates,
    diversify,
)
from pipeline.retrieval.multi_query import generate_queries, merge_ranked
from pipeline.retrieval.reranker import Reranker, semester_numbers
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
from pipeline.sampling import answer_top_p
from pipeline.tests.helpers_rag import build_bm25_corpus
from pipeline.token_budget import TokenBudget

# ── Curriculum & course-file evidence ────────────────────────────────────────

ICT_POLICY = "data/academics/academic_requirements/academic_requirements_for_btech_ict_program_2021_22.md"
EVD_SYLLABUS = "data/academics/programs_of_study/undergraduate_programs/btech_evd.md"
FOUNDATION_QUESTION = "How many credits are allocated to compulsory foundation courses in B.Tech ICT?"
COURSE_QUESTION = "What is Embedded Hardware Design in Semester IV about?"
CREDIT_QUESTION = "How many credits is IE402 Optimization in Autumn 2026–27?"
CREDIT_POLICY = "data/academics/course policies/autumn/2026-27/IE402_Optimization_Autumn25.md"
COURSE_FILE_QUESTION = "Course file of IE402 Optimization"


@pytest.fixture
def curriculum_pipeline(tmp_path, monkeypatch):
    monkeypatch.setenv("AURA_MULTI_QUERY_ENABLED", "false")
    monkeypatch.setenv("AURA_MMR_ENABLED", "false")
    monkeypatch.setenv("AURA_COMPRESSION_ENABLED", "false")

    def row(chunk_id, path, title, text, line, **extra):
        return {
            "chunk_id": chunk_id, "relative_path": path, "title": title,
            "text": text, "authorization": ["public"], "start_line": line,
            "end_line": line, **extra,
        }

    policy = row("policy", ICT_POLICY, "B.Tech ICT Requirements", "90 foundation credits", 91,
                 programme_id="btech-ict", h2="9. Award of Degree", category="policies",
                 applicability_scope="curriculum")
    objective = row("objective", EVD_SYLLABUS, "B.Tech EVD", "Course Objective: Verilog HDL and peripherals.", 534,
                    programme_id="btech-evd", course_code="RS232", h3="EL203 Embedded Hardware Design (3-0-2-4)")
    schedule = row("schedule", EVD_SYLLABUS, "Semester IV courses", "EL203 Embedded Hardware Design, four credits.", 165,
                   programme_id="btech-evd", course_code="EL203", h3="Semester IV", applicability_scope="curriculum")
    credits = row("credits", CREDIT_POLICY, "IE402 Optimization Autumn Semester 2026-27",
                  "Field: **Course Code**. Details: IE402.\nField: **Credits**. Details: 3-0-2-4 (L-T-P-Cr).", 24,
                  h2="Course Overview", course_code="IE402", academic_year="2026-27",
                  is_latest=False, applicability_scope="course", authorization=["student", "faculty"])
    other_term = {
        **credits, "chunk_id": "winter", "is_latest": True, "title": "IE402 Optimization Winter 2026-27",
        "relative_path": "data/academics/course policies/winter/2026-27/IE402_Optimization_Winter2026-27.md",
        "text": "Field: **Credits**. Details: 2-0-2-3 (L-T-P-Cr).",
    }
    restricted_credits = {
        **credits, "chunk_id": "restricted-credits", "authorization": ["superadmin"],
        "text": "Field: **Credits**. Details: 3-0-0-3 (L-T-P-Cr).",
    }
    restricted = {**policy, "chunk_id": "private", "authorization": ["superadmin"]}

    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = NS(bm25=build_bm25_corpus(
        tmp_path, [restricted, schedule, policy, objective, other_term, restricted_credits, credits]
    ))
    pipeline.entity_retriever = None
    pipeline.chunk_by_coordinate = {}
    pipeline.builder = ContextBuilder()
    pipeline.planner = NS(plan=lambda *args: {"entities": {}, "retrieval_intent": "general"})
    pipeline.reranker = NS(rerank=lambda **kwargs: list(reversed(kwargs["results"])))
    pipeline._should_speculate = lambda question: False
    pipeline._retrieve_dual_path = lambda *args, **kwargs: [{"id": "schedule", "metadata": schedule}]
    return pipeline


@pytest.mark.parametrize(("question", "phrase", "path", "line"), [
    (FOUNDATION_QUESTION, "90 foundation credits", ICT_POLICY, 91),
    ("What are the foundation credits for B.Tech (ICT)?", "90 foundation credits", ICT_POLICY, 91),
    (COURSE_QUESTION, "Verilog HDL", EVD_SYLLABUS, 534),
    ("What topics does EL203 cover?", "Verilog HDL", EVD_SYLLABUS, 534),
])
def test_legacy_guest_context_recovers_curriculum_section(curriculum_pipeline, question, phrase, path, line):
    with ContextThreadPoolExecutor(max_workers=2) as curriculum_pipeline.executor:
        out = curriculum_pipeline.get_context(question, user_role="guest")
    assert phrase in out["context"].split("</doc>")[0]
    source = out["sources"][0]
    assert source["path"] == path and source["start_line"] <= line <= source["end_line"]


def test_single_programme_policy_excludes_only_inapplicable_curriculum(curriculum_pipeline):
    baseline_retrieve = curriculum_pipeline._retrieve_dual_path
    generic = {
        "id": "generic", "metadata": {
            "title": "General university academic policy", "text": "A credit represents academic work.",
            "applicability_scope": "global", "authorization": ["public"],
        },
    }
    curriculum_pipeline._retrieve_dual_path = lambda *args, **kwargs: [*baseline_retrieve(*args, **kwargs), generic]
    with ContextThreadPoolExecutor(max_workers=2) as curriculum_pipeline.executor:
        out = curriculum_pipeline.get_context(FOUNDATION_QUESTION, user_role="guest")
    assert [chunk["id"] for chunk in out["chunks"]] == ["policy", "generic"]
    assert out["sources"][0]["path"] == ICT_POLICY
    assert out["citation_map"][1] == 0


def test_multi_entity_plan_keeps_both_programmes(curriculum_pipeline):
    curriculum_pipeline.planner.plan = lambda *args: {"entities": {}, "retrieval_intent": "general", "multi_entity_query": True}
    with ContextThreadPoolExecutor(max_workers=2) as curriculum_pipeline.executor:
        out = curriculum_pipeline.get_context(FOUNDATION_QUESTION, user_role="guest")
    assert {chunk["id"] for chunk in out["chunks"]} == {"policy", "schedule"}


@pytest.mark.parametrize("question", [
    "What is the minimum CPI to graduate with the RAS Minor degree?",
    "What does HSSE stand for in curriculum context?",
    "What are the foundation credits for B.Tech EVD?",
    "What are the foundation credits for the B.Tech ICT RAS minor?",
    "Compare foundation credits in B.Tech ICT and M.Tech ICT",
    "How many foundation credits are required for B.Tech ICT in 2020?",
    "How many foundation credits are required by the latest B.Tech ICT curriculum?",
    "How many credits does EL203 carry?",
    "What is Embedded Hardware Design in Semester V about?",
    "What does Embedded Hardware Design cover in M.Tech ICT?",
])
def test_curriculum_section_does_not_override_other_requests(curriculum_pipeline, question):
    assert curriculum_pipeline._curriculum_evidence(question, ["public"], None) is None


def test_curriculum_section_requires_public_access(curriculum_pipeline):
    assert curriculum_pipeline._curriculum_evidence(FOUNDATION_QUESTION, ["superadmin"], None) is None


def test_named_course_credit_uses_the_requested_term_before_broad_search(curriculum_pipeline):
    curriculum_pipeline.planner.plan = lambda *args: pytest.fail("eligible course credit entry should bypass broad search")
    result = curriculum_pipeline.get_context(CREDIT_QUESTION, user_role="student")
    assert "3-0-2-4 (L-T-P-Cr)" in result["context"] and "2-0-2-3" not in result["context"]
    assert [chunk["id"] for chunk in result["chunks"]] == ["credits"]
    assert result["sources"][0]["path"] == CREDIT_POLICY and result["sources"][0]["start_line"] == 24


@pytest.mark.parametrize(("role", "question"), [
    ("guest", CREDIT_QUESTION),
    ("student", "How many credits is IE402 Optimization in Autumn 2027–28?"),
    ("student", "How many credits is IE402 Optimization in Autumn 2026–27 and Winter 2026–27?"),
    ("student", "How many credits are required before taking IE402 Optimization in Autumn 2026–27?"),
])
def test_course_credit_lookup_preserves_access_and_term_constraints(curriculum_pipeline, role, question):
    with ContextThreadPoolExecutor(max_workers=2) as curriculum_pipeline.executor:
        result = curriculum_pipeline.get_context(question, user_role=role)
    assert [chunk["id"] for chunk in result["chunks"]] == ["schedule"]


@pytest.mark.parametrize("question", [COURSE_FILE_QUESTION, "Show the latest course policy for IE402"])
def test_course_file_request_returns_latest_available_offering(curriculum_pipeline, question):
    result = curriculum_pipeline.get_context(question, user_role="student")
    assert result["course_file"] is True
    assert [chunk["id"] for chunk in result["chunks"]] == ["winter"]
    assert result["sources"][0]["title"] == "IE402 Optimization Winter 2026-27"


def test_course_file_request_returns_a_citation_before_generation(curriculum_pipeline):
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = curriculum_pipeline
    result = graph._n_public_rag({
        "query": "Show me the course file for IE402 Optimization in Autumn 2026–27",
        "query_type": "PUBLIC", "history": [], "request_context": NS(effective_role="student"),
    })["result"]
    assert result["answer"] == "Open the citation to view **IE402 Optimization Autumn Semester 2026-27**."
    assert len(result["sources"]) == 1 and result["sources"][0]["path"] == CREDIT_POLICY


@pytest.mark.parametrize(("role", "question"), [
    ("guest", COURSE_FILE_QUESTION),
    ("student", "Course file of IE402 Optimization in Autumn 2027–28"),
    ("student", "Course file of IE402 Optimization in 2025"),
    ("student", "Course file of IE402 and also tell me the course credits"),
    ("student", "Course file of IE402 or MC311"),
])
def test_course_file_lookup_preserves_access_and_falls_back_on_other_requests(curriculum_pipeline, role, question):
    with ContextThreadPoolExecutor(max_workers=2) as curriculum_pipeline.executor:
        result = curriculum_pipeline.get_context(question, user_role=role)
    assert not result.get("course_file")
    assert [chunk["id"] for chunk in result["chunks"]] == ["schedule"]


@pytest.mark.parametrize(("question", "included", "excluded"), [
    ("Course file for IE402", "Section A: Ada Rao; Section B: Kim Shah", "Other Teacher"),
    ("Who teaches IE402 section B?", "Section B: Kim Shah", "Ada Rao"),
    ("Who is the instructor for IE402 Sec A?", "Section A: Ada Rao", "Kim Shah"),
    ("Course file for IE402 Section C", "No assignment listed for Section C", "Section C: Ada"),
])
def test_course_response_uses_cited_section_assignments(curriculum_pipeline, question, included, excluded):
    row = next(c for c in curriculum_pipeline.retriever.bm25.chunks if c["chunk_id"] == "winter")
    row["faculty_name"] = ["Other Teacher"]
    row["text"] += ("\nField: **Instructor(s)**. Details: Section A: Ada Rao; Section B: Kim Shah."
                    "\nField: **Slot**. Details: 8.")
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = curriculum_pipeline
    result = graph._n_public_rag({
        "query": question, "query_type": "PUBLIC", "history": [], "request_context": NS(effective_role="student"),
    })["result"]
    assert included in result["answer"] and excluded not in result["answer"]
    assert "**Slot** — 8" in result["answer"]
    assert result["sources"][0]["path"] == row["relative_path"]


def test_planned_assignment_keeps_access_checks(curriculum_pipeline, monkeypatch):
    from pipeline.retrieval.planned_retrieval import retrieve_planned

    monkeypatch.setattr(artifacts, "require_bundle", lambda: None)
    curriculum_pipeline.entity_retriever = NS()
    row = next(c for c in curriculum_pipeline.retriever.bm25.chunks if c["chunk_id"] == "winter")
    row["text"] += "\nField: **Instructor(s)**. Details: Ada Rao.\nField: **Slot**. Details: 8."
    question = "Who teaches IE402?"
    result = retrieve_planned(curriculum_pipeline, {"sub_queries": [{"query": question}]}, user_role="faculty")
    assert result["course_file"] and "Ada Rao" in result["context"]
    assert curriculum_pipeline._course_file_evidence(question, ["public"], None) is None
    assert curriculum_pipeline._course_file_evidence("Who teaches IE402 Autumn 2026-27?", ["student"], None) is None


def test_slot_only_assignment_uses_matching_row_and_never_offers_a_policy(curriculum_pipeline, tmp_path):
    slot = {
        "chunk_id": "slot", "category": "Academics - Teaching Assignments",
        "relative_path": "data/academics/timetable/winter/2026-27/Slot_6.md",
        "title": "Winter 2026-27 Slot 6", "semester": "Winter", "academic_year": "2026-27",
        "authorization": ["student", "faculty"], "start_line": 15, "end_line": 20,
        "text": "Course code: IT549. Course: Deep Learning. Category: Elective. Instructor(s): Other Teacher.\n"
                "Course code: IT568. Course: GenAI for Software Engineering. Category: Elective. Instructor(s): Saurabh Tiwari.",
    }
    path = tmp_path / "roster.json"
    path.write_text(json.dumps([*curriculum_pipeline.retriever.bm25.chunks, slot]))
    curriculum_pipeline.retriever.bm25 = BM25Retriever(path)
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = curriculum_pipeline
    result = graph._n_public_rag({
        "query": "Who teaches IT568?", "query_type": "PUBLIC", "history": [], "request_context": NS(effective_role="student"),
    })["result"]
    assert "Saurabh Tiwari" in result["answer"] and "Other Teacher" not in result["answer"]
    assert result["sources"][0]["path"] == slot["relative_path"]
    assert curriculum_pipeline._course_file_evidence("Who teaches IT568?", ["public"], None) is None
    assert curriculum_pipeline._course_file_evidence("Course file for IT568", ["student"], None) is None


@pytest.mark.parametrize(("question", "expected"), [
    ("Optimizatoin course file", "winter"),
    ("Show me the course policy for Optimization in Autumn 2026-27", "credits"),
    ("IE402 syllabus", "winter"),
    ("Is gradient descent part of the IE402 syllabus?", None),
    ("Syllabus of IE402, does it include linear programming?", None),
    ("Opt course file", None),
    ("Optimization course file and tell me the credits", None),
    ("Optimization Winter 2024-25 course file", None),
])
def test_title_lookup(curriculum_pipeline, question, expected):
    lookup = curriculum_pipeline._course_file_evidence
    hit = lookup(question, ["student"], None)
    assert (hit and hit["id"]) == expected
    assert lookup(question, ["public"], None) is None


def test_typo_in_course_title_and_ambiguity(curriculum_pipeline):
    lexical = curriculum_pipeline.retriever.bm25
    winter = next(row for row in lexical.chunks if row["chunk_id"] == "winter")
    winter.update(h1="SC426: Measure Theoretic Probability", course_code="SC426")
    lookup = curriculum_pipeline._course_file_evidence
    query = "Measure theoritic probability course file"
    assert lookup(query, ["student"], None)["id"] == "winter"
    lexical.chunks.append({**winter, "course_code": "SC427", "chunk_id": "other"})
    assert lookup(query, ["student"], None) is None


@pytest.mark.parametrize("verified", [True, False])
def test_planned_student_course_file_preserves_original_title(curriculum_pipeline, monkeypatch, verified):
    monkeypatch.setattr(artifacts, "require_bundle", lambda: None)
    curriculum_pipeline.entity_retriever = NS()
    row = next(c for c in curriculum_pipeline.retriever.bm25.chunks if c["chunk_id"] == "winter")
    row.update(h1="SC426: Measure Theoretic Probability", course_code="SC426",
               title="SC426 Measure Theoretic Probability Winter 2026-27")
    row["text"] += "\nField: **Instructor(s)**. Details: Arnab Bhabak.\nField: **Slot**. Details: 3."
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = curriculum_pipeline
    scope = NS(programme_id="btech-ict", degree_level="ug", admission_year=2024,
               document_is_eligible=lambda meta: meta["applicability_scope"] == "course")
    plan = {"intent": "public_rag", "sub_queries": [{"query": "Probability and measure theory"}]}
    result = graph._n_public_rag({
        "query": "Measure theoritic probability course file", "query_type": "PUBLIC",
        "folder_plan": plan, "history": [], "request_context": NS(effective_role="student"),
        "academic_scope": scope if verified else None,
    })["result"]
    assert "original_query" not in plan
    if verified:
        assert "Arnab Bhabak" in result["answer"] and "SC426" in result["answer"]
        assert result["sources"][0]["path"] == row["relative_path"]
    else:
        assert result["failure_reason"] == "ACADEMIC_SCOPE_UNAVAILABLE"
        assert "Arnab" not in result["answer"] and result["sources"] == []


# ── Faculty profile evidence ─────────────────────────────────────────────────


@pytest.fixture
def faculty_pipeline(tmp_path, monkeypatch):
    for setting in ("MULTI_QUERY", "MMR", "COMPRESSION"):
        monkeypatch.setenv(f"AURA_{setting}_ENABLED", "false")

    def row(chunk_id, person, heading, text, path, **extra):
        return {
            "chunk_id": chunk_id, "title": person, "faculty_name": person,
            "h2": heading, "text": text, "relative_path": path,
            "authorization": ["public"], "document_type": "faculty",
            "start_line": 21, "end_line": 26, **extra,
        }

    desai_path = "data/faculty/adjunct/adjunct_faculty_nikita_desai.md"
    education = row("education", "Nikita Desai", "Education", "PhD (Design), DA-IICT Gandhinagar", desai_path)
    desai = row("desai", "Nikita Desai", "Contact Information", "Email: nikita_d@dau.ac.in", desai_path)
    das = row("das", "Purbasha Das", "Contact Information", "Email: purbasha_das@daiict.ac.in",
              "data/faculty/regular/faculty_purbasha_das.md")
    anand = row("anand", "Pritam Anand", "Specialization", "Support Vector Machines, Quantile Regression",
                "data/faculty/regular/faculty_pritam_anand.md")
    biography = row("biography", "Nikita Desai", "Biography", "Dr. Nikita Desai is a faculty member at DAU.",
                    desai_path)
    unrelated = row("project", "Pritam Anand", "Specialization", "Satellite observations and wave heights",
                    "data/research/sponsored_research_projects.md", document_type="research")
    restricted = {**desai, "chunk_id": "private", "authorization": ["superadmin"]}

    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.faculty_names = ["Nikita Desai", "Pritam Anand", "Purbasha Das"]
    pipeline.retriever = NS(bm25=build_bm25_corpus(tmp_path, [restricted, unrelated, education, desai, das, anand, biography]))
    pipeline.entity_retriever = None
    pipeline.chunk_by_coordinate = {}
    pipeline.builder = ContextBuilder()
    pipeline.planner = NS(plan=lambda *args: {"entities": {}, "retrieval_intent": "general"})
    pipeline.reranker = NS(rerank=lambda **kwargs: list(reversed(kwargs["results"])))
    pipeline._should_speculate = lambda question: False
    pipeline._retrieve_dual_path = lambda *args, **kwargs: [{"id": "project", "metadata": unrelated}]
    return pipeline


def test_exact_faculty_identity_uses_authorized_biography(faculty_pipeline):
    hit = faculty_pipeline._faculty_profile_evidence("Who is Nikita Desai?", {"public"}, None)
    assert hit is not None
    assert hit["metadata"]["h2"] == "Biography"
    assert faculty_pipeline._faculty_profile_evidence(
        "Who is Nikita Desai and what are her publications?", {"public"}, None,
    ) is None


@pytest.mark.parametrize(("query", "phrase", "suffix"), [
    ("What is Dr. Purbasha Das’s email address?", "purbasha_das@daiict.ac.in", "faculty_purbasha_das.md"),
    ("How can I contact Dr. Nikita Desai at DAU?", "nikita_d@dau.ac.in", "adjunct_faculty_nikita_desai.md"),
    ("What was Dr. Nikita Desai's PhD subject?", "PhD (Design)", "adjunct_faculty_nikita_desai.md"),
    ("At which institute did Dr. Nikita Desai obtain her PhD?", "DA-IICT Gandhinagar", "adjunct_faculty_nikita_desai.md"),
    ("What are Dr. Pritam Anand's research areas?", "Quantile Regression", "faculty_pritam_anand.md"),
])
def test_named_faculty_section_leads_the_guest_context(faculty_pipeline, query, phrase, suffix):
    with ContextThreadPoolExecutor(max_workers=2) as faculty_pipeline.executor:
        result = faculty_pipeline.get_context(query, user_role="guest")
    assert phrase in result["context"].split("</doc>")[0]
    assert result["sources"][0]["path"].endswith(suffix)


@pytest.mark.parametrize(("query", "roles"), [
    ("What is the general university email?", ["public"]),
    ("What are Dr. Pritam Anand's sponsored research projects?", ["public"]),
    ("What is Dr. Nikita Desai's private email?", ["public"]),
    ("What is the email of Dr. Nikita Desai and Dr. Purbasha Das?", ["public"]),
    ("What is Dr. Nikita Desai's email?", ["superadmin"]),
    ("nikita desai phd and room no", ["public"]),
    ("Nikita Desai PhD guide", ["public"]),
    ("Nikita Desai did her doctorate under whom?", ["public"]),
    ("Nikita Desai joining date and PhD", ["public"]),
    ("Nikita Desai alumni PhD 2016 where does she work?", ["public"]),
    ("Nikita Desai warden contact", ["public"]),
    ("Pritam Anand research interests in annual report 2023", ["public"]),
    ("nikita desai research interests and email", ["public"]),
    ("who did phd on textile sensors under nikita desai", ["public"]),
    ("asha rao phd under Prof. Nikita Desai", ["public"]),
])
def test_unmatched_or_out_of_scope_question_uses_existing_retrieval(faculty_pipeline, query, roles):
    assert faculty_pipeline._faculty_profile_evidence(query, roles, None) is None


# ── Quantitative & named comparisons ─────────────────────────────────────────


def _cmp_row(text, role="public", **kwargs):
    return {"relative_path": "data/sample.md", "text": text, "authorization": [role], **kwargs}


def _cmp_course(code, value, term="I", **kwargs):
    return _cmp_row(f"Course Name: Example\nCourse Code: {code}\nSemester: {term}\nCredits: {value}", **kwargs)


def _cmp_menu(item, price, role="public"):
    return _cmp_row(f"Sr. No.: 1. Item: {item}. Price (₹): ₹{price}. Description / Includes: 300 g", role)


def _cmp_graph(chunks):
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
                    [_cmp_menu("Soup", 45), _cmp_menu("Roll", 50), _cmp_menu("Rice", 55), _cmp_menu("Two prices", "31 / ₹80")], None)
    assert [name for name in ("Soup", "Roll", "Rice", "Two prices") if name in result["answer"]] == expected


def test_graph_recovers_without_exposing_restricted_rows(monkeypatch):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", "true")
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    graph = _cmp_graph([_cmp_menu("Idli", 30, "student"), _cmp_menu("Restricted", 10, "superadmin")])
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
    graph = _cmp_graph([_cmp_menu("Soup", 30)])
    graph.pipeline.planner.plan_turn = lambda *a: {"safety": "unsafe", "intent": "public_rag", "sub_queries": []}
    assert graph._n_plan_turn({"query": "Food under ₹50"})["result"]["is_guardrail"]


def test_credit_math_and_scope():
    chunks = [_cmp_course("AA101", 3), _cmp_course("AA101", 3), _cmp_course("AA102", 4.5), _cmp_course("AA103", 5, "II")]
    assert "7.5 credits" in answer("Total credits of AA-101 and AA102", chunks, None)["answer"]
    assert "1.5 credits" in answer("Credit difference between AA101 and AA102", chunks, None)["answer"]
    assert "AA102 has 1.5 credits more" in answer("Which has more credits AA101 or AA102?", chunks, None)["answer"]
    assert answer("Total credits of AA101 and AA999", chunks, None) is None
    result = answer("Which courses have over 3 credits in semester 1?", chunks, None)
    assert "AA102" in result["answer"] and "AA103" not in result["answer"]
    ctx = NS(effective_role="student", academic_scope=NS(document_is_eligible=lambda m: False))
    assert answer("Which courses have over 3 credits?", chunks, ctx) is None
    assert answer("Total credits of AA101 and AA102", chunks + [_cmp_course("AA101", 2)], None) is None


def test_grade_points_and_admission_channels():
    grades = [_cmp_row("Letter Grade: XY. Grade Points: 9.\nLetter Grade: YZ. Points: 7.")]
    result = answer("Which grades are worth at least 8 points?", grades, None)
    assert "XY" in result["answer"] and "YZ" not in result["answer"]
    seats = [_cmp_row("Program: B.Tech (ABC). All-India: 20. Gujarat (ACPC): 10. NRI / Foreign National (DAFS): 05.")]
    assert "35 seats" in answer("Which branches have over 30 seats?", seats, None)["answer"]
    assert "10 seats" in answer("Which programs have at most 10 ACPC seats?", seats, None)["answer"]


@pytest.mark.parametrize("question", ["Food under 50 or above 100", "vegan food under 50",
                                      "food under 50 calories", "food under ₹50 without nuts"])
def test_no_silent_relaxation(question):
    assert answer(question, [_cmp_menu("Toast", 30)], None) is None


def test_non_numeric_comparisons_keep_both_subjects_and_require_safety():
    text = "Compare eligibility for M.Tech and M.Sc."
    assert comparison_parts(text) == ["eligibility M.Tech", "eligibility M.Sc"]
    graph = _cmp_graph([])
    graph.guardrail = NS(classify=lambda q: Verdict.SAFE)
    plan = graph._n_plan_turn({"query": text})["folder_plan"]
    assert plan["comparison"] and len(plan["sub_queries"]) == 2
    graph.guardrail.classify = lambda q: None
    assert graph._n_plan_turn({"query": text})["result"]["failure_stage"] == "planning"


def test_combined_threshold_is_applied_to_total():
    chunks = [_cmp_course("AA101", 3), _cmp_course("AA102", 4)]
    assert answer("Do AA101 and AA102 total at least 7 credits?", chunks, None)["answer"].startswith("Yes.")
    assert answer("Do AA101 and AA102 total over 7 credits?", chunks, None)["answer"].startswith("No.")


def test_conditions_get_a_guarded_retry_without_a_folder_guess():
    text = "What are the prerequisites for advanced machine learning?"
    graph = _cmp_graph([])
    graph.guardrail = NS(classify=lambda q: Verdict.SAFE)
    plan = graph._n_plan_turn({"query": text})["folder_plan"]
    assert plan["sub_queries"] == [{"query": text, "folders": [], "entities": {}}]
    graph.guardrail.classify = lambda q: Verdict.UNSAFE
    assert graph._n_plan_turn({"query": text})["result"]["failure_stage"] == "planning"


def test_compound_filter_never_discards_an_upper_limit():
    rows = [_cmp_menu("Tea", 10), _cmp_menu("Soup", 30), _cmp_menu("Rice", 40), _cmp_menu("Pasta", 50)]
    result = answer("Food between 20 and 50 and under ₹40", rows, None)
    assert "Soup" in result["answer"] and "Rice" not in result["answer"] and "Pasta" not in result["answer"]
    assert "Rice" in answer("Food ≥40", rows, None)["answer"]


def test_policy_credits_are_last_component_and_duplicate_courses_are_counted_once():
    policy = _cmp_row("Field: **Course Code**. Details: XX201.\nField: **Course Name**. Details: Computing.\n"
                      "Field: **Credits**. Details: 3-0-3-4.5 (L-T-P-C).")
    result = answer("Total credits of XX201 and AA102", [policy, policy, _cmp_course("AA102", 3)], None)
    assert "7.5 credits" in result["answer"]


def test_named_comparison_is_split_even_if_planner_combines_subjects():
    graph = _cmp_graph([])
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
    graph = _cmp_graph([])
    graph.guardrail = NS(classify=lambda q: Verdict.SAFE)
    result = graph._n_plan_turn({"query": text})
    assert result["folder_plan"]["sub_queries"] == [{"query": text, "folders": ["events"], "entities": {}}]
    for verdict in (None, Verdict.UNSAFE, Verdict.OFF_TOPIC):
        graph.guardrail.classify = Mock(return_value=verdict)
        assert graph._n_plan_turn({"query": text})["result"]["failure_stage"] == "planning"


def test_event_fallback_rejects_followups_and_extra_instructions():
    graph = _cmp_graph([])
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
    graph = _cmp_graph([])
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


# ── Multi-question retrieval, relevance cut & semester normalisation ─────────


@pytest.fixture
def multi_q_budget(monkeypatch):
    TokenBudget.reset_for_tests()
    monkeypatch.setenv("AURA_MAX_MODEL_LEN", "4096")
    monkeypatch.setenv("AURA_TOKENIZE_ENABLED", "0")
    monkeypatch.setenv("AURA_RESERVED_SYSTEM_TOKENS", "1100")
    monkeypatch.setenv("AURA_MAX_CONTEXT_TOKENS", "600")
    monkeypatch.setenv("AURA_TOKEN_SAFETY_MARGIN", "64")
    yield
    TokenBudget.reset_for_tests()


def _mq_chunk(cid, text="Some university text.", title=None, score=None, **meta):
    chunk = {"id": cid, "metadata": {"text": text, "title": title or f"Doc {cid}", **meta}}
    if score is not None:
        chunk["cross_score"] = score
    return chunk


def _mq_pipeline():
    p = RetrievalPipeline.__new__(RetrievalPipeline)
    p.builder = ContextBuilder()
    p.chunk_by_coordinate = {}
    return p


def _mq_search(chunks, top_k=5, complete_list=False):
    return {"search": {
        "original_query": "q", "corrected_query": "q", "standalone_query": "q",
        "plan": {"top_k": top_k}, "relevant": chunks, "pool_size": len(chunks) + 3,
        "requires_complete_list": complete_list, "retrieval_intent": "general", "title_hint": None,
    }}


def test_relative_floor_drops_barely_related_chunks_behind_a_strong_hit():
    chunks = [_mq_chunk(1, score=4.0), _mq_chunk(2, score=0.0), _mq_chunk(3, score=-3.0), _mq_chunk(4, score=-6.0)]
    assert [c["id"] for c in RetrievalPipeline._drop_irrelevant(chunks)] == [1, 2]


def test_complete_list_queries_use_the_looser_ratio():
    chunks = [_mq_chunk(1, score=4.0), _mq_chunk(3, score=-3.0), _mq_chunk(4, score=-6.0)]
    assert [c["id"] for c in RetrievalPipeline._drop_irrelevant(chunks, requires_complete_list=True)] == [1, 3]


def test_absolute_floor_still_abstains_when_nothing_is_relevant():
    assert RetrievalPipeline._drop_irrelevant([_mq_chunk(1, score=-6.0), _mq_chunk(2, score=-7.0)]) == []


def test_unscored_chunks_are_kept_when_reranker_is_down():
    assert len(RetrievalPipeline._drop_irrelevant([_mq_chunk(1), _mq_chunk(2)])) == 2


def test_extreme_negative_logit_does_not_overflow():
    assert [c["id"] for c in RetrievalPipeline._drop_irrelevant([_mq_chunk(1, score=3.0), _mq_chunk(2, score=-2000.0)])] == [1]


def test_relative_ratio_zero_restores_absolute_only_behaviour(monkeypatch):
    monkeypatch.setattr(rp, "RELATIVE_RELEVANCE_RATIO", 0.0)
    assert len(RetrievalPipeline._drop_irrelevant([_mq_chunk(1, score=4.0), _mq_chunk(3, score=-3.0)])) == 2


def test_merge_is_rank_major_and_dedupes_shared_chunks():
    a, b, c, d, e = (_mq_chunk(i) for i in (1, 2, 3, 4, 5))
    merged = RetrievalPipeline._merge_question_chunks([[a, b, c], [d], [dict(a), e]])
    assert [m["id"] for m in merged] == [1, 4, 2, 5, 3]
    assert merged[0]["questions"] == [1, 3] and merged[1]["questions"] == [2]
    assert "questions" not in a


def test_multi_context_tags_docs_and_reports_per_question_coverage(multi_q_budget):
    p = _mq_pipeline()
    p._search_many = lambda *a, **k: [
        _mq_search([_mq_chunk(1, "Hostel fee is Rs. 60,000 per year.", "Fees")]),
        _mq_search([_mq_chunk(2, "The Dean of Academic Affairs is Prof. X.", "Officers")]),
    ]
    out = p.get_multi_context(["hostel fee?", "who is the dean?"], history=[], standalone=True)
    assert out["questions"] == ["hostel fee?", "who is the dean?"]
    assert [e["in_context"] for e in out["per_question"]] == [True, True]
    assert 'q="1"' in out["context"] and 'q="2"' in out["context"]
    assert len(out["chunks"]) == 2 and len(out["sources"]) == 2 and "abstention_reason" not in out


def test_question_without_evidence_gets_an_explicit_marker_not_silence(multi_q_budget):
    p = _mq_pipeline()
    p._search_many = lambda *a, **k: [
        _mq_search([_mq_chunk(1, "Attendance must be 75%.", "Rules")]),
        {"final": {"abstention_reason": "no_relevant_documents", "top_k_before_rerank": 9}},
    ]
    out = p.get_multi_context(["attendance rule?", "moon landing?"], standalone=True)
    assert out["per_question"][1]["in_context"] is False
    assert '<no_documents q="2">' in out["context"] and out["context"].rstrip().endswith("</context>")
    assert out["chunks"] and "abstention_reason" not in out


def test_all_questions_unanswerable_reports_abstention(multi_q_budget):
    p = _mq_pipeline()
    p._search_many = lambda *a, **k: [
        {"final": {"abstention_reason": "no_relevant_documents", "top_k_before_rerank": 1}},
        {"final": {"abstention_reason": "no_relevant_documents", "top_k_before_rerank": 2}},
    ]
    out = p.get_multi_context(["a?", "b?"], standalone=True)
    assert out["chunks"] == [] and out["abstention_reason"] == "no_relevant_documents"


def test_scope_unavailable_reason_is_preserved_when_every_question_needs_scope(multi_q_budget):
    p = _mq_pipeline()
    scope = {"final": {"abstention_reason": "academic_scope_unavailable", "top_k_before_rerank": 0}}
    p._search_many = lambda *a, **k: [scope, scope]
    assert p.get_multi_context(["my curriculum?", "my electives?"], standalone=True)["abstention_reason"] == "academic_scope_unavailable"


def test_shared_token_budget_trims_every_question_evenly(multi_q_budget):
    p = _mq_pipeline()
    big = "word " * 150
    p._search_many = lambda *a, **k: [
        _mq_search([_mq_chunk(i, big, f"Q1 doc {i}") for i in (1, 2, 3, 4)]),
        _mq_search([_mq_chunk(i, big, f"Q2 doc {i}") for i in (11, 12, 13, 14)]),
    ]
    out = p.get_multi_context(["first?", "second?"], standalone=True)
    assert len(out["chunks"]) < 8 and all(e["in_context"] for e in out["per_question"])


def test_per_question_cap_limits_chunks_but_not_complete_list_questions(monkeypatch, multi_q_budget):
    monkeypatch.setattr(rp, "MULTI_PER_QUESTION_TOP_K", 2)
    p = _mq_pipeline()
    many = [_mq_chunk(i, f"row {i}") for i in range(1, 8)]
    p._search_many = lambda *a, **k: [_mq_search(many, top_k=8), _mq_search([_mq_chunk(50 + i, f"x{i}") for i in range(5)], top_k=8)]
    out = p.get_multi_context(["a?", "b?"], standalone=True)
    assert sum(1 for c in out["chunks"] if 1 in c["questions"]) == 2
    assert sum(1 for c in out["chunks"] if 2 in c["questions"]) == 2
    p._search_many = lambda *a, **k: [_mq_search(many, top_k=15, complete_list=True), _mq_search([_mq_chunk(90)])]
    out = p.get_multi_context(["list all?", "b?"], standalone=True)
    assert sum(1 for c in out["chunks"] if 1 in c["questions"]) > 2


def test_search_many_isolates_a_failing_question_but_raises_if_all_fail():
    p = _mq_pipeline()
    p._search_context = lambda q, *a, **k: (_ for _ in ()).throw(RuntimeError("qdrant hiccup")) if q == "bad?" else _mq_search([_mq_chunk(1)])
    res = p._search_many(["good?", "bad?"], [], "public", None, None, [None, None], True)
    assert "search" in res[0] and "error" in res[1]

    p._search_context = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down"))
    with pytest.raises(RuntimeError):
        p._search_many(["a?", "b?"], [], "public", None, None, [None, None], True)


def test_single_question_delegates_to_get_context_with_standalone_flag():
    p = _mq_pipeline()
    seen = {}
    def fake_get_context(q, history, **kw):
        seen.update(q=q, **kw)
        return {"chunks": [_mq_chunk(1)], "context": "<context></context>", "sources": []}
    p.get_context = fake_get_context
    out = p.get_multi_context(["only one?"], history=[{"role": "user", "content": "x"}], standalone=True)
    assert seen["q"] == "only one?" and seen["standalone"] is True and out["per_question"][0]["in_context"] is True


def test_get_context_wrapper_returns_abstention_untouched():
    p = _mq_pipeline()
    abstain = {"chunks": [], "abstention_reason": "no_relevant_documents"}
    p._search_context = lambda *a, **k: {"final": abstain}
    assert p.get_context("q") is abstain


def test_builder_renders_question_tags_and_reports_included_chunks(multi_q_budget):
    c1 = _mq_chunk(1, "alpha text")
    c1["questions"] = [1, 3]
    built = ContextBuilder().build([c1, _mq_chunk(2, "beta text")], widen=True, n_questions=3)
    assert 'q="1,3"' in built["context"] and built["included"] == [0, 1]


@pytest.mark.parametrize("value,expected", [
    ("III", {3}), (3, {3}), ("Semester 5", {5}), (["5", "6"], {5, 6}),
    ("3rd sem", {3}), ("Semester VIII", {8}), (None, set()), ("fourth", {4}), ("", set()),
])
def test_semester_numbers(value, expected):
    assert semester_numbers(value) == expected


def test_wrong_semester_curriculum_chunk_now_ranks_below_the_right_one(monkeypatch):
    monkeypatch.setenv("RERANKER_MODE", "local")
    monkeypatch.setenv("RERANKER_SERVICE_URL", "http://reranker.test")
    monkeypatch.setattr(
        "requests.Session.post",
        lambda self, *a, **k: NS(status_code=200, json=lambda: {"scores": [2.0, 2.0]}),
    )

    def cur(cid, sem):
        return {"id": cid, "metadata": {
            "text": f"Semester {sem} courses", "title": "Curriculum", "section_type": "curriculum",
            "semester": sem, "chunk_index": cid,
        }, "rrf_score": 0.02}

    ranked = Reranker().rerank("What courses are in semester 3?", [cur(1, "V"), cur(2, "III")],
                               {"entities": {"semester": 3}, "retrieval_intent": "program_curriculum"})
    assert ranked[0]["metadata"]["semester"] == "III"
    assert ranked[0]["reranked_score"] > ranked[1]["reranked_score"]


# ── LangChain adapters, multi-query, MMR, CCR & sampling ─────────────────────


def _lc_chunk(id, text="Fee is 100.\nUnrelated notice.\nExceptions apply."):
    return {"id": id, "metadata": {"text": text, "authorization": ["public"],
            "url": "https://example.edu/fees", "start_line": 12, "end_line": 14}}


def _model_reply(monkeypatch, value):
    monkeypatch.setattr(AuraChatModel, "invoke", lambda *a, **k: AIMessage(content=json.dumps(value)))


def test_langchain_adapter_preserves_access_filters():
    filters = {"$and": [{"authorization": {"$in": ["public"]}}, {"programme": "ict"}]}
    backend = NS(_retrieve=Mock(return_value=[_lc_chunk("a")]))
    result = HybridRetriever(backend=backend, metadata_filter=filters, allowed_roles=["public"], top_k=12).invoke("fees")
    backend._retrieve.assert_called_once_with("fees", 12, filters, ["public"])
    assert result[0].page_content.startswith("Fee is 100") and result[0].metadata["authorization"] == ["public"]


def test_multi_query_bounded_deduplicated_original_retained(monkeypatch):
    monkeypatch.setenv("AURA_MULTI_QUERY_ENABLED", "true")
    monkeypatch.setenv("AURA_MULTI_QUERY_COUNT", "2")
    _model_reply(monkeypatch, ["FEES", None, "Tuition charges", "Course cost", "Another"])
    assert generate_queries("fees") == ["fees", "Tuition charges", "Course cost"]


def test_multi_query_failure_keeps_original(monkeypatch):
    monkeypatch.setenv("AURA_MULTI_QUERY_ENABLED", "true")
    monkeypatch.setattr(AuraChatModel, "invoke", Mock(side_effect=RuntimeError("offline")))
    assert generate_queries("fees") == ["fees"]


def test_rrf_variants_dedupe_and_preserve_metadata():
    results = merge_ranked([[_lc_chunk("a"), _lc_chunk("a"), _lc_chunk("b")], [_lc_chunk("b"), _lc_chunk("c")]])
    assert [c["id"] for c in results] == ["b", "a", "c"] and results[0]["metadata"]["start_line"] == 12


def test_mmr_selects_diverse_evidence(monkeypatch):
    monkeypatch.setenv("AURA_MMR_ENABLED", "true")
    monkeypatch.setenv("AURA_MMR_LAMBDA", "0.3")
    backend = NS(embed_query=lambda _: [1, 0], embed_documents=lambda _: [[1, 0], [.999, .001], [.7, .7]])
    candidates = [{**_lc_chunk(name), "score": 1.0} for name in ("a", "duplicate", "diverse")]
    assert [c["id"] for c in diversify("fee", candidates, backend, 2)][:2] == ["a", "diverse"]


def test_mmr_keeps_the_reranker_top_chunk(monkeypatch):
    monkeypatch.setenv("AURA_MMR_ENABLED", "true")
    backend = NS(embed_query=lambda _: [1, 0], embed_documents=lambda _: [[.6, .8], [1, 0], [.999, .001]])
    candidates = [_lc_chunk("reranked-top"), _lc_chunk("highest-cosine"), _lc_chunk("near-duplicate")]
    assert diversify("fee", candidates, backend, 2)[0]["id"] == "reranked-top"


def test_stage1_trim_ranks_fused_variants_by_multi_query_score():
    pool = [dict(_lc_chunk("consensus"), fusion_score=0.2, multi_query_score=0.05),
            dict(_lc_chunk("weak-variant"), fusion_score=1.0, multi_query_score=0.016)]
    assert [c["id"] for c in RetrievalPipeline._trim_stage1_pool(pool, cap=1)] == ["consensus"]


def test_mmr_embedding_outage_keeps_rerank(monkeypatch):
    monkeypatch.setenv("AURA_MMR_ENABLED", "true")
    backend = NS(embed_documents=Mock(side_effect=RuntimeError("offline")))
    candidates = [_lc_chunk("a"), _lc_chunk("b")]
    assert diversify("fee", candidates, backend, 1) == candidates


def test_ccr_extracts_only_verbatim_lines_preserving_citations(monkeypatch):
    monkeypatch.setenv("AURA_COMPRESSION_ENABLED", "true")
    _model_reply(monkeypatch, {"0": [[1, 1], [3, 3]], "1": []})
    source = _lc_chunk("a")
    source["metadata"].update(core_text=source["metadata"]["text"], context_before="Unused")
    result = compress_candidates("fee", [source, _lc_chunk("b")])
    assert len(result) == 1
    assert result[0]["metadata"]["text"] == "Fee is 100.\nExceptions apply."
    assert result[0]["metadata"]["start_line"] == 12 and result[0]["metadata"]["authorization"] == ["public"]
    assert "Unrelated" in source["metadata"]["text"]
    assert "Unrelated" not in ContextBuilder().build(result)["context"]


@pytest.mark.parametrize("value", [{"0": [[0, 1000]]}, {"0": "invented text"}, [], {"0": []}])
def test_compression_invalid_or_empty_answer_retains_evidence(monkeypatch, value):
    monkeypatch.setenv("AURA_COMPRESSION_ENABLED", "true")
    _model_reply(monkeypatch, value)
    source = _lc_chunk("a")
    assert compress_candidates("fee", [source])[0]["metadata"]["text"] == source["metadata"]["text"]


def test_existing_streams_are_not_consumed_by_runnable():
    stream = iter(["one", "two"])
    assert invoke_provider(lambda _: stream, object()) is stream
    def generator():
        yield "token"
    gen = generator()
    assert invoke_provider(lambda _: gen, object()) is gen and next(gen) == "token"


@pytest.mark.parametrize("value", ["0", "nan", "1.1", "-0.1"])
def test_invalid_sampling_rejected(monkeypatch, value):
    monkeypatch.setenv("AURA_ANSWER_TOP_P", value)
    with pytest.raises(ValueError):
        answer_top_p()


def test_sampling_default_and_override(monkeypatch):
    monkeypatch.delenv("AURA_ANSWER_TOP_P", raising=False)
    assert answer_top_p() == .15
    monkeypatch.setenv("AURA_ANSWER_TOP_P", ".75")
    assert answer_top_p() == .75


def test_multi_query_pipeline_reuses_role_and_academic_scope(monkeypatch):
    monkeypatch.setattr(multi_query, "generate_queries", lambda q: [q, "tuition expenses", "course fees"])
    p = RetrievalPipeline.__new__(RetrievalPipeline)
    p.planner = NS(plan=lambda *a: {"entities": {}, "retrieval_intent": "general"})
    p._should_speculate = lambda q: False
    p._scope_program_names = lambda scope: []
    p._eligible_results = lambda results, scope: results
    p.entity_retriever = None
    p._retrieve_dual_path = Mock(side_effect=lambda *a, **k: [_lc_chunk(a[0])])
    p.reranker = NS(rerank=lambda **kw: kw["results"])
    scope = NS(programme_id=None)
    with ContextThreadPoolExecutor(max_workers=2) as executor:
        p.executor = executor
        result = p._search_context("fees", user_role="student", academic_scope=scope, standalone=True)
    assert len(result["search"]["relevant"]) == 3
    for call in p._retrieve_dual_path.call_args_list[1:]:
        assert call.kwargs["academic_scope"] is scope
        assert set(call.kwargs["allowed_roles"]) == {"public", "student"}


def test_complete_retrieval_path_with_all_features_enabled(monkeypatch):
    from pipeline.retrieval.retriever import Retriever
    for name in ("MULTI_QUERY", "MMR", "COMPRESSION"):
        monkeypatch.setenv(f"AURA_{name}_ENABLED", "true")
    monkeypatch.setenv("AURA_MMR_LAMBDA", "0.3")
    monkeypatch.setenv("AURA_TOKENIZE_ENABLED", "0")
    seen = []
    def model(prompt, **kwargs):
        text = prompt.to_string()
        seen.append(text)
        if "alternative search queries" in text:
            return AIMessage(content='["tuition charges", "course costs"]')
        assert "Select verbatim evidence" in text
        return AIMessage(content='{"0": [[1, 1]], "1": [[1, 1]]}')
    monkeypatch.setattr(AuraChatModel, "invoke", lambda self, prompt, *a, **kw: model(prompt, **kw))
    candidates = [{**_lc_chunk(name), "score": 1.0} for name in ("a", "duplicate", "diverse")]
    backend = Retriever.__new__(Retriever)
    backend.index = None
    backend.bm25 = NS(retrieve=Mock(return_value=candidates))
    backend.embed_query = Mock(return_value=[1, 0])
    backend.embed_documents = Mock(return_value=[[1, 0], [.999, .001], [.7, .7]])
    p = RetrievalPipeline.__new__(RetrievalPipeline)
    p.retriever = backend
    p.entity_retriever = None
    p.chunk_by_coordinate = {}
    p._should_speculate = lambda _: False
    p.planner = NS(plan=lambda *a: {"entities": {}, "top_k": 2})
    p.reranker = NS(rerank=lambda **kw: kw["results"])
    p.builder = ContextBuilder()
    with ContextThreadPoolExecutor(max_workers=2) as executor:
        p.executor = executor
        output = p.get_context("fees", user_role="public", standalone=True)
    assert [c["id"] for c in output["chunks"]] == ["a", "diverse"]
    assert "Fee is 100" in output["context"] and "Unrelated" not in output["context"]
    assert output["sources"] and output["citation_map"]
    assert len(seen) == 2 and backend.bm25.retrieve.call_count == 3
    for call in backend.bm25.retrieve.call_args_list:
        assert call.kwargs["metadata_filter"] == {"authorization": {"$in": ["public"]}}


def test_faculty_profile_fast_path_skips_compound_identity_plus_facet():
    pipe = RetrievalPipeline.__new__(RetrievalPipeline)
    pipe.faculty_names = ["Arpit Rana"]
    pipe.retriever = NS(bm25=NS(retrieve=Mock(return_value=[])))
    assert pipe._faculty_profile_evidence(
        "Who is Arpit Rana and what is his email?", ["public"], None
    ) is None
    assert pipe.retriever.bm25.retrieve.call_count == 0


def test_instructor_without_a_slot_is_cited_only_for_an_authorized_offering(curriculum_pipeline):
    row = next(c for c in curriculum_pipeline.retriever.bm25.chunks if c["chunk_id"] == "winter")
    row["text"] += "\nField: **Instructor(s)**. Details: Ada Rao."
    row["faculty_name"] = ["Unrelated Lecturer"]
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = curriculum_pipeline
    question = "Who teaches IE402?"
    result = graph._n_public_rag({
        "query": question, "query_type": "PUBLIC", "history": [], "request_context": NS(effective_role="student"),
    })["result"]
    assert "Ada Rao" in result["answer"]
    assert "Slot" not in result["answer"] and "Unrelated Lecturer" not in result["answer"]
    assert result["sources"][0]["path"] == row["relative_path"]
    lookup = curriculum_pipeline._course_file_evidence
    assert lookup(question, ["public"], None) is None
    assert lookup("Who teaches IE402 Autumn 2026-27?", ["student"], None) is None
    assert lookup("Who teaches IE402 section C?", ["student"], None) is None
    row["text"] = "Field: **Instructor(s)**. Details: Not stated in source."
    assert lookup(question, ["student"], None) is None


def test_slot_sheet_takes_priority_over_an_older_instructor_without_a_slot(curriculum_pipeline, tmp_path):
    rows = curriculum_pipeline.retriever.bm25.chunks
    older = next(c for c in rows if c["chunk_id"] == "winter")
    older["text"] += "\nField: **Instructor(s)**. Details: Previous Lecturer."
    slot = {
        "chunk_id": "current", "category": "Academics - Teaching Assignments",
        "relative_path": "data/academics/timetable/autumn/2027-28/Slot_1.md",
        "title": "Autumn 2027-28 Slot 1", "semester": "Autumn", "academic_year": "2027-28",
        "authorization": ["faculty"], "start_line": 1, "end_line": 2,
        "text": "Course code: IE402. Course: Optimization. Category: Elective. Instructor(s): Current Lecturer.",
    }
    curriculum_pipeline.retriever.bm25 = build_bm25_corpus(tmp_path, [*rows, slot], pad_count=10)
    lookup = curriculum_pipeline._course_file_evidence
    assert lookup("Who teaches IE402?", ["student"], None)["id"] == "winter"
    found = lookup("Who teaches IE402?", ["faculty"], None)
    assert found["id"] == "current"


def test_public_degree_comparison_uses_complete_distinct_policies(monkeypatch):
    from pipeline.retrieval.degree_comparison import degree_comparison

    query = ("Compare the academic requirements of BTech ICT and ICT-CS, including "
             "compulsory courses, electives and graduation credits.")
    base = dict(title="B.Tech ICT", relative_path=ICT_POLICY, programme_id="btech-ict",
                authorization=["public"], applicability_scope="curriculum", h2="9. Award of Degree",
                text="a. Pass foundation courses.\nb. Minimum 154 total credits including 39 elective credits.\n"
                     "c. Minimum Final CPI of 5.0.\nd. Grade points.\ne. Semesters.\nf. Conduct.")
    minor = {**base, "title": "B.Tech ICT-CS", "relative_path": ICT_POLICY.replace("ict_", "ict_cs_"),
             "text": base["text"].replace("154 total", "147 total course").replace("5.0", "6.5")}
    core = {**minor, "h2": "Curriculum", "h3": "The 1 Mandatory CS Core Courses",
            "text": "1. Computational Physics"}
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", "true")
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    graph = _cmp_graph([base, minor, core])
    graph._graph = graph._build_graph()
    result = graph.chat(query)
    assert "154 total credits" in result["answer"] and "147 total course credits" in result["answer"]
    assert "Computational Physics" in result["answer"]
    assert {s["path"] for s in result["sources"]} == {base["relative_path"], minor["relative_path"]}
    assert degree_comparison(query, [base, {**minor, "authorization": ["student"]}]) is None
    assert degree_comparison(query, [base, {**minor, "text": minor["text"][:100]}]) is None
    assert degree_comparison(query, [base, minor, minor]) is None
    assert degree_comparison(query + " Also compare fees.", [base, minor]) is None
    assert degree_comparison("Compare B.Tech ICT and B.Tech EVD graduation credits",
                             [base, {**minor, "title": "B.Tech EVD"}])


@pytest.mark.parametrize("mode", ["false", "true"])
def test_meal_budget_graph_with_unavailable_planner(monkeypatch, mode):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", mode)
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    graph = _cmp_graph([_cmp_menu("Tea", 16), _cmp_menu("Thali", 84), _cmp_menu("Dosa", 35),
                        _cmp_menu("Sandwich", 55), _cmp_menu("Pizza", 99), _cmp_menu("Burger", 10, "faculty")])
    graph.guardrail = NS(classify=lambda *a, **kw: Verdict.SAFE)
    graph.wellness = NS(check=lambda *a, **kw: False)
    graph.classifier = NS(classify=lambda *a, **kw: dict(type="PUBLIC", target=None, record_fields=[], intent="RAG"))
    graph._graph = graph._build_graph()
    result = graph.chat("have ₹100 to spend on campus. Suggest three different meal combinations within my budget.")
    assert result["sources"]
    assert all(price in result["answer"] for price in ("**₹100**", "**₹51**", "**₹71**"))
    assert "Pizza" not in result["answer"] and "Burger" not in result["answer"]


def test_meal_budget_strict_limit_and_unsupported_constraints():
    from pipeline.retrieval.comparisons import structured_answer
    from pipeline.retrieval.meal_combinations import meal_request
    g = _cmp_graph([_cmp_menu("Tea", 10), _cmp_menu("Dosa", 40), _cmp_menu("Sandwich", 35),
                    _cmp_menu("Burger", 25), _cmp_menu("Burger", 26), _cmp_menu("Pizza", "20 / ₹50")])
    result = structured_answer(g.pipeline, {"query_type": "PUBLIC", "query": "Suggest 2 food combos under Rs. 50"})
    assert "**₹45**" in result["answer"] and "only 1" in result["answer"]
    assert all(word not in result["answer"] for word in ("Dosa", "Burger", "Pizza"))
    for query in ("Two vegan meal combos within ₹100", "Three meal combinations for ₹100 total",
                  "Meal combos at Shinestar for ₹100", "Food combos for two people under ₹100",
                  "Food combos for more than ₹100", "Food combos between ₹30 and ₹70"):
        assert meal_request(query) is None


@pytest.mark.parametrize("mode", ["false", "true"])
@pytest.mark.parametrize("question,expected", [
    ("What is the price of dosa at Shinestar?", ["Sada Dosa", "Masala Dosa", "₹42", "₹52"]),
    ("How much does idli cost at Blue Bird?", ["Idli", "₹30"]),
    ("Tea price from Blue Bird", ["Tea", "₹12"]),
])
def test_menu_price_recovers_with_separate_directory(monkeypatch, mode, question, expected):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", mode)
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "false")
    graph = _cmp_graph([
        _cmp_row("1. Shinestar\n2. Blue Bird", "student", h2="Canteen Vendors & Contact List"),
        _cmp_menu("Sada Dosa", 42, "student"), _cmp_menu("Masala Dosa", 52, "student"),
        _cmp_menu("Idli", 30, "student"), _cmp_menu("Tea", 12, "student"),
        _cmp_menu("Special Dosa", 10, "superadmin"),
        dict(_cmp_menu("Extra Dosa", 11), relative_path="other.md"),
        dict(_cmp_menu("Tea", 99), h3="Another Counter — Price List"),
    ])
    graph.guardrail = NS(classify=lambda *a, **kw: Verdict.SAFE)
    graph.wellness = NS(check=lambda *a, **kw: False)
    graph.classifier = NS(classify=lambda *a, **kw: dict(type="PUBLIC", target=None, record_fields=[], intent="RAG"))
    graph._graph = graph._build_graph()
    ctx = NS(effective_role="student", identity=NS(role="student", erp_id="example"),
             academic_scope=NS(document_is_eligible=lambda m: True))
    result = graph.chat(question, request_context=ctx)
    assert result["sources"][0]["path"] == "data/sample.md"
    assert "shared menu prices" in result["answer"]
    assert all(word in result["answer"] for word in expected)
    assert not any(word in result["answer"] for word in ("Special", "Extra", "₹99"))


def test_menu_price_scope_and_counter_isolation():
    from pipeline.retrieval.menu_prices import menu_price_answer, menu_price_request

    directory = _cmp_row("1. Market", "student", h2="Vendors")
    tea = _cmp_menu("Tea", 30)
    counter = dict(_cmp_menu("Tea", 45), h3="Market Counter — Reference Price List")
    request = menu_price_request("Price of tea at Market")
    assert menu_price_answer(request, [directory, tea], None) is None
    ctx = NS(effective_role="student", academic_scope=NS(document_is_eligible=lambda m: m != directory))
    assert menu_price_answer(request, [directory, tea], ctx) is None
    ctx.academic_scope = NS(document_is_eligible=lambda m: True)
    assert menu_price_answer(request, [directory, tea, _cmp_menu("Tea", 35)], ctx) is None
    result = menu_price_answer(request, [directory, tea, counter], ctx)
    assert "Market counter prices" in result["answer"]
    assert "₹45" in result["answer"] and "₹30" not in result["answer"]
    assert menu_price_answer(menu_price_request("Price of tea at Elsewhere"), [directory, tea, counter], ctx) is None
    for q in ("How much does he earn?", "Price of tea and coffee", "Price of tea under ₹20", "Price of my meal"):
        assert menu_price_request(q) is None
