"""Compact index construction preserves BM25 scores, ranking and filtering."""

import json
import os

import numpy as np
import pytest

from pipeline.retrieval.bm25_retriever import BM25Retriever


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
    assert compact.bm25.doc_freqs == original.bm25.doc_freqs
    assert compact.bm25.doc_len == original.bm25.doc_len
    assert compact.bm25.idf == original.bm25.idf
    assert compact.bm25.avgdl == original.bm25.avgdl
    np.testing.assert_array_equal(compact.bm25.get_scores(compact._tokenize(query)),
                                  original.bm25.get_scores(original._tokenize(query)))
    for filters in (None, {"authorization": {"$in": ["public"]}},
                    {"$and": [{"programme_id": "ICT"}, {"admission_year": {"$gte": 2024}}]}):
        assert compact.retrieve(query, top_k=4, metadata_filter=filters) == original.retrieve(
            query, top_k=4, metadata_filter=filters,
        )


def test_compact_frequency_maps_share_equal_token_objects(indexes):
    _, compact, _ = indexes
    keys = [next(key for key in document if key == "universityadministration")
            for document in compact.bm25.doc_freqs[:3]]
    assert keys[0] is keys[1] is keys[2]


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
