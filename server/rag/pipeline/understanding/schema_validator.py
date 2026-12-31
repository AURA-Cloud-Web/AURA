"""Strict structured-response and preservation validation for Node 6."""
from __future__ import annotations

import re
from typing import Any

from .schemas import FollowUpType

_ALLOWED_TOP = {"followup_type", "type", "questions"}
_ALLOWED_QUESTION = {
    "text", "question", "followup_type", "source_clause_ids", "evidence_ids",
    "depends_on", "unresolved_references",
}
_ENTITY = re.compile(r"\b(?:IT-?\d{3,4}|CSE|ICT|ECE|B\.Tech(?:\s*\([^)]*\))?|M\.Tech|PCA|LDA)\b", re.IGNORECASE)
_NUMBER = re.compile(r"(?<!\w)(?:\d+(?:\.\d+)?%?|\d{1,2}:\d{2}\s*(?:AM|PM)?)(?!\w)", re.IGNORECASE)
_YEAR_RANGE = re.compile(r"\b(20\d{2})\s*[-–/]\s*(\d{2})\b")
_NUMBER_WORD_MAP = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
}
_NUMBER_WORD = re.compile(r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten)\b", re.IGNORECASE)
_COMPARATOR = re.compile(
    r"\b(?:less than|fewer than|greater than|more than|at least|at most|below|above|"
    r"(?:under|over)(?=\s+(?:Rs\.?|INR|₹|\d|a\s+\d|one|two|three|four|five|six|seven|eight|nine|ten)\b))\b|[<>≤≥]",
    re.IGNORECASE,
)
_NEGATION = re.compile(r"\b(?:not|don't|do not|never|can't|cannot|mustn't)\b|નહીં|નહિ|नहीं", re.IGNORECASE)
_CONDITION = re.compile(r"\b(?:if|unless|only if|provided that)\b|જો|अगर", re.IGNORECASE)
_OUTPUT_LENGTH_CONSTRAINT = re.compile(
    r"\b(?:in\s+)?(?:fewer|less|no\s+more|under|within|at\s+most|around|about)\s+(?:than\s+)?\d+\s+(?:words?|sentences?|lines?|paragraphs?|characters?|bullet\s+points?)\b",
    re.IGNORECASE,
)
_PRESENTATION_NEGATION = re.compile(
    r"\b(?:but\s+)?do\s+not\s+(?:include|mention|add|show)\b[^.;!?]*",
    re.IGNORECASE,
)


def _norm_degree_token(text: str) -> str:
    return re.sub(r"[\s.]", "", text.casefold())


class UnderstandingValidationError(ValueError):
    def __init__(self, reason: str, *, repairable: bool = True):
        super().__init__(reason)
        self.reason = reason
        self.repairable = repairable


def parse_type(value: Any) -> FollowUpType:
    if not isinstance(value, str):
        raise UnderstandingValidationError("MISSING_FOLLOWUP_TYPE")
    try:
        return FollowUpType(value.strip().upper())
    except ValueError as exc:
        # Explicit backward compatibility for the previous three labels only.
        legacy = {"NEW": FollowUpType.NEW, "FOLLOW_UP": FollowUpType.CONTINUATION,
                  "TRANSFORM_PREVIOUS": FollowUpType.TRANSFORMATION}
        if value.strip().upper() in legacy:
            return legacy[value.strip().upper()]
        raise UnderstandingValidationError("UNSUPPORTED_FOLLOWUP_TYPE") from exc


def validate_payload(payload: Any, *, clause_ids: set[str], evidence_ids: set[str],
                     max_questions: int) -> tuple[FollowUpType, list[dict[str, Any]]]:
    if not isinstance(payload, dict) or set(payload) - _ALLOWED_TOP:
        raise UnderstandingValidationError("INVALID_TOP_LEVEL_SCHEMA")
    ftype = parse_type(payload.get("followup_type", payload.get("type")))
    raw = payload.get("questions")
    if not isinstance(raw, list) or not raw or len(raw) > max_questions:
        raise UnderstandingValidationError("INVALID_QUESTION_LIST")
    clean = []
    for item in raw:
        if isinstance(item, str):  # legacy adapter; Node 6 will ground to current clauses
            item = {"text": item}
        if not isinstance(item, dict) or set(item) - _ALLOWED_QUESTION:
            raise UnderstandingValidationError("INVALID_QUESTION_SCHEMA")
        text = item.get("text", item.get("question"))
        if not isinstance(text, str) or not text.strip() or len(text) > 600:
            raise UnderstandingValidationError("INVALID_QUESTION_TEXT")
        sources = item.get("source_clause_ids", [])
        evidence = item.get("evidence_ids", [])
        dependencies = item.get("depends_on", [])
        unresolved = item.get("unresolved_references", [])
        for value, allowed, reason in (
            (sources, clause_ids, "UNKNOWN_SOURCE_CLAUSE"),
            (evidence, evidence_ids, "UNKNOWN_EVIDENCE_REFERENCE"),
            (dependencies, clause_ids, "UNKNOWN_DEPENDENCY"),
        ):
            if not isinstance(value, list) or any(not isinstance(x, str) or x not in allowed for x in value):
                raise UnderstandingValidationError(reason)
        if not isinstance(unresolved, list) or any(not isinstance(x, str) for x in unresolved):
            raise UnderstandingValidationError("INVALID_UNRESOLVED_REFERENCES")
        qtype = parse_type(item.get("followup_type", ftype.value))
        clean.append({"text": text.strip(), "source_clause_ids": tuple(sources),
                      "evidence_ids": tuple(evidence), "depends_on": tuple(dependencies),
                      "unresolved_references": tuple(unresolved), "followup_type": qtype})
    return ftype, clean


def _whole(token: str, text: str) -> bool:
    """The token as a word or number of its own: "if" is not in "certificate", nor 3 in 2023."""
    return re.search(rf"(?<!\w){re.escape(token)}(?!\w)", text) is not None


def validate_preservation(original: str, questions: list[dict[str, Any]], *,
                          eligible_evidence: str = "",
                          strip_presentation_constraints: bool = False) -> None:
    rewritten = " ".join(q["text"] for q in questions)
    rewritten_cf = rewritten.casefold()
    rewritten_compact = re.sub(r"[\s.]", "", rewritten_cf)
    check_original = original
    if strip_presentation_constraints:
        check_original = _OUTPUT_LENGTH_CONSTRAINT.sub(" ", check_original)
        check_original = _PRESENTATION_NEGATION.sub(" ", check_original)
    year_expansions: dict[str, set[str]] = {}
    expanded_years: set[str] = set()
    for match in _YEAR_RANGE.finditer(check_original):
        expanded = f"{match.group(1)[:2]}{match.group(2)}".casefold()
        short = match.group(2).casefold()
        year_expansions.setdefault(short, set()).add(expanded)
        expanded_years.add(expanded)
    # What the question itself restricts has to be in the rewrite. The earlier chat can
    # add a value (checked below), it can't make up for one that was lost.
    for pattern, reason in ((_ENTITY, "ENTITY_DROPPED"), (_NUMBER, "NUMBER_DROPPED"),
                           (_COMPARATOR, "COMPARATOR_DROPPED"), (_NEGATION, "POLARITY_DROPPED"),
                           (_CONDITION, "CONDITION_DROPPED")):
        for match in pattern.finditer(check_original):
            token = match.group(0)
            token_cf = token.casefold()
            if _whole(token_cf, rewritten_cf) or (pattern is _COMPARATOR and token_cf in rewritten_cf):
                continue
            # "Don't" and "do not" say the same.
            if pattern is _NEGATION and len(_NEGATION.findall(rewritten)) >= len(_NEGATION.findall(check_original)):
                continue
            if pattern is _ENTITY and re.fullmatch(r"[bm]\.?\s?tech", token_cf):
                token_compact = _norm_degree_token(token)
                if token_compact in rewritten_compact:
                    continue
            if pattern is _NUMBER and any(exp in rewritten_cf for exp in year_expansions.get(token_cf, ())):
                continue
            raise UnderstandingValidationError(reason)
    original_entities = {x.casefold() for x in _ENTITY.findall(original)}
    permitted_entities = original_entities | {x.casefold() for x in _ENTITY.findall(eligible_evidence)}
    permitted_degree_compact = {
        _norm_degree_token(e) for e in permitted_entities if re.fullmatch(r"[bm]\.?\s?tech", e)
    }
    for entity in _ENTITY.findall(rewritten):
        ent_cf = entity.casefold()
        if ent_cf not in permitted_entities:
            if re.fullmatch(r"[bm]\.?\s?tech", ent_cf) and _norm_degree_token(ent_cf) in permitted_degree_compact:
                continue
            raise UnderstandingValidationError("UNSUPPORTED_ENTITY_SUBSTITUTION")
    original_numbers = {x.casefold() for x in _NUMBER.findall(original)}
    word_digits = {
        _NUMBER_WORD_MAP[m.group(0).casefold()]
        for m in _NUMBER_WORD.finditer(original)
    }
    permitted_numbers = (
        original_numbers
        | {x.casefold() for x in _NUMBER.findall(eligible_evidence)}
        | expanded_years
        | word_digits
    )
    if any(x.casefold() not in permitted_numbers for x in _NUMBER.findall(rewritten)):
        raise UnderstandingValidationError("UNSUPPORTED_NUMBER")
