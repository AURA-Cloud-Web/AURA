"""Check the first public BM25 passage for each abbreviation against the checked-in corpus."""
import csv
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'server/rag'))

from pipeline.retrieval.artifacts import artifact_dir, require_bundle
from pipeline.retrieval.bm25_retriever import BM25Retriever


def main():
    require_bundle()
    index = BM25Retriever(artifact_dir() / 'metadata.json')
    missed = []
    with (ROOT / 'server/rag/eval/abbreviation_questions.csv').open() as handle:
        cases = list(csv.DictReader(handle))
    for case in cases:
        hits = index.retrieve(case['question'], top_k=1,
                              metadata_filter={'authorization': {'$in': ['public']}})
        if not hits or case['answer'].casefold() not in hits[0]['metadata']['text'].casefold():
            missed.append(case['question'])
    print(f'{len(cases) - len(missed)}/{len(cases)} first passages contain the expected expansion', *missed, sep='\n')
    return bool(missed)


if __name__ == '__main__':
    sys.exit(main())
