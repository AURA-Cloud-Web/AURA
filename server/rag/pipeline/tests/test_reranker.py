"""Tests for Lambda GTE reranker, fallback/circuit-breaker, excerpts, and temporal year extraction."""

import io
import json
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from pipeline.retrieval import lambda_reranker as provider, planned_retrieval as pr
from pipeline.retrieval.reranker import Reranker, extract_latest_year


@pytest.fixture
def lambda_client(monkeypatch):
    monkeypatch.setenv("RERANKER_MODE", "lambda")
    monkeypatch.setenv("PINECONE_API_KEY", "test")
    monkeypatch.setenv("BGE_LAMBDA_MAX_PASSAGES", "10")
    monkeypatch.setattr(pr, "_lambda_retry_at", 0)
    monkeypatch.setattr(pr, "_lambda_failures", 0)
    monkeypatch.setattr(pr, "_rerank_retry_at", 0)
    mock = Mock()
    monkeypatch.setattr(provider, "_get_client", lambda: mock)
    return mock


def _response(rows):
    return {"StatusCode": 200, "Payload": io.BytesIO(json.dumps({"results": rows}).encode())}


def _candidate(i):
    return {"id": str(i), "metadata": {"text": "intro " * 120 + "academic calendar dates",
                                      "title": "Calendar", "private_field": "unused"}}


def test_pinecone_rate_limit_does_not_retry_same_batch(monkeypatch):
    class RateLimited(Exception):
        status = 429

    client = Mock()
    client.inference.rerank.side_effect = RateLimited("Too many requests")
    monkeypatch.setattr(pr, "_get_pinecone_client", lambda: client)
    with pytest.raises(RateLimited):
        pr.hosted_rerank("academic dates", [_candidate(0)])
    assert client.inference.rerank.call_count == 1


# ── Lambda GTE reranker, fallback & circuit-breaker ──────────────────────────


def test_rerank_uses_excerpts_and_preserves_sources(lambda_client, monkeypatch):
    monkeypatch.setenv("BGE_LAMBDA_FUNCTION", "test-function")
    monkeypatch.setenv("BGE_LAMBDA_MAX_CHARS", "255")
    items = [_candidate(i) for i in range(13)]
    reply = _response([{"index": i, "relevance_score": i / 9} for i in range(10)])
    lambda_client.invoke.return_value = reply
    ranked, reason = pr.rank_candidates("academic dates", items)
    assert reason is None
    assert [c["id"] for c in ranked] == [str(i) for i in reversed(range(10))]
    assert all(math.isfinite(c["cross_score"]) for c in ranked)
    assert ranked[0]["metadata"] == items[9]["metadata"]
    assert "cross_score" not in items[9]
    args = lambda_client.invoke.call_args.kwargs
    assert args["FunctionName"] == "test-function"
    payload = json.loads(args["Payload"])
    assert set(payload) == {"query", "documents"}
    assert len(payload["documents"]) == 10
    assert all(len(d) <= 270 and "dates" in d and "unused" not in d for d in payload["documents"])
    assert reply["Payload"].closed


@pytest.mark.parametrize("rows", [
    [], [{"index": 0, "relevance_score": .8}] * 2,
    [{"index": 1, "relevance_score": .9}], [{"index": False, "relevance_score": .7}],
    *[[{"index": 0, "relevance_score": score}] for score in [True, "0.8", -1, 1.1, math.nan]],
])
def test_invalid_scores_use_pinecone_and_cool_down(lambda_client, monkeypatch, rows):
    items = [_candidate(0)]
    lambda_client.invoke.side_effect = lambda **kwargs: _response(rows)
    fallback = Mock(return_value=items)
    monkeypatch.setattr(pr, "hosted_rerank", fallback)
    for _ in range(3):
        assert pr.rank_candidates("dates", items) == (items, "lambda_fallback_pinecone")
    assert lambda_client.invoke.call_count == 2
    assert fallback.call_count == 3


def test_function_error_without_backup_preserves_fused_order(lambda_client, monkeypatch):
    monkeypatch.delenv("PINECONE_API_KEY")
    monkeypatch.setattr(pr, "quality_guards_enabled", lambda: False)
    lambda_client.invoke.return_value = dict(_response([]), FunctionError="Unhandled")
    ranked, reason = pr.rank_candidates("dates", [_candidate(0), _candidate(1)])
    assert reason == "lambda_unavailable"
    assert [c["id"] for c in ranked] == ["0", "1"]
    assert lambda_client.invoke.return_value["Payload"].closed


def test_timeout_rechecks_chat_budget(lambda_client, monkeypatch):
    lambda_client.invoke.side_effect = TimeoutError
    monkeypatch.setattr(pr, "_rerank_http_timeout", Mock(side_effect=[1, None]))
    fallback = Mock()
    monkeypatch.setattr(pr, "hosted_rerank", fallback)
    assert pr.rank_candidates("dates", [_candidate(0)])[1] == "lambda_unavailable"
    fallback.assert_not_called()


def test_lambda_gets_eight_seconds_and_leaves_time_for_pinecone(lambda_client, monkeypatch):
    monkeypatch.setattr(pr.time, "monotonic", Mock(return_value=1000.0))
    waits = []

    def call(pool, slots, prov, query, candidates, timeout, **kwargs):
        waits.append(timeout)
        if len(waits) == 1:
            pr.time.monotonic.return_value += timeout
            raise TimeoutError
        return candidates
    monkeypatch.setattr(pr, "_bounded_call", call)
    assert pr.rank_candidates("dates", [_candidate(0)])[1] == "lambda_fallback_pinecone"
    assert waits == [provider.LAMBDA_TIMEOUT_SECONDS, 2] == [8, 2]


def test_expired_budget_skips_all_providers(lambda_client, monkeypatch):
    from pipeline import model_call_budget

    monkeypatch.setattr(model_call_budget, "remaining_seconds",
                        Mock(side_effect=model_call_budget.ModelBudgetExceeded("expired")))
    backup = Mock()
    monkeypatch.setattr(pr, "hosted_rerank", backup)
    assert pr.rank_candidates("dates", [_candidate(0)])[1] == "reranker_budget_skip"
    lambda_client.invoke.assert_not_called()
    backup.assert_not_called()


def test_lambda_saturation_uses_separate_pinecone_workers(lambda_client, monkeypatch):
    slots = Mock()
    slots.acquire.return_value = False
    monkeypatch.setattr(pr, "_lambda_slots", slots)
    monkeypatch.setattr(pr, "hosted_rerank", Mock(return_value=[_candidate(0)]))
    assert pr.rank_candidates("dates", [_candidate(0)])[1] == "lambda_fallback_pinecone"
    lambda_client.invoke.assert_not_called()
    assert pr._lambda_retry_at == 0 and pr._lambda_failures == 0
    slots.acquire.assert_called_once_with(timeout=3.5)


def test_short_budget_does_not_spend_the_call_time_waiting(lambda_client, monkeypatch):
    slots = Mock()
    slots.acquire.return_value = False
    monkeypatch.setattr(pr, "_lambda_slots", slots)
    monkeypatch.setattr(pr, "_rerank_http_timeout", Mock(return_value=3))
    monkeypatch.setattr(pr, "hosted_rerank", Mock(return_value=[_candidate(0)]))
    pr.rank_candidates("dates", [_candidate(0)])
    slots.acquire.assert_called_once_with(timeout=.25)


def test_third_part_waits_for_a_lambda_slot(lambda_client, monkeypatch):
    """Three parts share two slots. All three must be reranked by Lambda."""
    lock, running, peak = threading.Lock(), [0], [0]

    def invoke(**_):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(.5)
        with lock:
            running[0] -= 1
        return _response([{"index": 0, "relevance_score": .9}])
    lambda_client.invoke.side_effect = invoke
    backup = Mock()
    monkeypatch.setattr(pr, "hosted_rerank", backup)
    with ThreadPoolExecutor(3) as parts:
        results = list(parts.map(lambda i: pr.rank_candidates(f"part {i}", [_candidate(0)]), range(3)))
    assert [reason for _, reason in results] == [None] * 3
    assert peak[0] == 2
    backup.assert_not_called()


def test_success_resets_consecutive_failures(lambda_client, monkeypatch):
    items = [_candidate(0)]
    lambda_client.invoke.side_effect = [TimeoutError(), _response([{"index": 0, "relevance_score": .9}]),
                                        TimeoutError()]
    monkeypatch.setattr(pr, "hosted_rerank", Mock(return_value=items))
    assert pr.rank_candidates("dates", items)[1] == "lambda_fallback_pinecone"
    assert pr.rank_candidates("dates", items)[1] is None
    assert pr.rank_candidates("dates", items)[1] == "lambda_fallback_pinecone"
    assert pr._lambda_failures == 1 and pr._lambda_retry_at == 0


def test_pinecone_outage_does_not_disable_lambda(lambda_client, monkeypatch):
    monkeypatch.setattr(pr, "_rerank_retry_at", math.inf)
    backup = Mock()
    monkeypatch.setattr(pr, "hosted_rerank", backup)
    lambda_client.invoke.side_effect = [TimeoutError(), _response([{"index": 0, "relevance_score": .8}])]
    assert pr.rank_candidates("dates", [_candidate(0)])[1] == "reranker_cooldown"
    assert pr.rank_candidates("dates", [_candidate(0)])[1] is None
    backup.assert_not_called()


def test_lambda_wait_is_bounded_and_charged_to_deadline(monkeypatch):
    slots, pool = Mock(), Mock()
    slots.acquire.return_value = True
    monkeypatch.setattr(pr, "time", Mock(monotonic=Mock(side_effect=[10., 10.125])))
    pr._bounded_call(pool, slots, Mock(), "q", [], 6, wait=True, max_wait=.25)
    slots.acquire.assert_called_once_with(timeout=.25)
    pool.submit.return_value.result.assert_called_once_with(timeout=5.875)


def test_queue_timeout_never_starts_late_provider_call(monkeypatch):
    slots, pool = Mock(), Mock()
    slots.acquire.return_value = True
    monkeypatch.setattr(pr, "time", Mock(monotonic=Mock(side_effect=[10., 10.2])))
    with pytest.raises(pr._RerankBusy):
        pr._bounded_call(pool, slots, Mock(), "q", [], .1, wait=True, max_wait=.25)
    slots.acquire.assert_called_once_with(timeout=.1)
    slots.release.assert_called_once()
    pool.submit.assert_not_called()


# ── Excerpts, shortlist, legacy rerank & GTE bonuses ─────────────────────────


def test_excerpts_preserve_body_instead_of_repeated_metadata():
    title = "Information Systems and Operations Management"
    meta = {
        "title": title, "h1": title, "h2": "Specialization",
        "text": (f"Document Title: {title}\nH1: {title}\nH2: Specialization\n\n"
                 "Distributed systems, scheduling and resource allocation."),
    }
    excerpt, = provider.excerpts(f"What is the specialization of {title}?", [{"metadata": meta}])
    assert excerpt.count(title) == 1
    assert "Specialization" in excerpt and "Distributed systems" in excerpt


def test_excerpts_keep_long_section_and_value_after_field():
    title = "Continuing education programmes"
    heading = "Which campus is hosting the training course this summer in West Hall?"
    passage = {"title": title, "h3": heading, "text": f"Document Title: {title}\nH3: {heading}\n\nArrival at noon."}
    fee = {"title": title, "text": "Introduction " * 16 + "Course fee: **4,500** " + "Details " * 70}
    section, value = provider.excerpts("Where is the course and what is the course fee?",
                                       [{"metadata": passage}, {"metadata": fee}])
    assert "West Hall" in section and "Course fee: 4,500" in value and max(len(section), len(value)) <= 255


def test_answer_window_keeps_duration_even_when_title_repeats_query():
    title = "Training in network administration"
    meta = {"title": title, "text": "Overview " * 60 + "Programme length is six months."}
    excerpt, = provider.excerpts(f"How long is {title}?", [{"metadata": meta}])
    assert "six months" in excerpt


def test_shortlist_maps_promoted_passage_back_to_source(lambda_client):
    pool = [_candidate(i) for i in range(10)]
    match = {"id": "late", "metadata": {"title": "Library renewals", "text": "Renewal terms"}}
    items = pool + [match]
    lambda_client.invoke.return_value = _response([{"index": i, "relevance_score": i / 9} for i in range(10)])
    ranked = provider.lambda_rerank("library renewals", items)
    assert ranked[0]["id"] == "late"
    assert ranked[1:] and {c["id"] for c in ranked[1:]} == {str(i) for i in range(9)}
    assert items == pool + [match]
    assert len(json.loads(lambda_client.invoke.call_args.kwargs["Payload"])["documents"]) == 10


def test_shortlist_preserves_entity_and_limits_lookahead():
    pool = [_candidate(i) for i in range(10)]
    match = {"id": "late", "metadata": {"title": "Library renewals", "text": "Renewal terms"}}
    assert provider._shortlist("library renewals", pool + [_candidate(i) for i in range(10, 20)] + [match]) == pool
    pool[-1]["entity_match"] = True
    assert provider._shortlist("library renewals", pool + [match]) == pool


def test_legacy_lambda_never_compares_unscored_hits_with_model_scores(lambda_client):
    items = [_candidate(i) for i in range(15)]
    items[-1]["score"] = 1.0
    lambda_client.invoke.return_value = _response(
        [{"index": i, "relevance_score": .001 * (i + 1)} for i in range(10)]
    )
    ranked = Reranker().rerank("dates", items, {})
    assert {c["id"] for c in ranked} == {str(i) for i in range(10)}
    assert all(c["cross_score"] is None for c in ranked)


def test_legacy_full_fallback_keeps_candidates(lambda_client, monkeypatch):
    monkeypatch.delenv("PINECONE_API_KEY")
    lambda_client.invoke.side_effect = TimeoutError()
    items = [_candidate(i) for i in range(15)]
    ranked = Reranker().rerank("dates", items, {})
    assert len(ranked) == len(items) and all(c["cross_score"] is None for c in ranked)


@pytest.mark.parametrize("limit,chars,count,size", [
    ("20", "512", 20, 512),
    ("500", "9000", 20, 1600),
    ("invalid", "-1", 10, 255),
    ("invalid", "invalid", 10, 400),
])
def test_lambda_inference_budget(lambda_client, monkeypatch, limit, chars, count, size):
    monkeypatch.setenv("BGE_LAMBDA_MAX_PASSAGES", limit)
    monkeypatch.setenv("BGE_LAMBDA_MAX_CHARS", chars)
    items = [_candidate(i) for i in range(24)]
    for item in items:
        item["metadata"]["text"] = "long passage " * 200
    lambda_client.invoke.return_value = _response([{"index": i, "relevance_score": .8} for i in range(count)])
    assert len(provider.lambda_rerank("dates", items)) == count
    docs = json.loads(lambda_client.invoke.call_args.kwargs["Payload"])["documents"]
    assert len(docs) == count and all(len(doc) == size for doc in docs)


@pytest.mark.parametrize(("field", "separator"), [
    ("Funding Agency", " - "), ("Duration", ": "), ("Desired Skills", " – "),
])
def test_preserve_subject_and_requested_field(field, separator):
    name = "Early warning systems for urban flooding"
    key = field.split()[-1] if field.startswith("Desired") else field
    question = f"What {key} are needed for {name}?" if key == "Skills" else f"What is the {key} of {name}?"
    text = name + ". " + "Background. " * 70 + field + separator + "Unique value. " + "Notes. " * 50
    excerpt, = provider.excerpts(question, [{"metadata": {"title": "Projects", "text": text}}])
    assert name in excerpt and key + separator + "Unique value" in excerpt and len(excerpt) <= 255


def test_gte_uses_twenty_and_preserves_weakly_scored_evidence(lambda_client, monkeypatch):
    monkeypatch.setenv("BGE_LAMBDA_MAX_PASSAGES", "20")
    items = [_candidate(i) for i in range(20)]
    lambda_client.invoke.return_value = _response([
        {"index": i, "relevance_score": .99 if i == 19 else .001} for i in range(20)
    ])
    ranked = Reranker().rerank("academic calendar dates", items, {})
    assert len(ranked) == 20
    assert len(json.loads(lambda_client.invoke.call_args.kwargs["Payload"])["documents"]) == 20
    assert all(c["fallback_relevance_score"] > 0 for c in ranked)
    assert ranked[0]["id"] == "0" and ranked[-1]["gte_bonus"] == .1


@pytest.mark.parametrize("value,expected", [
    (None, .88), ("0.9", .9), ("1.1", 1.1), ("invalid", .88), ("nan", .88), ("0", .88), ("90", .88),
])
def test_gte_promotion_score_setting(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("AURA_GTE_PROMOTION_SCORE", raising=False)
    else:
        monkeypatch.setenv("AURA_GTE_PROMOTION_SCORE", value)
    assert provider.gte_promotion_score() == expected
    below, at = provider.gte_rank_bonus([{"relevance_score": expected - .001}, {"relevance_score": expected}])
    assert below["gte_bonus"] == 0 and at["gte_bonus"] > 0


def test_gte_promotion_threshold_and_ties():
    hits = [{"relevance_score": v} for v in (.98, .98, .88, .87)]
    assert [c["gte_bonus"] for c in provider.gte_rank_bonus(hits)] == [.1, .1, .1 / 3, 0]


def test_rank_fusion_preserves_selected_set_and_strong_matches():
    selected = [
        {"id": i, "fallback_relevance_score": strength, "gte_bonus": bonus}
        for i, (strength, bonus) in enumerate([(1, 0), (.8, 0), (.8, .1), (.4, .05)])
    ]
    assert [hit["id"] for hit in provider.fuse_selected(selected)] == [0, 2, 1, 3]
    assert [hit["id"] for hit in selected] == [0, 1, 2, 3]


def test_gte_keeps_confident_leader_even_on_a_lexical_tie():
    selected = [{"id": 1, "relevance_score": .8, "gte_bonus": 0}, {"id": 2, "relevance_score": .8, "gte_bonus": .1}]
    assert provider.fuse_selected(selected) == selected


def test_parallel_preserves_handler_batches_scores_and_global_ties(lambda_client, monkeypatch):
    monkeypatch.setenv("BGE_LAMBDA_MAX_PASSAGES", "20")
    docs = [str(i).zfill(2) + "x" * ((i * 7) % 11) for i in range(20)]
    monkeypatch.setattr(provider, "excerpts", lambda *a, **kw: docs)
    barrier = threading.Barrier(2)
    batches = []

    def invoke(**kw):
        data = json.loads(kw["Payload"])["documents"]
        if len(data) < 20:
            barrier.wait(timeout=3)
        order = sorted(range(len(data)), key=lambda i: len(data[i]))
        batches.extend(tuple(data[j] for j in order[i:i+4]) for i in range(0, len(data), 4))
        return _response([{"index": j, "relevance_score": (int(data[j][:2]) % 5) / 4}
                          for j in reversed(order)])

    lambda_client.invoke.side_effect = invoke
    items = [_candidate(i) for i in range(20)]
    monkeypatch.delenv("AURA_GTE_PARALLEL", raising=False)
    baseline = provider.lambda_rerank("dates", items)
    assert lambda_client.invoke.call_count == 1
    original = sorted(batches)
    batches.clear()
    monkeypatch.setenv("AURA_GTE_PARALLEL", "true")
    assert provider.lambda_rerank("dates", items) == baseline
    assert lambda_client.invoke.call_count == 3 and sorted(batches) == original


def test_parallel_partial_response_uses_whole_fallback(lambda_client, monkeypatch):
    monkeypatch.setenv("BGE_LAMBDA_MAX_PASSAGES", "20")
    monkeypatch.setenv("AURA_GTE_PARALLEL", "true")

    def invoke(**kw):
        n = len(json.loads(kw["Payload"])["documents"])
        return _response([{"index": i, "relevance_score": .9} for i in range(n if n == 12 else 7)])

    lambda_client.invoke.side_effect = invoke
    fallback = Mock(return_value=[])
    monkeypatch.setattr(pr, "hosted_rerank", fallback)
    items = [_candidate(i) for i in range(20)]
    assert pr.rank_candidates("dates", items) == ([], "lambda_fallback_pinecone")
    fallback.assert_called_once_with("dates", items)


def test_parallel_small_pool_stays_single(lambda_client, monkeypatch):
    monkeypatch.setenv("AURA_GTE_PARALLEL", "true")
    lambda_client.invoke.return_value = _response([{"index": 0, "relevance_score": .8}])
    assert len(provider.lambda_rerank("dates", [_candidate(0)])) == 1
    assert lambda_client.invoke.call_count == 1


def test_latency_benchmark_counts_failures_and_mismatches(monkeypatch):
    from eval import benchmark_gte_latency as bench

    order = []

    def score(query, docs, parallel):
        order.append(parallel)
        if query == "timeout" and parallel:
            raise TimeoutError()
        return [float(parallel)] * len(docs)

    monkeypatch.setattr(bench, "_score_documents", score)
    report = bench.compare([("timeout", ["test"] * 20), ("mismatch", ["test"] * 20)], 2)
    assert order == [False, True, True, False]
    assert report["paired"] == report["score_mismatches"] == 1
    assert report["parallel"]["errors"] == 1 and report["single"]["completed"] == 2


# ── Temporal version-year extraction ─────────────────────────────────────────


@pytest.mark.parametrize(("metadata", "expected"), [
    ({"document_year": "2026", "text": "founded in 2019"}, 2026),
    ({"title": "Fee Structure 2025-26"}, 2025),
    ({"title": "Curriculum 2025-2026"}, 2025),
    ({"h2": "Academic Calendar 2026-27"}, 2026),
    ({"title": "Roster 2019 revised 2024"}, 2024),
    ({"title": "Academic Regulations", "text": "Students admitted in 2019 will graduate in 2028."}, None),
    ({"title": "Hostel Rules", "text": "No years mentioned here."}, None),
])
def test_extract_latest_year(metadata, expected):
    assert extract_latest_year(metadata) == expected
