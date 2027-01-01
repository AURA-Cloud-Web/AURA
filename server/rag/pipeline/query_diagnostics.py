"""Bounded, content-free request diagnostics shared with worker threads."""
import contextvars
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Lock

_current = contextvars.ContextVar("aura_query_diagnostics", default=None)

WORKED = {"completed", "truncated", "stream_opened"}


class QueryDiagnostics:
    def __init__(self) -> None:
        self._lock = Lock()
        self._attempts = []
        self._open_calls = 0
        self._answer_provider = None
        self._degraded = []
        self._last_limit = None
        self._searches = []

    def dispatched(self) -> None:
        with self._lock:
            self._open_calls += 1

    def model_was_used(self) -> bool:
        """True once a provider has done work for this question, or is doing it now."""
        with self._lock:
            return self._open_calls > 0 or any(item["outcome"] in WORKED for item in self._attempts)

    def attempt(self, provider: str, model: str, tier: str, outcome: str) -> None:
        with self._lock:
            self._open_calls = max(0, self._open_calls - 1)
            if len(self._attempts) < 64:
                self._attempts.append({"provider": provider[:32], "model": model[:128],
                                       "tier": tier, "outcome": outcome})

    def degrade(self, reason: str) -> None:
        with self._lock:
            if reason not in self._degraded and len(self._degraded) < 64:
                self._degraded.append(reason[:128])

    def answer_dispatch(self, provider: str) -> None:
        with self._lock:
            if provider in ("gemini", "groq"):
                self._answer_provider = provider if self._answer_provider in (None, provider) else "mixed"

    def answer_provider(self):
        with self._lock:
            return self._answer_provider or (None if self._attempts else "local")

    def search(self, counts):
        with self._lock:
            if len(self._searches) < 12:
                self._searches.append(_safe_counts(counts))

    def snapshot(self) -> dict:
        with self._lock:
            result = {"attempts": [dict(item) for item in self._attempts],
                      "degraded": list(self._degraded)}
            if self._searches:
                result["searches"] = [dict(row) for row in self._searches]
            if self._answer_provider:
                result["answer_provider"] = self._answer_provider
            return result

    def note_limit(self, detail: object) -> None:
        if detail is None:
            return
        with self._lock:
            # Prefer a richer provider-attributed detail from InferenceRouter
            # over a provider-less outer wrapper caught later.
            if self._last_limit is not None and getattr(self._last_limit, "provider", "") and not getattr(detail, "provider", ""):
                return
            self._last_limit = detail

    def last_limit(self) -> object:
        with self._lock:
            return self._last_limit


@contextmanager
def collect_diagnostics(collector: QueryDiagnostics | None) -> Iterator[QueryDiagnostics | None]:
    token = _current.set(collector)
    try:
        yield collector
    finally:
        _current.reset(token)


def diagnostics_context(context: contextvars.Context) -> None:
    context.run(_current.set, _current.get())


def count_event(event: str, detail: str, amount: int = 1) -> None:
    """Count something worth watching. Pass fixed codes only, never user text."""
    try:
        from api.metrics import ANSWER_EVENTS
        ANSWER_EVENTS.labels(event, detail).inc(amount)
    except Exception:
        pass


def record_degraded(reason: str) -> None:
    count_event("degraded", reason)
    collector = _current.get()
    if collector is not None:
        try:
            collector.degrade(reason)
        except Exception:
            pass


def record_dispatch() -> None:
    collector = _current.get()
    if collector is not None:
        collector.dispatched()


def record_attempt(provider: str, model: str, tier: str, outcome: str) -> None:
    collector = _current.get()
    if collector is not None:
        try:
            collector.attempt(provider, model, tier, outcome)
        except Exception:
            pass


def record_answer_dispatch(provider: str) -> None:
    collector = _current.get()
    if collector is not None:
        collector.answer_dispatch(provider)


def record_limit(detail: object) -> None:
    if detail is None:
        return
    collector = _current.get()
    if collector is not None:
        try:
            collector.note_limit(detail)
        except Exception:
            pass


def _safe_counts(row):
    keys = ("lexical", "dense", "original", "fused", "ranked", "word_misses",
            "low_scores", "unscored", "selected", "rewritten", "recovered", "roster", "failed")
    return {k: min(10000, max(0, row[k])) for k in keys if type(row.get(k)) is int}


def record_search(**counts):
    collector = _current.get()
    if collector is not None:
        collector.search(counts)


def safe_diagnostics(value: object) -> dict:
    """Copy only the schema we own before an asynchronous database write."""
    if not isinstance(value, dict):
        return {"attempts": [], "degraded": []}
    attempts = value.get("attempts")
    degraded = value.get("degraded")
    attempts = attempts if isinstance(attempts, list) else []
    degraded = degraded if isinstance(degraded, list) else []
    searches = value.get("searches")
    searches = [_safe_counts(row) for row in searches[:12] if isinstance(row, dict)] if isinstance(searches, list) else []
    answer = value.get("answer_provider")
    return {**({"answer_provider": answer} if answer in ("groq", "gemini", "mixed", "local") else {}),
            "attempts": [{key: str(item.get(key, ""))[:128]
                          for key in ("provider", "model", "tier", "outcome")}
                         for item in attempts[:64] if isinstance(item, dict)],
            "degraded": [str(reason)[:128] for reason in degraded[:64]],
            **({"searches": searches} if searches else {}),
            "cache_hit": bool(value.get("cache_hit", False))}
