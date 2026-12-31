"""Exercise real section processing without downloading an offline tokenizer."""

import importlib.util
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHUNKING = ROOT / "server/rag/pipeline/ingestion/chunking"


@pytest.fixture
def processor(monkeypatch):
    def tokenize(text, **kwargs):
        offsets = [match.span() for match in re.finditer(r"\S+", text)]
        return {"input_ids": list(range(len(offsets))), "offset_mapping": offsets}

    monkeypatch.setitem(sys.modules, "chunker", SimpleNamespace(
        tokenizer=tokenize, split_section=lambda text: [text]))
    for name in ("chunk_quality", "parser", "section_extracter", "markdown_tables", "chunk_id_generator", "metadata_extractors",
                 "program_names", "line_splitter", "process_corpus"):
        spec = importlib.util.spec_from_file_location(name, CHUNKING / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_CANONICAL_FACULTY_NAMES", [])
    return module


def document(tmp_path, body):
    path = tmp_path / "data/academics/btech_ict_curriculum.md"
    path.parent.mkdir(parents=True)
    path.write_text('---\ntitle: B.Tech ICT Curriculum\nauthorization: [student, faculty]\n---\n' + body)
    return path


def test_narrative_curriculum_is_not_dropped(processor, tmp_path):
    path = document(tmp_path, "# Curriculum\nStudents must complete the required credits before graduation.\n")
    chunks = processor.process_markdown_file(path)
    assert chunks
    assert any("required credits before graduation" in chunk["text"] for chunk in chunks)
    assert all(chunk["authorization"] == ["student", "faculty"] for chunk in chunks)
    assert all(chunk["programme_id"] == "btech-ict" for chunk in chunks)


def test_chunking_rejects_unresolved_pdf_link(processor, tmp_path):
    path = document(tmp_path, "# Curriculum\n[Download PDF]({ORIGINAL_URL})\n")
    with pytest.raises(ValueError, match="Unresolved source URL placeholder"):
        processor.process_markdown_file(path)


def test_structured_courses_keep_custom_chunks_without_raw_duplicates(processor, tmp_path):
    path = document(tmp_path, "# Curriculum\n## Semester I\n| Course Code | Course Name | Credits |\n"
                    "| --- | --- | --- |\n| IT101 | Computing | 4 |\n")
    chunks = processor.process_markdown_file(path)
    assert len(chunks) == 2  # One course and its semester overview.
    assert sum(chunk.get("course_code") == "IT101" for chunk in chunks) == 1
    assert all("| Course Code |" not in chunk["text"] for chunk in chunks)


def test_real_consultancy_source_reproduces_identical_chunk_ids(processor):
    chunks = processor.process_markdown_file(ROOT / "data/administration/rankings/nirf/nirf_consultancy_project_details.md")
    ids = [chunk["chunk_id"] for chunk in chunks]
    assert len(ids) > len(set(ids))
    for chunk_id in set(ids):
        repeated = [chunk["text"] for chunk in chunks if chunk["chunk_id"] == chunk_id]
        assert len(set(repeated)) == 1


def test_heading_aware_ids_preserve_distinct_phd_sections(processor, monkeypatch):
    path = ROOT / "data/admissions/phd_admissions/admission_phd.md"
    monkeypatch.delenv("AURA_HIERARCHICAL_CHUNK_IDS", raising=False)
    original = processor.process_markdown_file(path)
    monkeypatch.setenv("AURA_HIERARCHICAL_CHUNK_IDS", "true")
    strict = processor.process_markdown_file(path)
    assert [chunk["text"] for chunk in strict] == [chunk["text"] for chunk in original]
    assert strict
    for legacy_chunk, chunk in zip(original, strict):
        headings = [chunk.get(level) or "" for level in ("h1", "h2", "h3")]
        fourth_level = re.search(r"^H4: (.+)$", chunk["text"], re.MULTILINE)
        headings.append(fourth_level[1] if fourth_level else "")
        assert chunk["chunk_id"] == processor.generate_deterministic_chunk_id(
            str(path), chunk["text"], json.dumps(headings, ensure_ascii=False),
        )
        assert chunk["chunk_id"] != legacy_chunk["chunk_id"]


def test_heading_id_mode_is_opt_in(processor, monkeypatch):
    monkeypatch.delenv("AURA_HIERARCHICAL_CHUNK_IDS", raising=False)
    assert processor._section_id_key("Page", "Section", "Detail") == "Page"
    monkeypatch.setenv("AURA_HIERARCHICAL_CHUNK_IDS", "true")
    assert processor._section_id_key("Page", "Section", "Detail") != processor._section_id_key("Page", "Other", "Detail")
