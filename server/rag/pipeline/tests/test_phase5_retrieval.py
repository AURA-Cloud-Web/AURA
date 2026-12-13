"""Offline relevance/failover checks; no claim of hosted-model calibration."""
import csv
import math
import threading
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from pipeline.retrieval import planned_retrieval as pr, reranker
from pipeline.retrieval.relevance import fallback_relevance
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline


def candidate(name, text):
    return {"id": name, "score": .8, "metadata": {"title": name, "text": text}}


@pytest.mark.parametrize("score", [0.0, .001, .5, .9, 1.0])
def test_hosted_probability_logit_and_document_contract(monkeypatch, score):
    request = {}
    def rerank(**kwargs):
        request.update(kwargs)
        return {"data": [{"index": 0, "score": score}]}
    import pinecone

    client = NS(inference=NS(rerank=rerank))
    factory = Mock(return_value=client)
    monkeypatch.setenv("PINECONE_API_KEY", "synthetic-test-key")
    monkeypatch.setattr(pinecone, "Pinecone", factory)
    monkeypatch.setattr(pr, "_pinecone_client", None)
    result = pr.hosted_rerank("hostel fees", [candidate("hostel", "Hostel fees: 50000")])[0]
    assert math.isfinite(result["cross_score"])
    assert RetrievalPipeline._sigmoid(result["cross_score"]) == pytest.approx(max(1e-7, min(1 - 1e-7, score)))
    assert result["relevance_score"] == score
    assert request["parameters"] == {"truncate": "END"}
    assert pr._get_pinecone_client() is client
    factory.assert_called_once()


def test_hosted_pool_is_bounded_to_100(monkeypatch):
    def rerank(**kwargs):
        assert len(kwargs["documents"]) == kwargs["top_n"] == 100
        return {"data": [{"index": i, "score": .5} for i in range(100)]}
    monkeypatch.setattr(pr, "_get_pinecone_client", lambda: NS(inference=NS(rerank=rerank)))
    assert len(pr.hosted_rerank("q", [candidate(str(i), "text") for i in range(101)])) == 100


@pytest.mark.parametrize("rows", [[], [{"index": 0, "score": float("nan")}],
    [{"index": 1, "score": .8}], [{"index": 0, "score": 2}],
    [{"index": 0, "score": .8}, {"index": 0, "score": .8}]])
def test_malformed_hosted_response_is_not_partial_evidence(monkeypatch, rows):
    monkeypatch.setattr(pr, "_get_pinecone_client",
                        lambda: NS(inference=NS(rerank=lambda **kw: {"data": rows})))
    with pytest.raises(ValueError):
        pr.hosted_rerank("q", [candidate("hostel", "Hostel fees")])


def test_reranker_wait_leaves_the_full_answer_budget(monkeypatch):
    from pipeline import model_call_budget

    monkeypatch.setattr(model_call_budget, "remaining_seconds", lambda: 9.0)
    assert pr._rerank_http_timeout() == 1.0
    monkeypatch.setattr(model_call_budget, "remaining_seconds", lambda: 8.0)
    assert pr._rerank_http_timeout() is None


def test_slow_pinecone_falls_back_and_retains_its_slot_until_done(monkeypatch):
    release = threading.Event()
    entered = threading.Event()
    finished = threading.Event()
    candidates = [candidate("hostel", "Hostel fees: 50000")]

    def rerank(*args):
        entered.set()
        try:
            assert release.wait(3)
            return candidates
        finally:
            finished.set()

    monkeypatch.setenv("RERANKER_MODE", "pinecone")
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setattr(pr, "_rerank_retry_at", 0.0)
    monkeypatch.setattr(pr, "_rerank_http_timeout", lambda: 0.1)
    monkeypatch.setattr(pr, "_pinecone_rerank_slots", threading.BoundedSemaphore(1))
    monkeypatch.setattr(pr, "hosted_rerank", rerank)

    try:
        ranked, reason = pr.rank_candidates("hostel fees", candidates)
        assert reason == "reranker_unavailable"
        assert [item["id"] for item in ranked] == ["hostel"]
        assert entered.is_set() and not finished.is_set()
        with pytest.raises(pr._RerankBusy):
            pr._bounded_hosted_rerank("hostel fees", candidates, timeout=0.1)
    finally:
        release.set()
        assert finished.wait(3)


def test_quota_failure_uses_guarded_order_and_cooldown_then_recovers(monkeypatch):
    monkeypatch.setenv("RERANKER_MODE", "pinecone")
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    clock = [0.0]
    monkeypatch.setattr(pr.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(pr, "_rerank_retry_at", 0.0)
    hosted = Mock(side_effect=RuntimeError("quota"))
    monkeypatch.setattr(pr, "hosted_rerank", hosted)
    candidates = [candidate("hostel", "Hostel fees: 50000"), candidate("library", "Library hours: 9 to 8")]
    first, reason = pr.rank_candidates("hostel fees", candidates)
    assert reason == "reranker_unavailable"
    assert [c["id"] for c in first] == [c["id"] for c in candidates]
    assert [c["relevance_score"] for c in first] == [1.0, 0.0]
    assert pr.rank_candidates("hostel fees", candidates)[1] == "reranker_cooldown"
    assert hosted.call_count == 1
    clock[0] = 61
    hosted.side_effect = lambda q, cs: [{**c, "relevance_score": .9} for c in cs]
    assert pr.rank_candidates("hostel fees", candidates)[1] is None
    assert hosted.call_count == 2


def test_all_abstention_questions_reject_confusable_evidence():
    path = Path(__file__).resolve().parents[2] / "eval" / "abstention_dataset.csv"
    documents = [
        {"title": "Tuition fees", "text": "B.Tech ICT tuition fee at the Gandhinagar campus."},
        {"title": "Faculty", "text": "The engineering department head oversees teaching."},
        {"title": "Admissions", "text": "Campus admissions open in July."},
        {"title": "Sports club", "text": "The university cricket club practises in the evening."},
        {"title": "Campus parking", "text": "Vehicle parking fee is paid at the office."},
    ]
    with path.open(encoding="utf-8-sig", newline="") as handle:
        questions = list(csv.DictReader(handle))
    assert len(questions) == 5
    for row in questions:
        assert not any(fallback_relevance(row["Question"], doc) for doc in documents)
    assert fallback_relevance("What is the B.Tech ICT tuition fee?", documents[0]) == 1
    assert fallback_relevance("When do campus admissions open?", documents[2]) == 1


def test_unscored_fusion_ranks_cannot_bypass_floor(monkeypatch):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    chunks = [{"id": "unknown", "reranked_score": 999},
              {"id": "unrelated", "fallback_relevance_score": 0},
              {"id": "eligible", "fallback_relevance_score": 1}]
    assert [c["id"] for c in RetrievalPipeline._drop_irrelevant(chunks)] == ["eligible"]


def test_legacy_hosted_mode_never_loads_local_model(monkeypatch):
    monkeypatch.setenv("RERANKER_MODE", "pinecone")
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setattr(reranker.Reranker, "_ensure_local_model", Mock(side_effect=AssertionError("Local model")))
    monkeypatch.setattr(pr, "hosted_rerank", Mock(side_effect=RuntimeError("quota")))
    monkeypatch.setattr(pr, "_rerank_retry_at", 0.0)
    ranked = reranker.Reranker().rerank("hostel fees", [candidate("hostel", "Hostel fees: 50000")], {})
    assert ranked[0]["cross_score"] is None
    assert ranked[0]["fallback_relevance_score"] == 1


def test_ist_new_year_drives_retrieval_and_reranker_recency(monkeypatch):
    from datetime import datetime
    from pipeline.retrieval import retrieval_pipeline as rp
    from pipeline.india_time import IST
    fixed = lambda: datetime(2027, 1, 1, 0, 30, tzinfo=IST)
    monkeypatch.setattr(rp, "now_ist", fixed)
    monkeypatch.setattr(reranker, "now_ist", fixed)
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    assert pipeline._recency_filter({}, "latest fee rules") == {"document_year": {"$gte": 2026}}
    assert pipeline._recency_filter({"entities": {"rule_year": "2023"}}, "latest fee rules") is None
    monkeypatch.setenv("RERANKER_MODE", "off")
    instance = reranker.Reranker.__new__(reranker.Reranker)
    instance.H1_BOOST, instance.H2_BOOST, instance.H3_BOOST = .1, .2, .15
    monkeypatch.setattr(instance, "_retrieval_rank_scores", lambda rows: [.5] * len(rows))
    latest = candidate("new", "Hostel fees")
    older = candidate("old", "Hostel fees")
    latest["metadata"]["document_year"] = 2027
    older["metadata"]["document_year"] = 2026
    ranked = instance.rerank("hostel fees", [older, latest], {"temporal_intent": True})
    assert ranked[0]["id"] == "new"


def test_fallback_stays_role_scoped_and_question_scoped(monkeypatch):
    from pipeline.llm_context import ContextThreadPoolExecutor
    from pipeline.retrieval.context_builder import ContextBuilder
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("RERANKER_MODE", "off")
    monkeypatch.setattr("pipeline.retrieval.artifacts.require_bundle", lambda: {})
    rows = [candidate("hostel", "Hostel fees: Rs. 50000"),
            candidate("library", "Library hours: 9 AM to 8 PM"),
            candidate("restricted", "Hostel fees: private figures")]
    for index, row in enumerate(rows):
        row["metadata"].update(authorization=["faculty" if index == 2 else "public"])
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = NS(index=None, bm25=NS(chunks=[], retrieve=lambda *a, **kw: rows))
    pipeline.entity_retriever = NS(retrieve_by_entities=lambda *a, **kw: [])
    pipeline.builder = ContextBuilder()
    pipeline._multi_pool = ContextThreadPoolExecutor(max_workers=2)
    plan = {"sub_queries": [{"query": q, "folders": [], "entities": {}}
                             for q in ("hostel fees", "library hours")]}
    try:
        repeated = [pr.retrieve_planned(pipeline, plan) for _ in range(3)]
        result = repeated[0]
    finally:
        pipeline._multi_pool.shutdown()
    assert {row["id"] for row in result["chunks"]} == {"hostel", "library"}
    assert result["degraded"] == ["reranker_disabled"]
    assert result["abstention_reason"] is None
    assert all(question["chunks"] == 1 for question in result["per_question"])
    assert 'private figures' not in result["context"]
    assert all(item["context"] == result["context"] and item["sources"] == result["sources"]
               for item in repeated)


def test_gemini_sampling_opt_in_reaches_wire_without_extra_call(monkeypatch):
    from pipeline.inference_router import _Completions, _Candidate, GEMINI
    monkeypatch.setenv("LLM_GEMINI_SAMPLING_PARAMS", "true")
    create = Mock(return_value=NS(choices=[]))
    client = _Completions(NS(chat=NS(completions=NS(create=create))), _Candidate(GEMINI, "test", "user"))
    client.create(messages=[], temperature=0.0, top_p=.9)
    assert create.call_count == 1
    assert create.call_args.kwargs["temperature"] == 0
    assert create.call_args.kwargs["top_p"] == .9


@pytest.mark.parametrize(("query", "confusable_doc"), [
    ("What is the tuition fee for the MBBS program at DAU?",
     {"title": "Admissions - M.Sc.", "h2": "Fees Structure", "text": "M.Sc. tuition fee details at DAU."}),
    ("Who heads the aerospace engineering department at DAU?",
     {"title": "Faculty", "text": "Engineering faculty and department heads oversee research at DAU."}),
    ("When does the DAU campus in Mumbai open for admissions?",
     {"title": "M.Tech. Admissions", "h2": "Important Dates", "text": "Admissions open at the Gandhinagar campus in July."}),
    ("What time does the DAU quidditch club practise?",
     {"title": "Student Clubs", "text": "Student clubs and sports activities operate during campus hours."}),
    ("What is the helicopter parking fee on the DAU campus?",
     {"title": "Campus Parking Policy", "text": "Vehicle parking fee and hostel rules apply on campus."}),
    ("How many credits do I need for the QZX7021 lab?",
     {"title": "Academic Requirements", "h2": "Course Structure", "text": "Core credits and lab requirements for B.Tech."}),
])
def test_hosted_reranker_abstains_on_ungrounded_negative_queries(monkeypatch, query, confusable_doc):
    from pipeline.llm_context import ContextThreadPoolExecutor
    from pipeline.retrieval.context_builder import ContextBuilder

    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("RERANKER_MODE", "pinecone")
    monkeypatch.setenv("AURA_MIN_RELEVANCE_SCORE", "0.02")
    monkeypatch.setattr(pr, "_rerank_retry_at", 0.0)
    monkeypatch.setattr("pipeline.retrieval.artifacts.require_bundle", lambda: {})
    doc = {
        "id": "confusable",
        "score": 0.6,
        "metadata": {
            **confusable_doc,
            "relative_path": "data/admissions/confusable.md",
            "authorization": ["public"],
            "start_line": 1,
            "end_line": 5,
        },
    }
    monkeypatch.setattr(pr, "hosted_rerank", lambda q, cs: [{**c, "relevance_score": 0.71} for c in cs])
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = NS(index=None, bm25=NS(chunks=[], retrieve=lambda *a, **kw: [doc]))
    pipeline.entity_retriever = NS(retrieve_by_entities=lambda *a, **kw: [])
    pipeline.builder = ContextBuilder()
    pipeline._multi_pool = ContextThreadPoolExecutor(max_workers=2)
    plan = {"sub_queries": [{"query": query, "folders": [], "entities": {}}]}
    try:
        out = pr.retrieve_planned(pipeline, plan)
    finally:
        pipeline._multi_pool.shutdown()
    assert out["chunks"] == []
    assert out["abstention_reason"] == "no_relevant_documents"


def test_hosted_reranker_preserves_canonical_heading_owners_and_curriculum_expansion(monkeypatch):
    from pipeline.llm_context import ContextThreadPoolExecutor
    from pipeline.retrieval.context_builder import ContextBuilder

    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("RERANKER_MODE", "pinecone")
    monkeypatch.setenv("AURA_MIN_RELEVANCE_SCORE", "0.02")
    monkeypatch.setenv("AURA_RELATIVE_RELEVANCE_RATIO", "0.20")
    monkeypatch.setattr(pr, "_rerank_retry_at", 0.0)
    monkeypatch.setattr("pipeline.retrieval.artifacts.require_bundle", lambda: {})

    bog_target = {
        "id": "bog-president",
        "score": 0.9,
        "metadata": {
            "chunk_id": "bog-president",
            "title": "Board of Governors",
            "h1": "Main Content",
            "h3": "President",
            "relative_path": "data/governance/board_of_governors.md",
            "authorization": ["public"],
            "text": "Name: Mrs. Tina Anil Ambani. President on the Board of Governors.",
            "start_line": 10,
            "end_line": 14,
        },
    }
    news_distractor = {
        "id": "alum-news",
        "score": 0.8,
        "metadata": {
            "chunk_id": "alum-news",
            "title": "Induction of our alum to the Board of Governors, DAU",
            "h1": "Main Content",
            "relative_path": "data/achievements/induction.md",
            "authorization": ["public"],
            "text": "An alumnus was welcomed by the President to the Board of Governors at DAU.",
            "start_line": 1,
            "end_line": 8,
        },
    }
    about_vision = {
        "id": "about-vision",
        "score": 0.9,
        "metadata": {
            "chunk_id": "about-vision",
            "title": "About us",
            "h2": "Vision",
            "relative_path": "data/academics/about_us.md",
            "authorization": ["public"],
            "text": "To help build a knowledge-led society founded on intellectual competitiveness.",
            "start_line": 1,
            "end_line": 4,
        },
    }
    sports_vision = {
        "id": "sports-vision",
        "score": 0.8,
        "metadata": {
            "chunk_id": "sports-vision",
            "title": "Sports Complex",
            "h1": "Sports Complex - DAU",
            "h2": "Vision",
            "relative_path": "data/infrastructure/sports_complex.md",
            "authorization": ["public"],
            "text": "All students will pursue an active lifestyle and vision for sports.",
            "start_line": 1,
            "end_line": 4,
        },
    }
    curr_overview = {
        "id": "curr-over",
        "score": 0.9,
        "metadata": {
            "chunk_id": "curr-over",
            "document_id": "evd-doc",
            "title": "B.Tech. (EVD)",
            "h1": "Semester Curriculum Overview",
            "h2": "Semester IV Courses",
            "relative_path": "data/academics/btech_evd.md",
            "authorization": ["public"],
            "text": "Semester IV includes Embedded Hardware Design in B.Tech. EVD.",
            "start_line": 1,
            "end_line": 5,
        },
    }
    curr_detail = {
        "id": "curr-detail",
        "score": 0.85,
        "metadata": {
            "chunk_id": "curr-detail",
            "document_id": "evd-doc",
            "title": "B.Tech. (EVD)",
            "h1": "Curriculum Course Details",
            "h2": "Embedded Hardware Design (EL203)",
            "course_code": "EL203",
            "relative_path": "data/academics/btech_evd.md",
            "authorization": ["public"],
            "text": "Semester IV Embedded Hardware Design EL203 course.",
            "start_line": 6,
            "end_line": 9,
        },
    }
    curr_syllabus = {
        "chunk_id": "curr-syll",
        "document_id": "evd-doc",
        "title": "B.Tech. (EVD)",
        "h1": "Main Content",
        "h3": "EL203 Embedded Hardware Design (3-0-2-4)",
        "relative_path": "data/academics/btech_evd.md",
        "authorization": ["public"],
        "text": "Course Objective: Covers Verilog HDL and digital design.",
        "start_line": 50,
        "end_line": 56,
    }

    scores = {
        "bog-president": 0.10, "alum-news": 0.99,
        "about-vision": 0.005, "sports-vision": 0.99,
        "curr-over": 0.86, "curr-detail": 0.80,
    }
    monkeypatch.setattr(pr, "hosted_rerank", lambda q, cs: [{**c, "relevance_score": scores[c["id"]]} for c in cs])
    all_chunks = [bog_target["metadata"], news_distractor["metadata"], about_vision["metadata"],
                  sports_vision["metadata"], curr_overview["metadata"], curr_detail["metadata"], curr_syllabus]
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = NS(index=None, bm25=NS(chunks=all_chunks, retrieve=lambda q, *a, **kw: []))
    pipeline.entity_retriever = NS(chunks=all_chunks, _chunk_map={c["chunk_id"]: c for c in all_chunks},
                                   retrieve_by_entities=lambda *a, **kw: [])
    pipeline.builder = ContextBuilder()
    pipeline._multi_pool = ContextThreadPoolExecutor(max_workers=2)
    try:
        pipeline.retriever.bm25.retrieve = lambda *a, **kw: [news_distractor, bog_target]
        bog_out = pr.retrieve_planned(pipeline, {"sub_queries": [
            {"query": "Who is the President on the Board of Governors of DAU?", "folders": ["governance"], "entities": {}}
        ]})
        assert bog_out["chunks"][0]["id"] == "bog-president"

        pipeline.retriever.bm25.retrieve = lambda *a, **kw: [sports_vision, about_vision]
        monkeypatch.setattr(pipeline, "_institutional_evidence", lambda *a, **kw: {
            "id": "about-vision", "metadata": about_vision["metadata"], "score": 1.0
        })
        vision_out = pr.retrieve_planned(pipeline, {"sub_queries": [
            {"query": "What is the vision of Dhirubhai Ambani University?", "folders": ["academics"], "entities": {}}
        ]})
        assert vision_out["chunks"][0]["id"] == "about-vision"

        pipeline._institutional_evidence = lambda *a, **kw: None
        pipeline.retriever.bm25.retrieve = lambda *a, **kw: [curr_overview, curr_detail]
        curr_out = pr.retrieve_planned(pipeline, {"sub_queries": [
            {"query": "What is Embedded Hardware Design in Semester IV about?", "folders": ["academics"], "entities": {}}
        ]})
        assert "Verilog HDL" in curr_out["context"]
    finally:
        pipeline._multi_pool.shutdown()
