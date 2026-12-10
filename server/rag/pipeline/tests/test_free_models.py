"""Hosted embeddings and graceful rerank fallback without local ML packages."""

import copy
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from pipeline.retrieval import reranker, retriever


@pytest.fixture(autouse=True)
def no_local_models(monkeypatch):
    for module in ("torch", "transformers", "sentence_transformers", "whisper"):
        monkeypatch.setitem(sys.modules, module, None)


def candidates():
    return [
        {"id": "first", "multi_query_score": 0.1, "fusion_score": 0.9,
         "metadata": {"text": "policy", "h2": "policy"}},
        {"id": "second", "multi_query_score": 0.9, "fusion_score": 0.1,
         "metadata": {"text": "policy", "h2": "policy"}},
    ]


def test_multi_query_score_precedes_other_retrieval_scores():
    assert reranker.Reranker._retrieval_rank_scores(candidates()) == [0.5, 1.0]
    items = candidates()
    items[0]["entity_match"] = True
    assert reranker.Reranker._retrieval_rank_scores(items) == [1.0, 0.5]


@pytest.mark.parametrize("failure", [503, 500, "timeout", "missing_scores"])
def test_remote_rerank_failure_matches_off_mode_without_torch(monkeypatch, failure):
    monkeypatch.setenv("RERANKER_SERVICE_URL", "http://rerank.invalid")
    monkeypatch.setenv("RERANKER_MODE", "local")
    monkeypatch.setattr(reranker, "RERANKER_REMOTE_ATTEMPTS", 2)
    monkeypatch.setattr(reranker.time, "sleep", Mock())
    response = Mock(status_code=failure if isinstance(failure, int) else 200)
    response.json.return_value = {}
    post = Mock(return_value=response)
    if failure == "timeout":
        post.side_effect = TimeoutError("unavailable")
    monkeypatch.setattr(reranker, "_get_rerank_session", lambda: SimpleNamespace(post=post))
    instance = reranker.Reranker()
    fallback = instance.rerank("policy", copy.deepcopy(candidates()), {})
    monkeypatch.setenv("RERANKER_MODE", "off")
    off = reranker.Reranker().rerank("policy", copy.deepcopy(candidates()), {})
    assert fallback == off
    assert [item["id"] for item in fallback] == ["second", "first"]
    assert all(item["cross_score"] is None for item in fallback)
    assert post.call_count == (2 if failure in (503, "timeout") else 1)


def test_remote_rerank_success_needs_no_torch(monkeypatch):
    monkeypatch.setenv("RERANKER_SERVICE_URL", "http://rerank.invalid")
    monkeypatch.setenv("RERANKER_MODE", "local")
    response = Mock(status_code=200)
    response.json.return_value = {"scores": [0.5, 2.0]}
    monkeypatch.setattr(reranker, "_get_rerank_session", lambda: SimpleNamespace(post=Mock(return_value=response)))
    ranked = reranker.Reranker().rerank("policy", candidates(), {})
    assert {item["id"]: item["cross_score"] for item in ranked} == {"first": 0.5, "second": 2.0}


def test_hosted_document_embeddings_use_passages_and_batch_limit(monkeypatch):
    from pipeline.retrieval.pinecone_client import PINECONE_EMBED_BATCH

    monkeypatch.setenv("EMBEDDING_PROVIDER", "pinecone")
    monkeypatch.setenv("EMBEDDING_SERVICE_URL", "http://unused.invalid")
    texts = [f"passage {i}" for i in range(PINECONE_EMBED_BATCH + 1)]
    embed = Mock(side_effect=lambda batch, kind: [[0.6, 0.8] for _ in batch])
    monkeypatch.setattr(retriever, "embed_texts", embed)
    monkeypatch.setattr(retriever, "_get_embed_session", Mock(side_effect=AssertionError))
    monkeypatch.setattr(retriever.Retriever, "_local_model", Mock(side_effect=AssertionError))
    instance = retriever.Retriever.__new__(retriever.Retriever)
    assert instance.embed_documents(texts) == [[0.6, 0.8]] * len(texts)
    assert [call.args for call in embed.call_args_list] == [
        (texts[:PINECONE_EMBED_BATCH], "passage"), (texts[PINECONE_EMBED_BATCH:], "passage"),
    ]


@pytest.mark.parametrize("failure", ["unavailable", "partial"])
def test_hosted_document_failure_returns_no_vectors(monkeypatch, failure):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "pinecone")
    monkeypatch.delenv("EMBEDDING_SERVICE_URL", raising=False)
    embed = Mock(return_value=[])
    if failure == "unavailable":
        embed.side_effect = RuntimeError("unavailable")
    monkeypatch.setattr(retriever, "embed_texts", embed)
    monkeypatch.setattr(retriever.Retriever, "_local_model", Mock(side_effect=AssertionError))
    instance = retriever.Retriever.__new__(retriever.Retriever)
    assert instance.embed_documents(["passage"]) == []


def test_empty_document_batch_needs_no_model(monkeypatch):
    monkeypatch.delenv("EMBEDDING_PROVIDER", raising=False)
    monkeypatch.delenv("EMBEDDING_SERVICE_URL", raising=False)
    instance = retriever.Retriever.__new__(retriever.Retriever)
    instance.model = None
    assert instance.embed_documents([]) == []


def test_documents_without_remote_or_local_model_return_no_vectors(monkeypatch):
    monkeypatch.delenv("EMBEDDING_PROVIDER", raising=False)
    monkeypatch.delenv("EMBEDDING_SERVICE_URL", raising=False)
    instance = retriever.Retriever.__new__(retriever.Retriever)
    instance.model = None
    assert instance.embed_documents(["passage"]) == []


def test_existing_local_document_model_still_works(monkeypatch):
    monkeypatch.delenv("EMBEDDING_PROVIDER", raising=False)
    monkeypatch.delenv("EMBEDDING_SERVICE_URL", raising=False)
    encode = Mock(return_value=np.array([[0.6, 0.8]]))
    monkeypatch.setattr(retriever.Retriever, "_local_model", lambda self: SimpleNamespace(encode=encode))
    instance = retriever.Retriever.__new__(retriever.Retriever)
    assert instance.embed_documents(["passage"]) == [[0.6, 0.8]]
    encode.assert_called_once_with(["passage"], normalize_embeddings=True, convert_to_numpy=True)


def test_incremental_chunking_delegates_to_offline_ingestion(monkeypatch, tmp_path):
    from pipeline.ingestion import sync_incremental as sync

    process = Mock(return_value=[{"chunk_id": "existing-chunking-behavior"}])
    monkeypatch.setitem(sys.modules, "process_corpus", SimpleNamespace(process_markdown_file=process))
    source = tmp_path / "policy.md"
    assert sync.process_markdown_file(source) == process.return_value
    process.assert_called_once_with(source)


@pytest.mark.parametrize("provider", ["pinecone", ""])
def test_incremental_sync_embeds_tiny_fixture_without_local_models(monkeypatch, tmp_path, provider):
    from pipeline.ingestion import sync_incremental as sync
    from pipeline.ingestion.embeddings import generate_embeddings as ingestion

    monkeypatch.setenv("EMBEDDING_PROVIDER", provider)
    monkeypatch.setenv("PINECONE_EMBED_MODEL", "llama-text-embed-v2")
    data = tmp_path / "data"
    data.mkdir()
    source = data / "policy.md"
    source.write_text("---\nauthorization: [public]\n---\nTest policy", encoding="utf-8")
    metadata_file = tmp_path / "metadata.json"
    metadata_file.write_text("[]", encoding="utf-8")
    vectors_file = tmp_path / "embeddings.npy"
    np.save(vectors_file, np.empty((0, 2), dtype="float32"))
    monkeypatch.setattr(sync, "DATA_DIR", data)
    monkeypatch.setattr(sync, "METADATA_FILE", metadata_file)
    monkeypatch.setattr(sync, "EMBEDDINGS_FILE", vectors_file)
    monkeypatch.setattr(sync, "ENTITY_INDEX_FILE", tmp_path / "entity_index.json")
    chunk = {
        "chunk_id": "new", "text": "Test policy", "path": str(source),
        "document_id": "test-policy", "relative_path": "data/policy.md", "authorization": ["public"],
    }
    monkeypatch.setattr(sync, "process_markdown_file", Mock(return_value=[chunk, {**chunk}]))
    build_index = Mock()
    monkeypatch.setattr(sync, "build_entity_index", build_index)
    index = Mock()
    connect = Mock(return_value=index)
    monkeypatch.setattr(sync, "connect_for_ingestion", connect)
    embed = Mock(return_value=[[3.0, 4.0]])
    monkeypatch.setattr(ingestion, "embed_texts", embed)
    health = Mock()
    health.json.return_value = {"embedding_model": "existing-service"}
    response = Mock()
    response.json.return_value = {"embeddings": [[3.0, 4.0]]}
    get = Mock(return_value=health)
    post = Mock(return_value=response)
    if provider == "pinecone":
        get.side_effect = post.side_effect = AssertionError("old embedding service requested")
    monkeypatch.setattr(sync.requests, "get", get)
    monkeypatch.setattr(sync.requests, "post", post)

    sync.main()

    saved = json.loads(metadata_file.read_text(encoding="utf-8"))
    assert saved[0]["embedding_model"] == ("pinecone/llama-text-embed-v2" if provider else "existing-service")
    np.testing.assert_allclose(np.load(vectors_file), [[0.6, 0.8]])
    connect.assert_called_once_with(dimension=2)
    index.upsert_chunks.assert_called_once()
    assert index.upsert_chunks.call_args.args[0] == ["new"]
    assert index.upsert_chunks.call_args.args[2] == saved
    index.delete_ids.assert_not_called()
    build_index.assert_called_once_with(metadata_file, tmp_path / "entity_index.json")
    if provider:
        embed.assert_called_once_with(["Test policy"], "passage")
        get.assert_not_called()
        post.assert_not_called()
    else:
        embed.assert_not_called()
        assert post.call_args.kwargs["json"] == {"texts": ["Test policy"], "normalize": True}
