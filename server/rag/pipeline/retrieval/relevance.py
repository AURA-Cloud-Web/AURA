"""Conservative lexical eligibility when calibrated reranker scores are absent."""
import os
import re
import unicodedata
from functools import lru_cache

from snowballstemmer import EnglishStemmer

from .abbreviations import definitions, requested_abbreviation
from .course_codes import declared_codes, normalize_codes, referenced_codes
from .topic_query import normalize_lookup_phrasing

_STOPWORDS = frozenset("""a an the is are was were be been being do does did at by
for from in of on to with and or as it its this that these those my me i we our
his her their them they he she you your us whom under towards according
what which who whom whose when where why how can could would should will shall
may must please tell give show find about university dau daiict dhirubhai ambani
program programme latest current upcoming next available information details
""".split())


def quality_guards_enabled() -> bool:
    return os.getenv("AURA_RAG_QUALITY_GUARDS", "false").strip().lower() == "true"


# Formatting variants must not turn an individual's initials or an identifier
# into several independent matches. Keep years, numbers and alphanumerics exact.
_DOTTED = re.compile(r"\b(?:[a-z]{1,2}\.)+[a-z]\b\.?", re.I | re.ASCII)
_IDENTIFIER = re.compile(r"\b([a-z]{1,5})[-‐‑–](\d{3,})\b", re.I | re.ASCII)


_IRREGULAR = {"alumna": "alumni", "alumnus": "alumni", "alumnae": "alumni", "kept": "keep", "per": "each"}


@lru_cache(maxsize=8192)
def _word_root(word):
    # Snowball's stemmer is mutable. A cache miss owns its stemmer, so
    # simultaneous requests cannot corrupt one another's tokens.
    word = _IRREGULAR.get(word, word)
    return EnglishStemmer().stemWord(word) if word.isalpha() and len(word) > 3 else word


def _terms(text: str) -> set[str]:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"['’]s\b", "", text)
    text = _DOTTED.sub(lambda match: match[0].replace(".", ""), text)
    text = _IDENTIFIER.sub(r"\1\2", text)
    return {_word_root(word) for word in re.findall(r"[^\W_]+", text) if word not in _STOPWORDS}


# A query can use a reporting verb or a document descriptor that the source
# omits ("what does the guide say about ...?"). Discount only these words,
# never an arbitrary missing name, identifier, year, negation or attribute.
_LOOKUP_WORDS = _terms("describe explain say show list give obtain earn "
                       "cover guide document information detail need recommend")
# Common relations expressed differently in headings, prose and tables. Add
# evidence-side equivalents; these do not remove a requested constraint.
_EQUIVALENTS = (
    ("maximum", r"\b(?:up to|at most)\b"),
    ("minimum", r"\b(?:at least|no less than)\b"),
    ("required", r"\b(?:must|eligibility|eligible|requirements?)\b"),
    ("won", r"\b(?:awarded|won|winner|selected for (?:the )?best)\b"),
    ("work", r"\b(?:employer|company|employed)\b"),
    ("keep", r"\b(?:retention|retained|stored)\b"),
)
_NUMBER = re.compile(r"\b(?:\d[\d,.]*|one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand)\b", re.I)


def _lookup_terms(query):
    text = re.sub(r"\b(?:how (?:many|much|long)|what (?:kind|type) of|falls? under|"
                  r"counts? toward[s]?|according to)\b", " ", query, flags=re.I)
    return _terms(text) - _LOOKUP_WORDS


def fallback_relevance(query: str, metadata: dict) -> float:
    # Fusion ranks, BM25 scores and boosted retrieval order are not calibrated
    # probabilities. Require every substantive query term in the evidence;
    # two terms prevent generic one-word matches from opening the gate.
    abbreviation = requested_abbreviation(query)
    if abbreviation and abbreviation in definitions(metadata.get("text") or ""):
        return 1.0
    codes = declared_codes(metadata)
    # Keep a spaced department prefix attached to its number in the fallback;
    # otherwise "IT 402" loses "it" as a stop word and matches any "402".
    refs = referenced_codes(query, codes)
    normalized_query = normalize_codes(query, refs)
    normalized_query = normalize_lookup_phrasing(normalized_query)
    terms = _terms(normalized_query)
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
    if len(terms) >= 2 and terms <= evidence:
        return 1.0

    anchors = _lookup_terms(normalized_query)
    if len(anchors) < 2:
        return 0.0
    # Require every remaining anchor. A fact-specific question must match
    # passage content as well as any title the passage inherits.
    body = re.sub(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", "", str(metadata.get("text") or ""), flags=re.M)
    body_terms = _terms(normalize_codes(body, refs))
    if not anchors.intersection(body_terms):
        return 0.0
    # Folder provenance can identify the type of record (such as an alumni
    # profile); the answer itself still needs a matching passage.
    path = str(metadata.get("relative_path") or "").replace("\\", "/").split("/")
    if len(path) > 2 and path[0] == "data":
        evidence.update(_terms(path[1]))
    for word, pattern in _EQUIVALENTS:
        if _word_root(word) in anchors - evidence and re.search(pattern, visible, re.I):
            evidence.add(_word_root(word))
    if re.search(r"\bhow long\b", query, re.I) and not re.search(
        r"\b(?:seconds?|minutes?|hours?|days?|weeks?|months?|semesters?|years?|permanent(?:ly)?|indefinite(?:ly)?)\b", body, re.I
    ):
        return 0.0
    if re.search(r"\bhow (?:many|much)\b", query, re.I):
        # In a quantity question "are offered" is a question frame. Keep
        # "offered" substantive for questions that ask about availability.
        if re.search(r"\b(?:are|is|were|was) offered\b", query, re.I):
            anchors.discard(_word_root("offered"))
    if re.search(r"\b(?:how (?:many|much)|quantity)\b", query, re.I):
        if not _NUMBER.search(body):
            return 0.0
        anchors -= _terms("quantity")
    if len(anchors) < 2 or not anchors <= evidence:
        return 0.0
    if re.match(r"\s*what (?:is|are|(?:kind|type) of)\b", query, re.I):
        for sentence in re.split(r"[.!?\n]", body):
            if re.search(r"\b(?:is|are)\b", sentence, re.I) and anchors <= _terms(sentence):
                return 0.95
    return 0.8


def retrieval_fallback(query: str, candidates: list) -> list:
    questions = query.splitlines()
    return [{**candidate, "retrieval_fallback": True,
             "relevance_score": max((fallback_relevance(q, candidate.get("metadata", {}))
                                     for q in questions), default=0.0)}
            for candidate in candidates]
