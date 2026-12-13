"""Map field requests to headings without assuming a particular source or role."""
import re

_FIELDS = (
    (r"taught|teach(?:es|ing)?|courses? by", ("teaching", "courses taught")),
    (r"qualifications?|education|where did .+ study", ("education", "qualifications")),
    (r"research(?: areas?| topics?| interests?)?|speciali[sz]ation|works? on",
     ("specialization", "specialisation", "research interests", "research areas")),
    (r"eligible|eligibility", ("eligibility",)),
    (r"contact|enquiries|email", ("contact information", "contact details")),
    (r"apply to|applies to|scope", ("scope", "applicability", "background")),
    (r"mean by|definition", ("definitions", "definition", "key definitions")),
)
_PATTERNS = [(re.compile(r"\b(?:" + pattern + r")\b", re.I), headings)
             for pattern, headings in _FIELDS]


_KNOWN_SECTIONS = {name for _, headings in _FIELDS for name in headings}


def requested_sections(query):
    return {heading for pattern, headings in _PATTERNS if pattern.search(query)
            for heading in headings}


_COMPOUND = re.compile(r"\b([A-Z]{2,5}) (?:and|&) ([A-Z]{2,5})\b")


def title_aliases(title):
    """Allow a compact acronym for two coordinated abbreviations."""
    return {(a + b).lower() for a, b in _COMPOUND.findall(title) if a != b}


def section_names(chunk):
    return {re.sub(r"^(?:\d+|[ivx]+)[.)]\s+", "", (chunk.get(key) or "").strip().casefold())
            for key in ("h2", "h3")} & _KNOWN_SECTIONS


# A document summary often answers questions about programme structure
# without repeating the programme name in its body.
_OVERVIEW = re.compile(
    r"\b(?:duration|years? needed|how many years|kitne saal|tracks?|"
    r"speciali[sz]ations?|disciplines?|fields?|eligible|eligibility)\b", re.I
)
_NUMBERED = re.compile(r"^(?:\d+|[ivx]+)[.)]\s+", re.I)


def section_preference(query):
    """Prefer a quoted or verbatim section question, or a relevant overview."""
    overview = bool(_OVERVIEW.search(query))
    normalized = " ".join(query.casefold().split()).strip(' "?.')
    tokens = normalized.split()
    if not overview and len(tokens) < 2:
        return None

    # Secondary topic queries often have the form "subject attribute scope".
    # Avoid rewarding a repeated inherited heading as body evidence.
    phrase = " ".join(tokens[:2])
    scoped = 2 <= len(tokens) <= 5 and all(
        len(t) >= 4 and t.isalpha() for t in tokens[:2]
    ) and tokens[0] not in {"what", "when", "where", "which", "does", "have", "tell"}

    fields = requested_sections(query) if scoped else set()

    def weight(chunk):
        for key in ("h3", "h2"):
            heading = _NUMBERED.sub("", (chunk.get(key) or "").strip()).casefold().rstrip(" ?.")
            if len(heading.split()) >= 3 and f" {heading} " in f" {normalized} ":
                return 2.0
        if overview and (chunk.get("h1") or "").casefold() == "overview" and not chunk.get("h2"):
            return 1.7
        # A short document label plus its exact subheading disambiguates
        # general directories from contact blocks on unrelated pages.
        title = (chunk.get("title") or "").casefold()
        section = (chunk.get("h2") or "").casefold()
        if (title and len(section.split()) >= 2 and section.startswith(title + " ")
                and f" {section} " in f" {normalized} "):
            return 1.8
        if scoped and not fields:
            text = (chunk.get("text") or "").casefold()
            if f"\n- {phrase} " in text or f"\n* {phrase}:" in text:
                return 2.0
            if (set(tokens[2:]) & set(title.split()) and
                    phrase in text.partition("\n\n")[2]):
                return 1.6
        return 1.0

    return weight
