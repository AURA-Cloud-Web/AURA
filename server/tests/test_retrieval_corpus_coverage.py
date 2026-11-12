"""Real tokenizer checks for the documents previously omitted during ingestion."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'server/rag/pipeline/ingestion/chunking'))
from process_corpus import process_markdown_file
from parser import extract_frontmatter


@pytest.mark.parametrize('name', [
    'academics/curriculum_guide_v2.md',
    'academics/mtech_ec_2022_23_curriculum.md',
    'academics/mtech_ict_2022_23_curriculum_changelog.md',
])
def test_curriculum_has_text_and_source_coordinates(name):
    chunks = process_markdown_file(ROOT / 'data' / name)
    assert chunks
    assert all(c['text'].strip() and c['start_line'] > 0 and c['end_line'] >= c['start_line'] for c in chunks)


def test_placement_brochure_frontmatter_parses():
    raw = (ROOT / 'data/placements/placement_statistics_2025_26.md').read_text()
    metadata, body = extract_frontmatter(raw)
    assert metadata['title'] == 'Placement Brochure 2025-26'
    assert 'point-in-time snapshot' in metadata['reverification_note']
    assert body.strip()


def test_duplicate_chunk_ids_are_collapsed_before_embedding():
    from pipeline.ingestion.build_retrieval_bundle import deduplicate_chunks
    row = {'chunk_id': 'same', 'document_id': 'doc', 'relative_path': 'data/x.md',
           'text': 'The same section', 'authorization': ['public'], 'chunk_index': 7}
    chunks, removed = deduplicate_chunks([row, dict(row)])
    assert removed == 1 and len(chunks) == 1
    assert chunks[0]['chunk_index'] == 0 and chunks[0]['total_chunks'] == 1
    with pytest.raises(ValueError, match='Conflicting'):
        deduplicate_chunks([row, {**row, 'text': 'Different text'}])
