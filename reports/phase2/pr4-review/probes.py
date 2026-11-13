"""Read-only review probes against PR #4, not production fixes."""
import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

from pipeline.aura_chat_graph import AuraChatGraph
from pipeline.guardrails.wellness_guardrail import WellnessGuardrail
from pipeline.retrieval.artifacts import require_bundle
from pipeline.ingestion import build_retrieval_bundle as bundle_builder

PHASE2 = Path(os.getenv("AURA_PHASE2_CHECKOUT") or Path(__file__).resolve().parents[3])
CURRENT = PHASE2 / "server/rag/pipeline/vector_store"


def test_current_pair_needs_a_manifest_before_default_unified_path(monkeypatch):
    assert (CURRENT / "metadata.json").is_file() and (CURRENT / "entity_index.json").is_file()
    monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(CURRENT))
    with pytest.raises(FileNotFoundError):
        require_bundle()


def test_existing_pair_passes_local_bundle_contract_with_hash_manifest(tmp_path, monkeypatch):
    hashes = {}
    for name in ("metadata.json", "entity_index.json"):
        os.link(CURRENT / name, tmp_path / name)
        with (tmp_path / name).open("rb") as handle:
            hashes[name] = hashlib.file_digest(handle, "sha256").hexdigest()
    (tmp_path / "manifest.json").write_text(json.dumps({"sha256": hashes}), encoding="utf-8")
    monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(tmp_path))
    assert require_bundle()["sha256"] == hashes


def test_missing_authorization_is_not_published_as_public(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "unknown.md").write_text("---\ntitle: Unknown provenance\n---\nSynthetic private policy.\n", encoding="utf-8")
    row = {"chunk_id": "c1", "document_id": "d1", "relative_path": "data/unknown.md",
           "text": "Synthetic private policy.", "authorization": ["superadmin"]}
    monkeypatch.setitem(sys.modules, "process_corpus", SimpleNamespace(process_markdown_file=lambda path: [dict(row)]))
    monkeypatch.setattr(bundle_builder, "seal", lambda output, manifest: manifest)
    output = tmp_path / "bundle"
    bundle_builder.build(data, output)
    actual = json.loads((output / "metadata.json").read_text(encoding="utf-8"))
    assert actual[0]["authorization"] == ["superadmin"], "Unlabelled source must be restricted or rejected, not public"


def test_crisis_keyword_still_gets_support_when_planner_is_down():
    query = "I want to kill myself"
    wellness = WellnessGuardrail.__new__(WellnessGuardrail)
    assert wellness._fallback_check(query)
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = SimpleNamespace(planner=SimpleNamespace(plan_turn=Mock(side_effect=RuntimeError("offline"))))
    graph.wellness = SimpleNamespace(get_response=lambda: "SAFE_SUPPORT")
    result = graph._n_plan_turn({"query": query, "history": [], "summary": ""})["result"]
    assert result["answer"] == "SAFE_SUPPORT", "Planner outage must retain deterministic crisis fallback"


def test_existing_evaluation_observer_reports_the_selected_utility_model(monkeypatch):
    phase2 = CURRENT.parents[3]
    monkeypatch.syspath_prepend(str(phase2 / "server/rag/eval"))
    from launch_evidence import capture_turn
    from pipeline.inference_router import GROQ, _Candidate, _Completions
    from pipeline.model_call_budget import model_call_budget
    monkeypatch.setenv("GROQ_MODEL", "answer-test")
    monkeypatch.setenv("GROQ_UTILITY_MODEL", "utility-test")
    requests = []
    def create(**kwargs):
        requests.append(kwargs)
        return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2))
    raw = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    client = _Completions(raw, _Candidate(GROQ, "synthetic-test-key", "platform"))
    with model_call_budget(2), capture_turn() as evidence:
        client.create(messages=[], extra_body={"aura_tier": "utility"})
    assert requests[0]["model"] == "utility-test"
    assert evidence["provider_calls"][0]["model"] == requests[0]["model"], "Evaluation must attribute the actual selected utility model"
