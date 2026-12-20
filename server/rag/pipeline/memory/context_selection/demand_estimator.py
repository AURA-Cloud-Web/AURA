"""Classify context requirement from deterministic structural language cues."""
import re
from .schemas import ContextDemand

_ORDINAL = re.compile(
    r"\b(?:first|second|third|fourth|last|former|latter|\d+(?:st|nd|rd|th))"
    r"(?!-(?:year|semester|term|time|hand|class|round|place|minute|week|month|day|draft|step|part)\b)\b",
    re.I,
)
_CORRECTION = re.compile(r"\b(?:actually|instead|correction|i meant|change that|no,? make|replace that)\b", re.I)
_TRANSFORM = re.compile(r"\b(?:make (?:it|that|your answer) (?:shorter|longer|clearer|simpler|more concise)|rewrite that|shorten (?:it|your answer)|expand that|translate it|turn that into|same answer|format that)\b", re.I)
_LONG_RANGE = re.compile(r"\b(?:earlier|previously|last time|before that|older|from before|in our earlier|go back to)\b", re.I)
_LOCAL = re.compile(
    r"(?:(?<![\w-])(?-i:it|It)(?![\w-])|\b(?:its|that|this|they|them|he|him|she|her|his|those|these|same|what about|and what|again|continue|the other one|more about)\b)",
    re.I,
)
_REFERENCE = re.compile(
    r"(?:(?<![\w-])(?-i:it|It)(?![\w-])|\b(?:that|this|they|them|he|she|his|her|those|these|same|what about|earlier|previous|again|latter|former|(?:second|third|first)(?!-(?:year|semester|term|time|hand|class|round|place|minute|week|month|day|draft|step|part)\b))\b)",
    re.I,
)
NON_ENGLISH_REFERENCE = re.compile(
    r"(?:उसके बारे में|उसके बारे|उसके|उसकी|उसका|उसमें|इसके बारे में|इसके|उसी|वहीं|वहाँ"
    r"|તેના વિશે|એના વિશે|તેના|એના|આના વિશે|ત્યાં|એ જ"
    r"|(?<![\u0a80-\u0aff])તે(?![\u0a80-\u0aff])|તેમાં|તેમની"
    r"|\buske baare mein\b|\buske baare\b)",
    re.I,
)
_EXPLICIT_LOCAL_REFERENCE = re.compile(r"(?:उसी|वहीं|वहाँ|ત્યાં|એ જ)", re.I)
_PROPER_NAME_RE = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b")


def has_current_turn_antecedent(query: str) -> bool:
    """Recognize a current-turn subject preceding an it/its, his/her, or Gujarati તે reference."""
    parts = re.split(
        r"[.!?;]\s+|,\s+(?:and\s+)?(?=(?:what|which|how|when|where|who|can|does|is|are)\b)",
        query, maxsplit=1, flags=re.I,
    )
    if len(parts) == 2 and not _LOCAL.search(parts[0]):
        references = [
            m for m in _LOCAL.finditer(parts[1])
            if not (
                m.group(0).casefold() == "and what"
                and re.match(r"\s+(?:is|are|was|were|do|does|did|can|will|should|would)\b", parts[1][m.end():], re.I)
            )
        ]
        has_named_subject = bool(re.search(r"\b(?:[A-Z]{2,}|[A-Z][a-z]+)\b", parts[0][1:]))
        enough_words = len(re.findall(r"\b\w{3,}\b", parts[0])) >= 3 or (
            has_named_subject and len(re.findall(r"\b\w{3,}\b", parts[0])) >= 2
        )
        if (
            enough_words
            and references
            and (
                all(re.fullmatch(r"it|its", m.group(0), re.I) for m in references)
                or (
                    bool(_PROPER_NAME_RE.search(parts[0]))
                    and all(re.fullmatch(r"he|him|his|she|her|its|it", m.group(0), re.I) for m in references)
                )
            )
        ):
            return True
    guj_parts = re.split(
        r"[.!?;।॥]\s+(?:(?:અને|તથા)\s+)?|,\s+(?:(?:અને|તથા)\s+)?|\s+(?:અને|તથા)\s+",
        query,
        maxsplit=1,
    )
    if (
        len(guj_parts) == 2
        and not (
            _LOCAL.search(guj_parts[0])
            or _REFERENCE.search(guj_parts[0])
            or _EXPLICIT_LOCAL_REFERENCE.search(guj_parts[0])
            or NON_ENGLISH_REFERENCE.search(guj_parts[0])
        )
        and not (
            _LOCAL.search(guj_parts[1])
            or _REFERENCE.search(guj_parts[1])
            or _EXPLICIT_LOCAL_REFERENCE.search(guj_parts[1])
        )
    ):
        guj_refs = list(NON_ENGLISH_REFERENCE.finditer(guj_parts[1]))
        if (
            len(re.findall(r"[\w\u0a80-\u0aff]{2,}", guj_parts[0])) >= 3
            and guj_refs
            and all(m.group(0) == "તે" for m in guj_refs)
        ):
            return True
    return False


# "this week" and "last semester" name a date, not something said earlier.
_CALENDAR_PERIOD = re.compile(
    r"\b(?:this|that|last|first|second|third|fourth|same|these|those|\d+(?:st|nd|rd|th))\s+"
    r"(?:(?:academic|calendar|coming|whole|entire|few|two|three)\s+)?"
    r"(?:days?|weeks?|weekend|months?|years?|semesters?|sem|terms?|morning|afternoon|evening|night|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|january|february|march|april|may|june|july|august|"
    r"september|october|november|december)\b",
    re.I,
)


def estimate_demand(query: str) -> ContextDemand:
    text = _CALENDAR_PERIOD.sub("then", query.strip())
    if _CORRECTION.search(text):
        return ContextDemand.CORRECTION
    if _TRANSFORM.search(text):
        return ContextDemand.TRANSFORMATION
    if _ORDINAL.search(text):
        return ContextDemand.ORDINAL_REFERENCE
    if _LONG_RANGE.search(text):
        return ContextDemand.LONG_RANGE_REFERENCE
    # A date returned by a lookup in this turn is a runtime dependency.
    if re.fullmatch(r"(?:find|show) my next (?:exam|class|meeting) and (?:add|set) a reminder "
                    r"(?:one|\d+) (?:day|hour)s? (?:before|after) it[.!?]?", text, re.I):
        return ContextDemand.SELF_CONTAINED
    if has_current_turn_antecedent(text):
        return ContextDemand.SELF_CONTAINED
    if _LOCAL.search(text):
        return ContextDemand.LOCAL_FOLLOW_UP
    if _REFERENCE.search(text):
        return ContextDemand.UNCERTAIN
    if _EXPLICIT_LOCAL_REFERENCE.search(text):
        return ContextDemand.LOCAL_FOLLOW_UP
    if NON_ENGLISH_REFERENCE.search(text):
        return ContextDemand.UNCERTAIN
    return ContextDemand.SELF_CONTAINED
