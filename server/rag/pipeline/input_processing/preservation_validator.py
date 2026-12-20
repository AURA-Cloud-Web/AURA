"""Verify transformations are conservative and protected source evidence survives."""
from __future__ import annotations

import unicodedata
from .schemas import Span


def validate_preservation(raw: str, model_text: str, spans: tuple[Span, ...]) -> tuple[bool, tuple[str, ...]]:
    flags = []
    expected = unicodedata.normalize("NFC", raw.replace("\u200b", "").replace("\ufeff", ""))
    if model_text != expected:
        flags.append("unexpected_model_text_transformation")
    for span in spans:
        if raw[span.start:span.end] != span.text:
            # NFC may combine code points; offsets remain conservative to cluster starts.
            if unicodedata.normalize("NFC", raw[span.start:span.end]) != unicodedata.normalize("NFC", span.text):
                flags.append(f"protected_span_offset_mismatch:{span.kind}")
    return not flags, tuple(flags)
