"""Replay known situational searches offline. Expected sources and passages are only used for scoring.

This is a regression check: the rules in policy_situations.py were written with these same questions,
so a full score says that nothing broke, not how AURA does on a new wording. To measure that, let someone
who has not read the rules write questions in the same columns, and run them with
--questions their.csv, best with --live, which uses the real search and models.
"""
import argparse
import csv
import os
import re
import sys
from types import SimpleNamespace

from check_folder_retrieval import (
    ROOT, BM25Retriever, ContextBuilder, ContextThreadPoolExecutor, EntityRetriever,
    artifact_dir, normalized, require_bundle, retrieve_planned,
)
from pipeline.source_paths import current_source_path
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline


def check_live(rows):
    """Use raw questions only. Print answers for human review against each decision check."""
    from pipeline.aura_chat_graph import AuraChatGraph

    graph = AuraChatGraph()
    failures = 0
    for case in rows:
        result = graph.chat(case["question"])
        paths = [current_source_path(s.get("path") or "") for s in result.get("sources", [])]
        print(case["question"], result.get("answer"), paths, case["decision_check"], sep="\n")
        failures += case["document"] not in paths
    print(f"{len(rows) - failures}/{len(rows)} expected sources cited. Review decisions separately.")
    return bool(failures)


def run(live=False, questions=ROOT / "server/rag/eval/situation_questions.csv"):
    with open(questions, encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    if live:
        return check_live(rows)

    require_bundle()
    path = artifact_dir() / "metadata.json"
    lexical = BM25Retriever(path)
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = SimpleNamespace(bm25=lexical, index=None)
    pipeline.entity_retriever = EntityRetriever(path, chunks=lexical.chunks)
    pipeline.builder = ContextBuilder()
    pipeline.chunk_by_coordinate = {}
    failures = 0
    with ContextThreadPoolExecutor(max_workers=2) as pipeline._multi_pool:
        pipeline.executor = pipeline._multi_pool
        for case in rows:
            # Blank searches exercise the raw wording with no topic or folder hints.
            searches = case["searches"].split("|") if case["searches"] else [case["question"]]
            queries = [{"query": q, "folders": [], "entities": {}} for q in searches]
            plan = {"sub_queries": queries, "original_query": case["question"]}
            if not case["searches"]:
                plan["guidance"] = "procedure"
            result = retrieve_planned(pipeline, plan)
            # Only count evidence that survived context truncation.
            docs = re.findall(r"<doc\b[^>]*>(.*?)</doc>", result["context"], re.S)
            text = normalized(" ".join(
                body for hit, body in zip(result["chunks"], docs, strict=True)
                if current_source_path(hit["metadata"]["relative_path"]) == case["document"]
            ))
            missing = [term for term in case["evidence"].split("|") if normalized(term) not in text]
            if missing:
                print(case["question"], missing, flush=True)
                failures += 1
    print(f"{len(rows) - failures}/{len(rows)} known situations still covered")
    return bool(failures)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true", help="Use configured model providers and print cited answers")
    parser.add_argument("--questions", default=ROOT / "server/rag/eval/situation_questions.csv",
                        help="Another file with the same columns")
    args = parser.parse_args()
    os.environ["AURA_UNIFIED_PLANNER"] = "true"
    if not args.live:
        os.environ.update(RERANKER_MODE="off", AURA_RAG_QUALITY_GUARDS="true",
                          AURA_MULTI_QUERY_ENABLED="false", AURA_MMR_ENABLED="false", AURA_COMPRESSION_ENABLED="false")
    sys.exit(run(args.live, args.questions))
