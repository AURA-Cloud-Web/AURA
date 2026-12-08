"""Shared answer sampling configuration for blocking and streaming generation."""
import math
import os


def answer_top_p() -> float:
    value = float(os.getenv("AURA_ANSWER_TOP_P", "0.15"))
    if not math.isfinite(value) or not 0 < value <= 1:
        raise ValueError("AURA_ANSWER_TOP_P must be in (0, 1]")
    return value
