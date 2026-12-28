"""A lexical topic view alongside the original institution-scoped query."""
from itertools import zip_longest
import re

from .situation import search_hint
from .abbreviations import requested_abbreviation
from .bm25_retriever import BM25Retriever, heading_rank_factor

_INSTITUTION = re.compile(
    r"\b(?:Dhirubhai\s+Ambani\s+Institute\s+of\s+Information\s+and\s+Communication\s+Technology"
    r"|Dhirubhai\s+Ambani\s+University|DA[\s\-\u2010-\u2015]*IICT|DAU)\b(?:['\u2019]s)?",
    re.IGNORECASE,
)


# Apply translations only in the second lexical view. Preserve literal names,
# acronyms and course codes in the primary search.
_PARAPHRASES = (
    (r"who (?:paid|pays) for", "who funded"),
    (r"fake|bogus|counterfeit", "false"),
    (r"warnings?|alerts?", "notice"),
    (r"post[- ]?doc(?:toral)?s?", "post-doctoral"),
    (r"grouped|classified|categori[sz]ed", "categorization"),
    (r"companies", "company"),
    (r"recruitment", "recruiting"),
    (r"first year", "first-year"),
    (r"garam paa?ni", "hot water geysers"),
    (r"kitne saal|how many years|years needed", "duration years"),
    (r"kitne baje|what time", "timing"),
    (r"raat|night time", "night"),
    (r"wapas|waapas", "return"),
    (r"ph\.?d\.?", "doctoral"),
    (r"tracks?", "specializations"),
    (r"establish", "founded"),
    (r"combined", "integrates"),
    (r"master['’]s", "masters"),
    (r"third[- ]party agents?", "appointed agent"),
    (r"newsletters", "newsletter"),
    (r"placements", "placement"),
    (r"confirmation", "confirmed"),
    (r"group (?=employers?\b|recruiters?\b)", "categorization "),
    (r"enquiries|inquiries", "contact information"),
    (r"complaint window", "file complaint incident"),
    (r"study notes", "notes allowed"),
    (r"permission", "permission explicitly allowed"),
    (r"exam", "examination"),
    (r"late", "late latecomers"),
    (r"financed", "funded sponsored"),
    (r"employers?|recruiters?", "company"),
    (r"salary package", "cost to company"),
    (r"medical transport", "medical vehicle ambulance"),
    (r"laundry", "laundry clothes washing"),
)
_REWRITES = [(re.compile(r"\b(?:" + pattern + r")\b", re.I), replacement)
             for pattern, replacement in _PARAPHRASES]
_FILLER = re.compile(r"\b(?:kya|ka|ki|ke|hai|hain|mein|aur|milta|kitna|kis|pe|tak|aana)\b")


def _relation_query(query):
    """Translate field vocabulary while retaining names and numeric qualifiers."""
    text = query
    if re.search(r"\b(?:polic(?:y|ies)|rules?|regulations?)\b", text, re.I):
        text = re.sub(r"\bprofessors?\b", "faculty", text, flags=re.I)
        text = re.sub(r"\b(?:rules|regulations)\b", "policy", text, flags=re.I)
        text = re.sub(r"\b(?:covered by|applies to)\b", "scope", text, flags=re.I)
    if re.search(r"\b(?:funded|sponsored|paid for)\b", text, re.I):
        text = re.sub(r"\btraining\b", "course", text, flags=re.I)
    if re.search(r"\b(?:apply|applying|applications?)\b", text, re.I):
        text = re.sub(r"\bqualifications?\b", "eligibility", text, flags=re.I)
        text = re.sub(r"\bapply\b", "application", text, flags=re.I)
    if re.search(r"\b(?:governing|governance)\b", text, re.I):
        text = re.sub(r"\bauthority\b", "body", text, flags=re.I)
        text = re.sub(r"\b(?:sits? at the )?top\b", "highest", text, flags=re.I)
    if re.search(r"\b(?:day|anniversary|edition|conference|convocation)\b", text, re.I):
        def ordinal(match):
            number = match[1]
            suffix = "th" if number[-2:] in ("11", "12", "13") else {
                "1": "st", "2": "nd", "3": "rd",
            }.get(number[-1], "th")
            return number + suffix
        text = re.sub(r"\bnumber\s+(\d{1,3})\b", ordinal, text, flags=re.I)
    return text


def normalize_lookup_phrasing(text):
    """Keep names and qualifications when a question phrases a catalogue field differently."""
    text = re.sub(r"\b(?:dr|prof)\.\s+(?=[^\W\d_])", "", text, flags=re.I)
    # One field can be named twice in the question, but only once in a record.
    return re.sub(r"\bresearch (?:areas?|interests?) or speciali[sz]ations?\b",
                  "specialization", text, flags=re.I)


# Words that name one part of the university rather than the university.
_UNIT_WORDS = (r"centre|center|complex|club|lab|laborator(?:y|ies)|library|department|dept|"
               r"committee|cell|hostel|school|council|society|chapter|wing|office|team")
_UNIT = re.compile(rf"\b(?:{_UNIT_WORDS})s?\b", re.IGNORECASE)
# A question about one programme is not about the university as a whole either.
_PART = re.compile(rf"\b(?:{_UNIT_WORDS}|program(?:me)?)s?\b", re.IGNORECASE)
_UNIVERSITY = re.compile(r"\b(?:university|institute|about\s+us)\b", re.IGNORECASE)


def university_level(query):
    """True when a question names the university itself and no unit within it."""
    named = _INSTITUTION.search(query) or _UNIVERSITY.search(query)
    return bool(named) and not _PART.search(_INSTITUTION.sub(" ", query))


def single_unit_page(metadata):
    """A page about one unit of the university, such as the Sports Complex."""
    path = str(metadata.get("relative_path") or "").replace("\\", "/")
    title = str(metadata.get("title") or "")
    return path.startswith("data/infrastructure/") or bool(_UNIT.search(_INSTITUTION.sub(" ", title)))


def topic_query(query, bm25=None):
    """Build a second lexical view when a parent name or field phrasing obscures the subject.

    The original query still drives dense search and reranking. This extra
    lexical view can retrieve short sections that don't repeat the parent name.
    """
    if bm25 is not None:
        # Only change the lexical search. Never use inferred words as a
        # required subject in heading coverage or the final evidence filter.
        from .relevance import quality_guards_enabled
        if quality_guards_enabled() and (hint := search_hint(query)):
            return hint
    shortened, count = _INSTITUTION.subn(' ', query)
    shortened = normalize_lookup_phrasing(shortened)
    shortened = _relation_query(shortened)
    # A reporting verb can carry more IDF than the requested property.
    shortened = re.sub(r"\b(?:say about|issued about|pursuing)\b", " ", shortened, flags=re.I)
    for pattern, replacement in _REWRITES:
        shortened = pattern.sub(replacement, shortened)
    if re.search(r"\b(?:return|night|timing|curfew)\b", shortened, re.I):
        shortened = re.sub(r"\bhostel\b", "hostel residence", shortened, flags=re.I)
    # List requests can match a catalogue label without its reporting verb.
    # Keep that verb for date questions about publication.
    if re.match(r"\s*(?:what are|which|list|show)\b", shortened, re.I):
        shortened = re.sub(r"\bpublished\s*\??$", "", shortened, flags=re.I)
    if len(_FILLER.findall(shortened)) >= 2:
        shortened = _FILLER.sub(" ", shortened)
    # Keep the named item and translate permission questions into table
    # vocabulary. The original wording still has its own retrieval path.
    shortened = re.sub(r"\bcan I use (?:an? )?(\w+)\b", r"\1 allowed", shortened, flags=re.I)
    if not count and shortened == query:
        return None
    words = re.findall(r'[A-Za-z0-9_-]+', shortened.lower())
    words = [word for word in words if word not in BM25Retriever.STOPWORDS]
    topic = ' '.join(words)
    if isinstance(bm25, BM25Retriever) and re.search(r"\b(?:say|report|highlight|describe)\w*\s+about\b", query, re.I):
        topic = bm25.topic_terms(topic)
    return topic or None


def rank_topic_hits(topic, hits):
    """Prefer a compact subject heading to passages mentioning isolated terms."""
    terms = BM25Retriever.distinct_terms(topic)

    def score(hit):
        meta = hit["metadata"]
        factor = heading_rank_factor(terms, meta)
        if len(terms) >= 2:
            for field in ("title", "h1"):
                heading = BM25Retriever.distinct_terms(meta.get(field) or "")
                overlap = len(terms & heading)
                if overlap >= 2 and overlap * 2 > len(terms):
                    factor = max(factor, 1 + 0.5 * overlap / len(terms | heading))
        complete = len(terms) >= 2 and terms <= BM25Retriever.distinct_terms(meta.get("title") or "")
        return complete, hit["score"] * factor

    hits.sort(key=score, reverse=True)


def lexical_candidates(bm25, query, *, metadata_filter, allowed_roles, limit=20):
    """Share one lexical vote between full and subject-only matches."""
    def search(text, size):
        hits = bm25.retrieve(query=text, top_k=size, metadata_filter=metadata_filter,
                             allowed_roles=allowed_roles)
        return [hit for hit in hits if (hit.get("score") or 0) > 0]

    original = search(query, limit)
    # Definition lookup relies on the original question grammar and acronym.
    topic = topic_query(query, bm25)
    if not topic or requested_abbreviation(query):
        return original

    # A short, directly named section can lose to a long document that
    # repeats the subject. Break close ties before interleaving the views.
    terms = BM25Retriever.distinct_terms(topic)
    if terms == BM25Retriever.distinct_terms(query):
        return original
    topical = search(topic, min(10, limit))
    rank_topic_hits(topic, topical)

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
