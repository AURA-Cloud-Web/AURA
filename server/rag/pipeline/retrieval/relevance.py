"""Conservative lexical eligibility when calibrated reranker scores are absent."""
import os
import re

_STOPWORDS = frozenset("""a an the is are was were be been being do does did at by
for from in of on to with and or as it its this that these those my me i we our
what which who whom whose when where why how can could would should will shall
may must please tell give show find about university dau daiict dhirubhai ambani
program programme latest current upcoming next available information details
""".split())


def quality_guards_enabled() -> bool:
    return os.getenv("AURA_RAG_QUALITY_GUARDS", "false").strip().lower() == "true"


def _terms(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {word[:-1] if len(word) > 3 and word.endswith("s") else word
            for word in words if word not in _STOPWORDS}


def fallback_relevance(query: str, metadata: dict) -> float:
    # Fusion ranks, BM25 scores and boosted retrieval order are not calibrated
    # probabilities. Require every substantive query term in the evidence;
    # two terms prevent generic one-word matches from opening the gate.
    terms = _terms(query)
    evidence = _terms(" ".join(str(metadata.get(key) or "") for key in
                              ("title", "h1", "h2", "h3", "text")))
    return 1.0 if len(terms) >= 2 and terms <= evidence else 0.0


def retrieval_fallback(query: str, candidates: list) -> list:
    questions = query.splitlines()
    return [{**candidate, "retrieval_fallback": True,
             "relevance_score": max((fallback_relevance(q, candidate.get("metadata", {}))
                                     for q in questions), default=0.0)}
            for candidate in candidates]
