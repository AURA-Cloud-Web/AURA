"""Focused Phase 5 provider checks. Default invocation performs no provider calls."""
import argparse
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from types import SimpleNamespace as NS
from unittest.mock import patch

from phase5_probe_limits import APPROVAL, CHECKS, NETWORK_ALLOWED, CompletionTransport, Ledger, ProbeStopped

ROOT = Path(__file__).resolve().parents[3]
QUESTION = "How many users can DAU's Resource Centre accommodate at a time?"
SOURCE = "data/infrastructure/resource_centre.md"
APPLICATION_COMMIT = "f9097bd8d2e08363ba04f19cd1f9a06c2ad1c483"
RETEST_COMMIT = "9fb2c2627f24c08a8fed0fb1adec11805ef4b4a9"
RETEST_APPROVAL = "RUN_SOURCE_YEAR_RETEST_ONCE"


def settings() -> dict:
    return {"PYTHON_DOTENV_DISABLED": "1", "LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false",
            "AURA_UNIFIED_PLANNER": "true", "AURA_RAG_QUALITY_GUARDS": "true", "AURA_UNICODE_CITATIONS": "true",
            "AURA_MULTI_QUERY_ENABLED": "false", "AURA_MMR_ENABLED": "false", "AURA_COMPRESSION_ENABLED": "false",
            "AURA_TOKENIZE_ENABLED": "0", "AURA_ANSWER_THINKING_LEVEL": "low", "LLM_GEMINI_SAMPLING_PARAMS": "true",
            "GROQ_MODEL": "openai/gpt-oss-120b", "GROQ_UTILITY_MODEL": "openai/gpt-oss-20b",
            "GEMINI_MODEL": "gemini-3.6-flash", "GEMINI_UTILITY_MODEL": "gemini-3.1-flash-lite"}


def fingerprint(candidate=APPLICATION_COMMIT) -> str:
    tree = subprocess.check_output(["git", "rev-parse", "HEAD:server/rag/pipeline"], cwd=ROOT, text=True).strip()
    expected = subprocess.check_output(["git", "rev-parse", candidate + ":server/rag/pipeline"], cwd=ROOT, text=True).strip()
    changed = subprocess.check_output(["git", "diff", "HEAD", "--name-only", "--", "server/rag/pipeline", "data"], cwd=ROOT, text=True)
    if changed.strip() or tree != expected:
        raise ProbeStopped("application_or_corpus_changed")
    # Retain the first Windows checks' fingerprint across Linux checkout line endings.
    source_bytes = (ROOT / SOURCE).read_text(encoding="utf-8").replace("\n", "\r\n").encode("utf-8")
    values = [candidate, tree, settings(), hashlib.sha256(source_bytes).hexdigest()]
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def install_guards() -> None:
    def audit(event, args):
        if event == "socket.connect" and not NETWORK_ALLOWED.get():
            raise ProbeStopped("network_outside_approved_transport")
        if event == "open" and isinstance(args[0], (str, bytes)):
            if os.fsdecode(args[0]).replace("\\", "/").rsplit("/", 1)[-1] in {".env", ".env.local"}:
                raise ProbeStopped("old_dotenv_access_blocked")
    class NoLocalModels:
        def find_spec(self, fullname, path=None, target=None):
            if fullname.split(".")[0] in {"torch", "transformers", "sentence_transformers", "whisper"}:
                raise ModuleNotFoundError("Local ML imports blocked", name=fullname.split(".")[0])
    sys.addaudithook(audit)
    sys.meta_path.insert(0, NoLocalModels())


def fixed_source() -> dict:
    lines = (ROOT / SOURCE).read_text(encoding="utf-8").splitlines()
    import yaml
    metadata = yaml.safe_load("\n".join(lines[1:lines.index("---", 1)]))
    if metadata.get("authorization") != ["public"]:
        raise ProbeStopped("fixed_source_not_public")
    index = next(i for i, line in enumerate(lines) if "accommodating 450 users" in line)
    return {"id": "phase5-resource-centre", "metadata": {**metadata, "relative_path": SOURCE,
            "text": lines[index], "start_line": index + 1, "end_line": index + 1}}


def scrub(text: str, secrets: list[str]) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text


def run_fixed(check: str, ledger: Ledger, key: str, hosted_pipeline=None, *, question=None) -> dict:
    from pipeline.aura_chat_graph import AuraChatGraph
    from pipeline.generation.answer_generator import AnswerGenerator
    from pipeline.inference_router import InferenceRouter, _Completions
    from pipeline.llm_context import UserLLMKeys, bind_user_keys, reset_user_keys
    from pipeline.model_call_budget import model_call_budget
    from pipeline.query_diagnostics import QueryDiagnostics, collect_diagnostics
    from pipeline.retrieval.context_builder import ContextBuilder
    from pipeline.retrieval.query_planner import QueryPlanner
    from pipeline.retrieval import planned_retrieval
    import httpx

    provider = "gemini" if check == "gemini_fixed" else "groq"
    source = fixed_source()
    built = ContextBuilder().build([source])
    evidence = {"raw_answer": "", "usage": [], "plan": None, "deltas": [], "retrieval": {}}
    planner = hosted_pipeline.planner if hosted_pipeline is not None else QueryPlanner()
    original_plan, original_create = planner.plan_turn, _Completions.create
    original_retrieve = planned_retrieval.retrieve_planned
    def public_plan(*args, **kwargs):
        plan = original_plan(*args, **kwargs)
        if plan["intent"] != "public_rag" or plan["safety"] != "safe" or len(plan["sub_queries"]) != 1:
            if question is not None:
                evidence["plan_rejection"] = {"intent": plan["intent"], "safety": plan["safety"],
                                              "subquery_count": len(plan["sub_queries"])}
            raise ProbeStopped("unexpected_plan")
        evidence["plan"] = plan
        return plan
    def retrieve(pipeline, plan, user_role="public", academic_scope=None):
        if hosted_pipeline is not None:
            result = original_retrieve(pipeline, plan, user_role, academic_scope)
            evidence["retrieval"] = {name: result.get(name) for name in
                                     ("degraded", "retrieval_stages", "retrieval_queries", "citation_map", "abstention_reason")}
            if question is not None:
                chunks = result.get("chunks", [])
                if any("public" not in c["metadata"].get("authorization", []) for c in chunks):
                    raise ProbeStopped("unexpected_source_scope")
                evidence["retrieval"]["rendered_context"] = result["context"]
                evidence["retrieval"]["included_ids"] = [c["id"] for c in chunks]
            return result
        return {**built, "chunks": [source], "plan": plan,
                "standalone_query": plan["sub_queries"][0]["query"]}
    def observed_create(client, **kwargs):
        result = original_create(client, **kwargs)
        if (kwargs.get("extra_body") or {}).get("aura_tier") == "utility":
            return result
        if kwargs.get("stream"):
            def observed_stream():
                try:
                    for chunk in result:
                        for choice in getattr(chunk, "choices", []):
                            evidence["raw_answer"] += getattr(choice.delta, "content", None) or ""
                        yield chunk
                finally:
                    result.close()
            return observed_stream()
        choices = getattr(result, "choices", [])
        evidence["raw_answer"] = (getattr(choices[0].message, "content", "") or "") if choices else ""
        usage = getattr(result, "usage", None)
        if usage:
            evidence["usage"].append({name: value for name in ("prompt_tokens", "completion_tokens", "total_tokens")
                                      if isinstance(value := getattr(usage, name, None), int)})
        return result
    planner.plan_turn = public_plan
    graph = AuraChatGraph.__new__(AuraChatGraph)
    graph.pipeline = hosted_pipeline if hosted_pipeline is not None else NS(planner=planner)
    graph.generator = AnswerGenerator()
    graph.wellness = NS(get_response=lambda: "Probe stopped before non-public routing.")
    graph._graph = graph._build_graph()
    diagnostics = QueryDiagnostics()
    client = httpx.Client(transport=CompletionTransport(ledger, check, provider), trust_env=False,
                          timeout=httpx.Timeout(45, connect=10), follow_redirects=False)
    token = bind_user_keys(UserLLMKeys(**{provider: key}))
    started = time.monotonic()
    try:
        with ExitStack() as stack:
            stack.enter_context(patch.object(InferenceRouter, "_http_for", classmethod(lambda cls, p: client)))
            stack.enter_context(patch.object(_Completions, "create", observed_create))
            stack.enter_context(patch.object(planned_retrieval, "retrieve_planned", retrieve))
            stack.enter_context(collect_diagnostics(diagnostics))
            stack.enter_context(model_call_budget(3))
            result = graph.chat(question or QUESTION, identity={"erp_id": "phase5-public-probe", "role": "guest"},
                                display_profile={"role": "guest"},
                                on_delta=evidence["deltas"].append if provider == "gemini" else None)
    finally:
        reset_user_keys(token)
        client.close()
    answer = result.get("answer", "")
    paths = [s.get("path") for s in result.get("sources", [])]
    trace = diagnostics.snapshot()
    passed = (result.get("status") == "passed" and bool(re.search(r"\b450\b", answer))
              and SOURCE in paths and "Caution:" not in answer and evidence["plan"] is not None
              and "generation.output_truncated" not in trace["degraded"]
              and (provider != "gemini" or "".join(evidence["deltas"]) == answer))
    if question is not None:
        # This probe records quality for human review. A missing answer is evidence too.
        passed = evidence["plan"] is not None and "rendered_context" in evidence["retrieval"]
    return {"check": check, "passed": passed, "reason": "passed" if passed else "answer_or_citation_check_failed",
            "question": question or QUESTION, "elapsed_seconds": round(time.monotonic() - started, 3),
            "answer": scrub(answer, [key]), "raw_public_answer": scrub(evidence["raw_answer"], [key]),
            "sources": result.get("sources", []), "diagnostics": trace,
            "citation_map": evidence["retrieval"].get("citation_map", built["citation_map"]),
            "plan": evidence["plan"], "usage": evidence["usage"],
            **({"plan_rejection": evidence["plan_rejection"]} if "plan_rejection" in evidence else {}),
            "stream_matches_answer": "".join(evidence["deltas"]) == answer if provider == "gemini" else None,
            "retrieval": "hosted" if hosted_pipeline is not None else "fixed_public_excerpt",
            "retrieval_evidence": evidence["retrieval"],
            "source_sha256": hashlib.sha256(source["metadata"]["text"].encode()).hexdigest()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--approval", default="")
    parser.add_argument("--check", choices=CHECKS, default=CHECKS[0])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.run:
        print(json.dumps({"provider_calls": 0, "checks": CHECKS, "limits": {"completions": 9, "embedding": 1, "rerank": 1}}))
        return 0
    if args.approval != APPROVAL:
        raise ProbeStopped("approval_or_execution_route_not_ready")
    hosted = args.check == "groq_hosted"
    if hosted and (os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("GITHUB_RUN_ATTEMPT") != "1"):
        raise ProbeStopped("hosted_check_requires_first_actions_attempt")
    args.output = args.output.resolve()
    root = (ROOT / "reports/phase5/live-validation").resolve()
    if args.output != root:
        raise ProbeStopped("unexpected_output_directory")
    os.environ.update(settings())
    sys.path[:0] = [str(ROOT / "server"), str(ROOT / "server/rag")]
    install_guards()
    logging.disable(logging.CRITICAL)
    retest = False
    if hosted and os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch":
        inputs = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))["inputs"]
        retest = inputs.get("check") == "phase5-focused" and inputs.get("baseline_approval") == RETEST_APPROVAL
    if retest:
        parent = subprocess.check_output(["git", "rev-parse", "HEAD^"], cwd=ROOT, text=True).strip()
        if parent != RETEST_COMMIT:
            raise ProbeStopped("unexpected_retest_candidate")
        ledger = Ledger(args.output / "source-year-retest-ledger.json", approval=RETEST_APPROVAL,
                        checks=("groq_hosted",), limits={"completions": 2, "groq": 2, "gemini": 0,
                                                       "embedding": 1, "index_query": 1, "rerank": 1})
    else:
        ledger = Ledger(args.output / "budget-ledger.json")
    candidate = RETEST_COMMIT if retest else APPLICATION_COMMIT
    fingerprint_value = fingerprint(candidate)
    ledger.begin(args.check, fingerprint_value)
    result = None
    try:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            provider = "gemini" if args.check == "gemini_fixed" else "groq"
            if hosted:
                key = os.getenv("GROQ_API_KEY")
            else:
                from dotenv import dotenv_values
                key = dotenv_values(ROOT / "server/rag/.env.phase4.local").get(provider.upper() + "_API_KEY")
            remove = ("GEMINI_API_KEY", "GROQ_API_KEY") + (() if hosted else ("PINECONE_API_KEY", "PINECONE_INDEX_HOST"))
            for name in remove:
                os.environ.pop(name, None)
            if not key:
                raise ProbeStopped("missing_private_test_key")
            if hosted:
                from phase5_probe_hosted import run_hosted
                result = run_hosted(ledger, key)
            else:
                result = run_fixed(args.check, ledger, key)
    except Exception as exc:
        result = {"check": args.check, "passed": False, "reason": type(exc).__name__}
    if retest and re.search(r"\b2026\b", result.get("raw_public_answer", "")):
        result.update(passed=False, reason="unverified_source_year_in_answer")
    ledger.finish(args.check, result["passed"], result["reason"])
    result["application_commit"] = candidate
    result["configuration_fingerprint"] = fingerprint_value
    result["runner_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    result["limits_sha256"] = hashlib.sha256(Path(__file__).with_name("phase5_probe_limits.py").read_bytes()).hexdigest()
    result["completion_attempts"] = [a for a in ledger.data["attempts"] if a["check"] == args.check]
    name = "source-year-retest.json" if retest else args.check + ".json"
    (args.output / name).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"check": args.check, "passed": result["passed"], "reason": result["reason"],
                      "completion_attempts_used": len(ledger.data["attempts"]), "output": str(args.output)}))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
