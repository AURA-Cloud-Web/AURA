"""Tests for BM25 source diversity, stale-index refresh, heading priority, and course-code lookup."""

from __future__ import annotations

import json
import math
import os

import pytest

from pipeline.retrieval import planned_retrieval, reranker
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.course_codes import (
    normalize_codes,
    prefer_course_offerings,
    referenced_codes,
)
from pipeline.retrieval.relevance import fallback_relevance
from pipeline.tests.helpers_rag import build_bm25_corpus


# ── BM25 source diversity & stale-index refresh ──────────────────────────────


@pytest.fixture
def diversity_index(tmp_path):
    def chunk(key, path, text, role="public"):
        return {"chunk_id": key, "relative_path": path, "text": text, "authorization": [role]}

    a = "data/one/handbook.md"
    b = "data/two/handbook.md"
    rows = [
        chunk("first", a, "optics module"),
        chunk("sibling", a, "optics module"),
        chunk("other", b, "optics module"),
        chunk("legacy-1", None, "optics module"),
        chunk("legacy-2", None, "optics module"),
        chunk("specialized", a, "interferometry applications"),
        chunk("specialized-2", a, "interferometry instruments"),
        chunk("restricted", a, "optics " * 10, role="staff"),
    ]
    rows.extend(chunk(str(i), None, "unrelated material") for i in range(16))
    return build_bm25_corpus(tmp_path, rows)


def test_distinct_sources_win_close_ties_after_access_filtering(diversity_index):
    hits = diversity_index.retrieve("optics", top_k=5, metadata_filter={"authorization": {"$in": ["public"]}})
    assert [hit["id"] for hit in hits] == ["first", "other", "legacy-1", "legacy-2", "sibling"]
    assert hits[0]["score"] == hits[3]["score"] == 1.0
    assert 0 < hits[-1]["score"] < 1


def test_distinct_source_preference_keeps_relevant_siblings(diversity_index):
    hits = diversity_index.retrieve("interferometry", top_k=2)
    assert [hit["id"] for hit in hits] == ["specialized", "specialized-2"]


def test_source_keeps_strongest_passage_even_when_indexed_last(diversity_index):
    filters = {"authorization": {"$in": ["public", "staff"]}}
    for _ in range(2):
        hits = diversity_index.retrieve("optics", top_k=1, metadata_filter=filters)
        assert hits[0]["id"] == "restricted"


@pytest.fixture
def metadata_file(tmp_path):
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps([{"text": "attendance policy overview", "title": "A", "chunk_id": "c1"}]), encoding="utf-8")
    return path


def test_new_document_is_invisible_before_reingest(metadata_file):
    retriever = BM25Retriever(metadata_file)
    assert len(retriever.chunks) == 1


def test_retrieve_picks_up_documents_added_after_startup(metadata_file):
    retriever = BM25Retriever(metadata_file)
    assert len(retriever.chunks) == 1

    old_mtime = os.path.getmtime(metadata_file)
    metadata_file.write_text(
        json.dumps([
            {"text": "attendance policy overview", "title": "A", "chunk_id": "c1"},
            {"text": "scholarship eligibility criteria", "title": "B", "chunk_id": "c2"},
        ]),
        encoding="utf-8",
    )
    os.utime(metadata_file, (old_mtime + 2, old_mtime + 2))

    retriever.retrieve("scholarship", top_k=5)
    assert len(retriever.chunks) == 2


def test_no_unnecessary_rebuild_when_file_is_unchanged(metadata_file):
    retriever = BM25Retriever(metadata_file)
    first_bm25 = retriever.bm25
    retriever.retrieve("attendance", top_k=5)
    retriever.retrieve("attendance", top_k=5)
    assert retriever.bm25 is first_bm25


# ── Heading & section matching ───────────────────────────────────────────────


@pytest.mark.parametrize(("subject", "field"), [
    ("Arpit Rana", "title"), ("Aurora Fellowship", "h1"),
    ("Photon Laboratory", "h2"), ("Leave Entitlement", "h3"),
])
def test_heading_outranks_repeated_mentions(tmp_path, subject, field):
    rows = [
        {"chunk_id": "mention", "text": (subject + ". ") * 8, "authorization": ["public"]},
        {"chunk_id": "subject", field: subject, "text": "Eligibility, purpose and contact details.", "authorization": ["public"]},
        {"chunk_id": "private", "title": subject, "text": subject, "authorization": ["staff"]},
    ]
    retriever = build_bm25_corpus(tmp_path, rows, pad_count=8, pad_role="public")
    hits = retriever.retrieve(f"Tell me about {subject}", top_k=2,
                              metadata_filter={"authorization": {"$in": ["public"]}})
    assert [hit["id"] for hit in hits] == ["subject", "mention"]


@pytest.mark.parametrize(("query", "other_probability", "expected"), [
    ("Who is Arpit Rana?", .84, "profile"),
    ("Who is Arpit Rana?", .95, "lecture"),
    ("Which lecture featured Arpit Rana?", .84, "lecture"),
])
def test_legacy_rerank_balances_subject_and_evidence(monkeypatch, query, other_probability, expected):
    candidates = [
        {"id": "lecture", "metadata": {"title": "Visiting lecture", "text": "Arpit Rana gave the lecture."}},
        {"id": "profile", "metadata": {"title": "Arpit Rana", "text": "Research interests and biography."}},
    ]
    def rank(_query, hits):
        return [{**hit, "cross_score": math.log(p / (1 - p))}
                for hit, p in zip(hits, [other_probability, .80])], None

    monkeypatch.setenv("RERANKER_MODE", "pinecone")
    monkeypatch.setattr(planned_retrieval, "rank_candidates", rank)
    result = reranker.Reranker.__new__(reranker.Reranker).rerank(query, candidates, {})
    assert result[0]["id"] == expected


@pytest.mark.parametrize(("question", "section"), [
    ("Which subjects has Mira Smith taught?", "Teaching"),
    ("Where did Mira Smith study?", "Education"),
    ("Mira Smith ka research area kya hai?", "Specialization"),
    ("Who is eligible for the Aurora Grant?", "Eligibility"),
    ("Who does the Aurora Grant apply to?", "Scope"),
])
def test_requested_section_requires_matching_parent(tmp_path, question, section):
    parent = "Mira Smith" if "Mira" in question else "Aurora Grant"
    rows = [
        {"chunk_id": "mention", "title": parent, "h2": "News", "text": parent * 3, "authorization": ["public"]},
        {"chunk_id": "private", "title": parent, "h2": section, "text": "Additional details.", "authorization": ["staff"]},
        {"chunk_id": "partial", "title": parent.split()[0] + " Other", "h2": section, "text": "Additional details.", "authorization": ["public"]},
        {"chunk_id": "answer", "title": parent, "h2": section, "text": "Additional details.", "authorization": ["public"]},
    ]
    retriever = build_bm25_corpus(tmp_path, rows, pad_count=12, pad_role="public")
    hits = retriever.retrieve(question, metadata_filter={"authorization": {"$in": ["public"]}})
    assert hits[0]["id"] == "answer"
    assert not any(hit["id"] == "private" for hit in hits)


def test_compact_acronym_from_coordinated_title(tmp_path):
    rows = [
        {"chunk_id": "other", "title": "Networks", "text": "Curriculum"},
        {"chunk_id": "target", "title": "Degree in ML and CV", "text": "Curriculum"},
    ]
    hits = build_bm25_corpus(tmp_path, rows, pad_count=8).retrieve("MLCV curriculum")
    assert hits[0]["id"] == "target"


# ── Course code normalization, lookup & offering preference ──────────────────


@pytest.fixture
def course_catalog(tmp_path):
    rows = [
        {"chunk_id": "entry", "title": "Programme catalogue", "course_code": "PC-206",
         "text": "Course Name: Database Management Systems\nCourse Code: PC 206", "authorization": ["public"]},
        {"chunk_id": "restricted", "title": "PC206", "course_code": "PC206",
         "text": "Internal PC206 prerequisites", "authorization": ["faculty"]},
        {"chunk_id": "other", "title": "PC2060", "course_code": "PC2060",
         "text": "Prerequisites for a different course with a longer code", "authorization": ["public"]},
    ]
    return build_bm25_corpus(tmp_path, rows, pad_count=12, pad_role="public", pad_text="Unrelated catalogue material")


@pytest.mark.parametrize("ref", ["PC206", "pc 206", "PC-206", "PC‑206"])
def test_lookup_reaches_same_visible_course_record(course_catalog, ref):
    query = f"What is {ref}?"
    hits = course_catalog.retrieve(query, top_k=1, metadata_filter={"authorization": {"$in": ["public"]}})
    assert hits[0]["id"] == "entry"
    assert fallback_relevance(query, hits[0]["metadata"]) == 1
    assert "Course Code: PC 206" in hits[0]["metadata"]["text"]


def test_explicit_offering_lookup_accepts_legacy_metadata(course_catalog):
    hits = course_catalog.retrieve("PC206", metadata_filter={"course_code": "PC206", "authorization": {"$in": ["public"]}})
    assert [c["id"] for c in hits] == ["entry"]


def test_fallback_requires_both_identifier_and_requested_fact():
    course = {"course_code": ["IT401", "IT402"], "applicability_scope": "course",
              "title": "IT-402 Programming", "text": "Prerequisites include linear algebra."}
    assert fallback_relevance("IT 402 prerequisites?", course) == 1
    assert fallback_relevance("IT402 credits?", course) == 0
    assert fallback_relevance("IT402", {**course, "title": "Other course"}) == 0
    assert fallback_relevance("IT402", {**course, "course_code": "IT4020"}) == 0
    assert fallback_relevance("IT 402 credits?", {"text": "There are 402 credits."}) == 0
    assert fallback_relevance("library", {"text": "library"}) == 0
    assert fallback_relevance("scholarships for 100 students", {"text": "100 students receive scholarships"}) == 1


def test_course_codes_preserve_years_and_comparisons():
    q = "Compare IT 1001 and MA-1002 in 2026"
    assert referenced_codes(q) == {"IT1001", "MA1002"}
    assert normalize_codes(q, {"IT1001", "MA1002"}) == "Compare IT1001 and MA1002 in 2026"
    assert normalize_codes("IT10010", {"IT1001"}) == "IT10010"


@pytest.mark.parametrize(("question", "expected"), [
    ("DS611 grading scheme", "current"),
    ("Latest grading scheme for DS611", "current"),
    ("DS611 grading scheme Autumn 2026-27", "autumn"),
    ("DS611 grading scheme Winter 2025-26", "previous"),
    ("DS611 grading scheme Winter 2026", "previous"),
])
def test_offering_preference_before_top_k(tmp_path, question, expected):
    rows = [
        {
            "chunk_id": key, "title": "DS611 Numerical Optimization",
            "course_code": "DS611", "h2": "Evaluation / Grading Scheme",
            "text": "DS611 grading scheme for numerical optimization",
            "semester": term, "academic_year": year, "is_latest": key == "current",
            "authorization": ["faculty" if key == "restricted" else "student"],
        }
        for key, term, year in [
            ("previous", "Winter", "2025-26"),
            ("autumn", "Autumn", "2026-27"),
            ("current", "Winter", "2026-27"),
            ("restricted", "Winter", "2027-28"),
        ]
    ]
    retriever = build_bm25_corpus(tmp_path, rows, pad_count=15, pad_role="student", pad_text="Other course")
    hits = retriever.retrieve(question, top_k=1, metadata_filter={"authorization": {"$in": ["student"]}})
    assert [hit["id"] for hit in hits] == [expected]


def test_offering_preference_preserves_comparisons_and_unrelated_ranks():
    old = {"course_code": "DS611", "academic_year": "2025-26", "is_latest": False,
           "semester": "Winter", "h2": "Course Overview"}
    current = {**old, "academic_year": "2026-27", "is_latest": True}
    ranked = [{"metadata": m} for m in (old, {**old, "course_code": "IT214"},
                                         {**old, "h2": "Course Description"}, current)]
    assert prefer_course_offerings("Compare DS611 policies", ranked) == ranked
    assert prefer_course_offerings("DS611 policy", ranked) == [ranked[3], *ranked[1:3], ranked[0]]


def test_new_single_course_offering_supersedes_joint_filing_for_named_code():
    old = {"course_code": "MC321/IE406", "academic_year": "2025-26", "is_latest": False,
           "semester": "Winter", "h2": "Course Overview"}
    new = {**old, "course_code": "IE406", "academic_year": "2026-27", "is_latest": True}
    ranked = [{"metadata": old}, {"metadata": new}]
    assert prefer_course_offerings("IE406 policy", ranked) == ranked[::-1]
    assert prefer_course_offerings("MC321 policy", ranked) == ranked
