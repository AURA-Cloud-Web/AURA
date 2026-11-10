"""The lite deployment shares startup metadata without changing retrieval."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pipeline.retrieval import retrieval_pipeline as module
from pipeline.retrieval.bm25_retriever import BM25Retriever


@pytest.mark.parametrize("share, expected_loads", [(False, 3), (True, 1)])
def test_startup_metadata_sharing_is_opt_in_and_preserves_entity_access(monkeypatch, tmp_path, share, expected_loads):
    directory = tmp_path / "pipeline"
    vectors = directory / "vector_store"
    vectors.mkdir(parents=True)
    path = vectors / "metadata.json"
    records = [
        {"chunk_id": "a", "text": "Public university policy", "faculty_name": "Test Faculty",
         "authorization": ["public"], "document_id": "doc", "chunk_index": 0},
        {"chunk_id": "b", "text": "Private university policy", "faculty_name": "Test Faculty",
         "authorization": ["faculty"], "document_id": "doc", "chunk_index": 1},
    ]
    path.write_text(json.dumps(records), encoding="utf-8")
    (vectors / "entity_index.json").write_text(json.dumps({"faculty_name": {"Test Faculty": ["a", "b"]}}))
    monkeypatch.setattr(module, "__file__", str(directory / "retrieval/retrieval_pipeline.py"))
    monkeypatch.setenv("AURA_SHARE_RETRIEVAL_METADATA", str(share).lower())
    monkeypatch.setattr(module, "Retriever", lambda: SimpleNamespace(bm25=BM25Retriever(str(path))))
    monkeypatch.setattr(module, "Reranker", Mock())
    load = json.load
    loads = []
    def track(file, *args, **kwargs):
        if file.name == str(path):
            loads.append(file.name)
        return load(file, *args, **kwargs)
    monkeypatch.setattr(json, "load", track)

    pipeline = module.RetrievalPipeline()
    try:
        assert len(loads) == expected_loads
        assert pipeline.faculty_names == ["Test Faculty"]
        entity = pipeline.entity_retriever
        assert (entity._chunk_map["a"] is pipeline.retriever.bm25.chunks[0]) is share
        assert pipeline.chunk_by_coordinate[("doc", 0)] is pipeline.retriever.bm25.chunks[0]
        result = entity.retrieve_by_entities({"faculty_name": "Test Faculty"}, allowed_roles=["public"])
        assert [item["id"] for item in result] == ["a"]
        assert pipeline.retriever.bm25.chunks == records
    finally:
        pipeline.executor.shutdown()
