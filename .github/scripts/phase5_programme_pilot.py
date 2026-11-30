"""Run the frozen public programme pilot on the application checkout."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

from phase5_filter_diagnostic import CASES, compare
from pipeline.retrieval.artifacts import require_bundle
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
from launch_evidence import capture_turn, source_records
from launch_pacing import ProviderPacer

HERE = Path(__file__).resolve().parent
FIXTURE = json.loads((HERE / "phase5_programme_cases.json").read_text())
REFERENCE = json.loads((HERE / "phase5_programme_reference.json").read_text())
OUT = Path("programme-results.json")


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
    from rag import AURA
    app = AURA()
    cases = {case["id"]: case for case in FIXTURE["cases"]}
    if phase == "known":
        schedule = [(cases[name], repeat) for repeat in range(3) for name in ("ras-followup", "ict-backlog")]
    else:
        schedule = [(c, 0) for c in cases.values() if c["split"] != "diagnostic"]
    pacer = ProviderPacer(tokens_per_minute=7500, max_request_tokens=9000, batch_tokens=500000)
    answers = {}
    if offset and phase == "holdout" and any(c.get("previous") for c, _ in schedule[offset:offset + limit]):
        previous_file = Path("prior/programme-results.json")
        if previous_file.exists():
            prior = json.loads(previous_file.read_text())
            assert prior["sha"] == report["sha"] and prior["phase"] == phase
            answers.update({row["case"]: row for row in prior["rows"] if row.get("scored")})
    for case, repeat in schedule[offset:offset + limit]:
        history = REFERENCE["history"] if case.get("history_from") else []
        summary = ""
        if case.get("previous"):
            previous = answers[case["previous"]]
            history = [{"role": "user", "content": cases[case["previous"]]["question"]},
                       {"role": "assistant", "content": previous["answer"]}]
            summary = previous["summary"]
        start = time.monotonic()
        with capture_turn(pacer) as evidence:
            result = app.ask(case["question"], history=deepcopy(history), summary=summary,
                             identity={"role": "guest", "erp_id": f"eval-{case.get('previous', case['id'])}-{repeat}"})
        calls = evidence["provider_calls"]
        row = {"case": case["id"], "repeat": repeat, "answer": result.get("answer"),
               "sources": source_records(result.get("sources") or []), "summary": result.get("summary") or summary,
               "elapsed_seconds": round(time.monotonic()-start, 2), "calls": calls,
               "generation": evidence["generation_contexts"],
               "chunk_ids": [c["included_chunk_ids"] for c in evidence["retrieval_contexts"]]}
        row["scored"] = bool(row["answer"] and result.get("status") != "failed" and
                             all(call.get("status") == 200 for call in calls))
        report["rows"].append(row)
        save(report)
        assert row["scored"], f"Unscored provider attempt for {case['id']}"
        answers[case["id"]] = row
        print("Completed", case["id"], repeat, flush=True)


if __name__ == "__main__":
    phase, arm = sys.argv[1:3]
    assert phase in {"trace", "known", "holdout"} and arm in {"baseline", "candidate"}
    report = {"phase": phase, "arm": arm, "sha": os.environ["APP_SHA"], "vector_count": check_bundle(), "rows": []}
    if phase == "trace":
        trace(report, arm)
    else:
        run_chat(report, phase, int(os.environ.get("OFFSET", 0)), int(os.environ.get("LIMIT", 17)))
