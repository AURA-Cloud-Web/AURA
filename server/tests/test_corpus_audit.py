"""Read-only corpus audit does not confuse provenance with access permission."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("audit_corpus", ROOT / "scripts/audit_corpus.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def test_parser_reports_malformed_yaml_and_preserves_body():
    metadata, body, error = audit.parse_document('---\ntitle: "broken\n---\nPrivate policy')
    assert metadata == {} and error == "malformed_yaml" and body == "Private policy"
    assert audit.parse_document("# No metadata")[2] == "missing_frontmatter"


def test_authorization_aliases_and_conflicts():
    assert audit.authorization({"authorisation": ["guest"]}) == ["public"]
    assert audit.authorization({"authorization": ["faculty", "admin"]}) == ["admin_staff", "faculty"]
    for metadata in ({"authorization": []}, {"authorization": 1}, {"authorization": ["unknown"]},
                     {"authorization": ["public"], "authorisation": ["faculty"]}):
        with pytest.raises(ValueError):
            audit.authorization(metadata)


def test_source_groups_preserve_distinct_fragments_and_versions():
    assert audit.source_key("https://www.daiict.ac.in/index.ph%70/nirf/") == audit.source_key("http://daiict.ac.in/index.php/nirf")
    assert audit.source_key("https://daiict.ac.in/") is None
    assert audit.source_key("https://daiict.ac.in/p#one") != audit.source_key("https://daiict.ac.in/p#two")
    assert audit.source_key("https://daiict.ac.in/p?year=2024") != audit.source_key("https://daiict.ac.in/p?year=2025")


def test_audit_finds_unlabelled_copy_of_restricted_document_without_modifying_files(tmp_path):
    one = tmp_path / "restricted.md"
    two = tmp_path / "unlabelled.md"
    one.write_text('---\nauthorization: [faculty]\nurl: https://daiict.ac.in/policy\n---\nSame body')
    two.write_text('---\nurl: https://daiict.ac.in/policy\n---\nSame  body')
    before = {p.name: p.read_bytes() for p in (one, two)}
    report = audit.audit(tmp_path)
    assert report["summary"]["documents"] == 2
    assert report["summary"]["duplicate_body_groups"] == 1
    assert report["summary"]["issues"] == {"missing_authorization": 1}
    assert report["issues"][0]["path"] == "unlabelled.md"
    assert {p.name: p.read_bytes() for p in (one, two)} == before
    assert report == audit.audit(tmp_path)


def test_near_duplicates_flag_different_versions_without_merging(tmp_path):
    words = " ".join(f"topic{i}" for i in range(90))
    for name, role, year in [("a", "student", 2025), ("b", "faculty", 2026), ("c", "student", 2025)]:
        (tmp_path / f"{name}.md").write_text(f"---\nauthorization: [{role}]\n---\n{words} {year}")
    baseline = audit.audit(tmp_path)
    assert "near_duplicates" not in baseline
    result = audit.audit(tmp_path, check_near=True)
    assert result["summary"]["duplicate_body_groups"] == 1
    assert [r["paths"] for r in result["near_duplicates"]] == [["a.md", "b.md"], ["b.md", "c.md"]]
    assert result["near_duplicates"][0]["authorization"] == [["student"], ["faculty"]]
    assert result == audit.audit(tmp_path, check_near=True)


def test_index_audit_distinguishes_ids_from_text_and_omits_passage_content(tmp_path):
    import json

    metadata = tmp_path / "metadata.json"
    metadata.write_text(json.dumps([
        dict(relative_path="a", text="some  passage", chunk_id="a", authorization=["public"]),
        dict(relative_path="b", text="some passage", chunk_id="b", authorization=["student"]),
        dict(relative_path="c", text="other", chunk_id="b", authorization=["student"]),
    ]))
    result = audit.audit(tmp_path, index_metadata=metadata)["index"]
    assert result["duplicate_ids"] == ["b"]
    assert result["repeated_passage_groups"] == result["extra_occurrences"] == 1
    assert "some passage" not in json.dumps(result)


def test_dates_keep_provenance_separate_from_policy_applicability():
    dates = audit.date_evidence
    workbook = {"source_type": "XLSX", "source_file": "Autumn2026-27_v9.xlsx"}
    assert dates(workbook) == {"workbook_academic_year": "2026-2027"}
    assert dates(dict(workbook, source_file="Export_2009-10-12_v2.xlsx")) == {}
    assert dates(dict(workbook, title="Winter 2024-25")) == {}
    assert dates(dict(workbook, academic_year="2023-24")) == {"academic_year": "2023-24"}
    assert dates({"source": "Research (scraped 2026-06-01)"}) == {"source_scraped_date": "2026-06-01"}
    assert dates({"source": "Research (scraped 2026-02-30)"}) == {}
    assert dates({"authored_date": "2026-07-08"}) == {"authored_date": "2026-07-08"}
    assert dates({"title": "Meeting minutes 2023"}) == {"minutes_year": "2023"}
    assert dates({"title": "Undated rule", "source": "cites 2007 revision"}) == {}
