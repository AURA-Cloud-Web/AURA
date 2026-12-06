"""A lexical topic view alongside the original institution-scoped query."""
import re

from .bm25_retriever import BM25Retriever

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
