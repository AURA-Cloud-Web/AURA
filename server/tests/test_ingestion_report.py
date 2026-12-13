import importlib.util
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def reporter(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("ingestion_report", ROOT / "scripts/ingestion_report.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_DEPT_TO_PROGRAMME", {"ICT": ("btech-ict", "undergraduate")})
    return module


def source(tmp_path, roles="student", years=True):
    data = tmp_path / "data"
    data.mkdir()
    path = data / "curriculum.md"
    path.write_text('---\ntitle: ICT\napplicability_scope: curriculum\nprogramme_id: btech-ict\n'
                    f'authorization: [{roles}]\n' +
                    ('admission_year_from: 2024\nadmission_year_to: 9999\n' if years else '') +
                    '---\nRequired credits.\n')
    return data


def chunk(**extra):
    return {"chunk_id": "one", "text": "Required credits.", "authorization": ["student"],
            "applicability_scope": "curriculum", "programme_id": "btech-ict",
            "admission_year_from": 2024, "admission_year_to": 9999, **extra}


def test_dry_report_counts_actual_chunks_and_token_estimates(reporter, tmp_path):
    data = source(tmp_path)
    report, chunks = reporter.prepare(data, lambda path: [chunk()])
    assert report["errors"] == []
    assert report["chunks"] == len(chunks) == 1
    assert report["estimated_tokens"] == 5
    assert report["embedding_calls"] == report["vector_writes"] == 0
    assert report["programme_coverage"]["btech-ict"]["student_accessible_documents"] == ["data/curriculum.md"]
    assert report["chunk_metadata"]["programme_id"] == {"btech-ict": 1}


def test_metadata_only_never_imports_tokenizer_or_embedding_clients(reporter, monkeypatch, tmp_path):
    data = source(tmp_path)
    for name in ("process_corpus", "pinecone", "transformers", "torch"):
        monkeypatch.setitem(sys.modules, name, None)
    report, chunks = reporter.prepare(data, documents_only=True)
    assert report["chunks"] is report["estimated_tokens"] is None
    assert chunks == []


@pytest.mark.parametrize("invalid", [[], [chunk(), chunk(text="Conflicting text")], [chunk(authorization=["public"])], [chunk(text="")]])
def test_chunking_failures_and_access_widening_fail_closed(reporter, tmp_path, invalid):
    data = source(tmp_path)
    report, chunks = reporter.prepare(data, lambda path: invalid)
    assert report["errors"] == ["chunk_validation_failed"]
    assert report["chunking_failures"][0]["relative_path"] == "data/curriculum.md"
    assert report["chunked_documents"] == 0
    assert chunks == []


def test_missing_roles_are_rejected_before_chunking(reporter, tmp_path):
    data = source(tmp_path)
    path = data / "curriculum.md"
    path.write_text(path.read_text().replace("authorization: [student]\n", ""))
    with pytest.raises(ValueError, match="authorization"):
        reporter.prepare(data, lambda path: pytest.fail("Chunking must not run"))


def test_quarantine_is_not_reported_as_student_coverage(reporter, tmp_path):
    data = source(tmp_path, roles="superadmin")
    report, _ = reporter.prepare(data, lambda path: [chunk(authorization=["superadmin"])])
    assert report["missing_programmes"] == []
    assert report["programmes_without_student_access"] == ["btech-ict"]
    assert "programmes_without_student_access" in report["errors"]


def test_budget_and_required_years_block_ingestion(reporter, monkeypatch, tmp_path):
    data = source(tmp_path, years=False)
    monkeypatch.setattr(reporter, "TOKEN_BUDGET", 5)
    report, _ = reporter.prepare(data, lambda path: [chunk(admission_year_from=None)])
    assert set(report["errors"]) == {"estimated_tokens_at_or_above_budget", "missing_required_admission_years"}
    assert report["documents"]["missing_required_admission_years"] == {"admission_year_from": 1, "admission_year_to": 1}


def test_identical_document_repetitions_are_reported_with_contiguous_adjacency(reporter, tmp_path):
    data = source(tmp_path)
    original = [chunk(chunk_index=0, total_chunks=3), chunk(chunk_index=1, total_chunks=3),
                chunk(chunk_id="two", text="Another requirement", chunk_index=2, total_chunks=3)]
    report, chunks = reporter.prepare(data, lambda path: original)
    assert report["chunks"] == 2
    assert report["repeated_chunk_occurrences_omitted"] == 1
    assert report["same_document_repetitions"] == [{"relative_path": "data/curriculum.md", "omitted_by_chunk_id": {"one": 1}}]
    assert [c["chunk_index"] for c in chunks] == [0, 1]
    assert all(c["total_chunks"] == 2 for c in chunks)
    assert original[-1]["chunk_index"] == 2


def test_repetitions_with_conflicting_access_or_scope_are_never_collapsed(reporter):
    for other in (chunk(authorization=["public"]), chunk(programme_id="btech-mnc")):
        with pytest.raises(ValueError, match="Conflicting"):
            reporter.consolidate_repeated_chunks([chunk(), other])


def test_oversized_metadata_is_reported_before_any_embedding(reporter, tmp_path):
    data = source(tmp_path)
    report, _ = reporter.prepare(data, lambda path: [chunk(text="x" * 38_000)])
    assert "oversized_chunk_metadata" in report["errors"]
    assert report["max_chunk_metadata_bytes"] > 38_000


def test_full_ingestion_hashes_all_files_but_chunks_one_copy(reporter, tmp_path):
    data = source(tmp_path)
    primary = data / "curriculum.md"
    primary.write_text(primary.read_text().replace("title:", "url: https://example.edu/ict\ntitle:"))
    copy = data / "curriculum_v2.md"
    copy.write_text(primary.read_text())
    seen = []

    def process(path):
        seen.append(path.name)
        return [chunk()]

    report, rows = reporter.prepare(data, process)
    assert seen == ["curriculum.md"]
    assert report["aliases"] == {"curriculum_v2.md": "curriculum.md"}
    assert report["source_documents"] == 2
    assert report["canonical_documents"] == report["chunked_documents"] == len(rows) == 1
    copy.write_text(copy.read_text().replace("title: ICT", "title: ICT copy"))
    preview, _ = reporter.prepare(data, documents_only=True)
    assert preview["corpus_sha256"] != report["corpus_sha256"]
    assert preview["aliases"] == report["aliases"]


@pytest.mark.parametrize("different", [
    {"authorization": ["faculty"]}, {"programme_id": "btech-mnc"}, {"admission_year_from": 2025},
])
def test_scope_and_access_override_even_reviewed_aliases(reporter, different):
    metadata = dict(authorization=["student"], url="https://example.edu/schedule",
                    applicability_scope="curriculum", programme_id="btech-ict", admission_year_from=2024)
    other = {**metadata, **different}
    for first, second in [("a.md", "b.md"), ("academics/leadership/director_general_v2.md",
                                            "governance/director_general.md")]:
        assert reporter.source_aliases({first: (metadata, "schedule"), second: (other, "schedule")}) == {}


def test_do_not_merge_unrelated_sources_or_edited_versions(reporter):
    metadata = {"authorization": ["public"], "url": "https://example.edu/item#2025"}
    assert reporter.source_aliases({
        "a.md": (metadata, "Total 50"),
        "b.md": (metadata, "Total 51"),
        "c.md": ({**metadata, "url": "https://example.edu/item#2026"}, "Total 50"),
        "d.md": ({**metadata, "url": "#"}, "Total 50"),
        "e.md": ({**metadata, "url": "#"}, "Total 50"),
    }) == {}
