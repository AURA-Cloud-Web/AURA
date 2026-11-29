"""Protect field-level recall for guest questions about named faculty profiles."""

import json
from types import SimpleNamespace as NS

import pytest

from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline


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
    unrelated = row("project", "Pritam Anand", "Specialization", "Satellite observations and wave heights",
                    "data/research/sponsored_research_projects.md")
    unrelated["document_type"] = "research"
    restricted = {**desai, "chunk_id": "private", "authorization": ["superadmin"]}
    metadata = tmp_path / "metadata.json"
    metadata.write_text(json.dumps([restricted, unrelated, education, desai, das, anand]), encoding="utf-8")

    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.faculty_names = ["Nikita Desai", "Pritam Anand", "Purbasha Das"]
    pipeline.retriever = NS(bm25=BM25Retriever(str(metadata)))
    pipeline.entity_retriever = None
    pipeline.chunk_by_coordinate = {}
    pipeline.builder = ContextBuilder()
    pipeline.planner = NS(plan=lambda *args: {"entities": {}, "retrieval_intent": "general"})
    pipeline.reranker = NS(rerank=lambda **kwargs: list(reversed(kwargs["results"])))
    pipeline._should_speculate = lambda question: False
    pipeline._retrieve_dual_path = lambda *args, **kwargs: [{"id": "project", "metadata": unrelated}]
    return pipeline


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
])
def test_unmatched_or_out_of_scope_question_uses_existing_retrieval(faculty_pipeline, query, roles):
    assert faculty_pipeline._faculty_profile_evidence(query, roles, None) is None
