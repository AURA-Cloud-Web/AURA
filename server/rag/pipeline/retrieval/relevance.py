"""Conservative lexical eligibility when calibrated reranker scores are absent."""
import os
import re

from .course_codes import declared_codes, normalize_codes, referenced_codes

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
    codes = declared_codes(metadata)
    # Keep a spaced department prefix attached to its number in the fallback;
    # otherwise "IT 402" loses "it" as a stop word and matches any "402".
    refs = referenced_codes(query, codes)
    terms = _terms(normalize_codes(query, refs))
    visible = " ".join(str(metadata.get(key) or "") for key in ("title", "h1", "h2", "h3", "text"))
    evidence = _terms(normalize_codes(visible, refs))
    if len(terms) == 1:
        # A bare identifier is specific only when the chunk identifies that
        # course. An incidental mention or a stale metadata tag is insufficient.
        term = next(iter(terms))
        if term.upper() not in codes or term not in evidence:
            return 0.0
        headings = " ".join(str(metadata.get(k) or "") for k in ("title", "h1", "h2", "h3"))
        identity = re.search(r"^Course Code:\s*([^\n]+)$", str(metadata.get("text") or ""), re.M | re.I)
        if identity and normalize_codes(identity[1].strip(), codes).lower() == term:
            return 1.0
        return float(metadata.get("applicability_scope") == "course" and
                     term in _terms(normalize_codes(headings, codes)))
    return float(len(terms) >= 2 and terms <= evidence)


def retrieval_fallback(query: str, candidates: list) -> list:
    questions = query.splitlines()
    return [{**candidate, "retrieval_fallback": True,
             "relevance_score": max((fallback_relevance(q, candidate.get("metadata", {}))
                                     for q in questions), default=0.0)}
            for candidate in candidates]
