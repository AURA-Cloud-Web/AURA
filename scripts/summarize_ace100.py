"""Recalculate historical totals from recorded verdicts, without calling providers."""
from collections import Counter
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "reports/ace100"


def read(name):
    rows = json.loads((ROOT / f"ace100_{name}.json").read_text(encoding="utf-8"))["results"]
    results = {row["id"]: row["verdict"] for row in rows}
    if len(results) != len(rows) or set(results.values()) - {"PASS", "WARN", "FAIL"}:
        raise ValueError(f"Unexpected or duplicate result in {name}")
    return results


if __name__ == "__main__":
    baseline = read("cold_unified_1_50") | read("cold_unified_51_100")
    recheck, final = read("post_fix_reverify"), read("final_reverify")
    if len(baseline) != 100 or not final.keys() <= recheck.keys() <= baseline.keys():
        raise ValueError("Mismatched ACE-100 question IDs")
    print("Baseline", dict(Counter(baseline.values())))
    print("Rechecked", len(recheck), "including", len(final), "checked again")
    print("Combined", dict(Counter((baseline | recheck | final).values())))
