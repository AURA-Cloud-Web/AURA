"""Private, synchronous Lambda client for the GTE ModernBERT ONNX handler."""
import json
import logging
import math
import os
import re
import threading
import time
from collections import Counter
from pipeline.llm_context import ContextThreadPoolExecutor
from pipeline.model_call_budget import charge_operation
from pipeline.performance.profiling import profiled
from contextlib import closing

from .relevance import _terms, answer_matcher, fallback_relevance

logger = logging.getLogger(__name__)
# Keep the socket limit and the caller's wait the same.
LAMBDA_TIMEOUT_SECONDS = 8
_client = None
_lock = threading.Lock()
_STOP = set("what is are how who the in on with for by and from which of to does at".split())


def _get_client():
    global _client
    with _lock:
        if _client is None:
            import boto3
            from botocore.config import Config

            # A retry can duplicate a billed invocation after the caller gives up.
            _client = boto3.session.Session().client(
                "lambda", region_name=os.getenv("BGE_LAMBDA_REGION", "ap-southeast-2"),
                config=Config(connect_timeout=1, read_timeout=LAMBDA_TIMEOUT_SECONDS, retries={"total_max_attempts": 1}),
            )
        return _client


_HEADER = re.compile(r"^(?:(?:Document Title|Faculty Name|H[123]):[^\n]*\n+)+", re.I)
_LINK = re.compile(r"\[([^\]]+)\]\(https?://[^)]+\)")


def _passage(candidate):
    """Keep a compact source label separate from the searchable body."""
    meta = candidate.get("metadata") or {}

    def clean(text):
        return " ".join(_LINK.sub(r"\1", str(text or "").replace("**", "")).split())

    labels = []
    for key in ("title", "h3", "h2", "faculty_name", "h1"):
        label = clean(meta.get(key))
        if label and label.lower() != "main content" and label not in labels:
            labels.append(label)
            if len(labels) == 2:
                break
    body = clean(_HEADER.sub("", str(meta.get("text") or "")))
    if not body or not labels:
        body = clean(meta.get("text"))
    label = " / ".join(labels)
    if len(label) > 64:
        label, body = labels[0][:64], " ".join(labels[1:] + [body])
    return label[:64], body


def excerpts(query, candidates, *, max_chars=255):
    """Select one answer-bearing window per candidate within the inference budget."""
    def words(text):
        return set(re.findall(r"\w{2,}", text.casefold()))

    passages = [_passage(c) for c in candidates]
    terms = words(query) - _STOP
    frequency = Counter(term for _, body in passages for term in words(body) & terms)
    weights = {term: math.log((len(passages) + 2) / (1 + n))
               for term, n in frequency.items()}
    matches = answer_matcher(query)
    # A question often repeats a long record title. Keep that identifying
    # context and reserve space for an explicitly requested key/value pair.
    field = re.match(
        r"^(?:what|which)\s+(?:(?:is|are)\s+)?(?:the\s+)?"
        r"([\w-]+(?:\s+[\w-]+){0,3}?)\s+(?:are|is|for|of|on|in)\b",
        query, re.I,
    )
    label_pattern = (re.compile(r"\b" + re.escape(field[1]) + r"\s*[:–—-]\s*\S", re.I)
                     if field else None)

    def score(window):
        overlap = sum(weights.get(word, 0) for word in words(window))
        # Leave space after a matched field for its value.
        overlap += 0.25 * sum(weights.get(word, 0) for word in words(window[:-48]))
        return overlap + (1.0 if matches and matches({"text": window}) else 0.0)

    def select(label, body):
        prefix = label + ": " if label else ""
        size = max_chars - len(prefix)
        if len(body) > size:
            starts = [*range(0, len(body) - size, size // 3), len(body) - size]
            window = max((body[i:i + size] for i in starts), key=score)
            if label_pattern and (match := label_pattern.search(body)):
                # Preserve the original window when it already shows the value.
                value = body[match.start():match.end() + 64]
                if value not in window:
                    tail = body[match.start():match.start() + size // 2]
                    room = size - len(tail) - 5
                    window = window[:room].rstrip() + " ... " + tail
            body = window
        return prefix + body

    return [select(*passage) for passage in passages]


def _shortlist(query, candidates, *, limit=10):
    """Reserve the last slot for stronger evidence within the first 20 hits."""
    pool = list(candidates[:limit])
    if limit >= 20 or len(candidates) <= limit or pool[-1].get("entity_match"):
        return pool

    terms = _terms(query)

    def evidence(hit):
        meta = hit.get("metadata") or {}
        strength = fallback_relevance(query, meta)
        body = _HEADER.sub("", str(meta.get("text") or ""))
        return strength, len(terms & _terms(body))

    # A matching document title can be inherited by unrelated sections.
    # Break equal relevance scores using coverage in the body itself.
    tail = [(evidence(hit), hit) for hit in candidates[limit:20]]
    score, best = max(tail, key=lambda item: item[0])
    if score[0] >= 0.8 and score > max(map(evidence, pool)):
        pool[-1] = best
    return pool


def _budget(name, default, minimum, maximum):
    try:
        value = int(os.getenv(name, default))
    except ValueError:
        return default
    return max(minimum, min(value, maximum))


def gte_promotion_score():
    """Score at which a question's GTE order is trusted over word matching.

    0.88 was chosen for 10 passages of 400 characters. At 20 x 255 the same
    value admitted more unanswerable questions, so retest it with the input size.
    """
    try:
        value = float(os.getenv("AURA_GTE_PROMOTION_SCORE", "0.88"))
    except ValueError:
        return 0.88
    return value if 0 < value <= 1.1 else 0.88


def gte_loose_score():
    """Lower score accepted with a loose-match warning. 0 turns the tier off."""
    try:
        value = float(os.getenv("AURA_GTE_LOOSE_SCORE", "0"))
    except ValueError:
        return 0.0
    return value if 0 < value <= 1.1 else 0.0


def gte_rank_bonus(ranked):
    """Bound GTE influence without treating its sigmoid as evidence confidence.

    Competition ranks give equal scores the same bonus.
    """
    threshold = gte_promotion_score()
    previous = None
    for rank, hit in enumerate(ranked, 1):
        score = hit["relevance_score"]
        if score != previous:
            bonus = 0.1 / rank if score >= threshold else 0.0
            previous = score
        yield {**hit, "gte_bonus": bonus}


def fuse_selected(selected):
    """Reorder selected evidence within equal lexical tiers, never across them."""
    if not any(hit.get("gte_bonus") for hit in selected):
        return selected
    def evidence(hit):
        return hit.get("fallback_relevance_score", hit.get("relevance_score", 0.0))

    result = list(selected)
    # Preserve an already strong leader even in a tied group.
    start = 1 if evidence(result[0]) >= 0.8 else 0
    while start < len(result):
        end = start + 1
        while end < len(result) and evidence(result[end]) == evidence(result[start]):
            end += 1
        # Reciprocal retrieval rank plus a smaller reciprocal GTE rank.
        # Even the maximum bonus cannot move rank four ahead of rank one.
        group = enumerate(result[start:end], 1)
        ordered = sorted(group, key=lambda pair: 1 / (3 + pair[0]) + pair[1].get("gte_bonus", 0),
                         reverse=True)
        result[start:end] = [hit for _, hit in ordered]
        start = end
    return result


@profiled("lambda_reranking")
def _invoke(query, documents):
    charge_operation("reranking")
    response = _get_client().invoke(
        FunctionName=os.getenv("BGE_LAMBDA_FUNCTION", "aura-bge-reranker-v2-m3"),
        InvocationType="RequestResponse",
        Payload=json.dumps({"query": query, "documents": documents}).encode(),
    )
    with closing(response["Payload"]) as stream:
        if response.get("FunctionError") or response.get("StatusCode") != 200:
            raise ValueError("Lambda reranker invocation failed")
        rows = json.load(stream)["results"]

    scores = [None] * len(documents)
    for row in rows:
        index, score = row["index"], row["relevance_score"]
        if (type(index) is not int or index not in range(len(documents)) or scores[index] is not None
                or type(score) not in (int, float) or not 0 <= score <= 1):
            raise ValueError("Invalid Lambda reranker result")
        scores[index] = score
    if None in scores:
        raise ValueError("Incomplete Lambda reranker response")
    return scores


def _score_documents(query, documents, parallel):
    if not parallel:
        return _invoke(query, documents)

    # The deployed INT8 handler stable-sorts by character length and scores
    # groups of four. Preserve those exact groups, including padding, so
    # quantization sees the same inputs. Give the longer passages fewer groups.
    order = sorted(range(len(documents)), key=lambda i: len(documents[i]))
    groups = (order[:12], order[12:])

    def score(indices):
        return _invoke(query, [documents[i] for i in indices])

    # The outer bounded call owns the deadline and retains its slot until
    # both workers finish. A failed half must never produce a partial ranking.
    with ContextThreadPoolExecutor(max_workers=1, thread_name_prefix="gte-split") as worker:
        first = worker.submit(score, groups[0])
        second = score(groups[1])
        values = first.result() + second
    scores = [None] * len(order)
    for index, value in zip(order, values):
        scores[index] = value
    return scores


def passage_limit():
    return _budget("BGE_LAMBDA_MAX_PASSAGES", 10, 10, 20)


def lambda_rerank(query, candidates):
    limit = passage_limit()
    max_chars = _budget("BGE_LAMBDA_MAX_CHARS", 400, 255, 1600)
    pool = _shortlist(query, candidates, limit=limit)
    if not pool:
        return []
    documents = excerpts(query, pool, max_chars=max_chars)
    parallel = (
        len(documents) == 20
        and os.getenv("AURA_GTE_PARALLEL", "false").strip().lower() == "true"
    )
    start = time.monotonic()
    success = False
    try:
        scores = _score_documents(query, documents, parallel)
        success = True
    finally:
        logger.info("GTE passages=%d parallel=%s success=%s elapsed_ms=%d",
                    len(documents), parallel, success, (time.monotonic() - start) * 1000)

    ranked = []
    for index, score in enumerate(scores):
        probability = min(1 - 1e-7, max(1e-7, score))
        ranked.append({**pool[index], "relevance_score": score, "reranked_score": score,
                       "cross_score": math.log(probability / (1 - probability))})
    ranked.sort(key=lambda c: c["relevance_score"], reverse=True)
    return list(gte_rank_bonus(ranked))
