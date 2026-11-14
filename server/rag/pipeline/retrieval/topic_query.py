"""A lexical topic view alongside the original institution-scoped query."""
import re

from .bm25_retriever import BM25Retriever

_INSTITUTION = re.compile(
    r"\b(?:Dhirubhai\s+Ambani\s+Institute\s+of\s+Information\s+and\s+Communication\s+Technology"
    r"|Dhirubhai\s+Ambani\s+University|DA[\s\-\u2010-\u2015]*IICT|DAU)\b(?:['\u2019]s)?",
    re.IGNORECASE,
)


def topic_query(query):
    """Remove only the known institution name, keeping programme/facility terms.

    The original query still drives dense search and reranking. This extra
    lexical view can retrieve short sections that don't repeat the parent name.
    """
    shortened, count = _INSTITUTION.subn(' ', query)
    if not count:
        return None
    words = re.findall(r'[A-Za-z0-9_-]+', shortened.lower())
    words = [word for word in words if word not in BM25Retriever.STOPWORDS]
    return ' '.join(words) or None
