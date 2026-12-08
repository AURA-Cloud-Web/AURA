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

Chat endpoints reserve the identity allowance and the shared platform allowance
atomically. Failed requests refund both reservations. Cache hits bypass them.
The platform allowance defaults to AURA_PLATFORM_DAILY_CAP=180.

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
    def __init__(self, limit: int, remaining: int = 0, *, platform: bool = False):
        self.platform = platform
        self.limit = limit
        self.remaining = remaining
        super().__init__(f"Question limit reached ({limit}/day).")


class QuotaStore(Protocol):
    def reserve(self, buckets: dict[str, int], member: str) -> dict[str, int]: ...
    def refund(self, buckets: dict[str, int], member: str) -> None: ...
    def remaining(self, key: str, limit: int) -> int: ...


class InMemoryQuotaStore:
    def __init__(self):
        self._buckets: dict[str, dict[str, float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key, cutoff):
        bucket = self._buckets.setdefault(key, {})
        for member in [m for m, timestamp in bucket.items() if timestamp < cutoff]:
            del bucket[member]
        return bucket

    def reserve(self, buckets, member):
        now = time.time()
        with self._lock:
            for key, limit in buckets.items():
                if len(self._prune(key, _day_start(now))) >= limit:
                    raise QuotaExceeded(limit, platform=key == PLATFORM_BUCKET)
            for key in buckets:
                self._buckets[key][member] = now
            return {key: limit - len(self._buckets[key]) for key, limit in buckets.items()}

    def refund(self, buckets, member):
        with self._lock:
            for key in buckets:
                bucket = self._buckets.get(key)
                if bucket is not None:
                    bucket.pop(member, None)

    def remaining(self, key, limit):
        with self._lock:
            return max(0, limit - len(self._prune(key, _day_start(time.time()))))

    def check_and_increment(self, key, limit):
        return self.reserve({key: limit}, uuid.uuid4().hex)[key]


class RedisQuotaStore:
    """Reserve both daily allowances atomically across API workers."""

    def __init__(self, redis_url: str):
        import redis
        self._r = redis.Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_timeout=2,
            socket_connect_timeout=2,
        )
        self._prefix = os.environ.get("REDIS_QUOTA_PREFIX", "aura:quota:")
        self._fallback = InMemoryQuotaStore()

    def _key(self, key: str) -> str:
        return f"{self._prefix}{key}"

    def reserve(self, buckets, member):
        if not buckets:
            return {}
        now = time.time()
        keys = list(buckets)
        try:
            result = self._r.eval(
                """
                for i, key in ipairs(KEYS) do
                  redis.call('ZREMRANGEBYSCORE', key, '-inf', ARGV[1])
                  if redis.call('ZCARD', key) >= tonumber(ARGV[4+i]) then
                    return {0, i}
                  end
                end
                local remaining = {1}
                for i, key in ipairs(KEYS) do
                  redis.call('ZADD', key, ARGV[2], ARGV[3])
                  redis.call('EXPIRE', key, ARGV[4])
                  table.insert(remaining, tonumber(ARGV[4+i]) - redis.call('ZCARD', key))
                end
                return remaining
                """,
                len(keys), *(self._key(key) for key in keys), f"({_day_start(now)}", now,
                member, QUOTA_WINDOW_SECONDS + 60, *buckets.values(),
            )
        except Exception:
            return self._fallback.reserve(buckets, member)
        if not result[0]:
            key = keys[result[1] - 1]
            raise QuotaExceeded(buckets[key], platform=key == PLATFORM_BUCKET)
        return dict(zip(keys, result[1:]))

    def refund(self, buckets, member):
        try:
            with self._r.pipeline() as pipe:
                for key in buckets:
                    pipe.zrem(self._key(key), member)
                pipe.execute()
        except Exception:
            self._fallback.refund(buckets, member)

    def check_and_increment(self, key, limit):
        return self.reserve({key: limit}, uuid.uuid4().hex)[key]

    def remaining(self, key: str, limit: int) -> int:
        now = time.time()
        cutoff = _day_start(now)
        rkey = self._key(key)
        try:
            pipe = self._r.pipeline()
            pipe.zremrangebyscore(rkey, "-inf", f"({cutoff}")
            pipe.zcard(rkey)
            _, count = pipe.execute()
            return max(0, limit - int(count))
        except Exception:
            return self._fallback.remaining(key, limit)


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
    return _store.reserve({quota_key: limit}, uuid.uuid4().hex)[quota_key]


def peek_remaining(quota_key: str, role: str, has_own_key: bool = False) -> Optional[int]:
    limit = daily_limit(role, has_own_key)
    if limit is None:
        return None
    return _store.remaining(quota_key, limit)


PLATFORM_BUCKET = "__platform_daily__"


@dataclass
class QuotaReservation:
    key: str
    buckets: dict[str, int]
    member: str = field(default_factory=lambda: uuid.uuid4().hex)
    pending: bool = False
    exempt_limit: Optional[int] = None

    def reserve(self):
        remaining = _store.reserve(self.buckets, self.member)
        self.pending = True
        if self.exempt_limit is not None:
            return _store.remaining(self.key, self.exempt_limit)
        return remaining.get(self.key)

    def waive_identity(self):
        if self.key in self.buckets:
            self.exempt_limit = self.buckets[self.key]
            if self.pending:
                _store.refund({self.key: self.exempt_limit}, self.member)
            self.buckets.pop(self.key)

    def refund(self):
        if self.pending:
            _store.refund(self.buckets, self.member)
            self.pending = False

    def finish(self, success):
        if not success:
            self.refund()
        limit = self.buckets.get(self.key, self.exempt_limit)
        remaining = _store.remaining(self.key, limit) if limit is not None else None
        self.pending = False
        return remaining


def question_reservation(key, role, has_own_key):
    limit = daily_limit(role, has_own_key)
    buckets = {key: limit} if limit is not None else {}
    if not has_own_key:
        buckets[PLATFORM_BUCKET] = _env_int("AURA_PLATFORM_DAILY_CAP", 180)
    return QuotaReservation(key, buckets)
