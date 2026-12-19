"""Repository discovery and 20-node logical-to-physical implementation inventory."""

from __future__ import annotations

import ast
import importlib
import inspect
from pathlib import Path
from typing import Any, Dict, List


NODE_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "node_id": "node_01",
        "node_number": 1,
        "slug": "baseline_evaluation",
        "report_filename": "node_01_baseline_evaluation.json",
        "name": "Baseline Evaluation",
        "description": "Historical evaluation harness, benchmark datasets, and saved baseline metrics.",
        "directories": ["server/rag/eval/query_understanding"],
        "entry_points": [
            {"module": "eval.query_understanding.runner", "symbol": "main"},
            {"module": "eval.query_understanding.unified_eval", "symbol": "run_unified_eval"},
        ],
        "test_patterns": ["server/rag/eval/query_understanding/tests"],
        "upstream_nodes": [],
        "downstream_nodes": ["node_20"],
        "observability_capabilities": [
            "Saved historical baseline JSON (300 cases)",
            "Frozen dataset SHA-256 verification",
        ],
        "observability_gaps": [
            "Legacy baseline runner does not emit per-node trace spans for Nodes 11-19",
        ],
    },
    {
        "node_id": "node_02",
        "node_number": 2,
        "slug": "input_processing",
        "report_filename": "node_02_input_processing.json",
        "name": "Input Processing",
        "description": "Deterministic input validation, Unicode normalization, protected span detection, constraint extraction, and text views.",
        "directories": ["server/rag/pipeline/input_processing"],
        "entry_points": [
            {"module": "pipeline.input_processing.processor", "symbol": "process_input"},
            {"module": "pipeline.input_processing.processor", "symbol": "InputProcessor"},
            {"module": "pipeline.input_processing.schemas", "symbol": "InputEnvelope"},
            {"module": "pipeline.input_processing.schemas", "symbol": "ProcessedQuery"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/input_processing"],
        "upstream_nodes": [],
        "downstream_nodes": ["node_03", "node_04", "node_05", "node_06", "node_07"],
        "observability_capabilities": [
            "ProcessedQuery exposes normalization_log, protected_spans, constraints, ambiguity_flags, detected_scripts, processing_latency_ms, diagnostics",
        ],
        "observability_gaps": [],
    },
    {
        "node_id": "node_03",
        "node_number": 3,
        "slug": "context_selection",
        "report_filename": "node_03_context_selection.json",
        "name": "Context Selection",
        "description": "Conversation history hygiene, windowing, token-budgeted context packing, and memory preparation.",
        "directories": ["server/rag/pipeline/memory"],
        "entry_points": [
            {"module": "pipeline.memory.conversation_memory", "symbol": "ConversationMemory"},
            {"module": "pipeline.memory.context_selection.context_packer", "symbol": "pack_context"},
            {"module": "pipeline.memory.history_hygiene", "symbol": "safe_history"},
            {"module": "pipeline.memory.history_hygiene", "symbol": "is_failed_reply"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/context_selection", "server/rag/pipeline/tests/memory"],
        "upstream_nodes": ["node_02"],
        "downstream_nodes": ["node_05", "node_06", "node_07", "node_08"],
        "observability_capabilities": [
            "pack_context returns selected turns, summary entries, reference gaps, token counts, and truncation flags",
        ],
        "observability_gaps": [
            "ConversationMemory.prepare internal summarizer prompt telemetry is not exported unless a spy summariser is injected",
        ],
    },
    {
        "node_id": "node_04",
        "node_number": 4,
        "slug": "deterministic_prechecks",
        "report_filename": "node_04_deterministic_prechecks.json",
        "name": "Deterministic Prechecks",
        "description": "Zero-LLM deterministic privacy, safety, authorization, calendar action, and pending-task prechecks.",
        "directories": ["server/rag/pipeline/prechecks"],
        "entry_points": [
            {"module": "pipeline.prechecks.precheck_engine", "symbol": "run_prechecks"},
            {"module": "pipeline.prechecks.schemas", "symbol": "PreCheckRequest"},
            {"module": "pipeline.prechecks.schemas", "symbol": "PreCheckResult"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/prechecks"],
        "upstream_nodes": ["node_02"],
        "downstream_nodes": ["node_05", "node_06", "node_07", "node_11", "node_13", "node_15"],
        "observability_capabilities": [
            "PreCheckResult exposes status, route_hint, privacy_status, target_scope, reason_codes, matched_rule_ids, llm_calls",
        ],
        "observability_gaps": [],
    },
    {
        "node_id": "node_05",
        "node_number": 5,
        "slug": "compound_query_detection",
        "report_filename": "node_05_compound_query_detection.json",
        "name": "Compound Query Detection",
        "description": "Deterministic detection of multi-part / compound queries, segment boundaries, and cross-segment dependencies.",
        "directories": ["server/rag/pipeline/compound_detection"],
        "entry_points": [
            {"module": "pipeline.compound_detection.compound_engine", "symbol": "analyze_compound_query"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/compound_detection"],
        "upstream_nodes": ["node_02", "node_03", "node_04"],
        "downstream_nodes": ["node_06", "node_09", "node_13"],
        "observability_capabilities": [
            "CompoundAnalysis exposes is_compound, candidate_segments, reason_codes, degraded",
        ],
        "observability_gaps": [],
    },
    {
        "node_id": "node_06",
        "node_number": 6,
        "slug": "intent_classification",
        "report_filename": "node_06_intent_classification.json",
        "name": "Intent Classification",
        "description": "Deterministic + semantic intent classification, domain/scope/permission gating, and ValidatedIntentPlan construction.",
        "directories": ["server/rag/pipeline/intent_planning"],
        "entry_points": [
            {"module": "pipeline.intent_planning.intent_engine", "symbol": "build_plan"},
            {"module": "pipeline.intent_planning.classification", "symbol": "classify_local"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/intent_planning"],
        "upstream_nodes": ["node_02", "node_03", "node_04", "node_05"],
        "downstream_nodes": ["node_07", "node_11", "node_13", "node_15"],
        "observability_capabilities": [
            "ValidatedIntentPlan exposes intents, domains, scope, route_hint, permitted flags, validation diagnostics",
        ],
        "observability_gaps": [],
    },
    {
        "node_id": "node_07",
        "node_number": 7,
        "slug": "followup_detection",
        "report_filename": "node_07_followup_detection.json",
        "name": "Follow-up Detection",
        "description": "Detection of conversational follow-ups, anaphora, ellipsis, and topic shifts within QueryUnderstandingEngine.",
        "directories": ["server/rag/pipeline/understanding"],
        "entry_points": [
            {"module": "pipeline.understanding.engine", "symbol": "QueryUnderstandingEngine"},
            {"module": "pipeline.understanding.signals", "symbol": "analyze_signals"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/understanding"],
        "upstream_nodes": ["node_02", "node_03", "node_04", "node_06"],
        "downstream_nodes": ["node_08", "node_09", "node_10", "node_11"],
        "observability_capabilities": [
            "SemanticUnderstandingResult.followup exposes is_followup, followup_type, confidence, reference_signals",
        ],
        "observability_gaps": [
            "Nodes 07-10 share a unified QueryUnderstandingEngine pass; individual sub-stage latencies are not separately timed in production",
        ],
    },
    {
        "node_id": "node_08",
        "node_number": 8,
        "slug": "standalone_query_rewriting",
        "report_filename": "node_08_standalone_query_rewriting.json",
        "name": "Standalone Query Rewriting",
        "description": "Resolution of coreferences and context inheritance into standalone self-contained queries while preserving protected spans.",
        "directories": ["server/rag/pipeline/understanding", "server/rag/pipeline/retrieval"],
        "entry_points": [
            {"module": "pipeline.understanding.engine", "symbol": "QueryUnderstandingEngine"},
            {"module": "pipeline.understanding.understanding_engine", "symbol": "ContextualUnderstandingEngine"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/understanding"],
        "upstream_nodes": ["node_02", "node_03", "node_07"],
        "downstream_nodes": ["node_09", "node_10", "node_11", "node_12"],
        "observability_capabilities": [
            "SemanticUnderstandingResult.rewrite exposes standalone_query, changed, preservation_verified",
        ],
        "observability_gaps": [
            "Nodes 07-10 execute inside a single QueryUnderstandingEngine.understand call",
        ],
    },
    {
        "node_id": "node_09",
        "node_number": 9,
        "slug": "query_decomposition",
        "report_filename": "node_09_query_decomposition.json",
        "name": "Query Decomposition",
        "description": "Decomposition of simple and compound queries into structured InformationRequirements and acyclic dependency graphs.",
        "directories": ["server/rag/pipeline/understanding"],
        "entry_points": [
            {"module": "pipeline.understanding.engine", "symbol": "QueryUnderstandingEngine"},
            {"module": "pipeline.understanding.schema_validator", "symbol": "validate_decomposition"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/understanding"],
        "upstream_nodes": ["node_05", "node_07", "node_08"],
        "downstream_nodes": ["node_10", "node_11", "node_12", "node_13"],
        "observability_capabilities": [
            "SemanticUnderstandingResult.decomposition exposes requirements, dependency_edges, structural_valid",
        ],
        "observability_gaps": [],
    },
    {
        "node_id": "node_10",
        "node_number": 10,
        "slug": "entity_extraction",
        "report_filename": "node_10_entity_extraction.json",
        "name": "Entity Extraction",
        "description": "Extraction and normalization of courses, faculty, programs, departments, offices, dates, and institutional entities.",
        "directories": ["server/rag/pipeline/understanding", "server/rag/pipeline/retrieval"],
        "entry_points": [
            {"module": "pipeline.understanding.engine", "symbol": "QueryUnderstandingEngine"},
            {"module": "pipeline.retrieval.course_codes", "symbol": "extract_course_codes"},
            {"module": "pipeline.retrieval.abbreviations", "symbol": "expand_abbreviations"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/understanding"],
        "upstream_nodes": ["node_02", "node_08", "node_09"],
        "downstream_nodes": ["node_11", "node_12", "node_13"],
        "observability_capabilities": [
            "SemanticUnderstandingResult.extraction exposes entities with canonical names, types, spans, and confidence",
        ],
        "observability_gaps": [],
    },
    {
        "node_id": "node_11",
        "node_number": 11,
        "slug": "ambiguity_resolution",
        "report_filename": "node_11_ambiguity_resolution.json",
        "name": "Ambiguity Resolution",
        "description": "Ambiguity detection, candidate resolution against authorized entity index, clarification decisions, and continuation state.",
        "directories": ["server/rag/pipeline/ambiguity"],
        "entry_points": [
            {"module": "pipeline.ambiguity.engine", "symbol": "AmbiguityResolutionEngine"},
            {"module": "pipeline.ambiguity.schemas", "symbol": "AmbiguityResolutionInput"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/ambiguity"],
        "upstream_nodes": ["node_04", "node_06", "node_07", "node_08", "node_09", "node_10"],
        "downstream_nodes": ["node_12", "node_13", "node_15"],
        "observability_capabilities": [
            "AmbiguityResolutionResult exposes status, overall_decision, requirement_decisions, clarification_prompt, diagnostics",
        ],
        "observability_gaps": [],
    },
    {
        "node_id": "node_12",
        "node_number": 12,
        "slug": "folder_selection",
        "report_filename": "node_12_folder_selection.json",
        "name": "Folder Selection",
        "description": "Authorized knowledge-base folder candidate generation, ranking, coverage optimization, and expansion policy.",
        "directories": ["server/rag/pipeline/folder_selection"],
        "entry_points": [
            {"module": "pipeline.folder_selection.engine", "symbol": "FolderSelectionEngine"},
            {"module": "pipeline.folder_selection.schemas", "symbol": "FolderSelectionInput"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/folder_selection"],
        "upstream_nodes": ["node_08", "node_09", "node_10", "node_11"],
        "downstream_nodes": ["node_13", "node_14", "node_15", "node_17"],
        "observability_capabilities": [
            "FolderSelectionResult exposes requirement_plans, selected_folders, registry_version, authorization filtering diagnostics",
        ],
        "observability_gaps": [],
    },
    {
        "node_id": "node_13",
        "node_number": 13,
        "slug": "plan_validation",
        "report_filename": "node_13_plan_validation.json",
        "name": "Plan Validation",
        "description": "Deterministic structural, authorization, capability, and consistency validation of execution plans with tamper-evident plan digest.",
        "directories": ["server/rag/pipeline/plan_validation"],
        "entry_points": [
            {"module": "pipeline.plan_validation.engine", "symbol": "PlanValidationEngine"},
            {"module": "pipeline.plan_validation.schemas", "symbol": "PlanValidationInput"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/plan_validation"],
        "upstream_nodes": ["node_04", "node_05", "node_06", "node_09", "node_11", "node_12"],
        "downstream_nodes": ["node_14", "node_15", "node_17"],
        "observability_capabilities": [
            "PlanValidationResult exposes verdict, issues, issue_codes, plan_digest, execution_gate",
        ],
        "observability_gaps": [],
    },
    {
        "node_id": "node_14",
        "node_number": 14,
        "slug": "correction_mechanism",
        "report_filename": "node_14_correction_mechanism.json",
        "name": "Correction Mechanism",
        "description": "Feedback normalization, root-cause analysis, repairability gating, safe plan patching, and bounded retry loop.",
        "directories": ["server/rag/pipeline/correction"],
        "entry_points": [
            {"module": "pipeline.correction.engine", "symbol": "PlanCorrectionEngine"},
            {"module": "pipeline.correction.schemas", "symbol": "CorrectionInput"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/correction"],
        "upstream_nodes": ["node_12", "node_13"],
        "downstream_nodes": ["node_13", "node_15", "node_16"],
        "observability_capabilities": [
            "CorrectionResult exposes status, attempts, applied_patches, final_validation_result, diagnostics",
        ],
        "observability_gaps": [],
    },
    {
        "node_id": "node_15",
        "node_number": 15,
        "slug": "scope_rechecking",
        "report_filename": "node_15_scope_rechecking.json",
        "name": "Scope Rechecking",
        "description": "Post-planning institutional scope verification, domain registry classification, out-of-scope rejection, and projection directives.",
        "directories": ["server/rag/pipeline/scope_recheck"],
        "entry_points": [
            {"module": "pipeline.scope_recheck.engine", "symbol": "ScopeRecheckEngine"},
            {"module": "pipeline.scope_recheck.schemas", "symbol": "ScopeRecheckInput"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/scope_recheck"],
        "upstream_nodes": ["node_04", "node_06", "node_11", "node_12", "node_13", "node_14"],
        "downstream_nodes": ["node_16", "node_17"],
        "observability_capabilities": [
            "ScopeRecheckResult exposes overall_verdict, requirement_verdicts, directives, reason_codes",
        ],
        "observability_gaps": [],
    },
    {
        "node_id": "node_16",
        "node_number": 16,
        "slug": "fallback_mechanisms",
        "report_filename": "node_16_fallback_mechanisms.json",
        "name": "Fallback Mechanisms",
        "description": "Failure-aware adaptive recovery engine with checkpoints, loop prevention, budget guards, and graceful degradation.",
        "directories": ["server/rag/pipeline/fallback"],
        "entry_points": [
            {"module": "pipeline.fallback.engine", "symbol": "AdaptiveRecoveryEngine"},
            {"module": "pipeline.fallback.schemas", "symbol": "RecoveryInput"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/fallback"],
        "upstream_nodes": ["node_14", "node_15"],
        "downstream_nodes": ["node_17"],
        "observability_capabilities": [
            "RecoveryResult exposes action, status, reason_codes, recovery_signature, directives",
        ],
        "observability_gaps": [],
    },
    {
        "node_id": "node_17",
        "node_number": 17,
        "slug": "final_output_and_routing",
        "report_filename": "node_17_final_output_and_routing.json",
        "name": "Final Output and Routing",
        "description": "Unified execution routing, dependency-aware DAG scheduling, evidence verification, citation grounding, and final response assembly.",
        "directories": ["server/rag/pipeline/execution_routing"],
        "entry_points": [
            {"module": "pipeline.execution_routing.engine", "symbol": "ExecutionRoutingEngine"},
            {"module": "pipeline.execution_routing.schemas", "symbol": "ExecutionInput"},
            {"module": "pipeline.aura_chat_graph", "symbol": "build_aura_graph"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/execution_routing"],
        "upstream_nodes": ["node_12", "node_13", "node_15", "node_16"],
        "downstream_nodes": ["node_18", "node_19"],
        "observability_capabilities": [
            "FinalResponse exposes status, answer, citations, requirement_outcomes, verification_summary, diagnostics",
        ],
        "observability_gaps": [
            "aura_chat_graph live execution requires external vector store and LLM provider keys for full live E2E",
        ],
    },
    {
        "node_id": "node_18",
        "node_number": 18,
        "slug": "redis_caching",
        "report_filename": "node_18_redis_caching.json",
        "name": "Redis Caching",
        "description": "Context-aware, authorization-isolated, version-aware multi-level cache engine with HMAC integrity, singleflight, and circuit breaker.",
        "directories": ["server/rag/pipeline/caching"],
        "entry_points": [
            {"module": "pipeline.caching.engine", "symbol": "CacheEngine"},
            {"module": "pipeline.caching.backend", "symbol": "InMemoryCacheBackend"},
            {"module": "pipeline.caching.backend", "symbol": "RedisCacheBackend"},
            {"module": "pipeline.caching.backend", "symbol": "CircuitBreaker"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/caching"],
        "upstream_nodes": ["node_17"],
        "downstream_nodes": ["node_19", "node_20"],
        "observability_capabilities": [
            "CacheMetricsCollector and CacheEngine.build_diagnostics expose hit/miss/bypass/stale/invalidation/singleflight counts",
        ],
        "observability_gaps": [
            "Live Redis server connectivity is blocked in isolated offline test environment (REDIS_URL unset); InMemoryCacheBackend and fault-injected backends are tested",
        ],
    },
    {
        "node_id": "node_19",
        "node_number": 19,
        "slug": "llm_performance_optimization",
        "report_filename": "node_19_llm_performance_optimization.json",
        "name": "LLM Performance Optimization",
        "description": "Model profile registry, admission control, token & model-call budgets, latency tracking, and performance tracing.",
        "directories": ["server/rag/pipeline/performance"],
        "entry_points": [
            {"module": "pipeline.performance.model_profiles", "symbol": "configured_registry"},
            {"module": "pipeline.performance.admission", "symbol": "AdmissionController"},
            {"module": "pipeline.performance.profiling", "symbol": "PerformanceTrace"},
            {"module": "pipeline.model_call_budget", "symbol": "ModelCallBudget"},
        ],
        "test_patterns": ["server/rag/pipeline/tests/performance"],
        "upstream_nodes": ["node_17", "node_18"],
        "downstream_nodes": ["node_20"],
        "observability_capabilities": [
            "PerformanceTrace, AdmissionController, and LatencyTracker expose per-stage timing, queue depth, and budget consumption",
        ],
        "observability_gaps": [
            "Live provider TTFT and real token throughput require live LLM API credentials",
        ],
    },
    {
        "node_id": "node_20",
        "node_number": 20,
        "slug": "regression_testing",
        "report_filename": "node_20_regression_testing.json",
        "name": "Regression Testing",
        "description": "Cross-node regression verification, existing pytest suite execution, coverage measurement, and differential comparison against baseline.json.",
        "directories": ["server/rag/pipeline/tests", "server/rag/eval/diagnostic_20node"],
        "entry_points": [
            {"module": "eval.diagnostic_20node.runner", "symbol": "main"},
        ],
        "test_patterns": ["server/rag/pipeline/tests"],
        "upstream_nodes": ["node_01", "node_18", "node_19"],
        "downstream_nodes": [],
        "observability_capabilities": [
            "Pytest JUnit XML, coverage.py JSON, differential baseline comparison, and immutable per-run JSON diagnostics",
        ],
        "observability_gaps": [],
    },
]


def _scan_py_files(repo_root: Path, rel_dirs: List[str]) -> List[Dict[str, Any]]:
    files_info: List[Dict[str, Any]] = []
    for rel in rel_dirs:
        base = repo_root / rel
        if not base.exists():
            continue
        for py_file in sorted(base.rglob("*.py")):
            if "__pycache__" in py_file.parts:
                continue
            rel_path = str(py_file.relative_to(repo_root))
            try:
                src = py_file.read_text(encoding="utf-8")
                tree = ast.parse(src, filename=rel_path)
                classes = [n.name for n in tree.body if isinstance(n, ast.ClassDef)]
                funcs = [
                    n.name
                    for n in tree.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                ]
                line_count = len(src.splitlines())
                files_info.append(
                    {
                        "path": rel_path,
                        "line_count": line_count,
                        "classes": classes,
                        "functions": funcs,
                    }
                )
            except Exception as exc:
                files_info.append({"path": rel_path, "parse_error": str(exc)})
    return files_info


def _verify_entry_points(entries: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    verified: List[Dict[str, Any]] = []
    for item in entries:
        mod_name = item["module"]
        sym_name = item["symbol"]
        rec: Dict[str, Any] = {"module": mod_name, "symbol": sym_name, "resolved": False}
        try:
            mod = importlib.import_module(mod_name)
            obj = getattr(mod, sym_name, None)
            if obj is not None:
                rec["resolved"] = True
                rec["kind"] = "class" if inspect.isclass(obj) else "callable" if callable(obj) else type(obj).__name__
                try:
                    rec["signature"] = str(inspect.signature(obj))
                except Exception:
                    rec["signature"] = None
            else:
                rec["error"] = f"Symbol {sym_name} not found in {mod_name}"
        except Exception as exc:
            rec["error"] = f"{type(exc).__name__}: {exc}"
        verified.append(rec)
    return verified


def build_node_inventory(repo_root: Path) -> Dict[str, Any]:
    """Build complete, repository-verified node_inventory.json structure."""
    data_dir = repo_root / "data"
    kb_folders = sorted(
        p.name for p in data_dir.iterdir() if p.is_dir() and not p.name.startswith(".")
    ) if data_dir.exists() else []

    nodes_out: List[Dict[str, Any]] = []
    total_prod_files = 0
    total_prod_lines = 0

    for nd in NODE_DEFINITIONS:
        files = _scan_py_files(repo_root, nd["directories"])
        test_files = _scan_py_files(repo_root, nd["test_patterns"])
        entry_points = _verify_entry_points(nd["entry_points"])
        if nd["node_number"] not in (1, 20):
            total_prod_files += len(files)
            total_prod_lines += sum(f.get("line_count", 0) for f in files)
        nodes_out.append(
            {
                "node_id": nd["node_id"],
                "node_number": nd["node_number"],
                "slug": nd["slug"],
                "name": nd["name"],
                "description": nd["description"],
                "report_filename": nd["report_filename"],
                "implementation_directories": nd["directories"],
                "source_files": files,
                "existing_test_files": [f["path"] for f in test_files],
                "verified_entry_points": entry_points,
                "upstream_nodes": nd["upstream_nodes"],
                "downstream_nodes": nd["downstream_nodes"],
                "observability_capabilities": nd["observability_capabilities"],
                "observability_gaps": nd["observability_gaps"],
                "implementation_status": "implemented" if all(e["resolved"] for e in entry_points) else "partial_or_unresolved",
            }
        )

    return {
        "schema_version": "1.0.0",
        "repository_root": str(repo_root),
        "total_logical_nodes": len(nodes_out),
        "verified_knowledge_base_folders": kb_folders,
        "summary": {
            "implemented_nodes": sum(1 for n in nodes_out if n["implementation_status"] == "implemented"),
            "partial_or_unresolved_nodes": sum(1 for n in nodes_out if n["implementation_status"] != "implemented"),
            "total_production_source_files_mapped": total_prod_files,
            "total_production_lines_mapped": total_prod_lines,
        },
        "nodes": nodes_out,
    }
