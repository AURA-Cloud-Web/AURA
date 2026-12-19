"""Evaluate deterministic Node 2.2 evidence and constraint extraction."""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from pipeline.input_processing import InputProcessor, InputValidationError

HERE = Path(__file__).resolve().parent
DEFAULT_DATASET = HERE / "datasets" / "input_processing_v2_2.jsonl"
DEFAULT_RESULTS = HERE / "results" / "input_processing_v2_2.json"
DEFAULT_REPORT = HERE / "reports" / "input_processing_v2_2.md"


def _f1(tp: int, fp: int, fn: int) -> dict[str, float | int]:
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(precision, 4),
            "recall": round(recall, 4), "f1": round(2 * precision * recall / (precision + recall), 4)
            if precision + recall else 0.0}


def _constraint_key(c: dict) -> tuple[str, str, str]:
    return c["action"], " ".join(c["target"].casefold().split()), c["polarity"]


def evaluate(dataset: Path = DEFAULT_DATASET) -> dict:
    cases = [json.loads(line) for line in dataset.read_text(encoding="utf-8").splitlines() if line.strip()]
    processor = InputProcessor()
    results = []
    evidence_kinds = {e["kind"] for case in cases for e in case["expected"].get("evidence", [])}
    raw_ok = 0
    expected_errors = unexpected_errors = llm_calls = 0
    evidence_tp = evidence_fp = evidence_fn = 0
    constraint_tp = constraint_fp = constraint_fn = 0
    condition_failures = provenance_failures = 0
    for case in cases:
        case_id, payload, expected = case["test_id"], case["input"], case["expected"]
        item = {"test_id": case_id, "checks": {}, "actual": None}
        try:
            out = processor.process(payload)
            actual = asdict(out)
            actual["detected_scripts"] = sorted(actual["detected_scripts"])
            item["actual"] = actual
            err_expect = expected.get("error_contains")
            if err_expect:
                unexpected_errors += 1
                item["checks"]["expected_rejection"] = False
            else:
                raw_good = actual["raw_query"] == payload["query"]
                raw_ok += int(raw_good)
                item["checks"]["raw_preserved"] = raw_good
                llm_calls += actual["llm_calls"]
                actual_evidence = {(s["kind"], s["text"].casefold()) for s in actual["protected_spans"]
                                   if s["kind"] in evidence_kinds}
                expected_evidence = {(e["kind"], e["text"].casefold()) for e in expected["evidence"]}
                evidence_tp += len(actual_evidence & expected_evidence)
                evidence_fp += len(actual_evidence - expected_evidence)
                evidence_fn += len(expected_evidence - actual_evidence)
                item["checks"]["evidence_exact"] = actual_evidence == expected_evidence
                expected_constraints = expected["constraints"]
                actual_constraints = [asdict(c) for c in out.constraints]
                act_keys = [_constraint_key(c) for c in actual_constraints]
                exp_keys = [_constraint_key(c) for c in expected_constraints]
                matched = min(sum((act_keys.count(k) for k in set(exp_keys))), len(exp_keys))
                constraint_tp += matched
                constraint_fp += len(act_keys) - matched
                constraint_fn += len(exp_keys) - matched
                constraints_ok = sorted(act_keys) == sorted(exp_keys)
                item["checks"]["constraints_exact"] = constraints_ok
                expected_conditions = expected_constraints
                for expected_constraint in expected_conditions:
                    found = [c for c in actual_constraints
                             if _constraint_key(c) == _constraint_key(expected_constraint)]
                    expected_cond = {" ".join(x.casefold().split()) for x in expected_constraint.get("conditions", [])}
                    expected_restr = {" ".join(x.casefold().split()) for x in expected_constraint.get("restrictions", [])}
                    if not any({" ".join(x.casefold().split()) for x in c["conditions"]} == expected_cond
                               and {" ".join(x.casefold().split()) for x in c["restrictions"]} == expected_restr
                               for c in found):
                        condition_failures += bool(expected_cond or expected_restr or found)
                        item["checks"]["conditions_restrictions"] = False
                item["checks"].setdefault("conditions_restrictions", True)
                exp_prov = expected.get("provenance", [])
                actual_prov = [asdict(p) for p in out.source_provenance]
                prov_ok = all(any(all(p.get(k) == a.get(k) for k in p) for a in actual_prov) for p in exp_prov)
                provenance_failures += int(not prov_ok)
                item["checks"]["provenance"] = prov_ok
                item["checks"]["llm_calls_zero"] = actual["llm_calls"] == expected["llm_calls"] == 0
                item["checks"]["degraded"] = not actual["degraded"]
                item["checks"]["version"] = actual["version"] == "2.2"
                item["checks"]["span_offsets"] = all(
                    actual["raw_query"][span["start"]:span["end"]] == span["text"]
                    for span in actual["protected_spans"]
                )
                expected_flags = expected.get("ambiguity_flags", [])
                item["checks"]["ambiguity_flags"] = all(flag in actual["ambiguity_flags"] for flag in expected_flags)
        except InputValidationError as exc:
            actual_error = str(exc)
            if expected.get("error_contains") and expected["error_contains"] in actual_error:
                expected_errors += 1
                item["checks"]["expected_rejection"] = True
            else:
                unexpected_errors += 1
                item["checks"]["expected_rejection"] = False
            item["error"] = {"type": type(exc).__name__, "message": actual_error}
        results.append(item)
    failed_cases = sum(not all(item["checks"].values()) for item in results)
    count = len(cases)
    report_data = {
        "case_count": count,
        "output_cases": count - expected_errors - unexpected_errors,
        "expected_rejections": expected_errors,
        "unexpected_errors": unexpected_errors,
        "raw_preservation": {"passed": raw_ok, "eligible": count - expected_errors},
        "evidence_extraction": _f1(evidence_tp, evidence_fp, evidence_fn),
        "constraint_extraction": _f1(constraint_tp, constraint_fp, constraint_fn),
        "condition_or_restriction_failures": condition_failures,
        "provenance_failures": provenance_failures,
        "llm_calls": llm_calls,
        "all_rejections_expected": expected_errors == sum("error_contains" in c["expected"] for c in cases),
        "failed_cases": failed_cases,
    }
    return {"summary": report_data, "cases": results}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args()
    result = evaluate(args.dataset)
    args.results.parent.mkdir(parents=True, exist_ok=True)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.results.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    s = result["summary"]
    lines = [
        "# AURA Node 2.2 — Input Processing Evaluation", "",
        f"Cases: **{s['case_count']}** | outputs: **{s['output_cases']}** | expected rejections: **{s['expected_rejections']}** | unexpected errors: **{s['unexpected_errors']}**", "",
        f"Raw-query preservation: **{s['raw_preservation']['passed']}/{s['raw_preservation']['eligible']}**", "",
        "## Evidence extraction", "",
        f"Precision: **{s['evidence_extraction']['precision']:.1%}** · Recall: **{s['evidence_extraction']['recall']:.1%}** · F1: **{s['evidence_extraction']['f1']:.1%}** (TP {s['evidence_extraction']['tp']}, FP {s['evidence_extraction']['fp']}, FN {s['evidence_extraction']['fn']})", "",
        "## Constraint extraction", "",
        f"Precision: **{s['constraint_extraction']['precision']:.1%}** · Recall: **{s['constraint_extraction']['recall']:.1%}** · F1: **{s['constraint_extraction']['f1']:.1%}** (TP {s['constraint_extraction']['tp']}, FP {s['constraint_extraction']['fp']}, FN {s['constraint_extraction']['fn']})", "",
        f"Condition/restriction failures: **{s['condition_or_restriction_failures']}** · Provenance failures: **{s['provenance_failures']}** · LLM calls: **{s['llm_calls']}** · Failed cases: **{s['failed_cases']}**", "",
        f"Detailed results: `{args.results}`", "",
    ]
    args.report.write_text("\n".join(lines), encoding="utf-8")
    print(" | ".join([f"Cases: {s['case_count']}", f"expected rejects: {s['expected_rejections']}",
                      f"evidence F1: {s['evidence_extraction']['f1']:.3f}",
                      f"constraints F1: {s['constraint_extraction']['f1']:.3f}",
                      f"LLM calls: {s['llm_calls']}"]))
    print(f"Report saved: {args.report}")
    print(f"Results saved: {args.results}")
    return int(s["unexpected_errors"] > 0 or s["llm_calls"] > 0 or s["failed_cases"] > 0 or
               s["expected_rejections"] != 3 or s["raw_preservation"]["passed"] != 48 or
               s["condition_or_restriction_failures"] > 0 or s["provenance_failures"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
