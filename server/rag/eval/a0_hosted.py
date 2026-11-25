"""A single bounded five-question diagnostic; the application is never deployed."""
import json
import logging
import os
from pathlib import Path
import time

from phase5_probe import ROOT, install_guards, settings
from phase5_probe_hosted import run_hosted
from phase5_probe_limits import Ledger, ProbeStopped


class SmokeLedger(Ledger):
    def reserve(self, check, provider, model, sampling=None):
        if any(a["model"] == model for a in self.data["attempts"]):
            self.data["halted"] = "retry_blocked"
            self.save()
            raise ProbeStopped("retry_blocked")
        return super().reserve(check, provider, model, sampling)


def main():
    if (os.environ.get("GITHUB_ACTIONS"), os.environ.get("GITHUB_RUN_ATTEMPT"),
        os.environ.get("A0_APPROVAL")) != ("true", "1", "A0_FIVE_ONCE"):
        raise ProbeStopped("unexpected_execution_context")
    folder = ROOT / "reports/advanced-ai"
    spec = json.loads((folder / "a0_hosted_smoke.json").read_text())
    fixture = json.loads((folder / "a0_cases.json").read_text())
    launch = json.loads(Path(__file__).with_name("launch_cases.json").read_text())
    questions = {c["id"]: fixture["query_prefix"] + c["question"] for c in fixture["cases"]}
    questions.update({c["id"]: c["question"] for c in launch["singles"]})
    ids = [c["id"] for c in spec["cases"]]
    if ids != ["ict-01", "ict-15", "ict-18", "ict-08", "single-29"]:
        raise ProbeStopped("unexpected_fixture")
    os.environ.update(settings())
    key = os.environ.pop("GROQ_API_KEY")
    out = ROOT / "smoke-output"
    out.mkdir(exist_ok=False)
    install_guards()
    logging.disable(logging.CRITICAL)
    for index, case in enumerate(ids):
        if index:
            time.sleep(65)
        ledger = SmokeLedger(out / f"{case}-ledger.json", approval="A0_FIVE_ONCE",
                             checks=("groq_hosted",), limits={"completions": 2, "groq": 2,
                             "gemini": 0, "embedding": 1, "index_query": 1, "rerank": 1})
        ledger.begin("groq_hosted", os.environ["GITHUB_SHA"])
        try:
            result = run_hosted(ledger, key, question=questions[case])
            (out / f"{case}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
            passed = result["passed"] and not ledger.data["halted"]
            ledger.finish("groq_hosted", passed, result["reason"])
            if not passed:
                return 1
        except Exception as exc:
            ledger.finish("groq_hosted", False, type(exc).__name__)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
