"""Exercise the legacy guest route with curriculum evidence outside its initial candidates."""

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
                 programme_id="btech-ict", h2="9. Award of Degree")
    objective = row("objective", EVD_SYLLABUS, "B.Tech EVD", "Course Objective: Verilog HDL and peripherals.", 534,
                    programme_id="btech-evd", course_code="RS232", h3="EL203 Embedded Hardware Design (3-0-2-4)")
    schedule = row("schedule", EVD_SYLLABUS, "Semester IV courses", "EL203 Embedded Hardware Design, four credits.", 165,
                   programme_id="btech-evd", course_code="EL203", h3="Semester IV")
    restricted = {**policy, "chunk_id": "private", "authorization": ["superadmin"]}
    metadata = tmp_path / "metadata.json"
    metadata.write_text(json.dumps([restricted, schedule, policy, objective]), encoding="utf-8")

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


@pytest.mark.parametrize("question", [
    "What is the minimum CPI to graduate with the RAS Minor degree?",
    "What does HSSE stand for in curriculum context?",
    "What are the foundation credits for B.Tech EVD?",
    "What are the foundation credits for the B.Tech ICT RAS minor?",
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
