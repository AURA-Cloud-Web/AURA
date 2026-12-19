"""Exercise curriculum and course evidence outside the initial retrieval candidates."""

import json
from types import SimpleNamespace as NS

import pytest

from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline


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
                  is_latest=False, applicability_scope="course")
    credits["authorization"] = ["student", "faculty"]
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
    metadata = tmp_path / "metadata.json"
    metadata.write_text(
        json.dumps([restricted, schedule, policy, objective, other_term, restricted_credits, credits]),
        encoding="utf-8",
    )

    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = NS(bm25=BM25Retriever(str(metadata)))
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
    assert source["path"] == path
    assert source["start_line"] <= line <= source["end_line"]


def test_single_programme_policy_excludes_only_inapplicable_curriculum(curriculum_pipeline):
    baseline_retrieve = curriculum_pipeline._retrieve_dual_path
    generic = {
        "id": "generic", "metadata": {
            "title": "General university academic policy", "text": "A credit represents academic work.",
            "applicability_scope": "global", "authorization": ["public"],
        },
    }
    curriculum_pipeline._retrieve_dual_path = lambda *args, **kwargs: [
        *baseline_retrieve(*args, **kwargs), generic,
    ]
    with ContextThreadPoolExecutor(max_workers=2) as curriculum_pipeline.executor:
        out = curriculum_pipeline.get_context(FOUNDATION_QUESTION, user_role="guest")
    assert [chunk["id"] for chunk in out["chunks"]] == ["policy", "generic"]
    assert out["sources"][0]["path"] == ICT_POLICY
    assert out["citation_map"][1] == 0


def test_multi_entity_plan_keeps_both_programmes(curriculum_pipeline):
    curriculum_pipeline.planner.plan = lambda *args: {
        "entities": {}, "retrieval_intent": "general", "multi_entity_query": True,
    }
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
    def unexpected_plan(*args):
        pytest.fail("an eligible course credit entry should bypass broad search")

    curriculum_pipeline.planner.plan = unexpected_plan
    result = curriculum_pipeline.get_context(CREDIT_QUESTION, user_role="student")
    assert "3-0-2-4 (L-T-P-Cr)" in result["context"]
    assert "2-0-2-3" not in result["context"]
    assert [chunk["id"] for chunk in result["chunks"]] == ["credits"]
    assert result["sources"][0]["path"] == CREDIT_POLICY
    assert result["sources"][0]["start_line"] == 24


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
    from pipeline.aura_chat_graph import AuraChatGraph

    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = curriculum_pipeline
    result = graph._n_public_rag({
        "query": "Show me the course file for IE402 Optimization in Autumn 2026–27",
        "query_type": "PUBLIC",
        "history": [],
        "request_context": NS(effective_role="student"),
    })["result"]
    assert result["answer"] == "Open the citation to view **IE402 Optimization Autumn Semester 2026-27**."
    assert len(result["sources"]) == 1
    assert result["sources"][0]["path"] == CREDIT_POLICY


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
    from pipeline.aura_chat_graph import AuraChatGraph

    row = next(c for c in curriculum_pipeline.retriever.bm25.chunks if c["chunk_id"] == "winter")
    row["faculty_name"] = ["Other Teacher"]
    row["text"] += ("\nField: **Instructor(s)**. Details: Section A: Ada Rao; Section B: Kim Shah."
                    "\nField: **Slot**. Details: 8.")
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = curriculum_pipeline
    result = graph._n_public_rag({
        "query": question, "query_type": "PUBLIC", "history": [],
        "request_context": NS(effective_role="student"),
    })["result"]
    assert included in result["answer"] and excluded not in result["answer"]
    assert "**Slot** — 8" in result["answer"]
    assert result["sources"][0]["path"] == row["relative_path"]


def test_planned_assignment_keeps_access_checks(curriculum_pipeline, monkeypatch):
    from pipeline.retrieval import artifacts
    from pipeline.retrieval.planned_retrieval import retrieve_planned

    monkeypatch.setattr(artifacts, "require_bundle", lambda: None)
    curriculum_pipeline.entity_retriever = NS()
    row = next(c for c in curriculum_pipeline.retriever.bm25.chunks if c["chunk_id"] == "winter")
    row["text"] += "\nField: **Instructor(s)**. Details: Ada Rao.\nField: **Slot**. Details: 8."
    question = "Who teaches IE402?"
    plan = {"sub_queries": [{"query": question}]}
    result = retrieve_planned(curriculum_pipeline, plan, user_role="faculty")
    assert result["course_file"] and "Ada Rao" in result["context"]
    assert curriculum_pipeline._course_file_evidence(question, ["public"], None) is None
    assert curriculum_pipeline._course_file_evidence(
        "Who teaches IE402 Autumn 2026-27?", ["student"], None,
    ) is None


def test_slot_only_assignment_uses_matching_row_and_never_offers_a_policy(curriculum_pipeline, tmp_path):
    from pipeline.aura_chat_graph import AuraChatGraph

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
        "query": "Who teaches IT568?", "query_type": "PUBLIC", "history": [],
        "request_context": NS(effective_role="student"),
    })["result"]
    assert "Saurabh Tiwari" in result["answer"]
    assert "Other Teacher" not in result["answer"]
    assert result["sources"][0]["path"] == slot["relative_path"]
    assert curriculum_pipeline._course_file_evidence("Who teaches IT568?", ["public"], None) is None
    assert curriculum_pipeline._course_file_evidence("Course file for IT568", ["student"], None) is None


@pytest.mark.parametrize(("question", "expected"), [
    ("Optimizatoin course file", "winter"),
    ("Show me the course policy for Optimization in Autumn 2026-27", "credits"),
    ("IE402 syllabus", "winter"),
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
    from pipeline.aura_chat_graph import AuraChatGraph
    from pipeline.retrieval import artifacts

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
