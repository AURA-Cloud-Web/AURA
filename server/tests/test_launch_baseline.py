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


def test_batches_resume_without_replaying_answers_and_keep_multiturn_history(baseline, fixture):
    calls, snapshots = [], []
    def ask(**kwargs):
        calls.append(kwargs)
        return {"answer": "Test answer", "summary": "Public summary"}
    checkpoint = baseline.run_fixture(fixture, ask, interval=0, max_turns=31,
                                      save=lambda report: snapshots.append(json.loads(json.dumps(report))))
    assert len(calls) == 31 and not checkpoint["complete"]
    assert checkpoint["pause_reason"] == "batch_limit"
    assert snapshots[-2]["inflight"] is None
    assert any(snapshot["inflight"] for snapshot in snapshots)
    # The first follow-up group starts at index 30; resume its next turn.
    first_id = calls[-1]["conversation_id"]
    resumed = baseline.run_fixture(fixture, ask, interval=0, max_turns=2, checkpoint=checkpoint)
    assert len(calls) == resumed["completed_chat_turns"] == 33
    assert calls[-2]["conversation_id"] == calls[-1]["conversation_id"] == first_id
    assert len(calls[-2]["history"]) == 2 and len(calls[-1]["history"]) == 4
    assert calls[-2]["summary"] == "Public summary"
    assert resumed["batch_attempted_chat_turns"] == resumed["batch_completed_chat_turns"] == 2


@pytest.mark.parametrize("change", ["fixture", "signature", "order", "score"])
def test_incompatible_or_corrupt_checkpoint_stops_before_any_call(baseline, fixture, change):
    checkpoint = baseline.run_fixture(fixture, Mock(return_value={"answer": "Test"}), interval=0, max_turns=1)
    if change == "fixture":
        checkpoint["fixture_sha256"] = "wrong"
    elif change == "signature":
        checkpoint["configuration_signature"] = "different model/code/corpus"
    elif change == "order":
        checkpoint["records"][0]["group"] = "wrong-question"
    else:
        checkpoint["records"][0]["quality"]["correct"] = True
    ask = Mock()
    with pytest.raises(ValueError, match="Checkpoint"):
        baseline.run_fixture(fixture, ask, checkpoint=checkpoint)
    ask.assert_not_called()


def test_configuration_fingerprint_binds_data_model_and_ingestion_but_not_credentials(baseline, monkeypatch):
    trees = ["pipeline-tree", "adapter-tree", "evaluation-tree", "workflow-tree", "data-tree"]
    git = Mock(side_effect=lambda *args, **kwargs: "\n".join(trees))
    monkeypatch.setattr(baseline.subprocess, "check_output", git)
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("AURA_EVAL_INGESTION_RUN_ID", "123")
    original = baseline.evaluation_signature("baseline")
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-rotated-key")
    assert baseline.evaluation_signature("baseline") == original
    assert baseline.evaluation_signature("smoke") != original
    monkeypatch.setenv("GROQ_MODEL", "different-model")
    assert baseline.evaluation_signature("baseline") != original
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("AURA_EVAL_INGESTION_RUN_ID", "456")
    assert baseline.evaluation_signature("baseline") != original
    monkeypatch.setenv("AURA_EVAL_INGESTION_RUN_ID", "123")
    trees[-1] = "changed-source-corpus"
    assert baseline.evaluation_signature("baseline") != original
    assert "HEAD:data" in git.call_args.args[0]


@pytest.mark.parametrize("setting", ["AURA_UNIFIED_PLANNER", "GROQ_UTILITY_MODEL", "RERANKER_MODE",
                                    "AURA_RAG_QUALITY_GUARDS", "AURA_RAG_RELAX_QUESTION_WORDS",
                                    "AURA_RAG_BORDERLINE_EVIDENCE", "AURA_RAG_RESCUE_RANKED_EVIDENCE", "AURA_RAG_PROGRAMME_NAMES", "LLM_GEMINI_SAMPLING_PARAMS",
                                    "AURA_MIN_RELEVANCE_SCORE", "AURA_FOLDER_RRF_BOOST", "AURA_MULTI_PER_QUESTION_TOP_K",
                                    "AURA_GTE_PROMOTION_SCORE", "AURA_GTE_LOOSE_SCORE", "AURA_GTE_PARALLEL", "BGE_LAMBDA_MAX_PASSAGES", "BGE_LAMBDA_MAX_CHARS"])
def test_checkpoint_signature_binds_new_route_settings(baseline, monkeypatch, setting):
    monkeypatch.setattr(baseline.subprocess, "check_output", lambda *a, **kw: "trees")
    monkeypatch.delenv(setting, raising=False)
    original = baseline.evaluation_signature("smoke")
    monkeypatch.setenv(setting, "changed")
    assert baseline.evaluation_signature("smoke") != original


def test_checkpoint_signature_binds_gte_rescue(baseline, monkeypatch):
    monkeypatch.setattr(baseline.subprocess, "check_output", lambda *a, **kw: "trees")
    monkeypatch.delenv("AURA_GTE_EVIDENCE_RESCUE", raising=False)
    original = baseline.evaluation_signature("smoke")
    monkeypatch.setenv("AURA_GTE_EVIDENCE_RESCUE", "true")
    assert baseline.evaluation_signature("smoke") != original


@pytest.mark.parametrize("failed", [False, True])
def test_rate_limit_pauses_batch_and_retains_evidence(baseline, fixture, failed):
    ask = Mock(return_value={"answer": "Test", "status": "failed" if failed else "passed",
                            "evaluation_evidence": {"provider_calls": [{"status": 429}]}})
    report = baseline.run_fixture(fixture, ask, interval=0, max_turns=6, stop_on_rate_limit=True)
    ask.assert_called_once()
    assert report["pause_reason"] == "provider_rate_limit" and not report["budget_complete"]
    assert report["completed_chat_turns"] == (0 if failed else 1)
    resume = Mock(return_value={"answer": "Test"})
    resumed = baseline.run_fixture(fixture, resume, interval=0, max_turns=1, checkpoint=report)
    next_case = fixture["singles"][0 if failed else 1]
    assert resume.call_args.kwargs["question"] == next_case["question"]


def test_inflight_checkpoint_survives_interruption_and_retries_only_unanswered_turn(baseline, fixture):
    snapshots = []
    def ask(**kwargs):
        if kwargs["question"] == fixture["singles"][1]["question"]:
            raise KeyboardInterrupt()
        return {"answer": "Test"}
    with pytest.raises(KeyboardInterrupt):
        baseline.run_fixture(fixture, ask, interval=0, max_turns=3,
                             save=lambda report: snapshots.append(json.loads(json.dumps(report))))
    checkpoint = snapshots[-1]
    assert checkpoint["completed_chat_turns"] == 1 and checkpoint["inflight"]["group"] == "single-02"
    resume = Mock(return_value={"answer": "Test"})
    report = baseline.run_fixture(fixture, resume, interval=0, max_turns=1, checkpoint=checkpoint)
    assert resume.call_args.kwargs["question"] == fixture["singles"][1]["question"]
    assert report["completed_chat_turns"] == 2
    assert any(record.get("error_type") == "InterruptedTurn" for record in report["records"])


def test_six_turn_batches_eventually_finish_all_repeats(baseline, fixture):
    checkpoint = None
    ask = Mock(return_value={"answer": "Test"})
    for _ in range(30):
        checkpoint = baseline.run_fixture(fixture, ask, interval=0, max_turns=6, checkpoint=checkpoint)
    assert checkpoint["complete"] and checkpoint["completed_chat_turns"] == ask.call_count == 180
    assert len({(record["group"], record["repeat"], record["turn"]) for record in checkpoint["records"]}) == 180


def test_path_only_returned_source_does_not_crash_url_scoring(baseline, fixture):
    report = baseline.run_fixture(fixture, Mock(return_value={
        "answer": "Test", "sources": [{"url": None, "path": "data/public.md"}]}), interval=0, max_turns=1)
    assert report["budget_complete"] and report["records"][0]["source_hit"] is False


def test_token_reservation_limit_pauses_without_spending_another_turn(baseline, fixture):
    ask = Mock(return_value={"answer": "Test", "evaluation_evidence": {
        "provider_calls": [{"error_type": "EvaluationBudgetExceeded", "status": None}]}})
    report = baseline.run_fixture(fixture, ask, interval=0, max_turns=6)
    ask.assert_called_once()
    assert report["pause_reason"] == "token_reservation_limit" and report["completed_chat_turns"] == 1


def test_report_write_is_atomic_and_keeps_full_checkpoint(baseline, fixture, tmp_path):
    path = tmp_path / "nested" / "checkpoint.json"
    report = baseline.run_fixture(fixture, Mock(return_value={"answer": "Test"}), interval=0, max_turns=1,
                                  save=lambda snapshot: baseline.save_report(path, snapshot))
    assert json.loads(path.read_text(encoding="utf-8")) == report
    assert not path.with_suffix(".json.tmp").exists()


def test_smoke_cannot_resume_into_more_questions(baseline, monkeypatch, tmp_path):
    ask = Mock()
    monkeypatch.setattr(baseline, "live_ask", ask)
    monkeypatch.setattr(sys, "argv", ["eval", "--run", "--smoke", "--approval", baseline.SMOKE_APPROVAL,
                                      "--resume", "unused.json", "--output", str(tmp_path / "out.json")])
    assert baseline.main() == 1
    ask.assert_not_called()


def test_live_baseline_cli_caps_each_dispatch_at_six_turns(baseline, monkeypatch, tmp_path):
    output = tmp_path / "baseline.json"
    ask = Mock(return_value={"answer": "Test"})
    monkeypatch.setattr(baseline, "live_ask", lambda approval: ask)
    run_fixture = baseline.run_fixture
    monkeypatch.setattr(baseline, "run_fixture", lambda fixture, ask, **kwargs: run_fixture(fixture, ask, interval=0, **kwargs))
    monkeypatch.setattr(sys, "argv", ["eval", "--run", "--approval", baseline.APPROVAL, "--output", str(output)])
    assert baseline.main() == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert ask.call_count == report["completed_chat_turns"] == report["requested_chat_turns"] == 6
    assert report["budget_complete"] and not report["complete"] and report["pause_reason"] == "batch_limit"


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


@pytest.mark.parametrize("unified", [False, True])
@pytest.mark.parametrize("corpus_version", ["1", "a7b8c9d0e1f23456"])
def test_live_adapter_uses_verified_metadata_and_synthetic_guest_identity(baseline, monkeypatch, tmp_path, unified, corpus_version):
    assert baseline.SERVER == ROOT / "server"
    monkeypatch.setattr(baseline, "SERVER", tmp_path / "server")
    for key, value in {"GITHUB_ACTIONS": "true", "PYTHON_DOTENV_DISABLED": "1",
                       "PINECONE_API_KEY": "synthetic-key", "PINECONE_INDEX_HOST": "aura.invalid",
                       "GROQ_API_KEY": "synthetic-key", "EMBEDDING_PROVIDER": "pinecone", "RERANKER_MODE": "off",
                       "PINECONE_EMBED_MODEL": "llama-text-embed-v2", "PINECONE_EMBED_DIMENSION": "768"}.items():
        monkeypatch.setenv(key, value)
    vector_store = baseline.SERVER / "rag/pipeline/vector_store"
    monkeypatch.setenv("AURA_UNIFIED_PLANNER", str(unified).lower())
    monkeypatch.setenv("AURA_CORPUS_VERSION", "stale-launch-setting")
    if unified:
        monkeypatch.setenv("RERANKER_MODE", "pinecone")
        monkeypatch.setattr("pipeline.retrieval.artifacts.require_bundle", lambda: {"chunk_count": 1, "corpus_version": corpus_version})
    vector_store.mkdir(parents=True)
    (vector_store / "metadata.json").write_text(json.dumps([{"embedding_model": "pinecone/llama-text-embed-v2", "corpus_version": corpus_version}]))
    (vector_store / "ingestion-result.json").write_text(json.dumps({"chunks": 1, "pinecone_count": 1, "corpus_version": corpus_version}))
    aura = SimpleNamespace(ask=Mock(return_value={"answer": "example"}))
    monkeypatch.setitem(sys.modules, "rag", SimpleNamespace(AURA=Mock(return_value=aura)))
    ask = baseline.live_ask(baseline.APPROVAL)
    assert baseline.os.environ["AURA_CORPUS_VERSION"] == corpus_version
    ask(question="question", history=[], summary="digest", conversation_id="eval-test")
    assert aura.ask.call_args.kwargs["identity"] == {"role": "guest", "erp_id": "eval-test"}
    assert aura.ask.call_args.kwargs["summary"] == "digest"
