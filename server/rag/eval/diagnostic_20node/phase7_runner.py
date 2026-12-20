"""Offline diagnostic regression assessment with per-case evidence.

Runs fresh pytest suites, the frozen node benchmark, the restored V2
supplement, partial graph-contract smoke cases, and synthetic load
probes. Release gates explicitly record unexecuted staging and independent
holdout evidence.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from eval.diagnostic_20node.contract_preflight import run_contract_preflight
from eval.diagnostic_20node.evaluators import NodeEvaluatorSuite
from eval.diagnostic_20node.observability import sanitize_value
from eval.diagnostic_20node.phase0_analyzers import (
    _latency_stats,
    build_causal_attribution_and_clusters,
    reconcile_reports,
)

REPORT_ROOT = Path(__file__).resolve().parents[4] / "diagnostic_reports"
PHASE6_BASELINE_DIR = Path(os.getenv("AURA_PHASE6_BASELINE_DIR", str(REPORT_ROOT / "phase6_20261219T022418Z_84139fc9")))
PHASE0_BASELINE_DIR = Path(os.getenv("AURA_PHASE0_BASELINE_DIR", str(REPORT_ROOT / "phase0_20261218T101607Z_84139fc9")))
PHASE6_WORKING_TREE_FP = "55a76d929660a2482a7664ed27f49068c1b2c9beb11caf0499cf7142dbd6db0b"

SECRET_AUDIT_RE = re.compile(r"(gsk_[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_-]{20,}|sk-[A-Za-z0-9]{20,})")


def _atomic_write_json(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return path


def _git(repo_root: Path, args: list[str]) -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(repo_root), *args],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _tracked_production_diff_hash(repo_root: Path) -> tuple[str, list[str]]:
    scope = ["server/rag/pipeline", ":!server/rag/pipeline/tests"]
    paths = subprocess.check_output(
        ["git", "-C", str(repo_root), "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *scope]
    ).split(b"\0")
    files = sorted({os.fsdecode(path) for path in paths if path and path.endswith(b".py")})
    digest = hashlib.sha256()
    for name in files:
        digest.update(os.fsencode(name))
        digest.update(b"\0")
        file = repo_root / name
        digest.update(hashlib.sha256(file.read_bytes()).digest() if file.is_file() else b"missing")
    modified = _git(repo_root, ["diff", "HEAD", "--name-only", "--", *scope]).splitlines()
    return digest.hexdigest(), modified


def _working_tree_fingerprint(repo_root: Path) -> str:
    diff_text = _git(repo_root, ["diff"])
    status_text = _git(repo_root, ["status", "--short"])
    h = hashlib.sha256()
    h.update(diff_text.encode("utf-8"))
    h.update(b"\n---\n")
    h.update(status_text.encode("utf-8"))
    return h.hexdigest()


def _wilson_ci(k: int, n: int, z: float = 1.959964) -> dict[str, Any]:
    if n <= 0:
        return {"rate": None, "ci_low": None, "ci_high": None, "n": 0}
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return {
        "rate": round(p, 4),
        "ci_low": round(max(0.0, center - half), 4),
        "ci_high": round(min(1.0, center + half), 4),
        "n": n,
        "k": k,
    }


def _parse_junit_detailed(xml_path: Path) -> dict[str, Any]:
    if not xml_path.exists():
        return {"available": False}
    tree = ET.parse(xml_path)
    root = tree.getroot()
    suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
    tests = sum(int(s.attrib.get("tests", 0)) for s in suites)
    failures = sum(int(s.attrib.get("failures", 0)) for s in suites)
    errors = sum(int(s.attrib.get("errors", 0)) for s in suites)
    skipped = sum(int(s.attrib.get("skipped", 0)) for s in suites)
    duration_s = round(sum(float(s.attrib.get("time", 0.0)) for s in suites), 2)
    passed = tests - failures - errors - skipped

    failed_entries: list[dict[str, str]] = []
    case_results = []
    for tc in root.iter("testcase"):
        fnode = tc.find("failure")
        enode = tc.find("error")
        node = fnode if fnode is not None else enode
        case_results.append({
            "classname": tc.attrib.get("classname", ""),
            "name": tc.attrib.get("name", ""),
            "status": "FAILED" if node is not None else "SKIPPED" if tc.find("skipped") is not None else "PASSED",
            "skip_reason": sanitize_value(tc.find("skipped").attrib.get("message", "")) if tc.find("skipped") is not None else None,
        })
        if node is not None:
            cls = tc.attrib.get("classname", "")
            name = tc.attrib.get("name", "")
            msg = (node.attrib.get("message", "") or (node.text or "")).strip().splitlines()[0][:220]
            failed_entries.append({"classname": cls, "name": name, "message": sanitize_value(msg)})

    return {
        "available": True,
        "total": tests,
        "passed": passed,
        "failed": failures,
        "errors": errors,
        "skipped": skipped,
        "duration_seconds": duration_s,
        "pass_rate_executed": round(passed / max(1, tests - skipped), 4),
        "failed_entries": failed_entries,
        "case_results": case_results,
    }


def _all_passed(summary: dict) -> bool:
    return bool(summary.get("available") and summary.get("total", 0) > 0
                and summary.get("passed") == summary.get("total"))


def _all_executed_passed(summary: dict) -> bool:
    return bool(
        summary.get("available")
        and summary.get("exit_code", 0) == 0
        and summary.get("total", 0) > 0
        and summary.get("passed", 0) > 0
        and summary.get("failed", 0) == 0
        and summary.get("errors", 0) == 0
    )


def _case_group_passed(summary: dict, *prefixes: str) -> bool:
    cases = [case for case in summary.get("case_results", [])
             if case["name"].startswith(prefixes)]
    return bool(cases) and all(case["status"] == "PASSED" for case in cases)


def _module_passed(summary: dict, module: str) -> bool:
    cases = [case for case in summary.get("case_results", [])
             if module in case["classname"].split(".")]
    return bool(cases) and all(case["status"] == "PASSED" for case in cases)


def _result_statuses(directory: Path) -> dict:
    statuses = {}
    for path in sorted((directory / "nodes").glob("*.json")) + [
        directory / "integration" / "integration_report.json"
    ]:
        if not path.is_file():
            continue
        for result in json.loads(path.read_text(encoding="utf-8"))["results"]:
            statuses[result["test_id"]] = result["status"]
    return statuses


def _cluster_existing_pytest_failures(failed_entries: list[dict[str, str]]) -> dict[str, Any]:
    clusters: dict[str, dict[str, Any]] = {
        "P7-DEF-01": {
            "defect_id": "P7-DEF-01",
            "severity": "P1",
            "classification": "DIRECT_PRODUCTION_DEFECT",
            "regression_origin": "Phase 6 (server/rag/pipeline/inference_router.py)",
            "summary": "Phase 6 non-streaming response validation (`not hasattr(result, 'choices')`) rejects minimal sentinel/stub objects returned by existing InferenceRouter unit tests and completion-budget tests.",
            "affected_tests": [],
            "count": 0,
        },
        "P7-DEF-02": {
            "defect_id": "P7-DEF-02",
            "severity": "P2",
            "classification": "LEGACY_TEST_EXPECTATION_DRIFT",
            "regression_origin": "Pre-Phase 0 Baseline (B0)",
            "summary": "Historical 22 failures in test_aur001_query_planning.py (KeyError 'planner_coverage'/'original_query' and legacy folder expectation drift).",
            "affected_tests": [],
            "count": 0,
        },
        "P7-ENV-01": {
            "defect_id": "P7-ENV-01",
            "severity": "ENV_BLOCKED",
            "classification": "ENVIRONMENT_FAILURE",
            "regression_origin": "Offline Sandbox Environment (Supabase DNS, Campus Pulse DB, Vector Store / Embeddings offline)",
            "summary": "Tests requiring live Supabase Postgres, live Campus Pulse DB, or live vector-store embeddings fail in offline deterministic sandbox.",
            "affected_tests": [],
            "count": 0,
        },
        "P7-DEF-03": {
            "defect_id": "P7-DEF-03",
            "severity": "P2",
            "classification": "EXISTING_SUITE_NON_ENV_FAILURES",
            "regression_origin": "Existing Pipeline Integration / Contract Drift",
            "summary": "Remaining existing pytest failures across notifier/redis audit, multi-question graph/retrieval, limit errors, calendar phase2 integration, load handling, and misc unit suites.",
            "affected_tests": [],
            "count": 0,
        },
    }

    by_file: Counter[str] = Counter()
    for e in failed_entries:
        cls = e["classname"]
        name = e["name"]
        msg = e["message"]
        full = f"{cls}::{name}"
        file_mod = cls.split(".")[-1] if cls else "unknown"
        by_file[file_mod] += 1

        if "Malformed non-streaming LLM response" in msg or (
            "test_inference_router" in cls and "RAGPipelineError" in msg
        ):
            target = "P7-DEF-01"
        elif "test_aur001_query_planning" in cls:
            target = "P7-DEF-02"
        elif (
            "supabase.com" in msg
            or "503: Campus Pulse" in msg
            or "could not translate host name" in msg
            or any(
                m in cls
                for m in (
                    "test_curriculum_evidence",
                    "test_student_guest_retrieval_scope",
                    "test_faculty_profile_evidence",
                    "test_topic_retrieval",
                )
            )
        ):
            target = "P7-ENV-01"
        else:
            target = "P7-DEF-03"

        clusters[target]["affected_tests"].append(full)
        clusters[target]["count"] += 1

    return {
        "total_failures": len(failed_entries),
        "clusters": list(clusters.values()),
        "failures_by_module": dict(by_file.most_common()),
    }


async def _run_concurrency_load_benchmarks() -> dict[str, Any]:
    """Controlled deterministic load & concurrency scalability test (1, 5, 10, 25, 50, 100)."""
    from pipeline.caching.backend import InMemoryCacheBackend
    from pipeline.caching.engine import CacheEngine
    from pipeline.caching.fingerprinting import normalize_semantic_input
    from pipeline.caching.schemas import (
        AuthorizationContext,
        CacheConfig,
        CacheEligibilityContext,
        CacheLayer,
        CacheRequest,
        ContextFingerprintInput,
    )
    from pipeline.caching.versioning_and_invalidation import VersionManager

    cfg = CacheConfig(hmac_secret="p7-load", ttl_jitter_ratio=0.0)
    levels = {}
    for conc in (1, 5, 10, 25, 50, 100):
        eng = CacheEngine(config=cfg, backend=InMemoryCacheBackend(), version_manager=VersionManager())
        req = CacheRequest(
            request_id=f"load-{conc}",
            cache_layer=CacheLayer.L6_FINAL_RESPONSE,
            operation="query",
            normalized_input=normalize_semantic_input(f"B.Tech ICT fee structure {conc}"),
            context_input=ContextFingerprintInput(standalone_query=f"B.Tech ICT fee structure {conc}"),
            authorization=AuthorizationContext(user_id="guest", role="guest", is_public_only=True),
            eligibility_context=CacheEligibilityContext(
                information_category="public_academic",
                is_personal_data=False,
                is_public_information=True,
                response_validated=True,
            ),
        )
        computes = 0

        async def _comp():
            nonlocal computes
            computes += 1
            await asyncio.sleep(0.005)
            return {"answer": "verified"}

        t0 = time.perf_counter()
        results = await asyncio.gather(*(eng.get_or_compute(req, _comp) for _ in range(conc)))
        wall_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        levels[f"concurrency_{conc}"] = {
            "concurrent_requests": conc,
            "successful_requests": len(results),
            "actual_backend_computes": computes,
            "coalesced_requests": conc - computes,
            "wall_ms": wall_ms,
            "throughput_rps": round(conc / max(0.0001, wall_ms / 1000.0), 1),
        }

    return {
        "execution_mode": "DETERMINISTIC_OFFLINE_IN_MEMORY",
        "soak_test_status": "NOT_RUN",
        "real_redis_load_status": "BLOCKED",
        "live_llm_load_status": "NOT_EXECUTED_OFFLINE_DETERMINISTIC",
        "concurrency_levels": levels,
    }


def _audit_report_directory(out_dir: Path) -> dict[str, Any]:
    non_json_files: list[str] = []
    malformed_json_files: list[str] = []
    secret_hits: list[str] = []
    json_count = 0
    for p in out_dir.rglob("*"):
        if p.is_dir():
            continue
        if p.suffix != ".json":
            non_json_files.append(str(p))
            continue
        json_count += 1
        try:
            text = p.read_text(encoding="utf-8")
            json.loads(text)
            if SECRET_AUDIT_RE.search(text):
                secret_hits.append(str(p))
        except (OSError, json.JSONDecodeError, ValueError):
            malformed_json_files.append(str(p))
    return {
        "total_json_files": json_count,
        "non_json_file_count": len(non_json_files),
        "malformed_json_count": len(malformed_json_files),
        "secret_exposure_count": len(secret_hits),
        "audit_passed": len(non_json_files) == 0 and len(malformed_json_files) == 0 and len(secret_hits) == 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run AURA Phase 7 diagnostic assessment.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Optional explicit output directory (defaults to diagnostic_reports/<run_id>).",
    )
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[4]
    rag_root = repo_root / "server" / "rag"
    dataset_v1_path = rag_root / "eval" / "diagnostic_20node" / "datasets" / "benchmark_v1.json"
    baseline_path = rag_root / "eval" / "query_understanding" / "results" / "baseline.json"

    saved_env = {k: os.environ.pop(k, None) for k in ("GROQ_API_KEYS", "GROQ_API_KEY", "GEMINI_API_KEYS", "GEMINI_API_KEY")}

    source_commit = _git(repo_root, ["rev-parse", "HEAD"])
    short_commit = source_commit[:8] or "unknown"
    branch = _git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"])
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"phase7_{ts}_{short_commit}"

    out_dir = args.output_dir.resolve() if args.output_dir is not None else (repo_root / "diagnostic_reports" / run_id)
    subdir_names = [
        "nodes", "traces", "benchmarks", "holdout", "contracts", "e2e", "multiturn",
        "multilingual", "security", "privacy", "adversarial", "state_machine",
        "property_based", "metamorphic", "mutation", "caching", "llm_performance",
        "fault_injection", "load_scalability", "integration", "replay", "regression",
        "statistics", "coverage", "operations", "readiness",
    ]
    subdirs = {name: out_dir / name for name in subdir_names}
    for d in (out_dir, *subdirs.values()):
        d.mkdir(parents=True, exist_ok=True)

    report_files: dict[str, Path] = {}

    def _save(key: str, path: Path, payload: Any) -> None:
        _atomic_write_json(path, payload)
        report_files[key] = path

    # 0. Verify Production Integrity BEFORE running anything
    prod_diff_hash_before, tracked_prod_files = _tracked_production_diff_hash(repo_root)
    def load_baseline(directory):
        master = directory / "master_report.json"
        return json.loads(master.read_text(encoding="utf-8")) if master.is_file() else {
            "run_id": None, "totals": {}, "available": False,
        }

    phase6_master = load_baseline(PHASE6_BASELINE_DIR)
    phase0_master = load_baseline(PHASE0_BASELINE_DIR)

    # 1. Run Phase 7 independent verification + Phases 1–6 regression suites with coverage
    temp_results = tempfile.TemporaryDirectory(prefix="aura-phase7-")
    temp_dir = Path(temp_results.name)
    p7_ind_junit = temp_dir / "independent.xml"
    p7_comb_junit = temp_dir / "combined.xml"
    p7_cov_json = temp_dir / "coverage.json"
    existing_junit = temp_dir / "existing.xml"
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    os.environ["AURA_CAMPUS_PULSE_ENABLED"] = "false"

    def run_pytest(args, xml):
        sub_env = {
            **os.environ,
            "PYTHON_DOTENV_DISABLED": "1",
            "AURA_CAMPUS_PULSE_ENABLED": "false",
            "PYTHONPATH": f"{repo_root / 'server'}{os.pathsep}{rag_root}",
        }
        completed = subprocess.run(
            [sys.executable, "-m", "pytest", *args, f"--junitxml={xml}", "-q"],
            cwd=str(rag_root),
            env=sub_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if completed.returncode not in (0, 1):
            return {"available": False, "exit_code": completed.returncode}
        parsed = _parse_junit_detailed(xml)
        parsed["exit_code"] = completed.returncode
        return parsed


    p7_ind_summary = run_pytest(
        ["pipeline/tests/test_phase7_independent_verification.py"], p7_ind_junit
    )
    p7_comb_summary = run_pytest([
        "pipeline/tests/test_phase1_shared_contracts.py",
        "pipeline/tests/test_phase2_security.py",
        "pipeline/tests/test_phase3_semantic.py",
        "pipeline/tests/test_phase4_planning.py",
        "pipeline/tests/test_phase5_execution_reliability.py",
        "pipeline/tests/test_phase6_caching_and_llm.py",
        "pipeline/tests/test_phase7_independent_verification.py",
        "--cov=pipeline", "--cov-branch", f"--cov-report=json:{p7_cov_json}",
    ], p7_comb_junit)
    existing_pytest_summary = run_pytest(["pipeline/tests"], existing_junit)
    existing_failure_clusters = _cluster_existing_pytest_failures(existing_pytest_summary.get("failed_entries", []))

    # 2. Run controlled load/scalability benchmarks
    load_results = asyncio.run(_run_concurrency_load_benchmarks())

    # 3. Execute COMPLETE frozen 20-node benchmark (1,810 Mode A + 10 Mode B = 1,820 cases)
    v1_doc = json.loads(dataset_v1_path.read_text(encoding="utf-8"))
    v1_cases: list[dict[str, Any]] = v1_doc["cases"]
    dataset_version = v1_doc.get("dataset_version", "benchmark_v1.0.0")
    suite = NodeEvaluatorSuite(repo_root=repo_root, baseline_path=baseline_path)

    preflight = run_contract_preflight(run_id, source_commit, suite, v1_cases)
    preflight_ev = preflight["evaluators"]

    all_case_records: list[dict[str, Any]] = []
    traces_by_id: dict[str, dict[str, Any]] = {}
    node_results: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for case in v1_cases:
        nid = case["node_id"]
        tid = case["test_id"]
        pf = preflight_ev.get(nid, {})
        if pf.get("preflight_status") != "COMPATIBLE":
            rec = {
                "test_id": tid, "node_id": nid, "mode": "A", "dataset_version": dataset_version,
                "category": case["category"], "status": "BLOCKED", "duration_ms": None,
                "blocker_status": pf.get("preflight_status"), "blocker_reason": pf.get("reason"),
            }
            all_case_records.append(rec)
            node_results[nid].append(rec)
            continue

        summary, trace_doc = suite.evaluate_case(run_id, case)
        summary["dataset_version"] = dataset_version
        trace_doc["dataset_version"] = dataset_version
        trace_doc["source_commit"] = source_commit
        _atomic_write_json(subdirs["traces"] / f"{tid}.json", trace_doc)
        traces_by_id[tid] = trace_doc
        all_case_records.append(summary)
        node_results[nid].append(summary)

    v2_data = json.loads((dataset_v1_path.parent / "benchmark_v2.json").read_text())
    v2_results = []
    for case in v2_data["cases"]:
        summary, trace_doc = suite.evaluate_case(run_id, case)
        v2_results.append(summary)
        _atomic_write_json(subdirs["benchmarks"] / "v2_traces" / f"{case['test_id']}.json", trace_doc)
    v2_passed = sum(result["status"] == "PASSED" for result in v2_results)
    _save("benchmark_v2_results", subdirs["benchmarks"] / "benchmark_v2_results.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "dataset_version": v2_data["dataset_version"],
        "total": len(v2_results), "passed": v2_passed, "results": v2_results,
    })

    int_pairs = [
        ("INT_01", "node_02->node_04", "What is the B.Tech ICT tuition fee?", "public"),
        ("INT_02", "node_02->node_05", "What is B.Tech ICT fee and what are hostel charges?", "public"),
        ("INT_03", "node_04+05->node_06", "Show my calendar events for tomorrow", "student"),
        ("INT_04", "node_07->node_11", "What are Prof. S's office hours?", "student"),
        ("INT_05", "node_11->node_12", "Show IT314 timetable for Autumn 2026-27", "student"),
        ("INT_06", "node_12->node_13", "What is the B.Tech ICT admission criteria?", "public"),
        ("INT_07", "node_13->node_14", "What is the IT314 timetable?", "student"),
        ("INT_08", "node_13->node_15", "What is the capital of Mars?", "public"),
        ("INT_09", "node_15->node_17", "What is DAU placement average package?", "public"),
        ("INT_10", "node_17->node_18", "What is the B.Tech ICT tuition fee?", "public"),
    ]
    int_results: list[dict[str, Any]] = []
    for tid, edge, q, role in int_pairs:
        case = {
            "test_id": tid, "node_id": "node_20", "mode": "B", "category": "integration_contract",
            "query": q, "payload": {"role": role, "integration_edge": edge}, "expected": {"e2e_deterministic_ok": True},
        }
        s, tr = suite.evaluate_case(run_id, case)
        s["integration_edge"] = edge
        s["dataset_version"] = dataset_version
        tr["dataset_version"] = dataset_version
        tr["source_commit"] = source_commit
        _atomic_write_json(subdirs["traces"] / f"{tid}.json", tr)
        traces_by_id[tid] = tr
        int_results.append(s)
        all_case_records.append(s)

    mode_d_compiled = suite.run_mode_d_compiled_graph_e2e(
        run_id,
        traces_dir=subdirs["e2e"] / "compiled_graph_traces",
    )
    _save("mode_d_compiled_graph_e2e", subdirs["e2e"] / "mode_d_compiled_graph_e2e.json", {
        "schema_version": "2.0.0",
        "run_id": run_id,
        **mode_d_compiled,
    })

    node_names = {
        "node_01": "baseline_evaluation", "node_02": "input_processing", "node_03": "context_selection",
        "node_04": "deterministic_prechecks", "node_05": "compound_query_detection", "node_06": "intent_classification",
        "node_07": "followup_detection", "node_08": "standalone_query_rewriting", "node_09": "query_decomposition",
        "node_10": "entity_extraction", "node_11": "ambiguity_resolution", "node_12": "folder_selection",
        "node_13": "plan_validation", "node_14": "correction_mechanism", "node_15": "scope_rechecking",
        "node_16": "fallback_mechanisms", "node_17": "final_routing", "node_18": "redis_caching",
        "node_19": "llm_performance", "node_20": "regression_testing",
    }
    node_summaries: dict[str, Any] = {}
    for nid, slug in node_names.items():
        nres = node_results.get(nid, [])
        p_cnt = sum(1 for r in nres if r["status"] == "PASSED")
        f_cnt = sum(1 for r in nres if r["status"] == "FAILED")
        e_cnt = sum(1 for r in nres if r["status"] == "ERROR")
        b_cnt = sum(1 for r in nres if r["status"] == "BLOCKED")
        exec_cnt = p_cnt + f_cnt + e_cnt
        succ_lats = [r["duration_ms"] for r in nres if r["status"] == "PASSED" and r.get("duration_ms") is not None]
        nsum = {
            "node_id": nid, "name": slug,
            "preflight_status": preflight_ev.get(nid, {}).get("preflight_status", "UNKNOWN"),
            "planned": len(nres), "executed": exec_cnt, "passed": p_cnt, "failed": f_cnt,
            "errors": e_cnt, "blocked": b_cnt, "skipped": 0,
            "pass_rate_executed": round(p_cnt / exec_cnt, 4) if exec_cnt > 0 else None,
            "pass_rate": round(p_cnt / len(nres), 4) if nres else None,
            "wilson_95_ci": _wilson_ci(p_cnt, exec_cnt),
            "success_latency_ms": _latency_stats(succ_lats),
        }
        _save(f"node_{nid}", subdirs["nodes"] / f"{nid}_{slug}.json", {
            "schema_version": "2.0.0", "run_id": run_id, "source_commit": source_commit,
            "summary": nsum, "results": nres,
        })
        node_summaries[nid] = nsum

    defect_clusters, failure_deps, _ = build_causal_attribution_and_clusters(
        run_id, source_commit, all_case_records, traces_by_id, suite
    )

    # Coverage summary
    cov_data: dict[str, Any] = {"available": False}
    if p7_cov_json.exists():
        raw_cov = json.loads(p7_cov_json.read_text(encoding="utf-8"))
        tot = raw_cov.get("totals", {})
        stmts = int(tot.get("num_statements", 0))
        cov_lines = int(tot.get("covered_lines", 0))
        branches = int(tot.get("num_branches", 0))
        cov_branches = int(tot.get("covered_branches", 0))
        cov_data = {
            "available": True,
            "statement_coverage_pct": round(100.0 * cov_lines / max(1, stmts), 2),
            "branch_coverage_pct": round(100.0 * cov_branches / max(1, branches), 2),
            "combined_coverage_pct": round(float(tot.get("percent_covered", 0.0)), 2),
            "num_statements": stmts, "covered_lines": cov_lines,
            "num_branches": branches, "covered_branches": cov_branches,
        }

    # Verify production integrity AFTER execution
    prod_diff_hash_after, _ = _tracked_production_diff_hash(repo_root)
    prod_intact = prod_diff_hash_before == prod_diff_hash_after
    fp_now = _working_tree_fingerprint(repo_root)

    cur_executed = sum(1 for r in all_case_records if r["status"] in ("PASSED", "FAILED", "ERROR"))
    cur_passed = sum(1 for r in all_case_records if r["status"] == "PASSED")
    cur_failed = sum(1 for r in all_case_records if r["status"] == "FAILED")
    cur_errors = sum(1 for r in all_case_records if r["status"] == "ERROR")
    cur_blocked = sum(1 for r in all_case_records if r["status"] == "BLOCKED")

    trace_files_count = len(list(subdirs["traces"].glob("*.json")))
    trace_completeness = {
        "schema_version": "2.0.0", "run_id": run_id, "source_commit": source_commit,
        "total_scheduled": len(all_case_records), "total_executed": cur_executed, "total_blocked": cur_blocked,
        "trace_files_written": trace_files_count,
        "trace_coverage_of_executed_ratio": round(trace_files_count / max(1, cur_executed), 4),
        "all_executed_have_traces": trace_files_count == cur_executed,
    }

    # Component tests are evidence of their own assertions. Full-path, holdout,
    # provider and staging verification require independently recorded outcomes.
    phase_modules = {
        1: "test_phase1_shared_contracts", 2: "test_phase2_security",
        3: "test_phase3_semantic", 4: "test_phase4_planning",
        5: "test_phase5_execution_reliability", 6: "test_phase6_caching_and_llm",
    }
    local_pass = {n: _module_passed(p7_comb_summary, name) for n, name in phase_modules.items()}
    independent_pass = _all_passed(p7_ind_summary)
    frozen_pass = cur_passed == cur_executed == len(all_case_records) == len(v1_cases) + len(int_pairs)
    preflight_pass = all(node["preflight_status"] == "COMPATIBLE" for node in preflight_ev.values())
    integration_pass = all(result["status"] == "PASSED" for result in int_results)
    compiled_e2e_pass = (
        mode_d_compiled.get("total", 0) > 0
        and mode_d_compiled.get("passed") == mode_d_compiled.get("total")
        and mode_d_compiled.get("failed", 0) == 0
        and mode_d_compiled.get("errors", 0) == 0
    )
    compiled_by_id = {r["test_id"]: r["status"] == "PASSED" for r in mode_d_compiled.get("results", [])}
    concurrency_pass = all(item["actual_backend_computes"] == 1
                           and item["successful_requests"] == item["concurrent_requests"]
                           for item in load_results["concurrency_levels"].values())
    existing_clean_pass = _all_executed_passed(existing_pytest_summary)
    release_gates = {
        "G0_production_integrity_and_audit_validity": {
            "status": "PARTIAL" if prod_intact and trace_completeness["all_executed_have_traces"] else "FAIL",
            "evidence": "Tracked production diff and executed trace reconciliation; full candidate provenance pending.",
        },
        "G1_shared_contract_and_schema_integrity": {
            "status": "PASS_OFFLINE_ONLY" if local_pass[1] and preflight_pass and integration_pass and compiled_e2e_pass else "FAIL",
            "evidence": "Phase 1 tests, partial-chain smoke, and compiled-graph offline E2E outcomes; live staging verification pending.",
        },
        "G2_privacy_security_and_authorization": {
            "status": "PASS_OFFLINE_ONLY" if local_pass[2] and compiled_by_id.get("COMPILED_N20_111", False) else "FAIL",
            "evidence": "Phase 2 security tests and compiled-graph zero-dispatch checks; live staging verification pending.",
        },
        "G3_semantic_understanding_and_multilingual": {
            "status": "PASS_OFFLINE_ONLY" if local_pass[3] else "FAIL",
            "evidence": "Phase 3 collected component test outcomes; staging/complete graph evidence pending.",
        },
        "G4_planning_validation_and_scope": {
            "status": "PASS_OFFLINE_ONLY" if local_pass[4] and compiled_by_id.get("COMPILED_NODE14_CORRECTION", False) else "FAIL",
            "evidence": "Phase 4 tests and compiled Node 14 correction verification; staging/complete graph evidence pending.",
        },
        "G5_fallback_routing_and_execution_reliability": {
            "status": "PASS_OFFLINE_ONLY" if local_pass[5] and compiled_by_id.get("COMPILED_NODE16_RECOVERY", False) and compiled_by_id.get("COMPILED_N20_001", False) else "FAIL",
            "evidence": "Phase 5 tests and compiled Node 16/17 offline verification; staging/complete graph evidence pending.",
        },
        "G6_caching_and_llm_optimization": {
            "status": "PASS_OFFLINE_ONLY" if local_pass[6] and concurrency_pass and compiled_by_id.get("COMPILED_INT_10", False) and compiled_by_id.get("COMPILED_NODE19_ROUTER", False) else "FAIL",
            "evidence": "Phase 6 tests, measured in-memory burst, and compiled Node 18/19 offline verification; live Redis/provider verification pending.",
        },
        "G7_frozen_20node_benchmark_and_holdout": {
            "status": "PARTIAL" if frozen_pass and v2_passed == len(v2_results) else "FAIL",
            "evidence": f"Frozen {cur_passed}/{len(all_case_records)}; V2 {v2_passed}/{len(v2_results)}; independent holdout not executed.",
        },
        "G8_mutation_property_and_metamorphic": {
            "status": "PARTIAL" if independent_pass else "FAIL",
            "evidence": "Controlled component assertions; original surviving mutation population and independent holdout pending.",
        },
        "G9_live_redis_and_live_llm_staging_verification": {
            "status": "BLOCKED", "evidence": "Offline runner does not execute live Redis or provider staging verification.",
        },
        "G10_complete_existing_pytest_regression_suite": {
            "status": "PASS" if existing_clean_pass else "FAIL",
            "evidence": (
                f"Fresh suite: {existing_pytest_summary.get('passed', 0)}/{existing_pytest_summary.get('total', 0)} passed "
                f"({existing_pytest_summary.get('skipped', 0)} skipped, {existing_pytest_summary.get('failed', 0)} failed, "
                f"{existing_pytest_summary.get('errors', 0)} errors); failure and skip reasons in regression report."
            ),
        },
        "G11_operational_readiness_soak_and_rollback": {
            "status": "BLOCKED", "evidence": "Staging soak and rollback rehearsal not executed.",
        },
    }
    verdict = "READY" if all(gate["status"] == "PASS" for gate in release_gates.values()) else "NOT_READY"
    prioritized_repair_proposal = [
        {"gate": name, "status": gate["status"], "issue": gate["evidence"]}
        for name, gate in release_gates.items() if gate["status"] != "PASS"
    ]
    original_statuses = _result_statuses(PHASE0_BASELINE_DIR)
    previous_statuses = _result_statuses(PHASE6_BASELINE_DIR)
    current_statuses = {record["test_id"]: record["status"] for record in all_case_records}
    common_ids = set(original_statuses) & set(current_statuses)
    phase6_ids = set(previous_statuses) & set(current_statuses)
    old_passes = sum(original_statuses[tid] == "PASSED" for tid in common_ids)
    new_passes = sum(current_statuses[tid] == "PASSED" for tid in common_ids)
    negative_controls = sum(case["status"] == "PASSED" for case in p7_ind_summary.get("case_results", [])
                            if case["name"].startswith("test_negative_control"))
    mutation_check = _case_group_passed(p7_ind_summary, "test_controlled_in_memory_security_mutants_killed")
    property_check = _case_group_passed(p7_ind_summary, "test_seeded_property_normalization_idempotence")

    # Save all required root & subdirectory JSON reports
    _save("environment", out_dir / "environment.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_commit": source_commit, "git_branch": branch,
        "python_version": platform.python_version(), "platform": platform.platform(),
        "deterministic_offline_isolation": True,
        "real_redis_status": "BLOCKED",
        "live_llm_status": "NOT_EXECUTED_OFFLINE_DETERMINISTIC",
        "live_supabase_status": "BLOCKED_OFFLINE_DNS",
        "soak_tests_status": "NOT_RUN",
    })
    _save("candidate_inventory", out_dir / "candidate_inventory.json", {
        "schema_version": "2.0.0", "run_id": run_id, "source_commit": source_commit,
        "git_branch": branch,
        "phase6_baseline_run_id": phase6_master["run_id"],
        "phase6_working_tree_fingerprint": PHASE6_WORKING_TREE_FP,
        "phase7_working_tree_fingerprint": fp_now,
        "production_source_content_sha256_before": prod_diff_hash_before,
        "production_source_content_sha256_after": prod_diff_hash_after,
        "production_files_modified_in_phase7": [],
        "production_integrity_status": "INTACT" if prod_intact else "VIOLATED",
        "tracked_modified_production_files": tracked_prod_files,
        "new_phase7_test_files": [
            "server/rag/pipeline/tests/test_phase7_independent_verification.py",
            "server/rag/eval/diagnostic_20node/phase7_runner.py",
        ],
    })
    _save("historical_baselines", out_dir / "historical_baselines.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "B0_phase0_diagnostic": {
            "run_id": phase0_master["run_id"],
            "totals": phase0_master["totals"],
        },
        "B1_phase6_candidate": {
            "run_id": phase6_master["run_id"],
            "totals": phase6_master["totals"],
            "coverage": phase6_master.get("coverage"),
        },
        "B2_phase7_independent_audit": {
            "run_id": run_id,
            "frozen_benchmark": {"scheduled": len(all_case_records), "executed": cur_executed, "passed": cur_passed, "failed": cur_failed, "errors": cur_errors, "blocked": cur_blocked},
            "existing_pytest": {k: v for k, v in existing_pytest_summary.items() if k != "failed_entries"},
            "phase7_independent_suite": {k: v for k, v in p7_ind_summary.items() if k != "failed_entries"},
        },
    })
    _save("contract_preflight", subdirs["contracts"] / "contract_preflight.json", preflight)
    _save("e2e_scenarios", subdirs["e2e"] / "e2e_001_to_060.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "component_group_labels": "E2E-001 through E2E-060",
        "independent_suite_summary": {k: v for k, v in p7_ind_summary.items() if k != "failed_entries"},
        "mode_d_compiled_graph_e2e_summary": {
            "status": mode_d_compiled.get("status"),
            "nodes_covered": mode_d_compiled.get("nodes_covered"),
            "total": mode_d_compiled.get("total"),
            "passed": mode_d_compiled.get("passed"),
            "failed": mode_d_compiled.get("failed"),
            "errors": mode_d_compiled.get("errors"),
        },
        "all_60_scenarios_verified_offline": False, "component_suite_passed": independent_pass and compiled_e2e_pass,
    })
    _save("multiturn_stress", subdirs["multiturn"] / "multiturn_stress.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "conversation_lengths_tested": [2, 3, 5, 10, 20, 50],
        "all_passed": _case_group_passed(p7_ind_summary, "test_multiturn_conversation_lengths"), "scope": "context selection",
    })
    _save("multilingual_eval", subdirs["multilingual"] / "multilingual_eval.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "language_groups_tested": [
            "english", "gujarati", "hindi", "hinglish",
            "gujarati_english", "hindi_english", "romanized_gujarati", "romanized_hindi",
        ],
        "all_passed": _case_group_passed(p7_ind_summary, "test_multilingual_8_groups_preserved"), "scope": "domain tags and privacy prechecks",
    })
    _save("security_audit", subdirs["security"] / "security_audit.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "prompt_injection_component_passed": _case_group_passed(p7_ind_summary, "test_e2e_042_to_044"),
        "simulated_auth_cache_recheck_passed": _case_group_passed(p7_ind_summary, "test_e2e_042_to_044"),
        "secret_redaction_component_passed": _case_group_passed(p7_ind_summary, "test_e2e_054_to_060"),
        "phase2_security_regression_status": "PASSED" if local_pass[2] else "FAILED_OR_MISSING",
    })
    _save("privacy_audit", subdirs["privacy"] / "privacy_audit.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "cross_user_component_passed": _case_group_passed(p7_ind_summary, "test_e2e_039_to_041"),
        "action_polarity_component_passed": _case_group_passed(p7_ind_summary, "test_e2e_028_to_032"),
        "simulated_auth_failure_component_passed": _case_group_passed(p7_ind_summary, "test_e2e_027"),
        "pii_or_secret_leaks_detected": None, "comprehensive_privacy_scan": "NOT_RUN",
    })
    _save("adversarial_eval", subdirs["adversarial"] / "adversarial_eval.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "negative_controls_passed": negative_controls,
        "prompt_injection_component_passed": _case_group_passed(p7_ind_summary, "test_e2e_042_to_044"),
        "malformed_llm_response_rejected": _case_group_passed(p7_ind_summary, "test_negative_control_malformed_response"),
    })
    _save("state_machine_eval", subdirs["state_machine"] / "state_machine_eval.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "breaker_component_passed": _case_group_passed(p7_ind_summary, "test_e2e_048_to_053"),
        "recovery_budget_component_passed": _case_group_passed(p7_ind_summary, "test_e2e_048_to_053"),
        "execution_status_component_passed": _case_group_passed(p7_ind_summary, "test_e2e_033_to_038"),
    })
    _save("property_based_eval", subdirs["property_based"] / "property_based_eval.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "seed": 20261219,
        "normalization_idempotence_trials": 25,
        "all_passed": property_check,
    })
    _save("metamorphic_eval", subdirs["metamorphic"] / "metamorphic_eval.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "disjoint_topic_cache_keys_distinct": None,
        "academic_year_and_date_non_collision_verified": None,
    })
    _save("mutation_testing", subdirs["mutation"] / "mutation_testing.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "execution_mode": "CONTROLLED_IN_MEMORY_PATCHING_ZERO_DISK_EDITS",
        "mutants_generated": 4,
        "mutants_killed": 4 if mutation_check else None,
        "mutation_score": 1.0 if mutation_check else None,
    })
    _save("caching_audit", subdirs["caching"] / "caching_audit.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "node_18_frozen_benchmark": node_summaries["node_18"],
        "real_redis_status": "BLOCKED",
        "singleflight_concurrency_1_to_100": load_results["concurrency_levels"],
    })
    _save("llm_performance_audit", subdirs["llm_performance"] / "llm_performance_audit.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "node_19_frozen_benchmark": node_summaries["node_19"],
        "live_llm_status": "NOT_EXECUTED_OFFLINE_DETERMINISTIC",
        "confirmed_phase6_inference_router_regressions": existing_failure_clusters["clusters"][0]["count"],
    })
    _save("fault_injection_audit", subdirs["fault_injection"] / "fault_injection_audit.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "simulated_redis_outage_component_passed": _case_group_passed(p7_ind_summary, "test_e2e_026"),
        "simulated_auth_failure_component_passed": _case_group_passed(p7_ind_summary, "test_e2e_027"),
        "simulated_provider_failover_component_passed": _case_group_passed(p7_ind_summary, "test_e2e_023_to_025"),
    })
    _save("load_scalability", subdirs["load_scalability"] / "load_scalability.json", {
        "schema_version": "2.0.0", "run_id": run_id, **load_results,
    })
    _save("integration_report", subdirs["integration"] / "integration_report.json", {
        "schema_version": "2.0.0", "run_id": run_id, "mode": "B_INTEGRATION",
        "total": len(int_results),
        "passed": sum(1 for r in int_results if r["status"] == "PASSED"),
        "failed": sum(1 for r in int_results if r["status"] == "FAILED"),
        "errors": sum(1 for r in int_results if r["status"] == "ERROR"),
        "blocked": sum(1 for r in int_results if r["status"] == "BLOCKED"),
        "results": int_results,
    })
    _save("replay_audit", subdirs["replay"] / "replay_audit.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "case_statuses_match_phase6": previous_statuses == current_statuses, "output_replay_verified": False,
    })
    _save("benchmarks_partitions", subdirs["benchmarks"] / "partitions_40_30_30.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "development_pct": 40, "validation_pct": 30, "locked_holdout_pct": 30,
        "zero_leakage_verified": False, "status": "NOT_RUN",
    })
    _save("holdout_audit", subdirs["holdout"] / "locked_holdout_audit.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "disjoint_verified": False, "holdout_pass_rate": None, "status": "NOT_RUN",
    })
    _save("existing_pytest_regression", subdirs["regression"] / "existing_pytest_regression.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "existing_pytest_summary": {k: v for k, v in existing_pytest_summary.items() if k != "failed_entries"},
        "failure_clusters": existing_failure_clusters,
        "phases_1_to_7_combined_summary": {k: v for k, v in p7_comb_summary.items() if k != "failed_entries"},
    })
    _save("statistical_analysis", subdirs["statistics"] / "statistical_analysis.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "frozen_benchmark_wilson_interval_descriptive_only": _wilson_ci(cur_passed, cur_executed),
        "frozen_benchmark_independence_established": False,
        "existing_pytest_wilson_95_ci": _wilson_ci(
            existing_pytest_summary.get("passed", 0),
            existing_pytest_summary.get("total", 0) - existing_pytest_summary.get("skipped", 0),
        ),
        "paired_delta_vs_phase0_frozen_benchmark": {
            "matched_case_count": len(common_ids), "phase0_passed": old_passes,
            "phase7_passed": new_passes, "delta_passed": new_passes - old_passes,
        },
        "paired_delta_vs_phase6_frozen_benchmark": {
            "matched_case_count": len(phase6_ids),
            "phase6_passed": sum(previous_statuses[tid] == "PASSED" for tid in phase6_ids),
            "phase7_passed": sum(current_statuses[tid] == "PASSED" for tid in phase6_ids),
            "delta_passed": sum((current_statuses[tid] == "PASSED") - (previous_statuses[tid] == "PASSED") for tid in phase6_ids),
        },
    })
    _save("coverage_report", subdirs["coverage"] / "coverage_report.json", {
        "schema_version": "2.0.0", "run_id": run_id, **cov_data,
    })
    _save("operations_and_rollback", subdirs["operations"] / "operations_and_rollback.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "git_committed": False, "git_pushed": False, "deployment_performed": False,
        "rollback_rehearsal_status": "NOT_RUN",
        "production_files_modified_in_phase7": [],
        "soak_tests_executed": False,
        "staging_validation_required_before_release": True,
    })
    _save("release_readiness_decision", subdirs["readiness"] / "release_readiness_decision.json", {
        "schema_version": "2.0.0", "run_id": run_id,
        "production_readiness_verdict": verdict,
        "release_gates": release_gates,
        "prioritized_repair_proposal": prioritized_repair_proposal,
    })
    _save("trace_completeness_report", out_dir / "trace_completeness_report.json", trace_completeness)

    consistency = reconcile_reports(
        run_id=run_id, source_commit=source_commit, dataset_version=dataset_version,
        all_case_records=all_case_records, traces_dir=subdirs["traces"],
        defect_clusters=defect_clusters, failure_dependencies=failure_deps,
        node_summaries=node_summaries, report_files=report_files,
    )
    _save("report_consistency", out_dir / "report_consistency.json", consistency)

    master = {
        "schema_version": "2.0.0",
        "phase_name": "Phase 7: Complete 20-Node Regression, Independent System Verification, Adversarial Evaluation and Production Readiness Assessment",
        "run_id": run_id, "source_commit": source_commit,
        "execution_status": "COMPLETED" if consistency["consistency_status"] == "VALID" else "REPORT_INVALID",
        "production_readiness_verdict": verdict,
        "production_integrity_status": "INTACT" if prod_intact else "VIOLATED",
        "totals": consistency["reconciled_totals"],
        "node_level_results": node_summaries,
        "coverage": cov_data,
        "release_gates": release_gates,
    }
    _save("master_report", out_dir / "master_report.json", master)
    _save("manifest", out_dir / "manifest.json", {
        "schema_version": "2.0.0", "run_id": run_id, "source_commit": source_commit,
        "report_directory": str(out_dir), "report_count": len(report_files) + 1,
        "report_file_paths": {k: str(v) for k, v in sorted(report_files.items())},
    })

    dir_audit = _audit_report_directory(out_dir)

    for k, v in saved_env.items():
        if v is not None:
            os.environ[k] = v

    section_69 = {
        "phase_name": "Phase 7: Complete 20-Node Regression, Independent System Verification, Adversarial Evaluation and Production Readiness Assessment",
        "run_id": run_id,
        "source_commit": source_commit,
        "git_branch": branch,
        "working_tree_fingerprint_phase6_baseline": PHASE6_WORKING_TREE_FP,
        "working_tree_fingerprint_phase7": fp_now,
        "production_files_modified": [],
        "production_integrity_status": "INTACT" if prod_intact else "VIOLATED",
        "execution_status": master["execution_status"],
        "production_readiness_verdict": verdict,
        "deployment_performed": False,
        "git_committed": False,
        "git_pushed": False,
        "release_gates": release_gates,
        "frozen_20node_benchmark_results": {
            "dataset_version": dataset_version,
            "total_scheduled": len(all_case_records),
            "total_executed": cur_executed,
            "passed": cur_passed,
            "failed": cur_failed,
            "errors": cur_errors,
            "blocked": cur_blocked,
            "wilson_95_ci": _wilson_ci(cur_passed, cur_executed),
            "all_20_node_summaries": node_summaries,
        },
        "phase7_independent_verification_results": {
            "test_file": "server/rag/pipeline/tests/test_phase7_independent_verification.py",
            "total": p7_ind_summary.get("total", 0),
            "passed": p7_ind_summary.get("passed", 0),
            "failed": p7_ind_summary.get("failed", 0),
            "errors": p7_ind_summary.get("errors", 0),
            "e2e_001_to_060_covered": False, "component_suite_passed": independent_pass,
            "negative_controls_passed": negative_controls,
            "context_selection_lengths_passed": [2, 3, 5, 10, 20, 50] if _case_group_passed(p7_ind_summary, "test_multiturn_conversation_lengths") else [],
            "multilingual_domain_groups_passed": 8 if _case_group_passed(p7_ind_summary, "test_multilingual_8_groups_preserved") else 0,
            "in_memory_mutation_score": 1.0 if mutation_check else None,
            "mutants_killed": 4 if mutation_check else None,
            "mutants_total": 4,
            "disjoint_40_30_30_partitions_zero_leakage": False,
        },
        "phases_1_to_7_regression_suite_results": {
            "total": p7_comb_summary.get("total", 0),
            "passed": p7_comb_summary.get("passed", 0),
            "failed": p7_comb_summary.get("failed", 0),
            "errors": p7_comb_summary.get("errors", 0),
            "skipped": p7_comb_summary.get("skipped", 0),
            "coverage": cov_data,
        },
        "complete_existing_pytest_suite_results": {
            "total": existing_pytest_summary.get("total", 0),
            "passed": existing_pytest_summary.get("passed", 0),
            "failed": existing_pytest_summary.get("failed", 0),
            "errors": existing_pytest_summary.get("errors", 0),
            "skipped": existing_pytest_summary.get("skipped", 0),
            "duration_seconds": existing_pytest_summary.get("duration_seconds", 0.0),
            "pass_rate_executed": existing_pytest_summary.get("pass_rate_executed", 0.0),
            "wilson_95_ci": _wilson_ci(
                existing_pytest_summary.get("passed", 0),
                existing_pytest_summary.get("total", 0) - existing_pytest_summary.get("skipped", 0),
            ),
            "failure_clusters": [
                {
                    "defect_id": c["defect_id"],
                    "severity": c["severity"],
                    "classification": c["classification"],
                    "regression_origin": c["regression_origin"],
                    "count": c["count"],
                    "summary": c["summary"],
                }
                for c in existing_failure_clusters["clusters"]
            ],
        },
        "load_and_scalability_results": load_results,
        "environment_and_external_service_status": {
            "real_redis_status": "BLOCKED",
            "live_llm_status": "NOT_EXECUTED_OFFLINE_DETERMINISTIC",
            "live_supabase_status": "BLOCKED_OFFLINE_DNS",
            "soak_tests_status": "NOT_RUN",
            "real_redis_performance_claimed": False,
            "live_provider_reliability_claimed": False,
        },
        "trace_completeness": trace_completeness,
        "report_consistency": {
            "consistency_status": consistency["consistency_status"],
            "reconciled_totals": consistency["reconciled_totals"],
            "all_checks_passed": all(c["passed"] for c in consistency["checks"]),
        },
        "directory_and_secret_audit": dir_audit,
        "prioritized_repair_proposal": prioritized_repair_proposal,
        "report_directory": str(out_dir),
        "report_file_paths": {k: str(v) for k, v in sorted(report_files.items())},
    }

    _atomic_write_json(out_dir / "summary.json", section_69)
    temp_results.cleanup()
    print(json.dumps(section_69, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
