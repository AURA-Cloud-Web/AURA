"""Conservative lexical eligibility when calibrated reranker scores are absent."""
import os
import re
import unicodedata

from .abbreviations import definitions, requested_abbreviation
from .course_codes import declared_codes, normalize_codes, referenced_codes
from .topic_query import _INSTITUTION, normalize_lookup_phrasing
from .word_forms import word_root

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


def _terms(text: str) -> set[str]:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"['’]s\b", "", text)
    text = _DOTTED.sub(lambda match: match[0].replace(".", ""), text)
    text = _IDENTIFIER.sub(r"\1\2", text)
    return {word_root(word) for word in re.findall(r"[^\W_]+", text) if word not in _STOPWORDS}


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
    ("retain", r"\b(?:retentions?|kept)\b"),
    ("issue", r"\b(?:provides?|provided|providing|grants?|granted|authoriz\w*)\b"),
    ("held", r"\b(?:celebrat\w*|organiz\w*|conduct\w*|took place|takes place|hosted|scheduled)\b"),
    ("decide", r"\bdecisions?\b"),
    ("december", r"\bdec\.?(?=\s+\d|\b)"),
    ("scheduled", r"\b(?:timetable|timetables|timings?|\d{1,2}:\d{2}\s*[-–]\s*\d{1,2}:\d{2})\b"),
    ("number", r"\b(?:contact\s+no\.?|phone\s*no\.?|telephone|phone)\b|\bno\.?(?=\s*:|\s*\(?\+?\d)"),
    ("time", r"\b(?:\d{1,2}:\d{2}|\d{1,2}\s*(?:a\.?m\.?|p\.?m\.?)|midnight|noon)\b"),
    ("award", r"\b(?:conferred|granted|bestowed|(?:doctorate|ph\.?d\.?|degree)\s+from)\b"),
)
_NUMBER = re.compile(r"\b(?:\d[\d,.]*|one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand)\b", re.I)


def _lookup_terms(query):
    text = re.sub(
        r"\b(?:how (?:many|much|long)|(?:are|is|were|was)\s+there|what (?:kind|type) of|"
        r"falls? under|counts? toward[s]?|according to)\b",
        " ",
        query,
        flags=re.I,
    )
    text = re.sub(r"\btime\s+slots?\b", "time", text, flags=re.I)
    text = re.sub(r"\bminor\s+degree\b", "minor", text, flags=re.I)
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
        if term.upper() in codes and term in evidence:
            headings = " ".join(str(metadata.get(k) or "") for k in ("title", "h1", "h2", "h3"))
            identity = re.search(r"^Course Code:\s*([^\n]+)$", str(metadata.get("text") or ""), re.M | re.I)
            if identity and normalize_codes(identity[1].strip(), codes).lower() == term:
                return 1.0
            return float(metadata.get("applicability_scope") == "course" and
                         term in _terms(normalize_codes(headings, codes)))
        if _INSTITUTION.search(normalized_query):
            headings = " ".join(str(metadata.get(k) or "") for k in ("title", "h1", "h2", "h3"))
            body_text = re.sub(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", "", str(metadata.get("text") or ""), flags=re.M)
            if term in _terms(headings) and len(_terms(body_text)) >= 2:
                title_terms = _terms(str(metadata.get("title") or ""))
                h1_terms = _terms(str(metadata.get("h1") or ""))
                h2_exact = str(metadata.get("h2") or "").strip().casefold() == term
                if "about" in title_terms or "overview" in h1_terms or h2_exact:
                    return 0.95
                return 0.8
        return 0.0
    if len(terms) >= 2 and terms <= evidence:
        return 1.0

    anchors = _lookup_terms(normalized_query)
    if len(anchors) < 2:
        return 0.0
    # Require every remaining anchor. A fact-specific question must match
    # passage content as well as any title the passage inherits.
    body = re.sub(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", "", str(metadata.get("text") or ""), flags=re.M)
    body_terms = _terms(normalize_codes(body, refs))
    for word, pattern in _EQUIVALENTS:
        root = word_root(word)
        if root in anchors:
            if root not in body_terms and re.search(pattern, body, re.I):
                body_terms.add(root)
            if root not in evidence and re.search(pattern, visible, re.I):
                evidence.add(root)
    if not anchors.intersection(body_terms):
        return 0.0
    # Folder provenance can identify the type of record (such as an alumni
    # profile); the answer itself still needs a matching passage.
    path = str(metadata.get("relative_path") or "").replace("\\", "/").split("/")
    if len(path) > 2 and path[0] == "data":
        evidence.update(_terms(path[1]))
    if re.search(r"\bhow long\b", query, re.I) and not re.search(
        r"\b(?:seconds?|minutes?|hours?|days?|weeks?|months?|semesters?|years?|permanent(?:ly)?|indefinite(?:ly)?)\b", body, re.I
    ):
        return 0.0
    if re.search(r"\bhow (?:many|much)\b", query, re.I):
        # In a quantity question "are offered" is a question frame. Keep
        # "offered" substantive for questions that ask about availability.
        if re.search(r"\b(?:are|is|were|was) offered\b", query, re.I):
            anchors.discard(word_root("offered"))
    if re.search(r"\b(?:how (?:many|much)|quantity)\b", query, re.I):
        if not _NUMBER.search(body):
            return 0.0
        anchors -= _terms("quantity")
    if re.search(r"\bamount\b", query, re.I):
        if not _NUMBER.search(body):
            return 0.0
        anchors -= _terms("amount")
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
