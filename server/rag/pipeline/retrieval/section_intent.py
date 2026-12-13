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
