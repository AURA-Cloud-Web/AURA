"""Markdown tables for a retrieval comparison run. Numbers only; no interpretation."""

ORDER = ("bm25", "dense", "hybrid", "hybrid_rerank", "reranker_down", "reranker_timeout")
LOSSES = ("reached_model", "search", "selection", "rendering", "direct_route_miss")


def _pct(value):
    return "–" if value is None else f"{100 * value:.1f}%"


def _num(value, digits=3):
    return "–" if value is None else f"{value:.{digits}f}"


def _table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" if i == 0 else "---:" for i in range(len(header))) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)


def render(run):
    modes = [m for m in ORDER if m in run["modes"]] + [m for m in run["modes"] if m not in ORDER]
    summary = {m: run["modes"][m]["summary"] for m in modes}
    cases = run["cases"]
    first = summary[modes[0]]["cases"]
    out = [
        "# Retrieval comparison",
        "",
        f"Corpus `{run['corpus_version']}` (deployed: `{run['deployed_corpus_version']}`), "
        f"{cases['answerable']} answerable questions ({cases['strict']} with specific gold passages) "
        f"and {cases['no_answer_controls']} no-answer controls. "
        f"Excluded: {', '.join(f'{v} {k}' for k, v in cases['excluded'].items()) or 'none'}. "
        f"{first['direct_route']} answerable questions took a direct route (course or faculty lookup) "
        "and have no search stages; rank metrics use the searched questions only.",
        "",
        f"Plan: {run['plan']}. Reranker per mode: "
        + ", ".join(f"{m} = `{run['modes'][m]['reranker_mode']}`" for m in modes) + ".",
        "",
        "## Where the evidence is lost",
        "",
        "First stage at which the question's facts were no longer all present, per answerable question.",
        "",
        _table(["Mode", *LOSSES], [[m, *(summary[m]["loss"].get(k, 0) for k in LOSSES)] for m in modes]),
        "",
        "## Reaches the model",
        "",
        _table(
            ["Mode", "All facts", "All facts (strict labels)", "Any fact", "Empty evidence, answerable",
             "Empty evidence, no-answer controls", "p50 ms", "p95 ms"],
            [[m, _pct(s["reached_model"]["all_facts"]), _pct(s["reached_model"]["all_facts_strict"]),
              _pct(s["reached_model"]["any_fact"]), _pct(s["empty_evidence_on_answerable"]),
              _pct(s["controls_empty_evidence"]), s["latency_ms"]["p50"], s["latency_ms"]["p95"]]
             for m, s in summary.items()]),
        "",
        "## Candidate pool (search)",
        "",
        "Full recall@k: every fact of the question has a gold passage in the first k fused candidates (pool capped at 30).",
        "",
        _table(["Mode", "Full recall@5", "@10", "@30", "Hit@5", "MRR", "nDCG@10"],
               [[m, _pct(s["pool"]["full_recall@5"]), _pct(s["pool"]["full_recall@10"]),
                 _pct(s["pool"]["full_recall@30"]), _pct(s["pool"]["hit@5"]), _num(s["pool"]["mrr"]),
                 _num(s["pool"]["ndcg@10"])] for m, s in summary.items()]),
        "",
        "## After scoring (reranked order)",
        "",
        _table(["Mode", "Full recall@5", "@10", "Hit@5", "MRR", "nDCG@10"],
               [[m, _pct(s["reranked"]["full_recall@5"]), _pct(s["reranked"]["full_recall@10"]),
                 _pct(s["reranked"]["hit@5"]), _num(s["reranked"]["mrr"]), _num(s["reranked"]["ndcg@10"])]
                for m, s in summary.items()]),
        "",
        "## Lanes before fusion",
        "",
        _table(["Mode", "Lane", "Full recall@30", "Full recall, whole lane"],
               [[m, lane, _pct(v["full_recall@30"]), _pct(v["full_recall_any_depth"])]
                for m, s in summary.items() for lane, v in s["lanes"].items()]),
        "",
        "## Why gold passages were dropped at selection",
        "",
        "For questions lost at selection: `abstained` means no passage at all reached the model, "
        "`displaced` means other passages did. Reasons are what the evidence filter logged for the gold "
        "passages; `not_in_drop_log` means a later step removed them (relative-score ratio, subject check, "
        "per-question cap or context assembly).",
        "",
        _table(["Mode", "Kind", "Evidence-filter reasons"],
               [[m, ", ".join(f"{k}: {v}" for k, v in s.get("selection_kind", {}).items()) or "–",
                 ", ".join(f"{k}: {v}" for k, v in s["selection_drop_reasons"].items()) or "–"]
                for m, s in summary.items()]),
        "",
        "## Run health",
        "",
        _table(["Mode", "Errors", "Reranker status"],
               [[m, s["cases"]["errors"], ", ".join(f"{k}: {v}" for k, v in s["rerank_status"].items())]
                for m, s in summary.items()]),
        "",
    ]
    return "\n".join(out)
