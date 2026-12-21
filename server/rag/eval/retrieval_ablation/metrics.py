"""Rank metrics and loss attribution for one retrieval run. Pure functions, no I/O.

A case's ``gold`` is a list of fact entries. Each entry has ``needed`` and
``options``; each option has the ``chunk_ids`` holding it. A fact entry is
covered at rank r when ``needed`` of its options have a gold chunk within the
first r ids. A case is fully covered at the rank where its last fact is.
"""

import math

KS = (5, 10, 30)


def _ranks(ids):
    ranks = {}
    for rank, key in enumerate(ids, 1):
        ranks.setdefault(key, rank)
    return ranks


def _entry_rank(rank_of, entry):
    found = []
    for option in entry["options"]:
        ranks = [rank_of[c] for c in option["chunk_ids"] if c in rank_of]
        if ranks:
            found.append(min(ranks))
    found.sort()
    return found[entry["needed"] - 1] if len(found) >= entry["needed"] else None


def coverage_rank(ids, gold):
    """Rank by which every fact is covered, or None if some fact never is."""
    rank_of = _ranks(ids)
    ranks = [_entry_rank(rank_of, entry) for entry in gold]
    return None if not ranks or None in ranks else max(ranks)


def first_hit_rank(ids, gold):
    """Rank of the first gold chunk for any fact, or None."""
    gold_ids = gold_chunk_ids(gold)
    return next((rank for rank, key in enumerate(ids, 1) if key in gold_ids), None)


def gold_chunk_ids(gold):
    return {c for entry in gold for option in entry["options"] for c in option["chunk_ids"]}


def ndcg_at(ids, gold, k):
    """Binary nDCG@k against the union of gold chunks."""
    gold_ids = gold_chunk_ids(gold)
    if not gold_ids:
        return 0.0
    dcg = sum(1 / math.log2(rank + 1) for rank, key in enumerate(ids[:k], 1) if key in gold_ids)
    ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(len(gold_ids), k) + 1))
    return dcg / ideal


def reached_model(gold, included_ids, bodies, contains):
    """Facts whose gold passage was selected and whose text survived into the context.

    ``bodies`` maps an included chunk id to its rendered, normalised text, or
    is None when the rendering could not be matched to the selection; then a
    selected gold passage counts as reached.
    """
    included = set(included_ids)
    reached = 0
    for entry in gold:
        hits = 0
        for option in entry["options"]:
            for key in option["chunk_ids"]:
                if key in included and (bodies is None or contains(bodies.get(key, ""), option["text"])):
                    hits += 1
                    break
        reached += hits >= entry["needed"]
    return reached


def attribute(case):
    """The first stage that lost the evidence, for one answerable case record."""
    facts = case["facts_total"]
    if case["facts_reached"] == facts:
        return "reached_model"
    if case["route"] == "direct":
        return "direct_route_miss"
    if case["stages"]["pool"]["coverage_rank"] is None:
        return "search"
    if case["stages"]["context"]["coverage_rank"] is not None:
        return "rendering"
    return "selection"


def _rate(values):
    values = list(values)
    return round(sum(values) / len(values), 4) if values else None


def _percentile(values, q):
    values = sorted(values)
    if not values:
        return None
    return values[min(len(values) - 1, max(0, math.ceil(q * len(values)) - 1))]


def summarise(records):
    """Aggregate one mode's case records."""
    answerable = [r for r in records if r["kind"] == "answer" and not r.get("error")]
    controls = [r for r in records if r["kind"] == "no_answer" and not r.get("error")]
    searched = [r for r in answerable if r["route"] == "search"]
    strict = [r for r in answerable if r["label_quality"] == "strict"]

    def stage(name):
        rows = [r["stages"][name] for r in searched]
        out = {f"full_recall@{k}": _rate(s["coverage_rank"] is not None and s["coverage_rank"] <= k for s in rows)
               for k in KS}
        out["hit@5"] = _rate(s["first_hit_rank"] is not None and s["first_hit_rank"] <= 5 for s in rows)
        out["mrr"] = _rate(1 / s["first_hit_rank"] if s["first_hit_rank"] else 0.0 for s in rows)
        out["ndcg@10"] = _rate(s["ndcg@10"] for s in rows)
        return out

    lanes = {}
    for lane in ("lexical", "dense"):
        rows = [r["lanes"][lane] for r in searched if lane in r.get("lanes", {})]
        if any(row["size"] for row in rows):
            lanes[lane] = {
                "full_recall@30": _rate(row["coverage_rank"] is not None and row["coverage_rank"] <= 30 for row in rows),
                "full_recall_any_depth": _rate(row["coverage_rank"] is not None for row in rows),
            }

    losses = {}
    for r in answerable:
        losses[r["loss"]] = losses.get(r["loss"], 0) + 1
    latencies = [r["elapsed_ms"] for r in records if not r.get("error")]
    return {
        "cases": {"answerable": len(answerable), "searched": len(searched), "direct_route": len(answerable) - len(searched),
                  "no_answer_controls": len(controls), "strict": len(strict),
                  "errors": sum(1 for r in records if r.get("error"))},
        "pool": stage("pool"),
        "reranked": stage("reranked"),
        "lanes": lanes,
        "reached_model": {
            "all_facts": _rate(r["facts_reached"] == r["facts_total"] for r in answerable),
            "any_fact": _rate(r["facts_reached"] > 0 for r in answerable),
            "all_facts_strict": _rate(r["facts_reached"] == r["facts_total"] for r in strict),
        },
        "empty_evidence_on_answerable": _rate(not r["stages"]["context"]["ids"] for r in answerable),
        "controls_empty_evidence": _rate(not r["stages"]["context"]["ids"] for r in controls),
        "loss": dict(sorted(losses.items())),
        "selection_drop_reasons": _drop_reasons(answerable),
        "selection_kind": _count(r.get("selection_kind") or "unknown" for r in answerable if r["loss"] == "selection"),
        "latency_ms": {"p50": _percentile(latencies, 0.5), "p95": _percentile(latencies, 0.95)},
        "rerank_status": _count(r.get("rerank_status") or "scored" for r in records if not r.get("error")),
    }


def _count(values):
    out = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return dict(sorted(out.items()))


def _drop_reasons(records):
    """Why gold passages that were in the candidate pool were dropped at selection."""
    return _count(reason for r in records if r["loss"] == "selection"
                  for reason in (r.get("gold_drop_reasons") or ["not_logged"]))
