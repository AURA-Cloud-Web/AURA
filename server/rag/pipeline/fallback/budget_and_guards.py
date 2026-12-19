"""Stage 16.9: Shared Budget Tracking, Atomic Concurrency Reservation, and Loop Guards."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .schemas import RecoveryAction, RecoveryBudgetView, RecoveryConfig, RecoveryInput


class RecoveryBudgetTracker:
    """Thread-safe shared view over request model-call, token, deadline, and transition budgets.

    Integrates with `pipeline.model_call_budget` when an active ContextVar budget exists,
    without creating an independent competing budget counter.
    """

    def __init__(
        self,
        initial_view: Optional[RecoveryBudgetView] = None,
        config: Optional[RecoveryConfig] = None,
    ) -> None:
        self._lock = threading.Lock()
        self._config = config or RecoveryConfig()
        self._view = initial_view or self._snapshot_from_live_context()
        self._start_monotonic = time.monotonic()
        self._initial_remaining_seconds = self._view.remaining_seconds

    def _snapshot_from_live_context(self) -> RecoveryBudgetView:
        try:
            from pipeline.model_call_budget import get_current_budget

            live = get_current_budget()
            if live is not None:
                return RecoveryBudgetView(
                    remaining_model_calls=max(0, live.remaining_calls()),
                    physical_attempts_used=getattr(live, "attempts", 0),
                    hard_attempt_limit=getattr(live, "hard_limit", 6),
                    remaining_tokens=16000,
                    remaining_seconds=max(0.0, live.remaining_seconds()),
                    recovery_transitions_used=0,
                    max_recovery_transitions=self._config.max_recovery_transitions_per_request,
                    client_connected=True,
                )
        except Exception:
            pass
        return RecoveryBudgetView(
            max_recovery_transitions=self._config.max_recovery_transitions_per_request
        )

    def current_view(self) -> RecoveryBudgetView:
        """Return a thread-safe snapshot with live elapsed-time deduction."""
        with self._lock:
            elapsed = time.monotonic() - self._start_monotonic
            rem_sec = max(0.0, self._initial_remaining_seconds - elapsed)
            return RecoveryBudgetView(
                remaining_model_calls=self._view.remaining_model_calls,
                physical_attempts_used=self._view.physical_attempts_used,
                hard_attempt_limit=self._view.hard_attempt_limit,
                remaining_tokens=self._view.remaining_tokens,
                remaining_seconds=rem_sec,
                recovery_transitions_used=self._view.recovery_transitions_used,
                max_recovery_transitions=self._view.max_recovery_transitions,
                client_connected=self._view.client_connected,
            )

    def reserve_transition(self, *, model_calls: int = 0) -> Tuple[bool, Optional[str]]:
        """Atomically reserve one recovery transition and optional model calls.

        Prevents race conditions when concurrent recovery paths request budget simultaneously.
        """
        with self._lock:
            if not self._view.client_connected:
                return False, "client_disconnected"

            elapsed = time.monotonic() - self._start_monotonic
            rem_sec = max(0.0, self._initial_remaining_seconds - elapsed)
            if rem_sec <= 0.0:
                return False, "deadline_exceeded"
            if model_calls > 0 and rem_sec < self._config.min_remaining_seconds_for_retry:
                return False, "deadline_insufficient"

            if self._view.recovery_transitions_used >= self._view.max_recovery_transitions:
                return False, "max_recovery_transitions_exceeded"

            if model_calls > 0:
                if self._view.remaining_model_calls < model_calls:
                    return False, "model_call_budget_exhausted"
                if self._view.physical_attempts_used + model_calls > self._view.hard_attempt_limit:
                    return False, "hard_attempt_limit_exhausted"
                self._view.remaining_model_calls -= model_calls
                self._view.physical_attempts_used += model_calls

            self._view.recovery_transitions_used += 1
            return True, None

    def mark_disconnected(self) -> None:
        with self._lock:
            self._view.client_connected = False


class LoopGuard:
    """Detects repeated recovery signatures, oscillation, and non-progressing transitions."""

    def __init__(
        self,
        prior_signatures: Optional[Sequence[str]] = None,
        *,
        max_identical_repetitions: int = 0,
    ) -> None:
        self._counts: Dict[str, int] = {}
        for sig in prior_signatures or ():
            self._counts[sig] = self._counts.get(sig, 0) + 1
        self._max_identical = max_identical_repetitions

    @staticmethod
    def compute_signature(
        recovery_input: RecoveryInput,
        action: RecoveryAction,
    ) -> str:
        """Compute stable semantic recovery signature (ignores timestamps and revision counters)."""
        canonical = {
            "failure_type": recovery_input.failure_event.failure_type.value,
            "stage": recovery_input.failure_event.stage,
            "strategy": action.strategy.value,
            "target_stage": action.target_stage,
            "target_requirements": sorted(action.target_requirement_ids),
            "degraded_mode": action.degraded_mode or "",
            "expansion_folders": sorted(action.expansion_folders),
            "selected_provider": action.selected_provider or "",
            "plan_digest": recovery_input.current_plan_digest,
        }
        encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()[:16]

    def check_and_record(self, signature: str) -> Tuple[bool, Optional[str]]:
        """Return (allowed, rejection_reason). Rejects identical repetitions > max_identical."""
        seen = self._counts.get(signature, 0)
        if seen > self._max_identical:
            return False, f"duplicate_recovery_signature:{signature}"
        self._counts[signature] = seen + 1
        return True, None

    @staticmethod
    def has_semantic_progress(
        before_state: Dict[str, Any],
        after_state: Dict[str, Any],
    ) -> bool:
        """Return True only when meaningful semantic state changed (ignoring revision/timestamp bumps)."""
        ignored_keys = frozenset(
            {"revision", "attempt", "attempt_index", "timestamp", "timestamp_utc", "retry_count"}
        )
        clean_before = {k: v for k, v in before_state.items() if k not in ignored_keys}
        clean_after = {k: v for k, v in after_state.items() if k not in ignored_keys}
        return clean_before != clean_after
