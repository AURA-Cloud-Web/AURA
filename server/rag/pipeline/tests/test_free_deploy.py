"""Free-host deployment paths use hosted services without loading local models."""

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from pipeline.retrieval import pinecone_client, reranker, retriever
from pipeline import speech
from pipeline.ingestion.embeddings import generate_embeddings as ingestion


def test_pinecone_embed_parameters(monkeypatch):
    embed = Mock(return_value={"data": [{"values": [0.6, 0.8]}]})
    monkeypatch.setattr(pinecone_client, "_inference_client", SimpleNamespace(
        inference=SimpleNamespace(embed=embed),
    ))
    monkeypatch.setenv("PINECONE_EMBED_DIMENSION", "768")
    monkeypatch.setenv("PINECONE_EMBED_MODEL", "llama-text-embed-v2")
    assert pinecone_client.embed_texts(["question"], "query") == [[0.6, 0.8]]
    embed.assert_called_once_with(
        model="llama-text-embed-v2", inputs=["question"],
        parameters={"input_type": "query", "truncate": "END", "dimension": 768},
    )


@pytest.mark.parametrize("fails", [False, True])
def test_hosted_query_never_loads_local_model(monkeypatch, fails):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "pinecone")
    embed = Mock(side_effect=RuntimeError("unavailable") if fails else None,
                 return_value=[[0.6, 0.8]])
    monkeypatch.setattr(retriever, "embed_texts", embed)
    local = Mock(side_effect=AssertionError("local model requested"))
    monkeypatch.setattr(retriever.Retriever, "_local_model", local)
    instance = retriever.Retriever.__new__(retriever.Retriever)
    assert instance.embed_query("question") == (None if fails else [0.6, 0.8])
    embed.assert_called_once_with(["question"], "query")
    local.assert_not_called()


def test_hosted_ingestion_batches_retries_and_normalizes(monkeypatch):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "pinecone")
    monkeypatch.setattr(ingestion, "PINECONE_EMBED_BATCH", 2)
    embed = Mock(side_effect=[RuntimeError("retry"), [[3.0, 4.0], [0.0, 2.0]], [[2.0, 0.0]]])
    monkeypatch.setattr(ingestion, "embed_texts", embed)
    monkeypatch.setattr(ingestion.time, "sleep", Mock())
    monkeypatch.setattr(ingestion, "ensure_service_ready", Mock(side_effect=AssertionError))
    vectors, model = ingestion.generate_embeddings(["a", "b", "c"], "unused")
    np.testing.assert_allclose(vectors, [[0.6, 0.8], [0.0, 1.0], [1.0, 0.0]])
    assert vectors.dtype == np.float32
    assert model.startswith("pinecone/")
    assert [call.args for call in embed.call_args_list] == [
        (["a", "b"], "passage"), (["a", "b"], "passage"), (["c"], "passage"),
    ]


def test_reranker_off_preserves_retrieval_order_without_models(monkeypatch):
    monkeypatch.setenv("RERANKER_MODE", "off")
    monkeypatch.setattr(reranker.Reranker, "_ensure_local_model", Mock(side_effect=AssertionError))
    monkeypatch.setattr(reranker, "_get_rerank_session", Mock(side_effect=AssertionError))
    results = [
        {"id": "weak", "score": 0.1, "metadata": {"text": "policy"}},
        {"id": "strong", "score": 0.9, "metadata": {"text": "policy"}},
    ]
    ranked = reranker.Reranker().rerank("policy", results, {})
    assert [item["id"] for item in ranked] == ["strong", "weak"]
    assert all(item["cross_score"] is None for item in ranked)


def test_groq_speech_does_not_load_whisper(monkeypatch, tmp_path):
    import openai

    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"test audio")
    create = Mock(return_value=SimpleNamespace(text="the library hours"))
    client = Mock(return_value=SimpleNamespace(audio=SimpleNamespace(
        transcriptions=SimpleNamespace(create=create),
    )))
    monkeypatch.setattr(openai, "OpenAI", client)
    monkeypatch.setenv("SPEECH_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_SPEECH_MODEL", "whisper-large-v3")
    monkeypatch.setattr(speech, "_get_model", Mock(side_effect=AssertionError))
    monkeypatch.setattr(speech, "clean_transcription", lambda text: text)
    assert speech.transcribe_audio(str(audio), "DAU") == "the library hours"
    assert create.call_args.kwargs["model"] == "whisper-large-v3"
    assert create.call_args.kwargs["prompt"] == "DAU"
    assert create.call_args.kwargs["language"] == "en"
    assert create.call_args.kwargs["file"].closed
