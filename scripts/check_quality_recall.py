"""CI-only lexical recall diagnostic; no embedding, reranker or LLM requests."""
import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend([str(ROOT / 'server'), str(ROOT / 'server/rag')])

from pipeline.retrieval.topic_query import topic_query
from pipeline.retrieval.planned_retrieval import cap_candidates, fuse


def normalized(text):
    return ' '.join(re.findall(r'\w+', text.casefold()))


def probe(bm25, cases):
    results = []
    for case in cases:
        expected = normalized(case['expected_answer'])
        targets = {c['chunk_id'] for c in bm25.chunks
                   if c.get('relative_path') == case['document']
                   and 'public' in c.get('authorization', [])
                   and expected in normalized(c.get('text', ''))}
        if not targets:
            raise ValueError('Fixture fact is missing from the expected public document')
        options = {'metadata_filter': {'authorization': {'$in': ['public']}}, 'allowed_roles': ['public']}
        original = bm25.retrieve(case['question'], top_k=30, **options)
        topic = topic_query(case['question'])
        projected = bm25.retrieve(topic, top_k=10, **options) if topic else []
        projected = [c for c in projected if c.get('score', 0) > 0]
        candidates = cap_candidates(fuse([original, projected], []), projected)
        results.append({'case': case['id'], 'question': case['question'], 'topic_query': topic,
                        'target_ids': sorted(targets),
                        'original_ranks': [i for i, c in enumerate(original, 1) if c['id'] in targets],
                        'topic_ranks': [i for i, c in enumerate(projected, 1) if c['id'] in targets],
                        'topic_candidates': [{'id': c['id'], 'path': c['metadata'].get('relative_path')}
                                             for c in projected],
                        'bounded_candidate_count': len(candidates),
                        'in_reserved_topic_slots': any(c['id'] in targets for c in candidates)})
    return {'cases': results, 'provider_calls': 0,
            'limitation': 'Lexical candidate recall only; does not measure final answer quality or replay planner/dense results'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    from pipeline.retrieval.bm25_retriever import BM25Retriever
    fixture = json.loads((ROOT / 'server/rag/eval/launch_cases.json').read_text(encoding='utf-8'))
    bm25 = BM25Retriever(str(ROOT / 'server/rag/pipeline/vector_store/metadata.json'))
    report = probe(bm25, fixture['singles'][:3])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    # The first saved regression is the missing canonical university vision.
    raise SystemExit(0 if report['cases'][0]['in_reserved_topic_slots'] else 1)
