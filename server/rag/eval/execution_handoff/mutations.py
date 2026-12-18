"""Run actual Node 8 source mutations in a disposable package."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RAG = Path(__file__).resolve().parents[2]
AUTH = "authorization.py"
ENGINE = "engine.py"
MUTATIONS = (
    (
        "owner",
        AUTH,
        'require(task.erp_id == scope.owner, "task_owner")',
        "pass",
        "confirmation_independent_faults",
    ),
    (
        "thread",
        AUTH,
        'require(task.thread_id == scope.thread, "task_thread")',
        "pass",
        "confirmation_independent_faults",
    ),
    (
        "expiry",
        AUTH,
        'require(expiry is not None and expiry > now, "task_expired")',
        "pass",
        "confirmation_independent_faults",
    ),
    (
        "revision",
        AUTH,
        "and task.current_revision == reference.revision",
        "",
        "confirmation_independent_faults",
    ),
    (
        "arguments",
        AUTH,
        " == plan_builder.compute_plan_hash(plan)",
        "",
        "confirmation_argument_hash_detects_modified_plan",
    ),
    (
        "replay",
        AUTH,
        'require(task.confirmation_status == "PENDING", "task_replayed")',
        "pass",
        "confirmation_independent_faults",
    ),
    (
        "registry",
        ENGINE,
        "return route in REGISTERED and route == expected and available",
        "return route == expected and available",
        "mcdc_route_eligibility",
    ),
    (
        "privacy",
        ENGINE,
        'return envelope(terminal="blocked", reasons=("terminal_policy",))',
        "pass",
        "terminal_privacy_with_forged_usable_plan",
    ),
    (
        "confirmation",
        ENGINE,
        "if op.requires_confirmation and op.status is Status.READY:",
        "if False:",
        "handoff_validation_rejects_missing_confirmation",
    ),
    ("condition", ENGINE, "return Status.CONDITION", "return None", "mcdc_conditions"),
    (
        "prerequisite",
        ENGINE,
        "p is Prerequisite.COMPLETED",
        "p in {Prerequisite.COMPLETED, Prerequisite.FAILED}",
        "mcdc_prerequisites",
    ),
    (
        "cycle",
        ENGINE,
        "return tuple(TopologicalSorter(deps).static_order())",
        "return tuple(deps)",
        "no_dependency_cycle",
    ),
    (
        "degradation",
        ENGINE,
        'require(not plan.degraded, "degraded_write")',
        "pass",
        "degraded_write_routing_disabled",
    ),
    (
        "unauthorized_fallback",
        ENGINE,
        'return Status.AUTHORIZATION, "verified_identity_required"',
        'return Status.READY, "public_fallback"',
        "forged_role_and_no_unauthorized_route_fallback",
    ),
)


def run(root, test=""):
    selection = "pipeline/tests/test_execution_handoff.py"
    if test:
        selection += "::test_" + test
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(RAG), str(RAG.parent)]),
        "PYTHON_DOTENV_DISABLED": "1",
        "AURA_UNIFIED_PLANNER": "false",
        "AURA_CAMPUS_PULSE_ENABLED": "false",
        "AURA_CALENDAR_SYNC_ENABLED": "true",
    }
    return subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-q", "--tb=short", selection],
        cwd=root,
        env=env,
        text=True,
        capture_output=True,
        timeout=90,
        check=False,
    )


def main():
    with tempfile.TemporaryDirectory() as tmp:
        package = Path(tmp) / "pipeline"
        package.mkdir()
        (package / "__init__.py").write_text(
            "from pkgutil import extend_path\n__path__ = extend_path(__path__, __name__)\n"
            + (RAG / "pipeline/__init__.py").read_text()
        )
        overlay = package / "execution_handoff"
        shutil.copytree(
            RAG / "pipeline/execution_handoff", overlay, ignore=shutil.ignore_patterns("__pycache__")
        )
        (package / "tests").mkdir()
        for filename in ("test_execution_handoff.py", "conftest.py"):
            shutil.copy2(RAG / "pipeline/tests" / filename, package / "tests" / filename)
        baseline = run(tmp)
        if baseline.returncode != 0:
            raise SystemExit(baseline.stdout + baseline.stderr)
        detected = 0
        for name, module, old, new, test in MUTATIONS:
            file = overlay / module
            source = file.read_text()
            if source.count(old) != 1:
                raise SystemExit(f"Mutation {name} must match exactly one source expression.")
            file.write_text(source.replace(old, new))
            try:
                result = run(tmp, test)
            finally:
                file.write_text(source)
            killed = (
                result.returncode == 1
                and "::test_" + test in result.stdout
                and "FAILED " in result.stdout
                and any(
                    reason in result.stdout
                    for reason in ("AssertionError", "DID NOT RAISE", "Regex pattern did not match")
                )
            )
            detected += int(killed)
            print(name, "DETECTED" if killed else "UNVERIFIED", flush=True)
            if not killed:
                print(result.stdout + result.stderr)
        print(f"{detected}/{len(MUTATIONS)} detected")
        return int(detected != len(MUTATIONS))


if __name__ == "__main__":
    sys.exit(main())
