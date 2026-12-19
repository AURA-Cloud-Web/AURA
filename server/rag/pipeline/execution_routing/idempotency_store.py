"""Scoped write idempotency and confirmation-replay store abstractions for Node 17."""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Protocol, runtime_checkable

from .schemas import (
    ApplicabilityStatus,
    CompletenessStatus,
    EvidenceProvenance,
    EvidenceRecord,
    EvidenceSupportStatus,
    ExecutionResult,
    ExecutionRoute,
    ExecutionStatus,
    SideEffectState,
)

# Atomic Lua scripts for multi-worker Redis idempotency & confirmation replay.
_LUA_ACQUIRE = """
local existing = redis.call("GET", KEYS[1])
if not existing then
    redis.call("SET", KEYS[1], ARGV[1], "PX", tonumber(ARGV[2]))
    return {1, ""}
end
return {0, existing}
"""

_LUA_COMPLETE = """
local existing = redis.call("GET", KEYS[1])
if not existing or existing == ARGV[2] then
    redis.call("SET", KEYS[1], ARGV[1], "PX", tonumber(ARGV[3]))
    return 1
end
return 0
"""

_LUA_RELEASE = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
end
return 0
"""

_LUA_CONFIRM_TOKEN = """
local existing = redis.call("GET", KEYS[1])
if not existing then
    redis.call("SET", KEYS[1], ARGV[1], "PX", tonumber(ARGV[2]))
    return 1
end
if existing == ARGV[1] then
    return 1
end
return 0
"""

_IN_PROGRESS_PREFIX = "IN_PROGRESS:"
_COMPLETED_PREFIX = "COMPLETED:"


class IdempotencyStoreError(RuntimeError):
    """Raised when a backing idempotency or confirmation-replay store fails."""


class IdempotencyStatus(str, Enum):
    ACQUIRED = "acquired"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


@dataclass(frozen=True)
class IdempotencyAcquireResult:
    status: IdempotencyStatus
    owner_token: str | None = None
    result: ExecutionResult | None = None


@runtime_checkable
class IdempotencyStore(Protocol):
    """Protocol for scoped, atomic write-idempotency stores."""

    def acquire_or_get(
        self,
        *,
        user_id: str,
        route: ExecutionRoute | str,
        operation: str,
        idempotency_key: str,
        lease_ttl_seconds: float = 30.0,
    ) -> IdempotencyAcquireResult: ...

    def complete(
        self,
        *,
        user_id: str,
        route: ExecutionRoute | str,
        operation: str,
        idempotency_key: str,
        owner_token: str,
        result: ExecutionResult,
        ttl_seconds: float = 86400.0,
    ) -> bool: ...

    def release(
        self,
        *,
        user_id: str,
        route: ExecutionRoute | str,
        operation: str,
        idempotency_key: str,
        owner_token: str,
    ) -> bool: ...


@runtime_checkable
class ConfirmationReplayStore(Protocol):
    """Protocol for atomic confirmation-token replay tracking."""

    def check_and_consume(
        self,
        *,
        token: str,
        user_id: str,
        confirmation_digest: str,
        request_id: str = "",
        ttl_seconds: float = 3600.0,
    ) -> bool: ...


def build_idempotency_scope_key(
    *,
    user_id: str,
    route: ExecutionRoute | str,
    operation: str,
    idempotency_key: str,
) -> str:
    """Build a collision-free SHA-256 scope key for (user_id, route, operation, idempotency_key)."""
    route_str = route.value if isinstance(route, ExecutionRoute) else str(route)
    canonical = json.dumps(
        [user_id, route_str, operation, idempotency_key],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _build_confirmation_token_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _build_confirmation_binding_digest(
    *,
    user_id: str,
    confirmation_digest: str,
    request_id: str,
) -> str:
    canonical = json.dumps(
        [user_id, confirmation_digest, request_id],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def serialize_execution_result(result: ExecutionResult) -> str:
    """Serialize ExecutionResult as safe JSON (no pickle)."""
    payload = {
        "requirement_id": result.requirement_id,
        "parent_question_id": result.parent_question_id,
        "route": result.route.value if result.route is not None else None,
        "status": result.status.value,
        "structured_data": result.structured_data,
        "evidence_records": [
            {
                "evidence_id": ev.evidence_id,
                "requirement_id": ev.requirement_id,
                "content": ev.content,
                "source_type": ev.source_type,
                "provenance": asdict(ev.provenance),
                "entity_refs": list(ev.entity_refs),
                "supported_attributes": list(ev.supported_attributes),
                "academic_year": ev.academic_year,
                "semester": ev.semester,
                "admission_batch": ev.admission_batch,
                "applicable_programmes": list(ev.applicable_programmes),
                "curriculum_version": ev.curriculum_version,
                "applicability_status": ev.applicability_status.value,
                "support_status": ev.support_status.value,
                "authorized_at_runtime": bool(ev.authorized_at_runtime),
                "applicability_reasons": list(ev.applicability_reasons),
            }
            for ev in result.evidence_records
        ],
        "evidence_refs": list(result.evidence_refs),
        "produced_bindings": dict(result.produced_bindings),
        "completeness": result.completeness.value,
        "side_effect_status": result.side_effect_status.value,
        "failure_refs": list(result.failure_refs),
        "user_notice": result.user_notice,
        "latency_ms": float(result.latency_ms),
        "external_reference_id": result.external_reference_id,
    }
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False, default=str)


def deserialize_execution_result(raw: str) -> ExecutionResult:
    """Deserialize an ExecutionResult produced by serialize_execution_result."""
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise IdempotencyStoreError("corrupted_idempotency_payload")
    route_val = data.get("route")
    route = ExecutionRoute(route_val) if route_val is not None else None
    evidence_records: list[EvidenceRecord] = []
    for item in data.get("evidence_records") or []:
        prov_raw = item.get("provenance") or {}
        prov = EvidenceProvenance(
            source_type=str(prov_raw.get("source_type") or "tool_result"),
            document_id=prov_raw.get("document_id"),
            chunk_id=prov_raw.get("chunk_id"),
            title=str(prov_raw.get("title") or ""),
            folder=prov_raw.get("folder"),
            source_url=prov_raw.get("source_url"),
            url_verified=bool(prov_raw.get("url_verified", False)),
            policy_version=prov_raw.get("policy_version"),
            authority_rank=int(prov_raw.get("authority_rank", 1)),
            effective_from=prov_raw.get("effective_from"),
            effective_until=prov_raw.get("effective_until"),
            supersedes_id=prov_raw.get("supersedes_id"),
        )
        evidence_records.append(
            EvidenceRecord(
                evidence_id=str(item["evidence_id"]),
                requirement_id=str(item["requirement_id"]),
                content=str(item.get("content") or ""),
                source_type=str(item.get("source_type") or "tool_result"),
                provenance=prov,
                entity_refs=list(item.get("entity_refs") or []),
                supported_attributes=list(item.get("supported_attributes") or []),
                academic_year=item.get("academic_year"),
                semester=item.get("semester"),
                admission_batch=item.get("admission_batch"),
                applicable_programmes=list(item.get("applicable_programmes") or []),
                curriculum_version=item.get("curriculum_version"),
                applicability_status=ApplicabilityStatus(
                    item.get("applicability_status") or ApplicabilityStatus.UNKNOWN.value
                ),
                support_status=EvidenceSupportStatus(
                    item.get("support_status") or EvidenceSupportStatus.UNVERIFIABLE.value
                ),
                authorized_at_runtime=bool(item.get("authorized_at_runtime", False)),
                applicability_reasons=list(item.get("applicability_reasons") or []),
            )
        )
    return ExecutionResult(
        requirement_id=str(data["requirement_id"]),
        parent_question_id=str(data["parent_question_id"]),
        route=route,
        status=ExecutionStatus(data["status"]),
        structured_data=data.get("structured_data"),
        evidence_records=evidence_records,
        evidence_refs=list(data.get("evidence_refs") or []),
        produced_bindings=dict(data.get("produced_bindings") or {}),
        completeness=CompletenessStatus(
            data.get("completeness") or CompletenessStatus.NOT_APPLICABLE.value
        ),
        side_effect_status=SideEffectState(
            data.get("side_effect_status") or SideEffectState.NOT_APPLICABLE.value
        ),
        failure_refs=list(data.get("failure_refs") or []),
        user_notice=str(data.get("user_notice") or ""),
        latency_ms=float(data.get("latency_ms") or 0.0),
        external_reference_id=data.get("external_reference_id"),
    )


class InMemoryIdempotencyStore:
    """Thread-safe, bounded, TTL-aware in-memory IdempotencyStore & ConfirmationReplayStore."""

    def __init__(
        self,
        *,
        max_entries: int = 10000,
        legacy_records: dict[str, ExecutionResult] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._max_entries = max(1, max_entries)
        self._leases: dict[str, tuple[str, float]] = {}
        self._completed: dict[str, tuple[ExecutionResult, float]] = {}
        self._legacy_records = legacy_records
        self._confirmation_tokens: dict[str, tuple[str, float]] = {}

    @staticmethod
    def _now() -> float:
        return time.monotonic()

    @staticmethod
    def _legacy_key(
        *,
        user_id: str,
        route: ExecutionRoute | str,
        operation: str,
        idempotency_key: str,
    ) -> str:
        route_str = route.value if isinstance(route, ExecutionRoute) else str(route)
        return f"{user_id}:{route_str}:{operation}:{idempotency_key}"

    def _evict_if_needed(self, now: float) -> None:
        expired_leases = [k for k, (_, exp) in self._leases.items() if exp <= now]
        for k in expired_leases:
            del self._leases[k]
        expired_completed = [k for k, (_, exp) in self._completed.items() if exp <= now]
        for k in expired_completed:
            del self._completed[k]
        while len(self._completed) >= self._max_entries:
            oldest = next(iter(self._completed))
            del self._completed[oldest]

        expired_tokens = [k for k, (_, exp) in self._confirmation_tokens.items() if exp <= now]
        for k in expired_tokens:
            del self._confirmation_tokens[k]
        while len(self._confirmation_tokens) >= self._max_entries:
            oldest_tok = next(iter(self._confirmation_tokens))
            del self._confirmation_tokens[oldest_tok]

    def acquire_or_get(
        self,
        *,
        user_id: str,
        route: ExecutionRoute | str,
        operation: str,
        idempotency_key: str,
        lease_ttl_seconds: float = 30.0,
    ) -> IdempotencyAcquireResult:
        scoped = build_idempotency_scope_key(
            user_id=user_id,
            route=route,
            operation=operation,
            idempotency_key=idempotency_key,
        )
        legacy_key = self._legacy_key(
            user_id=user_id,
            route=route,
            operation=operation,
            idempotency_key=idempotency_key,
        )
        now = self._now()
        with self._lock:
            self._evict_if_needed(now)
            if self._legacy_records is not None and legacy_key in self._legacy_records:
                return IdempotencyAcquireResult(
                    status=IdempotencyStatus.COMPLETED,
                    result=self._legacy_records[legacy_key],
                )
            existing = self._completed.get(scoped)
            if existing is not None:
                return IdempotencyAcquireResult(
                    status=IdempotencyStatus.COMPLETED,
                    result=existing[0],
                )
            lease = self._leases.get(scoped)
            if lease is not None and lease[1] > now:
                return IdempotencyAcquireResult(status=IdempotencyStatus.IN_PROGRESS)
            owner_token = uuid.uuid4().hex
            self._leases[scoped] = (owner_token, now + max(0.05, lease_ttl_seconds))
            return IdempotencyAcquireResult(
                status=IdempotencyStatus.ACQUIRED,
                owner_token=owner_token,
            )

    def complete(
        self,
        *,
        user_id: str,
        route: ExecutionRoute | str,
        operation: str,
        idempotency_key: str,
        owner_token: str,
        result: ExecutionResult,
        ttl_seconds: float = 86400.0,
    ) -> bool:
        scoped = build_idempotency_scope_key(
            user_id=user_id,
            route=route,
            operation=operation,
            idempotency_key=idempotency_key,
        )
        legacy_key = self._legacy_key(
            user_id=user_id,
            route=route,
            operation=operation,
            idempotency_key=idempotency_key,
        )
        now = self._now()
        with self._lock:
            self._evict_if_needed(now)
            if scoped in self._completed:
                return False
            lease = self._leases.get(scoped)
            if lease is not None and lease[0] != owner_token and lease[1] > now:
                return False
            self._leases.pop(scoped, None)
            self._completed[scoped] = (result, now + max(1.0, ttl_seconds))
            if self._legacy_records is not None:
                self._legacy_records[legacy_key] = result
            return True

    def release(
        self,
        *,
        user_id: str,
        route: ExecutionRoute | str,
        operation: str,
        idempotency_key: str,
        owner_token: str,
    ) -> bool:
        scoped = build_idempotency_scope_key(
            user_id=user_id,
            route=route,
            operation=operation,
            idempotency_key=idempotency_key,
        )
        with self._lock:
            lease = self._leases.get(scoped)
            if lease is not None and lease[0] == owner_token:
                del self._leases[scoped]
                return True
            return False

    def check_and_consume(
        self,
        *,
        token: str,
        user_id: str,
        confirmation_digest: str,
        request_id: str = "",
        ttl_seconds: float = 3600.0,
    ) -> bool:
        token_key = _build_confirmation_token_key(token)
        binding = _build_confirmation_binding_digest(
            user_id=user_id,
            confirmation_digest=confirmation_digest,
            request_id=request_id,
        )
        now = self._now()
        with self._lock:
            self._evict_if_needed(now)
            existing = self._confirmation_tokens.get(token_key)
            if existing is not None and existing[1] > now:
                return existing[0] == binding
            self._confirmation_tokens[token_key] = (binding, now + max(1.0, ttl_seconds))
            return True


class RedisIdempotencyStore:
    """Atomic Redis-backed IdempotencyStore & ConfirmationReplayStore for multi-worker deduplication."""

    def __init__(
        self,
        redis_url: str | None = None,
        *,
        client: Any | None = None,
        key_prefix: str = "aura:node17",
        connect_timeout_ms: int = 500,
        operation_timeout_ms: int = 1000,
        max_connections: int = 16,
    ) -> None:
        if client is None:
            if not redis_url:
                raise ValueError("Either redis_url or client must be provided.")
            import redis

            client = redis.Redis.from_url(
                redis_url,
                decode_responses=False,
                socket_connect_timeout=connect_timeout_ms / 1000.0,
                socket_timeout=operation_timeout_ms / 1000.0,
                max_connections=max(1, max_connections),
                health_check_interval=30,
                retry_on_timeout=False,
            )
        self._client = client
        self._key_prefix = key_prefix.rstrip(":")
        self._acquire_script = client.register_script(_LUA_ACQUIRE)
        self._complete_script = client.register_script(_LUA_COMPLETE)
        self._release_script = client.register_script(_LUA_RELEASE)
        self._confirm_script = client.register_script(_LUA_CONFIRM_TOKEN)

    def _idem_redis_key(
        self,
        *,
        user_id: str,
        route: ExecutionRoute | str,
        operation: str,
        idempotency_key: str,
    ) -> str:
        digest = build_idempotency_scope_key(
            user_id=user_id,
            route=route,
            operation=operation,
            idempotency_key=idempotency_key,
        )
        return f"{self._key_prefix}:idem:{digest}"

    def _confirm_redis_key(self, token: str) -> str:
        return f"{self._key_prefix}:confirm:{_build_confirmation_token_key(token)}"

    @staticmethod
    def _decode_str(raw: Any) -> str:
        if isinstance(raw, (bytes, bytearray)):
            return bytes(raw).decode("utf-8")
        return str(raw)

    def acquire_or_get(
        self,
        *,
        user_id: str,
        route: ExecutionRoute | str,
        operation: str,
        idempotency_key: str,
        lease_ttl_seconds: float = 30.0,
    ) -> IdempotencyAcquireResult:
        redis_key = self._idem_redis_key(
            user_id=user_id,
            route=route,
            operation=operation,
            idempotency_key=idempotency_key,
        )
        owner_token = uuid.uuid4().hex
        lease_value = f"{_IN_PROGRESS_PREFIX}{owner_token}"
        lease_ms = max(50, int(lease_ttl_seconds * 1000))
        try:
            raw_res = self._acquire_script(keys=[redis_key], args=[lease_value, str(lease_ms)])
        except Exception as exc:
            raise IdempotencyStoreError(f"redis_acquire_failed:{type(exc).__name__}") from exc

        acquired_flag = int(raw_res[0]) if isinstance(raw_res, (list, tuple)) else 0
        if acquired_flag == 1:
            return IdempotencyAcquireResult(
                status=IdempotencyStatus.ACQUIRED,
                owner_token=owner_token,
            )

        existing_raw = self._decode_str(raw_res[1]) if isinstance(raw_res, (list, tuple)) else ""
        if existing_raw.startswith(_IN_PROGRESS_PREFIX):
            return IdempotencyAcquireResult(status=IdempotencyStatus.IN_PROGRESS)
        if existing_raw.startswith(_COMPLETED_PREFIX):
            result = deserialize_execution_result(existing_raw[len(_COMPLETED_PREFIX) :])
            return IdempotencyAcquireResult(
                status=IdempotencyStatus.COMPLETED,
                result=result,
            )
        raise IdempotencyStoreError("unexpected_redis_idempotency_state")

    def complete(
        self,
        *,
        user_id: str,
        route: ExecutionRoute | str,
        operation: str,
        idempotency_key: str,
        owner_token: str,
        result: ExecutionResult,
        ttl_seconds: float = 86400.0,
    ) -> bool:
        redis_key = self._idem_redis_key(
            user_id=user_id,
            route=route,
            operation=operation,
            idempotency_key=idempotency_key,
        )
        completed_val = f"{_COMPLETED_PREFIX}{serialize_execution_result(result)}"
        expected_lease = f"{_IN_PROGRESS_PREFIX}{owner_token}"
        ttl_ms = max(1000, int(ttl_seconds * 1000))
        try:
            committed = self._complete_script(
                keys=[redis_key],
                args=[completed_val, expected_lease, str(ttl_ms)],
            )
            return bool(int(committed))
        except Exception as exc:
            raise IdempotencyStoreError(f"redis_complete_failed:{type(exc).__name__}") from exc

    def release(
        self,
        *,
        user_id: str,
        route: ExecutionRoute | str,
        operation: str,
        idempotency_key: str,
        owner_token: str,
    ) -> bool:
        redis_key = self._idem_redis_key(
            user_id=user_id,
            route=route,
            operation=operation,
            idempotency_key=idempotency_key,
        )
        expected_lease = f"{_IN_PROGRESS_PREFIX}{owner_token}"
        try:
            released = self._release_script(keys=[redis_key], args=[expected_lease])
            return bool(int(released))
        except Exception as exc:
            raise IdempotencyStoreError(f"redis_release_failed:{type(exc).__name__}") from exc

    def check_and_consume(
        self,
        *,
        token: str,
        user_id: str,
        confirmation_digest: str,
        request_id: str = "",
        ttl_seconds: float = 3600.0,
    ) -> bool:
        redis_key = self._confirm_redis_key(token)
        binding = _build_confirmation_binding_digest(
            user_id=user_id,
            confirmation_digest=confirmation_digest,
            request_id=request_id,
        )
        ttl_ms = max(1000, int(ttl_seconds * 1000))
        try:
            accepted = self._confirm_script(keys=[redis_key], args=[binding, str(ttl_ms)])
            return bool(int(accepted))
        except Exception as exc:
            raise IdempotencyStoreError(f"redis_confirmation_failed:{type(exc).__name__}") from exc
