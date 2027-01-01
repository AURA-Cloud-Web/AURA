"""Correct misspelled words against the corpus vocabulary before routing.

The deterministic checks match exact words: the academic calendar plan, the
public or personal routing, the lexical search and the title hints. A
question such as "acadmic calender" misses every one of them. It then depends
on model planning alone, which may guess a year that is not in the question or
fail when the provider is rate limited. Correcting the words once, at the start
of the turn, lets every later stage read the same corrected question.

A word is changed only when all of the following hold:

* it is not a corpus word, so names, codes and terms in the documents stay;
* it has at least six letters, is not an acronym, and is not a capitalised
  word inside a sentence (usually a name);
* one common corpus word with the same first letter is a single edit away
  (insertion, deletion, substitution or transposition of adjacent letters),
  or a clearly more common one when several are.

A short list covers frequent misspellings that are two edits away.
"""

from __future__ import annotations

import logging
import math
import re
import threading
from collections import defaultdict
from typing import Mapping, Optional

from rapidfuzz.distance import DamerauLevenshtein

logger = logging.getLogger(__name__)

MIN_LENGTH = 6
# A target must occur in at least this many passages, so a rare spelling or a
# typo inside the corpus is never offered as a correction.
MIN_DOCUMENT_FREQUENCY = 5
# When several words are one edit away, the most common one is used only if
# it occurs in at least this many times as many passages as the next.
_DOMINANCE = math.log(3)

# Frequent misspellings two edits from the intended word.
KNOWN_MISSPELLINGS: Mapping[str, str] = {
    "acedamic": "academic",
    "accedemic": "academic",
    "calander": "calendar",
    "celender": "calendar",
    "kalender": "calendar",
    "schedual": "schedule",
    "shedual": "schedule",
    "sheduel": "schedule",
    "scheduel": "schedule",
    "examinaton": "examination",
    "registeration": "registration",
    "regestration": "registration",
    "scolarship": "scholarship",
    "scholorship": "scholarship",
    "attandance": "attendance",
    "attendence": "attendance",
}

# Real words missing from the corpus that sit one edit from a corpus word.
_REAL_WORDS = frozenset({"faulty", "curses", "cursed"})

_TOKEN = re.compile(r"(?<![\w@./:#\\-])[A-Za-z]+(?![\w@/:#\\-]|\.[A-Za-z])")
_SENTENCE_END = re.compile(r"(?:^|[.!?]\s*)$")


class _Index:
    """Common corpus words grouped by first letter and length."""

    def __init__(self, idf: Mapping[str, float], corpus_size: int):
        self.known = frozenset(word for word in idf if isinstance(word, str))
        n = MIN_DOCUMENT_FREQUENCY
        ceiling = math.log(max(corpus_size - n + 0.5, 1.0)) - math.log(n + 0.5)
        self.idf: dict[str, float] = {}
        self.groups: dict[tuple[str, int], list[str]] = defaultdict(list)
        for word, value in idf.items():
            if (
                isinstance(word, str)
                and len(word) >= MIN_LENGTH - 1
                and word.isalpha()
                and word.isascii()
                and word.islower()
                and value <= ceiling
            ):
                self.idf[word] = value
                self.groups[(word[0], len(word))].append(word)

    def correction(self, word: str) -> Optional[str]:
        candidates = [
            target
            for size in (len(word) - 1, len(word), len(word) + 1)
            for target in self.groups.get((word[0], size), ())
            if DamerauLevenshtein.distance(word, target, score_cutoff=1) == 1
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda target: self.idf[target])
        if len(candidates) > 1 and self.idf[candidates[1]] - self.idf[candidates[0]] < _DOMINANCE:
            return None
        return candidates[0]


_cache_lock = threading.Lock()
_cache: dict[int, tuple[Mapping[str, float], _Index]] = {}


def _index_for(idf: Optional[Mapping[str, float]], corpus_size: int) -> Optional[_Index]:
    if not idf:
        return None
    with _cache_lock:
        cached = _cache.get(id(idf))
        if cached is not None and cached[0] is idf:
            return cached[1]
        index = _Index(idf, corpus_size)
        _cache.clear()
        _cache[id(idf)] = (idf, index)
        return index


def _protected_words() -> frozenset[str]:
    try:
        from pipeline.retrieval import hinglish_search
    except Exception:
        return frozenset()
    words = set(getattr(hinglish_search, "_MARKERS", ()))
    for group in (getattr(hinglish_search, "_WORDS", {}), getattr(hinglish_search, "_QUESTION_WORDS", {})):
        words.update(group)
    return frozenset(word.lower() for word in words if isinstance(word, str))


_PROTECTED: Optional[frozenset[str]] = None


def _function_words() -> frozenset[str]:
    # BM25 drops these before it counts words, so the index cannot vouch for them.
    from pipeline.retrieval.bm25_retriever import BM25Retriever
    return frozenset(BM25Retriever.STOPWORDS)


def _inflected(word: str, known) -> bool:
    """"lunches" is a form of the known word "lunch", not a slip for "launches"."""
    return any(word.endswith(end) and len(word) - len(end) >= 4 and word[:-len(end)] in known
               for end in ("es", "ing", "ed"))


def _match_case(original: str, replacement: str) -> str:
    if original.isupper():
        return replacement.upper()
    if original[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement


def correct_spelling(
    text: str,
    idf: Optional[Mapping[str, float]] = None,
    corpus_size: int = 0,
) -> str:
    """Return ``text`` with misspelled words replaced by corpus words.

    ``idf`` maps each corpus word to its BM25 inverse document frequency and
    ``corpus_size`` is the number of passages. Without them only the known
    misspellings are corrected.
    """
    global _PROTECTED
    if not text or not isinstance(text, str):
        return text
    if _PROTECTED is None:
        _PROTECTED = _protected_words()
    index = _index_for(idf, corpus_size)
    changes: list[tuple[str, str]] = []
    # In "Acadmic Calender" every word is capitalised, so capitals mark no name.
    title_case = all(word[0].isupper() for word in re.findall(r"[A-Za-z]{3,}", text))

    def replace(match: re.Match) -> str:
        word = match.group(0)
        lower = word.lower()
        known = KNOWN_MISSPELLINGS.get(lower)
        if known is not None:
            changes.append((word, known))
            return _match_case(word, known)
        if index is None or len(word) < MIN_LENGTH or not word.isascii():
            return word
        if (word.isupper() or lower in index.known or lower in _PROTECTED or lower in _REAL_WORDS
                or lower in _function_words() or _inflected(lower, index.known)):
            return word
        if word[0].isupper() and not title_case and not _SENTENCE_END.search(text[:match.start()]):
            # A capitalised word inside a sentence is usually a name.
            return word
        target = index.correction(lower)
        if target is None:
            return word
        changes.append((word, target))
        return _match_case(word, target)

    corrected = _TOKEN.sub(replace, text)
    if changes:
        from pipeline.query_diagnostics import count_event
        count_event("spelling", "corrected", len(changes))
        logger.info("spelling corrections: %s", ", ".join(f"{a}->{b}" for a, b in changes))
    return corrected


def corpus_vocabulary(pipeline) -> tuple[Optional[Mapping[str, float]], int]:
    """Return the BM25 idf map and passage count of a retrieval pipeline."""
    lexical = getattr(getattr(pipeline, "retriever", None), "bm25", None)
    okapi = getattr(lexical, "bm25", None)
    idf = getattr(okapi, "idf", None)
    if not isinstance(idf, Mapping) or not idf:
        return None, 0
    size = getattr(okapi, "corpus_size", None) or len(getattr(lexical, "chunks", ()) or ())
    return idf, int(size or 0)
