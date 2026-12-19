"""Fake HTTP responses exercise the real graph/SDK and irreversible budget ledger."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rag/eval"))
import phase5_probe as probe
from phase5_probe_limits import (
    APPROVAL,
    CHECKS,
    MODELS,
    CompletionTransport,
    Ledger,
    ProbeStopped,
)
from pipeline.generation.grounding_notices import (
    MISSING_CITATIONS_NOTICE,
    UNSUPPORTED_FIGURES_NOTICE,
)


@pytest.fixture
def ledger(tmp_path):
    return Ledger(tmp_path / "ledger.json")


def begin(ledger, check):
    for previous in CHECKS[:CHECKS.index(check)]:
        ledger.begin(previous, "test-candidate")
        ledger.finish(previous, True, "offline_fixture")
    ledger.begin(check, "test-candidate")


def test_ledger_persists_attempts_before_dispatch_and_refuses_reuse(ledger):
    begin(ledger, "groq_fixed")
    for _ in range(3):
        ledger.reserve("groq_fixed", "groq", "openai/gpt-oss-120b")
    reopened = Ledger(ledger.path)
    assert len(reopened.data["attempts"]) == 3
    with pytest.raises(ProbeStopped):
        reopened.reserve("groq_fixed", "groq", "openai/gpt-oss-120b")
    with pytest.raises(ProbeStopped):
        reopened.begin("groq_fixed", "test-candidate")


def test_ledger_enforces_total_and_provider_caps(ledger):
    for check in CHECKS:
        ledger.begin(check, "test-candidate")
        provider = "gemini" if check == "gemini_fixed" else "groq"
        for _ in range(3):
            ledger.reserve(check, provider, next(iter(MODELS[provider])))
        ledger.finish(check, True, "offline_fixture")
    assert len(ledger.data["attempts"]) == 9
    assert sum(a["provider"] == "groq" for a in ledger.data["attempts"]) == 6
    with pytest.raises(ProbeStopped):
        ledger.reserve("groq_hosted", "groq", "openai/gpt-oss-120b")


def test_failed_check_or_changed_fingerprint_cannot_continue(ledger):
    ledger.begin("groq_fixed", "first")
    ledger.finish("groq_fixed", True, "offline_fixture")
    with pytest.raises(ProbeStopped):
        ledger.begin("gemini_fixed", "changed")
    ledger.begin("gemini_fixed", "first")
    ledger.finish("gemini_fixed", False, "citation_failed")
    with pytest.raises(ProbeStopped):
        ledger.begin("groq_hosted", "first")


@pytest.mark.parametrize("url,model", [("https://example.invalid/chat/completions", "openai/gpt-oss-120b"),
    ("https://api.groq.com/openai/v1/models", "openai/gpt-oss-120b"),
    ("https://api.groq.com/openai/v1/chat/completions", "unapproved-model")])
def test_unapproved_endpoint_or_model_never_reaches_transport(ledger, url, model):
    begin(ledger, "groq_fixed")
    inner = Mock()
    transport = CompletionTransport(ledger, "groq_fixed", "groq", inner)
    with pytest.raises(ProbeStopped):
        transport.handle_request(httpx.Request("POST", url, json={"model": model}))
    inner.handle_request.assert_not_called()
    assert ledger.data["attempts"] == []


def test_rate_limit_stops_before_another_wire_attempt(ledger):
    begin(ledger, "groq_fixed")
    inner = Mock(return_value=None)
    inner.handle_request.return_value = httpx.Response(429)
    transport = CompletionTransport(ledger, "groq_fixed", "groq", inner)
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions",
                           json={"model": "openai/gpt-oss-120b"})
    assert transport.handle_request(request).status_code == 429
    with pytest.raises(ProbeStopped):
        transport.handle_request(request)
    assert inner.handle_request.call_count == 1
    assert ledger.data["halted"] == "provider_rate_limit"


def test_source_year_retest_uses_separate_budget_and_evidence(monkeypatch, tmp_path):
    import phase5_probe_hosted
    out = tmp_path / "reports/phase5/live-validation"
    out.mkdir(parents=True)
    original = out / "budget-ledger.json"
    original.write_text('{"halted":"original failure"}')
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"inputs": {"check": "phase5-focused", "baseline_approval": probe.RETEST_APPROVAL}}))
    monkeypatch.setattr(probe, "ROOT", tmp_path)
    monkeypatch.setattr(probe, "install_guards", lambda: None)
    monkeypatch.setattr(probe.logging, "disable", lambda *args: None)
    monkeypatch.setattr(probe.subprocess, "check_output", lambda *a, **kw: probe.RETEST_COMMIT)
    monkeypatch.setattr(probe, "fingerprint", lambda candidate: candidate)
    for name, value in {"GITHUB_ACTIONS": "true", "GITHUB_RUN_ATTEMPT": "1",
                        "GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_EVENT_PATH": str(event),
                        "GROQ_API_KEY": "offline-test"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, "argv", ["probe", "--run", "--approval", APPROVAL, "--check", "groq_hosted",
                                      "--output", str(out)])
    def simulate(ledger, key):
        for _ in range(2):
            ledger.reserve("groq_hosted", "groq", "openai/gpt-oss-120b")
        with pytest.raises(ProbeStopped):
            ledger.reserve("groq_hosted", "groq", "openai/gpt-oss-120b")
        return {"passed": True, "reason": "passed", "raw_public_answer": "The 2026 handbook says 450 [1]."}
    monkeypatch.setattr(phase5_probe_hosted, "run_hosted", simulate)
    with monkeypatch.context() as env:
        env.setattr(probe.os, "environ", probe.os.environ.copy())
        env.setattr(sys, "path", sys.path.copy())
        assert probe.main() == 1
        with pytest.raises(ProbeStopped):
            probe.main()
    assert json.loads((out / "source-year-retest.json").read_text())["reason"] == "unverified_source_year_in_answer"
    assert original.read_text() == '{"halted":"original failure"}'


@pytest.mark.parametrize("provider", ["groq", "gemini"])
@pytest.mark.parametrize("answer,passed", [("It accommodates 450 users. [1]", True),
    ("It accommodates 450 users.", False), ("It accommodates 450 users. [99]", False),
    ("It accommodates 999 users. [1]", False)])
def test_real_graph_and_sdk_under_fake_wire(monkeypatch, ledger, provider, answer, passed):
    from pipeline.inference_router import InferenceRouter
    for name, value in probe.settings().items():
        monkeypatch.setenv(name, value)
    check = provider + "_fixed"
    begin(ledger, check)
    sent = []
    def response(request):
        payload = json.loads(request.content)
        sent.append(payload)
        model = payload["model"]
        if MODELS[provider][model] == "utility":
            content = json.dumps({"intent": "public_rag", "safety": "safe", "sub_queries": [
                {"query": probe.QUESTION, "folders": ["infrastructure"], "entities": {}}]})
        else:
            content = answer
        base = {"id": "offline", "created": 0, "model": model}
        if payload.get("stream"):
            pieces = [{**base, "object": "chat.completion.chunk", "choices": [
                {"index": 0, "delta": {"content": char}, "finish_reason": None}]} for char in content]
            data = "".join("data: " + json.dumps(p) + "\n\n" for p in pieces) + "data: [DONE]\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=data.encode())
        return httpx.Response(200, json={**base, "object": "chat.completion", "choices": [
            {"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}})
    constructor = probe.CompletionTransport
    monkeypatch.setattr(probe, "CompletionTransport", lambda *args:
                        constructor(*args, inner=httpx.MockTransport(response)))
    InferenceRouter._reset_for_tests()
    try:
        result = probe.run_fixed(check, ledger, "synthetic-test-key-never-networked")
    finally:
        InferenceRouter._reset_for_tests()
    assert result["passed"] is passed, result
    assert len(sent) == len(ledger.data["attempts"]) == 2
    assert result["raw_public_answer"] == answer
    assert "synthetic-test-key" not in json.dumps(result)
    if provider == "gemini":
        assert result["stream_matches_answer"]
        assert sent[-1]["temperature"] == 0.0
    assert result["retrieval"] == "fixed_public_excerpt"


@pytest.mark.parametrize(
    "raw_reply,expect_status,expect_substr,expect_cache,expect_sources",
    [
        (
            "It accommodates 450 users.\n\nData period: source fetched as of 2026-06-01.\n\n[Sources: 1]",
            "passed",
            "Data period: source fetched as of 2026-06-01.",
            True,
            1,
        ),
        (
            "It accommodates 450 users." + MISSING_CITATIONS_NOTICE,
            "passed",
            "Caution: This answer did not cite a university source.",
            False,
            0,
        ),
        (
            "It accommodates 999 users." + UNSUPPORTED_FIGURES_NOTICE + "\n\n[Sources: 1]",
            "passed",
            "999 users",
            False,
            1,
        ),
        (
            "Bearer secret-fixture-credential-123456 [1]",
            "failed",
            "couldn’t verify",
            False,
            0,
        ),
    ],
)
def test_execute_public_read_preserves_notices_and_seals_stream(
    monkeypatch, raw_reply, expect_status, expect_substr, expect_cache, expect_sources,
):
    from pipeline.aura_chat_graph import AuraChatGraph
    from pipeline.execution_handoff.authorization import request_scope
    from pipeline.execution_handoff.schemas import (
        ExecutionHandoff,
        OperationHandoff,
        OperationType,
        Status,
    )
    from pipeline.execution_routing.graph_adapter import execute_public_read
    from pipeline.intent_planning import Domain, Intent
    from pipeline.model_call_budget import model_call_budget

    monkeypatch.setenv("AURA_NODE17_PUBLIC_EXECUTION", "true")
    scope = request_scope(None, None, "node17-stream-test", authenticated=False)
    op = OperationHandoff(
        operation_id="op-1", source_question_ids=("q-1",), source_clause_ids=(),
        query=probe.QUESTION, intent=Intent.PUBLIC, domains=(Domain.LIBRARY,),
        route="public_rag", operation_type=OperationType.READ, target_refs=(),
        arguments=(), evidence_refs=(), folder_candidates=("infrastructure",),
        dependency_ids=(), condition_refs=(), conditions=(),
        alternative_group_id=None, constraint_refs=(),
        requires_authorization=False, requires_confirmation=False,
        confirmation=None, status=Status.READY,
    )
    emitted = []
    source = probe.fixed_source()
    text = source["metadata"]["text"]

    def get_context(*args, **kwargs):
        return {
            "chunks": [{"id": source["id"], "metadata": source["metadata"]}],
            "sources": [{"title": "Resource Centre", "path": probe.SOURCE, "start_line": 13, "end_line": 13}],
            "citation_map": {1: 0},
            "evidence_texts": {1: text},
            "context": f'<context><doc id="1">{text}</doc></context>',
        }

    def generate(**kwargs):
        if kwargs.get("on_delta") is not None:
            kwargs["on_delta"]("unvalidated mid-stream delta")
        assert emitted == []
        return raw_reply

    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = SimpleNamespace(get_context=get_context)
    graph.generator = SimpleNamespace(generate=generate)
    state = {
        "query": probe.QUESTION,
        "standalone_query": probe.QUESTION,
        "query_type": "PUBLIC",
        "history": [],
        "questions": [probe.QUESTION],
        "rag_questions": [probe.QUESTION],
        "thread_id": "node17-stream-test",
        "handoff_turn_id": "turn-1",
        "on_delta": emitted.append,
        "execution_handoff": ExecutionHandoff(
            raw_query=probe.QUESTION, plan_id="turn-1", scope=scope,
            operations=(op,), dependency_order=("op-1",),
            prohibited_actions=(), global_constraint_refs=(),
        ),
    }
    with model_call_budget(3):
        out = execute_public_read(graph, state)
    result = out["result"]
    assert result["status"] == expect_status
    assert expect_substr in result["answer"]
    assert "36,000" not in result["answer"]
    assert result["cache_eligibility"]["eligible"] is expect_cache
    assert len(result["sources"]) == expect_sources
    if expect_status == "failed":
        assert emitted == []
    else:
        assert emitted == [result["answer"]]


def test_preview_and_wrong_approval_cannot_read_keys_or_run(monkeypatch, tmp_path):
    run = Mock(side_effect=AssertionError("No provider calls"))
    monkeypatch.setattr(probe, "run_fixed", run)
    monkeypatch.setattr(sys, "argv", ["probe", "--output", str(tmp_path)])
    assert probe.main() == 0
    monkeypatch.setattr(sys, "argv", ["probe", "--run", "--output", str(tmp_path), "--approval", "wrong"])
    with pytest.raises(ProbeStopped):
        probe.main()
    run.assert_not_called()


def test_fixed_source_is_public_exact_and_has_real_location():
    source = probe.fixed_source()
    assert source["metadata"]["authorization"] == ["public"]
    assert source["metadata"]["start_line"] == source["metadata"]["end_line"] == 13
    assert "accommodating 450 users" in source["metadata"]["text"]


def test_fingerprint_is_portable_without_changing_completed_checks(monkeypatch, tmp_path):
    saved = json.loads((probe.ROOT / "reports/phase5/live-validation/groq_fixed.json").read_text())
    assert len(saved["configuration_fingerprint"]) == 64
    assert saved["application_commit"] == probe.APPLICATION_COMMIT
    content = (probe.ROOT / probe.SOURCE).read_text(encoding="utf-8")
    source = tmp_path / probe.SOURCE
    source.parent.mkdir(parents=True)
    # Isolate portability from post-b9afc52 resource_centre.md / probe.settings() drift
    # while genuinely testing LF/CRLF normalization and commit/tree portability.
    tree = "de14e199703fd4c66ef74f40925cc0f9acb4a1ea"
    monkeypatch.setattr(probe, "ROOT", tmp_path)
    monkeypatch.setattr(probe.subprocess, "check_output", lambda args, **kw: "" if "diff" in args else tree)
    source.write_bytes(content.replace("\n", "\r\n").encode("utf-8"))
    windows = probe.fingerprint()
    assert len(windows) == 64
    source.write_bytes(content.replace("\r\n", "\n").encode("utf-8"))
    assert probe.fingerprint() == windows
    source.write_bytes((content + "\nextra-line\n").encode("utf-8"))
    assert probe.fingerprint() != windows
    source.write_bytes(content.encode("utf-8"))
    assert probe.fingerprint(candidate="deadbeef" * 5) != windows
    def changed_checkout(args, **kwargs):
        if "diff" in args:
            return ""
        return "different-tree" if "HEAD:server/rag/pipeline" in args else tree
    monkeypatch.setattr(probe.subprocess, "check_output", changed_checkout)
    with pytest.raises(ProbeStopped, match="application_or_corpus_changed"):
        probe.fingerprint()
    monkeypatch.setattr(probe.subprocess, "check_output", lambda args, **kw: "data/infrastructure/resource_centre.md\n" if "diff" in args else tree)
    with pytest.raises(ProbeStopped, match="application_or_corpus_changed"):
        probe.fingerprint()


@pytest.mark.parametrize("kind", ["embedding", "rerank", "index_query"])
def test_hosted_wire_allows_only_one_authorized_request_of_each_kind(ledger, kind):
    from phase5_probe_hosted import HostedWireGuard
    begin(ledger, "groq_hosted")
    requests = {
        "embedding": ("https://api.pinecone.io/embed", {"model": "llama-text-embed-v2", "inputs": [{"text": "public question"}], "parameters": {"input_type": "query", "dimension": 768}}),
        "rerank": ("https://api.pinecone.io/rerank", {"model": "bge-reranker-v2-m3", "documents": [{"id": "public", "text": "Public fact"}], "parameters": {"truncate": "END"}}),
        "index_query": ("https://index.pinecone.io/query", {"vector": [.1] * 768, "topK": 50, "filter": {"authorization": {"$in": ["public"]}}}),
    }
    url, payload = requests[kind]
    original = Mock(return_value=httpx.Response(200))
    guard = HostedWireGuard(ledger, "index.pinecone.io", original)
    request = httpx.Request("POST", url, json=payload)
    assert guard.handle(None, request).status_code == 200
    with pytest.raises(ProbeStopped):
        guard.handle(None, request)
    assert original.call_count == 1
    assert ledger.data["service_attempts"] == [{"kind": kind, "outcome": "http_200"}]


@pytest.mark.parametrize("payload", [{}, {"authorization": {"$in": ["student"]}},
    {"$or": [{"authorization": {"$in": ["public"]}}, {"authorization": {"$in": ["faculty"]}}]}])
def test_hosted_query_cannot_widen_public_authorization(ledger, payload):
    from phase5_probe_hosted import HostedWireGuard
    begin(ledger, "groq_hosted")
    original = Mock()
    guard = HostedWireGuard(ledger, "index.pinecone.io", original)
    request = httpx.Request("POST", "https://index.pinecone.io/query", json={"vector": [.1] * 768, "topK": 50, "filter": payload})
    with pytest.raises(ProbeStopped):
        guard.handle(None, request)
    original.assert_not_called()
    assert ledger.data["halted"]


def test_actual_pinecone_sdk_retry_is_disabled_under_wire_guard(ledger):
    from unittest.mock import patch

    import pinecone
    from phase5_probe_hosted import HostedWireGuard
    begin(ledger, "groq_hosted")
    calls = []
    def wire(transport, request):
        calls.append(request)
        return httpx.Response(429, request=request, json={"message": "offline quota fixture"})
    guard = HostedWireGuard(ledger, "index.pinecone.io", wire)
    with patch.object(httpx.HTTPTransport, "handle_request", lambda t, r: guard.handle(t, r)):
        client = pinecone.Pinecone(api_key="offline-test-key", retry_config=pinecone.RetryConfig(max_retries=0))
        try:
            with pytest.raises(pinecone.errors.exceptions.RateLimitError):
                client.inference.embed(model="llama-text-embed-v2", inputs=["public question"],
                                       parameters={"input_type": "query", "dimension": 768})
        finally:
            client.close()
    assert len(calls) == 1
    assert ledger.data["service_attempts"] == [{"kind": "embedding", "outcome": "http_429"}]
    assert ledger.data["halted"] == "hosted_service_failure"


def test_proposed_workflow_is_one_shot_and_secrets_enter_only_live_step():
    import yaml
    root = Path(__file__).resolve().parents[2]
    path = root / "reports/phase5/live-validation/phase5-focused-live.yml.proposed"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    steps = config["jobs"]["phase5-focused"]["steps"]
    assert "GITHUB_RUN_ATTEMPT" in steps[0]["run"]
    assert "test \"$first\" = \"$GITHUB_RUN_ID\"" in steps[0]["run"]
    assert all("secrets." not in json.dumps(step) for step in steps[:-2])
    assert "--check groq_hosted" in steps[-2]["run"]
    assert "GEMINI_API_KEY" not in json.dumps(config)
    assert config["jobs"]["phase5-focused"]["permissions"] == {"actions": "read", "contents": "read"}
    assert steps[1]["with"]["fetch-depth"] == 0
    assert config["jobs"]["phase5-focused"]["concurrency"]["cancel-in-progress"] is False
    original = yaml.safe_load((root / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    assert config["jobs"]["phase5-focused"] == original["jobs"]["phase5-focused"]
    triggers = config.get("on", config.get(True))
    assert len(triggers["workflow_dispatch"]["inputs"]) <= 10


def test_proposed_actions_preflight_shell_quoting_and_rerun_guard():
    import os
    import shutil
    import subprocess

    import yaml
    root = Path(__file__).resolve().parents[2]
    path = root / "reports/phase5/live-validation/phase5-focused-live.yml.proposed"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    script = config["jobs"]["phase5-focused"]["steps"][0]["run"]
    windows_bash = Path("C:/Program Files/Git/bin/bash.exe")
    bash = str(windows_bash) if windows_bash.exists() else shutil.which("bash")
    if not bash:
        pytest.skip("Requires bash for the Actions preflight shell check")
    stub = r'''set -euo pipefail
gh() {
  for argument in "$@"; do
    if [[ "$argument" == *select* ]]; then
      test "$argument" = '.workflow_runs[] | select(.head_sha == "abc") | .id' || return 1
    fi
  done
  printf '321\n'
}
'''
    env = {**os.environ, "OWNER_APPROVAL": APPROVAL, "GITHUB_RUN_ATTEMPT": "1",
           "GITHUB_SHA": "abc", "GITHUB_REPOSITORY": "offline/repo", "GITHUB_RUN_ID": "321"}
    result = subprocess.run([bash, "-c", stub + script], env=env, capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode == 0, result.stderr
    env["GITHUB_RUN_ATTEMPT"] = "2"
    result = subprocess.run([bash, "-c", stub + script], env=env, capture_output=True, text=True, timeout=10, check=False)
    assert result.returncode != 0
