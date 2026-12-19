"""Run the controlled offline Node 5 benchmark and legacy heuristic baseline."""
from __future__ import annotations

import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pipeline.compound_detection import analyze_compound_query  # noqa: E402
from pipeline.retrieval.query_understanding import looks_compound, heuristic_split  # noqa: E402

DATA = Path(__file__).parent / "datasets" / "synthetic_300.jsonl"
REPORT = Path(__file__).parent / "reports" / "synthetic_300.md"


def macro_f1(golds, preds):
    labels = sorted(set(golds) | set(preds))
    scores = []
    for label in labels:
        tp = sum(g == label and p == label for g, p in zip(golds, preds))
        fp = sum(g != label and p == label for g, p in zip(golds, preds))
        fn = sum(g == label and p != label for g, p in zip(golds, preds))
        precision = tp / (tp + fp) if tp + fp else 0
        recall = tp / (tp + fn) if tp + fn else 0
        scores.append(2 * precision * recall / (precision + recall) if precision + recall else 0)
    return sum(scores) / len(scores)


def run():
    rows = [json.loads(line) for line in DATA.read_text().splitlines()]
    golds, preds, gold_compound, node_compound, baseline_compound = [], [], [], [], []
    elapsed, over, under, preserved, applicable = [], 0, 0, 0, 0
    for row in rows:
        query = row["query"]
        processed = NS(raw_query=query, protected_spans=(), aliases=(), constraints=(),
                       ambiguity_flags=(), degraded=False)
        t0 = time.perf_counter_ns()
        result = analyze_compound_query(processed)
        elapsed.append((time.perf_counter_ns() - t0) / 1e6)
        gold = row["gold_structure"]
        golds.append(gold)
        preds.append(result.query_structure)
        gc = gold in {"PARALLEL", "SEQUENTIAL", "CONDITIONAL", "MIXED_RELATIONSHIPS"}
        nc = result.is_compound is True
        gold_compound.append(gc)
        node_compound.append(nc)
        baseline_compound.append(looks_compound(query))
        expected_count = row.get("gold_clause_count", 1)
        if result.query_structure != "UNCERTAIN":
            over += len(result.clauses) > expected_count
            under += len(result.clauses) < expected_count
        for token in row.get("constraint_tokens", []):
            applicable += 1
            preserved += token.casefold() in result.original_query.casefold() and any(
                token.casefold() in c.raw_text.casefold() for c in result.clauses
            )
    def binary_f1(truth, pred):
        tp = sum(a and b for a, b in zip(truth, pred))
        fp = sum((not a) and b for a, b in zip(truth, pred))
        fn = sum(a and (not b) for a, b in zip(truth, pred))
        p = tp / (tp + fp) if tp + fp else 0
        r = tp / (tp + fn) if tp + fn else 0
        return 2*p*r/(p+r) if p+r else 0
    p95 = sorted(elapsed)[int(0.95 * (len(elapsed)-1))]
    text = f"""# Node 5 controlled offline evaluation

Dataset: **{len(rows)} generated template queries**, labeled by template class.
Slices: English and code-switched English/Hindi/Gujarati. This is a synthetic
development benchmark, not the independent human-annotated evaluation required
for a release accuracy claim.

| Metric | Node 5 | Legacy looks_compound |
| --- | ---: | ---: |
| Structure macro-F1 | {macro_f1(golds, preds):.3f} | n/a |
| Compound detection F1 | {binary_f1(gold_compound, node_compound):.3f} | {binary_f1(gold_compound, baseline_compound):.3f} |
| Clause-count over-split rate | {over/len(rows):.3f} | {sum(len(heuristic_split(r['query'])) > r.get('gold_clause_count',1) for r in rows)/len(rows):.3f} |
| Clause-count under-split rate | {under/len(rows):.3f} | {sum(len(heuristic_split(r['query'])) < r.get('gold_clause_count',1) for r in rows)/len(rows):.3f} |
| Constraint surface preservation | {preserved/applicable if applicable else 1:.3f} | n/a |
| p95 Node 5 latency (ms) | {p95:.3f} | n/a |
| LLM calls | {sum(r.llm_calls for r in [analyze_compound_query(NS(raw_query=x['query'],protected_spans=(),aliases=(),constraints=(),ambiguity_flags=(),degraded=False)) for x in rows])} | n/a |

Exact clause-boundary F1 is not reported: this synthetic set records clause
counts, not independently annotated character offsets. Accuracy claims require a
separate held-out, human-annotated 300-query set.
"""
    REPORT.write_text(text)
    print(text)


if __name__ == "__main__":
    run()
