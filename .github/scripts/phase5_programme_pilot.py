"""Run the frozen public programme pilot on the application checkout."""
from collections import defaultdict, deque
from contextlib import ExitStack
from copy import deepcopy
from functools import wraps
import json
import os
from pathlib import Path
import sys
from threading import Lock, local
import time
from unittest.mock import patch

from phase5_filter_diagnostic import CASES, compare
from pipeline.model_call_budget import _budget
from pipeline.retrieval.artifacts import require_bundle
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
from launch_evidence import capture_turn, source_records
from launch_pacing import ProviderPacer

HERE = Path(__file__).resolve().parent
FIXTURE = json.loads((HERE / "phase5_programme_cases.json").read_text())
REFERENCE = json.loads((HERE / "phase5_programme_reference.json").read_text())
OUT = Path("programme-results.json")


class GroqModelPacer(ProviderPacer):
    """Apply the release evaluator's per-model windows and reported usage."""

    def __init__(self):
        super().__init__(tokens_per_minute=7500, batch_tokens=500000, sleep=self.wait_for_quota)
        self.events_by_model = defaultdict(deque)
        self.model_lock = Lock()
        self.pending = local()
        self.paused_seconds = 0.0

    def wait_for_quota(self, seconds):
        # The synthetic harness throttles calls. Exclude its wait from the
        # app's deadline while retaining the app's budget for actual work.
        budget = _budget.get()
        if budget is not None:
            with budget.lock:
                budget.deadline += seconds
        start = time.monotonic()
        time.sleep(seconds)
        self.paused_seconds += time.monotonic() - start

    def before_call(self, kwargs):
        extra = kwargs.get("extra_body") or {}
        utility = extra.get("aura_tier") == "utility"
        model = os.environ["GROQ_UTILITY_MODEL" if utility else "GROQ_MODEL"]
        with self.model_lock:
            self.events = self.events_by_model[model]
            self.max_request_tokens = 7500 if utility else 9000
            estimate = super().before_call(kwargs)
            self.pending.entry = (self.events, self.events[-1])
            return estimate

    def wrap(self, create):
        @wraps(create)
        def record(client, **kwargs):
            try:
                completion = create(client, **kwargs)
            finally:
                entry = getattr(self.pending, "entry", None)
                self.pending.entry = None
            actual = getattr(getattr(completion, "usage", None), "total_tokens", None)
            if entry and isinstance(actual, int) and actual > 0:
                events, event = entry
                with self.model_lock:
                    if event in events:
                        events[events.index(event)] = (event[0], actual)
            return completion
        return record


def save(report):
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


def check_bundle():
    from pinecone import Pinecone
    manifest = require_bundle()
    assert manifest["corpus_version"] == "1" and manifest["chunk_count"] == 27638
    index = Pinecone(api_key=os.environ["PINECONE_API_KEY"]).Index(host=os.environ["PINECONE_INDEX_HOST"])
    namespace = os.getenv("PINECONE_NAMESPACE", "")
    stats = index.describe_index_stats()
    counts = {key: value.vector_count for key, value in stats.namespaces.items()}
    assert counts.get(namespace, counts.get("__default__") if not namespace else None) == manifest["chunk_count"]
    records = index.fetch(ids=list(CASES[0][2]), namespace=namespace).vectors
    for chunk_id in CASES[0][2]:
        md = records[chunk_id].metadata
        assert str(md["corpus_version"]) == "1" and "public" in md["authorization"]
    return manifest["chunk_count"]


def trace(report, arm):
    pipeline = RetrievalPipeline()
    for case in CASES:
        frozen = REFERENCE["expected"][case[0]]
        with patch.object(pipeline.planner, "plan", return_value=deepcopy(frozen["plan"])):
            row = compare(pipeline, case, baseline_only=True)["arms"]["baseline"]
        row["case"] = case[0]
        row["expected_context"] = frozen[arm]
        report["rows"].append(row)
        save(report)
        assert row["context_sha256"] == frozen[arm], f"{case[0]}: context differs from reference"


def run_chat(report, phase, offset, limit):
    from pipeline.inference_router import _Completions
    from pipeline.retrieval.bm25_retriever import BM25Retriever
    from pipeline.retrieval.pinecone_client import PineconeIndexAdapter
    from pipeline.retrieval.query_planner import QueryPlanner
    from pipeline.retrieval.reranker import Reranker
    from rag import AURA
    app = AURA()
    cases = {case["id"]: case for case in FIXTURE["cases"]}
    if phase == "known":
        schedule = [(cases[name], repeat) for repeat in range(3) for name in ("ras-followup", "ict-backlog")]
    elif phase == "scope":
        schedule = [(cases["ict-foundation-credits"], repeat) for repeat in range(3)]
        schedule.extend((cases[name], 0) for name in (
            "ict-foundation-paraphrase", "ras-standalone", "evd-exploration", "nonexistent-module",
        ))
    elif phase == "date":
        schedule = [(cases["naac-grade"], repeat) for repeat in range(3)]
        schedule.extend((cases[name], 0) for name in (
            "naac-year", "calendar-jubilee", "ict-foundation-credits", "nonexistent-module",
        ))
    else:
        schedule = [(c, 0) for c in cases.values() if c["split"] != "diagnostic"]
    pacer = GroqModelPacer()
    create = pacer.wrap(_Completions.create)
    answers = {}
    if offset and phase == "holdout" and any(c.get("previous") for c, _ in schedule[offset:offset + limit]):
        previous_file = Path("prior/programme-results.json")
        if previous_file.exists():
            prior = json.loads(previous_file.read_text())
            assert prior["sha"] == report["sha"] and prior["phase"] == phase
            answers.update({row["case"]: row for row in prior["rows"] if row.get("scored")})
    for position, (case, repeat) in enumerate(schedule[offset:offset + limit]):
        if position:
            # Keep quota waits outside the application's 45-second deadline.
            time.sleep(61)
        history = REFERENCE["history"] if case.get("history_from") else []
        summary = ""
        if case.get("previous"):
            previous = answers[case["previous"]]
            history = [{"role": "user", "content": cases[case["previous"]]["question"]},
                       {"role": "assistant", "content": previous["answer"]}]
            summary = previous["summary"]
        start = time.monotonic()
        prior_pause = pacer.paused_seconds
        trace_rows = []

        def observe(cls, name):
            original = getattr(cls, name)

            @wraps(original)
            def call(obj, *args, **kwargs):
                value = original(obj, *args, **kwargs)
                if cls is QueryPlanner:
                    trace_rows.append({"stage": name, "plan": deepcopy(value)})
                    return value
                hits = value.get("matches", []) if isinstance(value, dict) else value
                ec_hits = [
                    (i, item.get("id")) for i, item in enumerate(hits, 1)
                    if "mtech_ec_program" in str(item.get("metadata", {}).get("relative_path", ""))
                ]
                trace_rows.append({"stage": f"{cls.__name__}.{name}", "count": len(hits),
                                   "filter": kwargs.get("filter") or kwargs.get("metadata_filter"), "ec": ec_hits})
                return value
            return patch.object(cls, name, call)

        with ExitStack() as stack:
            stack.enter_context(patch.object(_Completions, "create", create))
            for cls, name in [(BM25Retriever, "retrieve"), (PineconeIndexAdapter, "query"),
                              (QueryPlanner, "plan"), (Reranker, "rerank")]:
                stack.enter_context(observe(cls, name))
            evidence = stack.enter_context(capture_turn(pacer))
            result = app.ask(case["question"], history=deepcopy(history), summary=summary,
                             identity={"role": "guest", "erp_id": f"eval-{case.get('previous', case['id'])}-{repeat}"})
        calls = evidence["provider_calls"]
        pacing_seconds = pacer.paused_seconds - prior_pause
        row = {"case": case["id"], "repeat": repeat, "answer": result.get("answer"),
               "sources": source_records(result.get("sources") or []), "summary": result.get("summary") or summary,
               "elapsed_seconds": round(time.monotonic() - start - pacing_seconds, 2),
               "evaluation_pacing_seconds": round(pacing_seconds, 2), "calls": calls,
               "generation": evidence["generation_contexts"],
               "trace": trace_rows,
               "chunk_ids": [c["included_chunk_ids"] for c in evidence["retrieval_contexts"]]}
        row["application_error"] = result.get("status") == "failed" or not row["answer"]
        row["scored"] = all(call.get("status") == 200 for call in calls)
        report["rows"].append(row)
        save(report)
        assert row["scored"], f"Unscored provider attempt for {case['id']}"
        if row["application_error"] and phase in {"known", "scope", "date"}:
            raise AssertionError(f"Application failed on known case {case['id']}")
        answers[case["id"]] = row
        print("Completed", case["id"], repeat, flush=True)


if __name__ == "__main__":
    phase, arm = sys.argv[1:3]
    assert phase in {"trace", "known", "holdout", "scope", "date"} and arm in {"baseline", "candidate"}
    report = {"phase": phase, "arm": arm, "sha": os.environ["APP_SHA"], "vector_count": check_bundle(), "rows": []}
    if phase == "trace":
        trace(report, arm)
    else:
        run_chat(report, phase, int(os.environ.get("OFFSET", 0)), int(os.environ.get("LIMIT", 17)))
