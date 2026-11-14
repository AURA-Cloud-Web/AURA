import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def uploader(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("execute_ingestion", ROOT / "scripts/execute_ingestion.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("PINECONE_API_KEY", "synthetic-test-key")
    monkeypatch.setenv("PINECONE_INDEX_HOST", "aura.invalid")
    monkeypatch.delenv("PINECONE_INDEX", raising=False)
    monkeypatch.delenv("PINECONE_NAMESPACE", raising=False)
    return module


def payload():
    chunks = [{"chunk_id": "one", "text": "Verified source words", "authorization": ["student"],
               "relative_path": "data/policy.md", "faculty_name": "Test Faculty"}]
    report = {"documents_only": False, "errors": [], "chunk_id_mode": "hierarchical", "embedding_model": "llama-text-embed-v2",
              "embedding_dimension": 768, "chunks": 1, "estimated_tokens": 6,
              "chunks_sha256": hashlib.sha256(json.dumps(chunks, ensure_ascii=False).encode()).hexdigest()}
    return chunks, report


def service():
    index = Mock()
    index.describe_index_stats.side_effect = [{"total_vector_count": 0}, {"total_vector_count": 1}]
    embed = Mock(return_value={"data": [{"values": [0.5] * 768}]})
    client = SimpleNamespace(index=Mock(return_value=index), inference=SimpleNamespace(embed=embed),
        indexes=SimpleNamespace(describe=Mock(return_value={"name": "aura", "host": "aura.invalid",
            "schema": {"fields": {"_values": {"type": "dense_vector", "dimension": 768, "metric": "cosine"}}},
            "deployment": {"deployment_type": "managed", "cloud": "aws", "region": "us-east-1"},
            "deletion_protection": "enabled", "status": {"ready": True, "state": "Ready"}})))
    return client, index, Mock(return_value=client)


def test_one_reviewed_upload_saves_only_count_verified_metadata(uploader, tmp_path):
    chunks, report = payload()
    client, index, factory = service()
    final = uploader.execute(chunks, report, tmp_path, uploader.APPROVAL, factory, Mock())
    assert final["pinecone_count"] == final["vector_writes"] == 1
    assert final["corpus_version"] == report["chunks_sha256"][:16]
    assert final["embedding_calls"] == 1
    assert {p.name for p in tmp_path.iterdir()} == {"metadata.json", "entity_index.json", "ingestion-result.json", "manifest.json", "corpus-version.env"}
    assert json.loads((tmp_path / "manifest.json").read_text())["corpus_version"] == final["corpus_version"]
    assert (tmp_path / "corpus-version.env").read_text().strip() == f'AURA_CORPUS_VERSION={final["corpus_version"]}'
    stored = json.loads((tmp_path / "metadata.json").read_text())
    assert stored[0]["embedding_model"] == "pinecone/llama-text-embed-v2"
    assert stored[0]["corpus_version"] == final["corpus_version"]
    assert stored[0]["authorization"] == ["student"]
    client.inference.embed.assert_called_once_with(model="llama-text-embed-v2", inputs=["Verified source words"],
        parameters={"input_type": "passage", "dimension": 768, "truncate": "END"})
    assert index.upsert.call_args.kwargs["vectors"][0]["id"] == "one"


@pytest.mark.parametrize("change", ["approval", "hash", "budget", "model", "dimension", "partial_report", "errors", "id_mode"])
def test_invalid_review_never_constructs_a_service_client(uploader, tmp_path, change):
    chunks, report = payload()
    approval = uploader.APPROVAL
    if change == "approval":
        approval = ""
    elif change == "hash":
        chunks[0]["text"] = "Edited after review"
    elif change == "budget":
        report["estimated_tokens"] = 4_000_000
    elif change in {"model", "dimension"}:
        report[f"embedding_{change}"] = "wrong"
    elif change == "partial_report":
        report["documents_only"] = True
    elif change == "id_mode":
        report["chunk_id_mode"] = "legacy"
    else:
        report["errors"] = ["missing_programmes"]
    factory = Mock(side_effect=AssertionError("Must not connect"))
    with pytest.raises(uploader.IngestionError):
        uploader.execute(chunks, report, tmp_path, approval, factory)
    factory.assert_not_called()


@pytest.mark.parametrize("change", ["occupied", "dimension", "metric", "region", "host", "not_ready", "document_index"])
def test_wrong_or_nonempty_index_never_spends_embedding_quota(uploader, tmp_path, change):
    chunks, report = payload()
    client, index, factory = service()
    description = client.indexes.describe.return_value
    if change == "occupied":
        index.describe_index_stats.side_effect = [{"total_vector_count": 1}]
    elif change == "region":
        description["deployment"]["region"] = "wrong"
    elif change == "not_ready":
        description["status"]["ready"] = False
    elif change in {"dimension", "metric"}:
        description["schema"]["fields"]["_values"][change] = "wrong"
    elif change == "document_index":
        description["schema"]["fields"] = {"embedding": description["schema"]["fields"]["_values"]}
    else:
        description[change] = "wrong"
    with pytest.raises(uploader.IngestionError):
        uploader.execute(chunks, report, tmp_path, uploader.APPROVAL, factory)
    client.inference.embed.assert_not_called()
    index.upsert.assert_not_called()


@pytest.mark.parametrize("vectors", [[], [{"values": [0.1, 0.2]}], [{"values": [float("nan")] * 768}], [{"values": [0.0] * 768}]])
def test_bad_embedding_batches_are_not_uploaded(uploader, tmp_path, vectors):
    chunks, report = payload()
    client, index, factory = service()
    client.inference.embed.return_value = {"data": vectors}
    with pytest.raises(uploader.IngestionError):
        uploader.execute(chunks, report, tmp_path, uploader.APPROVAL, factory)
    index.upsert.assert_not_called()
    assert not (tmp_path / "metadata.json").exists()


def test_eventual_count_mismatch_never_creates_a_success_artifact(uploader, tmp_path):
    chunks, report = payload()
    client, index, factory = service()
    index.describe_index_stats.side_effect = None
    index.describe_index_stats.return_value = {"total_vector_count": 0}
    with pytest.raises(uploader.IngestionError, match="count"):
        uploader.execute(chunks, report, tmp_path, uploader.APPROVAL, factory, Mock())
    assert not (tmp_path / "metadata.json").exists()


def test_temporary_failure_retries_without_logging_exception_details(uploader, tmp_path, capsys):
    chunks, report = payload()
    client, index, factory = service()
    from pinecone import ApiError
    client.inference.embed.side_effect = [ApiError("sensitive-placeholder", 429), client.inference.embed.return_value]
    sleep = Mock()
    result = uploader.execute(chunks, report, tmp_path, uploader.APPROVAL, factory, sleep)
    assert result["embedding_calls"] == 2
    sleep.assert_called_once_with(10)
    assert "sensitive-placeholder" not in capsys.readouterr().out


def test_current_sdk_model_and_normalized_host_pass_preflight(uploader, tmp_path):
    import msgspec
    from pinecone.models.indexes.index import IndexModel
    chunks, report = payload()
    client, index, factory = service()
    description = msgspec.convert(client.indexes.describe.return_value, type=IndexModel)
    assert description.host == "https://aura.invalid"
    client.indexes.describe.return_value = description
    result = uploader.execute(chunks, report, tmp_path, uploader.APPROVAL, factory, Mock())
    assert result["pinecone_count"] == 1


@pytest.mark.parametrize("typed", [False, True])
def test_server_reserved_sparse_slot_keeps_dense_ingestion_valid(uploader, tmp_path, typed):
    import msgspec
    from pinecone.models.indexes.index import IndexModel
    chunks, report = payload()
    client, _, factory = service()
    description = client.indexes.describe.return_value
    description["schema"]["fields"]["_sparse_values"] = {"type": "sparse_vector"}
    if typed:
        client.indexes.describe.return_value = msgspec.convert(description, type=IndexModel)
    assert uploader.execute(chunks, report, tmp_path, uploader.APPROVAL, factory, Mock())["pinecone_count"] == 1


def test_reserved_string_embedding_is_rejected_before_any_quota_use(uploader, tmp_path):
    chunks, report = payload()
    client, index, factory = service()
    client.indexes.describe.return_value["schema"]["fields"]["_sparse_values"] = {"type": "string"}
    with pytest.raises(uploader.IngestionError):
        uploader.execute(chunks, report, tmp_path, uploader.APPROVAL, factory)
    client.inference.embed.assert_not_called()
    index.upsert.assert_not_called()
