"""Compact index construction preserves BM25 scores, ranking and filtering."""

import json
import os
import re

import numpy as np
import pytest

from pipeline.retrieval import bm25_retriever
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.compact_index import CompactBM25Okapi, PackedTexts


@pytest.fixture
def indexes(monkeypatch, tmp_path):
    records = [
        {"chunk_id": "a", "text": "Universityadministration sports officer contact. Sports officer office.",
         "title": "Contacts", "authorization": ["public"], "programme_id": "ICT", "admission_year": 2024},
        {"chunk_id": "b", "text": "Universityadministration sports and cultural committee.",
         "title": "Committees", "authorization": ["faculty"], "programme_id": "ICT", "admission_year": 2023},
        {"chunk_id": "c", "text": "Universityadministration CS301 tuition fee is 100.",
         "title": "Fees", "authorization": ["student"], "programme_id": "CSAI", "admission_year": 2025},
        {"chunk_id": "d", "text": "Library opening hours and scholarships.",
         "title": "Library", "authorization": ["public"], "programme_id": "CSAI", "admission_year": 2024},
    ]
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps(records))
    monkeypatch.setenv("AURA_COMPACT_BM25", "false")
    original = BM25Retriever(str(path))
    monkeypatch.setenv("AURA_COMPACT_BM25", "true")
    compact = BM25Retriever(str(path))
    return original, compact, path


@pytest.mark.parametrize("query", ["sports officer", "sports and cultural committee", "CS301 fee",
                                  "Universityadministration", "unknown-term", "", "the and"])
def test_compact_scores_and_rankings_are_exactly_equal(indexes, query):
    original, compact, _ = indexes
    assert compact.bm25.doc_len.tolist() == original.bm25.doc_len
    assert compact.bm25.idf == original.bm25.idf
    assert compact.bm25.avgdl == original.bm25.avgdl
    np.testing.assert_array_equal(compact.bm25.get_scores(compact._tokenize(query)),
                                  original.bm25.get_scores(original._tokenize(query)))
    for filters in (None, {"authorization": {"$in": ["public"]}},
                    {"$and": [{"programme_id": "ICT"}, {"admission_year": {"$gte": 2024}}]}):
        assert compact.retrieve(query, top_k=4, metadata_filter=filters) == original.retrieve(
            query, top_k=4, metadata_filter=filters,
        )


def test_postings_hold_every_count_of_every_document(indexes):
    original, compact, _ = indexes
    rebuilt = [{} for _ in original.chunks]
    for term in compact.bm25.idf:
        docs, counts = compact.bm25.postings(term)
        assert list(docs) == sorted(docs)
        for doc, count in zip(docs.tolist(), counts.tolist()):
            rebuilt[doc][term] = count
    assert rebuilt == original.bm25.doc_freqs
    assert [len(part) for part in compact.bm25.postings("absent")] == [0, 0]


def test_counts_beyond_16_bits_are_kept():
    index = CompactBM25Okapi([["a"] * 70_000, ["b"]])
    assert index.postings("a")[1].tolist() == [70_000]


AWKWARD_TEXTS = [
    "sports officer, office of the dean", "the sports-officer desk", "sportsofficer", "café sports officer", "éofficer",
    "officeré", "officer", "", "₹officer₹", "officer_2 officer", "🔹officer", "e-mail id", "pre-", "-fee", "x-fee-y", "x -fee",
    "line one\nofficer", "\ud800officer", "ａofficer", "office officers officer.",
]


@pytest.mark.parametrize("word", ["officer", "sports", "e-mail", "-fee", "fee", "fee-", "office", "id", "x", "2", "zzz"])
def test_packed_texts_find_the_same_passages_as_a_regex_word_search(word):
    packed = PackedTexts(AWKWARD_TEXTS)
    assert [packed[i] for i in range(len(packed))] == AWKWARD_TEXTS
    pattern = re.compile(rf"\b{re.escape(word)}\b")
    assert packed.containing(word, whole_word=True).tolist() == [
        i for i, text in enumerate(AWKWARD_TEXTS) if pattern.search(text)]
    assert packed.containing(word).tolist() == [i for i, text in enumerate(AWKWARD_TEXTS) if word in text]


def test_packed_texts_forget_lookups_when_a_text_is_added():
    packed = PackedTexts(["hostel fee"])
    assert packed.containing("fee").tolist() == [0]
    packed.append("mess fee")
    assert packed.containing("fee").tolist() == [0, 1]
    with pytest.raises(IndexError):
        packed[2]


def test_access_filters_are_never_shared_between_callers(indexes):
    _, compact, _ = indexes
    public, faculty = ({"authorization": {"$in": [role]}} for role in ("public", "faculty"))
    for _ in range(2):
        assert {hit["id"] for hit in compact.retrieve("sports committee officer", metadata_filter=public)} == {"a"}
        assert {hit["id"] for hit in compact.retrieve("sports committee officer", metadata_filter=faculty)} == {"b"}
    # Replacing the corpus drops every remembered result.
    compact.chunks = [{**chunk, "authorization": ["faculty"]} for chunk in compact.chunks]
    assert compact.retrieve("sports committee officer", metadata_filter=public) == []


def test_remembered_access_filters_stay_bounded(indexes):
    _, compact, _ = indexes
    for year in range(100):
        compact.retrieve("library", metadata_filter={"admission_year": year})
    assert len(compact._view()[2]) == bm25_retriever._MAX_CACHED_FILTERS


def test_sibling_discount_matches_the_rank_schedule(indexes):
    _, compact, _ = indexes
    compact.chunks = [{"chunk_id": str(i), "relative_path": "a.md" if i < 10 else path}
                      for i, path in enumerate(["a.md"] * 10 + ["b.md", None, None])]
    scores = np.array([1.0, 9, 2, 8, 3, 7, 4, 6, 5, 5, 3, 2, 2])
    compact._discount_sibling_passages(scores, range(13))
    ranked = [1, 3, 5, 7, 8, 9, 6, 4, 2, 0]  # equal scores keep corpus order
    raw = [9, 8, 7, 6, 5, 5, 4, 3, 2, 1.0]
    powers = [0, 1, 1, 1, 1, 2, 3, 4, 5, 6]
    assert [scores[i] for i in ranked] == [value * (0.85 ** power if power else 1) for value, power in zip(raw, powers)]
    assert scores[10:].tolist() == [3, 2, 2]


def test_compact_index_refresh_preserves_ranking_and_filters(indexes):
    _, compact, path = indexes
    records = json.loads(path.read_text())
    records.append({"chunk_id": "new", "text": "Noveluniquepolicy", "authorization": ["public"]})
    path.write_text(json.dumps(records))
    changed = compact._metadata_mtime + 2
    os.utime(path, (changed, changed))
    result = compact.retrieve("Noveluniquepolicy", metadata_filter={"authorization": {"$in": ["public"]}})
    assert result[0]["id"] == "new"
    assert len(compact.chunks) == 5
    assert compact._chunk_texts_lower[-1] == "noveluniquepolicy"


def test_inflected_query_finds_singular_heading_without_crossing_role_filter(indexes):
    _, compact, _ = indexes
    hits = compact.retrieve("officers", top_k=1, metadata_filter={"authorization": {"$in": ["public"]}})
    assert hits[0]["id"] == "a" and hits[0]["score"] > 0
    assert compact.retrieve("CS302", top_k=1) == []


def test_load_compact_json_array_matches_json_load_with_non_bmp_text(tmp_path):
    from pipeline.retrieval.bm25_retriever import _load_compact_json_array

    records = [
        {
            "chunk_id": f"id-{i}",
            "text": f"🔹 Section {i}: " + ("policy text " * 20),
            "relative_path": "data/policies/shared.md",
            "authorization": ["public"],
        }
        for i in range(40)
    ]
    path = tmp_path / "large_like.json"
    path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    loaded = _load_compact_json_array(str(path))
    assert loaded == records
    assert loaded[0]["relative_path"] is loaded[1]["relative_path"]
    assert loaded[0]["authorization"][0] is loaded[1]["authorization"][0]
    assert next(iter(loaded[0])) is next(iter(loaded[1]))
    assert loaded[0]["authorization"] is not loaded[1]["authorization"]


def test_entity_index_decoded_in_parts_matches_json_load(tmp_path):
    from pipeline.retrieval.entity_retriever import _load_entity_index

    index = {"course": {"IT205": ["a", "b"], "naïve 🔹": ["b"]}, "empty": {}, "faculty": {"Dr. \"X\"": ["a"]}}
    path = tmp_path / "entity_index.json"
    for indent in (None, 2):
        path.write_text(json.dumps(index, indent=indent, ensure_ascii=False), encoding="utf-8")
        assert _load_entity_index(path, {}) == json.loads(path.read_text(encoding="utf-8"))
