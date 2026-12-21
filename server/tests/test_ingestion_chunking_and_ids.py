"""Consolidated ingestion, chunk text preservation, deterministic IDs, and corpus coverage tests."""

import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INGESTION_DIR = ROOT / "server" / "rag" / "pipeline" / "ingestion"
CHUNKING_DIR = INGESTION_DIR / "chunking"
for _p in (str(CHUNKING_DIR), str(INGESTION_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from build_retrieval_bundle import (  # noqa: E402
    CANONICAL_SOURCE_ALIASES,
    collect_canonical_sources,
    deduplicate_chunks,
    source_roles,
)
from chunk_id_generator import (  # noqa: E402
    generate_deterministic_chunk_id,
    normalize_relative_path,
)
from chunk_quality import is_low_quality_chunk  # noqa: E402
from chunker import split_section  # noqa: E402
from helpers import SubwordTokenizer, WhitespaceTokenizer  # noqa: E402
from markdown_tables import linearized_lines  # noqa: E402
from parser import extract_frontmatter  # noqa: E402
from process_corpus import (  # noqa: E402
    _adaptive_split_entity,
    _embed_token_len,
    _embed_token_limit,
    extract_faculty_from_text,
    process_markdown_file,
)
from metadata_extractors import extract_academic_applicability  # noqa: E402


class TestIngestionAndCorpusCoverage:
    @pytest.fixture(autouse=True)
    def _whitespace_tokenizer(self, monkeypatch):
        tok = WhitespaceTokenizer()
        monkeypatch.setattr("chunker._get_tokenizer", lambda: tok)

    def test_curriculum_prose_preserved_while_course_tables_suppressed(self):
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

    def test_bs_ms_it_regex_does_not_mislab_generic_information_technology(self):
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

    def test_h4_stripped_in_low_quality_check_and_filtered_from_file(self, tmp_path):
        assert is_low_quality_chunk("Document Title: Policies\nH1: A\nH2: B\nH4: C\n\nOk")
        data_dir = tmp_path / "data" / "misc"
        data_dir.mkdir(parents=True)
        md = data_dir / "sparse.md"
        md.write_text(
            '---\nauthorization: ["public"]\nurl: "https://daiict.ac.in/test"\ntitle: "Test"\n---\n\n'
            "# Main\n\n### Tiny\n\nHi\n\n### Real Section\n\n"
            "This section contains enough factual text to pass quality filtering cleanly.\n",
            encoding="utf-8",
        )
        chunks = process_markdown_file(md)
        assert chunks
        assert all(not is_low_quality_chunk(c["text"]) for c in chunks)
        assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))
        assert all(c["total_chunks"] == len(chunks) for c in chunks)

    def test_portable_document_id_uses_relative_path(self, tmp_path):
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

    def test_markdown_tables_handles_escaped_pipes_and_br(self):
        lines = [
            "| Committee | Members | Role |",
            "|---|---|---|",
            "| BoS | Prof. A \\| Chair<br>Prof. B | Academic Review |",
        ]
        rendered = [text for _ln, text in linearized_lines(lines)]
        assert rendered == ["Committee: BoS. Members: Prof. A | Chair; Prof. B. Role: Academic Review."]

    def test_canonical_source_aliases_valid_acyclic_and_same_authorization(self):
        data_dir = ROOT / "data"
        # Reviewed duplicates were removed from data/ (Dec 2026 cleanup); any new
        # entry must still point at an existing canonical copy with the same access.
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

    def test_alumni_profiles_populate_alumni_name_entity(self):
        chunks = process_markdown_file(ROOT / "data/alumni/profiles/alumni_abhijeet_dwivedi.md")
        assert chunks
        assert all(c.get("alumni_name") == "Abhijeet Dwivedi" for c in chunks)
        assert all(c.get("authorization") == ["superadmin"] for c in chunks)

    def test_collect_canonical_sources_matches_unique_non_aliased_corpus(self):
        records, aliases, errors = collect_canonical_sources(ROOT / "data")
        assert not errors
        assert len(records) > 1500
        assert set(CANONICAL_SOURCE_ALIASES).issubset(set(aliases))

    @pytest.mark.parametrize(
        "name",
        [
            "academics/academic_requirements/curriculum_guide.md",
            "academics/academic_requirements/mtech_ec_2022_23_curriculum.md",
            "academics/academic_requirements/mtech_ict_2022_23_curriculum_changelog.md",
        ],
    )
    def test_curriculum_has_text_and_source_coordinates(self, name):
        chunks = process_markdown_file(ROOT / "data" / name)
        assert chunks
        assert all(c["text"].strip() and c["start_line"] > 0 and c["end_line"] >= c["start_line"] for c in chunks)

    def test_placement_brochure_frontmatter_parses(self):
        raw = (ROOT / "data/placements/reports/placement_statistics_2025_26.md").read_text()
        metadata, body = extract_frontmatter(raw)
        assert metadata["title"] == "Placement Brochure 2025-26"
        assert "point-in-time snapshot" in metadata["reverification_note"]
        assert body.strip()

    def test_duplicate_chunk_ids_are_collapsed_before_embedding(self):
        row = {
            "chunk_id": "same",
            "document_id": "doc",
            "relative_path": "data/x.md",
            "text": "The same section",
            "authorization": ["public"],
            "chunk_index": 7,
        }
        chunks, removed = deduplicate_chunks([row, dict(row)])
        assert removed == 1 and len(chunks) == 1
        assert chunks[0]["chunk_index"] == 0 and chunks[0]["total_chunks"] == 1
        with pytest.raises(ValueError, match="Conflicting"):
            deduplicate_chunks([row, {**row, "text": "Different text"}])


class TestChunkTextPreservation:
    @pytest.fixture(autouse=True)
    def _subword_tokenizer(self, monkeypatch):
        tok = SubwordTokenizer()
        monkeypatch.setattr("chunker._get_tokenizer", lambda: tok)

    def test_token_split_keeps_original_case_and_numbers(self):
        text = "Tuition Fee for B.Tech. (ICT) is Rs. 1,85,000 per semester. " * 40
        chunks = split_section(text)
        assert len(chunks) > 1
        for chunk in chunks:
            assert chunk in text
        assert "B.Tech. (ICT) is Rs. 1,85,000" in chunks[0]

    def test_adaptive_split_respects_embedding_limit(self):
        row = "| " + " | ".join(f"https://daiict.ac.in/page/{i}/x" for i in range(60)) + " |"
        assert _embed_token_len(row) > _embed_token_limit()
        chunks = _adaptive_split_entity(row, max_tokens=256)
        assert len(chunks) > 1
        assert all(_embed_token_len(c) <= _embed_token_limit() for c in chunks)

    def test_short_entity_over_line_limit_stays_one_chunk(self):
        table = "\n".join(f"| row {i} | value |" for i in range(40))
        assert _adaptive_split_entity(table, max_tokens=256) == [table]

    def test_advisor_names_are_not_split_inside_words(self):
        names = extract_faculty_from_text("Advisors: Prof. Zzanandq Kumar and Dr. Qqchandranx")
        assert "Zz" not in names
        assert "Qqch" not in names
        assert any("Zzanandq" in n for n in names)


class TestDeterministicChunkIDs:
    SAMPLE_PATH = "data/academics/course_policy.md"
    SAMPLE_TEXT_1 = "This course covers Distributed Systems and Database Internals."
    SAMPLE_TEXT_2 = "Grading policy: Midsem 30%, Endsem 50%, Assignments 20%."

    def test_same_file_ingested_twice_produces_identical_ids(self):
        id1 = generate_deterministic_chunk_id(self.SAMPLE_PATH, self.SAMPLE_TEXT_1, section_key="Overview")
        id2 = generate_deterministic_chunk_id(self.SAMPLE_PATH, self.SAMPLE_TEXT_1, section_key="Overview")
        assert id1 == id2
        assert uuid.UUID(id1).version == 5

    def test_one_section_changed_only_affected_chunk_id_changes(self):
        sec1_orig = generate_deterministic_chunk_id(self.SAMPLE_PATH, self.SAMPLE_TEXT_1, section_key="Overview")
        sec2_orig = generate_deterministic_chunk_id(self.SAMPLE_PATH, self.SAMPLE_TEXT_2, section_key="Grading")
        modified_2 = "Grading policy: Midsem 40%, Endsem 40%, Assignments 20%."
        sec2_new = generate_deterministic_chunk_id(self.SAMPLE_PATH, modified_2, section_key="Grading")
        sec1_after = generate_deterministic_chunk_id(self.SAMPLE_PATH, self.SAMPLE_TEXT_1, section_key="Overview")
        assert sec1_orig == sec1_after
        assert sec2_orig != sec2_new

    def test_different_file_paths_with_identical_content_produce_distinct_ids(self):
        id_a = generate_deterministic_chunk_id("data/academics/autumn/cs101.md", self.SAMPLE_TEXT_1)
        id_b = generate_deterministic_chunk_id("data/academics/winter/cs101.md", self.SAMPLE_TEXT_1)
        assert id_a != id_b

    def test_whitespace_normalization_preserves_id_stability(self):
        text_lf = "Line 1\nLine 2  \nLine 3"
        text_crlf = "Line 1\r\nLine 2\r\nLine 3"
        assert (
            generate_deterministic_chunk_id(self.SAMPLE_PATH, text_lf)
            == generate_deterministic_chunk_id(self.SAMPLE_PATH, text_crlf)
        )

    def test_path_normalization(self):
        assert normalize_relative_path("DATA\\Academics\\Course_Policy.md") == "data/academics/course_policy.md"
