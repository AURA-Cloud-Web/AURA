"""Public BM25 candidates from distinct source paths get a chance to reach fusion."""
import json

import pytest

from pipeline.retrieval.bm25_retriever import BM25Retriever


@pytest.fixture
def index(tmp_path):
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
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps(rows))
    return BM25Retriever(path)


def test_distinct_sources_win_close_ties_after_access_filtering(index):
    hits = index.retrieve("optics", top_k=5, metadata_filter={"authorization": {"$in": ["public"]}})
    assert [hit["id"] for hit in hits] == ["first", "other", "legacy-1", "legacy-2", "sibling"]
    assert hits[0]["score"] == hits[3]["score"] == 1.0
    assert 0 < hits[-1]["score"] < 1


def test_distinct_source_preference_keeps_relevant_siblings(index):
    hits = index.retrieve("interferometry", top_k=2)
    assert [hit["id"] for hit in hits] == ["specialized", "specialized-2"]


def test_source_keeps_strongest_passage_even_when_indexed_last(index):
    # Repeating the request should recompute the same ranking.
    filters = {"authorization": {"$in": ["public", "staff"]}}
    for _ in range(2):
        hits = index.retrieve("optics", top_k=1, metadata_filter=filters)
        assert hits[0]["id"] == "restricted"
