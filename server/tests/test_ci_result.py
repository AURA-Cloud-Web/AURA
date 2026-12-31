"""The one CI check that a rule for main can ask for."""
from pathlib import Path
import subprocess

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml"


@pytest.fixture
def jobs():
    if not WORKFLOW.is_file():
        pytest.skip("Workflows are checked from the checkout, not copied into the image")
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]


def test_it_waits_for_every_job_of_a_pull_request(jobs):
    # The others run only when someone starts the workflow by hand.
    by_hand = {name for name, job in jobs.items() if job.get("if", "").startswith("github.event_name == 'workflow_dispatch'")}
    assert set(jobs["result"]["needs"]) == set(jobs) - by_hand - {"result"}


@pytest.mark.parametrize("changes, results, passes", [
    ("success", "success skipped success skipped", True), ("success", "success failure success", False),
    ("success", "success cancelled skipped", False), ("skipped", "skipped skipped", False),
])
def test_it_passes_only_when_nothing_failed(jobs, changes, results, passes):
    script = jobs["result"]["steps"][0]["run"]
    done = subprocess.run(["bash", "-e", "-c", script], env={"RESULTS": results, "CHANGES": changes, "PATH": "/usr/bin:/bin"},
                          capture_output=True)
    assert (done.returncode == 0) is passes
