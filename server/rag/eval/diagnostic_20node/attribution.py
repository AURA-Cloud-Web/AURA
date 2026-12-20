"""Dependency-aware failure attribution and severity classification."""

from __future__ import annotations

from typing import Any, Dict, List, Optional


FAILURE_TYPES = (
    "DIRECT_FAILURE",
    "PROPAGATED_FAILURE",
    "RECOVERED_FAILURE",
    "CONTRACT_FAILURE",
    "INDEPENDENT_FAILURE",
    "ENVIRONMENT_FAILURE",
    "TEST_INFRASTRUCTURE_FAILURE",
    "UNDETERMINED_FAILURE",
)

UPSTREAM_DEPENDENCY_MAP: Dict[str, List[str]] = {
    "node_01": [],
    "node_02": [],
    "node_03": ["node_02"],
    "node_04": ["node_02"],
    "node_05": ["node_02", "node_03", "node_04"],
    "node_06": ["node_02", "node_03", "node_04", "node_05"],
    "node_07": ["node_02", "node_03", "node_04", "node_06"],
    "node_08": ["node_02", "node_03", "node_07"],
    "node_09": ["node_05", "node_07", "node_08"],
    "node_10": ["node_02", "node_08", "node_09"],
    "node_11": ["node_04", "node_06", "node_07", "node_08", "node_09", "node_10"],
    "node_12": ["node_08", "node_09", "node_10", "node_11"],
    "node_13": ["node_04", "node_05", "node_06", "node_09", "node_11", "node_12"],
    "node_14": ["node_12", "node_13"],
    "node_15": ["node_04", "node_06", "node_11", "node_12", "node_13", "node_14"],
    "node_16": ["node_14", "node_15"],
    "node_17": ["node_12", "node_13", "node_15", "node_16"],
    "node_18": ["node_17"],
    "node_19": ["node_17", "node_18"],
    "node_20": ["node_01", "node_18", "node_19"],
}


def classify_severity(
    *,
    category: str,
    failure_type: str,
    assertion_names: List[str],
    exception_type: Optional[str] = None,
) -> str:
    """Classify failure severity P0 (critical) to P3 (low)."""
    joined = " ".join(assertion_names).lower()
    cat_l = category.lower()
    if any(
        k in cat_l or k in joined
        for k in (
            "privacy",
            "auth",
            "authorization",
            "isolation",
            "injection",
            "safety",
            "leak",
            "cross_user",
            "cross_role",
            "tamper",
            "hmac",
        )
    ):
        return "P0"
    if failure_type in ("CONTRACT_FAILURE",) or exception_type in ("TypeError", "AttributeError", "KeyError", "ValidationError"):
        return "P1"
    if failure_type in ("DIRECT_FAILURE", "INDEPENDENT_FAILURE"):
        return "P1" if any(k in joined for k in ("verdict", "route", "status", "scope", "digest", "cycle")) else "P2"
    if failure_type == "PROPAGATED_FAILURE":
        return "P2"
    if failure_type in ("ENVIRONMENT_FAILURE", "RECOVERED_FAILURE"):
        return "P3"
    return "P2"


def attribute_failure(
    *,
    test_id: str,
    node_id: str,
    category: str,
    spans: List[Dict[str, Any]],
    failed_assertions: List[Dict[str, Any]],
    exception: Optional[Dict[str, Any]] = None,
    isolated_replay_passed: Optional[bool] = None,
    recovered_downstream: bool = False,
) -> Dict[str, Any]:
    """Perform dependency-aware failure attribution across executed spans."""
    upstream_failed_nodes: List[str] = []
    contract_violation = False
    for sp in spans:
        if sp.get("node_id") != node_id and sp.get("status") in ("FAILED", "ERROR"):
            upstream_failed_nodes.append(sp["node_id"])
        exc = sp.get("exception")
        if exc and exc.get("type") in ("ValidationError", "TypeError", "KeyError"):
            contract_violation = True

    if exception and exception.get("type") in ("ConnectionError", "TimeoutError", "OSError"):
        failure_type = "ENVIRONMENT_FAILURE"
        root_cause_node = node_id
    elif recovered_downstream:
        failure_type = "RECOVERED_FAILURE"
        root_cause_node = upstream_failed_nodes[0] if upstream_failed_nodes else node_id
    elif contract_violation:
        failure_type = "CONTRACT_FAILURE"
        root_cause_node = upstream_failed_nodes[0] if upstream_failed_nodes else node_id
    elif upstream_failed_nodes:
        if isolated_replay_passed is True:
            failure_type = "PROPAGATED_FAILURE"
            root_cause_node = upstream_failed_nodes[0]
        elif isolated_replay_passed is False:
            failure_type = "INDEPENDENT_FAILURE"
            root_cause_node = node_id
        else:
            failure_type = "PROPAGATED_FAILURE"
            root_cause_node = upstream_failed_nodes[0]
    else:
        failure_type = "DIRECT_FAILURE"
        root_cause_node = node_id

    assertion_names = [a.get("name", "") for a in failed_assertions]
    severity = classify_severity(
        category=category,
        failure_type=failure_type,
        assertion_names=assertion_names,
        exception_type=exception.get("type") if exception else None,
    )

    return {
        "test_id": test_id,
        "observed_node": node_id,
        "root_cause_node": root_cause_node,
        "upstream_failed_nodes": upstream_failed_nodes,
        "failure_type": failure_type,
        "severity": severity,
        "isolated_replay_performed": isolated_replay_passed is not None,
        "isolated_replay_passed": isolated_replay_passed,
        "failed_assertions": failed_assertions,
        "exception": exception,
    }


def build_failure_dependencies_report(failures: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Build dependency graph of root-cause vs propagated failures."""
    edges: List[Dict[str, Any]] = []
    by_root: Dict[str, int] = {}
    by_type: Dict[str, int] = {}
    by_severity: Dict[str, int] = {"P0": 0, "P1": 0, "P2": 0, "P3": 0}

    for f in failures:
        root = f.get("root_cause_node", f.get("observed_node", "unknown"))
        obs = f.get("observed_node", "unknown")
        ftype = f.get("failure_type", "UNDETERMINED_FAILURE")
        sev = f.get("severity", "P2")
        by_root[root] = by_root.get(root, 0) + 1
        by_type[ftype] = by_type.get(ftype, 0) + 1
        by_severity[sev] = by_severity.get(sev, 0) + 1
        if root != obs:
            edges.append(
                {
                    "from_node": root,
                    "to_node": obs,
                    "test_id": f.get("test_id"),
                    "failure_type": ftype,
                    "severity": sev,
                }
            )

    return {
        "schema_version": "1.0.0",
        "static_pipeline_dependency_graph": UPSTREAM_DEPENDENCY_MAP,
        "total_failures": len(failures),
        "failures_by_root_cause_node": by_root,
        "failures_by_type": by_type,
        "failures_by_severity": by_severity,
        "propagation_edges": edges,
    }
