"""Regression and unit tests for P2 ingestion, chunking, metadata, and canonicalization fixes."""

import re
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server" / "rag" / "pipeline" / "ingestion"))
sys.path.insert(0, str(ROOT / "server" / "rag" / "pipeline" / "ingestion" / "chunking"))

from build_retrieval_bundle import (
    CANONICAL_SOURCE_ALIASES,
    collect_canonical_sources,
    source_roles,
)
from chunk_id_generator import normalize_relative_path
from chunk_quality import is_low_quality_chunk
from markdown_tables import linearized_lines
from metadata_extractors import extract_academic_applicability
from process_corpus import process_markdown_file


class _WhitespaceTokenizer:
    _TOKEN_RE = re.compile(r"\S+")

    def __call__(self, text, add_special_tokens=False, truncation=False, return_offsets_mapping=False):
        offsets = [(m.start(), m.end()) for m in self._TOKEN_RE.finditer(text)]
        result = {"input_ids": list(range(len(offsets)))}
        if return_offsets_mapping:
            result["offset_mapping"] = offsets
        return result

    def decode(self, ids, skip_special_tokens=True):
        return ""


@pytest.fixture(autouse=True)
def _lite_tokenizer(monkeypatch):
    tok = _WhitespaceTokenizer()
    monkeypatch.setattr("chunker._get_tokenizer", lambda: tok)


def test_curriculum_prose_preserved_while_course_tables_suppressed():
    """Files with Curriculum in H1 must keep POs/PEOs, credit rules, and prose alongside course chunks."""
    ict_syllabus = ROOT / "data/academics/programs_of_study/undergraduate_programs/btech_ict_curriculum_syllabus.md"
    chunks = process_markdown_file(ict_syllabus)
    curriculum_chunks = [c for c in chunks if c.get("chunking_strategy") != "heading_line_v1"]
    prose_chunks = [c for c in chunks if c.get("chunking_strategy") == "heading_line_v1"]
    assert len(curriculum_chunks) == 35
    assert len(prose_chunks) > 10
    combined = "\n".join(c["text"] for c in prose_chunks)
    assert "Programme Educational Objectives" in combined or "Program Outcomes" in combined

    evd = ROOT / "data/academics/programs_of_study/undergraduate_programs/btech_evd.md"
    evd_chunks = process_markdown_file(evd)
    evd_prose = "\n".join(c["text"] for c in evd_chunks if c.get("chunking_strategy") == "heading_line_v1")
    assert "Foundation or Core Courses" in evd_prose
    assert "MOOC" in evd_prose


def test_bs_ms_it_regex_does_not_mislab_generic_information_technology():
    """'Information Technology' alone must not trigger programme_id='bs-ms-it'."""
    generic = extract_academic_applicability(
        {"title": "DA-IICT Information Technology Overview"},
        "data/academics/programs_of_study/undergraduate_programs/curriculum_overview.md",
        "Dhirubhai Ambani Institute of Information and Communication Technology curriculum details",
    )
    assert generic.get("programme_id") != "bs-ms-it"

    explicit = extract_academic_applicability(
        {"title": "BS-MS (IT) Program"},
        "data/academics/programs_of_study/dual_degree_programs/bs_ms_information_technology.md",
        "BS-MS (Information Technology) Dual Degree Programme",
    )
    assert explicit.get("programme_id") == "bs-ms-it"


def test_h4_stripped_in_low_quality_check_and_filtered_from_file(tmp_path):
    """H4-only headers do not count toward substantive characters and low-quality chunks are dropped."""
    assert is_low_quality_chunk("Document Title: Policies\nH1: A\nH2: B\nH4: C\n\nOk")
    data_dir = tmp_path / "data" / "misc"
    data_dir.mkdir(parents=True)
    md = data_dir / "sparse.md"
    md.write_text(
        '---\nauthorization: ["public"]\nurl: "https://daiict.ac.in/test"\ntitle: "Test"\n---\n\n'
        "# Main\n\n### Tiny\n\nHi\n\n### Real Section\n\nThis section contains enough factual text to pass quality filtering cleanly.\n",
        encoding="utf-8",
    )
    chunks = process_markdown_file(md)
    assert chunks
    assert all(not is_low_quality_chunk(c["text"]) for c in chunks)
    assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))
    assert all(c["total_chunks"] == len(chunks) for c in chunks)


def test_portable_document_id_uses_relative_path(tmp_path):
    """document_id must depend only on canonical data-relative path, not host absolute path."""
    p1 = tmp_path / "hostA" / "data" / "policies" / "sample.md"
    p2 = tmp_path / "hostB" / "data" / "policies" / "sample.md"
    for p in (p1, p2):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            '---\nauthorization: ["public"]\nurl: "https://daiict.ac.in/x"\ntitle: "Sample"\n---\n\n'
            "# Heading\n\nDetailed policy body content for portability verification.\n",
            encoding="utf-8",
        )
    c1 = process_markdown_file(p1)
    c2 = process_markdown_file(p2)
    assert c1[0]["document_id"] == c2[0]["document_id"]
    expected = str(uuid.uuid5(uuid.NAMESPACE_DNS, normalize_relative_path(c1[0]["relative_path"])))
    assert c1[0]["document_id"] == expected


def test_markdown_tables_handles_escaped_pipes_and_br():
    lines = [
        "| Committee | Members | Role |",
        "|---|---|---|",
        "| BoS | Prof. A \\| Chair<br>Prof. B | Academic Review |",
    ]
    rendered = [text for _ln, text in linearized_lines(lines)]
    assert rendered == ["Committee: BoS. Members: Prof. A | Chair; Prof. B. Role: Academic Review."]


def test_canonical_source_aliases_valid_acyclic_and_same_authorization():
    """All CANONICAL_SOURCE_ALIASES must exist, have no multi-hop chains, and never broaden auth."""
    from parser import extract_frontmatter

    data_dir = ROOT / "data"
    assert len(CANONICAL_SOURCE_ALIASES) >= 50
    for alias_rel, canon_rel in CANONICAL_SOURCE_ALIASES.items():
        alias_p = data_dir / alias_rel
        canon_p = data_dir / canon_rel
        assert alias_p.exists(), f"Missing alias source {alias_rel}"
        assert canon_p.exists(), f"Missing canonical target {canon_rel}"
        assert canon_rel not in CANONICAL_SOURCE_ALIASES, f"Multi-hop alias {alias_rel} -> {canon_rel}"
        alias_meta, _ = extract_frontmatter(alias_p.read_text(encoding="utf-8"))
        canon_meta, _ = extract_frontmatter(canon_p.read_text(encoding="utf-8"))
        assert set(source_roles(alias_meta)) == set(source_roles(canon_meta)), (
            f"Auth mismatch in alias {alias_rel} ({source_roles(alias_meta)}) vs {canon_rel} ({source_roles(canon_meta)})"
        )


def test_alumni_profiles_populate_alumni_name_entity():
    alumni_p = ROOT / "data/alumni/alumni_abhijeet_dwivedi.md"
    chunks = process_markdown_file(alumni_p)
    assert chunks
    assert all(c.get("alumni_name") == "Abhijeet Dwivedi" for c in chunks)
    assert all(c.get("authorization") == ["superadmin"] for c in chunks)


def test_collect_canonical_sources_matches_unique_non_aliased_corpus():
    data_dir = ROOT / "data"
    records, aliases, errors = collect_canonical_sources(data_dir)
    assert not errors
    assert len(records) > 1500
    assert set(CANONICAL_SOURCE_ALIASES).issubset(set(aliases))
