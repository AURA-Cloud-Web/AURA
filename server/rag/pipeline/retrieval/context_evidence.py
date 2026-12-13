"""Keep a requested value in a bounded context when lexical fallback is used."""
import re
from collections import Counter

from .relevance import _DATE, _terms
from .section_intent import title_aliases
from .topic_query import topic_query

# These cues break ties between already eligible passages. A label on its
# own is never evidence that the underlying subject exists.
_FIELDS = [
    (r"fees?|price|how much|charges?|cost", r"₹\s*\d|\b(?:rs\.?|inr)[ \t]*\d|fees?\s*[:–-]\s*\d"),
    (r"opening times?|timings?|kitne baje|what time", r"timings?|midnight|noon|\d{1,2}:\d\d"),
    (r"where|venue|location", r"venue|location|held at"),
    (r"reports? to|reporting", r"reports? to"),
    (r"electives?", r"elective (?:basket|courses?)"),
    (r"recommendations?", r"recommendations? (?:to|for)"),
    (r"investigat\w*|inquiries", r"conducts? (?:an )?inquir\w*|investigat\w*"),
    (r"repeatedly|multiple incidents", r"series of|last incident|multiple incidents"),
    (r"interview", r"qualif\w* for (?:an )?interview|interview based on"),
    (r"responsible|duties|what does", r"functions of|responsibilities of|duties of"),
    (r"requirements?", r"includes?|consists? of|comprises?"),
    (r"e-?mail", r"@|\[at\]"),
]
_CUES = [(re.compile(r"\b(?:" + q + r")\b", re.I), re.compile(pattern, re.I))
         for q, pattern in _FIELDS]
_LABEL = re.compile(r"\b[\w -]{2,40}:\s*\**([\w-]+)")
_HEADER = re.compile(r"^(?:H[1-4]|Document Title|Faculty Name):[^\n]*", re.M)
_FILLER = _terms("check use should have offered general possible hai kya kitni fees available")
_TIMING = re.compile(r"\b(?:dates?|when|schedule)\b", re.I)


def select_context(query, ranked, limit):
    """Reserve at most the last slot for stronger evidence after filtering."""
    top = ranked[:limit]
    if (len(top) < 2 or limit >= 20 or len(ranked) <= limit or top[-1].get("entity_match")
            or any(c.get("cross_score") is not None for c in ranked)):
        return top
    terms = _terms(topic_query(query) or query) - _FILLER
    if len(terms) < 2:
        return top
    cues = [pattern for intent, pattern in _CUES if intent.search(query)]
    if _TIMING.search(query):
        cues.append(_DATE)

    pool = ranked[:20]
    # A table row naming the requested item is more informative than a
    # repeated generic field such as "Student" across the candidate set.
    bodies = [str((c.get("metadata") or {}).get("text") or "") for c in pool]
    overlaps = [_terms(text) & terms for text in bodies]
    frequency = Counter(term for overlap in overlaps for term in overlap)

    def strength(candidate, text, overlap):
        meta = candidate.get("metadata") or {}
        title = str(meta.get("title") or "")
        headings = " ".join(str(meta.get(k) or "") for k in ("title", "h1", "h2", "h3"))
        body = _HEADER.sub("", text).replace("**", "")
        evidence = overlap | _terms(headings) | title_aliases(title)
        # Compound modifiers can be hyphenated on just one side.
        if "-" in text:
            evidence.update(_terms(" ".join(re.findall(r"\b[a-z]+-[a-z]+\b", text, re.I)).replace("-", "")))
        matched = terms & evidence
        if len(matched) < 2:
            return 0
        labels = _terms(" ".join(_LABEL.findall(body))) & matched
        label = any(frequency[t] <= len(pool) // 2 for t in labels)
        values = {m[0].casefold() for pattern in cues for m in pattern.finditer(body)}
        if not values and (cues or not label):
            return 0
        if len(matched) * 2 < len(terms) and not label:
            return 0
        # Prefer an actual requested value to an incidental table entry.
        owner = _terms(title)
        dedicated = bool(owner and owner <= terms)
        # Structured labels and distinct cues beat repeated prose mentions.
        explicit = any(pattern.search(field) for field in re.findall(r"\b[\w -]+:", body)
                       for pattern in cues)
        leading = any(pattern.search(body.lstrip()[:80]) for pattern in cues)
        return (len(matched) + min(2, len(values)) + int(label)
                + 3 * int(dedicated) + int(explicit) + 2 * int(leading))

    scores = [strength(*row) for row in zip(pool, bodies, overlaps)]
    best = max(range(len(scores)), key=scores.__getitem__)
    if best >= limit and scores[best] > max(scores[:limit]):
        top[-1] = ranked[best]
    return top
