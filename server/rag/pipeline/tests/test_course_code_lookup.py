import json

import pytest

from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.course_codes import normalize_codes, referenced_codes
from pipeline.retrieval.relevance import fallback_relevance


@pytest.fixture
def catalog(tmp_path):
    rows = [
        {"chunk_id": "entry", "title": "Programme catalogue", "course_code": "PC-206",
         "text": "Course Name: Database Management Systems\nCourse Code: PC 206", "authorization": ["public"]},
        {"chunk_id": "restricted", "title": "PC206", "course_code": "PC206",
         "text": "Internal PC206 prerequisites", "authorization": ["faculty"]},
        {"chunk_id": "other", "title": "PC2060", "course_code": "PC2060",
         "text": "Prerequisites for a different course with a longer code", "authorization": ["public"]},
    ]
    rows.extend({"chunk_id": str(i), "text": "Unrelated catalogue material",
                 "authorization": ["public"]} for i in range(12))
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps(rows))
    return BM25Retriever(path)


@pytest.mark.parametrize("ref", ["PC206", "pc 206", "PC-206", "PC‑206"])
def test_lookup_reaches_same_visible_course_record(catalog, ref):
    query = f"What is {ref}?"
    hits = catalog.retrieve(query, top_k=1, metadata_filter={"authorization": {"$in": ["public"]}})
    assert hits[0]["id"] == "entry"
    assert fallback_relevance(query, hits[0]["metadata"]) == 1
    assert "Course Code: PC 206" in hits[0]["metadata"]["text"]


def test_explicit_offering_lookup_accepts_legacy_metadata(catalog):
    hits = catalog.retrieve("PC206", metadata_filter={"course_code": "PC206", "authorization": {"$in": ["public"]}})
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
    rows = []
    for key, term, year in [
        ("previous", "Winter", "2025-26"),
        ("autumn", "Autumn", "2026-27"),
        ("current", "Winter", "2026-27"),
        ("restricted", "Winter", "2027-28"),
    ]:
        rows.append({
            "chunk_id": key, "title": "DS611 Numerical Optimization",
            "course_code": "DS611", "h2": "Evaluation / Grading Scheme",
            "text": "DS611 grading scheme for numerical optimization",
            "semester": term, "academic_year": year, "is_latest": key == "current",
            "authorization": ["faculty" if key == "restricted" else "student"],
        })
    rows.extend({"chunk_id": str(i), "text": "Other course", "authorization": ["student"]}
                for i in range(15))
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps(rows))
    hits = BM25Retriever(path).retrieve(
        question, top_k=1, metadata_filter={"authorization": {"$in": ["student"]}})
    assert [hit["id"] for hit in hits] == [expected]


def test_offering_preference_preserves_comparisons_and_unrelated_ranks():
    from pipeline.retrieval.course_codes import prefer_course_offerings

    old = {"course_code": "DS611", "academic_year": "2025-26", "is_latest": False,
           "semester": "Winter", "h2": "Course Overview"}
    current = {**old, "academic_year": "2026-27", "is_latest": True}
    ranked = [{"metadata": m} for m in (old, {**old, "course_code": "IT214"},
                                         {**old, "h2": "Course Description"}, current)]
    assert prefer_course_offerings("Compare DS611 policies", ranked) == ranked
    assert prefer_course_offerings("DS611 policy", ranked) == [ranked[3], *ranked[1:3], ranked[0]]


def test_new_single_course_offering_supersedes_joint_filing_for_named_code():
    from pipeline.retrieval.course_codes import prefer_course_offerings

    old = {"course_code": "MC321/IE406", "academic_year": "2025-26", "is_latest": False,
           "semester": "Winter", "h2": "Course Overview"}
    new = {**old, "course_code": "IE406", "academic_year": "2026-27", "is_latest": True}
    ranked = [{"metadata": old}, {"metadata": new}]
    assert prefer_course_offerings("IE406 policy", ranked) == ranked[::-1]
    assert prefer_course_offerings("MC321 policy", ranked) == ranked
