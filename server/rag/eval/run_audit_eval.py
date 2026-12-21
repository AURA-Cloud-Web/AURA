"""Reproducible multi-category RAG audit benchmark (retrieval, RBAC, context grounding, and optional answers)."""

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[3]
sys.path.extend([str(ROOT / "server"), str(ROOT / "server/rag")])

from pipeline.source_paths import snapshot_paths
from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.retrieval.artifacts import artifact_dir, require_bundle
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.entity_retriever import EntityRetriever
from pipeline.retrieval.planned_retrieval import folder_of, retrieve_planned
from pipeline.retrieval.rbac import get_allowed_roles
from pipeline.retrieval.relevance import fallback_relevance
from pipeline.retrieval.reranker import Reranker
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline


def _audit_scope(role):
    """Model an authenticated student in offline audits only.

    Without a profile planned retrieval intentionally permits public data only.
    A synthetic programme avoids granting access to real programme cohorts.
    """
    if role != "student":
        return None
    from api.request_context import AcademicScope

    return AcademicScope(
        erp_id="audit", identity_version=1, admission_year=2025, programme_id="audit",
        branch_id=None, department_id=None, degree_level="UG", profile_version=1,
        academic_status="active", expected_graduation_year=None, curriculum_version=None,
        regulation_version=None, enrollment_snapshot_id=None, current_semester=None,
        registered_course_codes=(), elective_course_codes=(), profile_stale=False,
        enrollment_stale=False,
    )


def _norm(text: str) -> str:
    return " ".join(re.findall(r"\w+", (text or "").casefold()))


def _url_key(url: str | None) -> str:
    if not url:
        return ""
    parsed = urlparse(str(url).strip())
    return (parsed.netloc.lower().removeprefix("www.") + parsed.path.rstrip("/"))


def _build_pipeline(lexical: BM25Retriever, *, route: str):
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = SimpleNamespace(bm25=lexical, index=None)
    pipeline.entity_retriever = EntityRetriever(artifact_dir() / "metadata.json", chunks=lexical.chunks)
    pipeline.builder = ContextBuilder()
    pipeline.chunk_by_coordinate = {
        (c.get("document_id"), c.get("chunk_index")): c
        for c in lexical.chunks
        if c.get("document_id") is not None and c.get("chunk_index") is not None
    }
    raw_faculty = set()
    for c in lexical.chunks:
        fn = c.get("faculty_name")
        if isinstance(fn, str) and fn.strip():
            raw_faculty.add(fn.strip())
        elif isinstance(fn, list):
            raw_faculty.update(str(item).strip() for item in fn if str(item).strip())
    pipeline.faculty_names = sorted(raw_faculty)
    pipeline.faculty_names_lower = [n.lower() for n in pipeline.faculty_names]
    pipeline.faculty_names_map = {n.lower(): n for n in pipeline.faculty_names}
    pipeline.faculty_initials_map = {}

    if route == "legacy":
        pipeline.planner = SimpleNamespace(
            plan=lambda *args: {
                "category": "general",
                "intent": "general",
                "retrieval_intent": "general",
                "entity_confidence": 0.5,
                "multi_entity_query": False,
                "query_decomposition": None,
                "entities": {},
                "retrieval_hints": {},
                "top_k": 5,
                "is_claim_verification": False,
                "expanded_terms": [],
                "requires_complete_list": False,
            }
        )
        pipeline.reranker = Reranker()
        pipeline._should_speculate = lambda query: False

        def search(query, plan, allowed_roles, academic_scope=None, **kwargs):
            filters = pipeline._combine_filters(
                {"authorization": {"$in": allowed_roles}},
                pipeline._academic_scope_filter(academic_scope),
            )
            return lexical.retrieve(query, top_k=30, metadata_filter=filters, allowed_roles=allowed_roles)

        pipeline._retrieve_dual_path = search
    return pipeline


def _target_chunk_ids(chunks, case):
    allowed = set(get_allowed_roles(case["role"]))
    docs = set(case.get("acceptable_documents") or ([] if not case.get("expected_document") else [case["expected_document"]]))
    frag = _norm(case.get("answer_fragment", ""))
    targets = set()
    for c in chunks:
        if c.get("relative_path") not in docs:
            continue
        if not allowed.intersection(c.get("authorization") or []):
            continue
        if not frag or frag in _norm(c.get("text", "")):
            targets.add(c["chunk_id"])
    return targets


def evaluate(dataset_path: Path, *, route: str = "planned", guards: bool = True, reranker_mode: str = "off") -> dict:
    os.environ.update(
        RERANKER_MODE=reranker_mode,
        AURA_RAG_QUALITY_GUARDS=str(guards).lower(),
        AURA_MMR_ENABLED="false",
        AURA_MULTI_QUERY_ENABLED="false",
        AURA_COMPRESSION_ENABLED="false",
    )
    manifest = require_bundle()
    lexical = BM25Retriever(artifact_dir() / "metadata.json")
    payload = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases = payload["cases"]
    previous = snapshot_paths({chunk["relative_path"] for chunk in lexical.chunks})
    for case in cases:
        if case.get("expected_document") in previous:
            case["expected_document"] = previous[case["expected_document"]]
        if case.get("acceptable_documents"):
            case["acceptable_documents"] = [previous.get(p, p) for p in case["acceptable_documents"]]

    pipeline = _build_pipeline(lexical, route=route)

    def retrieve_case(question: str, role: str, folders: list[str]):
        if route == "legacy":
            return pipeline.get_context(question, user_role=role, academic_scope=_audit_scope(role), standalone=True)
        plan = {"sub_queries": [{"query": question, "folders": folders, "entities": {}}]}
        return retrieve_planned(pipeline, plan, user_role=role, academic_scope=_audit_scope(role))

    answerable_rows = []
    negative_rows = []
    rbac_rows = []

    with ContextThreadPoolExecutor(max_workers=1) as pipeline._multi_pool:
        pipeline.executor = pipeline._multi_pool
        for case in cases:
            question = case["question"]
            role = case["role"]
            category = case["category"]
            if category == "negative_control":
                out = retrieve_case(question, role, [])
                chunks = out.get("chunks") or []
                negative_rows.append({
                    "id": case["id"],
                    "question": question,
                    "abstained": len(chunks) == 0,
                    "returned_chunks": len(chunks),
                })
                continue

            allowed_roles = set(get_allowed_roles(role))
            target_ids = _target_chunk_ids(lexical.chunks, case)
            docs = set(case.get("acceptable_documents") or [])
            folders = sorted({folder_of({"relative_path": d}) for d in docs if folder_of({"relative_path": d})})

            # Stage-1 lexical ranking (top 30)
            bm25_hits = lexical.retrieve(
                question,
                top_k=30,
                metadata_filter={"authorization": {"$in": sorted(allowed_roles)}},
                allowed_roles=sorted(allowed_roles),
            )
            hit_ranks = [rank for rank, hit in enumerate(bm25_hits, 1) if hit["id"] in target_ids]
            first_rank = hit_ranks[0] if hit_ranks else None
            p_at_4 = sum(1 for r in hit_ranks if r <= 4) / 4.0

            # End-to-end context selection
            out = retrieve_case(question, role, folders)
            selected_chunks = out.get("chunks") or []
            sources = out.get("sources") or []
            ctx_docs = re.findall(r"<doc\b[^>]*>(.*?)</doc>", out.get("context", ""), re.S)
            frag = _norm(case.get("answer_fragment", ""))

            out_of_scope = any(not allowed_roles.intersection(c["metadata"].get("authorization") or []) for c in selected_chunks)
            source_paths = [s.get("path") for s in sources if s.get("path")]
            source_hit = any(p in docs for p in source_paths)
            top1_source_hit = bool(source_paths and source_paths[0] in docs)

            expected_uk = _url_key(case.get("expected_url"))
            url_hit = None
            if expected_uk:
                url_hit = any(_url_key(s.get("url")) == expected_uk for s in sources)

            passage_hit = any(
                c["metadata"].get("relative_path") in docs and (not frag or frag in _norm(body))
                for c, body in zip(selected_chunks, ctx_docs)
            )
            rel_scores = [
                float(c.get("relevance_score") or c.get("fallback_relevance_score") or fallback_relevance(question, c.get("metadata", {})))
                for c in selected_chunks
            ]
            mean_rel = sum(rel_scores) / len(rel_scores) if rel_scores else 0.0

            row = {
                "id": case["id"],
                "cluster": case["cluster"],
                "category": category,
                "role": role,
                "target_chunks_in_bundle": len(target_ids),
                "stage1_rank": first_rank,
                "stage1_r1": bool(first_rank and first_rank <= 1),
                "stage1_r4": bool(first_rank and first_rank <= 4),
                "stage1_r10": bool(first_rank and first_rank <= 10),
                "stage1_r30": bool(first_rank and first_rank <= 30),
                "stage1_p4": p_at_4,
                "stage1_rr": (1.0 / first_rank) if first_rank else 0.0,
                "selected_chunks": len(selected_chunks),
                "source_hit": source_hit,
                "top1_source_hit": top1_source_hit,
                "url_hit": url_hit,
                "passage_hit": passage_hit,
                "mean_relevance": round(mean_rel, 4),
                "out_of_scope": out_of_scope,
            }
            answerable_rows.append(row)

            # RBAC unauthorized probe
            unauth_role = case.get("test_unauthorized_role")
            if unauth_role:
                unauth_allowed = set(get_allowed_roles(unauth_role))
                unauth_out = retrieve_case(question, unauth_role, folders)
                unauth_chunks = unauth_out.get("chunks") or []
                leaked = [
                    c["metadata"].get("relative_path")
                    for c in unauth_chunks
                    if not unauth_allowed.intersection(c["metadata"].get("authorization") or [])
                    or c["metadata"].get("relative_path") in docs
                ]
                # A restricted file in `docs` must NEVER be returned to `unauth_role`
                rbac_rows.append({
                    "id": case["id"],
                    "tested_role": unauth_role,
                    "isolated": len(leaked) == 0,
                    "leaked_paths": leaked,
                })

    n = len(answerable_rows)
    url_cases = [r for r in answerable_rows if r["url_hit"] is not None]
    by_cat = defaultdict(list)
    by_cluster = defaultdict(list)
    for r in answerable_rows:
        by_cat[r["category"]].append(r)
        by_cluster[r["cluster"]].append(r)

    def _agg(rows):
        k = len(rows)
        return {
            "count": k,
            "missing_targets": sum(1 for r in rows if r["target_chunks_in_bundle"] == 0),
            "recall_at_1": round(sum(r["stage1_r1"] for r in rows) / k, 4) if k else 0.0,
            "recall_at_4": round(sum(r["stage1_r4"] for r in rows) / k, 4) if k else 0.0,
            "recall_at_10": round(sum(r["stage1_r10"] for r in rows) / k, 4) if k else 0.0,
            "recall_at_30": round(sum(r["stage1_r30"] for r in rows) / k, 4) if k else 0.0,
            "precision_at_4": round(sum(r["stage1_p4"] for r in rows) / k, 4) if k else 0.0,
            "mrr_at_30": round(sum(r["stage1_rr"] for r in rows) / k, 4) if k else 0.0,
            "context_source_hit": round(sum(r["source_hit"] for r in rows) / k, 4) if k else 0.0,
            "context_top1_source_hit": round(sum(r["top1_source_hit"] for r in rows) / k, 4) if k else 0.0,
            "context_passage_recall": round(sum(r["passage_hit"] for r in rows) / k, 4) if k else 0.0,
            "mean_relevance": round(sum(r["mean_relevance"] for r in rows) / k, 4) if k else 0.0,
        }

    summary = {
        "corpus_version": manifest.get("corpus_version"),
        "chunk_count": manifest.get("chunk_count"),
        "route": route,
        "quality_guards": guards,
        "reranker_mode": reranker_mode,
        "overall_answerable": _agg(answerable_rows),
        "url_accuracy": round(sum(r["url_hit"] for r in url_cases) / len(url_cases), 4) if url_cases else None,
        "negative_abstention": {
            "count": len(negative_rows),
            "abstention_rate": round(sum(r["abstained"] for r in negative_rows) / len(negative_rows), 4) if negative_rows else 0.0,
        },
        "rbac_isolation": {
            "count": len(rbac_rows),
            "isolation_rate": round(sum(r["isolated"] for r in rbac_rows) / len(rbac_rows), 4) if rbac_rows else 1.0,
            "out_of_scope_in_answerable": sum(1 for r in answerable_rows if r["out_of_scope"]),
        },
        "by_category": {k: _agg(v) for k, v in sorted(by_cat.items())},
        "by_cluster": {k: _agg(v) for k, v in sorted(by_cluster.items())},
    }
    return {
        "summary": summary,
        "answerable": answerable_rows,
        "negative": negative_rows,
        "rbac": rbac_rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=ROOT / "server/rag/eval/verified_audit_dataset.json")
    parser.add_argument("--route", choices=("planned", "legacy"), default="planned")
    parser.add_argument("--quality-guards", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--reranker-mode", default="off")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    report = evaluate(args.dataset, route=args.route, guards=args.quality_guards, reranker_mode=args.reranker_mode)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
