"""Private, synchronous Lambda client for the BGE v2 M3 ONNX handler."""
import json
import math
import os
import re
import threading
from collections import Counter
from contextlib import closing

from .reranker import rerank_document_text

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
                config=Config(connect_timeout=1, read_timeout=6, retries={"total_max_attempts": 1}),
            )
        return _client


def excerpts(query, documents):
    """Keep source context and one window emphasizing uncommon query terms."""
    def words(text):
        return set(re.findall(r"\w{2,}", text.casefold()))

    terms = words(query) - _STOP
    frequency = Counter(term for doc in documents for term in words(doc) & terms)
    weights = {term: math.log((len(documents) + 2) / (1 + n))
               for term, n in frequency.items()}

    def score(window):
        return sum(weights.get(word, 0) for word in words(window))

    def select(doc):
        if len(doc) <= 270:
            return doc
        windows = (doc[i:i + 210] for i in range(0, len(doc), 95))
        return doc[:55] + " ... " + max(windows, key=score)

    return [select(doc) for doc in documents]


def lambda_rerank(query, candidates):
    # The input is already fused in retrieval order. Limit inference work before
    # invocation; top_k alone only changes the size of the Lambda response.
    pool = candidates[:10]
    if not pool:
        return []
    documents = excerpts(query, [rerank_document_text(c) for c in pool])
    response = _get_client().invoke(
        FunctionName=os.getenv("BGE_LAMBDA_FUNCTION", "aura-bge-reranker-v2-m3"),
        InvocationType="RequestResponse",
        Payload=json.dumps({"query": query, "documents": documents}).encode(),
    )
    with closing(response["Payload"]) as stream:
        if response.get("FunctionError") or response.get("StatusCode") != 200:
            raise ValueError("Lambda reranker invocation failed")
        rows = json.load(stream)["results"]

    seen, ranked = set(), []
    for row in rows:
        index, score = row["index"], row["relevance_score"]
        if (type(index) is not int or index not in range(len(pool)) or index in seen
                or type(score) not in (int, float) or not 0 <= score <= 1):
            raise ValueError("Invalid Lambda reranker result")
        seen.add(index)
        probability = min(1 - 1e-7, max(1e-7, score))
        ranked.append({**pool[index], "relevance_score": score, "reranked_score": score,
                       "cross_score": math.log(probability / (1 - probability))})
    if len(seen) != len(pool):
        raise ValueError("Incomplete Lambda reranker response")
    return sorted(ranked, key=lambda c: c["relevance_score"], reverse=True)
