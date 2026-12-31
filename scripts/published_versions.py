"""Write out the index versions that Pinecone may hold, from the last published one on.

A failed upload leaves an older version in Pinecone. The commit before the push then says
nothing about what is there, so this script asks GitHub which upload succeeded last.
"""

import argparse
import json
from pathlib import Path
import subprocess

METADATA = "server/rag/pipeline/vector_store/metadata.json"
# The files hold about 50 MB each. More failed uploads in a row need a person to look.
MOST_VERSIONS = 10


def _output(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def _runs(repository, workflow, commit):
    path = f"repos/{repository}/actions/workflows/{workflow}/runs?head_sha={commit}&status=success&per_page=20"
    return json.loads(_output("gh", "api", path))["workflow_runs"]


def was_published(repository, commit):
    """True if this commit's index reached Pinecone, by its own run or by the one that prepared it."""
    if _runs(repository, "publish-incremental.yml", commit):
        return True
    # A direct push by the preparation run publishes in the same run, listed under the parent commit.
    parent = _output("git", "rev-parse", f"{commit}^1").strip()
    for run in _runs(repository, "prepare-incremental.yml", parent):
        jobs = json.loads(_output("gh", "api", f"repos/{repository}/actions/runs/{run['id']}/jobs"))["jobs"]
        bundles = [job for job in jobs if job["name"].startswith("publish") and job["conclusion"] == "success"]
        if bundles and _output("git", "log", "-1", "--format=%an", commit).strip() == "github-actions[bot]":
            return True
    return False


def versions_since_publication(repository, before):
    """Commits with their own index, oldest first, starting with the one that was published last."""
    commits = _output("git", "log", "--first-parent", f"-{MOST_VERSIONS}", "--format=%H", before, "--",
                      METADATA).split()
    for position, commit in enumerate(commits):
        if was_published(repository, commit):
            return commits[position::-1]
    # Without a known success, only the version before the push is assumed, as a strict baseline.
    return commits[:1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository")
    parser.add_argument("before", help="The commit on main before this bundle")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    commits = versions_since_publication(args.repository, args.before)
    for position, commit in enumerate(commits):
        with (args.directory / f"{position:02}.json").open("wb") as target:
            subprocess.run(["git", "show", f"{commit}:{METADATA}"], check=True, stdout=target)
    print(f"Comparing with {len(commits)} earlier index version(s), oldest {commits[0][:8]}")


if __name__ == "__main__":
    main()
