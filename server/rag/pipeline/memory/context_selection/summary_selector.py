"""Parse line summaries into independently addressable entries."""
from __future__ import annotations

import re
from .relevance_ranker import rank_candidates
from .schemas import SummaryEntry


def parse_summary(summary: str, *, trust: str = "untrusted_client_summary") -> tuple[SummaryEntry, ...]:
    entries = []
    section = ""
    for line in summary.splitlines():
        text = line.strip()
        if not text:
            continue
        if text.startswith("##"):
            section = text.lstrip("# ").strip()
            continue
        text = text.lstrip("-*• ")
        if text:
            entries.append(SummaryEntry(f"{section}: {text}" if section else text,
                                        len(entries), "client_summary", trust))
    if not entries and summary.strip():
        entries.append(SummaryEntry(summary.strip(), 0, "client_summary", trust))
    return tuple(entries)


def select_summary_entries(query: str, entries: tuple[SummaryEntry, ...], threshold: float) -> tuple[SummaryEntry, ...]:
    if not entries:
        return ()
    # Reuse the exact IDF score implementation while mapping summary entries to
    # the tiny content protocol used by the ranker.
    class _Candidate:
        def __init__(self, entry):
            self.content, self.entry = entry.text, entry
            self.turn_index = -entry.entry_index
    wrappers = tuple(_Candidate(e) for e in entries)
    ranked = rank_candidates(query, wrappers, threshold=threshold)
    selected = {candidate.entry.entry_index for _, candidate in ranked}
    return tuple(e for e in entries if e.entry_index in selected)
