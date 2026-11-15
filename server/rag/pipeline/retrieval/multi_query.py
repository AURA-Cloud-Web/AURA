"""Bounded paraphrase expansion; every query retains the same access filters."""
import logging
import os

from langchain_core.output_parsers import JsonOutputParser
from langchain_core.prompts import ChatPromptTemplate

from pipeline.langchain_runtime import AuraChatModel
from pipeline.prompts.retrieval import MULTI_QUERY
from pipeline.query_diagnostics import record_degraded

logger = logging.getLogger(__name__)


def enabled(name, default=True):
    return os.getenv(name, str(default)).lower() in {"true", "1", "yes", "on"}


def generate_queries(question: str) -> list[str]:
    if not enabled("AURA_MULTI_QUERY_ENABLED"):
        return [question]
    count = min(3, max(0, int(os.getenv("AURA_MULTI_QUERY_COUNT", "2"))))
    if not count:
        return [question]
    chain = (ChatPromptTemplate.from_template(MULTI_QUERY)
             | AuraChatModel(max_tokens=350) | JsonOutputParser())
    try:
        variants = chain.invoke({"question": question, "count": count})
        if not isinstance(variants, list):
            record_degraded('retrieval.multi_query_invalid')
            return [question]
    except Exception as exc:
        record_degraded('retrieval.multi_query_failed')
        logger.warning("Multi-query expansion unavailable (%s)", type(exc).__name__)
        return [question]
    result, seen = [question], {question.strip().casefold()}
    for variant in variants:
        if not isinstance(variant, str) or not 3 <= len(variant.strip()) <= 1200:
            continue
        variant = variant.strip()
        if variant.casefold() not in seen:
            result.append(variant)
            seen.add(variant.casefold())
        if len(result) >= count + 1:
            break
    if len(result) == 1:
        record_degraded('retrieval.multi_query_no_variants')
    return result


def merge_ranked(pools):
    """Fuse all variants at once; never recursively overweight the last list."""
    merged, scores = {}, {}
    for pool in pools:
        seen = set()
        for rank, item in enumerate(pool, 1):
            key = item["id"]
            if key in seen:
                continue
            seen.add(key)
            merged.setdefault(key, dict(item))
            scores[key] = scores.get(key, 0.0) + 1 / (60 + rank)
    return [dict(merged[key], multi_query_score=scores[key])
            for key in sorted(merged, key=lambda key: scores[key], reverse=True)]
