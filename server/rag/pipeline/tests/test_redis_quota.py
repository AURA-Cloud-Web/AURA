"""Unit tests for RedisQuotaStore (mocked Redis client)."""

import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from redis.exceptions import ConnectionError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from pipeline.rate_limiter import QuotaExceeded, RedisQuotaStore


def _make_store_with_fake_zset():
    """In-memory fake that mimics the sorted-set ops RedisQuotaStore uses."""
    zsets: dict[str, dict[str, float]] = {}

    class FakePipe:
        def __init__(self):
            self._ops = []

        def zremrangebyscore(self, key, min_score, max_score):
            self._ops.append(("zrem", key, min_score, max_score))
            return self

        def zcard(self, key):
            self._ops.append(("zcard", key))
            return self

        def zrem(self, key, member):
            self._ops.append(("remove_member", key, member))
            return self

        def zadd(self, key, mapping):
            self._ops.append(("zadd", key, mapping))
            return self

        def expire(self, key, ttl):
            self._ops.append(("expire", key, ttl))
            return self

        def execute(self):
            results = []
            for op in self._ops:
                kind = op[0]
                if kind == "zrem":
                    _, key, _min, max_score = op
                    bucket = zsets.setdefault(key, {})
                    for member, score in list(bucket.items()):
                        if score < float(max_score[1:]):
                            del bucket[member]
                    results.append(0)
                elif kind == "zcard":
                    results.append(len(zsets.get(op[1], {})))
                elif kind == "remove_member":
                    results.append(zsets.get(op[1], {}).pop(op[2], None) is not None)
                elif kind == "zadd":
                    _, key, mapping = op
                    zsets.setdefault(key, {}).update(mapping)
                    results.append(len(mapping))
                elif kind == "expire":
                    results.append(True)
            self._ops.clear()
            return results

    client = MagicMock()
    client.pipeline.side_effect = lambda: FakePipe()

    def eval_script(_script, numkeys, *args):
        keys = args[:numkeys]
        cutoff, now, member, ttl, *limits = args[numkeys:]
        for i, (key, limit) in enumerate(zip(keys, limits)):
            bucket = zsets.setdefault(key, {})
            for existing_member, score in list(bucket.items()):
                if score < float(cutoff[1:]):
                    del bucket[existing_member]
            if len(bucket) >= limit:
                return [0, i + 1]
        for key in keys:
            zsets[key][member] = now
        return [1, *(limit - len(zsets[key]) for key, limit in zip(keys, limits))]

    client.eval.side_effect = eval_script

    with patch("redis.Redis.from_url", return_value=client):
        store = RedisQuotaStore("redis://localhost:6379/0")
    return store


def test_redis_quota_allows_then_blocks():
    store = _make_store_with_fake_zset()
    assert store.check_and_increment("u@dau.ac.in", 3) == 2
    assert store.check_and_increment("u@dau.ac.in", 3) == 1
    assert store.check_and_increment("u@dau.ac.in", 3) == 0
    try:
        store.check_and_increment("u@dau.ac.in", 3)
        assert False, "expected QuotaExceeded"
    except QuotaExceeded as exc:
        assert exc.limit == 3
        assert exc.remaining == 0


def test_redis_quota_remaining_independent_keys():
    store = _make_store_with_fake_zset()
    store.check_and_increment("a@dau.ac.in", 5)
    assert store.remaining("b@dau.ac.in", 5) == 5
    assert store.remaining("a@dau.ac.in", 5) == 4


def test_quota_survives_redis_outage_and_replays_waivers(monkeypatch):
    from pipeline import rate_limiter

    clock = SimpleNamespace(now=100)
    monkeypatch.setattr(rate_limiter, "time", SimpleNamespace(time=time.time, monotonic=lambda: clock.now))
    store = _make_store_with_fake_zset()
    user_key, platform_key = "student", rate_limiter.PLATFORM_BUCKET
    buckets = {user_key: 3, platform_key: 3}
    assert store.reserve(buckets, "first")[user_key] == 2

    healthy_eval = store._r.eval.side_effect
    store._r.eval.side_effect = ConnectionError()
    assert store.reserve(buckets, "pulse") == {user_key: 1, platform_key: 1}
    store.refund({user_key: 3}, "pulse")
    assert store.remaining(user_key, 3) == 2
    assert store._r.eval.call_count == 2

    clock.now += rate_limiter._RETRY_INTERVAL_S
    store._r.eval.side_effect = healthy_eval
    assert store.remaining(user_key, 3) == 2
    assert store.remaining(platform_key, 3) == 1
    store.refund(buckets, "pulse")
    assert store.remaining(platform_key, 3) == 2
