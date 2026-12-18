"""Controlled Node 19 benchmark. Run outside pytest against either checkout."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import math
import os
import resource
from pathlib import Path
import sys
from threading import Lock
import time
from types import SimpleNamespace

import httpx


CASES = (
    ("public", "What is IE406?", 1),
    ("follow_up", "What about its grading?", 1),
    ("gujarati", "IE406 ની ગ્રેડિંગ નીતિ શું છે?", 1),
    ("hindi", "IE406 की ग्रेडिंग नीति क्या है?", 1),
    ("mixed", "IE406 grading શું છે for Autumn 2026–27?", 1),
    ("comparison", "Compare IE406 with IT582, except the lab policies", 2),
    ("complete_list", "List all IE406 requirements for Autumn 2026–27", 2),
    ("academic_year", "Who teaches IE406 in Autumn 2026–27?", 2),
)


def percentile(items, p):
    ordered = sorted(items)
    return round(ordered[max(0, math.ceil(p * len(ordered)) - 1)], 3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worktree", type=Path, required=True)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--levels", default="1,5,10,25,50,100")
    parser.add_argument("--warm-cache", action="store_true")
    args = parser.parse_args()
    root = args.worktree.resolve()
    sys.path[:0] = [str(root / "server/rag"), str(root / "server")]
    os.environ.update({
        "EMBEDDING_PROVIDER": "pinecone",
        "GROQ_API_KEY": "mock-only",
        "GEMINI_API_KEY": "",
        "GROQ_API_KEYS": "",
        "GEMINI_API_KEYS": "",
        "AURA_UNIFIED_PLANNER": "false",
        "AURA_TOKENIZE_ENABLED": "false",
        "AURA_RAG_QUALITY_GUARDS": "true",
        "LLM_GROQ_CALLS_PER_MINUTE": "0",
        "REDIS_URL": "",
        "LLM_PROVIDER_ORDER": "groq",
    })
    os.environ.pop("AURA_MODEL_PROFILES", None)
    logging.disable(logging.CRITICAL)
    import dotenv
    dotenv.load_dotenv = lambda *args, **kwargs: False

    from pipeline import inference_router as routing
    from pipeline import model_call_budget as budget
    from pipeline.retrieval import retriever as retrieval
    from pipeline.retrieval.context_builder import ContextBuilder
    from pipeline.generation.answer_generator import AnswerGenerator
    from pipeline.memory.response_cache import ResponseCache

    lock = Lock()
    counts = {}

    def count(name, value=1):
        with lock:
            counts[name] = counts.get(name, 0) + value

    def transport(request):
        count("attempts")
        payload = json.loads(request.content)
        # Fixed, reproducible approximation of usage for these synthetic wire
        # messages. It never represents measured live provider token usage.
        tokens = sum(math.ceil(len(message["content"].encode()) / 4) for message in payload["messages"])
        count("input_estimated", tokens)
        count("output_estimated", 12)
        time.sleep(0.006)
        return httpx.Response(200, json={
            "id": "mock", "object": "chat.completion", "created": 0, "model": "mock",
            "choices": [{"index": 0, "message": {"role": "assistant",
                         "content": "The IE406 policy lists coursework [1]."}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": tokens, "completion_tokens": 12, "total_tokens": tokens + 12},
        })

    def embed(inputs, input_type):
        count("embeddings")
        time.sleep(0.006)
        return [[1.0]]

    doc = {
        "authorization": ["public"], "title": "Course policy", "rule_year": "2026–27",
        "relative_path": "academic/ie406.md", "start_line": 10, "end_line": 16,
        "text": "Autumn 2026–27 IE406 coursework is required. Laboratory policy is excluded. " * 10,
    }

    def vector(**kwargs):
        assert kwargs["filter"] == {"authorization": {"$in": ["public"]}}
        time.sleep(0.006)
        return {"matches": [{"id": "course", "metadata": doc, "score": 0.95}]}

    def lexical(**kwargs):
        assert kwargs["allowed_roles"] == ["public"]
        time.sleep(0.006)
        return [{"id": "course", "metadata": doc, "score": 0.95}]

    retrieval.embed_texts = embed
    routing.InferenceRouter._http["groq"] = httpx.Client(transport=httpx.MockTransport(transport))
    retriever = object.__new__(retrieval.Retriever)
    retriever.model = None
    retriever.bm25 = SimpleNamespace(retrieve=lexical)
    retriever.index = SimpleNamespace(query=vector)
    builder = ContextBuilder()
    generator = AnswerGenerator()
    filter_value = {"authorization": {"$in": ["public"]}}

    cache = ResponseCache()

    class MockRedis:
        def __init__(self):
            self.values = {}

        def get(self, key):
            time.sleep(.0008)
            return self.values.get(key)

        def set(self, key, value, **_):
            self.values[key] = value

    if args.warm_cache:
        cache._r = MockRedis()

    def request(index, queued_at=None, *, populate=False):
        name, query, searches = CASES[index % len(CASES)]
        started = time.monotonic()
        admission_ms = (started - queued_at) * 1000 if queued_at is not None else 0.0
        with budget.model_call_budget(3):
            cached = cache.get(query) if args.warm_cache and not populate else None
            if cached:
                count("cache_hits")
                return (time.monotonic() - started) * 1000, name, True, admission_ms
            for _ in range(searches):
                hits = retriever._retrieve(query, 5, filter_value, ["public"])
            assert len(hits) == 1 and hits[0]["id"] == "course"
            packed = builder.build(hits + hits if searches == 2 else hits)
            assert packed["sources"][0]["path"] == "academic/ie406.md"
            assert "2026–27" in packed["context"] and "is excluded" in packed["context"]
            count("logical_calls")
            history = ([{"role": "user", "content": "Tell me about IE406."},
                        {"role": "assistant", "content": "IE406 is a course."}]
                       if name == "follow_up" else None)
            answer = generator.generate(query, packed["context"], None, history=history)
            valid = "coursework" in answer and "[Sources: 1]" in answer
            if populate and valid:
                cache.set(query, {"answer": answer, "sources": packed["sources"]})
        return (time.monotonic() - started) * 1000, name, valid, admission_ms

    if args.warm_cache:
        # Contextual turns remain ineligible for shared reuse.
        for i, (category, _, _) in enumerate(CASES):
            if category != "follow_up":
                request(i, populate=True)
    else:
        request(0)
    for concurrency in (int(level) for level in args.levels.split(",")):
        counts.clear()
        started = time.monotonic()
        cpu_start = time.process_time()
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = [pool.submit(request, index, time.monotonic()) for index in range(args.requests)]
            outcomes = [future.result() for future in futures]
        duration = time.monotonic() - started
        latency = [elapsed for elapsed, _, _, _ in outcomes]
        good = [elapsed for elapsed, _, valid, _ in outcomes if valid]
        row = {
            "concurrency": concurrency, "requests": len(outcomes), "valid": len(good),
            "p50_ms": percentile(latency, .5), "p95_ms": percentile(latency, .95),
            "p99_ms": percentile(latency, .99),
            "valid_responses_per_second": round(len(good) / duration, 2),
            "cpu_seconds": round(time.process_time() - cpu_start, 3),
            "max_rss_native_units": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "workload_queue_p95_ms": percentile([queued for _, _, _, queued in outcomes], .95),
            "validated_completion_p95_ms": percentile(good, .95) if good else None,
            "by_category_max_ms": {
                name: round(max(ms for ms, category, _, _ in outcomes if category == name), 3)
                for name in {category for _, category, _, _ in outcomes}
            },
            **{f"{name}_per_request": round(value / len(outcomes), 3) for name, value in counts.items()},
        }
        print(json.dumps(row, sort_keys=True), flush=True)

    routing.InferenceRouter._http["groq"].close()


if __name__ == "__main__":
    main()
