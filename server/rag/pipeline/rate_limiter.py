"""
Question quota enforcement - v10 policy: the daily limit depends on whether the
caller has saved their own LLM API key (Settings > API keys), not on their role.

    * with their own Gemini/Groq key   -> AURA_QUOTA_OWN_KEY  (default 20 / day)
    * without one (incl. all guests)   -> AURA_QUOTA_NO_KEY   (default 3 / day)

Previously verified @dau.ac.in accounts were unlimited; they now follow the same
two tiers because the hosted Gemini/Groq platform key is a shared, billed resource.
AURA_QUOTA_UNLIMITED_ROLES (comma-separated, e.g. "admin") exempts roles entirely.

The two tiers share ONE per-day counter per identity, so saving a key mid-day
raises the ceiling without resetting what was already asked.

Guests are keyed by the anonymous erp_id claim in the internal JWT (there is
no email for a guest). Signed-in users are keyed by email when present.

Uses Redis when REDIS_URL is set (shared across workers); otherwise an
in-memory store for single-process dev/tests.

v9 fix: the window used to be a rolling 24h lookback from "now" on every
check, while the client's counter (aura/hooks/use-aura-chat.ts) resets on
the UTC calendar day. The two never agreed on what "a day" meant — a guest
who asked questions late in one UTC day could still be blocked deep into
the next day even though the client-side counter had already shown a fresh
10, and (worse) the server never told the client its real remaining count,
so the two could silently drift apart until a guest hit 429 far earlier
than 10 real questions. The window is now anchored to the current UTC
calendar day (`_day_start`) so both sides reset at the same instant, and
`enforce_quota`'s returned remaining count is now surfaced back to the
client on every response (see chat_routes.py) instead of relying on a
client-only optimistic counter.
"""

import os
import time
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional, Protocol

QUOTA_WINDOW_SECONDS = 24 * 60 * 60  # kept for reference/back-compat only


def _day_start(now: float) -> float:
    """Epoch seconds for the most recent UTC midnight <= now.

    Anchoring the window to the calendar day (instead of "now - 24h")
    keeps the server's reset in lockstep with the client's calendar-day
    counter in use-aura-chat.ts.
    """
    dt = datetime.fromtimestamp(now, tz=timezone.utc)
    midnight = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.timestamp()

DEFAULT_NO_KEY_LIMIT = 3
DEFAULT_OWN_KEY_LIMIT = 20


def _env_int(name: str, default: int) -> int:
    try:
        value = int((os.environ.get(name) or "").strip() or default)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _unlimited_roles() -> set[str]:
    raw = os.environ.get("AURA_QUOTA_UNLIMITED_ROLES", "")
    return {r.strip().lower() for r in raw.split(",") if r.strip()}


def daily_limit(role: str, has_own_key: bool = False) -> Optional[int]:
    """Questions per UTC day for this caller; None means unlimited.

    Read from the environment on every call so an ops change needs no redeploy
    of code and tests can set it per case.
    """
    if (role or "").lower() in _unlimited_roles():
        return None
    if has_own_key:
        return _env_int("AURA_QUOTA_OWN_KEY", DEFAULT_OWN_KEY_LIMIT)
    return _env_int("AURA_QUOTA_NO_KEY", DEFAULT_NO_KEY_LIMIT)


class QuotaExceeded(Exception):
    def __init__(self, limit: int, remaining: int = 0):
        self.limit = limit
        self.remaining = remaining
        super().__init__(f"Question limit reached ({limit}/day).")


class QuotaStore(Protocol):
    def check_and_increment(self, key: str, limit: int) -> int: ...
    def remaining(self, key: str, limit: int) -> int: ...


@dataclass
class _Bucket:
    timestamps: list = field(default_factory=list)

    def prune(self, now: float):
        cutoff = _day_start(now)
        self.timestamps = [t for t in self.timestamps if t > cutoff]


class InMemoryQuotaStore:
    """Swap this class for a Postgres/Redis-backed store; interface only needs
    check_and_increment(key, limit) -> remaining:int (raises QuotaExceeded)."""

    def __init__(self):
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def check_and_increment(self, key: str, limit: int) -> int:
        now = time.time()
        with self._lock:
            bucket = self._buckets.setdefault(key, _Bucket())
            bucket.prune(now)
            if len(bucket.timestamps) >= limit:
                raise QuotaExceeded(limit=limit, remaining=0)
            bucket.timestamps.append(now)
            return max(0, limit - len(bucket.timestamps))

    def remaining(self, key: str, limit: int) -> int:
        now = time.time()
        with self._lock:
            bucket = self._buckets.setdefault(key, _Bucket())
            bucket.prune(now)
            return max(0, limit - len(bucket.timestamps))


class RedisQuotaStore:
    """UTC-calendar-day window via Redis sorted sets — shared across workers."""

    def __init__(self, redis_url: str):
        import redis  # lazy — only required when REDIS_URL is configured

        self._r = redis.Redis.from_url(redis_url, decode_responses=True)
        self._prefix = os.environ.get("REDIS_QUOTA_PREFIX", "aura:quota:")

    def _key(self, key: str) -> str:
        return f"{self._prefix}{key}"

    def check_and_increment(self, key: str, limit: int) -> int:
        now = time.time()
        cutoff = _day_start(now)
        rkey = self._key(key)
        ttl = QUOTA_WINDOW_SECONDS + 60
        member = f"{now}:{os.getpid()}:{uuid.uuid4().hex}"
        allowed, count = self._r.eval(
            """
            redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, ARGV[1])
            local count = redis.call('ZCARD', KEYS[1])
            local limit = tonumber(ARGV[2])
            if count >= limit then
              return {0, count}
            end
            redis.call('ZADD', KEYS[1], ARGV[4], ARGV[3])
            redis.call('EXPIRE', KEYS[1], ARGV[5])
            return {1, redis.call('ZCARD', KEYS[1])}
            """,
            1,
            rkey,
            cutoff,
            limit,
            member,
            now,
            ttl,
        )
        if int(allowed) == 0:
            raise QuotaExceeded(limit=limit, remaining=0)
        return max(0, limit - int(count))
    def remaining(self, key: str, limit: int) -> int:
        now = time.time()
        cutoff = _day_start(now)
        rkey = self._key(key)
        pipe = self._r.pipeline()
        pipe.zremrangebyscore(rkey, 0, cutoff)
        pipe.zcard(rkey)
        _, count = pipe.execute()
        return max(0, limit - int(count))


def _build_store() -> QuotaStore:
    redis_url = os.environ.get("REDIS_URL", "").strip()
    if redis_url:
        return RedisQuotaStore(redis_url)
    return InMemoryQuotaStore()


_store: QuotaStore = _build_store()


def reset_store_for_tests(store: Optional[QuotaStore] = None) -> None:
    """Test helper — swap the module singleton."""
    global _store
    _store = store if store is not None else InMemoryQuotaStore()


def enforce_quota(quota_key: str, role: str, has_own_key: bool = False) -> Optional[int]:
    """
    Raises QuotaExceeded if the caller has hit their daily limit; otherwise
    records this question and returns the remaining count. Returns None (and
    records nothing) only for roles listed in AURA_QUOTA_UNLIMITED_ROLES.
    `quota_key` is the guest's anonymous erp_id, or the signed-in email.
    `has_own_key` selects the tier - see daily_limit().
    """
    limit = daily_limit(role, has_own_key)
    if limit is None:
        return None
    return _store.check_and_increment(quota_key, limit)


def peek_remaining(quota_key: str, role: str, has_own_key: bool = False) -> Optional[int]:
    limit = daily_limit(role, has_own_key)
    if limit is None:
        return None
    return _store.remaining(quota_key, limit)
