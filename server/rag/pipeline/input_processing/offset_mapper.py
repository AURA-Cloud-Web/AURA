"""Translate normalized-view matches to original-query offsets."""
from .schemas import OffsetMap


def raw_span(offsets: OffsetMap, start: int, end: int, view: str = "model") -> tuple[int, int]:
    mapping = offsets.model_to_raw if view == "model" else offsets.match_to_raw
    ends = offsets.model_to_raw_end if view == "model" else offsets.match_to_raw_end
    if not mapping or end <= start:
        return 0, 0
    raw_start = mapping[min(max(start, 0), len(mapping) - 1)]
    raw_end = ends[min(max(end - 1, 0), len(ends) - 1)]
    return raw_start, raw_end
