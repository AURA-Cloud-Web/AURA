"""Paired retrieval-only replay of already evaluated public questions."""
from contextlib import ExitStack
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import time
from unittest.mock import patch

from institution_resolver import get_institution_resolver
from pipeline.retrieval.artifacts import require_bundle
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline


RAS = ("69a06072-bdcb-582f-b436-bc4291c9f5c3", "ef785722-1ccf-53d4-b591-1f026c452057")
CASES = [
    ("ras-followup", "What minimum CPI is needed for the RAS Minor in B.Tech ICT at DAU?", RAS, ["6.5"],
     "1dde1eb3602bd135958b0d81689f84ac6e66ed643c2da789f3cccd50baf41e60"),
    ("ras-standalone", "What is the minimum CPI to graduate with the RAS Minor degree?", RAS, ["6.5"],
     "cb0c90b9c7ee252ef6adf19c5e5c74c3871ab9d93785d9f188f5923b1fd7cb58"),
    ("ict-backlog", "Under the Autumn 2021–22 B.Tech ICT rules, how many backlog or grade-improvement courses may a student register for in a regular semester?",
     ["7140e45a-ec5b-5a8a-97d5-11b2a0192aac"], ["one Backlog/Grade-Improvement course"], None),
    ("hostel-key", "Under the DAU Halls of Residence rules, what does the published lost room key charge include?",
     ["ecdbbc27-f220-56b7-a5ff-ca14dade7597"], ["Lost room key", "₹500 + new lock cost"], None),
    ("sports", "How many tables are listed in the DAU Sports Complex table tennis hall?",
     ["c00e35fe-5a16-5e3b-a031-f7eb2517a97c"], ["Table Tennis Hall", "6 tables"], None),
    ("library", "Under the Resource Centre borrowing policy, how many general books may an undergraduate borrow at once, and for how long?",
     ["ae678c6b-540e-5035-a59c-186ebd4b27f0"], ["Undergraduate Students", "6 books", "14 days"], None),
    ("cs-minor-launch", "When was the B.Tech Honours program in ICT with Computational Science minor launched?",
     ["7bc9c142-e9c0-558d-9bb2-c3b463a5750f"], ["21 July 2013"], "5111021cbeba11912d613c87725b73e17adc2d1ed3f50a0e14d3cf66a606e57c"),
]


def summarize(rows, targets):
    positions = {row["id"]: i for i, row in enumerate(rows, 1)}
    return {"count": len(rows), "ranks": [positions.get(target) for target in targets]}


def normalized(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def compare(pipeline, case, *, baseline_only=False):
    label, question, targets, markers, release_hash = case
    plan = pipeline.planner.plan(get_institution_resolver().resolve(question))
    # A non-decomposed plan has just one full-query semantic filter to vary.
    # Decomposed plans use the production path as a control.
    can_vary = not plan.get("query_decomposition")
    dense_cache = {}
    original_query = pipeline.retriever.index.query

    def frozen_dense(*args, **kwargs):
        predicate = kwargs.get("filter")
        clauses = predicate.get("$and", [predicate]) if predicate else []
        assert {"authorization": {"$in": ["public"]}} in clauses
        key = json.dumps([args, kwargs], sort_keys=True, default=list)
        if key not in dense_cache:
            dense_cache[key] = original_query(*args, **kwargs)
        return deepcopy(dense_cache[key])

    report = {"case": label, "plan": plan, "arms": {}}
    for relaxed in (False, True):
        stages = {"dense": [], "lexical": [], "semantic_filters": []}
        seen_programme_filter = []
        original_filter = pipeline._build_metadata_filter
        lexical = pipeline.retriever.bm25.retrieve
        trim = pipeline._trim_stage1_pool
        rank = pipeline.reranker.rerank
        eligible = pipeline._drop_irrelevant
        select = pipeline._select_final_chunks
        build = pipeline.builder.build

        def semantic_filter(*args, **kwargs):
            value = original_filter(*args, **kwargs)
            if can_vary and value and set(value) == {"program_name"}:
                seen_programme_filter.append(True)
                if relaxed:
                    value = None
            stages["semantic_filters"].append(value)
            return value

        def dense(*args, **kwargs):
            result = frozen_dense(*args, **kwargs)
            stages["dense"].append({"limit": kwargs["top_k"], "filter": kwargs["filter"],
                                    **summarize(result["matches"], targets)})
            return result

        def bm25(*args, **kwargs):
            result = lexical(*args, **kwargs)
            stages["lexical"].append({"query": kwargs.get("query", args[0] if args else None),
                                      **summarize(result, targets)})
            return result

        def trimmed(rows, *args, **kwargs):
            stages["before_trim"] = summarize(rows, targets)
            result = trim(rows, *args, **kwargs)
            stages["after_trim"] = summarize(result, targets)
            return result

        def ranked(*args, **kwargs):
            result = rank(*args, **kwargs)
            stages["ranked"] = summarize(result, targets)
            return result

        def filtered(*args, **kwargs):
            result = eligible(*args, **kwargs)
            stages["eligible"] = summarize(result, targets)
            return result

        def selected(*args, **kwargs):
            result = select(*args, **kwargs)
            stages["selected"] = summarize(result, targets)
            stages["selected_sources"] = [row["metadata"].get("title") for row in result]
            return result

        def packed(chunks, *args, **kwargs):
            result = build(chunks, *args, **kwargs)
            included = [chunks[i] for i in result["included"]]
            stages["packed"] = summarize(included, targets)
            stages["packed_ids"] = [row["id"] for row in included]
            stages["packed_sources"] = [row["metadata"].get("title") for row in included]
            return result

        with ExitStack() as stack:
            for obj, name, wrapper in [
                (pipeline.planner, "plan", lambda *a, **kw: deepcopy(plan)),
                (pipeline, "_build_metadata_filter", semantic_filter),
                (pipeline.retriever.index, "query", dense),
                (pipeline.retriever.bm25, "retrieve", bm25),
                (pipeline, "_trim_stage1_pool", trimmed),
                (pipeline.reranker, "rerank", ranked),
                (pipeline, "_drop_irrelevant", filtered),
                (pipeline, "_select_final_chunks", selected),
                (pipeline.builder, "build", packed),
            ]:
                stack.enter_context(patch.object(obj, name, wrapper))
            output = pipeline.get_context(question, history=[], user_role="guest", standalone=True)
        assert any(x["count"] for x in stages["dense"]), "Dense retrieval unavailable"
        context = output["context"]
        digest = hashlib.sha256(context.encode("utf-8")).hexdigest()
        blocks = re.findall(r"<doc [^>]+>(.*?)</doc>", context, re.S)
        stages["markers_in_one_block"] = any(all(normalized(m) in normalized(b) for m in markers) for b in blocks)
        stages["context_sha256"] = digest
        if release_hash:
            stages["matches_release_context"] = digest == release_hash
        report["arms"]["broad_dense" if relaxed else "baseline"] = stages
        if baseline_only or not seen_programme_filter:
            break
    return report


if __name__ == "__main__":
    assert require_bundle()["corpus_version"] == "1"
    assert os.environ["RERANKER_MODE"] == "off"
    pipeline = RetrievalPipeline()
    assert pipeline.retriever.index and pipeline.retriever.bm25
    pipeline.retriever.embed_query = lru_cache(maxsize=128)(pipeline.retriever.embed_query)
    out = Path("filter-diagnostic.json")
    results = []
    for i, case in enumerate(CASES):
        if i:
            time.sleep(25)
        result = compare(pipeline, case)
        results.append(result)
        out.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(case[0], {k: v["markers_in_one_block"] for k, v in result["arms"].items()}, flush=True)
