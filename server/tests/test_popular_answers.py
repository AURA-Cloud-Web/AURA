"""The answer cache keeps the most asked questions. Runs its real scripts on a real Redis."""
from concurrent.futures import ThreadPoolExecutor
import os
import uuid

import pytest
import redis

from pipeline.memory import response_cache
from pipeline.memory.response_cache import ResponseCache


@pytest.fixture
def cache(monkeypatch):
    url = os.getenv("AURA_TEST_REDIS_URL")
    if not url:
        pytest.skip("Requires a disposable Redis (AURA_TEST_REDIS_URL)")
    # Names of their own, so a run never touches other keys in that Redis.
    space = f"aura-test:{uuid.uuid4().hex}:"
    monkeypatch.setenv("REDIS_URL", url)
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("AURA_RESPONSE_CACHE_MAX_ENTRIES", "3")
    monkeypatch.setattr(response_cache, "_ASKED_KEY", space + "asked")
    made = ResponseCache()
    made._prefix = space
    client = redis.Redis.from_url(url, decode_responses=True)
    marker = f"aura:public-cache:halved:{response_cache.now_ist().date().isoformat()}"
    client.set(marker, "1", ex=600)  # today's halving is done, unless a test removes this
    yield made
    client.delete(marker, *client.scan_iter(space + "*"))


def ask(cache, question, times=1):
    """What the chat route does: look the question up, and answer it on a miss."""
    for _ in range(times):
        if cache.get(question) is None:
            cache.set(question, {"answer": f"About {question}.", "sources": [{"path": "policies/doc.md"}]})


def held(cache, *questions):
    keys = {q: cache._key(q, durable=True) for q in questions}
    return {q for q, key in keys.items() if cache._r.exists(key)}


def test_everything_is_kept_while_there_is_room(cache):
    ask(cache, "one"), ask(cache, "two"), ask(cache, "three")
    assert held(cache, "one", "two", "three") == {"one", "two", "three"}


def test_a_new_question_does_not_push_out_a_popular_one(cache):
    popular = ("hostel rules", "library fine", "mess menu")
    for question in popular:
        ask(cache, question, 5)
    for n in range(20):
        ask(cache, f"one-off {n}")
    assert held(cache, *popular) == set(popular)
    assert not held(cache, *(f"one-off {n}" for n in range(20)))


def test_a_question_that_becomes_popular_replaces_the_least_asked(cache):
    ask(cache, "hostel rules", 9), ask(cache, "library fine", 6), ask(cache, "rarely asked", 2)
    ask(cache, "wifi password", 2)
    assert not held(cache, "wifi password")  # a tie changes nothing
    ask(cache, "wifi password")
    assert held(cache, "hostel rules", "library fine", "rarely asked", "wifi password") == {
        "hostel rules", "library fine", "wifi password"}


def test_wording_differences_count_as_one_question(cache):
    ask(cache, "Hostel rules?"), ask(cache, "  hostel   RULES ")
    assert cache._r.zscore(response_cache._ASKED_KEY, cache._question_id("hostel rules")) == 2


def test_old_popularity_fades(cache):
    ask(cache, "a", 8), ask(cache, "b", 8), ask(cache, "c", 8)
    marker = f"aura:public-cache:halved:{response_cache.now_ist().date().isoformat()}"
    for day in range(3):  # 8, 4, 2, 1
        cache._r.delete(marker)
        ask(cache, f"one-off {day}")
        assert cache._r.ttl(f"{cache._prefix}held") > 0  # halving must not make it permanent
    ask(cache, "fresh", 2)
    assert held(cache, "fresh") == {"fresh"}


def test_expired_answers_free_their_place(cache):
    for question in ("a", "b", "c"):
        ask(cache, question, 5)
        cache._r.delete(cache._key(question, durable=True))
        cache._r.zadd(f"{cache._prefix}expiry", {cache._key(question, durable=True): 1})
    ask(cache, "new")
    assert held(cache, "new") == {"new"}
    assert cache._r.zcard(f"{cache._prefix}held") == 1


def test_the_limit_holds_with_many_servers_writing_at_once(cache):
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: ask(cache, f"question {n % 30}"), range(300)))
    assert cache._r.zcard(f"{cache._prefix}held") == 3
    assert len(held(cache, *(f"question {n}" for n in range(30)))) == 3
