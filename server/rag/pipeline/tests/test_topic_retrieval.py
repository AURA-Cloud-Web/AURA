"""Recall short parent-document sections without another hosted request."""
import json
from types import SimpleNamespace as NS

import pytest

from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline
from pipeline.retrieval import planned_retrieval as pr
from pipeline.retrieval.topic_query import topic_query


@pytest.mark.parametrize(('query', 'expected'), [
    ('What is the vision of Dhirubhai Ambani University?', 'vision'),
    ('What is DA-IICT sports vision?', 'sports vision'),
    ("What are DAU's M.Tech ICT requirements?", 'm tech ict requirements'),
    ('DAU hostel fees', 'hostel fees'),
    ('What is DAU?', None),
    ('What is the sports vision?', None),
    ('Explain SQL joins', None),
])
def test_topic_view_preserves_the_requested_subject(query, expected):
    assert topic_query(query) == expected


@pytest.mark.parametrize('rank', [1, 5, 6, 10])
def test_bounded_topic_view_survives_parent_name_dominance(rank):
    original = [{'id': f'parent-{i}'} for i in range(30)]
    topical = [{'id': f'topic-{i}'} for i in range(10)]
    candidates = pr.cap_candidates(original + topical, topical)
    assert len(candidates) == 30
    assert topical[rank - 1] in candidates
    assert original[:20] == candidates[:20]


def test_short_section_reaches_reranker_without_widening_access(tmp_path, monkeypatch):
    rows = [{"chunk_id": f"distractor-{i}", "title": "Department at Dhirubhai Ambani University",
             "h2": "Vision", "text": "Dhirubhai Ambani University department vision and activities " * 5,
             "relative_path": f"data/infrastructure/d{i}.md", "authorization": ["public"]}
            for i in range(40)]
    rows += [{"chunk_id": "institution", "title": "About us", "h2": "Vision",
              "text": "Vision: Build a society of learning.", "relative_path": "data/academics/about.md",
              "authorization": ["public"]},
             {"chunk_id": "restricted", "title": "Vision", "text": "Vision of internal systems.",
              "relative_path": "data/policies/private.md", "authorization": ["superadmin"]}]
    rows += [{"chunk_id": f"unrelated-{i}", "text": "Laboratory equipment and student transport.",
              "relative_path": f"data/infrastructure/u{i}.md", "authorization": ["public"]} for i in range(80)]
    path = tmp_path / 'metadata.json'
    path.write_text(json.dumps(rows), encoding='utf-8')
    bm25 = BM25Retriever(str(path))
    query = 'What is the vision of Dhirubhai Ambani University?'
    assert 'institution' not in {c['id'] for c in bm25.retrieve(query, top_k=30)}
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = NS(bm25=bm25, index=None)
    pipeline.entity_retriever = NS(retrieve_by_entities=lambda *a, **kw: [])
    pipeline.builder = ContextBuilder()
    pipeline._multi_pool = ContextThreadPoolExecutor(max_workers=1)
    monkeypatch.setattr('pipeline.retrieval.artifacts.require_bundle', lambda: {})
    monkeypatch.setenv('RERANKER_MODE', 'pinecone')
    monkeypatch.setattr(pr, '_rerank_retry_at', 0.0)
    seen = []
    def rerank(question, candidates):
        assert question == query
        seen.extend(candidates)
        return [{**c, 'relevance_score': .9 if c['id'] == 'institution' else .001} for c in candidates]
    monkeypatch.setattr(pr, 'hosted_rerank', rerank)
    plan = {'sub_queries': [{'query': query, 'folders': ['academics'], 'entities': {}}]}
    try:
        result = pr.retrieve_planned(pipeline, plan)
    finally:
        pipeline._multi_pool.shutdown()
    assert 'institution' in {c['id'] for c in seen}
    assert 'restricted' not in {c['id'] for c in seen}
    assert len(seen) <= 30
    assert [c['id'] for c in result['chunks']] == ['institution']
    assert result['retrieval_queries'][0]['topic_query'] == 'vision'

    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[4] / 'scripts/check_quality_recall.py'
    spec = importlib.util.spec_from_file_location('quality_recall', path)
    diagnostic = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(diagnostic)
    report = diagnostic.probe(bm25, [{'id': 'short-section', 'question': query,
        'expected_answer': 'Build a society of learning', 'document': 'data/academics/about.md'}])
    assert report['provider_calls'] == 0
    assert report['cases'][0]['original_ranks'] == []
    assert report['cases'][0]['in_reserved_topic_slots']
