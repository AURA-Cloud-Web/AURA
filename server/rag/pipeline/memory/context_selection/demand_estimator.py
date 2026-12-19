"""Classify context requirement from deterministic structural language cues."""
import re
from .schemas import ContextDemand

_ORDINAL = re.compile(r"\b(?:first|second|third|fourth|last|former|latter|\d+(?:st|nd|rd|th))\b", re.I)
_CORRECTION = re.compile(r"\b(?:actually|instead|correction|i meant|change that|no,? make|replace that)\b", re.I)
_TRANSFORM = re.compile(r"\b(?:make (?:it|that|your answer) (?:shorter|longer|clearer|simpler|more concise)|rewrite that|shorten (?:it|your answer)|expand that|translate it|turn that into|same answer|format that)\b", re.I)
_LONG_RANGE = re.compile(r"\b(?:earlier|previously|last time|before that|older|from before|in our earlier|go back to)\b", re.I)
_LOCAL = re.compile(
    r"(?:(?<![\w-])it(?![\w-])|\b(?:its|that|this|they|them|he|him|she|her|those|these|same|what about|and what|again|continue|the other one|more about)\b)",
    re.I,
)
_REFERENCE = re.compile(
    r"(?:(?<![\w-])it(?![\w-])|\b(?:that|this|they|them|he|she|those|these|same|what about|earlier|previous|again|second|third|first|latter|former)\b)",
    re.I,
)
NON_ENGLISH_REFERENCE = re.compile(r"(?:उसके बारे में|उसके बारे|उसके|उसकी|उसका|इसके बारे में|इसके|उसी|वहीं|वहाँ|તેના વિશે|એના વિશે|તેના|એના|આના વિશે|ત્યાં|એ જ|\buske baare mein\b|\buske baare\b)", re.I)


def has_current_turn_antecedent(query: str) -> bool:
    """Recognize a current-turn subject preceding an it/its reference."""
    parts = re.split(r"[.!?;]\s+|,\s+(?=(?:what|which|how|when|where|who|can|does|is|are)\b)", query, maxsplit=1, flags=re.I)
    if len(parts) != 2 or _LOCAL.search(parts[0]):
        return False
    references = list(_LOCAL.finditer(parts[1]))
    return bool(
        len(re.findall(r"\b\w{3,}\b", parts[0])) >= 3
        and references
        and all(re.fullmatch(r"it|its", m.group(0), re.I) for m in references)
    )


def estimate_demand(query: str) -> ContextDemand:
    text = query.strip()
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
    if NON_ENGLISH_REFERENCE.search(text):
        return ContextDemand.LOCAL_FOLLOW_UP
    return ContextDemand.SELF_CONTAINED
