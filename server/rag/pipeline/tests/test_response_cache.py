import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

# Ensure imports work from server root
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# `redis` is a declared dependency (server/requirements.txt) and every test here
# patches Redis.from_url, so no client is ever constructed. Do NOT swap
# sys.modules['redis'] for a mock: that leaks for the rest of the session and
# makes redis exception types unmatchable in every later test — it silently
# broke the WatchError retry assertions in test_user_memory.py.
import pytest
from pipeline.memory.response_cache import (
    ResponseCache,
    get_response_cache,
    reset_response_cache_for_tests,
)

def test_response_cache_normalizes_and_hashes_keys():
    client = MagicMock()
    with patch("redis.Redis.from_url", return_value=client):
        cache = ResponseCache()
        cache.redis_url = "redis://localhost:6379/0"
        cache._r = client
        
        # Norm case-insensitivity and spacing
        k1 = cache._key("What is the B.Tech ICT Fee?")
        k2 = cache._key("  what  is  the  b.tech  ict  fee?  ")
        assert k1 == k2
        
        assert k1.startswith("aura:public-cache:")
        assert len(k1) == len(cache._prefix) + 64


def test_response_cache_key_changes_with_corpus_version(monkeypatch):
    monkeypatch.setenv("AURA_CORPUS_VERSION", "1")
    old = ResponseCache()._key("hostel rules")
    monkeypatch.setenv("AURA_CORPUS_VERSION", "2")
    new = ResponseCache()._key("hostel rules")
    assert old != new

def test_response_cache_get_hit_and_miss():
    client = MagicMock()
    client.eval.return_value = '{"answer": "A1", "sources": ["S1"]}'
    with patch("redis.Redis.from_url", return_value=client):
        cache = ResponseCache()
        cache.redis_url = "redis://localhost:6379/0"
        cache._r = client
        
        res = cache.get("test query")
        assert res == {"answer": "A1", "sources": ["S1"]}
        client.eval.assert_called_once()
        
        client.eval.return_value = None
        res_miss = cache.get("other query")
        assert res_miss is None

def test_response_cache_set():
    client = MagicMock()
    with patch("redis.Redis.from_url", return_value=client):
        cache = ResponseCache()
        cache.redis_url = "redis://localhost:6379/0"
        cache._r = client
        
        payload = {"answer": "A2", "sources": [{"title": "Fees"}]}
        cache.set("test query", payload)
        client.eval.assert_called_once()
        assert json.loads(client.eval.call_args.args[8]) == payload

def test_response_cache_fails_gracefully_when_redis_is_down():
    client = MagicMock()
    client.eval.side_effect = Exception("Redis is down")
    with patch("redis.Redis.from_url", return_value=client):
        cache = ResponseCache()
        cache.redis_url = "redis://localhost:6379/0"
        cache._r = client
        
        # Should gracefully return None on failures
        assert cache.get("test query") is None
        
        # Should gracefully return without crashing
        try:
            cache.set("test query", {"answer": "A"})
        except Exception:
            pytest.fail("set() raised an error when Redis was down")


def test_response_cache_isolates_programme_names(monkeypatch):
    monkeypatch.delenv("AURA_RAG_PROGRAMME_NAMES", raising=False)
    original = ResponseCache()._key("btech mnc curriculum")
    monkeypatch.setenv("AURA_RAG_PROGRAMME_NAMES", "true")
    assert ResponseCache()._key("btech mnc curriculum") != original
    monkeypatch.setenv("AURA_RAG_PROGRAMME_NAMES", "false")
    assert ResponseCache()._key("btech mnc curriculum") == original


def test_response_cache_skips_uncited_answers():
    client = MagicMock()
    with patch("redis.Redis.from_url", return_value=client):
        cache = ResponseCache()
        cache._r = client
        cache.set("test query", {"answer": "I could not find that.", "sources": []})
        client.eval.assert_not_called()


def test_response_cache_isolates_gte_rescue(monkeypatch):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.delenv("AURA_GTE_EVIDENCE_RESCUE", raising=False)
    original = ResponseCache()._key("hostel rules")
    monkeypatch.setenv("AURA_GTE_EVIDENCE_RESCUE", "true")
    assert ResponseCache()._key("hostel rules") != original
    monkeypatch.setenv("AURA_GTE_EVIDENCE_RESCUE", "false")
    assert ResponseCache()._key("hostel rules") == original


def test_response_cache_isolates_ranked_rescue(monkeypatch):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.delenv("AURA_RAG_RESCUE_RANKED_EVIDENCE", raising=False)
    original = ResponseCache()._key("hostel rules")
    monkeypatch.setenv("AURA_RAG_RESCUE_RANKED_EVIDENCE", "true")
    assert ResponseCache()._key("hostel rules") != original


def test_response_cache_isolates_lambda_cutoff(monkeypatch):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.delenv("AURA_GTE_PROMOTION_SCORE", raising=False)
    monkeypatch.setenv("RERANKER_MODE", "pinecone")
    pinecone = ResponseCache()._key("hostel rules")
    monkeypatch.setenv("RERANKER_MODE", "lambda")
    default = ResponseCache()._key("hostel rules")
    monkeypatch.setenv("AURA_GTE_PROMOTION_SCORE", "0.9")
    stricter = ResponseCache()._key("hostel rules")
    monkeypatch.setenv("AURA_GTE_LOOSE_SCORE", "0.84")
    assert len({pinecone, default, stricter, ResponseCache()._key("hostel rules")}) == 4


def test_response_cache_skips_redis_after_an_outage_then_retries(monkeypatch):
    from redis.exceptions import TimeoutError as RedisTimeout

    from pipeline.memory import response_cache

    now = [100.0]
    monkeypatch.setattr(response_cache.time, "monotonic", lambda: now[0])
    cache = ResponseCache()
    cache._r = MagicMock()
    cache._r.eval.side_effect = RedisTimeout("timed out")
    assert cache.get("hostel rules") is None
    assert cache.get("hostel rules") is None
    cache.set("hostel rules", {"answer": "A", "sources": ["S"]})
    assert cache._r.eval.call_count == 1

    now[0] += response_cache._RETRY_INTERVAL_S
    cache._r.eval.side_effect = None
    cache._r.eval.return_value = '{"answer": "A", "sources": ["S"]}'
    assert cache.get("hostel rules") == {"answer": "A", "sources": ["S"]}


def test_a_corrupt_cache_entry_does_not_disable_the_cache():
    cache = ResponseCache()
    cache._r = MagicMock()
    cache._r.eval.return_value = "not json"
    assert cache.get("one") is None
    cache._r.eval.return_value = '{"answer": "A", "sources": ["S"]}'
    assert cache.get("two") == {"answer": "A", "sources": ["S"]}


def _cache_at(monkeypatch, day):
    from datetime import datetime

    from pipeline.india_time import IST
    from pipeline.memory import response_cache

    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setattr(response_cache, "now_ist", lambda: datetime(2026, 12, day, 18, 0, tzinfo=IST))


@pytest.mark.parametrize("question,answer,kept", [
    ("What are the hostel rules?", "Visitors leave by 10 pm.", True),
    ("Hostel fee for BTech 2026?", "Rs 45,000, payable by 1 August 2026.", True),
    ("When is the next holiday?", "26 January 2027.", False),
    ("exam timetable", "It is on the notice board.", False),
    ("Who is the dean?", "Prof. Rao is currently the dean.", False),
    ("kal class hai?", "Yes.", False),
    ("How many days until convocation?", "12.", False),
    ("Is the library open?", "Yes, from 9 am to 11 pm.", False),
    ("convocation", "There are 12 days until the convocation.", False),
    ("gym", "It is open on Sunday.", False),
    ("wifi in the hostel", "The upgrade is in progress.", False),
    ("canteen", "Service is suspended.", False),
    ("open day", "It will be held in the auditorium.", False),
    ("Who is the dean of students?", "Prof. Rao.", True),
])
def test_an_answer_outlives_the_day_only_if_nothing_in_it_depends_on_the_day(monkeypatch, question, answer, kept):
    from pipeline.tests.helpers_nodes.fakes import FakeAnswerRedis

    _cache_at(monkeypatch, 26)
    cache = ResponseCache()
    cache._r = FakeAnswerRedis()
    cache.set(question, {"answer": answer, "sources": [{"path": "policies/hostel.md"}]})
    assert cache.get(question)["answer"] == answer
    # Six in the evening, so an answer for today only has six hours left.
    assert list(cache._r.ttls.values()) == [7 * 86400 if kept else 6 * 3600]
    _cache_at(monkeypatch, 27)
    assert (cache.get(question) is not None) == kept


@pytest.mark.parametrize("paths,kept", [
    (["policies/hostel.md"], True),
    (["data/academics/programs_of_study/btech.md", "faculty/rao.md"], True),
    (["policies/hostel.md", "news_articles/visit.md"], False),
    (["academics/academic_calendar/winter.md"], False),
    (["student_services/events.md"], False),
    (["notices/fees.md"], False), (["admissions/ug_admissions/btech.md"], False), ([None], False), (["doc.md"], False),
])
def test_only_answers_from_lasting_documents_outlive_the_day(monkeypatch, paths, kept):
    from pipeline.tests.helpers_nodes.fakes import FakeAnswerRedis

    _cache_at(monkeypatch, 26)
    cache = ResponseCache()
    cache._r = FakeAnswerRedis()
    cache.set("hostel rules", {"answer": "Visitors leave by 10 pm.", "sources": [{"path": path} for path in paths]})
    _cache_at(monkeypatch, 27)
    assert (cache.get("hostel rules") is not None) == kept


def test_an_answer_from_a_degraded_search_is_replaced_the_next_day(monkeypatch):
    from pipeline.tests.helpers_nodes.fakes import FakeAnswerRedis

    _cache_at(monkeypatch, 26)
    cache = ResponseCache()
    cache._r = FakeAnswerRedis()
    cache.set("hostel rules", {"answer": "Visitors leave by 10 pm.", "sources": [{"path": "policies/hostel.md"}]}, today_only=True)
    assert cache.get("hostel rules")
    _cache_at(monkeypatch, 27)
    assert cache.get("hostel rules") is None


def test_answers_with_a_warning_are_not_shared():
    from pipeline.generation.grounding_notices import MISSING_CITATIONS_NOTICE, UNSUPPORTED_FIGURES_NOTICE

    cache = ResponseCache()
    cache._r = MagicMock()
    for answer in ("", "Fee is Rs 5." + UNSUPPORTED_FIGURES_NOTICE, "Fee is Rs 5." + MISSING_CITATIONS_NOTICE):
        cache.set("fees", {"answer": answer, "sources": ["doc.md"]})
    cache._r.eval.assert_not_called()
