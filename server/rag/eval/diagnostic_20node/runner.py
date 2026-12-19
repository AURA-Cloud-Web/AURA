"""CLI runner for the AURA Comprehensive 20-Node Diagnostic Framework.

Usage:
  PYTHON_DOTENV_DISABLED=1 PYTHONPATH=/Users/meetvirugama/AURA/server:/Users/meetvirugama/AURA/server/rag \
    /Users/meetvirugama/AURA/server/.venv/bin/python -m eval.diagnostic_20node.runner
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from eval.diagnostic_20node import FRAMEWORK_VERSION
from eval.diagnostic_20node.attribution import build_failure_dependencies_report
from eval.diagnostic_20node.dataset_builder import NODE_CASE_TARGETS, build_and_freeze_dataset
from eval.diagnostic_20node.evaluators import NodeEvaluatorSuite
from eval.diagnostic_20node.inventory import NODE_DEFINITIONS, build_node_inventory


def _write_json(path: Path, data: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _git_output(repo_root: Path, args: List[str]) -> str:
    try:
        out = subprocess.check_output(["git", *args], cwd=str(repo_root), stderr=subprocess.DEVNULL)
        return out.decode("utf-8", errors="replace").strip()
    except Exception:
        return ""


def _parse_existing_pytest_and_coverage(junit_path: Path, cov_path: Path) -> Dict[str, Any]:
    pytest_summary: Dict[str, Any] = {
        "available": False,
        "tests": None,
        "passed": None,
        "failures": None,
        "errors": None,
        "skipped": None,
        "failed_test_cases": [],
    }
    if junit_path.exists():
        try:
            tree = ET.parse(junit_path)
            root = tree.getroot()
            suite = root if root.tag == "testsuite" else root.find("testsuite")
            if suite is not None:
                total = int(suite.attrib.get("tests", 0))
                failures = int(suite.attrib.get("failures", 0))
                errors = int(suite.attrib.get("errors", 0))
                skipped = int(suite.attrib.get("skipped", 0))
                failed_cases = []
                for tc in suite.findall("testcase"):
                    fail_el = tc.find("failure")
                    err_el = tc.find("error")
                    if fail_el is not None or err_el is not None:
                        el = fail_el if fail_el is not None else err_el
                        failed_cases.append(
                            {
                                "classname": tc.attrib.get("classname"),
                                "name": tc.attrib.get("name"),
                                "message": (el.attrib.get("message") or "")[:300],
                            }
                        )
                pytest_summary = {
                    "available": True,
                    "tests": total,
                    "passed": total - failures - errors - skipped,
                    "failures": failures,
                    "errors": errors,
                    "skipped": skipped,
                    "time_seconds": float(suite.attrib.get("time", 0.0)),
                    "failed_test_cases": failed_cases,
                }
        except Exception as exc:
            pytest_summary["parse_error"] = str(exc)

    cov_summary: Dict[str, Any] = {
        "available": False,
        "percent_covered": None,
        "num_statements": None,
        "covered_lines": None,
        "missing_lines": None,
    }
    if cov_path.exists():
        try:
            cdata = json.loads(cov_path.read_text(encoding="utf-8"))
            totals = cdata.get("totals", {})
            cov_summary = {
                "available": True,
                "percent_covered": round(float(totals.get("percent_covered", 0.0)), 2),
                "num_statements": totals.get("num_statements"),
                "covered_lines": totals.get("covered_lines"),
                "missing_lines": totals.get("missing_lines"),
                "files_measured": len(cdata.get("files", {})),
            }
        except Exception as exc:
            cov_summary["parse_error"] = str(exc)

    return {
        "schema_version": "1.0.0",
        "existing_pytest_suite": pytest_summary,
        "code_coverage": cov_summary,
    }


def main() -> int:
    repo_root = Path("/Users/meetvirugama/AURA")
    rag_root = repo_root / "server" / "rag"
    baseline_path = rag_root / "eval" / "query_understanding" / "results" / "baseline.json"
    dataset_file = rag_root / "eval" / "diagnostic_20node" / "datasets" / "benchmark_v1.json"

    run_id = datetime.now(timezone.utc).strftime("diag20_%Y%m%dT%H%M%SZ")
    report_dir = repo_root / "reports" / "diagnostic_20node" / run_id
    traces_dir = report_dir / "traces"
    traces_dir.mkdir(parents=True, exist_ok=True)

    source_commit = _git_output(repo_root, ["rev-parse", "HEAD"])
    branch = _git_output(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"])
    tracked_diff = _git_output(repo_root, ["diff", "--name-only"])
    prod_mod_status = "unchanged" if not tracked_diff else f"modified:{tracked_diff}"

    report_paths: Dict[str, str] = {}

    # 1. environment.json
    env_doc = {
        "schema_version": "1.0.0",
        "run_id": run_id,
        "framework_version": FRAMEWORK_VERSION,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "git_branch": branch,
        "source_commit": source_commit,
        "production_modification_status": prod_mod_status,
        "credentials_present": {
            "GROQ_API_KEY": bool(os.environ.get("GROQ_API_KEY")),
            "GROQ_API_KEYS": bool(os.environ.get("GROQ_API_KEYS")),
            "GEMINI_API_KEY": bool(os.environ.get("GEMINI_API_KEY")),
            "GEMINI_API_KEYS": bool(os.environ.get("GEMINI_API_KEYS")),
            "REDIS_URL": bool(os.environ.get("REDIS_URL")),
            "AUTH_DB_URL": bool(os.environ.get("AUTH_DB_URL")),
        },
        "missing_dependencies": [
            "fakeredis (not installed; InMemoryCacheBackend used instead)",
            "live Redis server (REDIS_URL unset; live Redis mode BLOCKED)",
            "live LLM API keys (GROQ_API_KEY/GEMINI_API_KEY unset; Mode D BLOCKED)",
        ],
    }
    report_paths["environment"] = _write_json(report_dir / "environment.json", env_doc)

    # 2. node_inventory.json
    inventory_doc = build_node_inventory(repo_root)
    report_paths["node_inventory"] = _write_json(report_dir / "node_inventory.json", inventory_doc)

    # 3. Freeze benchmark dataset
    dataset_doc = build_and_freeze_dataset(dataset_file, baseline_path)

    # 4. Execute all 20 nodes (Modes A, C, E, F)
    evaluator = NodeEvaluatorSuite(repo_root=repo_root, baseline_path=baseline_path)
    cases_by_node: Dict[str, List[Dict[str, Any]]] = {f"node_{i:02d}": [] for i in range(1, 21)}
    for c in dataset_doc["cases"]:
        cases_by_node[c["node_id"]].append(c)

    all_failures: List[Dict[str, Any]] = []
    security_results: List[Dict[str, Any]] = []
    node_level_summary: Dict[str, Any] = {}
    total_planned = 0
    total_executed = 0
    total_passed = 0
    total_failed = 0
    total_errors = 0
    total_skipped = 0
    total_blocked = 0

    node_meta_by_id = {n["node_id"]: n for n in NODE_DEFINITIONS}

    for i in range(1, 21):
        nid = f"node_{i:02d}"
        meta = node_meta_by_id[nid]
        node_cases = cases_by_node[nid]
        node_results: List[Dict[str, Any]] = []

        for case in node_cases:
            summary, trace_doc = evaluator.evaluate_case(run_id, case)
            node_results.append(summary)
            _write_json(traces_dir / f"{case['test_id']}.json", trace_doc)
            if summary["status"] in ("FAILED", "ERROR") and summary.get("attribution"):
                all_failures.append(summary["attribution"])
            if any(
                k in case["category"]
                for k in ("privacy", "role_based", "adversarial", "cache_key_isolation")
            ):
                security_results.append(summary)

        n_planned = NODE_CASE_TARGETS[nid]
        n_exec = len(node_results)
        n_pass = sum(1 for r in node_results if r["status"] == "PASSED")
        n_fail = sum(1 for r in node_results if r["status"] == "FAILED")
        n_err = sum(1 for r in node_results if r["status"] == "ERROR")
        n_skip = sum(1 for r in node_results if r["status"] == "SKIPPED")
        n_blk = sum(1 for r in node_results if r["status"] == "BLOCKED")
        latencies = [r["duration_ms"] for r in node_results]
        s_lat = sorted(latencies) if latencies else [0.0]

        node_summary_obj = {
            "node_id": nid,
            "name": meta["name"],
            "planned": n_planned,
            "executed": n_exec,
            "passed": n_pass,
            "failed": n_fail,
            "errors": n_err,
            "skipped": n_skip,
            "blocked": n_blk,
            "pass_rate": round(n_pass / n_exec, 4) if n_exec else None,
            "p50_latency_ms": round(s_lat[int(0.50 * (len(s_lat) - 1))], 4),
            "p95_latency_ms": round(s_lat[int(0.95 * (len(s_lat) - 1))], 4),
        }
        node_level_summary[nid] = node_summary_obj

        total_planned += n_planned
        total_executed += n_exec
        total_passed += n_pass
        total_failed += n_fail
        total_errors += n_err
        total_skipped += n_skip
        total_blocked += n_blk

        node_report_doc = {
            "schema_version": "1.0.0",
            "run_id": run_id,
            "node_id": nid,
            "name": meta["name"],
            "summary": node_summary_obj,
            "failures": [r for r in node_results if r["status"] in ("FAILED", "ERROR")],
            "results": node_results,
        }
        report_paths[nid] = _write_json(report_dir / meta["report_filename"], node_report_doc)

    # 5. Mode B Integration
    integration_doc = evaluator.run_mode_b_integration(run_id)
    report_paths["integration_report"] = _write_json(report_dir / "integration_report.json", integration_doc)
    total_planned += integration_doc["total"]
    total_executed += integration_doc["total"]
    total_passed += integration_doc["passed"]
    total_failed += integration_doc["failed"]
    total_errors += integration_doc["errors"]

    # 6. Mode C End-to-End summary & Mode D Live LLM Evaluation
    mode_d_doc = evaluator.run_mode_d_live_llm(run_id, traces_dir=traces_dir)
    report_paths["mode_d_live_llm_report"] = _write_json(report_dir / "mode_d_live_llm_report.json", mode_d_doc)
    live_llm_performed = bool(mode_d_doc.get("live_llm_testing_performed", False))
    total_planned += int(mode_d_doc.get("planned_tests", 0))
    total_executed += int(mode_d_doc.get("executed_tests", 0))
    total_passed += int(mode_d_doc.get("passed", 0))
    total_failed += int(mode_d_doc.get("failed", 0))
    total_errors += int(mode_d_doc.get("errors", 0))
    total_blocked += int(mode_d_doc.get("blocked_tests", 0))
    for r in mode_d_doc.get("results", []):
        if r.get("status") in ("FAILED", "ERROR") and r.get("attribution"):
            all_failures.append(r["attribution"])

    e2e_doc = {
        "schema_version": "1.0.0",
        "run_id": run_id,
        "mode": "C_END_TO_END_DETERMINISTIC",
        "summary": node_level_summary["node_20"],
        "mode_d_live_llm": {k: v for k, v in mode_d_doc.items() if k != "results"},
    }
    report_paths["end_to_end_report"] = _write_json(report_dir / "end_to_end_report.json", e2e_doc)

    # 7. failures.json & failure_dependencies.json
    failures_doc = {
        "schema_version": "1.0.0",
        "run_id": run_id,
        "total_failures": len(all_failures),
        "critical_p0_count": sum(1 for f in all_failures if f.get("severity") == "P0"),
        "failures": all_failures,
    }
    report_paths["failures"] = _write_json(report_dir / "failures.json", failures_doc)

    failure_deps_doc = build_failure_dependencies_report(all_failures)
    report_paths["failure_dependencies"] = _write_json(report_dir / "failure_dependencies.json", failure_deps_doc)

    # 8. security_report.json
    security_doc = {
        "schema_version": "1.0.0",
        "run_id": run_id,
        "total_security_tests": len(security_results),
        "passed": sum(1 for r in security_results if r["status"] == "PASSED"),
        "failed": sum(1 for r in security_results if r["status"] == "FAILED"),
        "errors": sum(1 for r in security_results if r["status"] == "ERROR"),
        "categories_covered": sorted({r["category"] for r in security_results}),
        "failures": [r for r in security_results if r["status"] in ("FAILED", "ERROR")],
    }
    report_paths["security_report"] = _write_json(report_dir / "security_report.json", security_doc)

    # 9. performance_report.json
    perf_doc = evaluator.run_mode_f_performance()
    report_paths["performance_report"] = _write_json(report_dir / "performance_report.json", perf_doc)

    # 10. coverage_report.json (existing pytest + coverage.py)
    cov_doc = _parse_existing_pytest_and_coverage(
        Path("/tmp/aura_existing_pytest.xml"),
        Path("/tmp/aura_existing_coverage.json"),
    )
    report_paths["coverage_report"] = _write_json(report_dir / "coverage_report.json", cov_doc)

    # 11. regression_comparison.json
    reg_doc = evaluator.build_mode_g_regression(node_level_summary)
    report_paths["regression_comparison"] = _write_json(report_dir / "regression_comparison.json", reg_doc)

    # 12. master_report.json & manifest.json
    observability_limitations = []
    for n in NODE_DEFINITIONS:
        for gap in n["observability_gaps"]:
            observability_limitations.append(f"{n['node_id']}: {gap}")

    master_doc = {
        "schema_version": "1.0.0",
        "run_id": run_id,
        "report_directory": str(report_dir),
        "source_commit": source_commit,
        "dataset_version": dataset_doc["dataset_version"],
        "dataset_sha256": dataset_doc["dataset_sha256"],
        "execution_status": "COMPLETED_WITH_BLOCKED_LIVE_MODES" if total_blocked > 0 else "COMPLETED",
        "production_modification_status": prod_mod_status,
        "total_planned_tests": total_planned,
        "total_executed_tests": total_executed,
        "passed_tests": total_passed,
        "failed_tests": total_failed,
        "errors": total_errors,
        "skipped_tests": total_skipped,
        "blocked_tests": total_blocked,
        "unexecuted_tests": total_planned - total_executed - total_blocked,
        "critical_failure_count": failures_doc["critical_p0_count"],
        "node_level_summary": node_level_summary,
        "existing_pytest_suite": cov_doc["existing_pytest_suite"],
        "code_coverage": cov_doc["code_coverage"],
        "missing_dependencies": [d for d in env_doc["missing_dependencies"] if not (live_llm_performed and "live LLM" in d)],
        "observability_limitations": observability_limitations,
        "baseline_availability": reg_doc.get("baseline_available", False),
        "live_llm_testing_performed": live_llm_performed,
    }
    report_paths["master_report"] = _write_json(report_dir / "master_report.json", master_doc)

    manifest_doc = {
        "schema_version": "1.0.0",
        "run_id": run_id,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_commit": source_commit,
        "dataset_path": str(dataset_file),
        "dataset_sha256": dataset_doc["dataset_sha256"],
        "traces_directory": str(traces_dir),
        "trace_file_count": len(list(traces_dir.glob("*.json"))),
        "report_file_paths": report_paths,
    }
    report_paths["manifest"] = _write_json(report_dir / "manifest.json", manifest_doc)

    # Final Section 16 JSON output
    final_output = {
        "run_id": run_id,
        "report_directory": str(report_dir),
        "source_commit": source_commit,
        "execution_status": master_doc["execution_status"],
        "production_modification_status": prod_mod_status,
        "total_planned_tests": total_planned,
        "total_executed_tests": total_executed,
        "passed_tests": total_passed,
        "failed_tests": total_failed,
        "errors": total_errors,
        "skipped_tests": total_skipped,
        "blocked_tests": total_blocked,
        "unexecuted_tests": master_doc["unexecuted_tests"],
        "node_level_summary": node_level_summary,
        "mode_d_live_llm_summary": {k: v for k, v in mode_d_doc.items() if k != "results"},
        "critical_failure_count": failures_doc["critical_p0_count"],
        "report_file_paths": report_paths,
        "missing_dependencies": [d for d in env_doc["missing_dependencies"] if not (live_llm_performed and "live LLM" in d)],
        "observability_limitations": observability_limitations,
        "baseline_availability": reg_doc.get("baseline_available", False),
        "live_llm_testing_performed": live_llm_performed,
        "existing_pytest_summary": {
            "total": cov_doc["existing_pytest_suite"].get("tests"),
            "passed": cov_doc["existing_pytest_suite"].get("passed"),
            "failures": cov_doc["existing_pytest_suite"].get("failures"),
            "errors": cov_doc["existing_pytest_suite"].get("errors"),
            "skipped": cov_doc["existing_pytest_suite"].get("skipped"),
            "code_coverage_percent": cov_doc["code_coverage"].get("percent_covered"),
        },
        "terminal_command": (
            "cd /Users/meetvirugama/AURA/server/rag && "
            "PYTHON_DOTENV_DISABLED=1 GROQ_API_KEYS=\"<YOUR_GROQ_API_KEYS>\" PYTHONPATH=/Users/meetvirugama/AURA/server:/Users/meetvirugama/AURA/server/rag "
            "/Users/meetvirugama/AURA/server/.venv/bin/python -m eval.diagnostic_20node.runner"
        ),
    }
    print(json.dumps(final_output, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
