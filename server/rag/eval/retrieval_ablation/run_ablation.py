"""Four-way retrieval comparison on the real corpus, before and after selection.

Each question goes through the production entry point ``retrieve_planned``
with one sub-query (the question itself, no folders or entities: the LLM
planner is bypassed, as in A0). Four modes change only which lanes run and
whether a reranker scores the pool:

    bm25           lexical lanes only, no reranker
    dense          Pinecone dense lanes only, no reranker
    hybrid         all lanes fused with RRF, no reranker
    hybrid_rerank  all lanes, scored by the hosted reranker

Two more modes run production's fallback paths with the outage simulated in
this process (no rerank call is made):

    reranker_down     Lambda and the Pinecone backup both fail
    reranker_timeout  Lambda times out and no time is left for the backup

Without a reranker (``RERANKER_MODE=off``) the pipeline uses its guarded
lexical fallback only. A failed reranker in production can also keep passages
on their dense score; the two simulated modes measure that. Every run records, per
question, where the gold passages were:

    pool       the capped, fused candidate list (what search found)
    reranked   the scored order of that pool
    context    the passages selected and rendered for the model

so a lost answer is attributed to search, selection or rendering.

Settings are read from server/Dockerfile.render and render.yaml, so the run
uses production's retrieval flags. Hosted calls: dense and hybrid make one
Pinecone embedding and one or two index queries per question. hybrid_rerank
makes one rerank call per question; Pinecone Starter allows 500 a month, so
that mode needs ``--allow-hosted-rerank N`` with N at least the number of
questions it will run. With ``--reranker lambda`` (AWS credentials needed) a
failed Lambda call is not retried on Pinecone unless ``--pinecone-fallback``.

    PYTHONPATH="server;server/rag" server/.venv/Scripts/python.exe \\
        server/rag/eval/retrieval_ablation/run_ablation.py --modes bm25,dense,hybrid \\
        --env-file server/rag/.env --output <results.json> --report <report.md>
"""

import argparse
from contextlib import contextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
EVAL = HERE.parent
SERVER = EVAL.parents[1]
ROOT = SERVER.parent
for path in (SERVER, SERVER / "rag", EVAL):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from answer_audit_scoring import contains, normalise  # noqa: E402
from retrieval_ablation import labels, metrics  # noqa: E402

MODES = {
    "bm25": {"dense": False, "lexical": True, "reranker": "off"},
    "dense": {"dense": True, "lexical": False, "reranker": "off"},
    "hybrid": {"dense": True, "lexical": True, "reranker": "off"},
    "hybrid_rerank": {"dense": True, "lexical": True, "reranker": None},  # --reranker
    # Production's fallback paths, with the outage simulated locally: no rerank call is made.
    "reranker_down": {"dense": True, "lexical": True, "reranker": "lambda", "fault": "down"},
    "reranker_timeout": {"dense": True, "lexical": True, "reranker": "lambda", "fault": "timeout"},
}
FAULT_LABELS = {"down": "lambda (simulated outage of Lambda and Pinecone)",
                "timeout": "lambda (simulated Lambda timeout, no time left for Pinecone)"}
# Only retrieval settings are copied from the deployment files.
_RETRIEVAL_PREFIXES = ("AURA_", "PINECONE_EMBED_", "EMBEDDING_", "BGE_LAMBDA_", "RERANKER_MODE",
                       "CURRENT_SEMESTER_LABEL")
_NOT_COPIED = {"AURA_CORPUS_VERSION"}  # recorded and compared instead
# Credentials the run may read from --env-file; nothing else is loaded from it.
_CREDENTIALS = ("PINECONE_API_KEY", "PINECONE_INDEX", "PINECONE_INDEX_HOST", "PINECONE_CLOUD", "PINECONE_REGION",
                "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
_DOC = re.compile(r'<doc id="(\d+)"[^>]*>\n(.*?)\n</doc>', re.S)
_DROP_LOG = "Evidence filter dropped chunk ids"


def production_env():
    """Retrieval flags as deployed: the Render image's ENV, then render.yaml values."""
    import yaml

    env = {}
    dockerfile = (SERVER / "Dockerfile.render").read_text(encoding="utf-8")
    block = re.search(r"^ENV (.*?)(?:\n\s*\n)", dockerfile, re.S | re.M)
    for key, value in re.findall(r'(\w+)=("[^"]*"|\S+)', block.group(1) if block else ""):
        env[key] = value.strip('"')
    blueprint = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))
    deployed_corpus = None
    for service in blueprint.get("services", []):
        for item in service.get("envVars", []):
            if "value" in item:
                if item["key"] == "AURA_CORPUS_VERSION":
                    deployed_corpus = str(item["value"])
                env[item["key"]] = str(item["value"])
    copied = {k: v for k, v in env.items() if k.startswith(_RETRIEVAL_PREFIXES) and k not in _NOT_COPIED}
    return copied, deployed_corpus


def load_credentials(env_file, keys=_CREDENTIALS):
    from dotenv import dotenv_values

    values = dotenv_values(env_file)
    return {key: values[key] for key in keys if values.get(key)}


class _DropLog(logging.Handler):
    """Collects the evidence filter's dropped chunk ids, which it logs at debug."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.reasons = {}

    def emit(self, record):
        if isinstance(record.msg, str) and record.msg.startswith(_DROP_LOG) and len(record.args or ()) == 2:
            for reason, ids in dict(record.args[1]).items():
                for key in ids:
                    self.reasons.setdefault(key, reason)


class Lanes:
    """Switch dense and lexical search on or off on a loaded pipeline."""

    def __init__(self, pipeline):
        self.retriever = pipeline.retriever
        self.index = self.retriever.index

    def set(self, dense, lexical):
        self.retriever.index = self.index if dense else None
        bm25 = self.retriever.bm25
        if lexical:
            bm25.__dict__.pop("retrieve", None)
        else:
            bm25.retrieve = lambda *args, **kwargs: []


def _reset_reranker_state(module):
    """Clear the shared cooldowns so one mode's failures do not carry into the next."""
    module._rerank_retry_at = 0.0
    module._lambda_retry_at = 0.0
    module._lambda_failures = 0


@contextmanager
def reranker_faults(fault=None, block_pinecone_backup=False):
    """Simulate reranker failures inside ``rank_candidates`` for one mode.

    down     Lambda raises and the Pinecone backup raises, so production's
             ``reranker_unavailable`` / ``reranker_cooldown`` path runs.
    timeout  Lambda raises and no time is left for the backup, so production's
             ``lambda_unavailable`` path runs (a cold Lambda timing out at 8 s).

    ``block_pinecone_backup`` keeps a real Lambda run from spending Pinecone's
    monthly rerank quota when a Lambda call fails.
    """
    from pipeline.retrieval import planned_retrieval as module

    names = ("lambda_rerank", "_bounded_hosted_rerank", "_rerank_http_timeout")
    saved = {name: getattr(module, name) for name in names}

    def outage(*args, **kwargs):
        raise RuntimeError("simulated reranker outage")

    def no_time_after_lambda(default_seconds=6.0):
        # Only the Lambda call asks for LAMBDA_TIMEOUT_SECONDS; the backup asks for less.
        if default_seconds == module.LAMBDA_TIMEOUT_SECONDS:
            return saved["_rerank_http_timeout"](default_seconds)
        return None

    _reset_reranker_state(module)
    try:
        if fault in ("down", "timeout"):
            module.lambda_rerank = outage
        if fault == "down" or block_pinecone_backup:
            module._bounded_hosted_rerank = outage
        if fault == "timeout":
            module._rerank_http_timeout = no_time_after_lambda
        yield
    finally:
        for name, value in saved.items():
            setattr(module, name, value)
        _reset_reranker_state(module)


def _stage(ids, gold):
    return {"size": len(ids), "coverage_rank": metrics.coverage_rank(ids, gold),
            "first_hit_rank": metrics.first_hit_rank(ids, gold), "ndcg@10": round(metrics.ndcg_at(ids, gold, 10), 4)}


def run_case(pipeline, case, retrieve_planned, diagnostics):
    question = case["question"]
    plan = {"sub_queries": [{"query": question, "folders": [], "entities": {}}], "original_query": question}
    drops = _DropLog()
    logger = logging.getLogger("pipeline.retrieval.planned_retrieval")
    # The evidence filter names dropped ids at debug level only. Keep those
    # records out of the console while collecting them.
    saved = logger.level, logger.propagate
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.addHandler(drops)
    collector = diagnostics.QueryDiagnostics()
    start = perf_counter()
    try:
        with diagnostics.collect_diagnostics(collector):
            result = retrieve_planned(pipeline, plan, user_role=case["role"], academic_scope=None)
    except Exception as exc:  # one failed question must not end the run
        return {"id": case["id"], "kind": case["kind"], "error": f"{type(exc).__name__}: {exc}"[:300]}
    finally:
        logger.removeHandler(drops)
        logger.setLevel(saved[0])
        logger.propagate = saved[1]
    elapsed = round((perf_counter() - start) * 1000)

    stages = result.get("retrieval_stages") or {}
    included = [c["id"] for c in result.get("chunks") or []]
    bodies = _DOC.findall(result.get("context") or "")
    rendered = ({key: normalise(body) for key, (_, body) in zip(included, bodies)}
                if len(bodies) == len(included) else None)
    record = {"id": case["id"], "kind": case["kind"], "label_quality": case["label_quality"],
              "elapsed_ms": elapsed, "route": "search" if "queries" in stages else "direct",
              "abstention_reason": result.get("abstention_reason"),
              "degraded": collector.snapshot()["degraded"],
              "rerank_status": (result.get("degraded") or [None])[0] or (
                  "scored" if "queries" in stages else "direct_route")}
    gold = case["gold"]
    lanes = {}
    scored = []
    if record["route"] == "search":
        query = stages["queries"][0]
        if query.get("failed"):
            return {"id": case["id"], "kind": case["kind"], "error": "sub-query search failed"}
        pool = [c["id"] for c in query.get("fused", [])]
        scored = stages.get("reranked", [])
        reranked = [c["id"] for c in scored]
        lanes = {lane: _stage([c["id"] for c in query.get(lane, [])], gold) for lane in ("lexical", "dense")}
    else:
        pool = reranked = []
    record["stages"] = {"pool": _stage(pool, gold), "reranked": _stage(reranked, gold),
                        "context": {"ids": included, "coverage_rank": metrics.coverage_rank(included, gold)}}
    record["lanes"] = lanes
    if case["kind"] == "answer":
        record["facts_total"] = len(gold)
        record["facts_reached"] = metrics.reached_model(gold, included, rendered, contains)
        record["rendering_checked"] = rendered is not None
        record["loss"] = metrics.attribute(record)
        if record["loss"] == "selection":
            gold_ids = metrics.gold_chunk_ids(gold)
            in_pool = [key for key in pool if key in gold_ids and key not in included]
            record["gold_drop_reasons"] = sorted({drops.reasons.get(key, "not_in_drop_log") for key in in_pool})
            # Abstained: nothing reached the model. Displaced: other passages did.
            record["selection_kind"] = "displaced" if included else "abstained"
            best = next(((rank, c) for rank, c in enumerate(scored, 1) if c["id"] in gold_ids), None)
            if best:
                record["gold_best_scored"] = {"rank": best[0], "relevance_score": best[1].get("relevance_score")}
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--modes", default="bm25,dense,hybrid")
    parser.add_argument("--reranker", choices=("pinecone", "lambda"), default="pinecone",
                        help="reranker for hybrid_rerank; lambda needs AWS credentials")
    parser.add_argument("--allow-hosted-rerank", type=int, default=0, metavar="N",
                        help="most hosted rerank calls this run may make")
    parser.add_argument("--pinecone-fallback", action="store_true",
                        help="with --reranker lambda, let a failed Lambda call fall back to Pinecone reranking")
    parser.add_argument("--env-file", type=Path, help="read Pinecone/AWS credentials from this file only")
    parser.add_argument("--aws-env-file", type=Path,
                        help="read only AWS_* credentials from this file (for --reranker lambda)")
    parser.add_argument("--limit", type=int, help="first N cases only (smoke runs)")
    parser.add_argument("--only", help="comma-separated case ids")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)

    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    unknown = [m for m in modes if m not in MODES]
    if unknown:
        parser.error(f"unknown modes: {unknown}")

    env, deployed_corpus = production_env()
    os.environ.update(env)
    os.environ.update({"PYTHON_DOTENV_DISABLED": "1", "LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false"})
    if args.env_file:
        os.environ.update(load_credentials(args.env_file))
    else:
        for key in _CREDENTIALS:
            os.environ.pop(key, None)
    if args.aws_env_file:
        os.environ.update(load_credentials(args.aws_env_file, [k for k in _CREDENTIALS if k.startswith("AWS_")]))

    from pipeline import query_diagnostics
    from pipeline.retrieval.artifacts import artifact_dir, require_bundle
    from pipeline.retrieval.planned_retrieval import retrieve_planned
    from pipeline.retrieval.rbac import get_allowed_roles
    from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline

    manifest = require_bundle()
    pipeline = RetrievalPipeline()
    rows = pipeline.retriever.bm25.chunks
    cases, excluded = labels.resolve(labels.load_cases(), rows, get_allowed_roles)
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    if args.limit:
        cases = cases[:args.limit]

    if any(MODES[m]["dense"] for m in modes) and pipeline.retriever.index is None:
        parser.error("dense modes need Pinecone: pass --env-file with PINECONE_API_KEY and PINECONE_INDEX")
    calls = len(cases) + 1  # one discarded warm-up call
    if "hybrid_rerank" in modes and args.allow_hosted_rerank < calls:
        parser.error(f"hybrid_rerank makes up to {calls} hosted rerank calls; "
                     f"pass --allow-hosted-rerank {calls} to approve them")

    lanes = Lanes(pipeline)
    results = {}
    for mode in modes:
        spec = MODES[mode]
        fault = str(spec.get("fault") or "")
        os.environ["RERANKER_MODE"] = spec["reranker"] or args.reranker
        # A real Lambda run measures Lambda alone: a failed call is not retried on
        # Pinecone, whose monthly rerank quota stays untouched.
        block_backup = os.environ["RERANKER_MODE"] == "lambda" and not args.pinecone_fallback
        lanes.set(spec["dense"], spec["lexical"])
        records = []
        with reranker_faults(fault, block_pinecone_backup=block_backup):
            if spec["reranker"] is None and cases:
                # Production warms the reranker; a cold first call would time out
                # and be counted as a reranker failure. Discard one call.
                run_case(pipeline, cases[0], retrieve_planned, query_diagnostics)
            for n, case in enumerate(cases, 1):
                records.append(run_case(pipeline, case, retrieve_planned, query_diagnostics))
                if n % 25 == 0:
                    print(f"{mode}: {n}/{len(cases)}", file=sys.stderr, flush=True)
        reranker = FAULT_LABELS[fault] if fault else os.environ["RERANKER_MODE"]
        if not fault and block_backup:
            reranker += " (no Pinecone backup)"
        results[mode] = {"reranker_mode": reranker, "summary": metrics.summarise(records),
                         "records": records}
    lanes.set(True, True)

    fixture = json.dumps([{k: c[k] for k in ("id", "question", "role", "kind", "gold")} for c in cases],
                         sort_keys=True).encode()
    output = {
        "corpus_version": manifest["corpus_version"],
        "deployed_corpus_version": deployed_corpus,
        "metadata_sha256": manifest["sha256"]["metadata.json"],
        "artifact_dir": _repo_relative(artifact_dir()),
        "labelled_fixture_sha256": hashlib.sha256(fixture).hexdigest(),
        "settings": {k: env[k] for k in sorted(env)},
        "plan": "one sub-query per question: the question itself, no folders or entities (planner bypassed)",
        "cases": {"kept": len(cases), "answerable": sum(c["kind"] == "answer" for c in cases),
                  "no_answer_controls": sum(c["kind"] == "no_answer" for c in cases),
                  "strict": sum(c["label_quality"] == "strict" for c in cases),
                  "excluded": _reasons(excluded), "excluded_ids": excluded},
        "modes": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=1), encoding="utf-8")
    if args.report:
        from retrieval_ablation.report import render
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(render(output), encoding="utf-8")
    for mode, data in results.items():
        s = data["summary"]
        print(mode, json.dumps({"pool_full@30": s["pool"]["full_recall@30"], "reached_all": s["reached_model"]["all_facts"],
                                "loss": s["loss"]}), file=sys.stderr)


def _repo_relative(path):
    """Results are committed: never record a local absolute path."""
    path = Path(path).resolve()
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.name


def _reasons(excluded):
    out = {}
    for item in excluded:
        out[item["reason"]] = out.get(item["reason"], 0) + 1
    return out


if __name__ == "__main__":
    main()
