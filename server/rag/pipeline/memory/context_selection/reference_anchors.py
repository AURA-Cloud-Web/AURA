"""Find structural antecedents without inventing or cross-thread substitution."""
from __future__ import annotations

import re

from pipeline.retrieval.programme_match import programme_spans

from .relevance_ranker import rank_candidates
from .demand_estimator import NON_ENGLISH_REFERENCE, _EXPLICIT_LOCAL_REFERENCE
from .schemas import (
    ContextDemand,
    ReferenceAnchor,
    ReferenceGap,
    SelectedTurn,
    SummaryEntry,
)

_ORDINAL = re.compile(r"\b(first|second|third|fourth|last|former|latter|\d+(?:st|nd|rd|th))\b", re.IGNORECASE)
_CORRECTION = re.compile(r"\b(?:actually|instead|correction|i meant|change that|no,? make|replace that)\b", re.IGNORECASE)
_TRANSFORM = re.compile(r"\b(?:make (?:it|that|your answer) (?:shorter|longer|clearer|simpler|more concise)|rewrite|shorten|expand|translate|turn that into|format that|same answer|previous answer)\b", re.IGNORECASE)
_PRONOUN = re.compile(
    r"(?:(?<![\w-])(?-i:it|It)(?![\w-])|\b(?:that|this|they|them|he|she|those|these|same|what about|the other one)\b)",
    re.IGNORECASE,
)
_LOCAL_CUE = re.compile(
    r"(?:(?<![\w-])(?-i:it|It)(?![\w-])|\b(?:its|that|this|they|them|he|him|she|her|those|these|same|what about|and what|again|continue|the other one|more about)\b)",
    re.IGNORECASE,
)


def _mask_programme_spans(text: str) -> str:
    spans = programme_spans(text)
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    return "".join(chars)
_LIST_ITEM = re.compile(r"(?:^|\n|:\s*)\s*(?:[-*•]|\d+[.)])\s+", re.MULTILINE)
_ORDINAL_INDEX = {"first": 1, "second": 2, "third": 3, "fourth": 4}


def find_anchors(query: str, demand: ContextDemand, turns: tuple[SelectedTurn, ...],
                 summaries: tuple[SummaryEntry, ...], withheld_indices: set[int]) -> tuple[tuple[ReferenceAnchor, ...], tuple[ReferenceGap, ...], set[int], set[int]]:
    anchors: list[ReferenceAnchor] = []
    gaps: list[ReferenceGap] = []
    required_turns: set[int] = set()
    required_summaries: set[int] = set()
    ordinal = _ORDINAL.search(query)
    has_correction = bool(_CORRECTION.search(query))
    has_transform = bool(_TRANSFORM.search(query))
    masked_query = _mask_programme_spans(query)
    has_non_english_ref = bool(
        NON_ENGLISH_REFERENCE.search(masked_query)
        or _EXPLICIT_LOCAL_REFERENCE.search(masked_query)
    )
    has_pronoun = bool(_PRONOUN.search(masked_query) or has_non_english_ref)
    has_local_cue = bool(_LOCAL_CUE.search(masked_query) or has_non_english_ref)
    if demand == ContextDemand.SELF_CONTAINED:
        return (), (), required_turns, required_summaries
    candidates = list(turns)
    if ordinal:
        list_turns = [t for t in candidates if _LIST_ITEM.search(t.content)]
        if list_turns:
            selected = list_turns[-1]
            requested_position = _ORDINAL_INDEX.get(ordinal.group(0).casefold())
            item_count = len(_LIST_ITEM.findall(selected.content))
            if requested_position is not None and requested_position > item_count:
                gaps.append(ReferenceGap(ordinal.group(0), f"ordered list has only {item_count} items"))
                anchors.append(ReferenceAnchor("ordinal", ordinal.group(0), status="missing"))
                return tuple(anchors), tuple(gaps), required_turns, required_summaries
            position = next(i for i, turn in enumerate(candidates) if turn.turn_index == selected.turn_index)
            left = position
            while left > 0 and candidates[left].role != "user":
                left -= 1
            right = position + 1
            while right < len(candidates) and candidates[right].role != "user":
                right += 1
            exchange = list(candidates[left:right]) if left < len(candidates) and candidates[left].role == "user" else [selected]
            required_turns.update(turn.turn_index for turn in exchange)
            anchor = ReferenceAnchor("ordinal", ordinal.group(0), tuple(turn.turn_index for turn in exchange), status="resolved")
            anchors.append(anchor)
            return tuple(anchors), (), required_turns, required_summaries
        relevant_entries = [s for s in summaries if _LIST_ITEM.search(s.text)]
        if relevant_entries:
            selected = relevant_entries[-1]
            required_summaries.add(selected.entry_index)
            anchors.append(ReferenceAnchor("ordinal", ordinal.group(0), (), (selected.entry_index,), "resolved"))
            return tuple(anchors), (), required_turns, required_summaries
        if withheld_indices:
            gaps.append(ReferenceGap(ordinal.group(0), "possible list antecedent is in withheld history"))
            anchors.append(ReferenceAnchor("ordinal", ordinal.group(0), status="withheld"))
        else:
            gaps.append(ReferenceGap(ordinal.group(0), "no permitted ordered-list antecedent found"))
            anchors.append(ReferenceAnchor("ordinal", ordinal.group(0), status="missing"))
        return tuple(anchors), tuple(gaps), required_turns, required_summaries
    if has_correction:
        prior_users = [t for t in candidates if t.role == "user"]
        if prior_users:
            selected = prior_users[-1]
            required_turns.add(selected.turn_index)
            anchors.append(ReferenceAnchor("correction_chain", "previous user statement", (selected.turn_index,)))
        elif summaries:
            selected = summaries[-1]
            required_summaries.add(selected.entry_index)
            anchors.append(ReferenceAnchor("correction_chain", "previous statement", (), (selected.entry_index,)))
        else:
            gaps.append(ReferenceGap("correction target", "no prior statement is available"))
            anchors.append(ReferenceAnchor("correction_chain", "previous statement", status="missing"))
    elif has_transform:
        prior_assistant = [t for t in candidates if t.role == "assistant"]
        if prior_assistant:
            selected = prior_assistant[-1]
            required_turns.add(selected.turn_index)
            anchors.append(ReferenceAnchor("previous_answer", "prior assistant answer", (selected.turn_index,)))
        elif summaries:
            selected = summaries[-1]
            required_summaries.add(selected.entry_index)
            anchors.append(ReferenceAnchor("previous_answer", "prior answer", (), (selected.entry_index,)))
        else:
            gaps.append(ReferenceGap("previous answer", "no eligible prior answer is available"))
            anchors.append(ReferenceAnchor("previous_answer", "prior assistant answer", status="missing"))
    elif demand == ContextDemand.LONG_RANGE_REFERENCE:
        ranked = rank_candidates(query, turns, threshold=0.08)
        if ranked:
            candidate = ranked[0][1]
            position = next(i for i, t in enumerate(turns) if t.turn_index == candidate.turn_index)
            left = position
            while left > 0 and turns[left].role != "user":
                left -= 1
            right = position + 1
            while right < len(turns) and turns[right].role != "user":
                right += 1
            selected = list(turns[left:right]) if left < len(turns) and turns[left].role == "user" else [candidate]
            required_turns.update(t.turn_index for t in selected)
            anchors.append(ReferenceAnchor("long_range_reference", query, tuple(t.turn_index for t in selected)))
        else:
            relevant = [s for s in summaries if rank_candidates(query, (type("SummaryCandidate", (), {"content": s.text, "turn_index": s.entry_index})(),), threshold=0.08)]
            if relevant:
                chosen = relevant[-1]
                required_summaries.add(chosen.entry_index)
                anchors.append(ReferenceAnchor("long_range_summary", query, (), (chosen.entry_index,)))
            else:
                gaps.append(ReferenceGap(query, "no relevant older same-thread antecedent found"))
                anchors.append(ReferenceAnchor("long_range_reference", query, status="missing"))
    elif has_pronoun or (demand == ContextDemand.LOCAL_FOLLOW_UP and has_local_cue):
        latest_eligible = max((t.turn_index for t in candidates), default=-1)
        if withheld_indices and max(withheld_indices) > latest_eligible:
            gaps.append(ReferenceGap(query, "immediate antecedent is in withheld history"))
            anchors.append(ReferenceAnchor("local_reference", query, status="withheld"))
            return tuple(anchors), tuple(gaps), required_turns, required_summaries
        if candidates:
            # The latest complete exchange is required for local references;
            # long-range lexical ranking may subsequently add a specific older one.
            last_user = max((t.turn_index for t in candidates if t.role == "user"), default=-1)
            group = [t for t in candidates if t.turn_index == last_user or
                     (last_user >= 0 and t.role == "assistant" and t.turn_index > last_user)]
            if not group:
                group = candidates[-2:]
            # A follow-up to another pronoun can require the preceding named
            # exchange. Never cross a withheld turn or a change of subject.
            if (re.search(r"\b(?:her|his|him|she|he)\b", query, re.IGNORECASE)
                    and re.search(r"\b(?:her|his|him|she|he)\b", group[0].content, re.IGNORECASE)
                    and not any(re.search(r"\b(?:Dr|Prof)\.?\s+[A-Z]", t.content) for t in group)):
                prior = [t for t in candidates if t.turn_index < last_user and t.role == "user"]
                if (prior and prior[-1].turn_index > max(withheld_indices, default=-1)
                        and re.search(r"\b(?:Dr|Prof)\.?\s+[A-Z]", prior[-1].content)):
                    group.insert(0, prior[-1])
            required_turns.update(t.turn_index for t in group)
            anchors.append(ReferenceAnchor("local_reference", query, tuple(t.turn_index for t in group)))
        elif summaries:
            selected = summaries[-1]
            required_summaries.add(selected.entry_index)
            anchors.append(ReferenceAnchor("summary_reference", query, (), (selected.entry_index,)))
        else:
            reason = "history is withheld or invalid" if withheld_indices else "no prior context is available"
            gaps.append(ReferenceGap(query, reason))
            anchors.append(ReferenceAnchor("local_reference", query, status="withheld" if withheld_indices else "missing"))
    return tuple(anchors), tuple(gaps), required_turns, required_summaries
