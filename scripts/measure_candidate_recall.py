"""Measure first-stage lexical recall by question set and cutoff on the local bundle."""
import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
import re
import sys
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend([str(ROOT / 'server'), str(ROOT / 'server/rag')])

from pipeline.source_paths import current_source_path
from pipeline.retrieval.artifacts import artifact_dir, require_bundle
from pipeline.retrieval.bm25_retriever import BM25Retriever, heading_rank_factor
from pipeline.retrieval.rbac import get_allowed_roles
from pipeline.retrieval.relevance import fallback_relevance


def normalized(text):
    return ' '.join(re.findall(r'\w+', text.casefold()))


def source_key(url):
    parts = urlparse(url)
    return parts.netloc.removeprefix('www.') + parts.path.rstrip('/')


def csv_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        yield from csv.DictReader(stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--export-pools', type=Path, help='Write role-filtered top-30 IDs and judgments for offline model evaluation')
    args = parser.parse_args()
    manifest = require_bundle()
    pools = []
    index = BM25Retriever(artifact_dir() / 'metadata.json')
    data = ROOT / 'server/rag/eval'
    paths, urls = defaultdict(list), defaultdict(list)
    for chunk in index.chunks:
        record = (chunk['chunk_id'], chunk['authorization'], normalized(chunk['text']))
        paths[current_source_path(chunk['relative_path'])].append(record)
        if chunk.get('url'):
            urls[source_key(chunk['url'])].append(record)

    ranks = defaultdict(list)
    seen = set()

    def measure(group, question, answer, role, records):
        roles = get_allowed_roles(role)
        fact = normalized(answer)
        targets = {key for key, labels, text in records if set(roles).intersection(labels) and fact and fact in text}
        if not targets and group not in ('unsupported', 'absent_subject'):
            return False
        hits = index.retrieve(question, top_k=50, metadata_filter={'authorization': {'$in': roles}})
        rank = next((i for i, hit in enumerate(hits, 1) if hit['id'] in targets), 51)
        if args.export_pools:
            terms = index.distinct_terms(question)
            pools.append({
                'question': question, 'group': group, 'roles': roles, 'targets': sorted(targets),
                'pool': [hit['id'] for hit in hits[:30]],
                'guarded_scores': [fallback_relevance(question, hit['metadata']) *
                                   heading_rank_factor(terms, hit['metadata']) for hit in hits[:30]],
            })
        if targets:
            ranks[group].append(rank)
        return True

    for case in csv_rows(data / 'folder_questions.csv'):
        seen.add(case['question'])
        measure('folder', case['question'], case['answer_fragment'], case['role'], paths[case['document']])
    for case in json.loads((data / 'launch_cases.json').read_text())['singles']:
        seen.add(case['question'])
        if case.get('document'):
            measure('launch', case['question'], case['expected_answer'], 'public', paths[case['document']])
    # Bound overrepresented categories; only score facts verifiable in the expected public source.
    counts = Counter()
    for case in csv_rows(data / 'evaluation_dataset.csv'):
        question, category = case['Question'], case['Category']
        if question in seen or counts[category] >= 5:
            continue
        answer = ','.join([case['Expected Answer'] or '', *(case.get(None) or [])]).strip(',')
        if measure('additional', question, answer, 'public', urls[source_key(case['Expected Source'] or '')]):
            counts[category] += 1
            seen.add(question)
    if args.export_pools:
        for case in csv_rows(data / 'abstention_dataset.csv'):
            measure('unsupported', case['Question'], '', 'public', [])
        for case in csv_rows(data / 'absent_subject_questions.csv'):
            marker = normalized(case['absent_subject'])
            if any(marker in text for records in paths.values() for _, _, text in records):
                raise ValueError(f"Negative-control subject now occurs in corpus: {marker}")
            measure('absent_subject', case['question'], '', 'public', [])
        args.export_pools.write_text(json.dumps({'metadata_sha256': manifest['sha256']['metadata.json'],
                                               'cases': pools}), encoding='utf-8')
    for group, results in ranks.items():
        print(group, len(results), {k: sum(r <= k for r in results) for k in (1, 4, 10, 30, 50)})


if __name__ == '__main__':
    main()
