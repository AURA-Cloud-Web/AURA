"""Replay folder questions with the local lexical index and guarded reranker; no provider calls."""
import argparse
import csv
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend([str(ROOT / 'server'), str(ROOT / 'server/rag')])

from eval.run_audit_eval import _audit_scope
from pipeline.source_paths import snapshot_paths
from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.retrieval.artifacts import artifact_dir, require_bundle
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.retrieval.entity_retriever import EntityRetriever
from pipeline.retrieval.planned_retrieval import folder_of, retrieve_planned
from pipeline.retrieval.rbac import get_allowed_roles


def normalized(text):
    return ' '.join(re.findall(r'\w+', text.casefold()))


def run(route, guards=True, subfolders=False, directory_hints=False):
    from pipeline.retrieval.reranker import Reranker
    from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline

    require_bundle()
    path = artifact_dir() / 'metadata.json'
    lexical = BM25Retriever(path)
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = SimpleNamespace(bm25=lexical, index=None)
    pipeline.entity_retriever = EntityRetriever(path, chunks=lexical.chunks)
    pipeline.builder = ContextBuilder()
    if route == 'legacy':
        # Replay post-retrieval ranking and context assembly with a fixed
        # generic plan and a real, role-filtered lexical candidate pool.
        pipeline.planner = SimpleNamespace(plan=lambda *args: {'retrieval_intent': 'general', 'entities': {}})
        pipeline.reranker = Reranker()
        pipeline.chunk_by_coordinate = {}
        pipeline._should_speculate = lambda query: False

        def search(query, plan, allowed_roles, academic_scope=None, **kwargs):
            filters = pipeline._combine_filters({'authorization': {'$in': allowed_roles}},
                                                pipeline._academic_scope_filter(academic_scope))
            return lexical.retrieve(query, top_k=30, metadata_filter=filters)
        pipeline._retrieve_dual_path = search

    def retrieve(question, folders, role, directory=None, scope=None):
        if route == 'legacy':
            return pipeline.get_context(question, user_role=role, academic_scope=scope, standalone=True)
        plan = {'sub_queries': [{'query': question, 'folders': folders, 'entities': {}}]}
        if directory_hints and directory:
            plan["sub_queries"][0]["hierarchical_folders"] = [directory]
        return retrieve_planned(pipeline, plan, role, academic_scope=scope)

    fixture = 'subfolder_questions.csv' if subfolders else 'folder_questions.csv'
    with (ROOT / 'server/rag/eval' / fixture).open(encoding='utf-8') as handle:
        cases = list(csv.DictReader(handle))
    # Use the old address only when testing a snapshot that predates the move.
    previous = snapshot_paths({c['relative_path'] for c in lexical.chunks})
    for case in cases:
        case['document'] = previous.get(case['document'], case['document'])
    if subfolders:
        expected = {Path(c['relative_path']).parent for c in lexical.chunks}
        # Exercise every additional collection once it has been indexed.
        uncovered = expected - {Path(row['document']).parent for row in cases}
        with (ROOT / 'server/rag/eval/regrouped_questions.csv').open(encoding='utf-8') as handle:
            cases.extend(c for c in csv.DictReader(handle) if Path(c['document']).parent in uncovered)
        if expected != {Path(c['document']).parent for c in cases}:
            raise ValueError('Subfolder coverage differs from indexed directories')
    folders = {folder_of(c) for c in lexical.chunks}
    if folders != {folder_of({'relative_path': c['document']}) for c in cases}:
        raise ValueError('Question coverage differs from the indexed folders')
    report = []
    with ContextThreadPoolExecutor(max_workers=1) as pipeline._multi_pool:
        pipeline.executor = pipeline._multi_pool
        for case in cases:
            path, question = case['document'], case['question']
            folder = folder_of({'relative_path': path})
            fact = normalized(case['answer_fragment'])
            allowed = set(get_allowed_roles(case['role']))
            # Test the stated synthetic student identity, never derive a profile from the expected source.
            scope = _audit_scope(case['role'])
            if scope and case.get('programme_id'):
                scope = replace(scope, programme_id=case['programme_id'], degree_level=case['degree_level'])
            targets = {c['chunk_id'] for c in lexical.chunks if c['relative_path'] == path and
                       allowed.intersection(c['authorization']) and (not scope or scope.document_is_eligible(c))
                       and fact in normalized(c['text'])}
            if not targets:
                raise ValueError(f'Expected accessible passage missing for {question}')
            # Supply the expected planner folder, never an expected document or answer.
            directory = Path(path).parent.as_posix().removeprefix("data/")
            result = retrieve(question, [folder], case['role'], directory, scope)
            if case['role'] != 'public':
                guest = retrieve(question, [folder], 'public', directory)
                if any('public' not in item['metadata']['authorization'] for item in guest['chunks']):
                    raise ValueError(f'Restricted material returned to guest in {folder}')
            docs = re.findall(r'<doc\b[^>]*>(.*?)</doc>', result['context'], re.S)
            if len(docs) != len(result['chunks']):
                raise ValueError('Context document mapping changed')
            for c in result['chunks']:
                if not allowed.intersection(c['metadata']['authorization']):
                    raise ValueError('Out-of-scope result')
            report.append({'question': question, 'folder': str(Path(path).parent) if subfolders else folder,
                           'source': any(c['metadata']['relative_path'] == path for c in result['chunks']),
                           'passage': any(c['id'] in targets and fact in normalized(body)
                                          for c, body in zip(result['chunks'], docs))})
        with (ROOT / 'server/rag/eval/abstention_dataset.csv').open(encoding='utf-8-sig') as handle:
            for negative in csv.DictReader(handle):
                query = negative['Question']
                chunks = retrieve(query, [], 'public')['chunks']
                if guards and chunks:
                    raise AssertionError(f'Unexpected evidence for abstention case: {query}')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--route', choices=('planned', 'legacy'), default='planned')
    parser.add_argument('--quality-guards', action=argparse.BooleanOptionalAction, default=True,
                        help='The default Render legacy route also supports soft ranking with guards off.')
    parser.add_argument('--subfolders', action='store_true', help='Check every indexed source directory')
    parser.add_argument('--directory-hints', action='store_true',
                        help='Simulate a correct nested planner selection for each subfolder case')
    args = parser.parse_args()
    if args.directory_hints and (not args.subfolders or args.route != 'planned'):
        parser.error('Directory hints require --subfolders --route planned')
    if args.route == 'planned' and not args.quality_guards:
        parser.error('The offline planned route requires guards to select any context.')
    os.environ.update(RERANKER_MODE='off', AURA_RAG_QUALITY_GUARDS=str(args.quality_guards).lower(),
                      AURA_MMR_ENABLED='false', AURA_MULTI_QUERY_ENABLED='false', AURA_COMPRESSION_ENABLED='false')
    rows = run(args.route, args.quality_guards, args.subfolders, args.directory_hints)
    args.output.write_text(json.dumps(rows, indent=2), encoding='utf-8')
    print({key: sum(r[key] for r in rows) for key in ('source', 'passage')}, 'of', len(rows))
    for row in rows:
        if not row['passage']:
            print(row['folder'], row['source'], row['question'])
    raise SystemExit(0 if all(row['passage'] for row in rows) else 1)
