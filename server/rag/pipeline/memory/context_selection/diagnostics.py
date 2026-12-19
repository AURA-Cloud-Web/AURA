"""Small process-local aggregate counters for selection health."""
from __future__ import annotations

from collections import Counter
from threading import Lock

_lock = Lock()
_metrics = Counter()


def record(status: str, selected_turns: int, estimate: int, diagnostics: tuple[str, ...]) -> None:
    with _lock:
        _metrics["requests"] += 1
        _metrics[f"status:{status}"] += 1
        _metrics["selected_turns"] += selected_turns
        _metrics["estimated_tokens"] += estimate
        for item in diagnostics:
            _metrics[f"diagnostic:{item}"] += 1


def snapshot() -> dict[str, int]:
    with _lock:
        return dict(_metrics)
