"""
Question quota enforcement - v10 policy: the daily limit depends on whether the
caller has saved their own LLM API key (Settings > API keys), not on their role.

    * with their own Gemini/Groq keys  -> AURA_QUOTA_OWN_KEY  (default 20 / day) for
      each active key, up to AURA_QUOTA_OWN_KEY_MAX (default 100 / day): the model
      calls use the user's quota, but search and the server are shared by everyone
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
atomically. Cache hits bypass them. A question that did not get an answer gives the
person their question back. The shared allowance counts calls to the shared keys, so it
comes back only if no provider was called. A person gets back at most as many questions a
day as their daily limit when a provider was called.
The platform allowance is AURA_PLATFORM_DAILY_CAP (default 180) for each shared key,
so adding a key in the admin dashboard raises it. AURA_GUEST_DAILY_SHARE keeps part
of it for people who signed in.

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

from redis.exceptions import RedisError

QUOTA_WINDOW_SECONDS = 24 * 60 * 60  # kept for reference/back-compat only
_RETRY_INTERVAL_S = 15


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
DEFAULT_OWN_KEY_MAX = 100


def _env_int(name: str, default: int) -> int:
    try:
        value = int((os.environ.get(name) or "").strip() or default)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _unlimited_roles() -> set[str]:
    raw = os.environ.get("AURA_QUOTA_UNLIMITED_ROLES", "")
    return {r.strip().lower() for r in raw.split(",") if r.strip()}


def own_key_ceiling() -> int:
    return max(
        _env_int("AURA_QUOTA_OWN_KEY", DEFAULT_OWN_KEY_LIMIT),
        _env_int("AURA_QUOTA_OWN_KEY_MAX", DEFAULT_OWN_KEY_MAX),
    )


def daily_limit(role: str, own_keys: int = 0) -> Optional[int]:
    """Questions per UTC day for this caller; None means unlimited.

    Read from the environment on every call so an ops change needs no redeploy
    of code and tests can set it per case.
    """
    if (role or "").lower() in _unlimited_roles():
        return None
    if own_keys:
        return min(_env_int("AURA_QUOTA_OWN_KEY", DEFAULT_OWN_KEY_LIMIT) * own_keys, own_key_ceiling())
    return _env_int("AURA_QUOTA_NO_KEY", DEFAULT_NO_KEY_LIMIT)


class QuotaExceeded(Exception):
    def __init__(self, limit: int, remaining: int = 0, *, platform: bool = False, bucket: str = ""):
        self.platform = platform
        self.bucket = bucket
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
        self._current_day: float | None = None

    def _prune(self, key, cutoff):
        if self._current_day != cutoff:
            self._buckets.clear()
            self._current_day = cutoff
        return self._buckets.setdefault(key, {})

    def reserve(self, buckets, member):
        now = time.time()
        with self._lock:
            for key, limit in buckets.items():
                if len(self._prune(key, _day_start(now))) >= limit:
                    raise QuotaExceeded(limit, platform=_is_shared(key), bucket=key)
            for key in buckets:
                self._buckets[key][member] = now
            return {key: limit - len(self._buckets[key]) for key, limit in buckets.items()}

    def refund(self, buckets, member):
        with self._lock:
            for key in buckets:
                bucket = self._buckets.get(key)
                if bucket is not None:
                    bucket.pop(member, None)

    def remember(self, buckets, member, now):
        with self._lock:
            for key in buckets:
                self._prune(key, _day_start(now))[member] = now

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
        self._lock = threading.Lock()
        self._retry_at = 0.0
        self._pending: dict[tuple[str, str], tuple[float, bool]] = {}

    def _key(self, key: str) -> str:
        return f"{self._prefix}{key}"

    def _redis_ready(self, now):
        if time.monotonic() < self._retry_at:
            return False
        cutoff = _day_start(now)
        self._pending = {entry: change for entry, change in self._pending.items() if change[0] >= cutoff}
        if self._pending:
            pipe = self._r.pipeline()
            for (key, member), (timestamp, add) in self._pending.items():
                if add:
                    pipe.zadd(key, {member: timestamp})
                    pipe.expire(key, QUOTA_WINDOW_SECONDS + 60)
                else:
                    pipe.zrem(key, member)
            try:
                pipe.execute()
            except RedisError:
                self._retry_at = time.monotonic() + _RETRY_INTERVAL_S
                return False
            self._pending.clear()
        return True

    def _redis_reserve(self, buckets, member, now):
        keys = list(buckets)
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
        if not result[0]:
            key = keys[result[1] - 1]
            raise QuotaExceeded(buckets[key], platform=_is_shared(key), bucket=key)
        return dict(zip(keys, result[1:]))

    def reserve(self, buckets, member):
        if not buckets:
            return {}
        now = time.time()
        with self._lock:
            if self._redis_ready(now):
                try:
                    remaining = self._redis_reserve(buckets, member, now)
                except RedisError:
                    self._retry_at = time.monotonic() + _RETRY_INTERVAL_S
                    # A timeout can occur after Redis committed the reservation.
                    for key in buckets:
                        self._pending[self._key(key), member] = (now, False)
                else:
                    self._fallback.remember(buckets, member, now)
                    return remaining
            remaining = self._fallback.reserve(buckets, member)
            for key in buckets:
                self._pending[self._key(key), member] = (now, True)
            return remaining

    def refund(self, buckets, member):
        now = time.time()
        with self._lock:
            self._fallback.refund(buckets, member)
            for key in buckets:
                self._pending[self._key(key), member] = (now, False)
            self._redis_ready(now)

    def check_and_increment(self, key, limit):
        return self.reserve({key: limit}, uuid.uuid4().hex)[key]

    def remaining(self, key: str, limit: int) -> int:
        now = time.time()
        cutoff = _day_start(now)
        rkey = self._key(key)
        with self._lock:
            if self._redis_ready(now):
                try:
                    pipe = self._r.pipeline()
                    pipe.zremrangebyscore(rkey, "-inf", f"({cutoff}")
                    pipe.zcard(rkey)
                    _, count = pipe.execute()
                    return max(0, limit - int(count))
                except RedisError:
                    self._retry_at = time.monotonic() + _RETRY_INTERVAL_S
            return self._fallback.remaining(key, limit)


def _build_store() -> QuotaStore:
    redis_url = os.environ.get("REDIS_URL", "").strip()
    if redis_url:
        return RedisQuotaStore(redis_url)
    return InMemoryQuotaStore()


_store: QuotaStore | None = None
_store_lock = threading.Lock()


def _get_store() -> QuotaStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = _build_store()
    return _store


def reset_store_for_tests(store: Optional[QuotaStore] = None) -> None:
    """Test helper — swap the module singleton."""
    global _store
    _store = store if store is not None else InMemoryQuotaStore()


def enforce_quota(quota_key: str, role: str, own_keys: int = 0) -> Optional[int]:
    """
    Raises QuotaExceeded if the caller has hit their daily limit; otherwise
    records this question and returns the remaining count. Returns None (and
    records nothing) only for roles listed in AURA_QUOTA_UNLIMITED_ROLES.
    `quota_key` is the guest's anonymous erp_id, or the signed-in email.
    `own_keys` (active keys the caller saved) selects the tier - see daily_limit().
    """
    limit = daily_limit(role, own_keys)
    if limit is None:
        return None
    return _get_store().reserve({quota_key: limit}, uuid.uuid4().hex)[quota_key]


def peek_remaining(quota_key: str, role: str, own_keys: int = 0) -> Optional[int]:
    limit = daily_limit(role, own_keys)
    if limit is None:
        return None
    return _get_store().remaining(quota_key, limit)


PLATFORM_BUCKET = "__platform_daily__"
GUEST_BUCKET = "__guests_daily__"
SHARED_BUCKETS = {PLATFORM_BUCKET, GUEST_BUCKET}
GUEST_SOURCE_PREFIX = "__guest_network__:"
RETURNED_PREFIX = "__returned__:"
CONTRIBUTION_PREFIX = "__pulse__:"
CONTRIBUTION_LIMIT_DETAIL = "You have reached today's limit for Campus Pulse posts ({limit}/day). Please try again tomorrow."


def _is_shared(key: str) -> bool:
    return key in SHARED_BUCKETS or key.startswith(GUEST_SOURCE_PREFIX)


@dataclass
class QuotaReservation:
    key: str
    buckets: dict[str, int]
    member: str = field(default_factory=lambda: uuid.uuid4().hex)
    pending: bool = False
    exempt_limit: Optional[int] = None
    _store: QuotaStore | None = field(default=None, init=False, repr=False)

    def reserve(self):
        self._store = _get_store()
        remaining = self._store.reserve(self.buckets, self.member)
        self.pending = True
        if self.exempt_limit is not None:
            return self._store.remaining(self.key, self.exempt_limit)
        return remaining.get(self.key)

    def waive_identity(self):
        if self.key in self.buckets:
            self.exempt_limit = self.buckets[self.key]
            if self.pending and self._store is not None:
                self._store.refund({self.key: self.exempt_limit}, self.member)
            self.buckets.pop(self.key)

    def contribute(self, writer: str):
        """Count this as a Campus Pulse post, which has a daily limit of its own,
        instead of one of the person's questions."""
        post = {CONTRIBUTION_PREFIX + writer: contribution_limit()}
        if self.pending and self._store is not None:
            try:
                self._store.reserve(post, self.member)
            except QuotaExceeded:
                return  # Too many posts today, so this one stays a question.
        self.buckets.update(post)
        self.waive_identity()

    def refund(self, model_used=False):
        """Give back what this question reserved. After a provider call the shared
        allowance stays used, and the person gets a limited number back."""
        if not self.pending or self._store is None:
            return
        self.pending = False
        buckets = self.buckets
        if model_used:
            limit = self.buckets.get(self.key)
            if limit is None:
                return
            try:
                self._store.reserve({RETURNED_PREFIX + self.key: limit}, self.member)
            except QuotaExceeded:
                return
            buckets = {self.key: limit}
        self._store.refund(buckets, self.member)

    def finish(self, success, model_used=False):
        if not success:
            self.refund(model_used)
        limit = self.buckets.get(self.key, self.exempt_limit)
        remaining = (self._store or _get_store()).remaining(self.key, limit) if limit is not None else None
        self.pending = False
        return remaining


def platform_daily_cap() -> int:
    """Questions per UTC day for everyone using the shared keys together."""
    from pipeline.inference_router import InferenceRouter

    return _env_int("AURA_PLATFORM_DAILY_CAP", 180) * max(1, InferenceRouter.platform_key_count())


def guest_daily_cap() -> Optional[int]:
    """Questions per UTC day for all guests together; None means no separate cap.

    A guest is only a cookie, so clearing it starts a new allowance. Without a
    cap on all of them, one person could use up the shared keys for everyone.
    AURA_GUEST_DAILY_SHARE is a percentage of the platform's own cap.
    """
    share = _env_int("AURA_GUEST_DAILY_SHARE", 100)
    return max(1, platform_daily_cap() * share // 100) if share < 100 else None


def guest_source_cap() -> int:
    """Questions per UTC day for all guests of one network. A campus shares one
    address, so this is a large part of what guests have, but not all of it."""
    share = min(100, _env_int("AURA_GUEST_NETWORK_SHARE", 50))
    return max(1, (guest_daily_cap() or platform_daily_cap()) * share // 100)


def contribution_limit() -> int:
    """Campus Pulse posts one student may write per UTC day, in the chat and on its page together."""
    return _env_int("AURA_PULSE_DAILY_POSTS", 20)


def contribution_reservation(writer: str) -> QuotaReservation:
    """For the Campus Pulse page, whose checks always use the shared keys."""
    bucket = CONTRIBUTION_PREFIX + writer
    return QuotaReservation(bucket, {bucket: contribution_limit(), PLATFORM_BUCKET: platform_daily_cap()})


def platform_quota() -> dict[str, int]:
    limit = platform_daily_cap()
    return {
        "limit": limit,
        "remaining": _get_store().remaining(PLATFORM_BUCKET, limit),
        "perKey": _env_int("AURA_PLATFORM_DAILY_CAP", 180),
    }


def question_reservation(key, role, own_keys, guest_source=None):
    limit = daily_limit(role, own_keys)
    buckets = {key: limit} if limit is not None else {}
    if not own_keys:
        buckets[PLATFORM_BUCKET] = platform_daily_cap()
        guest_cap = guest_daily_cap() if (role or "").lower() == "guest" else None
        if guest_cap is not None:
            buckets[GUEST_BUCKET] = guest_cap
        if guest_source and (role or "").lower() == "guest":
            buckets[GUEST_SOURCE_PREFIX + guest_source] = guest_source_cap()
    return QuotaReservation(key, buckets)
