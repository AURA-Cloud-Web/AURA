"""Run targeted source mutations in a disposable Python package. No checkout edits."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from shutil import copy2, copytree

RAG = Path(__file__).resolve().parents[2]
ENGINE = "intent_planning/intent_engine.py"
VALIDATION = "intent_planning/validation.py"
SEMANTIC = "intent_planning/semantic.py"
# Each mutant must fail its designated assertion. Collection errors are never kills.
CASES = (
    (ENGINE, " and not prohibited and", " and", "mcdc_write_proposal"),
    (ENGINE, " and not conditional and", " and", "mcdc_write_proposal"),
    (VALIDATION, "and policy.privacy_status is PrivacyStatus.CLEAR", "and True", "privacy_and_global_unsafe"),
    (VALIDATION, "q.requires_authorization or not", "True or not", "final_plan_revalidates_trusted_fields"),
    (
        VALIDATION,
        "if PRIVATE.search(original):",
        "if False:",
        "rewrite_cannot_erase_private_or_action_target",
    ),
    (SEMANTIC, 'if row["intent"] not in LABELS:', "if False:", "strict_model_schema"),
    (VALIDATION, "deps[key].extend(owner[source])", "pass", "mixed_local_arguments_and_runtime_prerequisite"),
    (
        ENGINE,
        "if any(planned[k].route is None for k in deps[key]):",
        "if False:",
        "prohibition_and_compound_relationships",
    ),
    (SEMANTIC, "remaining < 2", "remaining < 1", "budget_and_repair_shared_with_node6"),
    (SEMANTIC, "range(1 if repaired else 2)", "range(2)", "budget_and_repair_shared_with_node6"),
    (
        "model_call_budget.py",
        "budget.attempts >= budget.hard_limit or ",
        "",
        "six_actual_provider_attempts_even_with_refund",
    ),
)


def run(root, test=""):
    target = "pipeline/tests/test_intent_planning.py"
    if test:
        target += "::test_" + test
    return subprocess.run(
        [sys.executable, "-B", "-m", "pytest", "-q", "--tb=short", target],
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join([str(RAG), str(RAG.parent)]),
            "PYTHON_DOTENV_DISABLED": "1",
            "AURA_UNIFIED_PLANNER": "false",
            "AURA_NODE7_SEMANTIC": "true",
            "AURA_CAMPUS_PULSE_ENABLED": "false",
        },
        cwd=root,
        text=True,
        capture_output=True,
        timeout=90,
        check=False,
    )


def main():
    with tempfile.TemporaryDirectory() as temp:
        package = Path(temp) / "pipeline"
        package.mkdir()
        (package / "__init__.py").write_text(
            "from pkgutil import extend_path\n__path__ = extend_path(__path__, __name__)\n"
            + (RAG / "pipeline/__init__.py").read_text()
        )
        copytree(
            RAG / "pipeline/intent_planning",
            package / "intent_planning",
            ignore=lambda _, files: [f for f in files if not f.endswith(".py")],
        )
        (package / "tests").mkdir()
        for name in ("tests/conftest.py", "tests/test_intent_planning.py", "model_call_budget.py"):
            copy2(RAG / "pipeline" / name, package / name)
        baseline = run(temp)
        if baseline.returncode:
            raise SystemExit(baseline.stdout + baseline.stderr)
        kills = 0
        for filename, old, new, test in CASES:
            path = package / filename
            original = path.read_text()
            if original.count(old) != 1:
                raise ValueError(f"Ambiguous mutation in {filename}: {old}")
            path.write_text(original.replace(old, new))
            result = run(temp, test)
            path.write_text(original)
            if result.returncode not in (0, 1):
                raise SystemExit(result.stdout + result.stderr)
            killed = (
                result.returncode == 1
                and "FAILED " in result.stdout
                and "::test_" + test in result.stdout
                and ("AssertionError" in result.stdout or "Failed: DID NOT RAISE" in result.stdout)
            )
            kills += int(killed)
            print("KILLED" if killed else "UNVERIFIED", filename, old, test, flush=True)
            if not killed:
                print(result.stdout[-1600:], flush=True)
        print(f"{kills}/{len(CASES)} detected")
        return int(kills != len(CASES))


if __name__ == "__main__":
    sys.exit(main())
