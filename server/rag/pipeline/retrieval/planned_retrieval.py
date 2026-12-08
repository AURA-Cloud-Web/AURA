"""Deterministic retrieval for an already validated folder plan; no chat calls."""
import logging
import math
import os
import threading
import time
from pathlib import PurePosixPath

from .bm25_retriever import BM25Retriever, heading_rank_factor
from .rbac import get_allowed_roles
from .topic_query import topic_query
from .relevance import fallback_relevance, quality_guards_enabled, retrieval_fallback
from pipeline.query_diagnostics import record_degraded

logger = logging.getLogger(__name__)
_rerank_lock = threading.Lock()
_rerank_retry_at = 0.0


def rank_candidates(query, candidates):
    """Never treat fusion ranks as calibrated relevance after a service failure."""
    global _rerank_retry_at
    mode = os.getenv('RERANKER_MODE', 'off').lower()
    fallback = lambda: retrieval_fallback(query, candidates) if quality_guards_enabled() else []
    if mode == 'off':
        record_degraded('retrieval.reranker_disabled')
        return fallback(), 'reranker_disabled'
    if mode != 'pinecone':
        raise ValueError('Unified retrieval supports RERANKER_MODE=off or pinecone')
    if not candidates:
        return [], None
    # The lock guards only the cooldown flag. Holding it across the network call
    # would serialize every concurrent request behind one 10 s rerank timeout.
    with _rerank_lock:
        cooling = time.monotonic() < _rerank_retry_at
    if cooling:
        record_degraded('retrieval.reranker_cooldown')
        return fallback(), 'reranker_cooldown'
    try:
        return hosted_rerank(query, candidates), None
    except Exception:
        record_degraded('retrieval.reranker_unavailable')
        with _rerank_lock:
            _rerank_retry_at = time.monotonic() + 60
        logger.warning('Hosted reranking unavailable; cooldown active, guarded_fallback=%s', quality_guards_enabled())
        return fallback(), 'reranker_unavailable'


def canonical_folder(name):
    return "student_faculty" if name == "student&faculty" else name


def folder_of(metadata):
    path = str(metadata.get('relative_path') or metadata.get('source_file') or '').replace('\\', '/')
    parts = PurePosixPath(path).parts
    if 'data' in parts:
        parts = parts[parts.index('data') + 1:]
    return canonical_folder(parts[0]) if parts else ''


def candidate_records(candidates):
    return [{'id': c['id'], 'rank': rank, **{key: c[key] for key in
             ('score', 'multi_query_score', 'relevance_score')
             if isinstance(c.get(key), (int, float)) and math.isfinite(c[key])}}
            for rank, c in enumerate(candidates, 1)]


def fuse(pools, folders, boost=1.35):
    merged = {}
    for pool in pools:
        seen = set()
        for rank, candidate in enumerate(pool, 1):
            key = candidate['id']
            if key in seen:
                continue
            seen.add(key)
            item = merged.setdefault(key, {**candidate, 'multi_query_score': 0.0})
            item['multi_query_score'] += 1 / (60 + rank)
    folders = {canonical_folder(folder) for folder in folders}
    for item in merged.values():
        if folder_of(item.get('metadata', {})) in folders:
            item['multi_query_score'] *= boost
    return sorted(merged.values(), key=lambda c: c['multi_query_score'], reverse=True)


def cap_candidates(fused, topical, limit=30):
    # Keep the bounded topic view intact; taking only its first few hits can
    # drop short sections before reranking (observed at topic rank six).
    topic_ids = {c['id'] for c in topical[:min(10, limit)]}
    regular = [c['id'] for c in fused if c['id'] not in topic_ids][:limit - len(topic_ids)]
    kept = topic_ids | set(regular)
    return [c for c in fused if c['id'] in kept]


def hosted_rerank(query, candidates):
    """Pinecone scores are probabilities, not local cross-encoder logits."""
    if not candidates:
        return []
    candidates = candidates[:100]
    from pinecone import Pinecone
    client = Pinecone(api_key=os.environ['PINECONE_API_KEY'], timeout=10)
    try:
        response = client.inference.rerank(
            model='bge-reranker-v2-m3', query=query,
            documents=[{'id': str(i), 'text': '\n'.join(str(c.get('metadata', {}).get(k) or '')
                        for k in ('title', 'h1', 'h2', 'h3', 'text'))} for i, c in enumerate(candidates)],
            top_n=len(candidates), return_documents=False,
            parameters={'truncate': 'END'},
        )
    finally:
        client.close()
    rows = response.data if hasattr(response, 'data') else response['data']
    output, seen = [], set()
    for row in rows:
        index = row.index if hasattr(row, 'index') else row['index']
        score = float(row.score if hasattr(row, 'score') else row['score'])
        if type(index) is not int or index not in range(len(candidates)) or index in seen or not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError('Invalid hosted reranker response')
        seen.add(index)
        probability = min(1 - 1e-7, max(1e-7, score))
        output.append({**candidates[index], 'relevance_score': score, 'reranked_score': score,
                       'cross_score': math.log(probability / (1 - probability))})
    if len(seen) != len(candidates):
        raise ValueError('Incomplete hosted reranker response')
    return sorted(output, key=lambda c: c['relevance_score'], reverse=True)


def retrieve_planned(pipeline, plan, user_role='public', academic_scope=None):
    from .artifacts import require_bundle
    require_bundle()
    if pipeline.retriever.bm25 is None or pipeline.entity_retriever is None:
        raise RuntimeError("Lexical/entity retrievers unavailable; install the retrieval bundle")
    local_chunks = {c['chunk_id']: c for c in pipeline.retriever.bm25.chunks}
    questions = plan['sub_queries']
    roles = get_allowed_roles(user_role)
    floor = float(os.getenv('AURA_MIN_RELEVANCE_SCORE', '0.02'))
    pool_size = min(100, max(1, int(os.getenv('AURA_CANDIDATE_TOP_K', '30'))))
    cap = max(1, int(os.getenv('AURA_MULTI_PER_QUESTION_TOP_K', '4')))
    boost = max(1.0, float(os.getenv('AURA_FOLDER_RRF_BOOST', '1.35')))

    def search(item):
        metadata_filter = pipeline._combine_filters(
            {"authorization": {"$in": roles}}, pipeline._academic_scope_filter(academic_scope))
        lexical = pipeline.retriever.bm25.retrieve(
            item['query'], top_k=pool_size, metadata_filter=metadata_filter, allowed_roles=roles)
        topic = topic_query(item['query'])
        topical = ([c for c in pipeline.retriever.bm25.retrieve(
            topic, top_k=10, metadata_filter=metadata_filter, allowed_roles=roles)
            if c.get('score', 0) > 0] if topic else [])
        dense = []
        if pipeline.retriever.index is not None:
            try:
                response = pipeline.retriever.index.query(
                    vector=pipeline.retriever.embed_query(item['query']), top_k=50,
                    include_metadata=True, filter=metadata_filter)
                # The deployed bundle is authoritative for active IDs and access
                # labels. Old namespace leftovers must not resurrect retired files.
                dense = [{**c, 'metadata': local_chunks[c['id']]}
                         for c in response.get('matches', []) if c['id'] in local_chunks]
            except Exception:
                record_degraded('retrieval.dense_unavailable')
                logger.exception('Dense retrieval failed; lexical and entity candidates remain available')
        entities = pipeline.entity_retriever.retrieve_by_entities(
            item.get('entities', {}), allowed_roles=roles, academic_scope=academic_scope)
        hits = lexical + dense
        eligible = pipeline._eligible_results(hits + entities + topical, academic_scope)
        def permitted(chunk):
            labels = chunk.get('metadata', {}).get('authorization') or []
            labels = [labels] if isinstance(labels, str) else labels
            labels = ['public' if r == 'guest' else r for r in labels]
            if user_role == 'student' and academic_scope is None and 'public' not in labels:
                return False
            return bool(set(labels).intersection(roles))
        ids = {c['id'] for c in eligible if permitted(c)}
        pools = [[c for c in pool if c['id'] in ids] for pool in (lexical, dense, entities, topical)]
        fused = fuse(pools, item['folders'], boost)
        fused = cap_candidates(fused, pools[-1], pool_size)
        stages = {name: candidate_records(pool) for name, pool in zip(('lexical', 'dense', 'entity', 'topic'), pools)}
        return fused, {**stages, 'fused': candidate_records(fused)}

    futures = [pipeline._multi_executor().submit(search, item) for item in questions]
    pools, search_stages = [], []
    for future in futures:
        try:
            pool, stages = future.result()
            pools.append(pool)
            search_stages.append(stages)
        except Exception:
            record_degraded('retrieval.subquery_failed')
            logger.exception('Planned sub-query retrieval failed')
            pools.append([])
            search_stages.append({'failed': True})
    combined = pipeline._merge_question_chunks(pools)
    # Collapse exact content duplicates after authorization, retaining all question memberships.
    dedup, by_text = [], {}
    for chunk in combined:
        text = ' '.join(chunk.get('metadata', {}).get('text', '').split())
        key = text or str(chunk['id'])
        if key in by_text:
            previous = by_text[key]
            previous['questions'] = sorted(set(previous['questions'] + chunk['questions']))
        else:
            by_text[key] = chunk
            dedup.append(chunk)
    # Score each sub-question's candidates against that sub-question alone. One
    # joined query gives a chunk a single score for every question, so passages
    # answering a sibling question outrank the right ones for this question.
    def rerank(index_item):
        index, item = index_item
        return rank_candidates(item['query'], [c for c in dedup if index in c['questions']])
    outcomes = list(pipeline._multi_executor().map(rerank, enumerate(questions, 1)))
    ranked_by_question = [ranked for ranked, _ in outcomes]
    degraded_reason = next((reason for _, reason in outcomes if reason), None)
    best_scored = {}
    for question_ranked in ranked_by_question:
        for c in question_ranked:
            if c['id'] not in best_scored or c['relevance_score'] > best_scored[c['id']]['relevance_score']:
                best_scored[c['id']] = c
    ranked = sorted(best_scored.values(), key=lambda c: c['relevance_score'], reverse=True)
    selected, per_question = [], []
    for index, item in enumerate(questions, 1):
        relevant = []
        for candidate in ranked_by_question[index - 1]:
            if candidate.get('retrieval_fallback'):
                score = fallback_relevance(item['query'], candidate.get('metadata', {}))
                if score <= 0:
                    continue
                candidate = {**candidate, 'relevance_score': score}
            if candidate['relevance_score'] >= floor:
                relevant.append(candidate)
        best = max((c['relevance_score'] for c in relevant), default=0)
        relevant = [c for c in relevant if c['relevance_score'] >= best * 0.08]
        query_terms = BM25Retriever.distinct_terms(item['query'])
        relevant.sort(key=lambda c: c['relevance_score'] * heading_rank_factor(query_terms, c['metadata']),
                      reverse=True)
        relevant = relevant[:cap]
        selected.append(relevant)
        per_question.append({'index': index, 'question': item['query'], 'chunks': len(relevant), 'in_context': False})
    merged = pipeline._merge_question_chunks(selected)
    built = pipeline.builder.build(merged, retrieval_intent='general', widen=True, n_questions=len(questions))
    included = [merged[i] for i in built.get('included', range(len(merged)))]
    for item in per_question:
        item['in_context'] = any(item['index'] in c['questions'] for c in included)
    context = built['context']
    notes = pipeline._no_evidence_notes(per_question)
    if notes:
        context = context.replace('\n</context>', '\n' + '\n'.join(notes) + '\n</context>')
    return {**built, 'context': context, 'chunks': included, 'plan': plan,
            'standalone_query': ' '.join(q['query'] for q in questions),
            'per_question': per_question, 'top_k_before_rerank': len(dedup),
            'top_k_after_rerank': len(included),
            'retrieval_stages': {'queries': search_stages, 'reranked': candidate_records(ranked),
                                 'selected': candidate_records(included)},
            'retrieval_queries': [{'query': q['query'], 'topic_query': topic_query(q['query']),
                                   'folders': q['folders']} for q in questions],
            'degraded': [degraded_reason] if degraded_reason else [],
            'abstention_reason': None if included else degraded_reason or 'no_relevant_documents'}
