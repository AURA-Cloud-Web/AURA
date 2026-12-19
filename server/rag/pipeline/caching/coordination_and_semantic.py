"""Stage 18.9 Single-Flight Coordinator + Distributed Lock & Section 20 Optional Semantic Equivalence Guard."""

from __future__ import annotations

import asyncio
import logging
import math
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .backend import CacheBackend, CacheBackendError
from .schemas import CacheConfig

logger = logging.getLogger(__name__)


class SingleFlightCoordinator:
    """Stage 18.9: Process-local + optional distributed single-flight request coalescing.

    - Bounded follower waiting (`singleflight_wait_ms`).
    - Leader failures propagate cleanly (zero deadlocks).
    - Distributed lock uses SET NX PX with unique owner token + atomic compare_and_delete.
    - NEVER coalesces side-effecting actions or distinct auth/context keys (key includes both).
    """

    def __init__(self, config: CacheConfig, backend: CacheBackend | None = None) -> None:
        self._config = config
        self._backend = backend
        self._inflight: dict[str, asyncio.Future[Any]] = {}
        self.coalesced_count: int = 0
        self.lock_contention_count: int = 0
        self.lock_timeout_count: int = 0

    async def execute(
        self,
        key: str,
        compute_fn: Callable[[], Awaitable[Any]],
        *,
        allow_coalesce: bool = True,
        use_distributed_lock: bool = False,
        max_wait_ms: float | None = None,
        poll_fn: Callable[[], Awaitable[Any | None]] | None = None,
    ) -> tuple[Any, bool]:
        """Run compute_fn with single-flight coalescing.

        Returns: (result, was_coalesced_follower)
        """
        if not allow_coalesce or not self._config.singleflight_enabled:
            return await compute_fn(), False

        wait_ms = float(self._config.singleflight_wait_ms)
        if max_wait_ms is not None:
            wait_ms = max(1.0, min(wait_ms, float(max_wait_ms)))

        # Process-local coalescing
        existing = self._inflight.get(key)
        if existing is not None:
            self.lock_contention_count += 1
            try:
                res = await asyncio.wait_for(
                    asyncio.shield(existing),
                    timeout=wait_ms / 1000.0,
                )
                self.coalesced_count += 1
                return res, True
            except asyncio.TimeoutError:
                self.lock_timeout_count += 1
                # Bounded wait exceeded -> degrade cleanly to independent compute
                return await compute_fn(), False
            except asyncio.CancelledError:
                # Propagate cancellation if this follower task itself was cancelled;
                # only fall back when the leader future was cancelled/failed.
                task = asyncio.current_task()
                if task is not None and task.cancelling() > 0:
                    raise
                if existing.cancelled() or (
                    existing.done() and isinstance(existing.exception(), asyncio.CancelledError)
                ):
                    return await compute_fn(), False
                raise
            except Exception:  # noqa: BLE001 -- leader failure falls back to independent compute
                # Leader failed -> do not deadlock followers; re-run independently
                return await compute_fn(), False

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        # Prevent "Future exception was never retrieved" warnings if leader fails with no followers
        fut.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
        self._inflight[key] = fut

        lock_key = f"{key}:sf_lock"
        owner_token = uuid.uuid4().hex
        acquired_dist = False

        try:
            if use_distributed_lock and self._backend is not None:
                try:
                    acquired_dist = await self._backend.set_nx_px(
                        lock_key,
                        owner_token,
                        self._config.distributed_lock_lease_ms,
                    )
                except CacheBackendError:
                    acquired_dist = False

                if not acquired_dist and poll_fn is not None:
                    # Another worker holds the distributed lock; poll cache within bounded wait_ms
                    self.lock_contention_count += 1
                    deadline = loop.time() + (wait_ms / 1000.0)
                    while loop.time() < deadline:
                        await asyncio.sleep(min(0.02, max(0.001, deadline - loop.time())))
                        polled = await poll_fn()
                        if polled is not None:
                            self.coalesced_count += 1
                            if not fut.done():
                                fut.set_result(polled)
                            return polled, True
                    self.lock_timeout_count += 1

            result = await compute_fn()
            if not fut.done():
                fut.set_result(result)
            return result, False
        except asyncio.CancelledError:
            if not fut.done():
                fut.cancel()
            raise
        except BaseException as exc:
            if not fut.done():
                fut.set_exception(exc)
            raise
        finally:
            self._inflight.pop(key, None)
            if acquired_dist and self._backend is not None:
                try:
                    # Atomic owner-verified release: never deletes another worker's lock
                    await self._backend.compare_and_delete(lock_key, owner_token)
                except Exception:
                    logger.debug("Distributed single-flight lock release failed", exc_info=True)


@dataclass(frozen=True)
class SemanticFrame:
    """Structured semantic frame for strict equivalence checking (never relies on cosine alone)."""

    query_text: str
    embedding: tuple[float, ...]
    course_codes: tuple[str, ...] = ()
    faculty_ids: tuple[str, ...] = ()
    programme: str | None = None
    admission_batch: str | None = None
    academic_year: str | None = None
    semester: str | None = None
    section: str | None = None
    requested_attributes: tuple[str, ...] = ()
    negations: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()
    quantifiers: tuple[str, ...] = ()
    comparison_targets: tuple[str, ...] = ()
    personal_target: str | None = None
    authorization_fingerprint: str = ""
    temporal_scope: str | None = None
    completeness_required: bool = False
    context_fingerprint: str = ""
    dependency_versions: dict[str, str] = field(default_factory=dict)


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class SemanticEquivalenceGuard:
    """Section 20: Strict 17-field hard rejection guard for optional semantic candidate reuse.

    Cosine similarity alone is NEVER accepted as proof of semantic equivalence.
    """

    def __init__(self, similarity_threshold: float = 0.92) -> None:
        self._threshold = similarity_threshold

    def check_equivalence(self, query_frame: SemanticFrame, candidate: SemanticFrame) -> tuple[bool, list[str]]:
        reasons: list[str] = []

        # 17 hard rejection conditions
        if tuple(sorted(c.upper() for c in query_frame.course_codes)) != tuple(sorted(c.upper() for c in candidate.course_codes)):
            reasons.append("course_code_mismatch")
        if tuple(sorted(f.lower() for f in query_frame.faculty_ids)) != tuple(sorted(f.lower() for f in candidate.faculty_ids)):
            reasons.append("faculty_identity_mismatch")
        if (query_frame.programme or "").lower() != (candidate.programme or "").lower():
            reasons.append("programme_mismatch")
        if (query_frame.admission_batch or "") != (candidate.admission_batch or ""):
            reasons.append("admission_batch_mismatch")
        if (query_frame.academic_year or "") != (candidate.academic_year or ""):
            reasons.append("academic_year_mismatch")
        if (query_frame.semester or "").lower() != (candidate.semester or "").lower():
            reasons.append("semester_mismatch")
        if (query_frame.section or "").upper() != (candidate.section or "").upper():
            reasons.append("section_mismatch")
        if tuple(sorted(a.lower() for a in query_frame.requested_attributes)) != tuple(sorted(a.lower() for a in candidate.requested_attributes)):
            reasons.append("requested_attribute_mismatch")
        if tuple(sorted(n.lower() for n in query_frame.negations)) != tuple(sorted(n.lower() for n in candidate.negations)):
            reasons.append("negation_mismatch")
        if tuple(sorted(e.lower() for e in query_frame.exclusions)) != tuple(sorted(e.lower() for e in candidate.exclusions)):
            reasons.append("exclusion_mismatch")
        if tuple(sorted(q.lower() for q in query_frame.quantifiers)) != tuple(sorted(q.lower() for q in candidate.quantifiers)):
            reasons.append("quantifier_mismatch")
        if tuple(sorted(t.lower() for t in query_frame.comparison_targets)) != tuple(sorted(t.lower() for t in candidate.comparison_targets)):
            reasons.append("comparison_target_mismatch")
        if (query_frame.personal_target or "") != (candidate.personal_target or ""):
            reasons.append("personal_target_mismatch")
        if query_frame.authorization_fingerprint != candidate.authorization_fingerprint:
            reasons.append("authorization_mismatch")
        if (query_frame.temporal_scope or "") != (candidate.temporal_scope or ""):
            reasons.append("temporal_scope_mismatch")
        if query_frame.completeness_required != candidate.completeness_required:
            reasons.append("completeness_requirement_mismatch")
        if query_frame.dependency_versions != candidate.dependency_versions:
            reasons.append("dependency_version_mismatch")

        if reasons:
            return False, reasons

        sim = cosine_similarity(query_frame.embedding, candidate.embedding)
        if sim < self._threshold:
            return False, [f"similarity_below_threshold:{sim:.3f}"]

        return True, [f"verified_semantic_equivalence:{sim:.3f}"]


class OptionalSemanticCache:
    """Optional semantic candidate lookup (disabled by default for final answers)."""

    def __init__(self, config: CacheConfig, guard: SemanticEquivalenceGuard | None = None) -> None:
        self._config = config
        self._guard = guard or SemanticEquivalenceGuard()
        self._candidates: list[tuple[SemanticFrame, dict[str, Any]]] = []

    def register(self, frame: SemanticFrame, payload: dict[str, Any]) -> None:
        if not (self._config.semantic_candidate_lookup_enabled or self._config.semantic_answer_cache_enabled):
            return
        self._candidates.append((frame, dict(payload)))

    def find_match(self, query_frame: SemanticFrame, *, is_final_answer: bool = True) -> tuple[dict[str, Any] | None, list[str]]:
        if is_final_answer and not self._config.semantic_answer_cache_enabled:
            return None, ["semantic_answer_cache_disabled"]
        if not is_final_answer and not self._config.semantic_candidate_lookup_enabled:
            return None, ["semantic_candidate_lookup_disabled"]

        best_payload: dict[str, Any] | None = None
        best_sim = -1.0
        last_reasons: list[str] = ["no_candidates"]
        for cand_frame, payload in self._candidates:
            ok, reasons = self._guard.check_equivalence(query_frame, cand_frame)
            if ok:
                sim = cosine_similarity(query_frame.embedding, cand_frame.embedding)
                if sim > best_sim:
                    best_sim = sim
                    best_payload = dict(payload)
                    last_reasons = reasons
            else:
                last_reasons = reasons
        return best_payload, last_reasons
