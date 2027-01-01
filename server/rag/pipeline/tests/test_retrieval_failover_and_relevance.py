"""Offline retrieval failover, reranker rescue/abstention, BM25 operators, and directory regressions."""

from __future__ import annotations

import csv
import math
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from personal_query_classifier import NAME_SETTING_PAT
from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.guardrails.query_guardrail import (
    _public_person_names,
    matches_campus_directory_query,
)
from pipeline.india_time import IST
from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.retrieval import planned_retrieval as pr, reranker, retrieval_pipeline as rp
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.lambda_reranker import gte_rank_bonus
from pipeline.retrieval.query_planner import resolve_course_name_to_code
from pipeline.retrieval.relevance import fallback_relevance
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline


def _candidate(name, text):
    return {"id": name, "score": .8, "metadata": {"title": name, "text": text}}


def _hosted_scores(scores):
    def rerank(query, candidates):
        rows = []
        for c in candidates:
            p = scores[c["id"]]
            clamped = min(1 - 1e-7, max(1e-7, p))
            rows.append({**c, "relevance_score": p, "reranked_score": p,
                         "cross_score": math.log(clamped / (1 - clamped))})
        return sorted(rows, key=lambda c: c["relevance_score"], reverse=True)
    return rerank


def _evidence_doc(doc_id, **metadata):
    return {"id": doc_id, "score": 0.6, "metadata": {
        "chunk_id": doc_id, "h1": "Main Content", "authorization": ["public"],
        "start_line": 1, "end_line": 5, **metadata}}


def _run_planned(monkeypatch, query, docs, rerank, folders=("admissions",), chunks=None,
                 sub_queries=None, workers=2, role="public", scope=None, provider="pinecone", neighbors=None, original=None):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("RERANKER_MODE", provider)
    if provider == "lambda":
        monkeypatch.setattr(pr, "_lambda_retry_at", 0.0)
        monkeypatch.setattr(pr, "lambda_rerank", rerank)
    monkeypatch.setenv("AURA_MIN_RELEVANCE_SCORE", "0.02")
    monkeypatch.setattr(pr, "_rerank_retry_at", 0.0)
    monkeypatch.setattr("pipeline.retrieval.artifacts.require_bundle", lambda: {})
    monkeypatch.setattr(pr, "hosted_rerank", rerank)
    lexical = BM25Retriever.__new__(BM25Retriever)
    lexical._refresh_if_stale = lambda: None
    lexical.chunks = [d["metadata"] for d in (chunks or docs)]
    lexical.retrieve = lambda q, *a, metadata_filter=None, **kw: (
        [] if "relative_path" in str(metadata_filter) else list(docs))
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = NS(index=None, bm25=lexical)
    pipeline.entity_retriever = NS(_chunk_map={d["id"]: d["metadata"] for d in docs},
                                   retrieve_by_entities=lambda *a, **kw: [])
    pipeline.builder = ContextBuilder()
    if neighbors:
        pipeline.chunk_by_coordinate = {(m["document_id"], m["chunk_index"]): m for m in neighbors}
    pipeline._multi_pool = ContextThreadPoolExecutor(max_workers=workers)
    plan = {"sub_queries": sub_queries or [{"query": query, "folders": list(folders), "entities": {}}]}
    if original:
        plan["original_query"] = original
    try:
        return pr.retrieve_planned(pipeline, plan, user_role=role, academic_scope=scope)
    finally:
        pipeline._multi_pool.shutdown()


# ── Hosted reranker, timeouts, cooldown & dense fallback ─────────────────────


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
    result = pr.hosted_rerank("hostel fees", [_candidate("hostel", "Hostel fees: 50000")])[0]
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
    assert len(pr.hosted_rerank("q", [_candidate(str(i), "text") for i in range(101)])) == 100


@pytest.mark.parametrize("rows", [[], [{"index": 0, "score": float("nan")}],
    [{"index": 1, "score": .8}], [{"index": 0, "score": 2}],
    [{"index": 0, "score": .8}, {"index": 0, "score": .8}]])
def test_malformed_hosted_response_is_not_partial_evidence(monkeypatch, rows):
    monkeypatch.setattr(pr, "_get_pinecone_client",
                        lambda: NS(inference=NS(rerank=lambda **kw: {"data": rows})))
    with pytest.raises(ValueError):
        pr.hosted_rerank("q", [_candidate("hostel", "Hostel fees")])


def test_reranker_wait_leaves_the_full_answer_budget(monkeypatch):
    from pipeline import model_call_budget

    monkeypatch.setattr(model_call_budget, "remaining_seconds", lambda: 12.0)
    assert pr._rerank_http_timeout() == 4.0
    monkeypatch.setattr(model_call_budget, "remaining_seconds", lambda: 10.5)
    assert pr._rerank_http_timeout() is None


def test_slow_pinecone_falls_back_and_retains_its_slot_until_done(monkeypatch):
    release, entered, finished = threading.Event(), threading.Event(), threading.Event()
    candidates = [_candidate("hostel", "Hostel fees: 50000")]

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
        assert reason == "reranker_unavailable" and [item["id"] for item in ranked] == ["hostel"]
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
    candidates = [_candidate("hostel", "Hostel fees: 50000"), _candidate("library", "Library hours: 9 to 8")]
    first, reason = pr.rank_candidates("hostel fees", candidates)
    assert reason == "reranker_unavailable"
    assert [c["id"] for c in first] == [c["id"] for c in candidates]
    assert [c["relevance_score"] for c in first] == [1.0, 0.0]
    assert pr.rank_candidates("hostel fees", candidates)[1] == "reranker_cooldown"
    assert hosted.call_count == 1
    clock[0] = 61
    hosted.side_effect = lambda q, cs: [{**c, "relevance_score": .9} for c in cs]
    assert pr.rank_candidates("hostel fees", candidates)[1] is None and hosted.call_count == 2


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
    ranked = reranker.Reranker().rerank("hostel fees", [_candidate("hostel", "Hostel fees: 50000")], {})
    assert ranked[0]["cross_score"] is None and ranked[0]["fallback_relevance_score"] == 1


def test_ist_new_year_drives_retrieval_and_reranker_recency(monkeypatch):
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
    latest = _candidate("new", "Hostel fees")
    older = _candidate("old", "Hostel fees")
    latest["metadata"]["document_year"] = 2027
    older["metadata"]["document_year"] = 2026
    assert instance.rerank("hostel fees", [older, latest], {"temporal_intent": True})[0]["id"] == "new"


def test_fallback_stays_role_scoped_and_question_scoped(monkeypatch):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("RERANKER_MODE", "off")
    monkeypatch.setattr("pipeline.retrieval.artifacts.require_bundle", lambda: {})
    rows = [_candidate("hostel", "Hostel fees: Rs. 50000"),
            _candidate("library", "Library hours: 9 AM to 8 PM"),
            _candidate("restricted", "Hostel fees: private figures")]
    for index, row in enumerate(rows):
        row["metadata"].update(authorization=["faculty" if index == 2 else "public"])
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = NS(index=None, bm25=NS(chunks=[], retrieve=lambda *a, **kw: rows))
    pipeline.entity_retriever = NS(retrieve_by_entities=lambda *a, **kw: [])
    pipeline.builder = ContextBuilder()
    pipeline._multi_pool = ContextThreadPoolExecutor(max_workers=2)
    plan = {"sub_queries": [{"query": q, "folders": [], "entities": {}} for q in ("hostel fees", "library hours")]}
    try:
        repeated = [pr.retrieve_planned(pipeline, plan) for _ in range(3)]
        result = repeated[0]
    finally:
        pipeline._multi_pool.shutdown()
    assert {row["id"] for row in result["chunks"]} == {"hostel", "library"}
    assert result["degraded"] == ["reranker_disabled"] and result["abstention_reason"] is None
    assert all(question["chunks"] == 1 for question in result["per_question"])
    assert "private figures" not in result["context"]
    assert all(item["context"] == result["context"] and item["sources"] == result["sources"] for item in repeated)


def test_gemini_sampling_opt_in_reaches_wire_without_extra_call(monkeypatch):
    from pipeline.inference_router import GEMINI, _Candidate, _Completions
    monkeypatch.setenv("LLM_GEMINI_SAMPLING_PARAMS", "true")
    create = Mock(return_value=NS(choices=[NS(message=NS(content="answer"))]))
    client = _Completions(NS(chat=NS(completions=NS(create=create))), _Candidate(GEMINI, "test", "user"))
    client.create(messages=[], temperature=0.0, top_p=.9)
    assert create.call_count == 1
    assert create.call_args.kwargs["temperature"] == 0 and create.call_args.kwargs["top_p"] == .9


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
    doc = _evidence_doc("confusable", **confusable_doc, relative_path="data/admissions/confusable.md")
    out = _run_planned(monkeypatch, query, [doc], lambda q, cs: [{**c, "relevance_score": 0.71} for c in cs])
    assert out["chunks"] == [] and out["abstention_reason"] == "no_relevant_documents"


def test_hosted_reranker_preserves_canonical_heading_owners_and_curriculum_expansion(monkeypatch):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("RERANKER_MODE", "pinecone")
    monkeypatch.setenv("AURA_MIN_RELEVANCE_SCORE", "0.02")
    monkeypatch.setenv("AURA_RELATIVE_RELEVANCE_RATIO", "0.20")
    monkeypatch.setattr(pr, "_rerank_retry_at", 0.0)
    monkeypatch.setattr("pipeline.retrieval.artifacts.require_bundle", lambda: {})

    bog_target = {
        "id": "bog-president", "score": 0.9,
        "metadata": {
            "chunk_id": "bog-president", "title": "Board of Governors", "h1": "Main Content",
            "h3": "President", "relative_path": "data/governance/board_of_governors.md",
            "authorization": ["public"], "text": "Name: Mrs. Tina Anil Ambani. President on the Board of Governors.",
            "start_line": 10, "end_line": 14,
        },
    }
    news_distractor = {
        "id": "alum-news", "score": 0.8,
        "metadata": {
            "chunk_id": "alum-news", "title": "Induction of our alum to the Board of Governors, DAU",
            "h1": "Main Content", "relative_path": "data/achievements/induction.md",
            "authorization": ["public"], "text": "An alumnus was welcomed by the President to the Board of Governors at DAU.",
            "start_line": 1, "end_line": 8,
        },
    }
    about_vision = {
        "id": "about-vision", "score": 0.9,
        "metadata": {
            "chunk_id": "about-vision", "title": "About us", "h2": "Vision",
            "relative_path": "data/academics/about_us.md", "authorization": ["public"],
            "text": "To help build a knowledge-led society founded on intellectual competitiveness.",
            "start_line": 1, "end_line": 4,
        },
    }
    sports_vision = {
        "id": "sports-vision", "score": 0.8,
        "metadata": {
            "chunk_id": "sports-vision", "title": "Sports Complex", "h1": "Sports Complex - DAU", "h2": "Vision",
            "relative_path": "data/infrastructure/sports_complex.md", "authorization": ["public"],
            "text": "All students will pursue an active lifestyle and vision for sports.",
            "start_line": 1, "end_line": 4,
        },
    }
    curr_overview = {
        "id": "curr-over", "score": 0.9,
        "metadata": {
            "chunk_id": "curr-over", "document_id": "evd-doc", "title": "B.Tech. (EVD)",
            "h1": "Semester Curriculum Overview", "h2": "Semester IV Courses",
            "relative_path": "data/academics/btech_evd.md", "authorization": ["public"],
            "text": "Semester IV includes Embedded Hardware Design in B.Tech. EVD.", "start_line": 1, "end_line": 5,
        },
    }
    curr_detail = {
        "id": "curr-detail", "score": 0.85,
        "metadata": {
            "chunk_id": "curr-detail", "document_id": "evd-doc", "title": "B.Tech. (EVD)",
            "h1": "Curriculum Course Details", "h2": "Embedded Hardware Design (EL203)",
            "course_code": "EL203", "relative_path": "data/academics/btech_evd.md", "authorization": ["public"],
            "text": "Semester IV Embedded Hardware Design EL203 course.", "start_line": 6, "end_line": 9,
        },
    }
    curr_syllabus = {
        "chunk_id": "curr-syll", "document_id": "evd-doc", "title": "B.Tech. (EVD)",
        "h1": "Main Content", "h3": "EL203 Embedded Hardware Design (3-0-2-4)",
        "relative_path": "data/academics/btech_evd.md", "authorization": ["public"],
        "text": "Course Objective: Covers Verilog HDL and digital design.", "start_line": 50, "end_line": 56,
    }
    scores = {"bog-president": 0.10, "alum-news": 0.99, "about-vision": 0.005, "sports-vision": 0.99,
              "curr-over": 0.86, "curr-detail": 0.80}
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


_SCHOLARSHIPS = _evidence_doc(
    "scholarships", title="Scholarships and Financial Aid",
    relative_path="data/admissions/scholarships.md",
    text="DAU offers merit scholarships and need-based financial aid for students.")


def test_strong_rerank_keeps_a_passage_missing_one_ordinary_word(monkeypatch):
    query = "What scholarships or financial aid options are available for students at DAU?"
    assert fallback_relevance(query, _SCHOLARSHIPS["metadata"]) == 0
    out = _run_planned(monkeypatch, query, [_SCHOLARSHIPS], _hosted_scores({"scholarships": 0.95}))
    assert [c["id"] for c in out["chunks"]] == ["scholarships"] and out["abstention_reason"] is None


def test_strong_rerank_threshold_above_one_switches_the_rescue_off(monkeypatch):
    monkeypatch.setenv("AURA_STRONG_RERANK_THRESHOLD", "1.1")
    query = "What scholarships or financial aid options are available for students at DAU?"
    out = _run_planned(monkeypatch, query, [_SCHOLARSHIPS], _hosted_scores({"scholarships": 0.95}))
    assert out["chunks"] == [] and out["abstention_reason"] == "no_relevant_documents"


def test_strong_rerank_never_rescues_wrong_year_or_course_or_missing_degree(monkeypatch):
    conv = _evidence_doc("convocation-2026", title="Convocation 2026", academic_year=2026,
                         relative_path="data/news/convocation_2026.md",
                         text="The DAU convocation 2026 was held on 10 January 2026.")
    assert _run_planned(monkeypatch, "When is the 2029 convocation at DAU?", [conv],
                        _hosted_scores({"convocation-2026": 0.95}), folders=("news",))["chunks"] == []

    it313 = _evidence_doc("it313", title="IT313 Software Design", relative_path="data/academics/btech_ict.md",
                          text="IT313 Software Design covers design patterns.")
    assert _run_planned(monkeypatch, "What does the IT314 course cover at DAU?", [it313],
                        _hosted_scores({"it313": 0.95}), folders=("academics",))["chunks"] == []

    fees = _evidence_doc("btech-fees", title="B.Tech Fees", h2="Fee Structure",
                         relative_path="data/admissions/btech_fees.md",
                         text="B.Tech tuition fee at DAU is Rs. 2,50,000 per year.")
    out = _run_planned(monkeypatch, "What is the tuition fee for the B.Arch programme at DAU?",
                       [fees], _hosted_scores({"btech-fees": 0.54}))
    assert out["chunks"] == [] and out["abstention_reason"] == "no_relevant_documents"


def test_without_real_reranker_score_or_below_floor(monkeypatch):
    query = "What scholarships or financial aid options are available for students at DAU?"
    assert _run_planned(monkeypatch, query, [_SCHOLARSHIPS],
                        lambda q, cs: [{**c, "relevance_score": 0.95} for c in cs])["chunks"] == []
    hostel = _evidence_doc("hostel", title="Hostel", h2="Hostel Fees", relative_path="data/student_services/hostel.md",
                           text="Hostel fees at DAU are Rs. 60,000 per year.")
    assert [c["id"] for c in _run_planned(monkeypatch, "What are the hostel fees at DAU?", [hostel],
                                          lambda q, cs: [{**c, "relevance_score": 0.0} for c in cs])["chunks"]] == ["hostel"]
    assert _run_planned(monkeypatch, "What are the hostel fees at DAU?", [hostel],
                        _hosted_scores({"hostel": 0.0}))["chunks"] == []
    assert [c["id"] for c in _run_planned(monkeypatch, "What are the hostel fees at DAU?", [hostel],
                                          _hosted_scores({"hostel": 0.03}))["chunks"]] == ["hostel"]


_GRADING_QUERY = "What are the grading rules or DX grade conditions in the academic requirements?"
_GRADING = _evidence_doc("grading", title="Academic Requirements", h2="Course Assessment",
                         relative_path="data/academics/academic_requirements.md",
                         text="Letter grades run from AA to F on a 10-point scale.")


def _run_grading(monkeypatch, score, *others, flag="true"):
    monkeypatch.setenv("AURA_RAG_BORDERLINE_EVIDENCE", flag)
    docs = [_GRADING, *(doc for doc, _ in others)]
    scores = {"grading": score, **{doc["id"]: value for doc, value in others}}
    out = _run_planned(monkeypatch, _GRADING_QUERY, docs, _hosted_scores(scores), folders=("academics",))
    assert ('<loose_match q="1">' in out["context"]) == bool(out["chunks"])
    return [c["id"] for c in out["chunks"]]


def test_borderline_passage_reaches_model_with_threshold_and_gap_guards(monkeypatch):
    assert fallback_relevance(_GRADING_QUERY, _GRADING["metadata"]) == 0
    assert _run_grading(monkeypatch, 0.55, flag="false") == []
    assert _run_grading(monkeypatch, 0.55) == ["grading"]
    assert _run_grading(monkeypatch, 0.49) == []
    monkeypatch.setenv("AURA_BORDERLINE_MIN_SCORE", "0.40")
    assert _run_grading(monkeypatch, 0.49) == ["grading"]
    weak = _evidence_doc("weak", title="Library", relative_path="data/infrastructure/library.md",
                         text="The library lends books to students.")
    assert _run_grading(monkeypatch, 0.60, (weak, 0.20)) == ["grading"]


def test_borderline_evidence_not_added_when_kept_and_checks_years_and_scores(monkeypatch):
    monkeypatch.setenv("AURA_RAG_BORDERLINE_EVIDENCE", "true")
    hostel = _evidence_doc("hostel", title="Hostel", h2="Hostel Fees", relative_path="data/student_services/hostel.md",
                           text="Hostel fees at DAU are Rs. 60,000 per year.")
    out = _run_planned(monkeypatch, "What are the hostel fees at DAU?", [hostel, _GRADING],
                       _hosted_scores({"hostel": 0.60, "grading": 0.65}))
    assert [c["id"] for c in out["chunks"]] == ["hostel"] and "loose_match" not in out["context"]

    for query, text in (
        ("When is the 2029 convocation at DAU?", "The DAU convocation 2026 was held on 10 January 2026."),
        ("What does the IT314 course cover at DAU?", "IT313 Software Design covers design patterns."),
    ):
        doc = _evidence_doc("other", title="Other", relative_path="data/news/other.md", text=text)
        assert _run_planned(monkeypatch, query, [doc], _hosted_scores({"other": 0.65}))["chunks"] == []

    for extra in ({}, {"cross_score": 0.2, "retrieval_fallback": True}, {"cross_score": 0.2, "gte_bonus": 0.0}):
        assert _run_planned(monkeypatch, _GRADING_QUERY, [_GRADING],
                            lambda q, cs, extra=extra: [{**c, "relevance_score": 0.65, **extra} for c in cs],
                            folders=("academics",))["chunks"] == []


# ── Issue #117: rerank slots & page ranking ──────────────────────────────────


def test_three_part_question_reranks_all_three_parts(monkeypatch):
    import time

    parts = {
        "BS-MS fee": _evidence_doc("bsms-fee", title="BS-MS Admissions", h2="Fees Structure",
                                   relative_path="data/admissions/bs_ms.md", text="The BS-MS counselling fee is Rs. 1,75,000."),
        "M.Sc. Data Science fee": _evidence_doc("msc-fee", title="M.Sc. Data Science Admissions", h2="Fees Structure",
                                                relative_path="data/admissions/msc_ds.md", text="The M.Sc. Data Science counselling fee is Rs. 1,00,000."),
        "PG registration date": _evidence_doc("pg-reg", title="Academic Calendar", h2="Autumn 2026-27",
                                              relative_path="data/student_services/calendar.md", text="Fresh PG registration and orientation is on 27 July 2026."),
    }
    queries = {
        "BS-MS fee": "What is the counselling fee for BS-MS at DAU?",
        "M.Sc. Data Science fee": "What is the counselling fee for M.Sc. Data Science at DAU?",
        "PG registration date": "When is fresh PG registration and orientation in Autumn 2026-27?",
    }
    scores = {"bsms-fee": 0.9, "msc-fee": 0.9, "pg-reg": 0.9}
    calls = []

    def slow_rerank(query, candidates):
        calls.append(query)
        time.sleep(0.3)
        return _hosted_scores(scores)(query, candidates)

    monkeypatch.setattr(pr, "_pinecone_rerank_slots", threading.BoundedSemaphore(2))
    sub_queries = [{"query": queries[k], "folders": [], "entities": {}} for k in parts]
    out = _run_planned(monkeypatch, None, list(parts.values()), slow_rerank, sub_queries=sub_queries, workers=3)
    assert len(calls) == 3 and out["degraded"] == []
    assert [q["chunks"] > 0 for q in out["per_question"]] == [True, True, True]


def test_rerank_slot_wait_stays_within_the_time_left(monkeypatch):
    import time

    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    monkeypatch.setattr(pr, "_pinecone_rerank_slots", slots)
    started = time.monotonic()
    try:
        with pytest.raises(pr._RerankBusy):
            pr._bounded_hosted_rerank("q", [_candidate("hostel", "Hostel fees")], timeout=0.2)
    finally:
        slots.release()
    assert time.monotonic() - started < 1.0


_ABOUT = {
    heading: _evidence_doc(f"about-{heading.lower().replace(' ', '-')}", title="About us", h2=heading,
                           relative_path="data/academics/about_us.md", text=text)
    for heading, text in (
        ("Vision", "To help build a knowledge-led society founded on intellectual freedom."),
        ("Mission", "To become a first choice academic institute for students and faculty."),
        ("Quality Policy", "To pursue global standards of excellence in teaching and research."),
        ("History", "Dhirubhai Ambani Institute of Information and Communication Technology was set up in 2001."),
    )
}
_SPORTS_VISION = _evidence_doc("sports-vision", title="Sports Complex", h2="1. Vision",
                               relative_path="data/infrastructure/sports_complex.md",
                               text="Our vision is to make sport part of every student's life at DAU.")
_NEP = _evidence_doc("nep", title="National Education Policy 2020", h2="Governance and Autonomy",
                     relative_path="data/administration/national_education_policy_2020.md",
                     text="The NEP 2020 vision for universities and their governance and quality.")


def _paths(out):
    return [c["metadata"]["relative_path"] for c in out["chunks"]]


def test_about_us_page_ranking_and_unit_isolation(monkeypatch):
    docs = [_SPORTS_VISION, _ABOUT["Vision"]]
    out = _run_planned(monkeypatch, "What is DAU's Vision statement?", docs,
                       _hosted_scores({"sports-vision": 0.84, "about-vision": 0.30}),
                       folders=("administration",), chunks=docs + list(_ABOUT.values()))
    assert _paths(out)[0] == "data/academics/about_us.md" and "data/infrastructure/sports_complex.md" not in _paths(out)

    unit_out = _run_planned(monkeypatch, "What is the vision of the Sports Complex at DAU?", docs,
                            _hosted_scores({"sports-vision": 0.84, "about-vision": 0.30}),
                            folders=("infrastructure",), chunks=docs + list(_ABOUT.values()))
    assert _paths(unit_out)[0] == "data/infrastructure/sports_complex.md"

    monkeypatch.setattr(pr, "quality_guards_enabled", lambda: False)
    off_out = _run_planned(monkeypatch, "What is DAU's Vision statement?", docs,
                           _hosted_scores({"sports-vision": 0.84, "about-vision": 0.30}),
                           folders=("administration",), chunks=docs + list(_ABOUT.values()))
    assert "data/infrastructure/sports_complex.md" in _paths(off_out)


def test_vision_mission_quality_and_renamed_institute_use_about_us(monkeypatch):
    out = _run_planned(monkeypatch, "Summarize DAU's Vision, Mission, and Quality Policy as stated on the official About Us page",
                       [_NEP], _hosted_scores({"nep": 0.76}), folders=("administration",), chunks=[_NEP] + list(_ABOUT.values()))
    headings = [c["metadata"].get("h2") for c in out["chunks"] if c["metadata"]["relative_path"] == "data/academics/about_us.md"]
    assert headings[:3] == ["Vision", "Mission", "Quality Policy"] and _paths(out)[0] == "data/academics/about_us.md"

    renamed_out = _run_planned(monkeypatch, "Does DA-IICT still exist or is it DAU now, and what is its Vision?",
                               [_NEP], _hosted_scores({"nep": 0.9}), folders=("administration",), chunks=[_NEP] + list(_ABOUT.values()))
    assert ("data/academics/about_us.md", "Vision") in [
        (c["metadata"]["relative_path"], c["metadata"].get("h2")) for c in renamed_out["chunks"]]


_PROGRAMME_LIST = [
    _evidence_doc(f"programmes-{index}", title="Programs of Study", h2=h2, chunk_index=index,
                  relative_path="data/student_services/programs_of_study.md", text=text)
    for index, (h2, text) in enumerate([
        ("Undergraduate Programs (B.Tech., 4 years / 8 semesters)", "1. B.Tech. (ICT) 2. B.Tech. (MnC)"),
        ("Dual Degree Programs (BS-MS, 5-year integrated)", "BS-MS in Information Technology"),
        ("Postgraduate Programs (2 years)", "1. M.Tech. (ICT) 2. M.Sc. (IT) 3. M.Des."),
        ("Doctoral Program", "Ph.D. in ICT, Mathematics and Humanities"),
        ("Contact Us", "Email the academic office for questions."),
    ], start=1)
]
_CAREERS = _evidence_doc("careers", title="Faculty Positions", h2="Application Process",
                         relative_path="data/policies/faculty_tenure.md",
                         text="DAU invites applications for undergraduate and postgraduate teaching programmes.")


@pytest.mark.parametrize("query", [
    "What undergraduate and postgraduate programmes does DAU offer?",
    "Which programs are offered at DAU?",
])
def test_programme_question_puts_the_programme_list_first(monkeypatch, query):
    out = _run_planned(monkeypatch, query, [_CAREERS], _hosted_scores({"careers": 0.998}),
                       folders=("academics",), chunks=[_CAREERS] + _PROGRAMME_LIST)
    assert [c["metadata"].get("h2") for c in out["chunks"]][:4] == [d["metadata"]["h2"] for d in _PROGRAMME_LIST[:4]]


def test_dual_degree_and_bs_ms_are_the_same_phrase(monkeypatch):
    fee = _evidence_doc("bsms-fee", title="BS-MS (Data Science & AI) Admissions", h2="Fees Structure",
                        relative_path="data/admissions/dual_degree_admissions/bs_ms_dsai.md",
                        text="BS-MS counselling fee: Rs. 1,75,000.")
    query = "What is the fee for the dual degree programme at DAU?"
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    assert fallback_relevance(query, fee["metadata"]) > 0
    assert fallback_relevance("What is the fee for the BS-MS programme?", fee["metadata"]) > 0
    assert [c["id"] for c in _run_planned(monkeypatch, query, [fee], _hosted_scores({"bsms-fee": 0.30}))["chunks"]] == ["bsms-fee"]


# ── GTE rescue, loose tier & scope checks ────────────────────────────────────


def _gte_scores(scores):
    return lambda query, candidates: list(gte_rank_bonus(_hosted_scores(scores)(query, candidates)))


@pytest.mark.parametrize("query", [
    "Padhai ke liye paiso ki madad kaise milegi?",
    "Where can I get mony suport?",
    "My family cannot afford tuition. What help is there?",
])
def test_gte_keeps_semantic_top_five_without_literal_overlap(monkeypatch, query):
    docs = [_evidence_doc(str(i), title="Financial Aid", text=f"Merit scholarships category {i}",
                          relative_path=f"data/admissions/{i}.md") for i in range(5)]
    docs.append(_evidence_doc("decoy", title=query, text=query))
    scores = dict(zip([d["id"] for d in docs], [.98, .85, .7, .55, .25, .22]))
    assert fallback_relevance(query, docs[0]["metadata"]) == 0
    out = _run_planned(monkeypatch, query, docs, _gte_scores(scores), provider="lambda")
    assert [c["id"] for c in out["chunks"]] == ["0", "1", "2", "3", "4"] and out["chunks"][0]["cross_score"] is not None


@pytest.mark.parametrize("query,score", [
    ("Padhai ke liye paiso ki madad kaise milegi?", .879),
    ("What is the helicopter parking fee on campus?", .99),
    ("What was the tuition for IT312 in 2025?", .99),
    ("Where is IT312 taught?", .99),
])
def test_gte_keeps_negative_guards(monkeypatch, query, score):
    doc = _evidence_doc("other", title="Campus expenses", text="IT311 tuition and parking fees for 2024")
    assert _run_planned(monkeypatch, query, [doc], _gte_scores({"other": score}), provider="lambda")["chunks"] == []


@pytest.mark.parametrize("enabled", [False, True])
def test_optional_gte_rescue_keeps_supported_paraphrase_with_warning(monkeypatch, enabled):
    monkeypatch.setenv("AURA_GTE_EVIDENCE_RESCUE", str(enabled))
    doc = _evidence_doc("funding", title="Financial Aid", text="The merit scholarship covers all tuition fees.")
    query = "Which merit scholarship pays tuition fees?"
    assert fallback_relevance(query, doc["metadata"]) == 0
    out = _run_planned(monkeypatch, query, [doc], _gte_scores({"funding": .87}), provider="lambda")
    assert bool(out["chunks"]) == enabled and ('<loose_match q="1">' in out["context"]) == enabled
    if enabled:
        assert out["chunks"][0]["relevance_score"] == .87


@pytest.mark.parametrize("limit,score,kept", [
    (None, .87, False), ("0.84", .87, True), ("0.84", .83, False), ("invalid", .87, False), ("nan", .87, False),
])
def test_gte_loose_tier_keeps_near_misses_with_warning(monkeypatch, limit, score, kept):
    if limit is None:
        monkeypatch.delenv("AURA_GTE_LOOSE_SCORE", raising=False)
    else:
        monkeypatch.setenv("AURA_GTE_LOOSE_SCORE", limit)
    doc = _evidence_doc("aid", title="Financial Aid", text="Merit scholarships for students")
    out = _run_planned(monkeypatch, "My family cannot afford it. What help is there?", [doc],
                       _gte_scores({"aid": score}), provider="lambda")
    assert bool(out["chunks"]) == kept and ('<loose_match q="1">' in out["context"]) == kept


@pytest.mark.parametrize("page,kept", [("HM 344 Semiotics course outline", True), ("HM 345 Semiotics course outline", False)])
def test_course_code_written_with_a_space_matches(monkeypatch, page, kept):
    doc = _evidence_doc("course", title=page, text="Signs, codes and meaning.")
    out = _run_planned(monkeypatch, "semiotics HM344 course", [doc], _gte_scores({"course": .91}), provider="lambda")
    assert bool(out["chunks"]) == kept


@pytest.mark.parametrize("query,kept", [
    ("cheese burger kitne ka", True),
    ("samosa ka rate", False),
    ("cheese burger 2019 me kitne ka tha", False),
])
def test_a_hinglish_question_is_matched_by_its_english_words(monkeypatch, query, kept):
    doc = _evidence_doc("menu", title="Cafeteria Menu", text="Item: Cheese Burger. Price (₹): ₹50")
    assert fallback_relevance(query, doc["metadata"]) == 0
    out = _run_planned(monkeypatch, query, [doc], _gte_scores({"menu": .60}), provider="lambda")
    assert bool(out["chunks"]) == kept and "<loose_match" not in out["context"]


@pytest.mark.parametrize("rank,kept", [(0, True), (3, False)])
def test_the_record_asked_about_is_kept_beside_other_members(monkeypatch, rank, kept):
    club = "Committee / Club: HOSTEL MANAGEMENT COMMITTEE"
    asked = _evidence_doc("asked", title="Core Members", h2=club, text="Name: Asha Rao. Role: Member",
                          relative_path="data/a.md")
    others = [_evidence_doc(f"other{i}", title="Winter list", text=f"HMC. Asha Rao's team. Member {i}",
                            relative_path=f"data/b{i}.md") for i in range(4)]
    order = others[:rank] + [asked] + others[rank:]
    scores = {doc["id"]: .8 - .05 * i for i, doc in enumerate(order)}
    out = _run_planned(monkeypatch, "asha rao hmc", order, _gte_scores(scores), provider="lambda")
    assert ("asked" in [c["id"] for c in out["chunks"]]) == kept


def test_gte_loose_tier_keeps_year_and_course_checks(monkeypatch):
    monkeypatch.setenv("AURA_GTE_LOOSE_SCORE", "0.84")
    doc = _evidence_doc("other", title="Fees", text="IT311 tuition for 2024")
    assert _run_planned(monkeypatch, "How costly was IT312 in 2025?", [doc],
                        _gte_scores({"other": .87}), provider="lambda")["chunks"] == []


@pytest.mark.parametrize("query,text,kept", [
    ("What is the hostel fee at the DAU Pune campus?", "Hostel fee per semester", False),
    ("What is the MBA tuition fee at DAU?", "Tuition fee per semester", False),
    ("Who heads the aerospace engineering department?", "Department heads", False),
    ("I did bcom, can I apply for MSc IT?", "MSc IT applicants need 60% marks", True),
    ("im in final year bcom, can i apply for msc it", "MSc IT applicants need 60% marks", True),
    ("Can I do bcom at DAU?", "BTech applicants need 60% marks", False),
    ("I want to do MCA after my BCA, is it there?", "MSc IT applicants need 60% marks", False),
    ("I did BCA, what is the MBA fee?", "Tuition fee per semester", False),
    ("Which alum did an MBA?", "An alum completed an MBA", True),
    ("When does the DAU campus in Mumbai open?", "The campus opens in July", False),
    ("Which university office handles my Delhi trip claim?", "Accounts office handles travel claims", True),
    ("What is the BEd fee at DAU?", "Tuition fee per semester", False),
    ("What is the B.Ed fee at DAU?", "Tuition fee per semester", False),
    ("How do I join the nursing programme?", "Admission steps", False),
    ("Is a bed provided in the hostel?", "Rooms have a cot and mattress", True),
    ("Who is on the nursing staff at night?", "The male nurse is on duty", True),
    ("Is there a pharmacy on campus?", "Medicines are kept at the medical centre", True),
    ("I studied in Dubai, what marks do I need?", "NRI applicants need 80% marks", True),
    ("Does the Mumbai centre host the exam for DAU?", "Exam centres: Mumbai, Ahmedabad", True),
])
def test_lambda_needs_the_outside_name_in_the_passage(monkeypatch, query, text, kept):
    doc = _evidence_doc("page", title="DAU page", text=text)
    assert bool(_run_planned(monkeypatch, query, [doc], _gte_scores({"page": .95}), provider="lambda")["chunks"]) == kept


def test_gte_rescue_guards_against_incidental_names_scores_and_identifiers(monkeypatch):
    monkeypatch.setenv("AURA_GTE_EVIDENCE_RESCUE", "true")
    lead = _evidence_doc("lead", text="The campus will open for admissions in July.")
    tail = _evidence_doc("tail", text="Campus admissions staff attended a fair in Riverton.")
    assert not _run_planned(monkeypatch, "When does the campus in Riverton open for admissions?", [lead, tail],
                            _gte_scores({"lead": .87, "tail": .86}), provider="lambda")["chunks"]

    hit = dict(_SCHOLARSHIPS, gte_bonus=0, relevance_score=.88, cross_score=2)
    for extra in ({"cross_score": None}, {"retrieval_fallback": True}, {"relevance_score": .84}):
        assert not pr._gte_supported_passages("merit scholarship financial aid", [{**hit, **extra}])
    for suffix in ("in 2025", "for IT312", "for XQZ", "in Riverton"):
        assert not pr._gte_supported_passages("merit scholarship financial aid " + suffix, [hit])


_POLICY = _evidence_doc("policy", title="Placement Policy 2026-27", relative_path="data/placements/policy.md",
                        text="Category I: firms offering INR 10 lakhs per annum and above.")
_STATS = _evidence_doc("stats", title="Placement Statistics 2025-26", relative_path="data/placements/stats.md",
                       text="Average package by branch.")


@pytest.mark.parametrize("provider,scale", [("lambda", 1.0), ("pinecone", 0.7)])
@pytest.mark.parametrize("flag,policy,stats,kept", [
    ("false", .87, .85, ["stats"]),
    ("true", .87, .85, ["policy", "stats"]),
    ("true", .85, .87, ["stats"]),
])
def test_rescue_keeps_another_year_only_when_it_outscored_the_asked_year(
        monkeypatch, provider, scale, flag, policy, stats, kept):
    monkeypatch.setenv("AURA_GTE_LOOSE_SCORE", "0.84")
    monkeypatch.setenv("AURA_RAG_BORDERLINE_EVIDENCE", "true")
    monkeypatch.setenv("AURA_RAG_RESCUE_RANKED_EVIDENCE", flag)
    scores = {"policy": policy * scale, "stats": stats * scale}
    rerank = _gte_scores(scores) if provider == "lambda" else _hosted_scores(scores)
    out = _run_planned(monkeypatch, "How is a 9.5 LPA firm categorized under the 2025-26 rules?", [_POLICY, _STATS],
                       rerank, folders=("placements",), provider=provider)
    assert [c["id"] for c in out["chunks"]] == kept
    assert "<loose_match" in out["context"]
    assert ("say which year it covers" in out["context"]) == ("policy" in kept)


def test_ranked_rescue_keeps_score_and_course_code_limits(monkeypatch):
    monkeypatch.setenv("AURA_GTE_LOOSE_SCORE", "0.84")
    monkeypatch.setenv("AURA_RAG_RESCUE_RANKED_EVIDENCE", "true")
    for query, score in (("How is a 9.5 LPA firm categorized under the 2025-26 rules?", .83),
                         ("How costly was IT312 in 2025?", .87)):
        assert _run_planned(monkeypatch, query, [_POLICY], _gte_scores({"policy": score}),
                            folders=("placements",), provider="lambda")["chunks"] == []


def test_lower_passage_leads_rescue_only_with_the_identifier(monkeypatch):
    monkeypatch.setenv("AURA_GTE_EVIDENCE_RESCUE", "true")
    mk = lambda text, score: dict(metadata={"text": text}, gte_bonus=0, cross_score=2, relevance_score=score)
    general, named = mk("Letter grades and award of degree", .839), mk(
        "BTech rule: a DX grade is given below the required attendance", .827)
    query = "What are the grading rules or DX grade conditions in BTech requirements?"
    monkeypatch.setenv("AURA_RAG_RESCUE_RANKED_EVIDENCE", "false")
    assert pr._gte_supported_passages(query, [general, named]) == []
    monkeypatch.setenv("AURA_RAG_RESCUE_RANKED_EVIDENCE", "true")
    assert pr._gte_supported_passages(query, [general, named]) == [named]
    assert pr._gte_supported_passages(query.replace("DX", "QZ"), [general, named]) == []
    assert pr._gte_supported_passages("grading rules grade conditions btech attendance", [general, named]) == []


def test_ranked_rescue_attaches_the_neighbouring_section(monkeypatch):
    monkeypatch.setenv("AURA_GTE_LOOSE_SCORE", "0.84")
    expanded = []
    monkeypatch.setattr(RetrievalPipeline, "chunk_by_coordinate", {("d", 1): {}}, raising=False)
    monkeypatch.setattr(RetrievalPipeline, "_expand_adjacent_chunks",
                        lambda self, chunks, *, expand_ids, **kw: expanded.append(set(expand_ids)) or chunks)
    docs = [_evidence_doc(str(i), title="Attendance", text=f"Instructor rule {i}",
                          relative_path="data/policies/attendance.md") for i in range(5)]
    scores = {str(i): .87 - i / 100 for i in range(5)}
    for flag, wanted in (("false", {"0"}), ("true", {"0", "1", "2"})):
        expanded.clear()
        monkeypatch.setenv("AURA_RAG_RESCUE_RANKED_EVIDENCE", flag)
        out = _run_planned(monkeypatch, "Can a lecturer decide leave limits?", docs, _gte_scores(scores),
                           provider="lambda")
        # Every passage brings its neighbours; `wanted` is the set kept when they do not fit.
        assert len(out["chunks"]) == 5 and expanded == [wanted, {"0", "1", "2", "3", "4"}]


def test_gte_rescue_floor_body_anchors_and_detailed_leader(monkeypatch):
    monkeypatch.setenv("AURA_GTE_EVIDENCE_RESCUE", "true")
    query = "merit scholarships financial aid"
    hit = dict(_SCHOLARSHIPS, relevance_score=.88, cross_score=2)
    assert not pr._gte_supported_passages(query, [hit])
    hit["gte_bonus"] = 0
    assert pr._gte_supported_passages(query, [hit]) == [hit]
    assert not pr._gte_supported_passages(query, [hit], floor=.89)
    hit["metadata"] = {"title": query, "text": "Document Title: " + query + "\nUnrelated body."}
    assert not pr._gte_supported_passages(query, [hit])

    q2 = "merit scholarship tuition fees renewal"
    mk = lambda text, score: dict(metadata={"text": text}, gte_bonus=0, cross_score=2, relevance_score=score)
    lead, related, unrelated, weak = (
        mk("merit scholarship tuition", .87), mk("merit scholarship tuition renewal", .82),
        mk("tuition fees renewal", .83), mk("merit scholarship tuition renewal", .79),
    )
    assert pr._gte_supported_passages(q2, [lead, unrelated, related, weak]) == [lead, related]
    assert pr._gte_supported_passages(q2, [lead, related], floor=.84) == [lead]
    assert not pr._gte_supported_passages(q2, [related, weak])

    leader = dict(metadata={"text": q2}, gte_bonus=0, cross_score=2, relevance_score=.82)
    assert pr._gte_supported_passages(q2, [leader]) == [leader]
    assert not pr._gte_supported_passages(q2 + " in Riverton", [leader])
    assert not pr._gte_supported_passages(q2 + " hostel accommodation expenses", [leader])
    leader["metadata"] = {"title": q2, "text": "Document Title: " + q2 + "\nTuition fees"}
    assert not pr._gte_supported_passages(q2, [leader])


@pytest.mark.parametrize("query", [
    "Which program outcomes is this course mapped to?",
    "Which semester and program is MC124 placed in?",
    "Which student participated in a conference programme?",
    "Which government school visited under an NCERT programme?",
    "Device modeling workshop is under which programme and year?",
    "Which programs require a portfolio?",
])
def test_incidental_programme_mentions_do_not_pin_the_catalogue(query):
    assert not pr.asks_for_programme_list(query)


@pytest.mark.parametrize("topic", ["Semester Registration Procedures", "Add Drop Guidelines"])
def test_audit_student_scope_preserves_restricted_access(monkeypatch, topic):
    from eval.run_audit_eval import _audit_scope

    doc = _evidence_doc("policy", title=topic, text=topic, authorization=["student"], applicability_scope="global")
    for role, scope, expected in [
        ("student", _audit_scope("student"), ["policy"]),
        ("student", None, []),
        ("public", _audit_scope("public"), []),
    ]:
        assert [c["id"] for c in _run_planned(monkeypatch, topic, [doc], _hosted_scores({"policy": .99}),
                                              role=role, scope=scope)["chunks"]] == expected


def test_a_named_programme_is_reranked_by_its_page_name_without_other_programmes(monkeypatch):
    query = "What are the core subjects of the Mathematics and Computing programme at DAU?"
    docs = [
        _evidence_doc("mnc", title="B.Tech. (MnC)", text="Foundation Courses: 28 compulsory courses.",
                      relative_path="data/academics/btech_mnc.md"),
        _evidence_doc("csai", title="B.Tech. (CS and AI)", text="Foundation Courses: 30 compulsory courses.",
                      relative_path="data/academics/btech_csai.md"),
    ]
    asked = []
    def rerank(q, candidates):
        asked.append((q, {c["id"] for c in candidates}))
        return _hosted_scores({"mnc": 0.95 if "(MnC)" in q else 0.03, "csai": 0.80})(q, candidates)

    monkeypatch.setenv("AURA_RAG_PROGRAMME_NAMES", "false")
    assert [c["id"] for c in _run_planned(monkeypatch, query, docs, rerank)["chunks"]] == ["csai"]
    monkeypatch.setenv("AURA_RAG_PROGRAMME_NAMES", "true")
    assert [c["id"] for c in _run_planned(monkeypatch, query, docs, rerank)["chunks"]] == ["mnc"]
    assert "(MnC)" in asked[-1][0] and asked[-1][1] == {"mnc"}


def test_hosted_rerank_does_not_retry_same_request_on_429(monkeypatch):
    class RateLimitError(RuntimeError):
        status = 429

    attempts, sleeps = [], []

    def rerank(**_kwargs):
        attempts.append(1)
        raise RateLimitError("Too Many Requests")

    monkeypatch.setattr(pr, "_get_pinecone_client", lambda: NS(inference=NS(rerank=rerank)))
    monkeypatch.setattr(pr, "_rerank_http_timeout", lambda default_seconds=6.0: 5.0)
    monkeypatch.setattr(pr.time, "sleep", lambda s: sleeps.append(s))

    with pytest.raises(RateLimitError):
        pr.hosted_rerank("hostel fees", [_candidate("hostel", "Hostel fees: 50000")])
    assert len(attempts) == 1 and sleeps == []


def test_dense_backed_fallback_rescues_during_reranker_cooldown_and_rejects_mismatches(monkeypatch):
    chunks_meta = [
        {"chunk_id": "good", "title": "Environment and Energy Policy", "relative_path": "data/policies/env.md",
         "text": "The institute targets solar rooftop panels and LED conversion across campus.",
         "authorization": ["public"], "document_id": "doc-env", "chunk_index": 0},
        {"chunk_id": "wrong_year", "title": "Holiday List 2025", "relative_path": "data/student_services/holiday_2025.md",
         "text": "Holidays observed in 2025.", "authorization": ["public"], "document_id": "doc-h25", "chunk_index": 0},
        {"chunk_id": "good_year", "title": "Holiday List 2026", "relative_path": "data/student_services/holiday_2026.md",
         "text": "Holidays observed in calendar year 2026 at DAU.", "authorization": ["public"], "document_id": "doc-h26", "chunk_index": 0},
        {"chunk_id": "wrong_course", "title": "IT301 Syllabus", "relative_path": "data/academics/it301.md",
         "text": "Syllabus for IT301.", "authorization": ["public"], "document_id": "doc-it301", "chunk_index": 0},
        {"chunk_id": "outside_campus", "title": "Mumbai Campus", "relative_path": "data/other/mumbai.md",
         "text": "Details about the Mumbai campus.", "authorization": ["public"], "document_id": "doc-mum", "chunk_index": 0},
    ]
    local_map = {c["chunk_id"]: c for c in chunks_meta}
    p = RetrievalPipeline.__new__(RetrievalPipeline)
    p.bm25 = NS(chunks=chunks_meta, retrieve=lambda *a, **kw: [])
    p.retriever = NS(
        bm25=p.bm25, embed_query=lambda q: [0.1, 0.2],
        index=NS(query=lambda **kw: {"matches": [
            {"id": "good", "score": 0.42}, {"id": "wrong_year", "score": 0.85},
            {"id": "good_year", "score": 0.40}, {"id": "wrong_course", "score": 0.90},
            {"id": "outside_campus", "score": 0.88},
        ]}),
    )
    p.entity_retriever = NS(_chunk_map=local_map, retrieve_by_entities=lambda *a, **kw: [])
    p.builder = ContextBuilder()
    p._multi_pool = ContextThreadPoolExecutor(max_workers=2)
    monkeypatch.setattr("pipeline.retrieval.artifacts.require_bundle", lambda: {})
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("RERANKER_MODE", "pinecone")
    monkeypatch.setattr(pr, "_rerank_retry_at", 0.0)
    monkeypatch.setattr(pr, "hosted_rerank", Mock(side_effect=RuntimeError("429 RESOURCE_EXHAUSTED")))

    try:
        res = pr.retrieve_planned(p, {"sub_queries": [{"query": "xyzunmatched energygoal", "folders": ["policies"], "entities": {}}]}, include_folder_dense=False)
        assert res["degraded"] == ["reranker_unavailable"] and "good" in [c["id"] for c in res["chunks"]]
        assert all(c.get("dense_fallback") is True for c in res["chunks"])

        res_year = pr.retrieve_planned(p, {"sub_queries": [{"query": "2026 DAU xyzunmatched", "folders": ["student_services"], "entities": {}}]}, include_folder_dense=False)
        assert res_year["degraded"] == ["reranker_cooldown"] and [c["id"] for c in res_year["chunks"]] == ["good_year"]
        assert res_year["chunks"][0]["dense_fallback"] is True

        assert pr.retrieve_planned(p, {"sub_queries": [{"query": "IT999 xyzunmatched", "folders": ["academics"], "entities": {}}]}, include_folder_dense=False)["chunks"] == []
        res_outside = pr.retrieve_planned(p, {"sub_queries": [{"query": "Delhi campus xyzunmatched", "folders": ["infrastructure"], "entities": {}}]}, include_folder_dense=False)
        assert "outside_campus" not in [c["id"] for c in res_outside["chunks"]]

        monkeypatch.setenv("RERANKER_MODE", "off")
        res_off = pr.retrieve_planned(p, {"sub_queries": [{"query": "2026 DAU xyzunmatched", "folders": ["student_services"], "entities": {}}]}, include_folder_dense=False)
        assert res_off["chunks"] == [] and res_off["abstention_reason"] == "reranker_disabled"

        monkeypatch.setenv("RERANKER_MODE", "pinecone")
        p.retriever.index = NS(query=lambda **kw: {"matches": [{"id": "good_year", "score": 0.34}]})
        assert pr.retrieve_planned(p, {"sub_queries": [{"query": "2026 DAU xyzunmatched", "folders": ["student_services"], "entities": {}}]}, include_folder_dense=False)["chunks"] == []
    finally:
        p._multi_pool.shutdown()


# ── Wave 2 retrieval, Voyage, directory & streaming regressions ──────────────


def test_bm25_field_operators_compose_and_handle_lists():
    matcher = BM25Retriever.__new__(BM25Retriever)
    metadata = {"course_code": "IT314 / CS314", "semester": 4, "tags": ["required"], "flag": True}
    assert matcher._matches_filter(metadata, {"course_code": {"$eq": "IT314", "$in": ["CS314"]}})
    assert matcher._matches_filter(metadata, {"semester": {"$gte": 4, "$lt": 5, "$exists": True}})
    assert not matcher._matches_filter(metadata, {"semester": {"$gte": 4, "$lt": 4}})
    assert not matcher._matches_filter(metadata, {"tags": {"$ne": "required"}})
    assert not matcher._matches_filter(metadata, {"flag": {"$gt": 0}})
    assert matcher._matches_filter(metadata, {"missing": {"$exists": False}})
    with pytest.raises(ValueError, match="Unsupported BM25"):
        matcher._matches_filter(metadata, {"semester": {"$eq": 3, "$bogus": 1}})


def test_fusion_preserves_entity_hits_and_rank_when_entity_budget_is_full():
    higher, lower = {"id": "higher"}, {"id": "lower", "entity_match": True}
    fused = pr.fuse([[higher, lower], [{**higher, "entity_match": True}, lower]], [])
    assert fused[0]["entity_match"] is True
    assert [row["id"] for row in pr.cap_candidates(fused, [], limit=1)] == ["higher"]


def test_public_person_index_uses_public_headings_and_known_initials():
    names = _public_person_names([
        {"cluster": "people", "h2": "Test Scholar", "authorization": ["public"]},
        {"cluster": "achievements", "h3": "Test Achiever (Batch 2013)", "authorization": ["public"]},
        {"cluster": "faculty", "title": "Test Professor", "authorization": ["public"]},
        {"cluster": "alumni", "title": "Restricted Person", "authorization": ["superadmin"]},
    ], {"TP": "Test Professor"})
    assert matches_campus_directory_query("Who is Test Scholar?", names)
    assert matches_campus_directory_query("Who is Test Achiever?", names)
    assert matches_campus_directory_query("Who is TP?", names)
    assert not matches_campus_directory_query("Who is Restricted Person?", names)
    assert not matches_campus_directory_query("What is Test Scholar's CGPA?", names)


@pytest.mark.parametrize("query", ["I am confused", "I'm studying", "I am an alumnus", "I am depressed", "I am applying"])
def test_name_setting_distinguishes_states_and_declared_names(query):
    assert not NAME_SETTING_PAT.fullmatch(query)
    assert NAME_SETTING_PAT.fullmatch("My name is Test Scholar")


def test_course_lookup_chooses_longest_whole_name(monkeypatch):
    monkeypatch.setattr("pipeline.retrieval.query_planner._course_name_index",
                        lambda: {"data": ["SHORT"], "data science": ["LONG"]})
    assert resolve_course_name_to_code("what is Data Science?", {"course_name": "Data Science"})["course_code"] == "LONG"
    assert "course_code" not in resolve_course_name_to_code("metadata", {"course_name": "metadata"})


def test_mixed_personal_turn_clears_public_folder_plan():
    graph = AuraChatGraph.__new__(AuraChatGraph)
    plan = {"intent": "public_rag", "safety": "safe", "sub_queries": [{"query": "Hostel policy", "folders": ["student_services"]}]}
    graph.pipeline = NS(planner=NS(plan_turn=Mock(return_value=plan)))
    state = graph._n_plan_turn({"query": "Sync my timetable to Google Calendar and what is the hostel policy?", "folder_plan": plan})
    assert state["folder_plan"] == {} and "query_type" not in state


def test_scoped_answer_profile_preserves_display_name():
    graph = AuraChatGraph.__new__(AuraChatGraph)
    scope = NS(programme_id="btech-ict", degree_level="undergraduate", admission_year=2024, current_semester=3, branch_id=None)
    profile = graph._answer_profile({"academic_scope": scope, "display_profile": {"name": "Test Student"}})
    assert profile["name"] == "Test Student" and profile["programme"] == "btech-ict"


@pytest.mark.parametrize("row", [{"index": 0}, {"index": 0, "relevance_score": True}, {"index": 0, "relevance_score": 2}])
def test_voyage_validates_score_and_falls_back(monkeypatch, row):
    monkeypatch.setenv("RERANKER_MODE", "voyage")
    monkeypatch.setenv("VOYAGE_API_KEY", "synthetic-test-key")
    monkeypatch.setenv("PINECONE_API_KEY", "synthetic-test-key")
    monkeypatch.setattr(pr, "_rerank_retry_at", 0.0)
    candidate = {"id": "candidate", "metadata": {"faculty_name": ["Alpha Person", "Beta Person"]}}
    response = Mock()
    response.json.return_value = {"data": [row]}
    session = NS(post=Mock(return_value=response))
    monkeypatch.setattr(pr, "_get_voyage_session", lambda: session)
    pinecone = Mock(return_value=[candidate])
    monkeypatch.setattr(pr, "hosted_rerank", pinecone)
    assert pr.rank_candidates("question", [candidate]) == ([candidate], "voyage_fallback_pinecone")
    pinecone.assert_called_once_with("question", [candidate])
    assert session.post.call_args.kwargs["json"]["documents"] == ["Faculty: Alpha Person, Beta Person"]


def test_directory_no_evidence_returns_source_free_clarification():
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = NS(get_context=Mock(return_value={"chunks": [], "sources": []}))
    result = graph._n_public_rag({"query": "Who is Unlisted Person?", "query_type": "PUBLIC", "history": []})["result"]
    assert "department, course, or club" in result["answer"] and result["sources"] == []


def test_stream_redaction_preserves_markdown_line_breaks():
    answer = "Here are the hours:\n\n- Monday: 9 AM\n- Tuesday: 10 AM"
    graph = AuraChatGraph.__new__(AuraChatGraph)
    streamed = []
    graph.generator = NS(generate=lambda **kw: [kw["on_delta"](ch) for ch in answer] and answer)
    result = graph._n_generate({"query": "What are the opening hours?", "query_type": "PUBLIC", "on_delta": streamed.append})["result"]
    assert "".join(streamed) == result["answer"] == answer


def test_ict_wrong_global_degree_never_reaches_reranker(monkeypatch):
    wrong = _evidence_doc("wrong", title="M.Tech. (ICT) - All India Category",
                          applicability_scope="global", text="GATE eligibility")
    right = _evidence_doc("right", title="B.Tech. (ICT) admissions",
                          applicability_scope="global", text="BTech ICT admission eligibility")

    def rerank(query, hits):
        assert [c["id"] for c in hits] == ["right"]
        return _hosted_scores({"right": .99})(query, hits)

    out = _run_planned(monkeypatch, "BTech ICT admission eligibility", [wrong, right], rerank)
    assert [c["id"] for c in out["chunks"]] == ["right"]


@pytest.mark.parametrize("role,score,expected", [
    ("public", .35, False), ("student", .35, False),  # absent student scope
    ("faculty", .001, False), ("faculty", .35, True),
])
def test_record_lookup_respects_eligibility_and_real_score_floor(monkeypatch, role, score, expected):
    row = _evidence_doc("mentor", title="Programme coordinators", authorization=["faculty", "student"],
                        text="Program: M.Sc. (DS). Coordinator: Prof. Example. Contact: ds@example.org")
    out = _run_planned(monkeypatch, "I'm in MSc Data Science, who should I mail about a course issue?",
                       [row], _hosted_scores({"mentor": score}), role=role)
    assert ("ds@example.org" in out["context"]) == expected
    assert ("<record_scope>" in out["context"]) == expected


@pytest.mark.parametrize("query,include_larger", [
    ("apple milkshake price", True), ("apple milkshake 200 ml price", False),
])
def test_matching_table_neighbors_only(monkeypatch, query, include_larger):
    def row(index, item, price):
        return _evidence_doc(str(index), document_id="menu", chunk_index=index, title="Canteen menu",
                             text=f"Item: {item}. Price (₹): ₹{price}")

    result = _run_planned(monkeypatch, query, [row(1, "Apple Milk Shake (200 ml)", 30)],
                          _hosted_scores({"1": .36}), neighbors=[
                              row(0, "Melon Juice (200 ml)", 20)["metadata"],
                              row(2, "Apple Milk Shake (300 ml)", 45)["metadata"],
                          ])
    assert "₹30" in result["context"] and "₹20" not in result["context"]
    assert ("₹45" in result["context"]) == include_larger


def test_lexical_sibling_cannot_borrow_the_university_name(monkeypatch):
    def university(index, name):
        return _evidence_doc(str(index), document_id="studies", chunk_index=index, title="PG Higher Studies",
                             text=f"Graduating year of the Student: 2015-16. Name of the  University/Institutions: "
                                  f"{name} University. Number of Students admitted: 1. Year of admission: 2016")

    docs = [university(1, "Oak"), university(2, "Elm")]
    monkeypatch.setattr(pr, "rank_candidates", lambda q, rows: (pr._soft_fallback(q, rows), "reranker_unavailable"))
    result = _run_planned(monkeypatch, "PG students admitted to Oak University 2015-16", docs, None)
    assert "Oak University" in result["context"] and "Elm University" not in result["context"]
    assert result["per_question"][0]["chunks"] == 1


@pytest.mark.parametrize("original,expanded,body", [
    ("Who is The Meet Virugama ?", "Who is faculty member Meet Virugama?", "Meet Virugama develops the university assistant."),
    ("Where is Lotus Hall?", "Where is Lotus Hall sports complex?", "Lotus Hall is on the west campus."),
    ("What is the Aurora Fellowship?", "What is the Aurora Fellowship stipend?", "The Aurora Fellowship supports research."),
])
def test_original_evidence_survives_invented_terms(monkeypatch, original, expanded, body):
    from pipeline.query_diagnostics import QueryDiagnostics, collect_diagnostics, safe_diagnostics

    docs = [_evidence_doc("public", text=body),
            _evidence_doc("private", text=body + " restricted", authorization=["faculty"])]
    trace = QueryDiagnostics()
    with collect_diagnostics(trace):
        result = _run_planned(monkeypatch, expanded, docs, None, provider="off", original=original)
    assert [c["id"] for c in result["chunks"]] == ["public"]
    saved = safe_diagnostics(trace.snapshot())
    assert saved["searches"][0]["selected"] == 1
    assert saved["searches"][0]["recovered"] == 1
    assert original not in str(saved) and body not in str(saved)


def test_literal_recovery_respects_followups_user_constraints_and_model_rejections():
    assert not pr._literal_lookup("Where is their club?", "Where is their campus club?")
    assert not pr._literal_lookup("Who is she?", "Who is she in the faculty?")
    record = _evidence_doc("entry", text="Rina Sen leads the team.")
    record.update(retrieval_fallback=True, cross_score=None)
    for question in ("Who is Rina Sen in 2027?", "What is Rina Sen's email?", "Who is Rina Das?"):
        assert not list(pr._literal_matches(question, [record], {"entry"}))
    assert not list(pr._literal_matches("Who is Rina Sen?", [record], set()))
    assert not list(pr._literal_matches("Who is Rina Sen?", [{**record, "cross_score": -9}], {"entry"}))
