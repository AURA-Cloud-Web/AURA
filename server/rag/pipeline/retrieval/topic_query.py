"""A lexical topic view alongside the original institution-scoped query."""
from itertools import zip_longest
import re

from .abbreviations import requested_abbreviation
from .bm25_retriever import BM25Retriever, heading_rank_factor

_INSTITUTION = re.compile(
    r"\b(?:Dhirubhai\s+Ambani\s+Institute\s+of\s+Information\s+and\s+Communication\s+Technology"
    r"|Dhirubhai\s+Ambani\s+University|DA[\s\-\u2010-\u2015]*IICT|DAU)\b(?:['\u2019]s)?",
    re.IGNORECASE,
)


def normalize_lookup_phrasing(text):
    """Keep names and qualifications when a question phrases a catalogue field differently."""
    text = re.sub(r"\b(?:dr|prof)\.\s+(?=[^\W\d_])", "", text, flags=re.I)
    # One field can be named twice in the question, but only once in a record.
    return re.sub(r"\bresearch (?:areas?|interests?) or speciali[sz]ations?\b",
                  "specialization", text, flags=re.I)


def topic_query(query):
    """Build a second lexical view when a parent name or field phrasing obscures the subject.

    The original query still drives dense search and reranking. This extra
    lexical view can retrieve short sections that don't repeat the parent name.
    """
    shortened, count = _INSTITUTION.subn(' ', query)
    shortened = normalize_lookup_phrasing(shortened)
    if not count and shortened == query:
        return None
    words = re.findall(r'[A-Za-z0-9_-]+', shortened.lower())
    words = [word for word in words if word not in BM25Retriever.STOPWORDS]
    return ' '.join(words) or None


def lexical_candidates(bm25, query, *, metadata_filter, allowed_roles, limit=20):
    """Share one lexical vote between full and subject-only matches."""
    def search(text, size):
        hits = bm25.retrieve(query=text, top_k=size, metadata_filter=metadata_filter,
                             allowed_roles=allowed_roles)
        return [hit for hit in hits if (hit.get("score") or 0) > 0]

    original = search(query, limit)
    # Definition lookup relies on the original question grammar and acronym.
    topic = topic_query(query)
    if not topic or requested_abbreviation(query):
        return original

    # A short, directly named section can lose to a long document that
    # repeats the subject. Break close ties before interleaving the views.
    terms = BM25Retriever.distinct_terms(topic)
    if terms == BM25Retriever.distinct_terms(query):
        return original
    topical = search(topic, min(10, limit))
    topical.sort(key=lambda hit: hit["score"] * heading_rank_factor(terms, hit["metadata"]),
                 reverse=True)

    # Keep the full query's leader and backfill overlaps without giving
    # duplicate passages extra RRF votes or expanding the reranker budget.
    # Reserve most slots for the original wording. Matches already in
    # that reserved set can move up without consuming a new slot.
    reserved = {hit["id"] for hit in original[:max(0, limit - 3)]}
    extra_slots = limit - len(reserved)
    merged = {}
    for pair in zip_longest(original, topical):
        for hit in pair:
            if hit is None or hit["id"] in merged:
                continue
            if hit["id"] not in reserved:
                if not extra_slots:
                    continue
                extra_slots -= 1
            merged[hit["id"]] = hit
            if len(merged) == limit:
                return list(merged.values())
    return list(merged.values())
