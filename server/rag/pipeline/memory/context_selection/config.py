"""Tunable deterministic limits for Node 3."""
from __future__ import annotations

import os

DEMAND_CAPS = {
    "self_contained": 300,
    "local_follow_up": 900,
    "correction": 900,
    "long_range_reference": 1800,
    "ordinal_reference": 1800,
    "transformation": 3000,
    "uncertain": 900,
}
MAX_CLIENT_TURNS = 20
MAX_INTERNAL_TURNS = 200
MAX_TURN_CHARS = 20_000
MAX_SUMMARY_CHARS = 20_000
MAX_CONTEXT_TOKENS = 4_096
MIN_EXCERPT_TOKENS = 24
IDF_ADMISSION_THRESHOLD = 0.12
CHARS_PER_TOKEN = 4


def env_float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, ""))
        return value if value >= 0 else default
    except (TypeError, ValueError):
        return default


def demand_caps() -> dict[str, int]:
    out = dict(DEMAND_CAPS)
    for key in out:
        env_name = "AURA_NODE3_CAP_" + key.upper()
        try:
            value = int(os.getenv(env_name, ""))
            if value > 0:
                out[key] = value
        except (TypeError, ValueError):
            pass
    return out
