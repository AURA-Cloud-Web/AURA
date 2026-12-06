"""Sources about the subject compete with documents that merely mention it."""
import json
import math

import pytest

from pipeline.retrieval import planned_retrieval, reranker
from pipeline.retrieval.bm25_retriever import BM25Retriever


@pytest.mark.parametrize(("subject", "field"), [
    ("Arpit Rana", "title"), ("Aurora Fellowship", "h1"),
    ("Photon Laboratory", "h2"), ("Leave Entitlement", "h3"),
])
def test_heading_outranks_repeated_mentions(tmp_path, subject, field):
    rows = [
        {"chunk_id": "mention", "text": (subject + ". ") * 8},
        {"chunk_id": "subject", field: subject, "text": "Eligibility, purpose and contact details."},
        {"chunk_id": "private", "title": subject, "text": subject, "authorization": ["staff"]},
    ]
    rows.extend({"chunk_id": str(i), "text": "Other material"} for i in range(8))
    for row in rows:
        row.setdefault("authorization", ["public"])
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps(rows))
    retriever = BM25Retriever(path)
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
