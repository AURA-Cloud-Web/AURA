"""Pinecone adapter: filter handling (incl. fail-closed), metadata sanitising,
result shaping, and the ingestion helpers."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline.retrieval import pinecone_client as pc
from pipeline.retrieval.pinecone_client import (
    MatchNothing,
    PineconeIndexAdapter,
    normalize_filter,
    restore_metadata,
    sanitize_metadata,
)


class FakeIndex:
    def __init__(self, matches=None, fail=False):
        self.matches = matches or []
        self.fail = fail
        self.queries, self.upserts, self.deletes = [], [], []

    def query(self, **kwargs):
        self.queries.append(kwargs)
        if self.fail:
            raise RuntimeError("pinecone unavailable")
        return SimpleNamespace(matches=self.matches)

    def upsert(self, **kwargs):
        self.upserts.append(kwargs)

    def delete(self, **kwargs):
        self.deletes.append(kwargs)


# -- filters ------------------------------------------------------------------

def test_empty_filters_become_none():
    assert normalize_filter(None) is None
    assert normalize_filter({}) is None
    assert normalize_filter({"$and": []}) is None


def test_field_conditions_pass_through_unchanged():
    flt = {"program_name": {"$eq": "B.Tech. (ICT)"}, "admission_year_from": {"$lte": 2024}}
    assert normalize_filter(flt) == flt


def test_bare_values_become_equality():
    assert normalize_filter({"doc_type": "syllabus"}) == {"doc_type": {"$eq": "syllabus"}}


def test_single_child_combinators_collapse():
    assert normalize_filter({"$and": [{"a": {"$eq": 1}}]}) == {"a": {"$eq": 1}}
    assert normalize_filter({"$or": [{"a": {"$eq": 1}}, {}]}) == {"a": {"$eq": 1}}


def test_empty_children_are_dropped_from_combinators():
    flt = {"$and": [{"a": {"$eq": 1}}, {}, {"$and": []}, {"b": {"$in": ["x", "y"]}}]}
    assert normalize_filter(flt) == {"$and": [{"a": {"$eq": 1}}, {"b": {"$in": ["x", "y"]}}]}


def test_empty_or_matches_nothing_like_the_bm25_matcher_does():
    # bm25_retriever evaluates $or with any(): no branches -> no match; $and with
    # all(): no clauses -> no constraint. The dense side must agree, or the same
    # filter would admit different documents depending on which retriever ran.
    with pytest.raises(MatchNothing):
        normalize_filter({"$or": []})
    with pytest.raises(MatchNothing):
        normalize_filter({"$and": [{"a": {"$eq": 1}}, {"$or": []}]})
    assert normalize_filter({"$and": []}) is None


def test_in_values_are_coerced_to_lists():
    assert normalize_filter({"a": {"$in": ("x", "y")}}) == {"a": {"$in": ["x", "y"]}}


def test_unknown_operator_raises():
    with pytest.raises(ValueError, match=r"\$regex"):
        normalize_filter({"a": {"$regex": "x"}})


def test_empty_in_fails_closed_instead_of_widening_the_search():
    with pytest.raises(MatchNothing):
        normalize_filter({"allowed_roles": {"$in": []}})
    # inside an AND the whole conjunction can match nothing
    with pytest.raises(MatchNothing):
        normalize_filter({"$and": [{"a": {"$eq": 1}}, {"allowed_roles": {"$in": []}}]})


def test_impossible_or_branch_is_simply_dropped():
    flt = {"$or": [{"allowed_roles": {"$in": []}}, {"public": {"$eq": True}}]}
    assert normalize_filter(flt) == {"public": {"$eq": True}}
    with pytest.raises(MatchNothing):
        normalize_filter({"$or": [{"x": {"$in": []}}, {"y": {"$in": []}}]})


def test_empty_not_in_is_a_no_op():
    assert normalize_filter({"a": {"$nin": []}}) is None


# -- metadata -----------------------------------------------------------------

def test_sanitize_drops_none_and_stringifies_unsupported_types():
    record = {
        "chunk_id": "c1", "text": "hello", "page": None, "year": 2024, "score": 0.5, "flag": True,
        "codes": ["CT101", "CT102", None], "empty": [], "nested": {"a": 1}, "weird": object,
    }
    md = sanitize_metadata(record)
    assert "page" not in md and "empty" not in md
    assert md["year"] == 2024 and md["flag"] is True and md["score"] == 0.5
    assert md["codes"] == ["CT101", "CT102"]
    assert json.loads(md["nested"]) == {"a": 1}
    assert isinstance(md["weird"], str)


def test_sanitize_drops_non_finite_numbers():
    assert sanitize_metadata({"a": float("nan"), "b": float("inf"), "c": 1.5}) == {"c": 1.5}


def test_sanitize_trims_oversized_text_to_fit_and_keeps_valid_utf8():
    record = {"chunk_id": "big", "text": "é" * 40_000, "path": "p"}  # ~80 KB in UTF-8
    md = sanitize_metadata(record)
    assert len(json.dumps(md, ensure_ascii=False).encode("utf-8")) <= pc.MAX_METADATA_BYTES
    assert md["text"] and md["path"] == "p"
    md["text"].encode("utf-8")  # no split characters


def test_sanitize_leaves_small_records_untouched():
    record = {"chunk_id": "c", "text": "short", "year": 2023}
    assert sanitize_metadata(record) == record


def test_restore_turns_integral_floats_back_into_ints():
    restored = restore_metadata({"year": 2024.0, "ratio": 0.5, "name": "x", "codes": ["A"]})
    assert restored == {"year": 2024, "ratio": 0.5, "name": "x", "codes": ["A"]}
    assert isinstance(restored["year"], int)
    assert restore_metadata(None) == {}


# -- query --------------------------------------------------------------------

def _match(i, score, md=None):
    return SimpleNamespace(id=i, score=score, metadata=md)


def test_query_shapes_matches_and_restores_numbers():
    index = FakeIndex([_match("a", 0.91, {"year": 2024.0, "text": "t"}), _match("b", 0.5, None)])
    out = PineconeIndexAdapter(index, namespace="ns", timeout=3).query(vector=(0.1, 0.2), top_k=5)
    assert out == {"matches": [
        {"id": "a", "score": 0.91, "metadata": {"year": 2024, "text": "t"}},
        {"id": "b", "score": 0.5, "metadata": {}},
    ]}
    sent = index.queries[0]
    assert sent["vector"] == [0.1, 0.2] and sent["top_k"] == 5
    assert sent["namespace"] == "ns" and sent["timeout"] == 3 and "filter" not in sent


def test_query_sends_the_normalised_filter():
    index = FakeIndex()
    PineconeIndexAdapter(index).query(vector=[0.0], filter={"$and": [{"a": {"$eq": 1}}, {}]})
    assert index.queries[0]["filter"] == {"a": {"$eq": 1}}


def test_query_with_an_impossible_filter_returns_nothing_without_calling_pinecone():
    index = FakeIndex([_match("a", 1.0, {})])
    out = PineconeIndexAdapter(index).query(vector=[0.0], filter={"role": {"$in": []}})
    assert out == {"matches": []} and index.queries == []


def test_query_outage_degrades_to_no_matches_so_bm25_still_answers():
    assert PineconeIndexAdapter(FakeIndex(fail=True)).query(vector=[0.0]) == {"matches": []}


def test_query_surfaces_programming_errors_in_filters():
    with pytest.raises(ValueError):
        PineconeIndexAdapter(FakeIndex()).query(vector=[0.0], filter={"a": {"$regex": "x"}})


# -- ingestion helpers --------------------------------------------------------

def test_upsert_batches_and_sanitises_records():
    index = FakeIndex()
    adapter = PineconeIndexAdapter(index, namespace="ns")
    ids = [f"id{i}" for i in range(5)]
    n = adapter.upsert_chunks(ids, [[0.1, 0.2]] * 5, [{"chunk_id": i, "page": None, "year": 2024} for i in ids], batch_size=2)
    assert n == 5 and [len(u["vectors"]) for u in index.upserts] == [2, 2, 1]
    first = index.upserts[0]["vectors"][0]
    assert first == {"id": "id0", "values": [0.1, 0.2], "metadata": {"chunk_id": "id0", "year": 2024}}
    assert all(u["namespace"] == "ns" for u in index.upserts)


def test_upsert_rejects_misaligned_inputs():
    with pytest.raises(ValueError):
        PineconeIndexAdapter(FakeIndex()).upsert_chunks(["a"], [[0.1], [0.2]], [{}])


def test_delete_ids_batches_at_the_api_limit():
    index = FakeIndex()
    deleted = PineconeIndexAdapter(index).delete_ids([f"id{i}" for i in range(2300)])
    assert deleted == 2300 and [len(d["ids"]) for d in index.deletes] == [1000, 1000, 300]


# -- construction -------------------------------------------------------------

def test_build_adapter_returns_none_when_unconfigured(monkeypatch):
    monkeypatch.delenv("PINECONE_API_KEY", raising=False)
    assert pc.build_index_adapter() is None
    monkeypatch.setenv("PINECONE_API_KEY", "k")
    monkeypatch.delenv("PINECONE_INDEX", raising=False)
    assert pc.build_index_adapter() is None


def test_build_adapter_returns_none_when_pinecone_is_unreachable(monkeypatch):
    monkeypatch.setenv("PINECONE_API_KEY", "k")
    monkeypatch.setenv("PINECONE_INDEX", "idx")
    monkeypatch.delenv("PINECONE_INDEX_HOST", raising=False)
    monkeypatch.setattr(pc, "_client", lambda: (_ for _ in ()).throw(RuntimeError("no network")))
    assert pc.build_index_adapter() is None


def test_build_adapter_uses_the_configured_host_without_a_control_plane_call(monkeypatch):
    monkeypatch.setenv("PINECONE_API_KEY", "k")
    monkeypatch.setenv("PINECONE_INDEX", "idx")
    monkeypatch.setenv("PINECONE_INDEX_HOST", "idx-abc.svc.pinecone.io")
    monkeypatch.setenv("PINECONE_NAMESPACE", "prod")
    opened = {}

    class FakeClient:
        def describe_index(self, name):  # must not be needed when the host is given
            raise AssertionError("describe_index should not be called")

        def Index(self, host):
            opened["host"] = host
            return FakeIndex()

    monkeypatch.setattr(pc, "_client", lambda: FakeClient())
    adapter = pc.build_index_adapter()
    assert opened["host"] == "idx-abc.svc.pinecone.io" and adapter._namespace == "prod"


def test_ingestion_creates_the_index_when_missing_with_the_embedding_dimension(monkeypatch):
    monkeypatch.setenv("PINECONE_API_KEY", "k")
    monkeypatch.setenv("PINECONE_INDEX", "idx")
    monkeypatch.delenv("PINECONE_INDEX_HOST", raising=False)
    created = {}

    class FakeClient:
        def has_index(self, name):
            return False

        def create_index(self, **kwargs):
            created.update(kwargs)

        def describe_index(self, name):
            return SimpleNamespace(host="idx.svc.pinecone.io")

        def Index(self, host):
            return FakeIndex()

    monkeypatch.setattr(pc, "_client", lambda: FakeClient())
    pc.connect_for_ingestion(dimension=1024)
    assert created["name"] == "idx" and created["dimension"] == 1024 and created["metric"] == "cosine"


def test_bundle_count_check_is_scoped_and_best_effort(caplog):
    from unittest.mock import Mock
    from pipeline.retrieval.pinecone_client import PineconeIndexAdapter
    index = Mock()
    index.describe_index_stats.return_value = {"namespaces": {"site": {"vector_count": 4}, "other": {"vector_count": 6}}}
    adapter = PineconeIndexAdapter(index, namespace="site")
    adapter.check_bundle_size(4)
    assert "retrieval.index_mismatch" not in caplog.text
    adapter.check_bundle_size(10)
    assert "expected_chunks=10 namespace_vectors=4" in caplog.text
    index.describe_index_stats.side_effect = TimeoutError()
    adapter.check_bundle_size(4)
