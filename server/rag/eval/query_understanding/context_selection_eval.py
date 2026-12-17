"""Offline comparison of Node 3 against the last-six-message baseline."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from pipeline.memory.context_selection import SelectionRequest, select_context
from pipeline.memory.history_window import history_messages

HERE = Path(__file__).resolve().parent
DATASET = HERE / "datasets" / "context_selection_v2_2.jsonl"
REPORT = HERE / "reports" / "context_selection_v2_2.md"
RESULTS = HERE / "results" / "context_selection_v2_2.json"


def _scores(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 1.0
    r = tp / (tp + fn) if tp + fn else 1.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(p, 4), "recall": round(r, 4),
            "f1": round(2*p*r/(p+r), 4) if p+r else 0.0}


def run(dataset: Path = DATASET) -> dict:
    os.environ["AURA_HISTORY_TURNS"] = "6"
    cases = [json.loads(line) for line in dataset.read_text(encoding="utf-8").splitlines() if line.strip()]
    per_case = []
    totals = {"selector": [0, 0, 0], "last_six": [0, 0, 0]}
    llm_calls = 0
    for case in cases:
        request = case["input"]
        result = select_context(SelectionRequest(**request))
        gold = set(case["expected_turn_indices"])
        selector_ids = {turn.turn_index for turn in result.selected_turns}
        baseline_messages = history_messages(list(request.get("history", ())))
        baseline_ids = set()
        for message in baseline_messages:
            found = next((i for i, turn in enumerate(request.get("history", ()))
                          if i not in baseline_ids and turn.get("role") == message["role"]
                          and turn.get("content") == message["content"]), None)
            if found is not None:
                baseline_ids.add(found)
        for name, predicted in (("selector", selector_ids), ("last_six", baseline_ids)):
            tp = len(predicted & gold)
            totals[name][0] += tp
            totals[name][1] += len(predicted - gold)
            totals[name][2] += len(gold - predicted)
        per_case.append({"test_id": case["test_id"], "demand": result.demand_type.value,
                         "status": result.status.value, "gold_turn_indices": sorted(gold),
                         "selected_turn_indices": sorted(selector_ids),
                         "last_six_turn_indices": sorted(baseline_ids),
                         "unresolved_references": [g.reason for g in result.unresolved_references],
                         "llm_calls": 0})
    summary = {name: _scores(*counts) for name, counts in totals.items()}
    summary.update({"case_count": len(cases), "llm_calls": llm_calls,
                    "selector_f1_gain": round(summary["selector"]["f1"] - summary["last_six"]["f1"], 4)})
    return {"summary": summary, "cases": per_case}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--results", type=Path, default=RESULTS)
    args = parser.parse_args()
    result = run(args.dataset)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.results.parent.mkdir(parents=True, exist_ok=True)
    args.results.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    s = result["summary"]
    md = ["# Node 3 — Offline Context Selection Comparison", "",
          f"Cases: **{s['case_count']}** · selector calls: **{s['llm_calls']} LLM**", "",
          "This is a small hand-annotated smoke evaluation, not a production quality estimate.", "",
          "| Strategy | Precision | Recall | F1 | TP | FP | FN |",
          "|---|---:|---:|---:|---:|---:|---:|"]
    for name, score in (("Structural anchors + IDF selector", s["selector"]), ("Last six messages", s["last_six"])):
        md.append(f"| {name} | {score['precision']:.1%} | {score['recall']:.1%} | {score['f1']:.1%} | {score['tp']} | {score['fp']} | {score['fn']} |")
    md.extend(["", f"Selector F1 difference: **{s['selector_f1_gain']:+.1%}**", "",
               "See the JSON file for per-case selected indices and unresolved reference diagnostics.", ""])
    args.report.write_text("\n".join(md), encoding="utf-8")
    print(f"Cases: {s['case_count']} | selector F1: {s['selector']['f1']:.3f} | last-six F1: {s['last_six']['f1']:.3f} | LLM calls: 0")
    print(f"Report saved: {args.report}")
    print(f"Results saved: {args.results}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
