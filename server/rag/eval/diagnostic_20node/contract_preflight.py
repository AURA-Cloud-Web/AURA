"""Phase 0A & 0B: Production API Contract Inventory & Mandatory Preflight Verification.

Performs live source inspection and runtime introspection across all 20 AURA logical nodes,
then runs a minimal representative smoke test per diagnostic evaluator before benchmark execution.
Strictly read-only against production code.
"""

from __future__ import annotations

import importlib
import inspect
import os
import time
import traceback
from dataclasses import is_dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# Authoritative mapping of the 20 logical nodes to their production contracts
NODE_CONTRACT_SPECS: List[Dict[str, Any]] = [
    {
        "node_id": "node_01",
        "name": "Baseline Evaluation",
        "module": "eval.query_understanding.baseline_runner",
        "symbols": [],
        "execution_boundary": "offline_benchmark",
        "evaluator": "NodeEvaluatorSuite._eval_node_01",
        "dependencies": ["eval/query_understanding/results/baseline.json"],
    },
    {
        "node_id": "node_02",
        "name": "Input Processing",
        "module": "pipeline.input_processing.processor",
        "symbols": ["process_input"],
        "schema_module": "pipeline.input_processing.schemas",
        "schema_symbols": ["ProcessedQuery", "InputValidationError"],
        "execution_boundary": "deterministic_sync",
        "evaluator": "NodeEvaluatorSuite._eval_node_02",
        "dependencies": [],
    },
    {
        "node_id": "node_03",
        "name": "Context Selection",
        "module": "pipeline.memory.context_selection.context_packer",
        "symbols": ["pack_context"],
        "schema_module": "pipeline.memory.context_selection.schemas",
        "schema_symbols": ["SelectedTurn"],
        "extra_modules": [("pipeline.memory.history_hygiene", ["safe_history", "is_failed_reply"])],
        "execution_boundary": "deterministic_sync",
        "evaluator": "NodeEvaluatorSuite._eval_node_03",
        "dependencies": [],
    },
    {
        "node_id": "node_04",
        "name": "Deterministic Prechecks",
        "module": "pipeline.prechecks.precheck_engine",
        "symbols": ["run_prechecks"],
        "schema_module": "pipeline.prechecks.schemas",
        "schema_symbols": ["PreCheckRequest", "PreCheckResult", "PreCheckStatus", "PrivacyStatus", "RouteHint"],
        "extra_modules": [("pipeline.prechecks.result_validator", ["validate_result"])],
        "execution_boundary": "deterministic_sync",
        "evaluator": "NodeEvaluatorSuite._eval_node_04",
        "dependencies": ["node_02"],
    },
    {
        "node_id": "node_05",
        "name": "Compound Query Detection",
        "module": "pipeline.compound_detection.compound_engine",
        "symbols": ["analyze_compound_query"],
        "schema_module": "pipeline.compound_detection.schemas",
        "schema_symbols": ["CompoundAnalysis"],
        "execution_boundary": "deterministic_sync",
        "evaluator": "NodeEvaluatorSuite._eval_node_05",
        "dependencies": ["node_02", "node_04"],
    },
    {
        "node_id": "node_06",
        "name": "Intent Classification",
        "module": "pipeline.intent_planning.intent_engine",
        "symbols": ["build_plan"],
        "schema_module": "pipeline.understanding.schemas",
        "schema_symbols": ["ResolvedQuestion", "UnderstandingResult", "FollowUpType"],
        "extra_modules": [("pipeline.intent_planning.classification", ["classify_local"])],
        "execution_boundary": "deterministic_sync",
        "evaluator": "NodeEvaluatorSuite._eval_node_06",
        "dependencies": ["node_02", "node_04", "node_05"],
    },
    {
        "node_id": "node_07",
        "name": "Follow-up Detection",
        "module": "pipeline.understanding.engine",
        "symbols": ["QueryUnderstandingEngine"],
        "schema_module": "pipeline.understanding.semantic_schemas",
        "schema_symbols": ["UnderstandingInput", "UnderstandingOutput", "HistoryMessage", "AuthorizationScope"],
        "execution_boundary": "hybrid_deterministic_or_llm",
        "evaluator": "NodeEvaluatorSuite._eval_node_07",
        "dependencies": ["node_02", "node_03"],
    },
    {
        "node_id": "node_08",
        "name": "Standalone Query Rewriting",
        "module": "pipeline.understanding.engine",
        "symbols": ["QueryUnderstandingEngine"],
        "schema_module": "pipeline.understanding.semantic_schemas",
        "schema_symbols": ["UnderstandingInput", "UnderstandingOutput"],
        "execution_boundary": "hybrid_deterministic_or_llm",
        "evaluator": "NodeEvaluatorSuite._eval_node_08",
        "dependencies": ["node_02", "node_07"],
    },
    {
        "node_id": "node_09",
        "name": "Query Decomposition",
        "module": "pipeline.understanding.engine",
        "symbols": ["QueryUnderstandingEngine"],
        "schema_module": "pipeline.understanding.semantic_schemas",
        "schema_symbols": ["InformationRequirement", "DependencyEdge", "DecompositionLimits"],
        "execution_boundary": "hybrid_deterministic_or_llm",
        "evaluator": "NodeEvaluatorSuite._eval_node_09",
        "dependencies": ["node_02", "node_08"],
    },
    {
        "node_id": "node_10",
        "name": "Entity Extraction",
        "module": "pipeline.understanding.engine",
        "symbols": ["QueryUnderstandingEngine"],
        "schema_module": "pipeline.retrieval.course_codes",
        "schema_symbols": ["referenced_codes"],
        "execution_boundary": "hybrid_deterministic_or_llm",
        "evaluator": "NodeEvaluatorSuite._eval_node_10",
        "dependencies": ["node_02", "node_09"],
    },
    {
        "node_id": "node_11",
        "name": "Ambiguity Resolution",
        "module": "pipeline.ambiguity.engine",
        "symbols": ["AmbiguityResolutionEngine"],
        "schema_module": "pipeline.ambiguity.schemas",
        "schema_symbols": ["AmbiguityResolutionInput", "AmbiguityResolutionResult"],
        "execution_boundary": "deterministic_sync",
        "evaluator": "NodeEvaluatorSuite._eval_node_11",
        "dependencies": ["node_07", "node_08", "node_09", "node_10"],
    },
    {
        "node_id": "node_12",
        "name": "Folder Selection",
        "module": "pipeline.folder_selection.engine",
        "symbols": ["FolderSelectionEngine"],
        "schema_module": "pipeline.folder_selection.schemas",
        "schema_symbols": ["FolderSelectionInput", "FolderSelectionResult"],
        "execution_boundary": "deterministic_sync",
        "evaluator": "NodeEvaluatorSuite._eval_node_12",
        "dependencies": ["node_10", "node_11"],
    },
    {
        "node_id": "node_13",
        "name": "Plan Validation",
        "module": "pipeline.plan_validation.engine",
        "symbols": ["PlanValidationEngine"],
        "schema_module": "pipeline.plan_validation.schemas",
        "schema_symbols": ["PlanValidationInput", "PlanValidationResult"],
        "execution_boundary": "deterministic_sync",
        "evaluator": "NodeEvaluatorSuite._eval_node_13",
        "dependencies": ["node_11", "node_12"],
    },
    {
        "node_id": "node_14",
        "name": "Correction Mechanism",
        "module": "pipeline.correction.engine",
        "symbols": ["PlanCorrectionEngine"],
        "schema_module": "pipeline.correction.schemas",
        "schema_symbols": ["CorrectionInput", "CorrectionResult"],
        "execution_boundary": "deterministic_sync",
        "evaluator": "NodeEvaluatorSuite._eval_node_14",
        "dependencies": ["node_12", "node_13"],
    },
    {
        "node_id": "node_15",
        "name": "Scope Rechecking",
        "module": "pipeline.scope_recheck.engine",
        "symbols": ["ScopeRecheckEngine"],
        "schema_module": "pipeline.scope_recheck.schemas",
        "schema_symbols": ["ScopeRecheckInput", "ScopeRecheckResult"],
        "extra_modules": [("pipeline.scope_recheck.requirement_inventory", ["build_requirement_inventory"])],
        "execution_boundary": "deterministic_sync",
        "evaluator": "NodeEvaluatorSuite._eval_node_15",
        "dependencies": ["node_09", "node_12", "node_13"],
    },
    {
        "node_id": "node_16",
        "name": "Fallback Mechanisms",
        "module": "pipeline.fallback.engine",
        "symbols": ["AdaptiveRecoveryEngine"],
        "schema_module": "pipeline.fallback.schemas",
        "schema_symbols": ["RecoveryInput", "FailureEvent", "FailureType", "FailureDomain", "Retryability", "RecoveryBudgetView", "RequirementSpec"],
        "execution_boundary": "deterministic_sync",
        "evaluator": "NodeEvaluatorSuite._eval_node_16",
        "dependencies": [],
    },
    {
        "node_id": "node_17",
        "name": "Final Output and Routing",
        "module": "pipeline.execution_routing.engine",
        "symbols": ["ExecutionRoutingEngine"],
        "schema_module": "pipeline.execution_routing.schemas",
        "schema_symbols": ["ExecutionInput", "ExecutionUnit", "ExecutionResult", "ExecutionRoute", "ExecutionStatus", "AuthorizationScope", "EvidenceRecord", "EvidenceProvenance", "RequirementDisposition", "RequestBudget", "FinalResponse"],
        "extra_modules": [("pipeline.execution_routing.router_and_executors", ["ExecutorRegistry", "RequirementExecutor"])],
        "execution_boundary": "async_with_sync_wrapper",
        "evaluator": "NodeEvaluatorSuite._eval_node_17",
        "dependencies": ["node_13", "node_15", "node_16"],
    },
    {
        "node_id": "node_18",
        "name": "Redis Caching",
        "module": "pipeline.caching.engine",
        "symbols": ["CacheEngine"],
        "schema_module": "pipeline.caching.schemas",
        "schema_symbols": ["CacheRequest", "CacheLayer", "AuthorizationContext", "CacheEligibilityContext", "ContextFingerprintInput", "CacheDependencyVersions"],
        "extra_modules": [
            ("pipeline.caching.backend", ["CircuitBreaker", "InMemoryCacheBackend", "RedisCacheBackend"]),
            ("pipeline.caching.versioning_and_invalidation", ["VersionManager", "InvalidationManager"]),
        ],
        "execution_boundary": "async_io",
        "evaluator": "NodeEvaluatorSuite._eval_node_18",
        "dependencies": ["redis_optional"],
    },
    {
        "node_id": "node_19",
        "name": "LLM Performance Optimization",
        "module": "pipeline.model_call_budget",
        "symbols": ["model_call_budget", "charge_direct_call", "remaining_calls", "ModelBudgetExceeded"],
        "schema_module": "pipeline.performance.model_profiles",
        "schema_symbols": ["configured_registry"],
        "extra_modules": [
            ("pipeline.performance.admission", ["provider_slot"]),
            ("pipeline.performance.profiling", ["PerformanceTrace"]),
            ("pipeline.inference_router", ["InferenceRouter"]),
        ],
        "execution_boundary": "context_manager_and_runtime",
        "evaluator": "NodeEvaluatorSuite._eval_node_19",
        "dependencies": [],
    },
    {
        "node_id": "node_20",
        "name": "Regression Testing",
        "module": "pipeline.understanding.engine",
        "symbols": ["QueryUnderstandingEngine"],
        "schema_module": "pipeline.scope_recheck.engine",
        "schema_symbols": ["ScopeRecheckEngine"],
        "execution_boundary": "e2e_deterministic_chain",
        "evaluator": "NodeEvaluatorSuite._eval_node_20",
        "dependencies": ["node_02", "node_04", "node_05", "node_07", "node_11", "node_12", "node_13", "node_15"],
    },
]


def _introspect_symbol(module_name: str, sym_name: str) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "module": module_name,
        "symbol": sym_name,
        "available": False,
        "kind": "unknown",
        "source_file": None,
        "signature": None,
        "required_args": [],
        "optional_args": [],
        "return_type": None,
        "fields": [],
        "enum_values": [],
        "public_methods": [],
    }
    try:
        mod = importlib.import_module(module_name)
    except Exception as exc:
        info["import_error"] = f"{type(exc).__name__}: {exc}"
        return info

    if not hasattr(mod, sym_name):
        info["import_error"] = f"Symbol '{sym_name}' not found in '{module_name}'"
        return info

    obj = getattr(mod, sym_name)
    info["available"] = True
    try:
        info["source_file"] = inspect.getsourcefile(obj) or getattr(mod, "__file__", None)
    except Exception:
        info["source_file"] = getattr(mod, "__file__", None)

    if inspect.isclass(obj):
        info["kind"] = "class"
        if hasattr(obj, "__members__"):
            info["kind"] = "enum"
            info["enum_values"] = [f"{k}={getattr(v, 'value', v)}" for k, v in obj.__members__.items()]
        else:
            if hasattr(obj, "model_fields"):
                info["fields"] = [
                    {
                        "name": fname,
                        "required": bool(fmeta.is_required()),
                        "annotation": str(fmeta.annotation),
                    }
                    for fname, fmeta in obj.model_fields.items()
                ]
            elif is_dataclass(obj):
                info["fields"] = [
                    {
                        "name": f.name,
                        "required": f.default is inspect._empty and getattr(f, "default_factory", inspect._empty) is inspect._empty,
                        "type": str(f.type),
                    }
                    for f in obj.__dataclass_fields__.values()
                ]
            try:
                sig = inspect.signature(obj.__init__)
                info["signature"] = str(sig)
                for pname, param in sig.parameters.items():
                    if pname == "self":
                        continue
                    if param.default is inspect._empty and param.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                        info["required_args"].append(pname)
                    else:
                        info["optional_args"].append(pname)
            except Exception:
                pass
            info["public_methods"] = sorted(
                m for m in dir(obj) if not m.startswith("_") and callable(getattr(obj, m, None))
            )[:30]
    elif callable(obj):
        info["kind"] = "function"
        try:
            sig = inspect.signature(obj)
            info["signature"] = str(sig)
            info["return_type"] = None if sig.return_annotation is inspect._empty else str(sig.return_annotation)
            for pname, param in sig.parameters.items():
                if param.default is inspect._empty and param.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                    info["required_args"].append(pname)
                else:
                    info["optional_args"].append(pname)
        except Exception:
            pass
    else:
        info["kind"] = type(obj).__name__

    return info


def build_node_contract_inventory(run_id: str, source_commit: str, repo_root: Path) -> Dict[str, Any]:
    """Phase 0A: Build authoritative production API contract inventory via runtime introspection."""
    nodes_out: List[Dict[str, Any]] = []
    for spec in NODE_CONTRACT_SPECS:
        symbols_info: List[Dict[str, Any]] = []
        source_files: set[str] = set()
        classes: List[str] = []
        functions: List[str] = []
        all_available = True

        # Primary module
        try:
            mod = importlib.import_module(spec["module"])
            if getattr(mod, "__file__", None):
                source_files.add(str(Path(mod.__file__).resolve()))
        except Exception:
            pass

        for sym in spec.get("symbols", []):
            sinfo = _introspect_symbol(spec["module"], sym)
            symbols_info.append(sinfo)
            if not sinfo["available"]:
                all_available = False
            if sinfo.get("source_file"):
                source_files.add(str(Path(sinfo["source_file"]).resolve()))
            if sinfo["kind"] in ("class", "enum"):
                classes.append(sym)
            elif sinfo["kind"] == "function":
                functions.append(sym)

        if spec.get("schema_module"):
            for sym in spec.get("schema_symbols", []):
                sinfo = _introspect_symbol(spec["schema_module"], sym)
                symbols_info.append(sinfo)
                if not sinfo["available"]:
                    all_available = False
                if sinfo.get("source_file"):
                    source_files.add(str(Path(sinfo["source_file"]).resolve()))
                if sinfo["kind"] in ("class", "enum"):
                    classes.append(sym)
                elif sinfo["kind"] == "function":
                    functions.append(sym)

        for emod, esyms in spec.get("extra_modules", []):
            for sym in esyms:
                sinfo = _introspect_symbol(emod, sym)
                symbols_info.append(sinfo)
                if not sinfo["available"]:
                    all_available = False
                if sinfo.get("source_file"):
                    source_files.add(str(Path(sinfo["source_file"]).resolve()))
                if sinfo["kind"] in ("class", "enum"):
                    classes.append(sym)
                elif sinfo["kind"] == "function":
                    functions.append(sym)

        nodes_out.append(
            {
                "node_id": spec["node_id"],
                "name": spec["name"],
                "source_files": sorted(source_files),
                "classes": sorted(set(classes)),
                "callable_functions": sorted(set(functions)),
                "symbols": symbols_info,
                "dependencies": spec.get("dependencies", []),
                "runtime_execution_boundary": spec["execution_boundary"],
                "diagnostic_evaluator": spec["evaluator"],
                "compatibility_status": "COMPATIBLE" if all_available else "MISSING_SYMBOL",
            }
        )

    return {
        "schema_version": "2.0.0",
        "run_id": run_id,
        "source_commit": source_commit,
        "repo_root": str(repo_root),
        "total_nodes": len(nodes_out),
        "nodes": nodes_out,
    }


def _classify_preflight_exception(node_id: str, exc: BaseException, tb_str: str) -> Tuple[str, str]:
    """Classify a preflight exception into the Phase 0B taxonomy."""
    exc_name = type(exc).__name__
    msg = str(exc)

    if "requirement_id" in msg and "InformationRequirement" in msg and "requirement_inventory.py" in tb_str:
        return (
            "PRODUCTION_CONTRACT_VIOLATION",
            "Production consumer scope_recheck/requirement_inventory.py:240 accesses req.requirement_id, "
            "but production schema understanding/semantic_schemas.py:InformationRequirement defines id: str.",
        )
    if isinstance(exc, (ImportError, ModuleNotFoundError)):
        if "fakeredis" in msg or "redis" in msg:
            return ("DEPENDENCY_UNAVAILABLE", f"Missing optional dependency: {msg}")
        return ("HARNESS_INCOMPATIBLE", f"Import incompatibility in evaluator: {exc_name}: {msg}")
    if isinstance(exc, (TypeError, AttributeError)):
        if "eval/diagnostic_20node" in tb_str.splitlines()[-3] if len(tb_str.splitlines()) >= 3 else False:
            return ("HARNESS_INCOMPATIBLE", f"Harness API call mismatch: {exc_name}: {msg}")
        return ("PRODUCTION_CONTRACT_VIOLATION", f"Production contract mismatch during smoke test: {exc_name}: {msg}")
    return ("UNDETERMINED", f"Unhandled preflight exception: {exc_name}: {msg}")


def run_contract_preflight(
    run_id: str,
    source_commit: str,
    suite: Any,
    benchmark_cases: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Phase 0B: Execute a representative smoke test per node evaluator before full benchmark."""
    cases_by_node: Dict[str, List[Dict[str, Any]]] = {}
    for c in benchmark_cases:
        cases_by_node.setdefault(c["node_id"], []).append(c)

    # Check environment dependencies
    dep_checks: Dict[str, Any] = {}
    for pkg in ("pydantic", "pytest", "redis", "fakeredis", "groq", "google.genai"):
        try:
            m = importlib.import_module(pkg)
            dep_checks[pkg] = {"available": True, "version": getattr(m, "__version__", "installed")}
        except Exception as exc:
            dep_checks[pkg] = {"available": False, "error": f"{type(exc).__name__}: {exc}"}

    dep_checks["REDIS_URL"] = {"available": bool(os.environ.get("REDIS_URL"))}
    dep_checks["GROQ_API_KEYS_OR_KEY"] = {"available": bool(os.environ.get("GROQ_API_KEYS") or os.environ.get("GROQ_API_KEY"))}
    dep_checks["GEMINI_API_KEYS_OR_KEY"] = {"available": bool(os.environ.get("GEMINI_API_KEYS") or os.environ.get("GEMINI_API_KEY"))}

    preflight_results: Dict[str, Dict[str, Any]] = {}
    blocked_nodes: Dict[str, Dict[str, Any]] = {}

    for node_id in sorted(cases_by_node.keys()):
        node_cases = cases_by_node[node_id]
        # Pick first non-empty representative case for smoke test
        smoke_case = next((c for c in node_cases if (c.get("query") or "").strip()), node_cases[0])
        t0 = time.perf_counter()
        status = "COMPATIBLE"
        reason = "Representative smoke test executed cleanly against production contract."
        exception_record: Optional[Dict[str, Any]] = None
        smoke_outcome: Optional[str] = None

        try:
            summary, trace_doc = suite.evaluate_case(f"{run_id}_preflight", smoke_case)
            smoke_outcome = summary["status"]
            if summary["status"] == "ERROR":
                # Inspect the recorded exception on the trace spans
                err_span = next((s for s in trace_doc.get("spans", []) if s.get("exception")), None)
                exc_info = err_span["exception"] if err_span else None
                if exc_info:
                    tb_joined = "\n".join(exc_info.get("traceback_tail", []))
                    msg = exc_info.get("message", "")
                    etype = exc_info.get("type", "")
                    if "requirement_id" in msg and "InformationRequirement" in msg:
                        status = "PRODUCTION_CONTRACT_VIOLATION"
                        reason = (
                            "Confirmed production schema mismatch: InformationRequirement defines 'id' "
                            "but scope_recheck/requirement_inventory.py:240 accesses 'req.requirement_id'."
                        )
                    elif etype in ("ImportError", "ModuleNotFoundError"):
                        status = "HARNESS_INCOMPATIBLE"
                        reason = f"Evaluator import error: {etype}: {msg}"
                    elif etype in ("TypeError", "AttributeError") and "evaluators.py" in tb_joined:
                        status = "HARNESS_INCOMPATIBLE"
                        reason = f"Evaluator invocation mismatch: {etype}: {msg}"
                    else:
                        status = "PRODUCTION_CONTRACT_VIOLATION"
                        reason = f"Production exception during smoke test: {etype}: {msg}"
                    exception_record = exc_info
                else:
                    status = "UNDETERMINED"
                    reason = "Smoke test returned ERROR without captured exception details."
        except Exception as exc:
            tb_str = traceback.format_exc()
            status, reason = _classify_preflight_exception(node_id, exc, tb_str)
            exception_record = {
                "type": type(exc).__name__,
                "message": str(exc),
                "traceback_tail": tb_str.splitlines()[-8:],
            }

        dur_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        affected_ids = [c["test_id"] for c in node_cases] if status != "COMPATIBLE" else []
        entry = {
            "node_id": node_id,
            "smoke_test_id": smoke_case["test_id"],
            "smoke_test_outcome": smoke_outcome,
            "preflight_status": status,
            "reason": reason,
            "duration_ms": dur_ms,
            "exception": exception_record,
            "affected_test_count": len(affected_ids),
            "affected_test_ids": affected_ids,
        }
        preflight_results[node_id] = entry
        if status != "COMPATIBLE":
            blocked_nodes[node_id] = entry

    status_counts: Dict[str, int] = {}
    for v in preflight_results.values():
        st = v["preflight_status"]
        status_counts[st] = status_counts.get(st, 0) + 1

    return {
        "schema_version": "2.0.0",
        "run_id": run_id,
        "source_commit": source_commit,
        "dependency_checks": dep_checks,
        "summary": {
            "total_evaluators": len(preflight_results),
            "status_counts": status_counts,
            "compatible_evaluators": status_counts.get("COMPATIBLE", 0),
            "blocked_evaluators": len(blocked_nodes),
            "total_preflight_blocked_tests": sum(v["affected_test_count"] for v in blocked_nodes.values()),
        },
        "evaluators": preflight_results,
    }
