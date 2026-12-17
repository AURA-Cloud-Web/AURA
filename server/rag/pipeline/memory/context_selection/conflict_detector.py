"""Flag contradictory summary/current statements and explicit corrections."""
from __future__ import annotations

import re
from .schemas import ContextConflict, SelectedTurn, SummaryEntry
from .relevance_ranker import terms

_CORRECTION = re.compile(r"\b(?:actually|correction|i meant|instead|no,? not|change that to)\b", re.I)


def detect_conflicts(query: str, turns: tuple[SelectedTurn, ...], entries: tuple[SummaryEntry, ...]) -> tuple[ContextConflict, ...]:
    conflicts = []
    newer = query.strip()
    if _CORRECTION.search(newer) and turns:
        prior = next((t for t in reversed(turns) if t.role == "user"), None)
        if prior:
            conflicts.append(ContextConflict("current-user-correction", prior.content, newer, "newer_user_correction_applied"))
    if _CORRECTION.search(newer):
        latest_terms = terms(newer)
        for entry in entries:
            overlap = latest_terms & terms(entry.text)
            old_numbers = set(re.findall(r"\b\d+\b", entry.text))
            new_numbers = set(re.findall(r"\b\d+\b", newer))
            contradictory_number = bool(old_numbers and new_numbers and old_numbers.isdisjoint(new_numbers))
            if len(overlap) >= 2 or (overlap and contradictory_number):
                conflicts.append(ContextConflict(",".join(sorted(overlap)), entry.text,
                                               newer, "summary_entry_superseded"))
    return tuple(conflicts)
