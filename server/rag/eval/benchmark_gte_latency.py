"""Paired public-only GTE latency check. Run from server/rag with PYTHONPATH=..:."""
import argparse
import csv
import json
import math
import statistics
import time
from pathlib import Path

from pipeline.retrieval.artifacts import artifact_dir
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.lambda_reranker import _score_documents, excerpts
from pipeline.retrieval.topic_query import lexical_candidates


def cases(bm25):
    seen = set()
    for filename in ("folder_questions.csv", "subfolder_questions.csv"):
        with Path(__file__).with_name(filename).open(encoding="utf-8-sig") as source:
            for row in csv.DictReader(source):
                query = row["question"]
                if row["role"] != "public" or query in seen:
                    continue
                seen.add(query)
                hits = lexical_candidates(
                    bm25, query, allowed_roles=["public"],
                    metadata_filter={"authorization": {"$in": ["public"]}},
                )
                if len(hits) == 20 and all(
                    "public" in (h["metadata"].get("authorization") or []) for h in hits
                ):
                    yield query, excerpts(query, hits)


def compare(pairs, limit):
    times = {"single": [], "parallel": []}
    errors = dict.fromkeys(times, 0)
    mismatches = completed = 0
    for i, (query, docs) in enumerate(pairs):
        if i >= limit:
            break
        results = []
        for name in (("single", "parallel") if i % 2 == 0 else ("parallel", "single")):
            start = time.monotonic()
            try:
                results.append(_score_documents(query, docs, parallel=name == "parallel"))
            except Exception as exc:
                errors[name] += 1
                print(name, type(exc).__name__, flush=True)
            else:
                times[name].append(time.monotonic() - start)
        if len(results) == 2:
            completed += 1
            mismatches += results[0] != results[1]
    summary = {"paired": completed, "score_mismatches": mismatches}
    for name, values in times.items():
        summary[name] = {
            "errors": errors[name], "completed": len(values),
            "within_8s": sum(t <= 8 for t in values),
            "median_s": statistics.median(values) if values else None,
            "p95_s": sorted(values)[math.ceil(.95 * len(values)) - 1] if values else None,
        }
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Calls the configured Lambda 3 times per public question")
    parser.add_argument("--questions", type=int, default=20)
    parser.add_argument("--live", action="store_true", required=True)
    args = parser.parse_args()
    if args.questions < 1:
        parser.error("--questions must be positive")
    report = compare(cases(BM25Retriever(artifact_dir() / "metadata.json")), args.questions)
    print(json.dumps(report, indent=2))
    if report["paired"] != args.questions or report["score_mismatches"]:
        raise SystemExit(1)
