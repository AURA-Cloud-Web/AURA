"""Stage 11.7b: Isolated Stateful PendingClarificationStore with TTL, CAS Versioning, and Replay Guards.

Security & Isolation Invariants:
- Strictly isolated namespace (`aura:node11:clarification:...`), NEVER shared with
  calendar/timetable `gcal_agent_tasks` or confirmation stores.
- Every read, write, transition, and deletion requires `(user_id, thread_id)`.
  Cross-user and cross-thread access is structurally impossible.
- Optimistic concurrency control via `state_version` (CAS).
- Replay protection: terminal states (`RESOLVED`, `CANCELLED`, `SUPERSEDED`,
  `EXPIRED`, `INVALIDATED`, `COMPLETED`) cannot be re-resolved.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from .schemas import (
    ClarificationRequest,
    ClarificationStatus,
    PendingClarification,
)

logger = logging.getLogger(__name__)

_NAMESPACE_PREFIX = "aura:node11:clarification"
_TERMINAL_STATUSES = frozenset({
    ClarificationStatus.RESOLVED,
    ClarificationStatus.CANCELLED,
    ClarificationStatus.SUPERSEDED,
    ClarificationStatus.EXPIRED,
    ClarificationStatus.INVALIDATED,
    ClarificationStatus.COMPLETED,
})


class ClarificationStoreError(Exception):
    pass


class ClarificationVersionConflictError(ClarificationStoreError):
    pass


class ClarificationReplayError(ClarificationStoreError):
    pass


class PendingClarificationStore:
    """Thread-safe in-memory store with optional Redis persistence backend."""

    def __init__(
        self,
        *,
        redis_client: Any = None,
        clock: Callable[[], float] | None = None,
    ):
        self._lock = threading.RLock()
        self._by_scope: dict[tuple[str, str], PendingClarification] = {}
        self._by_id: dict[str, tuple[str, str]] = {}
        self._redis = redis_client
        self._clock = clock or time.time

    @staticmethod
    def _redis_key(user_id: str, thread_id: str) -> str:
        return f"{_NAMESPACE_PREFIX}:{user_id}:{thread_id}"

    def _now(self) -> float:
        return float(self._clock())

    def _persist_redis(self, record: PendingClarification) -> None:
        if self._redis is None:
            return
        try:
            ttl = max(1, int(record.expires_at_epoch - self._now()))
            self._redis.setex(
                self._redis_key(record.user_id, record.thread_id),
                ttl,
                record.model_dump_json(),
            )
        except Exception as exc:
            logger.warning("Node11 Redis persist failed (in-memory preserved): %s", exc)

    def _load_redis(self, user_id: str, thread_id: str) -> PendingClarification | None:
        if self._redis is None:
            return None
        try:
            raw = self._redis.get(self._redis_key(user_id, thread_id))
            if not raw:
                return None
            text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
            return PendingClarification.model_validate_json(text)
        except Exception as exc:
            logger.warning("Node11 Redis load failed: %s", exc)
            return None

    def create(
        self,
        *,
        user_id: str,
        thread_id: str,
        request_id: str,
        original_query: str,
        clarification_request: ClarificationRequest,
        allowed_roles: tuple[str, ...],
        effective_role: str,
        understanding_snapshot: dict[str, Any] | None = None,
        ttl_seconds: int = 900,
    ) -> PendingClarification:
        """Persist a new PENDING clarification for `(user_id, thread_id)`.

        Any existing PENDING clarification in the same `(user_id, thread_id)` scope
        is atomically marked SUPERSEDED.
        """
        uid = str(user_id or "").strip()
        tid = str(thread_id or "").strip()
        if not uid or not tid:
            raise ValueError("PendingClarification requires non-empty user_id and thread_id.")

        now = self._now()
        with self._lock:
            existing = self._by_scope.get((uid, tid))
            if existing is not None and existing.status == ClarificationStatus.PENDING:
                superseded = existing.model_copy(
                    update={
                        "status": ClarificationStatus.SUPERSEDED,
                        "state_version": existing.state_version + 1,
                        "updated_at_epoch": now,
                        "resolution_note": "superseded_by_new_clarification",
                    }
                )
                self._by_scope[(uid, tid)] = superseded

            rec = PendingClarification(
                clarification_id=clarification_request.clarification_id,
                user_id=uid,
                thread_id=tid,
                request_id=request_id,
                original_query=original_query,
                status=ClarificationStatus.PENDING,
                state_version=1,
                attempt_count=clarification_request.attempt_number,
                max_attempts=clarification_request.max_attempts,
                allowed_roles_snapshot=tuple(sorted(set(allowed_roles or ("public",)))),
                effective_role_snapshot=effective_role or "public",
                ambiguity_ids=clarification_request.ambiguity_ids,
                clarification_request=clarification_request,
                understanding_snapshot=dict(understanding_snapshot or {}),
                created_at_epoch=now,
                expires_at_epoch=now + max(30, int(ttl_seconds)),
                updated_at_epoch=now,
            )
            self._by_scope[(uid, tid)] = rec
            self._by_id[rec.clarification_id] = (uid, tid)
            self._persist_redis(rec)
            return rec

    def get_active(
        self,
        user_id: str,
        thread_id: str,
        *,
        include_terminal: bool = False,
    ) -> PendingClarification | None:
        """Retrieve pending clarification strictly scoped to `(user_id, thread_id)`.

        Automatically marks expired PENDING records as EXPIRED.
        """
        uid = str(user_id or "").strip()
        tid = str(thread_id or "").strip()
        if not uid or not tid:
            return None

        now = self._now()
        with self._lock:
            rec = self._by_scope.get((uid, tid))
            if rec is None:
                rec = self._load_redis(uid, tid)
                if rec is not None:
                    self._by_scope[(uid, tid)] = rec
                    self._by_id[rec.clarification_id] = (uid, tid)
            if rec is None:
                return None
            # Strict ownership verification
            if rec.user_id != uid or rec.thread_id != tid:
                return None

            if rec.status == ClarificationStatus.PENDING and now >= rec.expires_at_epoch:
                rec = rec.model_copy(
                    update={
                        "status": ClarificationStatus.EXPIRED,
                        "state_version": rec.state_version + 1,
                        "updated_at_epoch": now,
                        "resolution_note": "ttl_expired",
                    }
                )
                self._by_scope[(uid, tid)] = rec
                self._persist_redis(rec)

            if not include_terminal and rec.status in _TERMINAL_STATUSES:
                return None
            return rec

    def transition(
        self,
        *,
        user_id: str,
        thread_id: str,
        clarification_id: str,
        expected_version: int,
        new_status: ClarificationStatus,
        resolved_selection: tuple[str, ...] = (),
        resolution_note: str = "",
        increment_attempt: bool = False,
        updated_request: ClarificationRequest | None = None,
    ) -> PendingClarification:
        """Atomically transition clarification status with CAS version and replay protection."""
        uid = str(user_id or "").strip()
        tid = str(thread_id or "").strip()
        now = self._now()

        with self._lock:
            rec = self._by_scope.get((uid, tid))
            if rec is None or rec.clarification_id != clarification_id:
                raise ClarificationStoreError("Pending clarification not found for this user/thread.")
            if rec.user_id != uid or rec.thread_id != tid:
                raise ClarificationStoreError("Cross-user or cross-thread clarification access denied.")
            if rec.status in _TERMINAL_STATUSES:
                raise ClarificationReplayError(
                    f"Clarification {clarification_id} is already in terminal status {rec.status.value}."
                )
            if now >= rec.expires_at_epoch and new_status != ClarificationStatus.EXPIRED:
                expired = rec.model_copy(
                    update={
                        "status": ClarificationStatus.EXPIRED,
                        "state_version": rec.state_version + 1,
                        "updated_at_epoch": now,
                        "resolution_note": "ttl_expired",
                    }
                )
                self._by_scope[(uid, tid)] = expired
                self._persist_redis(expired)
                raise ClarificationReplayError("Clarification has expired.")
            if rec.state_version != expected_version:
                raise ClarificationVersionConflictError(
                    f"Version conflict: expected {expected_version}, actual {rec.state_version}."
                )

            updates: dict[str, Any] = {
                "status": new_status,
                "state_version": rec.state_version + 1,
                "updated_at_epoch": now,
                "resolved_selection": resolved_selection or rec.resolved_selection,
                "resolution_note": resolution_note or rec.resolution_note,
            }
            if increment_attempt:
                updates["attempt_count"] = rec.attempt_count + 1
            if updated_request is not None:
                updates["clarification_request"] = updated_request

            updated = rec.model_copy(update=updates)
            self._by_scope[(uid, tid)] = updated
            self._persist_redis(updated)
            return updated

    def clear_scope(self, user_id: str, thread_id: str) -> None:
        uid = str(user_id or "").strip()
        tid = str(thread_id or "").strip()
        with self._lock:
            rec = self._by_scope.pop((uid, tid), None)
            if rec is not None:
                self._by_id.pop(rec.clarification_id, None)
            if self._redis is not None:
                try:
                    self._redis.delete(self._redis_key(uid, tid))
                except Exception:
                    pass
