"""
redis_client.py — thin shared Redis helper.

AURA's architecture doc designates Redis as short-term memory (conversation
history) and, here, as the fast dedup layer for class-reminder notifications
("has this student already been notified about their 5 PM lecture today?").

Falls back to an in-memory store if REDIS_URL isn't configured, matching the
graceful-degradation style already used by rate_limiter.py's InMemoryQuotaStore
— this file stays usable in local/dev without a Redis container, but a real
Redis is expected in the deployed topology (aura-redis container).
"""

import os
import time
import threading
from typing import Optional

_redis = None
_redis_checked = False
_last_failed_at = 0.0
_lock = threading.Lock()

# A failed connect is retried after this many seconds instead of being cached
# for the life of the process. Previously the very first failure -- e.g. the
# app container starting before aura-redis is ready, an ordinary
# docker-compose ordering race -- set _redis_checked and left _redis=None
# forever, so that worker silently used the per-process in-memory fallback
# until it was restarted. Dedup then no longer spans gunicorn workers, and
# every worker sends its own copy of each class reminder.
_RETRY_INTERVAL_S = float(os.environ.get("REDIS_RETRY_INTERVAL_S", "15"))


def _get_redis():
    global _redis, _redis_checked, _last_failed_at
    if _redis is not None:
        return _redis
    url = os.environ.get("REDIS_URL")
    if not url:
        return None  # not configured: nothing to retry
    if _redis_checked and time.monotonic() - _last_failed_at < _RETRY_INTERVAL_S:
        return None
    with _lock:
        if _redis is not None:
            return _redis
        if _redis_checked and time.monotonic() - _last_failed_at < _RETRY_INTERVAL_S:
            return None
        _redis_checked = True
        try:
            import redis  # type: ignore
            client = redis.from_url(
                url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2,
            )
            client.ping()
            _redis = client
        except Exception:
            _redis = None
            _last_failed_at = time.monotonic()
    return _redis


class _InMemoryFallback:
    """Best-effort single-process substitute for the SETNX-with-TTL pattern."""

    # Expired keys were never removed, so the dict only ever grew for the
    # life of the process. Purge expired entries once it gets this large.
    _MAX_ENTRIES = 10_000

    def __init__(self):
        self._store: dict[str, float] = {}
        self._lock = threading.Lock()

    def set_if_not_exists(self, key: str, ttl_seconds: int) -> bool:
        now = time.time()
        with self._lock:
            if len(self._store) >= self._MAX_ENTRIES:
                self._store = {k: exp for k, exp in self._store.items() if exp > now}
            expiry = self._store.get(key)
            if expiry is not None and expiry > now:
                return False
            self._store[key] = now + ttl_seconds
            return True


_fallback = _InMemoryFallback()


def set_if_not_exists(key: str, ttl_seconds: int) -> bool:
    """
    Atomically set `key` only if it doesn't already exist, with a TTL.
    Returns True if this call set it (i.e. "you're the first"), False if
    someone/something already set it (i.e. "already handled, skip").
    """
    global _redis, _redis_checked, _last_failed_at
    client = _get_redis()
    if client is not None:
        try:
            return bool(client.set(key, "1", nx=True, ex=ttl_seconds))
        except Exception:
            # Let callers use the durable fallback after a live connection
            # fails, and retry this connection after the same cooldown.
            with _lock:
                if _redis is client:
                    _redis = None
                    _redis_checked = True
                    _last_failed_at = time.monotonic()
    return _fallback.set_if_not_exists(key, ttl_seconds)


def available() -> bool:
    return _get_redis() is not None


def _drop_failed(client) -> None:
    global _redis, _redis_checked, _last_failed_at
    with _lock:
        if _redis is client:
            _redis = None
            _redis_checked = True
            _last_failed_at = time.monotonic()


def get_value(key: str) -> Optional[str]:
    """Read a cached string. Returns None when Redis is not configured, is
    unreachable, or has no value. Caches have no in-memory fallback: a miss
    only costs the work the cache would have saved."""
    client = _get_redis()
    if client is None:
        return None
    try:
        return client.get(key)
    except Exception:
        _drop_failed(client)
        return None


def set_value(key: str, value: str, ttl_seconds: int) -> bool:
    """Store a string with a TTL. Returns False instead of raising."""
    client = _get_redis()
    if client is None:
        return False
    try:
        return bool(client.set(key, value, ex=ttl_seconds))
    except Exception:
        _drop_failed(client)
        return False


def increment(key: str, ttl_seconds: int) -> Optional[int]:
    """Add one to a counter shared by every process and return it. None without Redis."""
    client = _get_redis()
    if client is None:
        return None
    try:
        pipe = client.pipeline(transaction=False)
        pipe.incr(key)
        pipe.expire(key, ttl_seconds)
        return int(pipe.execute()[0])
    except Exception:
        _drop_failed(client)
        return None
