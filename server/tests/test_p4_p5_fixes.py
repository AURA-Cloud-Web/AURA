"""Regression tests for P4 retrieval accuracy fixes and P5 Render memory/cache fixes."""

import json
from types import SimpleNamespace as NS

import pytest

from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.memory.response_cache import _cache_version
from pipeline.retrieval import planned_retrieval as pr
from pipeline.retrieval import query_planner as qp
from pipeline.retrieval import retrieval_pipeline as rp
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.relevance import fallback_relevance


def test_fallback_relevance_handles_table_and_fact_phrasings():
    seat_meta = {
        "title": "UG Admissions 2026-27",
        "h2": "2. B.Tech Seat Counts per Program per Category (2026-27)",
        "text": "Program: B.Tech (EVD). All-India: 24. Gujarat (ACPC): 10.",
    }
    assert fallback_relevance(
        "How many All-India category seats are there for B.Tech EVD in 2026-27?",
        seat_meta,
    ) > 0

    retention_meta = {
        "title": "Data Retention Policy for Student Records",
        "h3": "Retention Periods",
        "text": "Data Category: Financial records. Retention Period: Minimum 7 years.",
    }
    assert fallback_relevance(
        "How long are financial records retained under the student data retention policy?",
        retention_meta,
    ) > 0

    deposit_meta = {
        "title": "Refund and Withdrawal Policy",
        "h3": "Caution Deposit",
        "text": "Item: Caution Deposit (₹25,000). Policy: Refundable at the end of the program.",
    }
    assert fallback_relevance(
        "What is the refundable caution deposit amount in the Refund and Withdrawal Policy?",
        deposit_meta,
    ) > 0

    helpline_meta = {
        "title": "Emergency Contact Details",
        "h3": "Women Safety / ICC Helpline — Ms. Geeta Nair",
        "text": "Contact No.: (+91) 079-68261573",
    }
    assert fallback_relevance(
        "What is the Women Safety ICC Helpline number for Ms. Geeta Nair at DAU?",
        helpline_meta,
    ) > 0

    curfew_meta = {
        "title": "Hostel Rules",
        "h2": "Curfew & Movement",
        "text": "Hostel residents must return to campus by midnight; no one off-campus until 6 AM.",
    }
    assert fallback_relevance(
        "What is the curfew time for hostel residents to return to campus?",
        curfew_meta,
    ) > 0

    vehicle_meta = {
        "title": "Vehicle Rules for Students",
        "text": "The Hostel Supervisor will provide an Institute sticker for two-wheelers on campus.",
    }
    assert fallback_relevance(
        "Who issues the Institute sticker for student two-wheelers on campus?",
        vehicle_meta,
    ) > 0


def test_fallback_relevance_institutional_single_term_requires_institution_and_heading():
    about_vision = {
        "title": "About us",
        "h1": "Main Content",
        "h2": "Vision",
        "text": "To help build a knowledge-led society founded on intellectual competitiveness.",
    }
    assert fallback_relevance("What is the vision of Dhirubhai Ambani University?", about_vision) == 0.95
    assert fallback_relevance("What is the mission of DAU?", {**about_vision, "h2": "Mission"}) == 0.95
    # Bare single keyword without institution/heading still fails closed
    assert fallback_relevance("library", {"text": "library"}) == 0.0
    assert fallback_relevance("What is foo at DAU?", about_vision) == 0.0


def test_progressive_sibling_discount_prevents_single_doc_starvation(tmp_path):
    rows = [
        {"chunk_id": f"big-{i}", "relative_path": "data/academics/big.md",
         "text": f"honours minor computational science section {i}", "authorization": ["public"]}
        for i in range(12)
    ]
    rows.append({
        "chunk_id": "milestone",
        "relative_path": "data/academics/about_us.md",
        "text": "Launched honours minor computational science on 21 July 2013",
        "authorization": ["public"],
    })
    rows.extend(
        {"chunk_id": f"pad-{i}", "relative_path": f"data/other/p{i}.md",
         "text": "unrelated campus text", "authorization": ["public"]}
        for i in range(20)
    )
    meta = tmp_path / "metadata.json"
    meta.write_text(json.dumps(rows), encoding="utf-8")
    bm25 = BM25Retriever(meta)
    hits = bm25.retrieve(
        "When was honours minor computational science launched?",
        top_k=10,
        metadata_filter={"authorization": {"$in": ["public"]}},
    )
    assert "milestone" in [h["id"] for h in hits]


def test_paired_sibling_and_curriculum_detail_expansion(tmp_path, monkeypatch):
    rows = [
        {
            "chunk_id": "senate-0",
            "document_id": "senate-doc",
            "chunk_index": 0,
            "title": "Senate Meeting Minutes 2023",
            "h1": "Senate Meeting Minutes 2023",
            "h2": None,
            "relative_path": "data/internal_policies/senate.md",
            "text": "Minutes of the academic senate meeting held on Dec 15, 2023.",
            "authorization": ["superadmin"],
        },
        {
            "chunk_id": "senate-2",
            "document_id": "senate-doc",
            "chunk_index": 2,
            "title": "Senate Meeting Minutes 2023",
            "h1": "Senate Meeting Minutes 2023",
            "h2": "Grading Policy",
            "relative_path": "data/internal_policies/senate.md",
            "text": "Decision to maintain the current relative grading system.",
            "authorization": ["superadmin"],
        },
        {
            "chunk_id": "evd-card",
            "document_id": "evd-doc",
            "chunk_index": 10,
            "title": "B.Tech. (EVD)",
            "h1": "Curriculum Course Details",
            "h2": "Embedded Hardware Design (EL203)",
            "h3": "Semester IV",
            "course_code": "EL203",
            "relative_path": "data/academics/programs_of_study/undergraduate_programs/btech_evd.md",
            "text": "Course Name: Embedded Hardware Design\nCourse Code: EL203\nSemester: IV\nCredits: 4",
            "authorization": ["public"],
        },
        {
            "chunk_id": "evd-syllabus",
            "document_id": "evd-doc",
            "chunk_index": 5,
            "title": "B.Tech. (EVD)",
            "h1": "Main Content",
            "h2": "Detailed Course Structures",
            "h3": "EL203 Embedded Hardware Design (3-0-2-4)",
            "relative_path": "data/academics/programs_of_study/undergraduate_programs/btech_evd.md",
            "text": "Course Objective: Covers Embedded C and Verilog HDL for digital hardware design.",
            "authorization": ["public"],
        },
    ]
    rows.extend(
        {"chunk_id": f"pad-{i}", "document_id": f"pad-{i}", "chunk_index": 0,
         "relative_path": f"data/other/p{i}.md", "text": "unrelated document", "authorization": ["public"]}
        for i in range(15)
    )
    meta = tmp_path / "metadata.json"
    meta.write_text(json.dumps(rows), encoding="utf-8")
    (tmp_path / "entity_index.json").write_text("{}", encoding="utf-8")

    bm25 = BM25Retriever(meta)
    pipeline = rp.RetrievalPipeline.__new__(rp.RetrievalPipeline)
    pipeline.retriever = NS(bm25=bm25, index=None)
    from pipeline.retrieval.entity_retriever import EntityRetriever
    pipeline.entity_retriever = EntityRetriever(str(meta), chunks=bm25.chunks)
    pipeline.builder = ContextBuilder()
    pipeline.chunk_by_coordinate = {
        (c["document_id"], c["chunk_index"]): c for c in bm25.chunks
    }
    pipeline._multi_pool = ContextThreadPoolExecutor(max_workers=1)

    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("RERANKER_MODE", "off")
    monkeypatch.setattr("pipeline.retrieval.artifacts.require_bundle", lambda: {})

    try:
        senate_res = pr.retrieve_planned(
            pipeline,
            {"sub_queries": [{"query": "What did the academic senate decide on grading policy in December 2023?",
                              "folders": ["internal_policies"], "entities": {}}]},
            user_role="superadmin",
        )
        assert {"senate-0", "senate-2"} <= {c["id"] for c in senate_res["chunks"]}

        evd_res = pr.retrieve_planned(
            pipeline,
            {"sub_queries": [{"query": "What is Embedded Hardware Design in Semester IV about?",
                              "folders": ["academics"], "entities": {}}]},
            user_role="guest",
        )
        assert "evd-syllabus" in {c["id"] for c in evd_res["chunks"]}
    finally:
        pipeline._multi_pool.shutdown()


def test_seed_course_name_index_avoids_reloading_metadata(tmp_path, monkeypatch):
    meta = tmp_path / "metadata.json"
    records = [
        {"chunk_id": "c1", "course_code": "IT999", "course_name": "Quantum Compiler Design",
         "text": "Quantum Compiler Design", "authorization": ["public"], "document_id": "d1", "chunk_index": 0},
    ]
    meta.write_text(json.dumps(records), encoding="utf-8")
    (tmp_path / "entity_index.json").write_text("{}", encoding="utf-8")

    monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(tmp_path))
    monkeypatch.setenv("AURA_SHARE_RETRIEVAL_METADATA", "true")
    monkeypatch.setattr(rp, "Retriever", lambda: NS(bm25=BM25Retriever(str(meta))))
    monkeypatch.setattr(rp, "Reranker", lambda: NS())
    monkeypatch.setattr(qp, "_COURSE_NAME_CACHE", None)

    load_orig = json.load
    loads = []

    def tracking_load(fp, *a, **kw):
        if getattr(fp, "name", "") == str(meta):
            loads.append(fp.name)
        return load_orig(fp, *a, **kw)

    monkeypatch.setattr(json, "load", tracking_load)
    pipeline = rp.RetrievalPipeline()
    try:
        idx = qp._course_name_index()
        assert idx["quantum compiler design"] == ["IT999"]
        # Only 1 load during BM25Retriever(meta); RetrievalPipeline and _course_name_index do zero extra loads.
        assert len(loads) == 1
    finally:
        pipeline.executor.shutdown()


def test_response_cache_version_respects_campus_pulse_unified_planning(monkeypatch):
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", "false")
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", "true")
    assert "folder-v2" in _cache_version()
