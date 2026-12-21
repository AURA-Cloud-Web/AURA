"""Invariants for the on-disk corpus, independent of the installed vector snapshot."""
import csv
import json
from pathlib import Path

import pytest

from pipeline.ingestion.build_retrieval_bundle import collect_canonical_sources
from pipeline.source_paths import current_source_path, snapshot_paths, source_moves

ROOT = Path(__file__).resolve().parents[4]
DATA = ROOT / "data"
pytestmark = pytest.mark.skipif(not DATA.is_dir(), reason="source tree not installed")


def test_redirects_are_exact_and_point_to_existing_sources():
    groups = json.loads((Path(__file__).parents[1] / "source_moves.json").read_text())
    moves = source_moves()
    assert sum(len(group["files"]) for group in groups) == len(moves)
    assert len(set(moves.values())) == len(moves)
    for old, new in moves.items():
        assert (DATA / new).resolve().is_relative_to(DATA)
        assert (DATA / new).is_file() and not (DATA / old).exists()
        assert current_source_path(old) == new
        assert current_source_path("data/" + old) == "data/" + new
        assert current_source_path(new) == new
        assert current_source_path("unrelated/" + old) == "unrelated/" + old
    assert not snapshot_paths({"data/" + name for name in moves.values()})
    assert len(snapshot_paths({"data/" + name for name in moves})) == len(moves)


def test_each_source_directory_has_an_evidence_question():
    records, _, errors = collect_canonical_sources(DATA)
    assert not errors
    indexed = {"data/" + name for _, name, *_ in records}
    covered = set()
    for fixture in ("subfolder_questions.csv", "regrouped_questions.csv"):
        with (ROOT / "server/rag/eval" / fixture).open(encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                assert row["document"] in indexed
                covered.add(Path(row["document"]).parent)
    assert covered == {Path(name).parent for name in indexed}
    audit = json.loads((ROOT / "server/rag/eval/verified_audit_dataset.json").read_text(encoding="utf-8"))
    for case in audit["cases"]:
        if case.get("expected_document"):
            assert case["expected_document"] in indexed, case["id"]
        assert set(case.get("acceptable_documents") or []) <= indexed, case["id"]


def test_grouped_collections_do_not_drift_back_into_parent_folders():
    for folder in ("academics/careers", "academics/leadership", "academics/procurement"):
        assert not list((DATA / folder).rglob("*.md"))
    for pattern in ("alumni/alumni_*.md", "academics/course_policy_*.md",
                    "administration/*tender*.md", "administration/*nirf*.md",
                    "announcements/*newsletter*.md", "faculty/faculty_*.md"):
        assert not list(DATA.glob(pattern)), f"Group new documents by subject: {pattern}"
