"""Tests for chunking boundaries, line/section splitting, incremental bundle sync, and RAGAS evaluation."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from pipeline.ingestion import sync_incremental as sync
from pipeline.ingestion.build_retrieval_bundle import (
    collect_canonical_sources,
    seal,
    source_corpus_hash,
    source_file_hash,
)
from pipeline.ingestion.chunking.line_splitter import LineTextSplitter
from pipeline.ingestion.chunking.section_extracter import extract_sections
from pipeline.ingestion.embeddings.generate_embeddings import _embedding_text
from pipeline.retrieval.artifacts import require_bundle

CHUNKING_DIR = Path(__file__).resolve().parents[1] / "ingestion" / "chunking"


@pytest.fixture
def chunker_mod(monkeypatch, whitespace_tokenizer):
    monkeypatch.syspath_prepend(str(CHUNKING_DIR))
    import chunker

    monkeypatch.setattr(chunker, "tokenizer", whitespace_tokenizer)
    return chunker


@pytest.fixture
def local_tokenizer(monkeypatch):
    monkeypatch.syspath_prepend(str(CHUNKING_DIR))
    import chunker

    def tokenize(text, **kwargs):
        matches = list(re.finditer(r"\w+|[^\w\s]", text))
        result = {"input_ids": list(range(len(matches)))}
        if kwargs.get("return_offsets_mapping"):
            result["offset_mapping"] = [match.span() for match in matches]
        return result

    monkeypatch.setattr(chunker, "_tokenizer", tokenize)


def _table(n_rows: int, col2: str = "Amount") -> str:
    header = f"| Semester | {col2} |"
    separator = "|---|---|"
    rows = [f"| {i} | Row value number {i} here |" for i in range(1, n_rows + 1)]
    return "\n".join([header, separator, *rows])


def _encode(chunker, text: str):
    enc = chunker.tokenizer(text, return_offsets_mapping=True)
    return enc["input_ids"], enc["offset_mapping"]


# ── Chunker abbreviation & sentence snapping ─────────────────────────────────


@pytest.mark.parametrize("text,needle,offset,expected", [
    ("The fee is 8.5 lakhs.", "8.5", 1, True),
    ("CGPA required is 3.75 or above.", "3.75", 1, True),
    ("Admission requires a B.Tech. degree.", "B.", 1, True),
    ("Admission requires a B.Tech. degree.", "Tech.", 4, True),
    ("Holders of a Ph.D. degree get priority.", "Ph.", 2, True),
    ("Holders of a Ph.D. degree get priority.", "D.", 1, True),
    ("Contact Dr. Mehta for details.", "Dr.", 2, True),
    ("Bring documents, etc. before the deadline.", "etc.", 3, True),
    ("This is a complete sentence.", "sentence.", 8, False),
    ("The total is 500. Admissions close soon.", "500.", 3, False),
    ("Contact A. K. Sharma for queries.", "A.", 1, True),
])
def test_is_abbreviation_period(chunker_mod, text, needle, offset, expected):
    pos = text.index(needle) + offset
    assert text[pos] == "."
    assert chunker_mod._is_abbreviation_period(text, pos) is expected


def test_snap_skips_decimal_point_and_finds_real_sentence_end(chunker_mod):
    text = "The tuition fee is 8.5 lakhs per year for this programme now offered."
    tokens, offsets = _encode(chunker_mod, text)
    raw_end = next(i for i, (s, e) in enumerate(offsets) if text[s:e] == "8.5") + 1
    assert chunker_mod._snap_to_sentence_boundary(text, tokens, offsets, raw_end, window=5) == raw_end


def test_snap_skips_abbreviation_and_reaches_earlier_sentence_end(chunker_mod):
    text = "This is one sentence right here. A student needs a B.Tech. degree today."
    tokens, offsets = _encode(chunker_mod, text)
    raw_end = next(i for i, (s, e) in enumerate(offsets) if text[s:e] == "B.Tech.") + 1
    snapped = chunker_mod._snap_to_sentence_boundary(text, tokens, offsets, raw_end, window=20)
    assert text[offsets[0][0]:offsets[snapped - 1][1]] == "This is one sentence right here."
    assert snapped < raw_end


def test_snap_finds_genuine_sentence_end_immediately(chunker_mod):
    text = "This is one sentence. This is the next one right here today for testing."
    tokens, offsets = _encode(chunker_mod, text)
    raw_end = next(i for i, (s, e) in enumerate(offsets) if text[s:e] == "sentence.") + 1
    assert chunker_mod._snap_to_sentence_boundary(text, tokens, offsets, raw_end, window=5) == raw_end


# ── Table splitting & section chunking ───────────────────────────────────────


def test_split_large_table_repeats_header_and_covers_every_row_once(chunker_mod, monkeypatch):
    monkeypatch.setattr(chunker_mod, "CHUNK_SIZE", 12)
    pieces = chunker_mod._split_large_table(_table(20), max_tokens=12)
    assert len(pieces) > 1
    for piece in pieces:
        lines = piece.split("\n")
        assert lines[0] == "| Semester | Amount |"
        assert lines[1] == "|---|---|"
    all_rows = [row for piece in pieces for row in piece.split("\n")[2:]]
    assert len(all_rows) == 20 and len(set(all_rows)) == 20
    for i in range(1, 21):
        assert any(f"| {i} |" in row for row in all_rows)


def test_split_large_table_reads_current_chunk_size_and_handles_malformed(chunker_mod, monkeypatch):
    monkeypatch.setattr(chunker_mod, "CHUNK_SIZE", 15)
    assert len(chunker_mod._split_large_table(_table(20))) > 1
    assert chunker_mod._split_large_table("not a table") == ["not a table"]


def test_oversized_and_small_tables_in_split_section(chunker_mod, monkeypatch):
    monkeypatch.setattr(chunker_mod, "CHUNK_SIZE", 25)
    monkeypatch.setattr(chunker_mod, "CHUNK_OVERLAP", 4)

    text = "Fee structure for the programme is given below.\n\n" + _table(15)
    chunks = chunker_mod.split_section(text)
    table_chunks = [c for c in chunks if c.startswith("| Semester")]
    assert len(table_chunks) > 1
    for c in table_chunks:
        assert c.split("\n")[0] == "| Semester | Amount |"
    all_rows = [row for c in table_chunks for row in c.split("\n")[2:]]
    assert len(all_rows) == 15 == len(set(all_rows))
    assert any("Fee structure" in c for c in chunks)

    small_text = "Intro line here today about the course now offered widely.\n\n" + _table(2)
    small_chunks = chunker_mod.split_section(small_text)
    table_bearing = [c for c in small_chunks if "| Semester | Amount |" in c]
    assert len(table_bearing) == 1
    for row in _table(2).split("\n")[2:]:
        assert row in table_bearing[0]


def test_enforce_embed_limit_shrinks_oversized_table_and_short_text(chunker_mod, monkeypatch):
    monkeypatch.setattr(chunker_mod, "CHUNK_SIZE", 20)
    table_text = _table(25)
    tokens_before = len(chunker_mod.tokenizer(table_text)["input_ids"])
    assert tokens_before > chunker_mod.CHUNK_SIZE
    retried = chunker_mod.split_section(table_text)
    assert len(retried) > 1
    assert all(len(chunker_mod.tokenizer(piece)["input_ids"]) <= tokens_before for piece in retried)
    assert chunker_mod.split_section("Short text.") == ["Short text."]


def test_heading_and_line_splitter_preserve_content_and_overlap():
    body = "# Fees\n" + "\n".join(f"Fee line {i}." for i in range(40)) + "\n## Rules\nRule text."
    sections = extract_sections(body, start_line_offset=8)
    splitter = LineTextSplitter(max_words=40, max_lines=8, overlap_lines=2)
    chunks = [chunk for section in sections for chunk in splitter.split_text(section["content"])]
    assert len(chunks) > 2
    for i in range(40):
        assert any(f"Fee line {i}." in chunk for chunk in chunks)
    assert all(len(chunk.splitlines()) <= 8 for chunk in chunks)
    assert sections[0]["h1"] == "Fees" and sections[0]["start_line"] == 8
    assert sections[1]["h2"] == "Rules"

    line_splitter = LineTextSplitter(max_words=12, max_lines=3, overlap_lines=1)
    overlap_chunks = line_splitter.split_text("one\ntwo\nthree\nfour\nfive\nsix\n")
    assert overlap_chunks[0].splitlines()[-1] == overlap_chunks[1].splitlines()[0]
    long_text = " ".join(f"Word{i}" for i in range(90))
    assert " ".join(line_splitter.split_text(long_text)).split() == long_text.split()
    assert max(len(c.split()) for c in line_splitter.split_text(long_text)) <= 12
    assert line_splitter.split_text("\n\n") == []


# ── Corpus ingestion, bundle sealing & embeddings ────────────────────────────


def test_individual_alumni_files_keep_metadata_and_original_authorization(local_tokenizer):
    data = Path(__file__).resolve().parents[4] / "data"
    paths = [
        path for path in (data / "alumni/profiles").glob("alumni_*.md")
        if 'category: "Alumni Profile"' in path.read_text(encoding="utf-8")
    ]
    assert len(paths) >= 76

    for path in paths:
        rows = sync.process_markdown_file(path)
        assert rows, path.name
        for row in rows:
            assert row["title"] == row["alumni_name"], path.name
            assert f"Document Title: {row['title']}" in row["text"], path.name
            assert 'category: "Alumni Profile"' not in row["text"], path.name
            assert row["authorization"] == ["superadmin"], path.name
            assert row["start_line"] >= 5, path.name


def test_provider_limit_includes_context_headers(local_tokenizer, monkeypatch, tmp_path):
    path = tmp_path / "data" / "academics" / "sample.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        '---\ntitle: "Sample"\nauthorization: [public]\n---\n# Policy\n\n'
        + "https://example.edu/a/b/c " * 100,
        encoding="utf-8",
    )
    monkeypatch.setenv("EMBEDDING_PROVIDER", "")
    local = sync.process_markdown_file(path)
    from process_corpus import _embed_token_len

    assert len(local) > 1
    assert all(_embed_token_len(row["text"]) <= 480 for row in local)
    assert all("Document Title: Sample" in row["text"] for row in local)

    monkeypatch.setenv("EMBEDDING_PROVIDER", "pinecone")
    hosted = sync.process_markdown_file(path)
    assert len(hosted) < len(local)
    assert all(_embed_token_len(row["text"]) <= 2048 for row in hosted)


def test_embedding_text_recognizes_title_after_long_faculty_header():
    text = f"Faculty Name: {'Example Person, ' * 24}\nDocument Title: Test policy\nH2: Requirements\nBody"
    assert _embedding_text({"title": "Test policy", "h2": "Requirements", "text": text}) == text
    assert _embedding_text({"h4": "A subsection", "text": "Body"}) == "Section: A subsection\nBody"


@pytest.mark.parametrize("labeled", [True, False])
def test_file_hash_only_backfill_reseals_utf8_bundle_without_reembedding(monkeypatch, tmp_path, labeled):
    data = tmp_path / "data"
    data.mkdir()
    source = "---\nauthorization: [public]\n---\nAn indexed résumé" if labeled else "An indexed résumé"
    (data / "sample.md").write_text(source, encoding="utf-8")
    metadata_file = tmp_path / "metadata.json"
    metadata_file.write_text(json.dumps([{
        "chunk_id": "id1",
        "relative_path": "data/sample.md",
        "alumni_name": "Élodie Example",
        "authorization": ["public"],
        "text": "An indexed résumé",
    }], ensure_ascii=False), encoding="utf-8")
    vectors = tmp_path / "embeddings.npy"
    np.save(vectors, np.ones((1, 2)))
    source_digest = source_corpus_hash({"sample.md": source_file_hash(source)})
    seal(tmp_path, {"errors": [], "chunking_sha256": sync.chunking_fingerprint(data), "source_corpus_sha256": source_digest}, corpus_version="existing-release")

    monkeypatch.setattr(sync, "DATA_DIR", data)
    monkeypatch.setattr(sync, "METADATA_FILE", metadata_file)
    monkeypatch.setattr(sync, "EMBEDDINGS_FILE", vectors)
    monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(tmp_path))
    connect = Mock(side_effect=AssertionError("Hash backfill cannot contact Pinecone"))
    monkeypatch.setattr(sync, "connect_for_ingestion", connect)
    monkeypatch.setattr(sync.requests, "post", Mock(side_effect=AssertionError("Hash backfill cannot embed")))

    if not labeled:
        before = metadata_file.read_bytes()
        with pytest.raises(ValueError, match="invalid authorization"):
            sync.main()
        assert metadata_file.read_bytes() == before
        connect.assert_not_called()
        return

    sync.main()

    assert require_bundle()["corpus_version"] == "existing-release"
    assert json.loads(metadata_file.read_text(encoding="utf-8"))[0]["file_hash"]
    assert json.loads((tmp_path / "entity_index.json").read_text(encoding="utf-8"))["alumni_name"] == {
        "Élodie Example": ["id1"],
    }
    connect.assert_not_called()


@pytest.mark.parametrize("upload_fails", [False, True])
def test_hosted_refresh_rechunks_unverified_source_without_local_vectors(monkeypatch, tmp_path, upload_fails):
    data = tmp_path / "data"
    data.mkdir()
    updated_source = "---\nauthorization: [public]\n---\nUpdated policy"
    (data / "sample.md").write_text(updated_source, encoding="utf-8")
    metadata_file = tmp_path / "metadata.json"
    common = {"relative_path": "data/sample.md", "document_id": "doc", "authorization": ["public"]}
    old_rows = [{**common, "chunk_id": "keep", "text": "Heading"}, {**common, "chunk_id": "old", "text": "Old policy"}]
    metadata_file.write_text(json.dumps(old_rows), encoding="utf-8")
    old_digest = source_corpus_hash({"sample.md": source_file_hash("Old policy")})
    seal(tmp_path, {"errors": [], "source_corpus_sha256": old_digest}, corpus_version="old-version")

    monkeypatch.setattr(sync, "DATA_DIR", data)
    monkeypatch.setattr(sync, "METADATA_FILE", metadata_file)
    vectors_file = tmp_path / "embeddings.npy"
    monkeypatch.setattr(sync, "EMBEDDINGS_FILE", vectors_file)
    monkeypatch.setenv("EMBEDDING_PROVIDER", "pinecone")
    monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(tmp_path))
    chunk = Mock(return_value=[
        {**common, "chunk_id": "keep", "text": "Heading"},
        {**common, "chunk_id": "new", "text": "Updated policy"},
    ])
    monkeypatch.setattr(sync, "process_markdown_file", chunk)
    monkeypatch.setattr(sync, "generate_embeddings", Mock(return_value=(np.ones((2, 2)), "pinecone/test")))
    index = Mock()
    if upload_fails:
        index.upsert_chunks.side_effect = RuntimeError("upload failed")
    monkeypatch.setattr(sync, "connect_for_ingestion", Mock(return_value=index))

    if upload_fails:
        with pytest.raises(RuntimeError, match="upload failed"):
            sync.main()
        index.delete_ids.assert_not_called()
        assert json.loads(metadata_file.read_text(encoding="utf-8")) == old_rows
        assert require_bundle()["corpus_version"] == "old-version"
        return

    sync.main()

    chunk.assert_called_once_with(data / "sample.md")
    assert [call[0] for call in index.method_calls] == ["upsert_chunks", "delete_ids"]
    index.delete_ids.assert_called_once_with(["old"])
    stored = json.loads(metadata_file.read_text(encoding="utf-8"))
    assert [c["text"] for c in stored] == ["Heading", "Updated policy"]
    assert {c["file_hash"] for c in stored} == {source_file_hash(updated_source)}
    assert require_bundle()["source_corpus_sha256"] != old_digest
    assert not vectors_file.exists()


def test_nested_course_offerings_reach_chunks(local_tokenizer, tmp_path):
    from process_corpus import process_markdown_file

    data = tmp_path / "data"
    for year, latest in [("2026-27", True), ("2025-26", False), (None, False)]:
        folder = data / "academics" / "course policies" / "winter" / (year or "undated")
        folder.mkdir(parents=True)
        (folder / "DS611.md").write_text(
            f"""---
title: Numerical Optimization
course_code: DS611
category: Academics - Course Policies
semester: Winter
academic_year: {year or 'null'}
is_latest: {str(latest).lower()}
scraped_date: "2027-01-02"
authorization: ["student", "faculty"]
---
# DS611
## Evaluation / Grading Scheme
The final assessment includes a written exam and a practical assignment.
""",
            encoding="utf-8",
        )
    records, _, errors = collect_canonical_sources(data)
    assert not errors and len(records) == 3
    for path, _, _, meta, _ in records:
        chunks = process_markdown_file(path)
        assert chunks
        for chunk in chunks:
            assert chunk["is_latest"] is meta["is_latest"]
            assert chunk.get("academic_year") == meta["academic_year"]
            assert chunk.get("document_year") != 2027
            assert chunk["subclusters"] == ["course policies", "winter", path.parent.name]
            assert chunk["authorization"] == ["student", "faculty"]


# ── Evaluation & LangSmith tracing privacy ───────────────────────────────────


def test_evaluation_uses_only_context_actually_given_to_generator():
    from eval.collect_ragas import collect

    pipeline = SimpleNamespace(get_context=Mock(return_value={
        "context": '<context><doc id="1">Included evidence.</doc></context>',
        "plan": {},
        "chunks": [{"text": "extra unused evidence"}],
    }))
    generator = SimpleNamespace(generate=Mock(return_value="answer"))
    rows = [{"Question": "question", "Expected Answer": "expected"}]
    sample = list(collect(rows, pipeline, generator))[0]
    assert sample["retrieved_contexts"] == ["Included evidence."]
    assert sample["reference"] == "expected"
    assert "expected" not in str(generator.generate.call_args)
    assert pipeline.get_context.call_args.kwargs["user_role"] == "public"


def test_langsmith_content_hidden_by_default(monkeypatch):
    from langsmith.run_helpers import get_tracing_context
    from pipeline.observability import configure_tracing, trace_request

    monkeypatch.delenv("AURA_TRACE_CONTENT", raising=False)
    monkeypatch.setenv("LANGSMITH_HIDE_INPUTS", "false")
    monkeypatch.setenv("LANGSMITH_HIDE_OUTPUTS", "false")
    configure_tracing()
    assert os.environ["LANGSMITH_HIDE_INPUTS"] == "true"
    assert os.environ["LANGSMITH_HIDE_OUTPUTS"] == "true"
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    with trace_request():
        assert get_tracing_context()["enabled"] is False


def test_ragas_input_validation_is_offline(tmp_path):
    pytest.importorskip("ragas")
    from eval.run_ragas import load_samples

    path = tmp_path / "input.jsonl"
    path.write_text(
        json.dumps(dict(
            user_input="question", response="answer", reference="expected",
            retrieved_contexts=["evidence"],
        )) + "\n"
    )
    assert len(load_samples(path)) == 1
    path.write_text('{"user_input":"only a question"}')
    with pytest.raises(ValueError, match="line 1"):
        load_samples(path)


def test_ragas_evaluator_runs_all_metrics_with_a_fake_judge(monkeypatch):
    pytest.importorskip("ragas")
    from eval.run_ragas import evaluate_samples
    from ragas import SingleTurnSample
    from pipeline.inference_router import InferenceRouter

    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    statement = "The example course lasts four years."
    seen = set()

    def complete(**kwargs):
        prompt = "\n".join(message["content"] for message in kwargs["messages"])
        if '"title": "NLIStatementOutput"' in prompt:
            seen.add("nli")
            output = {"statements": [{"statement": statement, "reason": "test judge", "verdict": 1}]}
        elif '"title": "StatementGeneratorOutput"' in prompt:
            seen.add("statements")
            output = {"statements": [statement]}
        elif '"title": "ClaimDecompositionOutput"' in prompt:
            seen.add("claims")
            output = {"claims": [statement]}
        elif '"title": "ContextRecallClassifications"' in prompt:
            seen.add("recall")
            output = {"classifications": [{"statement": statement, "reason": "test judge", "attributed": 1}]}
        elif '"title": "Verification"' in prompt:
            seen.add("precision")
            output = {"reason": "test judge", "verdict": 1}
        else:
            raise AssertionError("Unexpected judge prompt")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(output)), finish_reason="stop")]
        )

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=complete)))
    monkeypatch.setattr(InferenceRouter, "call_with_rotation", lambda fn, **kw: fn(client))
    report = evaluate_samples([SingleTurnSample(
        user_input="Course duration?", response=statement, reference=statement, retrieved_contexts=[statement],
    )])
    assert report["sample_count"] == 1
    assert len(report["means"]) == 4
    assert all(value > 0.99 for value in report["means"].values())
    assert seen == {"nli", "statements", "claims", "recall", "precision"}


def test_moved_chunk_keeps_only_live_duplicate_references():
    rows = [
        {"chunk_id": "new", "text": "retained passage"},
        {"chunk_id": "copy", "text": "retained passage", "is_duplicate": True, "duplicate_of_chunk_id": "old"},
        {"chunk_id": "lone", "text": "unique text", "is_duplicate": True, "duplicate_of_chunk_id": "removed"},
    ]
    sync.repair_duplicate_links(rows)
    assert rows[1]["duplicate_of_chunk_id"] == "new"
    assert not rows[2]["is_duplicate"] and "duplicate_of_chunk_id" not in rows[2]


def test_text_before_the_first_label_or_question_is_kept():
    from process_corpus import _split_bold_entity_blocks, _split_faqs

    assert _split_bold_entity_blocks("Applies to all.\n**Day pass:** until 10\n**Night pass:** warden") == [
        "Applies to all.", "**Day pass:** until 10", "**Night pass:** warden"]
    assert _split_faqs("Read this first.\nQ1: Who?\nAll.\nQ2: When?\nNow.")[0] == "Read this first."
    assert _split_faqs("Q1: Who?\nAll.\nQ2: When?\nNow.") == ["Question: Who?\nAll.", "Question: When?\nNow."]


def test_a_passage_is_labelled_only_with_the_people_it_names(local_tokenizer, tmp_path):
    from process_corpus import get_canonical_faculty_names, process_markdown_file

    names = get_canonical_faculty_names()
    assert not {"Faculty", "Staff List", "Teaching Fellows", "Adjunct Faculty", "Faculty Handbook"} & set(names)
    first, second = [name for name in names if len(name.split()) == 2][:2]
    words = "The committee met and discussed the plan for the coming year. " * 40
    page = tmp_path / "data/reports/report.md"
    page.parent.mkdir(parents=True)
    page.write_text(f"---\ntitle: Annual report\ncategory: Reports\nscraped_date: \"2027-01-02\"\nauthorization: [\"public\"]\n---\n## Talks\n{first} gave a talk.\n{words}\n"
                    f"{words}\n{second} gave another one.\n", encoding="utf-8")
    passages = process_markdown_file(page)
    assert len(passages) > 1
    for passage in passages:
        labels = passage.get("faculty_name") or []
        for name in [labels] if isinstance(labels, str) else labels:
            assert name.casefold() in passage["text"].casefold()
    assert any(passage.get("faculty_name") == first for passage in passages)


def test_chunk_inputs_track_shared_names_and_splitter(tmp_path):
    code = tmp_path / "code"
    code.mkdir()
    profile = tmp_path / "faculty/team/person.md"
    profile.parent.mkdir(parents=True)
    profile.write_text("title: Alice\n")
    first = sync.chunking_fingerprint(tmp_path, code=code)
    profile.write_text("title: Alice\nBody edit")
    assert first == sync.chunking_fingerprint(tmp_path, code=code)
    profile.write_text("title: Bob\n")
    second = sync.chunking_fingerprint(tmp_path, code=code)
    assert first != second
    (code / "config.py").write_text("CHUNK_SIZE = 128")
    assert second != sync.chunking_fingerprint(tmp_path, code=code)


def test_document_year_ignores_incidental_dates_in_text():
    from pipeline.ingestion.chunking.metadata_extractors import resolve_document_academic_year
    assert resolve_document_academic_year({}, "policy.md", "Founded in 2003")[0] != 2003
