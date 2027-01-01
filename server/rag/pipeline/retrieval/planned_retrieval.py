"""Deterministic retrieval for an already validated folder plan; no chat calls."""
import logging
import math
import os
import re
import threading
import time

from .bm25_retriever import BM25Retriever, heading_rank_factor
from .course_codes import asks_about_course_contents, prefer_course_offerings
from .graph_lite import graph_lite_enabled
from .hinglish_search import english_search_text
from .rbac import get_allowed_roles
from .reranker import canonical_folder, folder_of, rerank_document_text, reranker_mode
from .lambda_reranker import LAMBDA_TIMEOUT_SECONDS, fuse_selected, gte_loose_score, lambda_rerank
from . import outside_scope, programme_match
from .policy_evidence import partial_procedure
from .shorthand import plain_wording
from .record_evidence import record_lookup
from .situation import evidence_allowed, situation
from .topic_query import rank_topic_hits, single_unit_page, topic_query, university_level
from .relevance import answer_matcher, _lookup_terms, _terms, fallback_relevance, quality_guards_enabled, retrieval_fallback
from .relevance import gte_rescue_enabled, rescue_ranked_enabled, subject_supported
from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.query_diagnostics import count_event, record_degraded, record_search
from pipeline.model_call_budget import ModelBudgetExceeded, charge_operation
from pipeline.performance.profiling import track

logger = logging.getLogger(__name__)
_rerank_lock = threading.Lock()
_rerank_retry_at = 0.0
_lambda_retry_at = 0.0
_lambda_failures = 0
# A question can have three parts but Lambda has two slots, so one part waits.
# It waits only while a normal call (4.3 s at the 95th percentile) still fits.
_LAMBDA_CALL_SECONDS = 4.5
_LAMBDA_MIN_QUEUE_SECONDS = 0.25
_LAMBDA_FAILURE_LIMIT = 2
# With less time than this a healthy reranker can run out of time too.
_FAIR_RERANK_SECONDS = 3.0
_lambda_pool = ContextThreadPoolExecutor(max_workers=2, thread_name_prefix="lambda-rerank")
_lambda_slots = threading.BoundedSemaphore(2)
_voyage_session_lock = threading.Lock()
_voyage_session = None
_pinecone_client_lock = threading.Lock()
_pinecone_client = None
_PINECONE_RERANK_WORKERS = 2
_pinecone_rerank_pool = ContextThreadPoolExecutor(
    max_workers=_PINECONE_RERANK_WORKERS, thread_name_prefix="pinecone-rerank",
)
_pinecone_rerank_slots = threading.BoundedSemaphore(_PINECONE_RERANK_WORKERS)


_YEAR = re.compile(r"\b20\d\d\b")
_COURSE = re.compile(r"\b[A-Za-z]{2}\d{3}\b")
# Some course pages write the code as "HM 344".
_SPACED_COURSE = re.compile(r"\b([A-Z]{2})[ \u00a0-](\d{3})\b")


_IDENTITY_QUESTION = re.compile(r"\s*(?:who\s+is|who['’]s|tell\s+me\s+about)\b", re.I)


def _year_and_course_miss(query, candidate):
    meta = candidate.get("metadata") or {}
    seen = _SPACED_COURSE.sub(r"\1\2", " ".join(str(meta.get(k) or "") for k in (
        "title", "h1", "h2", "h3", "text", "academic_year", "relative_path"))).lower()
    years = set(_YEAR.findall(query))
    if years and not any(year in seen for year in years):
        return "wrong_year"
    if not all(code.lower() in seen for code in _COURSE.findall(query)):
        return "missing_course_code"
    return None


def _strong_rerank_miss(query, candidate, limit=None):
    """Return why a hosted score cannot rescue a passage, or None when it can.

    A high real reranker score keeps a passage the word filter rejected,
    unless a year or course code in the question is absent from the passage.
    AURA_STRONG_RERANK_THRESHOLD=1.1 switches the rescue off.
    """
    if candidate.get("cross_score") is None:
        return "no_word_match"
    if limit is None:
        limit = float(os.getenv("AURA_STRONG_RERANK_THRESHOLD", "0.70"))
    if candidate.get("relevance_score", 0.0) < limit:
        return "no_word_match"
    return _year_and_course_miss(query, candidate)


def _strong_rerank(query, candidate):
    return _strong_rerank_miss(query, candidate) is None


# Without this, a rule for one programme or place is offered as everyone's.
_LOOSE_MATCH = (
    "These documents only loosely match this question. They may be about another programme, "
    "place or rule. Answer only what they state directly about what was asked. If they do not, "
    "say the information was not found, and do not offer a rule or figure for something else."
)


_OTHER_YEAR = (
    "Some of these documents may cover a different year than the one asked about. If a document "
    "names another year, say which year it covers and never present its rule or figure as the one "
    "for the year asked."
)


# Places kept in the pool for the leader of each whole-corpus search. Two per search
# pushed out good passages at the end of the pool when the folder was right.
LANE_LEADERS = 1

# Share of a question's words a passage must hold in a full search outage.
KEYWORD_ONLY_SHARE = 0.8


def _rescuable(query, candidates):
    """Candidates a rescue may use, after the year and course code check.

    A passage that does not mention the asked year is normally left out. Policies
    are kept for one year only and profiles carry no year, so the right passage
    can be ranked first and still be left out. With the flag on it stays, marked
    ``other_year``, when it outscored every passage that mentions the year.
    """
    misses = [_strong_rerank_miss(query, c, limit=0.0) for c in candidates]
    usable = [c for c, miss in zip(candidates, misses) if miss is None]
    if not rescue_ranked_enabled():
        return usable
    best = max((c["relevance_score"] for c in usable), default=0.0)
    codes = [code.lower() for code in _COURSE.findall(query)]
    kept = []
    for c, miss in zip(candidates, misses):
        if miss is None:
            kept.append(c)
        elif miss == "wrong_year" and not codes and c["relevance_score"] > best:
            kept.append({**c, "other_year": True})
    return kept


def _gte_supported_passages(query, candidates, floor=0.0):
    """Recover corroborated GTE passages only after ordinary selection abstains."""
    if not gte_rescue_enabled():
        return []
    if not candidates or "gte_bonus" not in candidates[0]:
        return []
    terms = _lookup_terms(query)
    if len(terms) < 3:
        return []
    # Do not trade a missing identifier, acronym or proper name for overlap
    # on generic words such as "office", "hours" and "location".
    identifiers = _terms(" ".join(re.findall(
        r"\b(?:[A-Z]{2,}|[a-zA-Z]*\d\w*|(?<!^)[A-Z][a-z]+)\b", query
    ))) & terms
    supported = []
    anchor_terms = set()
    # A lower passage may lead only when it holds an identifier from the question.
    may_start_lower = rescue_ranked_enabled() and bool(identifiers)
    for position, hit in enumerate(candidates[:5]):
        leading = not supported
        if position and leading and not may_start_lower:
            return []
        if ("gte_bonus" not in hit or hit.get("retrieval_fallback")
                or _strong_rerank_miss(query, hit, limit=max(floor, 0.80))):
            continue
        meta = hit.get("metadata") or {}
        visible = _terms(" ".join(str(meta.get(k) or "") for k in ("title", "h1", "h2", "h3", "text")))
        matched = terms & visible
        if not identifiers <= matched or len(matched) < max(3, 0.6 * len(terms)):
            continue
        # Below the usual cutoff, require independent corroboration.
        # A detailed query can supply it directly. Otherwise a secondary
        # passage must share three query terms with the validated leader.
        if hit["relevance_score"] < 0.85:
            if not leading:
                if len(matched & anchor_terms) < 3:
                    continue
            elif len(matched) < max(5, 0.7 * len(terms)):
                continue
        body = re.sub(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", "",
                      str(meta.get("text") or ""), flags=re.M)
        min_body = 3 if leading and hit["relevance_score"] < 0.85 else 1
        if len(matched & _terms(body)) >= min_body and subject_supported(query, [hit]):
            supported.append(hit)
            if leading:
                anchor_terms = matched
    return supported


def _gte_loose_passages(query, candidates, outside, floor=0.0):
    """GTE order just below the trusted score, for a question left with nothing.

    The caller marks these passages as a loose match, so the answer model is
    told to decline when they do not state what was asked.
    """
    limit = gte_loose_score()
    if not limit:
        return []
    scored = [c for c in candidates
              if "gte_bonus" in c and not c.get("retrieval_fallback")
              and c.get("relevance_score", 0.0) >= floor
              and outside_scope.supports(outside, c.get("metadata") or {})]
    usable = _rescuable(query, scored)
    if max((c["relevance_score"] for c in usable), default=0.0) < limit:
        return []
    return usable


def _borderline_evidence(query, candidates):
    """The best passages for a question whose passages were all dropped.

    One ordinary word missing from a passage is enough for the word filter to
    drop it, so a question can lose every passage although the reranker was
    fairly sure of some. Showing the answer model those few lets it answer, or
    say that they don't hold the answer. Passages about another year or course
    stay dropped. Only real reranker scores count.
    """
    if os.getenv("AURA_RAG_BORDERLINE_EVIDENCE", "false").strip().lower() != "true":
        return []
    if any(c.get("retrieval_fallback") or "gte_bonus" in c for c in candidates):
        return []
    limit = float(os.getenv("AURA_BORDERLINE_MIN_SCORE", "0.50"))
    usable = _rescuable(query, candidates)
    best = max((c["relevance_score"] for c in usable), default=0.0)
    if best < limit:
        return []
    return [c for c in usable if c["relevance_score"] >= 0.5 * best]


def _reworded_matches(query, candidates, outside, floor=0.0):
    """Passages that match a question left with nothing once its wording is made plain.

    English pages never hold "kitne", and an alumni record says "Tata Consultancy
    Services", not "tcs". Try the English words of a Hinglish question, then its
    shorthand as this passage spells it. The new wording must match in full, and
    the year, course code and outside-name checks still apply.
    """
    english = english_search_text(query)
    lookup = record_lookup(query)
    kept = []
    for c in candidates:
        meta = c.get("metadata") or {}
        lexical = bool(c.get("retrieval_fallback")) or "gte_bonus" in c
        if (_year_and_course_miss(query, c) or not outside_scope.supports(outside, meta)
                or not lexical and c["relevance_score"] < floor):
            continue
        score = 0.0
        if english:
            score = fallback_relevance(english, meta) or _paired_sibling_relevance(english, c, candidates)
        if score <= 0 and (plain := plain_wording(english or query, meta)):
            score = fallback_relevance(plain, meta)
        if score <= 0 and lookup and lookup.matches(meta):
            # A labelled value can repair a word mismatch, never a low
            # model score. Preserve real scores for ranking and diagnostics.
            if c.get("cross_score") is not None:
                if c["relevance_score"] >= floor:
                    kept.append({**c, "record_evidence": lookup.kind, "fallback_relevance_score": 1.0})
                continue
            c = {**c, "record_evidence": lookup.kind}
            score = 1.0
        if score > 0:
            kept.append({**c, "relevance_score": score, "cross_score": None} if lexical
                        else {**c, "fallback_relevance_score": score})
    return kept


def _keyword_only_matches(query, candidates, outside):
    """Best keyword hits when neither the reranker nor dense search answered.

    The word filter wants nearly every word of the question in one passage. With
    no model score to fall back on, one ordinary word can empty the evidence. Keep
    a leading hit that holds every name, code and number asked about and most of
    the other words. The caller marks these passages as a loose match.
    """
    if not all(c.get("retrieval_fallback") and c.get("cross_score") is None and not c.get("dense_score")
               for c in candidates):
        return []
    terms = _lookup_terms(query)
    if len(terms) < 3:
        return []
    exact = _terms(" ".join(re.findall(
        r"\b(?:[A-Z]{2,}|[a-zA-Z]*\d\w*|(?<!^)[A-Z][a-z]+)\b", query))) & terms
    kept = []
    for c in candidates[:5]:
        meta = c.get("metadata") or {}
        if (_year_and_course_miss(query, c) or not outside_scope.supports(outside, meta)
                or not subject_supported(query, [c])):
            continue
        visible = _terms(" ".join(str(meta.get(k) or "") for k in ("title", "h1", "h2", "h3", "text")))
        body = re.sub(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", "", str(meta.get("text") or ""), flags=re.M)
        matched = terms & visible
        if exact <= matched and len(matched) >= max(2, KEYWORD_ONLY_SHARE * len(terms)) and len(matched & _terms(body)) >= 2:
            kept.append({**c, "relevance_score": 0.5, "cross_score": None})
    return kept


def _missed_top_records(query, ranked, relevant, outside, floor=0.0):
    """Best-ranked passages that match in full once the wording is made plain.

    Without these, "asha rao hmc" keeps other members of the committee and drops
    the record of the person asked about, so the answer says it was not found.
    """
    if not relevant:
        return []
    kept = {c["id"] for c in relevant}
    return [c for c in _reworded_matches(query, ranked[:3], outside, floor) if c["id"] not in kept]


class _RerankBusy(RuntimeError):
    """Existing calls are using all hosted rerank workers."""


def _rerank_http_timeout(default_seconds: float = 6.0):
    """Bound rerank HTTP wait to remaining chat budget; return None if too little time remains for generation."""
    try:
        from pipeline.model_call_budget import remaining_seconds
        rem = remaining_seconds()
    except ModelBudgetExceeded:
        return None
    except Exception:
        return default_seconds
    if rem is None:
        return default_seconds
    if rem - 8.0 < _FAIR_RERANK_SECONDS:
        return None
    return min(default_seconds, rem - 8.0)


def _ran_out_of_time(exc, timeout):
    """True when this question had too little time left, which says nothing about the provider."""
    return isinstance(exc, ModelBudgetExceeded) or (isinstance(exc, TimeoutError) and timeout < _FAIR_RERANK_SECONDS)


def _get_voyage_session():
    global _voyage_session
    if _voyage_session is None:
        with _voyage_session_lock:
            if _voyage_session is None:
                import requests
                from urllib3.util.retry import Retry

                session = requests.Session()
                retries = Retry(
                    total=1, backoff_factor=0.2, allowed_methods={"POST"},
                    status_forcelist=(429, 500, 502, 503, 504),
                    respect_retry_after_header=False,
                )
                adapter = requests.adapters.HTTPAdapter(
                    pool_connections=16, pool_maxsize=16, max_retries=retries,
                )
                session.mount('https://', adapter)
                _voyage_session = session
    return _voyage_session


def _get_pinecone_client():
    global _pinecone_client
    if _pinecone_client is None:
        with _pinecone_client_lock:
            if _pinecone_client is None:
                from pinecone import Pinecone, RetryConfig
                # Disable SDK retries on the rerank client so 429/5xx opens the
                # shared cooldown immediately instead of burning ~6s in backoff.
                _pinecone_client = Pinecone(
                    api_key=os.environ['PINECONE_API_KEY'],
                    timeout=10,
                    retry_config=RetryConfig(max_retries=0),
                )
    return _pinecone_client


def _soft_fallback(query, candidates):
    """Keep fused rank and use lexical evidence as a secondary signal."""
    if quality_guards_enabled():
        return retrieval_fallback(query, candidates)
    return [
        {
            **candidate,
            "cross_score": None,
            "relevance_score": 0.0,
            "fallback_relevance_score": fallback_relevance(query, candidate.get("metadata", {})),
        }
        for candidate in sorted(candidates, key=lambda c: c.get("multi_query_score", 0), reverse=True)
    ]


def _bounded_hosted_rerank(query, candidates, timeout):
    # A question can have more parts than there are slots. With quality
    # guards on, wait for a free slot, within the time this call may use,
    # before falling back.
    return _bounded_call(_pinecone_rerank_pool, _pinecone_rerank_slots, hosted_rerank,
                         query, candidates, timeout, wait=quality_guards_enabled())


def _bounded_call(pool, slots, provider, query, candidates, timeout, wait=False, max_wait=None):
    # The SDK takes a client-wide timeout. Limit the caller's wait and keep
    # a timed-out call's slot occupied until the SDK actually returns.
    if not wait:
        if not slots.acquire(blocking=False):
            raise _RerankBusy
    else:
        started = time.monotonic()
        queue_budget = timeout if max_wait is None else min(timeout, max_wait)
        if not slots.acquire(timeout=queue_budget):
            raise _RerankBusy
        timeout -= time.monotonic() - started
        if timeout <= 0:
            slots.release()
            raise _RerankBusy
    try:
        future = pool.submit(provider, query, candidates)
    except BaseException:
        slots.release()
        raise
    future.add_done_callback(lambda _: slots.release())
    try:
        return future.result(timeout=timeout)
    except TimeoutError:
        future.cancel()
        record_degraded('retrieval.reranker_deadline')
        raise


def rank_candidates(query, candidates):
    """Score candidates with a hosted provider or retain the fused pool for fallback."""
    global _rerank_retry_at, _lambda_retry_at, _lambda_failures
    mode = reranker_mode("off")
    if mode == 'off':
        record_degraded('retrieval.reranker_disabled')
        return _soft_fallback(query, candidates), 'reranker_disabled'
    if mode not in {'pinecone', 'voyage', 'lambda'}:
        raise ValueError('Unified retrieval supports RERANKER_MODE=off, lambda, voyage, or pinecone')
    if not candidates:
        return [], None
    with _rerank_lock:
        cooling = time.monotonic() < _rerank_retry_at
    # The backup provider has its own cooldown, independent of Lambda.
    if cooling and mode != "lambda":
        record_degraded('retrieval.reranker_cooldown')
        return _soft_fallback(query, candidates), 'reranker_cooldown'
    timeout = _rerank_http_timeout(LAMBDA_TIMEOUT_SECONDS) if mode == 'lambda' else _rerank_http_timeout()
    if timeout is None:
        record_degraded('retrieval.reranker_budget_skip')
        return _soft_fallback(query, candidates), 'reranker_budget_skip'
    if mode == 'lambda':
        deadline = time.monotonic() + timeout + 2.0
        with _rerank_lock:
            skip = time.monotonic() < _lambda_retry_at
        if not skip:
            try:
                ranked = _bounded_call(
                    _lambda_pool, _lambda_slots, lambda_rerank, query, candidates,
                    timeout, wait=True,
                    max_wait=max(_LAMBDA_MIN_QUEUE_SECONDS, timeout - _LAMBDA_CALL_SECONDS),
                )
            except _RerankBusy:
                record_degraded('retrieval.lambda_busy')
            except Exception as exc:
                record_degraded('retrieval.lambda_failed')
                with _rerank_lock:
                    _lambda_failures += not _ran_out_of_time(exc, timeout)
                    if _lambda_failures >= _LAMBDA_FAILURE_LIMIT:
                        _lambda_retry_at = time.monotonic() + 60
                        _lambda_failures = 0
            else:
                with _rerank_lock:
                    _lambda_failures = 0
                    _lambda_retry_at = 0.0
                return ranked, None
        else:
            record_degraded('retrieval.lambda_cooldown')
        # A failed Pinecone backup must not suppress healthy Lambda requests.
        with _rerank_lock:
            backup_cooling = time.monotonic() < _rerank_retry_at
        if backup_cooling:
            record_degraded('retrieval.reranker_cooldown')
            return _soft_fallback(query, candidates), 'reranker_cooldown'
        # Recheck the chat budget after a cold start. Never retry Lambda.
        timeout = _rerank_http_timeout(min(6.0, deadline - time.monotonic()))
        if timeout is None or timeout <= 0 or not os.getenv('PINECONE_API_KEY'):
            return _soft_fallback(query, candidates), 'lambda_unavailable'
    try:
        if mode == 'lambda':
            ranked = _bounded_hosted_rerank(query, candidates, timeout)
            record_degraded('retrieval.lambda_fallback_pinecone')
            return ranked, 'lambda_fallback_pinecone'
        if mode == 'voyage':
            return voyage_rerank(query, candidates), None
        return _bounded_hosted_rerank(query, candidates, timeout), None
    except _RerankBusy:
        record_degraded('retrieval.reranker_busy')
        return _soft_fallback(query, candidates), 'reranker_busy'
    except Exception as exc:
        if mode == 'voyage' and os.getenv('PINECONE_API_KEY'):
            try:
                timeout = _rerank_http_timeout()
                if timeout is not None:
                    ranked = _bounded_hosted_rerank(query, candidates, timeout)
                    record_degraded('retrieval.voyage_fallback_pinecone')
                    return ranked, 'voyage_fallback_pinecone'
            except Exception:
                pass
        record_degraded('retrieval.reranker_unavailable')
        if _ran_out_of_time(exc, timeout):
            return _soft_fallback(query, candidates), 'reranker_unavailable'
        with _rerank_lock:
            _rerank_retry_at = time.monotonic() + 60
        logger.warning('Hosted reranking (%s) unavailable; cooldown active, guarded_fallback=%s', mode, quality_guards_enabled())
        return _soft_fallback(query, candidates), 'reranker_unavailable'


def document_key(metadata):
    return metadata.get('relative_path') or metadata.get('source_file') or metadata.get('document_id')


def candidate_records(candidates):
    return [{'id': c['id'], 'rank': rank, **{key: c[key] for key in
             ('score', 'multi_query_score', 'relevance_score')
             if isinstance(c.get(key), (int, float)) and math.isfinite(c[key])}}
            for rank, c in enumerate(candidates, 1)]


def _chunk_folder_path(metadata):
    from pipeline.folder_selection.registry import canonicalize_folder_path

    rel_path = str(metadata.get('relative_path') or metadata.get('path') or metadata.get('source_file') or '')
    return canonicalize_folder_path(rel_path, strip_filename=True) or canonical_folder(folder_of(metadata))


def fuse(
    pools,
    folders,
    boost=1.35,
    *,
    hierarchical_folders=None,
    secondary_folders=None,
    secondary_boost=1.15,
    excluded_folders=None,
    hard_restrict=False,
):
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
            if candidate.get('dense_score') is not None:
                item['dense_score'] = max(
                    float(item.get('dense_score') or 0.0),
                    float(candidate.get('dense_score') or 0.0),
                )
            if candidate.get('entity_match'):
                item['entity_match'] = True

    use_hierarchical = bool(hierarchical_folders or secondary_folders or excluded_folders or hard_restrict)
    if not use_hierarchical:
        folders = {canonical_folder(folder) for folder in folders}
        for item in merged.values():
            if folder_of(item.get('metadata', {})) in folders:
                item['multi_query_score'] *= boost
        return sorted(merged.values(), key=lambda c: c['multi_query_score'], reverse=True)

    from pipeline.folder_selection.registry import folder_matches_or_descendant

    primary_targets = tuple(hierarchical_folders or ())
    secondary_targets = tuple(secondary_folders or ())
    excluded_targets = tuple(excluded_folders or ())
    legacy_folders = {canonical_folder(folder) for folder in (folders or ())}

    kept = []
    for item in merged.values():
        meta = item.get('metadata', {}) or {}
        chunk_path = _chunk_folder_path(meta)
        if excluded_targets and chunk_path and any(
            folder_matches_or_descendant(chunk_path, ex) for ex in excluded_targets
        ):
            continue
        in_primary = bool(
            (primary_targets and chunk_path and any(folder_matches_or_descendant(chunk_path, t) for t in primary_targets))
            or (not primary_targets and folder_of(meta) in legacy_folders)
        )
        in_secondary = bool(
            not in_primary
            and secondary_targets
            and chunk_path
            and any(folder_matches_or_descendant(chunk_path, t) for t in secondary_targets)
        )
        if hard_restrict and not in_primary:
            continue
        if in_primary:
            item['multi_query_score'] *= boost
        elif in_secondary:
            item['multi_query_score'] *= secondary_boost
        kept.append(item)
    return sorted(kept, key=lambda c: c['multi_query_score'], reverse=True)


def keep_lane_leaders(capped, fused, lexical, dense, count=LANE_LEADERS):
    """Keep the best whole-corpus hits in the pool when the chosen folder misses them.

    A chunk inside a chosen folder is found by four searches, one outside it by
    two at most. So a wrong folder choice fills the pool and can push out even
    the top hit of both whole-corpus searches. They take the last places here;
    the reranker and the evidence checks still decide whether they are used.
    """
    present = {c['id'] for c in capped}
    allowed = {c['id']: c for c in fused}
    missing = []
    for pool in (lexical, dense):
        for hit in pool[:count]:
            if hit['id'] in allowed and hit['id'] not in present:
                present.add(hit['id'])
                missing.append(allowed[hit['id']])
    # Something is missing only when the pool is full. Entity matches keep their place.
    spare = [c['id'] for c in capped if not c.get('entity_match')][::-1][:len(missing)]
    return [c for c in capped if c['id'] not in spare] + missing[:len(spare)]


def cap_candidates(fused, topical, limit=30):
    # Keep the bounded topic view and entity-matched hits intact before filling
    # remaining slots from fused RRF order.
    topic_ids = {c['id'] for c in topical[:min(10, limit)]}
    entity_budget = max(0, limit - len(topic_ids))
    entity_ids = [c['id'] for c in fused if c.get('entity_match') and c['id'] not in topic_ids]
    reserved = topic_ids | set(entity_ids[:entity_budget])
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
    charge_operation("reranking")
    resp = session.post(
        'https://api.voyageai.com/v1/rerank',
        headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
        json={
            'model': model,
            'query': query,
            'documents': [rerank_document_text(c) for c in candidates],
            'top_k': len(candidates),
            'truncation': True,
        },
        timeout=_rerank_http_timeout(6.0) or 6.0,
    )
    resp.raise_for_status()
    rows = resp.json().get('data') or []
    output, seen = [], set()
    for row in rows:
        index = row.get('index')
        score = row.get('relevance_score')
        if (type(index) is not int or index not in range(len(candidates)) or index in seen
                or type(score) not in (int, float) or not 0 <= score <= 1):
            raise ValueError('Invalid Voyage reranker response')
        seen.add(index)
        prob = float(score)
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


def _is_rerank_rate_limit_error(exc: BaseException) -> bool:
    status = getattr(exc, "status", None)
    if status is None:
        status = getattr(exc, "status_code", None)
    if status == 429:
        return True
    msg = str(exc).lower()
    return "429" in msg or "too many requests" in msg or "rate limit" in msg


def hosted_rerank(query, candidates):
    """Pinecone scores are probabilities, not local cross-encoder logits."""
    if not candidates:
        return []
    candidates = candidates[:100]
    client = _get_pinecone_client()
    charge_operation("reranking")
    documents = [{'id': str(i), 'text': rerank_document_text(c)} for i, c in enumerate(candidates)]
    # A 429 is a provider admission decision. Retrying the identical batch in
    # the same request consumes the answer's remaining latency budget and
    # normally receives the same decision. Let rank_candidates open its shared
    # cooldown and use the guarded lexical fallback immediately.
    response = client.inference.rerank(
        model='bge-reranker-v2-m3', query=query,
        documents=documents,
        top_n=len(candidates), return_documents=False,
        parameters={'truncate': 'END'},
    )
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


def _paired_sibling_relevance(query, candidate, pool):
    """Score a candidate paired with a close/preamble sibling chunk from the same doc."""
    meta = candidate.get('metadata') or {}
    doc = document_key(meta)
    cand_idx = meta.get('chunk_index')
    if not doc or cand_idx is None:
        return 0.0
    anchors = _lookup_terms(query)
    if not anchors:
        return 0.0
    cand_text = str(meta.get('text') or '')
    if not (anchors & _terms(cand_text)):
        return 0.0
    cand_idx = int(cand_idx)
    best = 0.0
    for other in pool:
        if other.get('id') == candidate.get('id'):
            continue
        ometa = other.get('metadata') or {}
        if document_key(ometa) != doc or ometa.get('chunk_index') is None:
            continue
        other_idx = int(ometa['chunk_index'])
        if abs(cand_idx - other_idx) > 2 and other_idx != 0 and cand_idx != 0:
            continue
        combined = {
            **meta,
            'h2': ' '.join(filter(None, (str(meta.get('h2') or ''), str(ometa.get('h2') or '')))),
            'h3': ' '.join(filter(None, (str(meta.get('h3') or ''), str(ometa.get('h3') or '')))),
            'text': cand_text + '\n' + str(ometa.get('text') or ''),
        }
        score = fallback_relevance(query, combined)
        if score > 0:
            best = max(best, round(0.75 * score, 4))
    return best


def _keeps_every_passage(chunks, built, wider, wider_built):
    """Whether added neighbours left room for all the text that was there before."""
    def shown(items, result):
        texts = result.get('evidence_texts') or {}
        return {items[i]['id']: len(texts.get(n, ''))
                for n, i in enumerate(result.get('included') or (), 1)}
    before, after = shown(chunks, built), shown(wider, wider_built)
    return all(after.get(key, -1) >= size for key, size in before.items())


def _heading_coverage(query_terms, metadata):
    """Fraction of effective query terms present anywhere in a chunk's heading hierarchy."""
    if not query_terms:
        return 0.0
    heading_terms = set()
    for field in ('title', 'h1', 'h2', 'h3'):
        heading_terms.update(BM25Retriever.distinct_terms(str(metadata.get(field) or '')))
    return len(query_terms & heading_terms) / len(query_terms)


def _expand_curriculum_details(pipeline, merged, expand_ids, neighbor_is_eligible):
    """Pair a Curriculum Course Details summary card with its same-doc syllabus chunk."""
    chunks = getattr(getattr(getattr(pipeline, 'retriever', None), 'bm25', None), 'chunks', None) or ()
    if not chunks or not expand_ids:
        return merged
    seen_ids = {c['id'] for c in merged}
    extras = []
    for c in merged:
        if c['id'] not in expand_ids:
            continue
        meta = c.get('metadata') or {}
        if meta.get('h1') != 'Curriculum Course Details':
            continue
        code = str(meta.get('course_code') or '').strip().upper()
        rel_path = meta.get('relative_path')
        if not code or not rel_path:
            continue
        for candidate in chunks:
            cid = candidate.get('chunk_id')
            if not cid or cid in seen_ids or candidate.get('relative_path') != rel_path:
                continue
            if candidate.get('h1') == 'Curriculum Course Details':
                continue
            heading_blob = f"{candidate.get('h2') or ''} {candidate.get('h3') or ''}".upper()
            if code not in heading_blob or not neighbor_is_eligible(candidate):
                continue
            seen_ids.add(cid)
            extras.append({
                'id': cid,
                'metadata': candidate,
                'score': c.get('score', 0.0),
                'relevance_score': c.get('relevance_score', 0.0),
                'questions': list(c.get('questions', [])),
                'expanded': True,
            })
            break
    return merged + extras


# "What programmes does DAU offer?" asks for the full list. Questions that
# name one degree or ask about courses are left to ordinary ranking.
# Require a request for a catalogue. "Which ... programme" also occurs in
# questions about events, individual courses, outcomes and regulations.
_PROGRAMMES = r"(?:program(?:me)?s|degrees)"
_LEVEL = r"(?:(?:undergraduate|postgraduate|doctoral|academic|ug|pg|phd|dual degree|and|&|all|the)\s+)*"
_LISTING = re.compile(
    rf"\b(?:which|what|list(?: of)?|types? of|all|show me)\s+{_LEVEL}{_PROGRAMMES}\b"
    rf"(?=\s*(?:[?.!]*$|of study\b|(?:at|by|available|offered|provided)\b|"
    rf"(?:are|does|do|can)\b.{{0,45}}\b(?:offer\w*|provide\w*|available|have|study|pursue)\b))"
    rf"|\b(?:offer\w*|provide\w*)\s+{_LEVEL}{_PROGRAMMES}\b(?=\s*[?.!]*$)",
    re.I,
)
_NAMED_DEGREE = re.compile(
    r"\b(?:b\.?\s?tech|m\.?\s?tech|m\.?\s?sc|m\.?\s?des|bs\s*[-+–]?\s*ms|ph\.?\s?d|dual[\s-]+degree)\b", re.I)
_LEVELS = (
    (re.compile(r"\bunder\s*-?graduate|\bug\b|\bbachelor", re.I), ("Undergraduate", "Dual Degree")),
    (re.compile(r"\bpost\s*-?graduate|\bpg\b|\bmaster", re.I), ("Postgraduate", "Doctoral")),
    (re.compile(r"\bdual\b|\bintegrated\b", re.I), ("Dual Degree",)),
    (re.compile(r"\bdoctoral|\bph\.?\s?d|\bresearch degree", re.I), ("Doctoral",)),
)
_LIST_PAGE = "/programs_of_study.md"


def asks_for_programme_list(query):
    return bool(_LISTING.search(query or "")) and not _NAMED_DEGREE.search(query or "")


def programme_list_sections(query, chunks):
    """Sections of the programme list page for the levels a question asks about."""
    levels = [level for pattern, names in _LEVELS if pattern.search(query) for level in names]
    rows = [c for c in chunks if str(c.get("relative_path") or "").endswith(_LIST_PAGE)
            and any(str(c.get("h2") or "").startswith(level) for level in
                    (levels or ("Undergraduate", "Dual Degree", "Postgraduate", "Doctoral")))]
    if not rows:
        # Without the combined page, use each level's own list page.
        rows = [c for c in chunks if c.get("category") == "program_list" and c.get("chunk_index") == 0]
    return sorted(rows, key=lambda c: (str(c.get("relative_path")), c.get("chunk_index") or 0))


def _note_drop(dropped, candidate, reason):
    dropped.setdefault(reason, []).append(candidate.get('id'))


def _hydrate_dense(response, local_chunks):
    matches = response.get("matches", [])
    rows = [{**hit, "dense_score": float(hit.get("score") or 0.0), "metadata": local_chunks[hit["id"]]}
            for hit in matches if hit.get("id") in local_chunks]
    if matches and (len(matches) - len(rows)) / len(matches) > 0.05:
        record_degraded("retrieval.index_mismatch")
        logger.warning("Dense index has %d unknown IDs among %d hits", len(matches) - len(rows), len(matches))
    return rows


def _planned_dense(pipeline, query, metadata_filter, folder_filter, include_folder_dense, local_chunks):
    from pipeline.performance.profiling import track

    dense, folder_dense = [], []
    if pipeline.retriever.index is None:
        record_degraded('retrieval.dense_unavailable')
        return dense, folder_dense
    with track("planned_dense_retrieval"):
        try:
            vector = pipeline.retriever.embed_query(query)
            if vector is None:
                record_degraded('retrieval.dense_unavailable')
                return dense, folder_dense
            response = pipeline.retriever.index.query(
                vector=vector, top_k=50, include_metadata=False, filter=metadata_filter)
            dense = _hydrate_dense(response, local_chunks)
            if folder_filter is not None and include_folder_dense:
                response = pipeline.retriever.index.query(
                    vector=vector, top_k=20, include_metadata=False, filter=folder_filter)
                folder_dense = _hydrate_dense(response, local_chunks)
        except Exception:
            record_degraded('retrieval.dense_unavailable')
            logger.exception('Dense retrieval failed; lexical and entity candidates remain available')
    return dense, folder_dense


def _literal_lookup(original, planned):
    """Only retry self-contained lookups expanded with extra planner terms."""
    if not original or not re.match(r"\s*(?:who|what|when|where|tell me about)\b", original, re.I):
        return False
    if re.search(r"\b(?:it|its|that|this|they|their|he|him|his|she|her|those|these|my|our|there|and|or|not|except)\b", original, re.I):
        return False
    anchors = _terms(original)
    return len(anchors) >= 2 and anchors < _terms(planned)


def _literal_matches(original, ranked, original_ids):
    # The same role, academic scope, folder exclusions and ranking cap have
    # already been applied. Do not overrule a model score or a missing attribute.
    outside = outside_scope.named_outside(original)
    for hit in ranked:
        if (hit["id"] not in original_ids or not hit.get("retrieval_fallback")
                or hit.get("cross_score") is not None or _year_and_course_miss(original, hit)):
            continue
        meta = hit["metadata"]
        if (outside_scope.supports(outside, meta) and evidence_allowed(original, meta)
                and subject_supported(original, [hit]) and fallback_relevance(original, meta) >= 1):
            yield {**hit, "relevance_score": 1.0}


def retrieve_planned(pipeline, plan, user_role='public', academic_scope=None, *, include_folder_dense=True):
    from .artifacts import require_bundle
    require_bundle()
    if pipeline.retriever.bm25 is None or pipeline.entity_retriever is None:
        raise RuntimeError("Lexical/entity retrievers unavailable; install the retrieval bundle")
    local_chunks = (
        getattr(pipeline.entity_retriever, "_chunk_map", None)
        or {c['chunk_id']: c for c in pipeline.retriever.bm25.chunks}
    )
    from institution_resolver import get_institution_resolver

    questions = plan['sub_queries']
    academic_scope = programme_match.with_named_programmes(
        academic_scope, " ".join([plan.get("original_query") or "", *(q.get("query") or "" for q in questions)]))
    procedure = plan.get("guidance") == "procedure"
    original_query = plan.get("original_query") or ""
    literal = (len(questions) == 1 and not plan.get("guidance") and quality_guards_enabled()
               and _literal_lookup(original_query, questions[0]["query"]))
    roles = get_allowed_roles(user_role)
    floor = float(os.getenv('AURA_MIN_RELEVANCE_SCORE', '0.02'))
    rel_ratio = float(os.getenv('AURA_RELATIVE_RELEVANCE_RATIO', '0.20'))
    pool_size = min(100, max(1, int(os.getenv('AURA_CANDIDATE_TOP_K', '20'))))
    bm25_top_k = max(60, pool_size)
    single_cap = max(1, int(os.getenv('AURA_FINAL_TOP_K', '5')))
    multi_cap = max(1, int(os.getenv('AURA_MULTI_PER_QUESTION_TOP_K', '4')))
    cap = single_cap if len(questions) == 1 else multi_cap
    boost = max(1.0, float(os.getenv('AURA_FOLDER_RRF_BOOST', '1.35')))
    resolver = get_institution_resolver()
    name_programmes = programme_match.enabled()

    def _canonicalize_entities(raw_entities):
        norm = dict(raw_entities or {})

        def _dedup_list(items):
            out = []
            seen = set()
            for val in items:
                if not isinstance(val, str):
                    continue
                cleaned = val.strip()
                if cleaned and cleaned.casefold() not in seen:
                    seen.add(cleaned.casefold())
                    out.append(cleaned)
            return out

        def _canonicalize_field(field_name, resolver_fn):
            raw_val = norm.get(field_name)
            if not raw_val:
                return
            if isinstance(raw_val, (list, tuple)):
                resolved_items = []
                for elem in raw_val:
                    if not isinstance(elem, str) or not elem.strip():
                        continue
                    resolved = resolver_fn(elem.strip())
                    if resolved:
                        resolved_items.append(resolved)
                deduped = _dedup_list(resolved_items)
                if len(deduped) == 1:
                    norm[field_name] = deduped[0]
                elif len(deduped) > 1:
                    norm[field_name] = deduped
                else:
                    norm.pop(field_name, None)
            elif isinstance(raw_val, str) and raw_val.strip():
                resolved = resolver_fn(raw_val.strip())
                if resolved:
                    norm[field_name] = resolved

        if norm.get('faculty_name') and hasattr(pipeline, '_resolve_person_name'):
            def _resolve_person(name: str) -> str:
                res = pipeline._resolve_person_name(name)
                if res.get('confidence', 0.0) >= 85.0 and res.get('matches'):
                    return res['matches'][0]['name']
                return name

            _canonicalize_field('faculty_name', _resolve_person)
        if norm.get('program_name') and hasattr(pipeline, '_canonical_program_name'):
            _canonicalize_field(
                'program_name',
                lambda name: pipeline._canonical_program_name(name) or name,
            )
        return norm

    from .ict_scope import evidence_filter
    accepts_degree = evidence_filter(original_query or questions[0]["query"]) if len(questions) == 1 else None

    def permitted(metadata):
        if accepts_degree and not accepts_degree(metadata):
            return False
        labels = metadata.get('authorization') or []
        labels = [labels] if isinstance(labels, str) else labels
        labels = {'public' if role == 'guest' else role for role in labels}
        if user_role == 'student' and academic_scope is None:
            return 'public' in labels
        return bool(labels.intersection(roles))

    if len(questions) == 1 and hasattr(pipeline, "_course_search"):
        planned = questions[0]["query"]
        original = plan.get("original_query") or planned
        for query in dict.fromkeys((original, planned)):
            direct = pipeline._course_search(query, roles, academic_scope)
            if not direct or not direct["course_file"] or asks_about_course_contents(original):
                continue
            if permitted(direct["relevant"][0]["metadata"]):
                return pipeline._assemble_context(direct, academic_scope)
            if user_role == "student" and academic_scope is None:
                return {"chunks": [], "context": "", "sources": [],
                        "abstention_reason": "course_scope_unavailable"}

    if len(questions) == 1 and hasattr(pipeline, "_faculty_profile_evidence"):
        # An exact, authorized faculty profile section is stronger evidence
        # for a simple directory question than a broad 20-document rerank.
        # The profile matcher itself requires one unambiguous full name and a
        # supported question form; all other requests use the normal lanes.
        asked = original_query or questions[0]["query"]
        # "Who is X" needs the whole profile: one biography passage would leave
        # out the email, education and research areas.
        direct = None if _IDENTITY_QUESTION.match(asked) else pipeline._faculty_profile_evidence(
            asked, roles, academic_scope,
        )
        if direct and permitted(direct.get("metadata") or {}):
            with track("planned_direct_profile"):
                built = pipeline.builder.build([direct])
            if built.get("included"):
                return {
                    **built, "chunks": [direct], "packed_chunks": [direct],
                    "plan": plan, "standalone_query": questions[0]["query"],
                    "per_question": [{"index": 1, "chunks": 1, "in_context": True,
                                      "borderline": False}],
                    "top_k_before_rerank": 1, "top_k_after_rerank": 1,
                    "retrieval_stages": {"direct_profile": candidate_records([direct])},
                    "retrieval_queries": [{"query": questions[0]["query"],
                                           "folders": questions[0].get("folders") or []}],
                    "degraded": [], "abstention_reason": None,
                }

    def search(item):
        raw_query = item['query']
        search_query = pipeline._expand_semesters(resolver.resolve(raw_query))
        if name_programmes:
            search_query = programme_match.with_page_names(search_query)
        metadata_filter = pipeline._combine_filters(
            {"authorization": {"$in": roles}}, pipeline._academic_scope_filter(academic_scope))
        from pipeline.performance.admission import overlap_dense
        from pipeline.performance.profiling import track

        service = situation(raw_query) if quality_guards_enabled() else None
        lookup = record_lookup(raw_query) if quality_guards_enabled() and not service else None
        target_folders = {canonical_folder(f) for f in (item.get('folders') or [])}
        folder_filter = pipeline._combine_filters(
            metadata_filter, {"cluster": {"$in": sorted(target_folders)}}
        ) if target_folders else None
        with overlap_dense(
            _planned_dense, pipeline, search_query, metadata_filter, folder_filter,
            include_folder_dense, local_chunks, enabled=pipeline.retriever.index is not None,
        ) as get_dense:
            with track("planned_lexical_retrieval"):
                lexical = [c for c in pipeline.retriever.bm25.retrieve(
                    search_query, top_k=bm25_top_k, metadata_filter=metadata_filter, allowed_roles=roles)
                    if (c.get('score') or 0) > 0]
                original_hits = []
                if (procedure or literal) and item is questions[0] and original_query and original_query != raw_query:
                    original_hits = pipeline.retriever.bm25.retrieve(
                        original_query, top_k=10, metadata_filter=metadata_filter, allowed_roles=roles)
                topic = topic_query(raw_query, pipeline.retriever.bm25)
                record_topic = lookup and (not topic or lookup.kind == "coordinator")
                if record_topic:
                    topic = lookup.topic
                topical = ([c for c in pipeline.retriever.bm25.retrieve(
                    topic, top_k=10, metadata_filter=metadata_filter, allowed_roles=roles)
                    if (c.get('score') or 0) > 0] if topic else [])
                if topical:
                    rank_topic_hits(topic, topical)
                    if record_topic:
                        topical = [hit for hit in topical if lookup.matches(hit["metadata"])][:3]
                    if service:
                        # Do not give a topic vote to a passage mentioning
                        # only the service or only the requested field.
                        topical = [hit for hit in topical if service.supported(hit["metadata"])][:3]
                folder_lexical = []
                # Search selected subtrees before truncation. Boosting after
                # the parent top-k cannot bring back a missing source.
                primary = item.get("hierarchical_folders") or ()
                nested = any("/" in path for path in primary)
                if folder_filter is not None or nested:
                    folder_lexical = [c for c in pipeline.retriever.bm25.retrieve(
                        search_query, top_k=20, metadata_filter=metadata_filter if nested else folder_filter,
                        allowed_roles=roles, **({"folders": primary} if nested else {}))
                        if (c.get('score') or 0) > 0]
            with track("entity_retrieval"):
                canon_entities = _canonicalize_entities(item.get('entities', {}))
                entities = [
                    {**c, 'entity_match': True}
                    for c in pipeline.entity_retriever.retrieve_by_entities(
                        canon_entities, allowed_roles=roles, academic_scope=academic_scope)
                ]
                graph_hits = []
                if getattr(pipeline, "graph_retriever", None) is not None and graph_lite_enabled():
                    try:
                        graph_hits = pipeline.graph_retriever.retrieve(
                            search_query, canon_entities, allowed_roles=roles, academic_scope=academic_scope
                        )
                    except Exception:
                        logger.exception("GraphLite retrieval failed; continuing without it")
            try:
                dense, folder_dense = get_dense()
            except TimeoutError:
                record_degraded("retrieval.dense_deadline")
                dense, folder_dense = [], []
        hits = lexical + folder_lexical + dense + folder_dense + original_hits
        eligible = pipeline._eligible_results(hits + entities + topical + graph_hits, academic_scope)
        ids = {c['id'] for c in eligible if permitted(c.get('metadata', {}))}
        all_pools = (lexical, dense, entities, topical, folder_lexical, folder_dense, graph_hits, original_hits)
        pools = [[c for c in pool if c['id'] in ids] for pool in all_pools]
        item_primary_boost = max(1.0, float(item.get('primary_boost') or boost))
        item_secondary_boost = max(1.0, float(item.get('secondary_boost') or 1.15))
        fused = fuse(
            pools,
            item['folders'],
            item_primary_boost,
            hierarchical_folders=item.get('hierarchical_folders'),
            secondary_folders=item.get('secondary_folders'),
            secondary_boost=item_secondary_boost,
            excluded_folders=item.get('excluded_folders'),
            hard_restrict=bool(item.get('hard_restrict_to_folders', False)),
        )
        topic_pool = pools[3]
        if name_programmes:
            # Before the cap, so the named programme's own pages take the places.
            fused = programme_match.without_other_programmes(raw_query, fused)
            kept = {c['id'] for c in fused}
            topic_pool = [c for c in topic_pool if c['id'] in kept]
        # Reserve evidence within the provider's actual scoring window.
        limit = pool_size
        if reranker_mode("off") == "lambda":
            from .lambda_reranker import passage_limit
            limit = min(limit, passage_limit())
            topic_pool = topic_pool[:max(1, limit // 2)]
        fused = keep_lane_leaders(cap_candidates(fused, topic_pool, limit), fused, pools[0], pools[1])
        # A reserved topic slot in the pool can still sit beyond the
        # reranker's shortlist. Move one grounded hit into view without
        # replacing the original leaders or admitting a filtered passage.
        if service or lookup:
            for rank, hit in enumerate(fused):
                meta = hit["metadata"]
                supported = (service.supported(meta) and evidence_allowed(raw_query, meta)
                             if service else lookup.matches(meta))
                if supported and not _year_and_course_miss(raw_query, hit):
                    if rank > 3:
                        fused.insert(3, fused.pop(rank))
                    break
        names = ('lexical', 'dense', 'entity', 'topic', 'folder_lexical', 'folder_dense', 'graph', 'original')
        stages = {name: candidate_records(pool) for name, pool in zip(names, pools)}
        logger.debug('Planned retrieval lanes: %s', {name: len(rows) for name, rows in stages.items()})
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
        query = programme_match.with_page_names(item['query']) if name_programmes else item['query']
        from pipeline.performance.profiling import track
        with track("planned_rerank"):
            return rank_candidates(query, [c for c in dedup if index in c['questions']])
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
    expand_ids = set()
    for index, item in enumerate(questions, 1):
        question_ranked, reason = outcomes[index - 1]
        threshold = 0.55 if reranker_mode("off") == "voyage" and reason is None else 0.45
        # GTE only grants a rank bonus at AURA_GTE_PROMOTION_SCORE or above.
        # Require a compatible anchor before trusting semantic order.
        # Below that threshold keep the lexical route for the entire question.
        outside = outside_scope.named_outside(item["query"])
        semantic = any(
            c.get("gte_bonus") and not c.get("retrieval_fallback")
            and _strong_rerank_miss(item["query"], c, limit=floor) is None
            and outside_scope.supports(outside, c.get("metadata") or {})
            for c in question_ranked
        )
        relevant = []
        borderline = False
        dropped = {}
        for candidate in question_ranked:
            if semantic or ("gte_bonus" in candidate and candidate.get("cross_score") is not None):
                miss = _strong_rerank_miss(item["query"], candidate, limit=0.0)
                if not miss and "gte_bonus" in candidate and not outside_scope.supports(
                        outside, candidate.get("metadata") or {}):
                    miss = "outside_scope"
                if miss:
                    _note_drop(dropped, candidate, miss)
                    continue
                if semantic:
                    if "gte_bonus" not in candidate or candidate.get("retrieval_fallback"):
                        _note_drop(dropped, candidate, "unscored")
                    elif candidate["relevance_score"] < floor:
                        _note_drop(dropped, candidate, "low_score")
                    else:
                        relevant.append(candidate)
                    continue
            use_lexical = bool(candidate.get('retrieval_fallback')) or 'gte_bonus' in candidate
            real_score = not use_lexical and candidate.get('cross_score') is not None
            if real_score and candidate['relevance_score'] < floor:
                # A passage the reranker scored near zero is not kept on words alone.
                _note_drop(dropped, candidate, 'low_score')
                continue
            if use_lexical or quality_guards_enabled():
                score = fallback_relevance(item['query'], candidate.get('metadata', {}))
                if score <= 0:
                    score = _paired_sibling_relevance(item['query'], candidate, question_ranked)
                if score <= 0 and not use_lexical:
                    miss = _strong_rerank_miss(item['query'], candidate)
                    if miss is None:
                        score = 0.5  # below a full word match, but kept
                    else:
                        _note_drop(dropped, candidate, miss)
                        continue
                if score <= 0:
                    _note_drop(dropped, candidate, 'no_word_match')
                    continue
                candidate = (
                    {**candidate, 'relevance_score': score, 'cross_score': None}
                    if use_lexical
                    else {**candidate, 'fallback_relevance_score': score}
                )
            if (candidate['relevance_score'] >= floor
                    or candidate.get('fallback_relevance_score', 0) > 0):
                relevant.append(candidate)
            else:
                _note_drop(dropped, candidate, 'low_score')
        if not semantic and quality_guards_enabled():
            relevant += _missed_top_records(item['query'], question_ranked, relevant, outside, floor)
        if not relevant and quality_guards_enabled():
            relevant = (_gte_loose_passages(item['query'], question_ranked, outside, floor)
                        or _gte_supported_passages(
                            item['query'],
                            [c for c in question_ranked
                             if outside_scope.supports(outside, c.get('metadata') or {})],
                            floor))
            if relevant:
                semantic = True
            else:
                relevant = _borderline_evidence(item['query'], question_ranked)
            borderline = bool(relevant)
            if borderline:
                logger.info('Kept %d borderline passages for sub-question %d', len(relevant), index)
        # lambda_unavailable: Lambda failed and left no time (or no key) for the
        # Pinecone backup. It is the same outage, so it gets the same fallback.
        if not relevant and reason in {'reranker_unavailable', 'reranker_cooldown', 'reranker_busy',
                                       'lambda_unavailable'}:
            dense_candidates = [
                c for c in question_ranked
                if float(c.get('dense_score') or 0.0) >= 0.35
                and outside_scope.supports(outside, c.get('metadata') or {})
                and _year_and_course_miss(item['query'], c) is None
                and subject_supported(item['query'], [c])
            ]
            if dense_candidates:
                dense_candidates.sort(
                    key=lambda c: (
                        float(c.get('multi_query_score') or 0.0),
                        float(c.get('dense_score') or 0.0),
                    ),
                    reverse=True,
                )
                relevant = [
                    {
                        **c,
                        'relevance_score': max(float(c.get('dense_score') or 0.0), floor),
                        'dense_fallback': True,
                    }
                    for c in dense_candidates[:cap]
                ]
                logger.info(
                    'Kept %d dense-backed fallback passages for sub-question %d (%s)',
                    len(relevant), index, reason,
                )
        if not relevant and quality_guards_enabled():
            relevant = _reworded_matches(item['query'], question_ranked, outside, floor)
            if not relevant:
                relevant = _keyword_only_matches(item['query'], question_ranked, outside)
                borderline = bool(relevant)
        if dropped:
            # Counts and chunk ids only: never the question text.
            for why, ids in dropped.items():
                count_event("evidence_dropped", why, len(ids))
            logger.info('Evidence filter dropped passages for sub-question %d: %s', index,
                        {reason: len(ids) for reason, ids in dropped.items()})
            logger.debug('Evidence filter dropped chunk ids for sub-question %d: %s', index, dropped)
        # The university's own About Us sections, and the programme list for a
        # "what programmes" question, answer ahead of anything the search found.
        guarded = quality_guards_enabled()
        if guarded and hasattr(pipeline, '_institutional_sections'):
            institutional = pipeline._institutional_sections(item['query'], roles, academic_scope)
        elif hasattr(pipeline, '_institutional_evidence'):
            institutional = [pipeline._institutional_evidence(item['query'], roles, academic_scope)]
        else:
            institutional = []
        from .service_hours import hours_hits
        asked = original_query if len(questions) == 1 and original_query else item["query"]
        schedules = hours_hits(pipeline.retriever.bm25, asked, roles, academic_scope)
        primaries = schedules + [p for p in institutional if p]
        if guarded and asks_for_programme_list(item['query']):
            listed = [
                {'id': chunk['chunk_id'], 'metadata': chunk, 'score': 1.0}
                for chunk in programme_list_sections(
                    item['query'], getattr(pipeline.retriever.bm25, 'chunks', None) or ())
            ]
            primaries += pipeline._eligible_results(listed, academic_scope)
        primaries = [p for p in primaries if permitted(p.get('metadata') or {})]
        for primary in primaries:
            pid = primary['id']
            existing = next((c for c in relevant if c['id'] == pid), None)
            if existing is not None:
                existing['relevance_score'] = max(float(existing.get('relevance_score', 0.0)), 0.95)
                existing['fallback_relevance_score'] = max(float(existing.get('fallback_relevance_score', 0.0)), 0.95)
            else:
                relevant.append({
                    **primary,
                    'questions': [index],
                    'relevance_score': max(float(primary.get('relevance_score', 0.0)), 0.95),
                    'fallback_relevance_score': 0.95,
                })
        primary_order = {p['id']: len(primaries) - n for n, p in enumerate(primaries)}
        if guarded and any(p in institutional for p in primaries) and university_level(item['query']):
            # A page about one unit (its own "Vision") does not answer a
            # question about the university once the university's section is here.
            relevant = [c for c in relevant
                        if c['id'] in primary_order or not single_unit_page(c.get('metadata') or {})]
        query_terms = BM25Retriever.distinct_terms(item['query'])
        subject_terms = BM25Retriever.distinct_terms(topic_query(item['query']) or item['query'])
        planned_folders = {canonical_folder(folder) for folder in (item.get('folders') or ())}
        best = max((c['relevance_score'] for c in relevant), default=0)
        relevant = [
            c for c in relevant
            if c['relevance_score'] >= best * rel_ratio
            or (
                c['relevance_score'] >= floor
                and _heading_coverage(subject_terms, c.get('metadata') or {}) >= 1.0
            )
        ]
        max_mqs = max((float(c.get('multi_query_score', 0) or 0) for c in relevant), default=0.0)

        matches_answer = answer_matcher(item["query"])

        def _full_heading_owner(c):
            meta = c.get('metadata') or {}
            return (
                len(subject_terms) >= 2
                and _heading_coverage(subject_terms, meta) >= 1.0
                and (not planned_folders or folder_of(meta) in planned_folders)
            )

        def _rank_key(c):
            meta = c.get('metadata') or {}
            is_primary = primary_order.get(c['id'], 0)
            if semantic:
                return (is_primary, c["relevance_score"])
            heading_factor = max(
                heading_rank_factor(query_terms, meta),
                heading_rank_factor(subject_terms, meta),
            )
            heading_cov = _heading_coverage(subject_terms, meta)
            mqs_norm = (float(c.get('multi_query_score', 0) or 0) / max_mqs) if max_mqs > 0 else 0.0
            folder_bonus = 0.05 if (planned_folders and folder_of(meta) in planned_folders) else 0.0
            combined = (
                c['relevance_score'] * heading_factor
                + 0.15 * heading_cov
                + 0.10 * mqs_norm
                + folder_bonus
            )
            # A heading-only match should not crowd out a specific answer
            # when the model is unavailable and lexical scores are tied.
            concrete = bool((c.get("retrieval_fallback") or "gte_bonus" in c) and c["relevance_score"] >= 1.0
                            and matches_answer and matches_answer(meta))
            return (is_primary, concrete, _full_heading_owner(c), combined, c.get('multi_query_score', 0), c.get('fallback_relevance_score', 0))

        relevant.sort(key=_rank_key, reverse=True)
        relevant = prefer_course_offerings(item["query"], relevant)
        if not subject_supported(item["query"], relevant):
            relevant = []
        leader = relevant[0] if relevant else None
        confident_leader = bool(
            leader
            and (reason in {None, 'voyage_fallback_pinecone', 'lambda_fallback_pinecone'} or leader.get('retrieval_fallback'))
            and leader['relevance_score'] >= threshold
        )
        if confident_leader:
            document = document_key(leader['metadata'])
            if document and not semantic:
                relevant = [
                    c for c in relevant
                    if document_key(c['metadata']) == document
                    or c['relevance_score'] >= 0.35 * leader['relevance_score']
                    or (_heading_coverage(subject_terms, c.get('metadata') or {}) >= 1.0 and c['relevance_score'] >= floor)
                ]
            if document:
                expand_ids.add(leader['id'])
        # select_context can replace the last slot with a lower-ranked field
        # match. Keep the eligible GTE top-k intact through context assembly.
        if relevant and not semantic and ((reason and reason != "voyage_fallback_pinecone") or "gte_bonus" in relevant[0]):
            from .context_evidence import select_context
            relevant = select_context(item["query"], relevant, cap)
        else:
            relevant = relevant[:cap]
        if borderline and rescue_ranked_enabled():
            # The rule and its figure are often neighbouring short sections.
            expand_ids.update(c['id'] for c in relevant[:3])
        if confident_leader:
            for c in relevant:
                if (c.get('metadata') or {}).get('h1') == 'Curriculum Course Details' and (
                    c['relevance_score'] >= threshold or c.get('retrieval_fallback')
                ):
                    expand_ids.add(c['id'])
        if not primaries and not semantic:
            relevant = fuse_selected(relevant)
        # Last resort for incident narratives with no literal match. Only
        # use authorised candidates, and never undo a reranker rejection.
        if not relevant and guarded and not any((item.get("entities") or {}).values()):
            constraints = item["query"]
            if len(questions) == 1 and original_query:
                constraints += " " + original_query
            service = situation(item["query"])
            if service and not any(c.get("cross_score") is not None for c in question_ranked):
                outside_names = outside_scope.named_outside(constraints)
                relevant = [
                    c for c in question_ranked
                    if c.get("retrieval_fallback")
                    and not _year_and_course_miss(constraints, c)
                    and outside_scope.supports(outside_names, c["metadata"])
                    and evidence_allowed(constraints, c["metadata"])
                    and subject_supported(constraints, [c])
                    and service.supported(c["metadata"])
                ][:min(cap, 2)]
                borderline = bool(relevant)
        stages = search_stages[index - 1]
        recovered = False
        if not relevant and literal:
            original_ids = {row["id"] for row in stages.get("original", ())}
            relevant = list(_literal_matches(original_query, question_ranked, original_ids))[:cap]
            recovered = bool(relevant)
        record_search(
            **{key: len(stages.get(key, ())) for key in ("lexical", "dense", "original", "fused")},
            failed=int(bool(stages.get("failed"))), ranked=len(question_ranked),
            word_misses=len(dropped.get("no_word_match", ())), low_scores=len(dropped.get("low_score", ())),
            unscored=len(dropped.get("unscored", ())), selected=len(relevant),
            rewritten=int(bool(original_query and original_query != item["query"])),
            recovered=int(recovered), roster=int(bool(plan.get("roster_lookup"))),
        )
        selected.append(relevant)
        per_question.append({'index': index, 'question': item['query'], 'chunks': len(relevant), 'in_context': False,
                             'borderline': borderline,
                             'other_year': any(c.get('other_year') for c in relevant)})
    # Use only the existing authorized, ranked candidates, and never replace
    # a direct answer with a weaker match.
    if procedure and original_query and not any(selected) and ranked_by_question:
        recovered = partial_procedure(original_query, questions[0]["query"], ranked_by_question[0], floor)
        if recovered:
            selected[0] = recovered[:cap]
            per_question[0]["chunks"] = len(selected[0])
            per_question[0]["partial_procedure"] = True
    merged = pipeline._merge_question_chunks(selected)
    # An adjacent table row is often a different person, price or salary.
    # For a single record lookup retain other matching variants (e.g. sizes)
    # without changing expansion for prose or independent sub-questions.
    lookup = record_lookup(questions[0]["query"]) if len(questions) == 1 and quality_guards_enabled() else None
    record_sources = {
        document_key(c["metadata"]) for c in merged if lookup and lookup.matches(c["metadata"])
    } - {None}

    if record_sources:
        # Sibling word matching may already have admitted another row by
        # borrowing this one's subject. Keep independently scored evidence.
        merged = [c for c in merged if not c.get("retrieval_fallback")
                  or document_key(c["metadata"]) not in record_sources or lookup.matches(c["metadata"])]
        per_question[0]["chunks"] = len(merged)

    def is_neighbor_eligible(meta):
        if not permitted(meta) or (academic_scope is not None and not academic_scope.document_is_eligible(meta)):
            return False
        return document_key(meta) not in record_sources or lookup.matches(meta)

    def build_with_neighbours(ids):
        chunks = merged
        if ids and getattr(pipeline, 'chunk_by_coordinate', None):
            chunks = pipeline._expand_adjacent_chunks(
                chunks, window=1, expand_ids=ids,
                neighbor_is_eligible=is_neighbor_eligible,
            )
        if expand_ids:
            chunks = _expand_curriculum_details(pipeline, chunks, expand_ids, is_neighbor_eligible)
        return chunks, pipeline.builder.build(
            chunks, retrieval_intent='general', widen=True, n_questions=len(questions))

    expanded, built = build_with_neighbours(expand_ids)
    # The right document is often selected for the section next to the one that
    # holds the answer, so every selected passage brings its neighbours.
    section_ids = expand_ids | {
        c['id'] for c in merged
        # The section beside a course card describes a different course.
        if (c.get('metadata') or {}).get('h1') != 'Curriculum Course Details'
    }
    if quality_guards_enabled() and section_ids != expand_ids:
        wider, wider_built = build_with_neighbours(section_ids)
        if _keeps_every_passage(expanded, built, wider, wider_built):
            expanded, built = wider, wider_built
    merged = expanded
    included = [merged[i] for i in built.get('included', range(len(merged)))]
    for item in per_question:
        item['in_context'] = any(item['index'] in c['questions'] for c in included)
    context = built['context']
    notes = pipeline._no_evidence_notes(per_question)
    if any(hit.get("record_evidence") or document_key(hit["metadata"]) in record_sources for hit in included):
        notes.append("<record_scope>Use the exact period, group and units printed in each row. "
                     "Do not assume a historical record is current, that a batch proves graduation, "
                     "or that a UG/PG total is specific to one degree or branch.</record_scope>")
    if any(hit.get("partial_procedure") for hit in included):
        notes.append("<partial_procedure>Related rules only. Cite the steps that apply. "
                     "Do not infer an unstated outcome or penalty.</partial_procedure>")
    notes += [f'<loose_match q="{item["index"]}">{_LOOSE_MATCH}'
              f'{" " + _OTHER_YEAR if item["other_year"] else ""}</loose_match>'
              for item in per_question if item['borderline'] and item['in_context']]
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
