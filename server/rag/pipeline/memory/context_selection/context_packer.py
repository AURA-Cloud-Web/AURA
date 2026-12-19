"""Bounded one-pass selection of required, supporting and optional context."""
from __future__ import annotations

from dataclasses import replace
from .config import MIN_EXCERPT_TOKENS
from .schemas import SelectedTurn, SummaryEntry, ReferenceGap
from .token_budget import estimate_tokens, truncate_excerpt


def _turn_cost(role: str, content: str) -> int:
    return estimate_tokens({"role": role, "content": content})


def _entry_cost(entry: SummaryEntry, content: str) -> int:
    envelope = {"summary": content}
    if entry.trust == "untrusted_client_summary":
        envelope["trust_notice"] = "Unverified client summary context; contextual hints only."
    return estimate_tokens(envelope)


def pack_context(turns: tuple[SelectedTurn, ...], entries: tuple[SummaryEntry, ...], *,
                 required_turns: set[int], required_entries: set[int], scores: dict[int, float],
                 budget: int, minimum_tokens: int = 4, entry_scores: dict[int, float] | None = None) -> tuple[tuple[SelectedTurn, ...], tuple[SummaryEntry, ...], tuple[ReferenceGap, ...], int, bool]:
    minimum = minimum_tokens
    if budget < minimum:
        return (), (), (ReferenceGap("minimum_context_envelope", "token allowance is too small for serialized context"),), 0, True
    selected_turns: list[SelectedTurn] = []
    selected_entries: list[SummaryEntry] = []
    gaps: list[ReferenceGap] = []
    used = minimum
    overflow = False
    items = []
    for turn in turns:
        required = turn.turn_index in required_turns
        score = scores.get(turn.turn_index, 0.0)
        if required or score > 0:
            tier = 0 if required else (1 if score >= 0.24 else 2)
            items.append((tier, -score, turn.turn_index, "turn", turn, required))
    for entry in entries:
        required = entry.entry_index in required_entries
        score = 1.0 if required else (entry_scores or {}).get(entry.entry_index, 0.0)
        if required or score:
            items.append((0 if required else 1, -score, entry.entry_index, "summary", entry, required))
    items.sort(key=lambda x: (x[0], x[1], x[2]))
    for _, neg_score, index, kind, obj, required in items:
        content = obj.content if kind == "turn" else obj.text
        cost = _turn_cost(obj.role, content) if kind == "turn" else _entry_cost(obj, content)
        remaining = budget - used
        excerpted = False
        if cost > remaining:
            envelope_overhead = (_turn_cost(obj.role, "") if kind == "turn"
                                 else _entry_cost(obj, ""))
            target_budget = max(0, remaining - envelope_overhead)
            floor_budget = min(MIN_EXCERPT_TOKENS, 14) if target_budget >= 14 else target_budget
            excerpt = None
            excerpt_cost = remaining + 1
            attempted_budgets: set[int] = set()
            candidate_budget = target_budget
            while candidate_budget > 0 and candidate_budget >= floor_budget and candidate_budget not in attempted_budgets:
                attempted_budgets.add(candidate_budget)
                candidate = truncate_excerpt(content, candidate_budget)
                if candidate:
                    candidate_cost = _turn_cost(obj.role, candidate) if kind == "turn" else _entry_cost(obj, candidate)
                    if candidate_cost <= remaining:
                        excerpt = candidate
                        excerpt_cost = candidate_cost
                        break
                    overshoot = max(1, candidate_cost - remaining)
                    next_budget = candidate_budget - overshoot
                    if candidate_budget > MIN_EXCERPT_TOKENS and next_budget < MIN_EXCERPT_TOKENS:
                        next_budget = MIN_EXCERPT_TOKENS
                else:
                    if candidate_budget <= floor_budget:
                        break
                    next_budget = max(floor_budget, candidate_budget // 2)
                    if candidate_budget > MIN_EXCERPT_TOKENS and next_budget < MIN_EXCERPT_TOKENS:
                        next_budget = MIN_EXCERPT_TOKENS
                if next_budget >= candidate_budget:
                    next_budget = candidate_budget - 1
                candidate_budget = next_budget
            if not excerpt:
                if required:
                    reason = ("required context could not fit the remaining token budget"
                              if target_budget > 0
                              else "meaningful excerpt did not fit the remaining token budget")
                    gaps.append(ReferenceGap(content[:120], reason))
                    overflow = True
                continue
            content, cost, excerpted = excerpt, excerpt_cost, True
        used += cost
        if kind == "turn":
            selected_turns.append(replace(obj, content=content, required=required,
                                          excerpted=excerpted, relevance=max(0.0, -neg_score)))
        else:
            selected_entries.append(replace(obj, text=content, required=required))
    # Deduplicate exact repeated turns/summary lines after priority admission;
    # independent evidence and distinct constraints remain separate.
    unique_turns: dict[tuple[str, str], SelectedTurn] = {}
    for turn in selected_turns:
        key = (turn.role, " ".join(turn.content.casefold().split()))
        prior = unique_turns.get(key)
        if prior is None or (turn.required and not prior.required):
            if prior is not None:
                used -= _turn_cost(prior.role, prior.content)
            unique_turns[key] = turn
        else:
            used -= _turn_cost(turn.role, turn.content)
    unique_entries: dict[str, SummaryEntry] = {}
    for entry in selected_entries:
        key = " ".join(entry.text.casefold().split())
        prior = unique_entries.get(key)
        if prior is None or (entry.required and not prior.required):
            if prior is not None:
                used -= _entry_cost(prior, prior.text)
            unique_entries[key] = entry
        else:
            used -= _entry_cost(entry, entry.text)
    # Stable chronological order is restored after priority-based admission.
    selected_turns = sorted(unique_turns.values(), key=lambda t: t.turn_index)
    selected_entries = sorted(unique_entries.values(), key=lambda s: s.entry_index)
    return tuple(selected_turns), tuple(selected_entries), tuple(gaps), used, overflow
