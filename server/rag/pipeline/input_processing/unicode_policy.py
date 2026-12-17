"""Conservative Unicode policy and independent text views with source offsets."""
from __future__ import annotations

import unicodedata
from .schemas import InputValidationError, OffsetMap

_BIDI_CONTROLS = {chr(i) for i in (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F, 0x061C)}
_REMOVABLE = {"\u200b", "\ufeff"}


def _clusters(text: str):
    start = 0
    for i, ch in enumerate(text):
        if i > start and unicodedata.combining(ch) == 0:
            yield start, i
            start = i
    if text:
        yield start, len(text)


def build_text_views(raw: str) -> tuple[str, str, OffsetMap, tuple[str, ...], frozenset[str]]:
    if any(ch in _BIDI_CONTROLS for ch in raw):
        raise InputValidationError("query contains a bidirectional control character")
    pieces, offsets, ends, log = [], [], [], []
    for start, end in _clusters(raw):
        cluster = raw[start:end]
        if any(unicodedata.category(c) == "Cc" and c not in "\n\r\t" for c in cluster):
            raise InputValidationError("query contains a disallowed control character")
        if all(ch in _REMOVABLE for ch in cluster):
            log.append(f"removed_default_ignorable_at_{start}")
            continue
        normalized = unicodedata.normalize("NFC", cluster)
        if normalized != cluster:
            log.append(f"NFC_at_{start}")
        pieces.append(normalized)
        offsets.extend([start] * len(normalized))
        ends.extend([end] * len(normalized))
    model_text = "".join(pieces)
    # Detection-only view: compatibility/case folding and whitespace collapse.
    match_chars, match_offsets, match_ends = [], [], []
    for ch, raw_start, raw_end in zip(model_text, offsets, ends):
        folded = unicodedata.normalize("NFKC", ch).casefold()
        for out_ch in folded:
            if out_ch.isspace():
                if not match_chars or match_chars[-1] == " ":
                    continue
                match_chars.append(" ")
                match_offsets.append(raw_start)
                match_ends.append(raw_end)
            else:
                match_chars.append(out_ch)
                match_offsets.append(raw_start)
                match_ends.append(raw_end)
    while match_chars and match_chars[-1] == " ":
        match_chars.pop(); match_offsets.pop(); match_ends.pop()
    if match_chars and match_chars[0] == " ":
        match_chars.pop(0); match_offsets.pop(0); match_ends.pop(0)
    scripts = frozenset(
        unicodedata.name(ch, "").split(" ")[0]
        for ch in raw if ch.isalpha() and unicodedata.name(ch, "")
    )
    return model_text, "".join(match_chars), OffsetMap(tuple(offsets), tuple(ends), tuple(match_offsets), tuple(match_ends)), tuple(log), scripts
