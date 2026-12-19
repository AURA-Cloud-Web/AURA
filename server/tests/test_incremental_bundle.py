"""No network or credentials required for incremental publication tests."""
import json
from pathlib import Path
import sys
from unittest.mock import Mock

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import incremental_bundle as job


def row(key, text):
    return {"chunk_id": key, "text": text, "authorization": ["public"]}


@pytest.fixture
def publication(tmp_path, monkeypatch):
    import pinecone

    previous = tmp_path / "previous.json"
    current = tmp_path / "current.json"
    previous.write_text(json.dumps([row("same", "a"), row("edit", "b"), row("gone", "c")]))
    current.write_text(json.dumps([row("same", "a"), row("edit", "new"), row("added", "d")]))
    monkeypatch.setattr(job.sync, "METADATA_FILE", current)
    monkeypatch.setattr(job, "require_bundle", Mock())
    monkeypatch.setenv("PINECONE_INDEX_HOST", "test.example")
    monkeypatch.setenv("PINECONE_API_KEY", "test")
    client = Mock()
    client.describe_index.return_value = dict(host="test.example", dimension=768, metric="cosine")
    monkeypatch.setattr(pinecone, "Pinecone", Mock(return_value=client))
    index = client.index.return_value
    ids = {"same", "edit", "gone"}
    index.list.side_effect = lambda **kw: [{"vectors": [{"id": i} for i in ids]}]
    index.upsert.side_effect = lambda **kw: ids.update(v["id"] for v in kw["vectors"])
    index.delete.side_effect = lambda **kw: ids.difference_update(kw["ids"])
    index.describe_index_stats.return_value = {"total_vector_count": 3}
    embed = Mock(return_value=(np.ones((2, 768)), "pinecone/llama-text-embed-v2"))
    monkeypatch.setattr(job, "generate_pinecone_embeddings", embed)
    return previous, index, ids, embed


def test_publish_changes_only_and_delete_last(publication):
    previous, index, ids, embed = publication
    job.publish(previous)
    embed.assert_called_once_with(["new", "d"])
    assert [r["id"] for r in index.upsert.call_args.kwargs["vectors"]] == ["edit", "added"]
    index.delete.assert_called_once_with(ids=["gone"], namespace="")
    assert ids == {"same", "edit", "added"}


def test_failed_upload_does_not_retire_vectors(publication):
    previous, index, _, _ = publication
    index.upsert.side_effect = RuntimeError("unavailable")
    with pytest.raises(RuntimeError, match="unavailable"):
        job.publish(previous)
    index.delete.assert_not_called()


def test_unrelated_index_stops_before_embeddings(publication):
    previous, index, ids, embed = publication
    ids.add("unrelated")
    with pytest.raises(ValueError, match="baseline"):
        job.publish(previous)
    embed.assert_not_called()
    index.delete.assert_not_called()


def test_unchanged_snapshot_needs_no_credentials(publication, monkeypatch):
    _, index, _, embed = publication
    monkeypatch.delenv("PINECONE_API_KEY")
    job.publish(job.sync.METADATA_FILE)
    embed.assert_not_called()
    index.list.assert_not_called()


def test_budget_blocks_before_embeddings(publication, monkeypatch):
    previous, _, _, embed = publication
    monkeypatch.setattr(job, "TOKEN_BUDGET", 1)
    with pytest.raises(ValueError, match="budget"):
        job.publish(previous)
    embed.assert_not_called()


def test_only_merged_metadata_can_trigger_remote_writes():
    workflows = ROOT / ".github/workflows"
    prep = (workflows / "prepare-incremental.yml").read_text()
    jobs = yaml.load(prep, Loader=yaml.BaseLoader)["jobs"]
    assert "secrets." not in str(jobs["prepare"])
    assert "git push origin HEAD:refs/heads/main" in prep
    assert jobs["publish"]["needs"] == "prepare"
    assert jobs["publish"]["if"] == "needs.prepare.outputs.bundle != ''"
    assert jobs["publish"]["uses"] == "./.github/workflows/publish-incremental.yml"
    publish = yaml.load((workflows / "publish-incremental.yml").read_text(), Loader=yaml.BaseLoader)
    assert publish["on"]["push"] == {"branches": ["main"], "paths": [
        "server/rag/pipeline/vector_store/metadata.json"]}
    assert publish["on"]["workflow_call"]["inputs"]["bundle"]["required"] == "true"
    steps = publish["jobs"]["publish"]["steps"]
    assert steps[0]["with"]["ref"] == "${{ inputs.bundle || github.sha }}"
    assert "git merge-base --is-ancestor HEAD origin/main" in str(steps)
    validate = next(step for step in steps if "BEFORE" in step.get("env", {}))
    assert validate["env"]["BEFORE"] == "${{ inputs.bundle && 'HEAD^' || github.event.before }}"
    assert publish["permissions"] == {"contents": "read"}
    assert publish["concurrency"]["group"] == "aura-corpus-ingestion"


def test_publish_accepts_https_scheme_in_describe_index_host(publication):
    import pinecone

    previous, _, ids, _ = publication
    pinecone.Pinecone.return_value.describe_index.return_value = dict(
        host="https://test.example", dimension=768, metric="cosine"
    )
    job.publish(previous)
    assert ids == {"same", "edit", "added"}
