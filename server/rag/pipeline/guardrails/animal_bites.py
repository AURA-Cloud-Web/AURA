"""Recognize potential exposures for privacy and emergency fallback only."""
import re

_ANIMAL = r"(?:monkeys?|macaques?|dogs?|pupp(?:y|ies)|cats?|kittens?|bandar(?:iya)?|langoor|langur|kutt[ae]|billi)"
_BITE = r"(?:bit(?:ten|es?)?|scratched|ka+t(?:a|aa|i)?)"
_REPORT = re.compile(
    rf"\b{_ANIMAL}\b(?:\s+[\w'-]+){{0,5}}\s+\b{_BITE}\b|"
    rf"\b(?:bitten|scratched|bit|bite)\s+(?:by|from)\s+(?:(?:a|the|an|stray)\s+){{0,2}}{_ANIMAL}\b",
    re.I,
)


def reports_animal_bite(query):
    match = _REPORT.search(query or "")
    return bool(match and not re.search(r"\b(?:not|never|didn't|nahi|nahin)\b", match[0], re.I))
