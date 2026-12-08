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
_voyage_session_lock = threading.Lock()
_voyage_session = None
_pinecone_client_lock = threading.Lock()
_pinecone_client = None


def _get_voyage_session():
    global _voyage_session
    if _voyage_session is None:
        with _voyage_session_lock:
            if _voyage_session is None:
                import requests
                session = requests.Session()
                adapter = requests.adapters.HTTPAdapter(pool_connections=16, pool_maxsize=16)
                session.mount('https://', adapter)
                _voyage_session = session
    return _voyage_session


def _get_pinecone_client():
    global _pinecone_client
    if _pinecone_client is None:
        with _pinecone_client_lock:
            if _pinecone_client is None:
                from pinecone import Pinecone
                _pinecone_client = Pinecone(api_key=os.environ['PINECONE_API_KEY'], timeout=10)
    return _pinecone_client


def _soft_fallback(query, candidates):
    """Preserve fused RRF order with soft lexical tie-break when guards are off."""
    if not candidates:
        return []
    if quality_guards_enabled():
        return retrieval_fallback(query, candidates)
    out = []
    for rank, candidate in enumerate(candidates, 1):
        lex = fallback_relevance(query, candidate.get('metadata', {}))
        score = float(candidate.get('multi_query_score') or (1.0 / (60 + rank)))
        out.append({
            **candidate,
            'relevance_score': max(score, 0.05),
            'reranked_score': max(score, 0.05),
            'fallback_relevance_score': lex,
            'cross_score': None,
        })
    out.sort(key=lambda c: (c['fallback_relevance_score'], c['relevance_score']), reverse=True)
    return out


def _rerank_document_text(candidate):
    meta = candidate.get('metadata', {}) or {}
    folder = folder_of(meta)
    headings = ' > '.join(str(meta.get(k) or '').strip() for k in ('h1', 'h2', 'h3') if meta.get(k))
    header_parts = []
    if folder:
        header_parts.append(f'Folder: {folder}')
    if meta.get('title'):
        header_parts.append(f"Document: {meta['title']}")
    if meta.get('program_name'):
        header_parts.append(f"Programme: {meta['program_name']}")
    if meta.get('academic_year') or meta.get('document_year'):
        header_parts.append(f"Year: {meta.get('academic_year') or meta.get('document_year')}")
    if meta.get('faculty_name'):
        header_parts.append(f"Faculty: {meta['faculty_name']}")
    if headings:
        header_parts.append(f'Section: {headings}')
    prefix = ' | '.join(header_parts)
    body = str(meta.get('text') or '')
    return f'{prefix}\n{body}' if prefix else body


def rank_candidates(query, candidates):
    """Score candidates with Voyage or Pinecone hosted reranker, failing closed unless guards are enabled."""
    global _rerank_retry_at
    mode = os.getenv('RERANKER_MODE', 'off').strip().lower()
    fallback = lambda: retrieval_fallback(query, candidates) if quality_guards_enabled() else []
    if mode == 'off':
        record_degraded('retrieval.reranker_disabled')
        return fallback(), 'reranker_disabled'
    if mode not in {'pinecone', 'voyage'}:
        raise ValueError('Unified retrieval supports RERANKER_MODE=off, voyage, or pinecone')
    if not candidates:
        return [], None
    with _rerank_lock:
        cooling = time.monotonic() < _rerank_retry_at
    if cooling:
        record_degraded('retrieval.reranker_cooldown')
        return fallback(), 'reranker_cooldown'
    try:
        if mode == 'voyage':
            return voyage_rerank(query, candidates), None
        return hosted_rerank(query, candidates), None
    except Exception:
        if mode == 'voyage' and os.getenv('PINECONE_API_KEY'):
            try:
                record_degraded('retrieval.voyage_fallback_pinecone')
                return hosted_rerank(query, candidates), 'voyage_fallback_pinecone'
            except Exception:
                pass
        record_degraded('retrieval.reranker_unavailable')
        with _rerank_lock:
            _rerank_retry_at = time.monotonic() + 60
        logger.warning('Hosted reranking (%s) unavailable; cooldown active, guarded_fallback=%s', mode, quality_guards_enabled())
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
    # Keep the bounded topic view and entity-matched hits intact before filling
    # remaining slots from fused RRF order.
    topic_ids = {c['id'] for c in topical[:min(10, limit)]}
    entity_budget = max(0, limit - len(topic_ids))
    entity_ids = {c['id'] for c in fused if c.get('entity_match') and c['id'] not in topic_ids}
    if len(entity_ids) > entity_budget:
        entity_ids = set(list(entity_ids)[:entity_budget])
    reserved = topic_ids | entity_ids
    regular = [c['id'] for c in fused if c['id'] not in reserved][:max(0, limit - len(reserved))]
    kept = reserved | set(regular)
    return [c for c in fused if c['id'] in kept]


def voyage_rerank(query, candidates):
    """Voyage AI hosted reranker (rerank-3-lite by default, 200M free tokens)."""
    if not candidates:
        return []
    candidates = candidates[:100]
    api_key = os.environ.get('VOYAGE_API_KEY', '').strip()
    if not api_key:
        raise RuntimeError('VOYAGE_API_KEY is not set')
    model = os.getenv('VOYAGE_RERANK_MODEL', 'rerank-3-lite').strip() or 'rerank-3-lite'
    session = _get_voyage_session()
    resp = session.post(
        'https://api.voyageai.com/v1/rerank',
        headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
        json={
            'model': model,
            'query': query,
            'documents': [_rerank_document_text(c) for c in candidates],
            'top_k': len(candidates),
            'truncation': True,
        },
        timeout=10,
    )
    resp.raise_for_status()
    rows = resp.json().get('data') or []
    output, seen = [], set()
    for row in rows:
        index = row.get('index')
        score = float(row.get('relevance_score', 0.0))
        if type(index) is not int or index not in range(len(candidates)) or index in seen or not math.isfinite(score):
            raise ValueError('Invalid Voyage reranker response')
        seen.add(index)
        prob = min(1.0, max(0.0, score))
        clamped = min(1 - 1e-7, max(1e-7, prob))
        output.append({
            **candidates[index],
            'relevance_score': prob,
            'reranked_score': prob,
            'cross_score': math.log(clamped / (1 - clamped)),
        })
    if len(seen) != len(candidates):
        raise ValueError('Incomplete Voyage reranker response')
    return sorted(output, key=lambda c: c['relevance_score'], reverse=True)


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
            documents=[{'id': str(i), 'text': _rerank_document_text(c)} for i, c in enumerate(candidates)],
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
    from institution_resolver import get_institution_resolver

    questions = plan['sub_queries']
    roles = get_allowed_roles(user_role)
    floor = float(os.getenv('AURA_MIN_RELEVANCE_SCORE', '0.02'))
    rel_ratio = float(os.getenv('AURA_RELATIVE_RELEVANCE_RATIO', '0.20'))
    pool_size = min(100, max(1, int(os.getenv('AURA_CANDIDATE_TOP_K', '30'))))
    bm25_top_k = max(40, pool_size)
    single_cap = max(1, int(os.getenv('AURA_FINAL_TOP_K', '5')))
    multi_cap = max(1, int(os.getenv('AURA_MULTI_PER_QUESTION_TOP_K', '4')))
    cap = single_cap if len(questions) == 1 else multi_cap
    boost = max(1.0, float(os.getenv('AURA_FOLDER_RRF_BOOST', '1.35')))
    resolver = get_institution_resolver()

    def _canonicalize_entities(raw_entities):
        norm = dict(raw_entities or {})
        if norm.get('faculty_name') and hasattr(pipeline, '_resolve_person_name'):
            res = pipeline._resolve_person_name(norm['faculty_name'])
            if res.get('confidence', 0.0) >= 85.0 and res.get('matches'):
                norm['faculty_name'] = res['matches'][0]['name']
        if norm.get('program_name') and hasattr(pipeline, '_canonical_program_name'):
            canonical = pipeline._canonical_program_name(norm['program_name'])
            if canonical:
                norm['program_name'] = canonical
        return norm

    def search(item):
        raw_query = item['query']
        search_query = pipeline._expand_semesters(resolver.resolve(raw_query))
        metadata_filter = pipeline._combine_filters(
            {"authorization": {"$in": roles}}, pipeline._academic_scope_filter(academic_scope))
        lexical = [c for c in pipeline.retriever.bm25.retrieve(
            search_query, top_k=bm25_top_k, metadata_filter=metadata_filter, allowed_roles=roles)
            if c.get('score') is None or c['score'] > 0]
        topic = topic_query(raw_query)
        topical = ([c for c in pipeline.retriever.bm25.retrieve(
            topic, top_k=10, metadata_filter=metadata_filter, allowed_roles=roles)
            if c.get('score') is None or c['score'] > 0] if topic else [])
        target_folders = {canonical_folder(f) for f in (item.get('folders') or [])}
        folder_lexical = []
        if target_folders:
            folder_filter = pipeline._combine_filters(
                metadata_filter, {"cluster": {"$in": sorted(target_folders)}})
            folder_lexical = [c for c in pipeline.retriever.bm25.retrieve(
                search_query, top_k=20, metadata_filter=folder_filter, allowed_roles=roles)
                if c.get('score') is None or c['score'] > 0]
        dense = []
        folder_dense = []
        if pipeline.retriever.index is not None:
            try:
                q_vec = pipeline.retriever.embed_query(search_query)
                if q_vec is not None:
                    response = pipeline.retriever.index.query(
                        vector=q_vec, top_k=50,
                        include_metadata=True, filter=metadata_filter)
                    dense = [{**c, 'metadata': local_chunks[c['id']]}
                             for c in response.get('matches', []) if c['id'] in local_chunks]
                    if target_folders:
                        folder_filter = pipeline._combine_filters(
                            metadata_filter, {"cluster": {"$in": sorted(target_folders)}})
                        f_resp = pipeline.retriever.index.query(
                            vector=q_vec, top_k=20,
                            include_metadata=True, filter=folder_filter)
                        folder_dense = [{**c, 'metadata': local_chunks[c['id']]}
                                        for c in f_resp.get('matches', []) if c['id'] in local_chunks]
            except Exception:
                record_degraded('retrieval.dense_unavailable')
                logger.exception('Dense retrieval failed; lexical and entity candidates remain available')
        canon_entities = _canonicalize_entities(item.get('entities', {}))
        entities = [
            {**c, 'entity_match': True}
            for c in pipeline.entity_retriever.retrieve_by_entities(
                canon_entities, allowed_roles=roles, academic_scope=academic_scope)
        ]
        hits = lexical + folder_lexical + dense + folder_dense
        eligible = pipeline._eligible_results(hits + entities + topical, academic_scope)
        def permitted(chunk):
            labels = chunk.get('metadata', {}).get('authorization') or []
            labels = [labels] if isinstance(labels, str) else labels
            labels = ['public' if r == 'guest' else r for r in labels]
            if user_role == 'student' and academic_scope is None and 'public' not in labels:
                return False
            return bool(set(labels).intersection(roles))
        ids = {c['id'] for c in eligible if permitted(c)}
        all_pools = (lexical, dense, entities, topical, folder_lexical, folder_dense)
        pools = [[c for c in pool if c['id'] in ids] for pool in all_pools]
        fused = fuse(pools, item['folders'], boost)
        fused = cap_candidates(fused, pools[3], pool_size)
        stages = {name: candidate_records(pool) for name, pool in zip(('lexical', 'dense', 'entity', 'topic'), pools[:4])}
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
    # Collapse exact content duplicates within the same source path so boilerplate
    # headers in different documents do not erase distinct sources.
    dedup, by_text = [], {}
    for chunk in combined:
        meta = chunk.get('metadata', {}) or {}
        rel_path = str(meta.get('relative_path') or meta.get('source_file') or '')
        text = ' '.join(str(meta.get('text', '')).split())
        key = (rel_path, text) if text else ('', str(chunk['id']))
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
        relevant = [c for c in relevant if c['relevance_score'] >= best * rel_ratio]
        query_terms = BM25Retriever.distinct_terms(item['query'])
        relevant.sort(key=lambda c: c['relevance_score'] * heading_rank_factor(query_terms, c['metadata']),
                      reverse=True)
        relevant = relevant[:cap]
        selected.append(relevant)
        per_question.append({'index': index, 'question': item['query'], 'chunks': len(relevant), 'in_context': False})
    merged = pipeline._merge_question_chunks(selected)
    if merged and hasattr(pipeline, '_expand_adjacent_chunks') and getattr(pipeline, 'chunk_by_coordinate', None):
        merged = pipeline._eligible_results(
            pipeline._expand_adjacent_chunks(merged, window=1),
            academic_scope,
        )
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
