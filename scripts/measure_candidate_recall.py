"""Measure first-stage lexical recall by question set and cutoff on the local bundle."""
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
import re
import sys
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend([str(ROOT / 'server'), str(ROOT / 'server/rag')])

from pipeline.retrieval.artifacts import artifact_dir, require_bundle
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.rbac import get_allowed_roles


def normalized(text):
    return ' '.join(re.findall(r'\w+', text.casefold()))


def source_key(url):
    parts = urlparse(url)
    return parts.netloc.removeprefix('www.') + parts.path.rstrip('/')


def csv_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        yield from csv.DictReader(stream)


def main():
    require_bundle()
    index = BM25Retriever(artifact_dir() / 'metadata.json')
    data = ROOT / 'server/rag/eval'
    paths, urls = defaultdict(list), defaultdict(list)
    for chunk in index.chunks:
        record = (chunk['chunk_id'], chunk['authorization'], normalized(chunk['text']))
        paths[chunk['relative_path']].append(record)
        if chunk.get('url'):
            urls[source_key(chunk['url'])].append(record)

    ranks = defaultdict(list)
    seen = set()

    def measure(group, question, answer, role, records):
        roles = get_allowed_roles(role)
        fact = normalized(answer)
        targets = {key for key, labels, text in records if set(roles).intersection(labels) and fact and fact in text}
        if not targets:
            return False
        hits = index.retrieve(question, top_k=50, metadata_filter={'authorization': {'$in': roles}})
        rank = next((i for i, hit in enumerate(hits, 1) if hit['id'] in targets), 51)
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
    for group, results in ranks.items():
        print(group, len(results), {k: sum(r <= k for r in results) for k in (1, 4, 10, 30, 50)})


if __name__ == '__main__':
    main()
