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
import published_versions as versions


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
    index.fetch.side_effect = lambda **kw: {"vectors": {i: {"values": [0.5] * 768} for i in kw["ids"]}}
    index.upsert.side_effect = lambda **kw: ids.update(v["id"] for v in kw["vectors"])
    index.delete.side_effect = lambda **kw: ids.difference_update(kw["ids"])
    index.describe_index_stats.return_value = {"total_vector_count": 3}
    embed = Mock(side_effect=lambda texts: (np.ones((len(texts), 768)), "pinecone/llama-text-embed-v2"))
    monkeypatch.setattr(job, "generate_pinecone_embeddings", embed)
    return previous, index, ids, embed


def test_publish_changes_only_and_delete_last(publication):
    previous, index, ids, embed = publication
    job.publish([previous])
    embed.assert_called_once_with(["new", "d"])
    assert [r["id"] for r in index.upsert.call_args.kwargs["vectors"]] == ["edit", "added"]
    index.delete.assert_called_once_with(ids=["gone"], namespace="")
    assert ids == {"same", "edit", "added"}


def test_failed_upload_does_not_retire_vectors(publication):
    previous, index, _, _ = publication
    index.upsert.side_effect = RuntimeError("unavailable")
    with pytest.raises(RuntimeError, match="unavailable"):
        job.publish([previous])
    index.delete.assert_not_called()


def test_same_text_with_new_labels_is_not_embedded_again(publication):
    previous, index, _, embed = publication
    rows = [{**row("same", "a"), "authorization": ["student"], "total_chunks": 9}, row("edit", "b"), row("gone", "c")]
    job.sync.METADATA_FILE.write_text(json.dumps(rows))
    job.publish([previous])
    embed.assert_not_called()
    (sent,) = index.upsert.call_args.kwargs["vectors"]
    assert sent["id"] == "same" and sent["values"] == [0.5] * 768 and sent["metadata"]["authorization"] == ["student"]


def test_relabel_bounds_fetch_urls_and_preserves_all_ids(publication):
    from urllib.parse import urlencode
    from uuid import UUID

    _, index, _, _ = publication
    ids = [str(UUID(int=i)) for i in range(481)]
    adapter = Mock()
    job.relabel(index, adapter, [row(key, "same") for key in ids])
    batches = [call.kwargs["ids"] for call in index.fetch.call_args_list]
    assert all(len(urlencode({"ids": batch}, doseq=True)) < 4096 for batch in batches)
    assert [key for batch in batches for key in batch] == ids
    assert [key for call in adapter.upsert_chunks.call_args_list for key in call.args[0]] == ids


def test_a_stop_keeps_the_steps_before_it(publication, monkeypatch):
    previous, index, ids, embed = publication
    monkeypatch.setattr(job, "STEP", 1)
    make = embed.side_effect
    embed.side_effect = [make(["new"]), RuntimeError("monthly limit")]
    with pytest.raises(RuntimeError, match="monthly"):
        job.publish([previous])
    assert [v["id"] for v in index.upsert.call_args.kwargs["vectors"]] == ["edit"]
    index.delete.assert_not_called()


def test_rebuild_fills_an_empty_index_and_goes_on_after_a_stop(publication, monkeypatch):
    previous, index, ids, embed = publication
    ids.clear()
    with pytest.raises(ValueError, match="baseline"):
        job.publish([previous])
    monkeypatch.setattr(job, "STEP", 1)
    monkeypatch.setattr(job, "TOKEN_BUDGET", 1)
    make = embed.side_effect
    embed.side_effect = [make(["a"]), RuntimeError("monthly limit")]
    with pytest.raises(RuntimeError, match="monthly"):
        job.publish([], rebuild=True)
    assert ids == {"same"}
    embed.side_effect = make
    embed.reset_mock()
    job.publish([], rebuild=True)
    assert ids == {"same", "edit", "added"} and [call.args[0] for call in embed.call_args_list] == [["new"], ["d"]]
    ids.add("unrelated")
    with pytest.raises(ValueError, match="baseline"):
        job.publish([], rebuild=True)


def test_the_monthly_limit_is_not_tried_again(monkeypatch):
    from pipeline.ingestion.embeddings import generate_embeddings as module

    calls = Mock(side_effect=RuntimeError("429: token limit for the current month reached"))
    monkeypatch.setattr(module, "embed_texts", calls)
    with pytest.raises(RuntimeError):
        module.generate_pinecone_embeddings(["a"])
    calls.assert_called_once()


def test_unrelated_index_stops_before_embeddings(publication):
    previous, index, ids, embed = publication
    ids.add("unrelated")
    with pytest.raises(ValueError, match="baseline"):
        job.publish([previous])
    embed.assert_not_called()
    index.delete.assert_not_called()


def merge_next(rows):
    """The next bundle on main. Returns the version before it, as the workflow writes it."""
    before = job.sync.METADATA_FILE.with_name(f"before-{rows[0]['text']}.json")
    before.write_text(job.sync.METADATA_FILE.read_text())
    job.sync.METADATA_FILE.write_text(json.dumps(rows))
    return before


@pytest.mark.parametrize("stopped", ["embedding", "halfway", "deletion"])
def test_next_bundle_finishes_what_a_failed_upload_left(publication, stopped):
    previous, index, ids, embed = publication
    works = embed.side_effect, index.upsert.side_effect, index.delete.side_effect
    if stopped == "embedding":
        embed.side_effect = RuntimeError("monthly limit")
    elif stopped == "halfway":
        def one_then_fail(**kw):
            ids.add(kw["vectors"][1]["id"])
            raise RuntimeError("timeout")
        index.upsert.side_effect = one_then_fail
    else:
        index.delete.side_effect = RuntimeError("timeout")
    with pytest.raises(RuntimeError):
        job.publish([previous])
    embed.side_effect, index.upsert.side_effect, index.delete.side_effect = works

    # The next merge removes one passage and adds another.
    failed = merge_next([row("same", "x"), row("edit", "new"), row("latest", "e")])
    index.describe_index_stats.return_value = {"total_vector_count": 3}
    index.upsert.reset_mock()
    job.publish([previous, failed])
    assert ids == {"same", "edit", "latest"}
    sent = {v["id"] for call in index.upsert.call_args_list for v in call.kwargs["vectors"]}
    assert sent == {"same", "edit", "latest"}  # "edit" again: its older text may still be there


def test_change_of_access_in_a_failed_upload_is_not_lost(publication):
    previous, index, ids, _ = publication
    closed = {**row("same", "a"), "authorization": ["faculty"]}
    job.sync.METADATA_FILE.write_text(json.dumps([closed, row("edit", "b"), row("gone", "c")]))
    failed = merge_next([closed, row("edit", "b")])
    index.describe_index_stats.return_value = {"total_vector_count": 2}
    job.publish([previous, failed])
    assert [v["id"] for v in index.upsert.call_args.kwargs["vectors"]] == ["same"]
    assert ids == {"same", "edit"}


def test_rerun_sends_only_what_is_missing(publication):
    previous, index, ids, embed = publication
    ids.add("added")
    job.publish([previous])
    embed.assert_called_once_with(["new"])
    assert ids == {"same", "edit", "added"}


def test_mostly_different_index_stops(publication):
    previous, index, ids, embed = publication
    ids.difference_update({"same", "edit"})
    with pytest.raises(ValueError, match="baseline"):
        job.publish([previous])
    embed.assert_not_called()


def test_unchanged_snapshot_needs_no_credentials(publication, monkeypatch):
    _, index, _, embed = publication
    monkeypatch.delenv("PINECONE_API_KEY")
    job.publish([job.sync.METADATA_FILE])
    embed.assert_not_called()
    index.list.assert_not_called()


def test_budget_blocks_before_embeddings(publication, monkeypatch):
    previous, _, _, embed = publication
    monkeypatch.setattr(job, "TOKEN_BUDGET", 1)
    with pytest.raises(ValueError, match="budget"):
        job.publish([previous])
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
    assert "workflow_dispatch" in publish["on"]
    assert publish["on"]["push"] == {"branches": ["main"], "paths": [
        "server/rag/pipeline/vector_store/metadata.json"]}
    assert publish["on"]["workflow_call"]["inputs"]["bundle"]["required"] == "true"
    steps = publish["jobs"]["publish"]["steps"]
    assert steps[0]["with"]["ref"] == "${{ inputs.bundle || github.sha }}"
    assert "git merge-base --is-ancestor HEAD origin/main" in str(steps)
    validate = next(step for step in steps if "BEFORE" in step.get("env", {}))
    assert validate["env"]["BEFORE"] == "${{ inputs.bundle && 'HEAD^' || github.event.before }}"
    assert "git log -1 --first-parent" in validate["run"]
    assert "published_versions.py" in validate["run"]
    assert publish["permissions"] == {"contents": "read", "actions": "read"}
    assert jobs["publish"]["permissions"] == publish["permissions"]
    assert publish["concurrency"]["group"] == "aura-corpus-ingestion"


def test_publish_accepts_https_scheme_in_describe_index_host(publication):
    import pinecone

    previous, _, ids, _ = publication
    pinecone.Pinecone.return_value.describe_index.return_value = dict(
        host="https://test.example", dimension=768, metric="cosine"
    )
    job.publish([previous])
    assert ids == {"same", "edit", "added"}


@pytest.fixture
def history(monkeypatch):
    """Five index versions on main, newest first. The set holds those whose upload worked."""
    commits, worked = ["e", "d", "c", "b", "a"], set()
    monkeypatch.setattr(versions, "_output", lambda *command: "\n".join(commits))
    monkeypatch.setattr(versions, "was_published", lambda repository, commit: commit in worked)
    return worked


def test_versions_start_at_the_last_successful_upload(history):
    assert versions.versions_since_publication("o/r", "e") == ["e"]  # none known: strict, as before
    history.add("c")
    assert versions.versions_since_publication("o/r", "e") == ["c", "d", "e"]
    history.add("e")
    assert versions.versions_since_publication("o/r", "e") == ["e"]


@pytest.mark.parametrize("author,job_name,conclusion,published", [
    ("github-actions[bot]", "publish / publish", "success", True),
    ("github-actions[bot]", "publish / publish", "skipped", False),
    ("github-actions[bot]", "prepare", "success", False),
    ("Someone", "publish / publish", "success", False),
])
def test_direct_push_counts_only_with_its_own_upload(monkeypatch, author, job_name, conclusion, published):
    def output(*command):
        if command[0] == "git":
            return author if command[1] == "log" else "parent"
        if "publish-incremental" in command[2]:
            return json.dumps({"workflow_runs": []})
        if "prepare-incremental" in command[2]:
            return json.dumps({"workflow_runs": [{"id": 7}]})
        return json.dumps({"jobs": [{"name": job_name, "conclusion": conclusion}]})

    monkeypatch.setattr(versions, "_output", output)
    assert versions.was_published("o/r", "commit") is published
