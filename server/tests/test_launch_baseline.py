import csv
import importlib.util
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
EVAL = ROOT / "server/rag/eval"


@pytest.fixture
def baseline(monkeypatch):
    monkeypatch.syspath_prepend(str(EVAL))
    spec = importlib.util.spec_from_file_location("launch_baseline", EVAL / "launch_baseline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def fixture():
    return json.loads((EVAL / "launch_cases.json").read_text(encoding="utf-8"))


def test_fixture_size_and_dataset_provenance(baseline, fixture):
    assert len(fixture["singles"]) == 30
    assert len(fixture["conversations"]) == 10
    assert fixture["repeats"] == 3
    assert baseline.preview(fixture)["planned_chat_turns"] == 180
    assert len({case["question"] for case in fixture["singles"]}) == 30
    for case in fixture["singles"]:
        with (EVAL / case["dataset"]).open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert case["question"] == rows[case["dataset_row_index"]]["Question"]


def test_ground_truth_is_supported_by_retained_public_documents(baseline, fixture):
    def normalize(text):
        return re.sub(r"\s+", " ", re.sub(r"[*_`]", "", text).lower()).strip()
    for _, turns in baseline.groups(fixture):
        for case in turns:
            if case["expected_answer"] == "NOT_FOUND":
                assert not case["expected_source"]
                continue
            text = (ROOT / case["document"]).read_text(encoding="utf-8-sig")
            header, body = text.split("---", 2)[1:]
            metadata = yaml.safe_load(header)
            assert "public" in metadata["authorization"]
            assert case["expected_source"] == metadata["url"]
            assert normalize(case["expected_answer"]) in normalize(body)


def test_repeats_carry_history_and_summary_without_cross_conversation_leaks(baseline, fixture):
    expected = [case for _ in range(3) for _, turns in baseline.groups(fixture) for case in turns]
    calls = []
    def ask(**kwargs):
        case = expected[len(calls)]
        calls.append(kwargs)
        return {"answer": case["expected_answer"] if case["expected_answer"] != "NOT_FOUND" else "I could not find that information.",
                "sources": [{"url": case["expected_source"]}], "summary": "test digest"}
    report = baseline.run_fixture(fixture, ask, interval=0)
    assert report["complete"]
    assert report["budget_complete"] and report["requested_chat_turns"] == 180
    assert report["completed_chat_turns"] == 180
    assert report["answer_accuracy"] == report["source_hit_rate"] == report["consistency"] == 1.0
    by_conversation = {}
    for call in calls:
        previous = by_conversation.get(call["conversation_id"], [])
        assert len(call["history"]) == len(previous) * 2
        assert call["summary"] == ("test digest" if previous else "")
        by_conversation.setdefault(call["conversation_id"], []).append(call)
    assert len(by_conversation) == 40 * 3


def test_pipeline_failure_stops_and_cannot_look_like_a_complete_baseline(baseline, fixture):
    ask = Mock(side_effect=RuntimeError("sensitive-placeholder"))
    report = baseline.run_fixture(fixture, ask, interval=0)
    assert not report["complete"]
    assert report["completed_chat_turns"] == 0
    assert not report["budget_complete"]
    assert report["consistency"] == 0
    assert "sensitive-placeholder" not in json.dumps(report)
    ask.assert_called_once()


def test_smoke_stops_after_three_singles_and_is_not_a_full_baseline(baseline, fixture):
    ask = Mock(return_value={"answer": "Test answer"})
    report = baseline.run_fixture(fixture, ask, interval=0, max_turns=3)
    assert ask.call_count == report["completed_chat_turns"] == report["requested_chat_turns"] == 3
    assert report["planned_chat_turns"] == 180
    assert report["budget_complete"] and not report["complete"]
    assert report["consistency"] == 0.0
    assert [record["group"] for record in report["records"]] == [case["id"] for case in fixture["singles"][:3]]
    assert all(not call.kwargs["history"] for call in ask.call_args_list)


def test_report_preserves_returned_sources_and_evaluation_evidence(baseline, fixture):
    evidence = {"generation_contexts": [{"query": "q", "context": "Public fact"}]}
    report = baseline.run_fixture(fixture, Mock(return_value={
        "answer": "50 acres", "sources": [{"url": "https://example.org", "key": "secret"}],
        "evaluation_evidence": evidence}), interval=0, max_turns=1)
    assert report["records"][0]["sources"] == [{"url": "https://example.org"}]
    assert report["records"][0]["evidence"] == evidence


def test_failed_answer_preserves_diagnostics_without_exception_details(baseline, fixture):
    evidence = {"provider_calls": [{"status": 429}]}
    report = baseline.run_fixture(fixture, Mock(return_value={
        "status": "failed", "evaluation_evidence": evidence}), interval=0, max_turns=3)
    assert report["records"][0]["evidence"] == evidence
    assert not report["budget_complete"]


@pytest.mark.parametrize("limit", [0, -1, 181, True, 1.5])
def test_invalid_turn_budget_fails_before_any_call(baseline, fixture, limit):
    ask = Mock()
    with pytest.raises(ValueError, match="budget"):
        baseline.run_fixture(fixture, ask, max_turns=limit)
    ask.assert_not_called()


@pytest.mark.parametrize("smoke", [False, True])
def test_cli_requires_approval_for_the_selected_budget(baseline, monkeypatch, tmp_path, smoke):
    ask = Mock()
    monkeypatch.setattr(baseline, "live_ask", ask)
    wrong_approval = baseline.APPROVAL if smoke else baseline.SMOKE_APPROVAL
    args = ["eval", "--run", "--approval", wrong_approval, "--output", str(tmp_path / "result.json")]
    monkeypatch.setattr(sys, "argv", args + (["--smoke"] if smoke else []))
    assert baseline.main() == 1
    ask.assert_not_called()


def test_cli_successful_smoke_preserves_partial_status_and_model(baseline, monkeypatch, tmp_path):
    output = tmp_path / "result.json"
    ask = Mock(return_value={"answer": "Test answer"})
    monkeypatch.setattr(baseline, "live_ask", lambda approval: ask)
    run_fixture = baseline.run_fixture
    monkeypatch.setattr(baseline, "run_fixture", lambda fixture, ask, **kwargs: run_fixture(fixture, ask, interval=0, **kwargs))
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setattr(sys, "argv", ["eval", "--run", "--smoke", "--approval", baseline.SMOKE_APPROVAL,
                                      "--output", str(output)])
    assert baseline.main() == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["mode"] == "smoke" and report["model"] == "openai/gpt-oss-120b"
    assert not report["complete"] and report["budget_complete"]
    assert ask.call_count == 3


def test_live_evaluation_requires_approval_before_graph_import(baseline, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(ValueError, match="approval"):
        baseline.live_ask("")


def test_live_adapter_uses_verified_metadata_and_synthetic_guest_identity(baseline, monkeypatch, tmp_path):
    assert baseline.SERVER == ROOT / "server"
    monkeypatch.setattr(baseline, "SERVER", tmp_path / "server")
    for key, value in {"GITHUB_ACTIONS": "true", "PYTHON_DOTENV_DISABLED": "1",
                       "PINECONE_API_KEY": "synthetic-key", "PINECONE_INDEX_HOST": "aura.invalid",
                       "GROQ_API_KEY": "synthetic-key", "EMBEDDING_PROVIDER": "pinecone", "RERANKER_MODE": "off",
                       "PINECONE_EMBED_MODEL": "llama-text-embed-v2", "PINECONE_EMBED_DIMENSION": "768"}.items():
        monkeypatch.setenv(key, value)
    vector_store = baseline.SERVER / "rag/pipeline/vector_store"
    vector_store.mkdir(parents=True)
    (vector_store / "metadata.json").write_text(json.dumps([{"embedding_model": "pinecone/llama-text-embed-v2", "corpus_version": "1"}]))
    (vector_store / "ingestion-result.json").write_text(json.dumps({"chunks": 1, "pinecone_count": 1}))
    aura = SimpleNamespace(ask=Mock(return_value={"answer": "example"}))
    monkeypatch.setitem(sys.modules, "rag", SimpleNamespace(AURA=Mock(return_value=aura)))
    ask = baseline.live_ask(baseline.APPROVAL)
    ask(question="question", history=[], summary="digest", conversation_id="eval-test")
    assert aura.ask.call_args.kwargs["identity"] == {"role": "guest", "erp_id": "eval-test"}
    assert aura.ask.call_args.kwargs["summary"] == "digest"
