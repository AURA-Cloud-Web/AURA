"""Compare evidence recall, ordering and grounded generation for public questions."""
import argparse
from collections import defaultdict, deque
from contextlib import ExitStack
from functools import wraps
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / name) for name in ("server", "server/rag", "server/rag/eval")]

from launch_baseline import save_report
from launch_evidence import capture_turn, source_records
from launch_pacing import ProviderPacer
from pipeline.retrieval.artifacts import artifact_dir, require_bundle
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.pinecone_client import PineconeIndexAdapter
from pipeline.retrieval.reranker import Reranker
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline

PUBLIC_FILTER = {"authorization": {"$in": ["public"]}}
FIXTURE = Path(__file__).with_name("phase5_diagnostic_cases.json")


class ModelPacer(ProviderPacer):
    """Use the same per-model minute windows as the saved hosted evaluations."""

    def __init__(self):
        super().__init__(tokens_per_minute=7500, batch_tokens=400000)
        self.windows = defaultdict(deque)
        self.window_lock = threading.Lock()
        self.pending = threading.local()

    def before_call(self, kwargs):
        tier = (kwargs.get("extra_body") or {}).get("aura_tier")
        model = os.environ["GROQ_UTILITY_MODEL" if tier == "utility" else "GROQ_MODEL"]
        with self.window_lock:
            self.events = self.windows[model]
            estimate = super().before_call(kwargs)
            self.pending.event = (self.events, self.events[-1])
            return estimate

    def charge(self, usage):
        pending = getattr(self.pending, "event", None)
        self.pending.event = None
        actual = getattr(usage, "total_tokens", None)
        if pending is not None and isinstance(actual, int) and actual > 0:
            window, event = pending
            with self.window_lock:
                if event in window:
                    window[window.index(event)] = (event[0], actual)


def charge_usage(pacer, create):
    @wraps(create)
    def record(client, **kwargs):
        try:
            completion = create(client, **kwargs)
        except Exception:
            pacer.charge(None)
            raise
        pacer.charge(getattr(completion, "usage", None))
        return completion

    return record


def words(value):
    return " ".join(re.findall(r"\w+", value.casefold()))


def marker_hits(text, case):
    normalized = words(text)
    return [marker for marker in case["markers"] if words(marker) in normalized]


def source_excerpt(case):
    lines = (ROOT / case["document"]).read_text(encoding="utf-8").splitlines()
    frontmatter = "\n".join(lines).split("---", 2)[1]
    assert re.search(r'^authorization:\s*\["public"\]', frontmatter, re.M), case["id"]
    text = "\n".join(lines[case["start_line"] - 1:case["end_line"]])
    assert marker_hits(text, case) == case["markers"], (case["id"], text)
    title = re.search(r'^title:\s*(.+)$', frontmatter, re.M)
    url = re.search(r'^url:\s*(.+)$', frontmatter, re.M)
    return {
        "text": text, "relative_path": case["document"],
        "title": title[1].strip('"') if title else Path(case["document"]).stem,
        "url": url[1].strip('"') if url else "",
        "start_line": case["start_line"], "end_line": case["end_line"],
        "authorization": ["public"],
    }


def ranked_ids(values):
    return [hit["id"] for hit in values]


def evidence_ranks(traces, chunks, case):
    return [
        {
            "count": len(ids),
            "ranks": [
                [rank, chunk_id, marker_hits(chunks[chunk_id]["text"], case)]
                for rank, chunk_id in enumerate(ids, 1)
                if chunk_id in chunks and chunks[chunk_id]["relative_path"] == case["document"]
            ],
        }
        for ids in traces
    ]


def measure_local(case, excerpt, bm25, chunks):
    indexed = [
        c for c in bm25.chunks if c["relative_path"] == case["document"]
        and "public" in c["authorization"]
    ]
    hits = bm25.retrieve(case["question"], top_k=20, metadata_filter=PUBLIC_FILTER, allowed_roles=["public"])
    return {
        "case": case,
        "source_excerpt": excerpt["text"],
        "public_document_chunks": len(indexed),
        "indexed_markers": sorted(set().union(*(marker_hits(c["text"], case) for c in indexed))),
        "literal_query_bm25": evidence_ranks([ranked_ids(hits)], chunks, case),
    }


def compare_hosted(case, excerpt, aura, pacer, chunks):
    from pipeline.generation.answer_generator import AnswerGenerator, filter_sources_by_citations
    from pipeline.retrieval.planned_retrieval import hosted_rerank

    # Legacy-only instrumentation lives in this process and is restored per turn.
    lexical_calls, dense_calls, rerank_calls, search_calls = [], [], [], []
    lock = threading.Lock()
    lexical, dense = BM25Retriever.retrieve, PineconeIndexAdapter.query
    rank, search = Reranker.rerank, RetrievalPipeline._search_context

    def observe_lexical(self, *args, **kwargs):
        result = lexical(self, *args, **kwargs)
        with lock:
            lexical_calls.append(ranked_ids(result))
        return result

    def observe_dense(self, *args, **kwargs):
        result = dense(self, *args, **kwargs)
        with lock:
            dense_calls.append(ranked_ids(result.get("matches", [])))
        return result

    def observe_rank(self, query, results, *args, **kwargs):
        candidates = [dict(row) for row in results]
        result = rank(self, query, results, *args, **kwargs)
        with lock:
            rerank_calls.append((query, candidates, ranked_ids(result)))
        return result

    def observe_search(self, *args, **kwargs):
        result = search(self, *args, **kwargs)
        with lock:
            search_calls.append(result.get("search"))
        return result

    with ExitStack() as stack:
        for cls, attr, fn in [
            (BM25Retriever, "retrieve", observe_lexical), (PineconeIndexAdapter, "query", observe_dense),
            (Reranker, "rerank", observe_rank), (RetrievalPipeline, "_search_context", observe_search),
        ]:
            stack.enter_context(patch.object(cls, attr, fn))
        normal_evidence = stack.enter_context(capture_turn(pacer))
        normal = aura.ask(case["question"], history=[], identity={"role": "guest", "erp_id": case["id"]})

    observed = normal_evidence["generation_contexts"]
    generated = "\n".join(entry["context"] for entry in observed)
    final_ids = [cid for context in normal_evidence["retrieval_contexts"] for cid in context["included_chunk_ids"]]
    result = {
        "normal_answer": normal.get("answer"),
        "normal_status": normal.get("status"),
        "normal_sources": source_records(normal.get("sources") or []),
        "normal_provider_calls": normal_evidence["provider_calls"],
        "actual_bm25": evidence_ranks(lexical_calls, chunks, case),
        "actual_dense": evidence_ranks(dense_calls, chunks, case),
        "normal_context_markers": marker_hits(generated, case),
        "normal_final_ids": final_ids,
    }
    if len(search_calls) == 1 and search_calls[0] and rerank_calls:
        state = search_calls[0]
        rank_query, pool, baseline_order = rerank_calls[-1]
        allowed = {row["id"] for row in state["relevant"]}
        result["same_pool"] = evidence_ranks([ranked_ids(pool)], chunks, case)[0]
        result["off_order"] = evidence_ranks([baseline_order], chunks, case)[0]
        # Keep the original eligibility floor and any explicit preferred section.
        # Only the ordering of the same candidates changes in the comparison.
        try:
            alternative = [row for row in hosted_rerank(rank_query, pool) if row["id"] in allowed]
            original_front = state["relevant"][0]["id"]
            baseline_front = next(cid for cid in baseline_order if cid in allowed)
            if original_front != baseline_front:
                alternative.sort(key=lambda row: row["id"] != original_front)
            comparison = aura.chatbot.pipeline._assemble_context({**state, "relevant": alternative})
            result["on_order"] = evidence_ranks([ranked_ids(alternative)], chunks, case)[0]
            result["on_context_markers"] = marker_hits(comparison["context"], case)
        except Exception as exc:
            result["rerank_error"] = type(exc).__name__

    if any(call.get("status") == 429 for call in result["normal_provider_calls"]):
        result["stop"] = "provider_rate_limit"
        return result

    oracle = ContextBuilder().build([{"id": "verified-excerpt", "metadata": excerpt}])
    assert marker_hits(oracle["context"], case) == case["markers"], case["id"]
    time.sleep(65)
    oracle_question = observed[0]["query"] if len(observed) == 1 else case["question"]
    with capture_turn(pacer) as evidence:
        answer = AnswerGenerator().generate(query=oracle_question, context=oracle["context"], plan={})
    result["oracle_answer"] = str(answer)
    result["oracle_sources"] = source_records(
        filter_sources_by_citations(oracle["sources"], oracle["citation_map"], answer, strict=True)
    )
    result["oracle_provider_calls"] = evidence["provider_calls"]
    if any(call.get("status") == 429 for call in evidence["provider_calls"]):
        result["stop"] = "provider_rate_limit"
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--hosted", action="store_true")
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--count", type=int, default=16)
    args = parser.parse_args()
    cases = json.loads(FIXTURE.read_text(encoding="utf-8-sig"))
    assert len(cases) == len({case["id"] for case in cases}) == 16
    assert 0 <= args.start < 16 and 1 <= args.count <= 16 - args.start
    assert not args.hosted or (os.getenv("GITHUB_ACTIONS") == "true" and
                               os.getenv("PIPELINE_DIAGNOSTIC_APPROVAL") == "PHASE5_DIAGNOSTIC_16")
    excerpts = {case["id"]: source_excerpt(case) for case in cases}
    manifest = require_bundle()
    if args.hosted:
        from rag import AURA

        aura = AURA()
        bm25 = aura.chatbot.pipeline.retriever.bm25
    else:
        bm25 = BM25Retriever(str(artifact_dir() / "metadata.json"))
    chunks = {c["chunk_id"]: c for c in bm25.chunks}
    pacer = ModelPacer()
    report = {"corpus_version": manifest["corpus_version"], "cases": [], "hosted": args.hosted,
              "implementation": os.getenv("GITHUB_SHA", "offline")}
    save_report(args.output, report)
    with ExitStack() as stack:
        if args.hosted:
            from pipeline.inference_router import _Completions

            stack.enter_context(patch.object(_Completions, "create", charge_usage(pacer, _Completions.create)))
        for index, case in enumerate(cases[args.start:args.start + args.count]):
            if index and args.hosted:
                time.sleep(65)
            excerpt = excerpts[case["id"]]
            row = measure_local(case, excerpt, bm25, chunks)
            if args.hosted:
                row.update(compare_hosted(case, excerpt, aura, pacer, chunks))
            report["cases"].append(row)
            save_report(args.output, report)
            print(f"{args.start + index + 1}/16 {case['id']}", flush=True)
            if row.get("stop"):
                return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
