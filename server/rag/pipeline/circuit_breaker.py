"""Stop calling a service that keeps failing, then try it again on its own.

closed     calls go through; `threshold` failures in a row open the breaker.
open       calls are refused at once for `cooldown` seconds.
half-open  one trial call goes through. Success closes the breaker, a failure
           opens it for another cooldown.

State is per process: each API process learns about an outage from its own calls.
The LLM providers and the rerankers have their own breakers, in
inference_router.py and planned_retrieval.py.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

logger = logging.getLogger(__name__)


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        *,
        threshold: int = 3,
        cooldown: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name
        self.threshold = max(1, threshold)
        self.cooldown = max(0.0, cooldown)
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = 0
        self._open_until: float | None = None
        self._trial_until: float | None = None

    @property
    def state(self) -> str:
        with self._lock:
            if self._open_until is None:
                return "closed"
            return "open" if self._clock() < self._open_until else "half-open"

    def allow(self) -> bool:
        """True when a call may go through. Report how it ended with success() or
        failure(). A trial whose caller never reports stops blocking others after
        one cooldown."""
        with self._lock:
            if self._open_until is None:
                return True
            now = self._clock()
            if now < self._open_until:
                return False
            if self._trial_until is not None and now < self._trial_until:
                return False
            self._trial_until = now + self.cooldown
            return True

    def success(self) -> None:
        with self._lock:
            recovered = self._open_until is not None
            self._failures = 0
            self._open_until = None
            self._trial_until = None
        if recovered:
            logger.warning("[breaker] %s is answering again.", self.name)

    def failure(self) -> None:
        with self._lock:
            self._failures += 1
            opens = self._open_until is not None or self._failures >= self.threshold
            if opens:
                self._open_until = self._clock() + self.cooldown
                self._trial_until = None
        if opens:
            logger.warning("[breaker] %s keeps failing. No calls for %.0f s.", self.name, self.cooldown)

    def reset(self) -> None:
        with self._lock:
            self._failures = 0
            self._open_until = None
            self._trial_until = None
