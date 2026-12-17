"""IDF-weighted lexical/entity overlap; recency is only a stable tie-break."""
from __future__ import annotations

import math
import re

_STOP = set("a an and are as at be but by for from had has have how i in is it its me my of on or our please show tell the their them they this to was we what when where which who why with you your about into then than".split())
_ALIASES = {
    "daiict": "daiict", "da-iict": "daiict", "ict": "ict", "mnc": "mnc",
    "it314": "it314", "it-314": "it314", "it 314": "it314",
}
_TOKEN = re.compile(r"[\w-]+", re.UNICODE)


def terms(text: str) -> set[str]:
    out = set()
    for token in _TOKEN.findall(text.casefold()):
        token = _ALIASES.get(token, token)
        if token not in _STOP and (len(token) > 1 or token.isdigit()):
            out.add(token)
    return out


def rank_candidates(query: str, candidates: tuple, *, threshold: float) -> list[tuple[float, object]]:
    qterms = terms(query)
    if not qterms or not candidates:
        return []
    docs = [terms(c.content) for c in candidates]
    n = len(docs)
    idf = {term: math.log((n + 1) / (sum(term in doc for doc in docs) + 1)) + 1 for term in qterms}
    denom = sum(idf.values())
    scored = []
    for candidate, doc in zip(candidates, docs):
        common = qterms & doc
        score = sum(idf[t] for t in common) / denom if denom else 0.0
        if score > 0 and score >= threshold:
            scored.append((score, candidate))
    # Newer turns win exact score ties; an irrelevant recent turn has score 0
    # and is never admitted by the threshold.
    return sorted(scored, key=lambda pair: (pair[0], pair[1].turn_index), reverse=True)
