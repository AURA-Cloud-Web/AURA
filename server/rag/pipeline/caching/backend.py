"""Stage 18.7: Unified Redis Lookup Engine, Safe Serialization, Circuit Breaker & Test Backend."""

from __future__ import annotations

import asyncio
import builtins
import hashlib
import hmac
import json
import threading
import time
import zlib
from collections.abc import Sequence
from typing import (
    Any,
    Protocol,
    runtime_checkable,
)

from .fingerprinting import canonical_json
from .schemas import CacheConfig, CacheEntry

_ZLIB_MAGIC = b"AURA_ZLIB_1:"
_JSON_MAGIC = b"AURA_JSON_1:"

# Atomic compare-and-delete Lua script: only deletes lock if current value == owner token.
_LUA_COMPARE_AND_DELETE = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""

# Enforce the reverse-index capacity atomically across Redis clients.
_LUA_SADD_BOUNDED = """
if redis.call("sismember", KEYS[1], ARGV[1]) == 0
   and redis.call("scard", KEYS[1]) >= tonumber(ARGV[2]) then
    return 0
end
redis.call("sadd", KEYS[1], ARGV[1])
local remaining = redis.call("ttl", KEYS[1])
local ttl = tonumber(ARGV[3])
if remaining < ttl then
    redis.call("expire", KEYS[1], ttl)
end
return 1
"""


# Publish a dependent entry only after all reverse-index registrations can
# succeed, and only while its compute-time invalidation token is current.
_LUA_PUBLISH_INDEXED = """
local count = (#KEYS - 2) / 2
if ARGV[5] == '1' and (redis.call('GET', KEYS[2]) or '') ~= ARGV[6] then
    return 0
end
for i = 1, count do
    local idx = KEYS[2 + i]
    if redis.call('EXISTS', KEYS[2 + count + i]) == 1 then
        return 0
    end
    if redis.call('SISMEMBER', idx, KEYS[1]) == 0
       and redis.call('SCARD', idx) >= tonumber(ARGV[4]) then
        for _, member in ipairs(redis.call('SMEMBERS', idx)) do
            if redis.call('EXISTS', member) == 0 then
                redis.call('SREM', idx, member)
            end
        end
        if redis.call('SCARD', idx) >= tonumber(ARGV[4]) then
            return 0
        end
    end
end
for i = 1, count do
    local idx = KEYS[2 + i]
    redis.call('SADD', idx, KEYS[1])
    if redis.call('TTL', idx) < tonumber(ARGV[3]) then
        redis.call('EXPIRE', idx, ARGV[3])
    end
end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
return 1
"""

# Serialize invalidation against publication. Revocation is a shared
# tombstone and survives process restarts and reverse-index expiry.
_LUA_INVALIDATE_INDEX = """
redis.call('SET', KEYS[2], ARGV[1])
if ARGV[2] == '1' then
    redis.call('SET', KEYS[3], 'revoked')
end
local deleted = 0
for _, member in ipairs(redis.call('SMEMBERS', KEYS[1])) do
    deleted = deleted + redis.call('DEL', member)
end
redis.call('DEL', KEYS[1])
return deleted
"""


class CacheBackendError(RuntimeError):
    """Raised internally by backends on Redis / transport failures."""


class CachePayloadTooLargeError(ValueError):
    """Raised when serialized or decompressed payload exceeds configured limits."""


class CacheCorruptedPayloadError(ValueError):
    """Raised when a cached blob fails JSON, digest, HMAC, or decompression checks."""


@runtime_checkable
class CacheBackend(Protocol):
    async def get(self, key: str) -> bytes | None: ...
    async def get_many(self, keys: Sequence[str]) -> list[bytes | None]: ...
    async def publish_indexed(
        self, key: str, value: bytes, ttl_seconds: int, index_keys: Sequence[str],
        revocation_keys: Sequence[str], capacity: int, revision_key: str,
        expected_revision: bytes | None,
    ) -> bool: ...
    async def invalidate_index(self, index_key: str, revision_key: str,
                               revocation_key: str, revision: bytes, revoke: bool) -> int: ...
    async def set(self, key: str, value: bytes, ttl_seconds: int) -> bool: ...
    async def delete(self, key: str) -> bool: ...
    async def set_nx_px(self, key: str, value: str, lease_ms: int) -> bool: ...
    async def compare_and_delete(self, key: str, expected_value: str) -> bool: ...
    async def sadd_bounded(self, set_key: str, member: str, max_members: int, ttl_seconds: int) -> bool: ...
    async def smembers(self, set_key: str) -> builtins.set[str]: ...
    def memory_pressure(self) -> bool: ...


class CircuitBreaker:
    """Bounded circuit breaker so Redis outages degrade cleanly without repeated retries.

    Supports explicit CLOSED -> OPEN -> HALF_OPEN state transitions with bounded
    half-open probe concurrency and optional deterministic clock injection.
    """

    def __init__(
        self,
        failure_threshold: int = 3,
        cooldown_seconds: float = 15.0,
        *,
        half_open_max_probes: int = 1,
        clock: Any = None,
    ) -> None:
        self._threshold = max(1, failure_threshold)
        self._cooldown = max(0.01, cooldown_seconds)
        self._half_open_max_probes = max(1, half_open_max_probes)
        self._clock = clock or time.monotonic
        self._failures = 0
        self._opened_at: float | None = None
        self._state: str = "CLOSED"
        self._half_open_inflight: int = 0
        self._epoch: int = 0
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        with self._lock:
            if self._state == "OPEN" and self._opened_at is not None and self._clock() - self._opened_at >= self._cooldown:
                self._state = "HALF_OPEN"
                self._half_open_inflight = 0
                self._epoch += 1
            return self._state

    @property
    def is_open(self) -> bool:
        with self._lock:
            if self._state == "OPEN" and self._opened_at is not None:
                if self._clock() - self._opened_at >= self._cooldown:
                    self._state = "HALF_OPEN"
                    self._half_open_inflight = 0
                    self._epoch += 1
                    return False
                return True
            if self._state == "HALF_OPEN":
                return self._half_open_inflight >= self._half_open_max_probes
            return False

    def acquire_probe(self) -> tuple[bool, int]:
        """Atomically check admission and return `(allowed, epoch)` for epoch-fenced settlement."""
        with self._lock:
            if self._state == "OPEN" and self._opened_at is not None:
                if self._clock() - self._opened_at >= self._cooldown:
                    self._state = "HALF_OPEN"
                    self._half_open_inflight = 0
                    self._epoch += 1
                else:
                    return False, self._epoch
            if self._state == "HALF_OPEN":
                if self._half_open_inflight >= self._half_open_max_probes:
                    return False, self._epoch
                self._half_open_inflight += 1
                return True, self._epoch
            return True, self._epoch

    def allow_request(self) -> bool:
        """Atomically check whether a request (or bounded half-open probe) is permitted."""
        allowed, _ = self.acquire_probe()
        return allowed

    def record_success(self, probe_epoch: int | None = None) -> None:
        with self._lock:
            if probe_epoch is not None and probe_epoch != self._epoch:
                return
            self._failures = 0
            self._opened_at = None
            if self._state != "CLOSED":
                self._epoch += 1
            self._state = "CLOSED"
            self._half_open_inflight = 0

    def record_failure(self, probe_epoch: int | None = None) -> None:
        with self._lock:
            if probe_epoch is not None and probe_epoch != self._epoch:
                return
            if self._state == "HALF_OPEN":
                self._half_open_inflight = max(0, self._half_open_inflight - 1)
                self._state = "OPEN"
                self._opened_at = self._clock()
                self._failures = self._threshold
                self._epoch += 1
                return
            self._failures += 1
            if self._failures >= self._threshold:
                if self._state != "OPEN":
                    self._epoch += 1
                self._state = "OPEN"
                self._opened_at = self._clock()


class SafeSerializer:
    """Safe typed JSON serializer with SHA-256 digest, optional HMAC, and bounded zlib compression.

    Explicitly prohibits pickle or arbitrary object deserialization.
    """

    def __init__(self, config: CacheConfig) -> None:
        self._config = config

    @staticmethod
    def compute_payload_digest(payload: dict[str, Any]) -> str:
        return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()

    def compute_hmac(self, entry_dict_no_hmac: dict[str, Any]) -> str | None:
        if not self._config.hmac_secret:
            return None
        msg = canonical_json(entry_dict_no_hmac).encode("utf-8")
        return hmac.new(self._config.hmac_secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()

    def serialize(self, entry: CacheEntry) -> bytes:
        d = entry.to_dict()
        d["hmac_tag"] = None
        tag = self.compute_hmac(d)
        if tag is not None:
            d["hmac_tag"] = tag
            entry.hmac_tag = tag

        raw_json = canonical_json(d).encode("utf-8")
        if len(raw_json) > self._config.max_decompressed_bytes:
            raise CachePayloadTooLargeError(
                f"Uncompressed entry ({len(raw_json)}B) exceeds max_decompressed_bytes ({self._config.max_decompressed_bytes}B)."
            )

        if len(raw_json) >= self._config.compression_threshold_bytes:
            blob = _ZLIB_MAGIC + zlib.compress(raw_json, level=6)
        else:
            blob = _JSON_MAGIC + raw_json

        if len(blob) > self._config.max_entry_bytes:
            raise CachePayloadTooLargeError(
                f"Serialized entry ({len(blob)}B) exceeds max_entry_bytes ({self._config.max_entry_bytes}B)."
            )
        return blob

    def deserialize(self, blob: bytes) -> CacheEntry:
        if not isinstance(blob, (bytes, bytearray)):
            raise CacheCorruptedPayloadError("Cache blob is not bytes.")
        if len(blob) > self._config.max_entry_bytes:
            raise CacheCorruptedPayloadError("Stored blob exceeds max_entry_bytes.")

        try:
            if blob.startswith(_ZLIB_MAGIC):
                dobj = zlib.decompressobj()
                raw_json = dobj.decompress(blob[len(_ZLIB_MAGIC):], self._config.max_decompressed_bytes + 1)
                if len(raw_json) > self._config.max_decompressed_bytes or dobj.unconsumed_tail:
                    raise CacheCorruptedPayloadError("Decompressed payload exceeds max_decompressed_bytes.")
            elif blob.startswith(_JSON_MAGIC):
                raw_json = blob[len(_JSON_MAGIC):]
            else:
                raise CacheCorruptedPayloadError("Unknown cache serialization envelope.")

            parsed = json.loads(raw_json.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise CacheCorruptedPayloadError("Cache entry JSON is not an object.")
            entry = CacheEntry.from_dict(parsed)
        except CacheCorruptedPayloadError:
            raise
        except Exception as exc:
            raise CacheCorruptedPayloadError(f"Failed to deserialize cache entry: {type(exc).__name__}") from exc

        # Verify payload digest
        expected_digest = self.compute_payload_digest(entry.payload)
        if not hmac.compare_digest(expected_digest, entry.payload_digest):
            raise CacheCorruptedPayloadError("Payload SHA-256 digest mismatch.")

        # Verify HMAC if configured
        if self._config.hmac_secret:
            d = entry.to_dict()
            stored_tag = d.get("hmac_tag") or ""
            d["hmac_tag"] = None
            expected_tag = self.compute_hmac(d) or ""
            if not stored_tag or not hmac.compare_digest(stored_tag, expected_tag):
                raise CacheCorruptedPayloadError("Cache entry HMAC verification failed.")

        return entry


class InMemoryCacheBackend:
    """Deterministic TTL-aware in-memory backend with atomic locks & fault-injection switches."""

    def __init__(self, *, max_entries: int = 5000) -> None:
        self._store: dict[str, tuple[bytes, float]] = {}
        self._metadata: dict[str, bytes] = {}
        self._locks: dict[str, tuple[str, float]] = {}
        self._sets: dict[str, tuple[set[str], float]] = {}
        self._lock = threading.RLock()
        self._max_entries = max_entries
        # Fault injection hooks for tests
        self.fail_reads: Exception | None = None
        self.fail_writes: Exception | None = None
        self.fail_locks: Exception | None = None
        self.fail_reverse_index: bool = False
        self.read_delay_s: float = 0.0
        self.simulated_memory_pressure: bool = False

    def _now(self) -> float:
        return time.monotonic()

    async def get(self, key: str) -> bytes | None:
        if self.read_delay_s > 0:
            await asyncio.sleep(self.read_delay_s)
        if self.fail_reads is not None:
            raise CacheBackendError(str(self.fail_reads))
        with self._lock:
            item = self._store.get(key)
            if item is None:
                return None
            val, exp = item
            if self._now() >= exp:
                self._store.pop(key, None)
                return None
            return val

    async def get_many(self, keys: Sequence[str]) -> list[bytes | None]:
        if self.fail_reads is not None:
            raise CacheBackendError(str(self.fail_reads))
        with self._lock:
            now = self._now()
            return [
                self._metadata[key] if key in self._metadata else
                self._store[key][0] if key in self._store and self._store[key][1] > now else None
                for key in keys
            ]

    async def publish_indexed(
        self, key: str, value: bytes, ttl_seconds: int, index_keys: Sequence[str],
        revocation_keys: Sequence[str], capacity: int, revision_key: str,
        expected_revision: bytes | None,
    ) -> bool:
        if self.fail_writes is not None or self.fail_reverse_index:
            raise CacheBackendError("Indexed cache publication failed")
        if ttl_seconds <= 0:
            return False
        with self._lock:
            if expected_revision is not None and self._metadata.get(revision_key, b"") != expected_revision:
                return False
            if any(marker in self._metadata for marker in revocation_keys):
                return False
            now = self._now()
            updates = []
            for index in index_keys:
                current, expiry = self._sets.get(index, (set(), 0.0))
                members = set(current) if expiry > now else set()
                if key not in members and len(members) >= capacity:
                    members = {member for member in members
                               if member in self._store and self._store[member][1] > now}
                    if len(members) >= capacity:
                        return False
                members.add(key)
                updates.append((index, (members, max(expiry, now + max(ttl_seconds, 300)))))
            self._sets.update(updates)
            if len(self._store) >= self._max_entries:
                self._store = {k: v for k, v in self._store.items() if v[1] > now}
            self._store[key] = (value, now + ttl_seconds)
            return True

    async def invalidate_index(self, index_key: str, revision_key: str,
                               revocation_key: str, revision: bytes, revoke: bool) -> int:
        if self.fail_writes is not None:
            raise CacheBackendError(str(self.fail_writes))
        with self._lock:
            self._metadata[revision_key] = revision
            if revoke:
                self._metadata[revocation_key] = b"revoked"
            members, _ = self._sets.pop(index_key, (set(), 0.0))
            return sum(self._store.pop(member, None) is not None for member in members)

    async def set(self, key: str, value: bytes, ttl_seconds: int) -> bool:
        if self.fail_writes is not None:
            raise CacheBackendError(str(self.fail_writes))
        if ttl_seconds <= 0:
            return False
        with self._lock:
            if len(self._store) >= self._max_entries:
                now = self._now()
                self._store = {k: v for k, v in self._store.items() if v[1] > now}
            self._store[key] = (value, self._now() + ttl_seconds)
            return True

    async def delete(self, key: str) -> bool:
        with self._lock:
            existed = key in self._store or key in self._sets
            self._store.pop(key, None)
            self._sets.pop(key, None)
            return existed

    async def set_nx_px(self, key: str, value: str, lease_ms: int) -> bool:
        if self.fail_locks is not None:
            raise CacheBackendError(str(self.fail_locks))
        now = self._now()
        with self._lock:
            existing = self._locks.get(key)
            if existing is not None and now < existing[1]:
                return False
            self._locks[key] = (value, now + (lease_ms / 1000.0))
            return True

    async def compare_and_delete(self, key: str, expected_value: str) -> bool:
        with self._lock:
            existing = self._locks.get(key)
            if existing is None:
                return False
            if existing[0] == expected_value:
                self._locks.pop(key, None)
                return True
            return False

    async def sadd_bounded(self, set_key: str, member: str, max_members: int, ttl_seconds: int) -> bool:
        if self.fail_reverse_index:
            raise CacheBackendError("Simulated reverse index failure")
        now = self._now()
        with self._lock:
            entry = self._sets.get(set_key)
            if entry is None or now >= entry[1]:
                members: set[str] = set()
            else:
                members = entry[0]
            if len(members) >= max_members and member not in members:
                return False
            members.add(member)
            self._sets[set_key] = (members, now + ttl_seconds)
            return True

    async def smembers(self, set_key: str) -> builtins.set[str]:
        now = self._now()
        with self._lock:
            entry = self._sets.get(set_key)
            if entry is None or now >= entry[1]:
                self._sets.pop(set_key, None)
                return set()
            return set(entry[0])

    def memory_pressure(self) -> bool:
        return self.simulated_memory_pressure

    def raw_put(self, key: str, raw_bytes: bytes, ttl_seconds: int = 300) -> None:
        """Test helper for injecting corrupted/raw entries directly."""
        with self._lock:
            self._store[key] = (raw_bytes, self._now() + ttl_seconds)

    def count_entries(self) -> int:
        with self._lock:
            return len(self._store)


class RedisCacheBackend:
    """Production Redis backend reusing AURA's redis-py library with bounded timeouts and pool.

    Never uses KEYS *, FLUSHALL, or FLUSHDB.
    """

    def __init__(self, redis_url: str, config: CacheConfig) -> None:
        import redis

        self._config = config
        self._client = redis.Redis.from_url(
            redis_url,
            decode_responses=False,
            socket_connect_timeout=config.connect_timeout_ms / 1000.0,
            socket_timeout=config.operation_timeout_ms / 1000.0,
            max_connections=max(1, config.max_connections),
            health_check_interval=30,
            retry_on_timeout=False,
        )
        self._cad_script = self._client.register_script(_LUA_COMPARE_AND_DELETE)
        self._sadd_script = self._client.register_script(_LUA_SADD_BOUNDED)
        self._publish_script = self._client.register_script(_LUA_PUBLISH_INDEXED)
        self._invalidate_script = self._client.register_script(_LUA_INVALIDATE_INDEX)

    async def get(self, key: str) -> bytes | None:
        try:
            res = await asyncio.to_thread(self._client.get, key)
            return bytes(res) if res is not None else None
        except Exception as exc:
            raise CacheBackendError(f"redis_get_failed:{type(exc).__name__}") from exc

    async def get_many(self, keys: Sequence[str]) -> list[bytes | None]:
        if not keys:
            return []
        try:
            return await asyncio.to_thread(self._client.mget, list(keys))
        except Exception as exc:
            raise CacheBackendError(f"redis_mget_failed:{type(exc).__name__}") from exc

    async def publish_indexed(
        self, key: str, value: bytes, ttl_seconds: int, index_keys: Sequence[str],
        revocation_keys: Sequence[str], capacity: int, revision_key: str,
        expected_revision: bytes | None,
    ) -> bool:
        try:
            return bool(await asyncio.to_thread(
                self._publish_script,
                keys=[key, revision_key, *index_keys, *revocation_keys],
                args=[value, ttl_seconds, max(ttl_seconds, 300), capacity,
                      int(expected_revision is not None), expected_revision or b""],
            ))
        except Exception as exc:
            raise CacheBackendError(f"redis_indexed_publish_failed:{type(exc).__name__}") from exc

    async def invalidate_index(self, index_key: str, revision_key: str,
                               revocation_key: str, revision: bytes, revoke: bool) -> int:
        try:
            return int(await asyncio.to_thread(
                self._invalidate_script, keys=[index_key, revision_key, revocation_key],
                args=[revision, int(revoke)],
            ))
        except Exception as exc:
            raise CacheBackendError(f"redis_invalidation_failed:{type(exc).__name__}") from exc

    async def set(self, key: str, value: bytes, ttl_seconds: int) -> bool:
        try:
            return bool(await asyncio.to_thread(self._client.set, key, value, ex=ttl_seconds))
        except Exception as exc:
            raise CacheBackendError(f"redis_set_failed:{type(exc).__name__}") from exc

    async def delete(self, key: str) -> bool:
        try:
            return bool(await asyncio.to_thread(self._client.delete, key))
        except Exception as exc:
            raise CacheBackendError(f"redis_delete_failed:{type(exc).__name__}") from exc

    async def set_nx_px(self, key: str, value: str, lease_ms: int) -> bool:
        try:
            return bool(await asyncio.to_thread(self._client.set, key, value, nx=True, px=lease_ms))
        except Exception as exc:
            raise CacheBackendError(f"redis_lock_failed:{type(exc).__name__}") from exc

    async def compare_and_delete(self, key: str, expected_value: str) -> bool:
        try:
            return bool(await asyncio.to_thread(self._cad_script, keys=[key], args=[expected_value]))
        except Exception as exc:
            raise CacheBackendError(f"redis_unlock_failed:{type(exc).__name__}") from exc

    async def sadd_bounded(self, set_key: str, member: str, max_members: int, ttl_seconds: int) -> bool:
        try:
            return bool(await asyncio.to_thread(
                self._sadd_script,
                keys=[set_key],
                args=[member, max_members, ttl_seconds],
            ))
        except Exception as exc:
            raise CacheBackendError(f"redis_sadd_failed:{type(exc).__name__}") from exc

    async def smembers(self, set_key: str) -> builtins.set[str]:
        try:
            raw = await asyncio.to_thread(self._client.smembers, set_key)
            return {m.decode("utf-8", errors="ignore") if isinstance(m, bytes) else str(m) for m in (raw or ())}
        except Exception as exc:
            raise CacheBackendError(f"redis_smembers_failed:{type(exc).__name__}") from exc

    def memory_pressure(self) -> bool:
        return False
