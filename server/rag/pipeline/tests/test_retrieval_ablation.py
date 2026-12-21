"""Labelling and metrics for the retrieval comparison; no corpus, network or models."""

import json
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[2] / "eval"
if str(EVAL) not in sys.path:
    sys.path.insert(0, str(EVAL))

from answer_audit_scoring import contains, normalise  # noqa: E402
from retrieval_ablation import labels, metrics  # noqa: E402
from retrieval_ablation.report import render  # noqa: E402


def _gold(*entries):
    return [{"needed": needed, "options": [{"text": t, "chunk_ids": ids} for t, ids in options]}
            for needed, options in entries]


def _row(chunk_id, path, text, auth="['public']"):
    return {"chunk_id": chunk_id, "relative_path": path, "text": text, "authorization": auth}


def _roles(role):
    return {"guest": ["public"], "faculty_general": ["public", "faculty"]}[role]


def test_coverage_rank_needs_every_fact():
    gold = _gold((1, [("a", ["c1"])]), (1, [("b", ["c7", "c3"])]))
    assert metrics.coverage_rank(["x", "c3", "c1"], gold) == 3
    assert metrics.coverage_rank(["c1", "x"], gold) is None
    assert metrics.first_hit_rank(["x", "c3"], gold) == 2


def test_at_least_entry_needs_that_many_distinct_options():
    gold = _gold((2, [("a", ["c1"]), ("b", ["c2"]), ("c", ["c3"])]))
    assert metrics.coverage_rank(["c1", "z", "c3"], gold) == 3
    assert metrics.coverage_rank(["c1", "z"], gold) is None


def test_ndcg_is_one_for_ideal_order_and_lower_otherwise():
    gold = _gold((1, [("a", ["c1", "c2"])]))
    assert metrics.ndcg_at(["c1", "c2", "x"], gold, 10) == 1.0
    assert 0 < metrics.ndcg_at(["x", "c1"], gold, 10) < 1


def test_reached_model_requires_fact_text_in_rendered_body():
    gold = _gold((1, [("90 credits", ["c1"])]))
    assert metrics.reached_model(gold, ["c1"], {"c1": normalise("Foundation: 90 credits.")}, contains) == 1
    assert metrics.reached_model(gold, ["c1"], {"c1": normalise("Foundation courses ...")}, contains) == 0
    assert metrics.reached_model(gold, ["c1"], None, contains) == 1  # rendering not matched: selection counts
    assert metrics.reached_model(gold, ["c9"], None, contains) == 0


def _record(pool_rank, context_rank, reached, route="search"):
    return {"facts_total": 1, "facts_reached": reached, "route": route,
            "stages": {"pool": {"coverage_rank": pool_rank}, "context": {"coverage_rank": context_rank}}}


def test_loss_is_attributed_to_the_first_stage_that_lost_the_evidence():
    assert metrics.attribute(_record(3, 1, 1)) == "reached_model"
    assert metrics.attribute(_record(None, None, 0)) == "search"
    assert metrics.attribute(_record(3, None, 0)) == "selection"
    assert metrics.attribute(_record(3, 1, 0)) == "rendering"
    assert metrics.attribute(_record(None, None, 0, route="direct")) == "direct_route_miss"


def test_resolve_finds_gold_by_fact_document_and_role():
    rows = [
        _row("c1", "data/a.md", "Minimum CPI of 6.5 is required."),
        _row("c2", "data/b.md", "Minimum CPI of 6.5 elsewhere."),
        _row("c3", "data/a.md", "CPI 6.5 for staff", auth="['faculty']"),
    ]
    case = {"id": "q", "kind": "answer", "role": "guest", "question": "?", "document_match": "exact",
            "documents": ["data/a.md"], "facts": [{"needed": 1, "options": ["6.5"]}]}
    kept, excluded = labels.resolve([case], rows, _roles)
    assert excluded == []
    assert kept[0]["gold"][0]["options"][0]["chunk_ids"] == ["c1"]  # other document and faculty-only excluded
    assert kept[0]["label_quality"] == "strict"


def test_resolve_explains_exclusions():
    rows = [_row("c1", "data/a.md", "Faculty only: 6.5", auth="['faculty']")]
    base = {"kind": "answer", "role": "guest", "question": "?", "document_match": "exact", "documents": ["data/a.md"]}
    hidden = {**base, "id": "h", "facts": [{"needed": 1, "options": ["6.5"]}]}
    absent = {**base, "id": "a", "facts": [{"needed": 1, "options": ["7.5"]}]}
    missing = {**base, "id": "m", "documents": ["data/none.md"], "facts": [{"needed": 1, "options": ["6.5"]}]}
    _, excluded = labels.resolve([hidden, absent, missing], rows, _roles)
    assert {e["id"]: e["reason"] for e in excluded} == {
        "h": "gold_not_visible_to_role", "a": "fact_not_found_verbatim", "m": "expected_document_not_in_corpus"}


def test_generic_markers_are_marked_loose():
    rows = [_row(f"c{i}", "data/a.md", "January, 2026") for i in range(labels.LOOSE_GOLD + 1)]
    case = {"id": "q", "kind": "answer", "role": "guest", "question": "?", "document_match": "exact",
            "documents": ["data/a.md"], "facts": [{"needed": 1, "options": ["January, 2026"]}]}
    kept, _ = labels.resolve([case], rows, _roles)
    assert kept[0]["label_quality"] == "loose"


def test_bundle_authorization_text_is_parsed():
    assert labels.labels_of({"authorization": "['faculty', 'student']"}) == {"faculty", "student"}
    assert labels.labels_of({"authorization": ["guest"]}) == {"public"}


def test_load_cases_reads_the_three_audit_sets_without_follow_ups_or_trick_questions():
    cases = labels.load_cases()
    ids = {c["id"] for c in cases}
    assert len(ids) == len(cases)
    assert {c["source"] for c in cases} == {
        "verified_audit_dataset", "answer_audit_questions", "answer_audit_unseen_questions"}
    audit = {c["id"]: c for c in json.loads((EVAL / "answer_audit_questions.json").read_text(encoding="utf-8"))["cases"]}
    for case in cases:
        if case["source"] == "answer_audit_questions":
            assert not audit[case["id"]].get("history")
        if case["kind"] == "answer":
            assert case["facts"] and case["documents"]


def _candidates():
    return [{"id": "a", "multi_query_score": 0.2, "metadata": {"text": "Hostel residents return by midnight."}}]


def test_simulated_outage_takes_productions_unavailable_path_and_restores(monkeypatch):
    from pipeline.retrieval import planned_retrieval as module
    from retrieval_ablation.run_ablation import reranker_faults

    originals = (module.lambda_rerank, module._bounded_hosted_rerank, module._rerank_http_timeout)
    monkeypatch.setenv("RERANKER_MODE", "lambda")
    monkeypatch.setenv("PINECONE_API_KEY", "test-only")
    with reranker_faults("down"):
        _, reason = module.rank_candidates("hostel curfew", _candidates())
        assert reason == "reranker_unavailable"
        _, reason = module.rank_candidates("hostel curfew", _candidates())
        assert reason == "reranker_cooldown"
    assert (module.lambda_rerank, module._bounded_hosted_rerank, module._rerank_http_timeout) == originals
    assert module._rerank_retry_at == 0.0 and module._lambda_failures == 0


def test_simulated_timeout_leaves_no_time_for_the_backup(monkeypatch):
    from pipeline.retrieval import planned_retrieval as module
    from retrieval_ablation.run_ablation import reranker_faults

    monkeypatch.setenv("RERANKER_MODE", "lambda")
    monkeypatch.setenv("PINECONE_API_KEY", "test-only")
    calls = []
    monkeypatch.setattr(module, "_bounded_hosted_rerank", lambda *a, **k: calls.append(a))
    with reranker_faults("timeout"):
        assert module._rerank_http_timeout(module.LAMBDA_TIMEOUT_SECONDS) == module.LAMBDA_TIMEOUT_SECONDS
        assert module._rerank_http_timeout(6.0) is None
        _, reason = module.rank_candidates("hostel curfew", _candidates())
    assert reason == "lambda_unavailable"
    assert calls == []  # the backup was never called


def test_real_lambda_run_can_block_the_pinecone_backup():
    from pipeline.retrieval import planned_retrieval as module
    from retrieval_ablation.run_ablation import reranker_faults

    lambda_call = module.lambda_rerank
    with reranker_faults("", block_pinecone_backup=True):
        assert module.lambda_rerank is lambda_call
        with pytest.raises(RuntimeError):
            module._bounded_hosted_rerank("q", [], 1.0)


def _case_record(kind, loss=None, reached=1, quality="strict", route="search", ctx=("c1",)):
    stage = {"coverage_rank": 2, "first_hit_rank": 1, "ndcg@10": 1.0, "size": 30}
    record = {"id": "x", "kind": kind, "label_quality": quality, "elapsed_ms": 10, "route": route,
              "stages": {"pool": stage, "reranked": stage, "context": {"ids": list(ctx), "coverage_rank": 1}},
              "lanes": {"lexical": stage}, "rerank_status": "reranker_disabled"}
    if kind == "answer":
        record.update(facts_total=1, facts_reached=reached, loss=loss or "reached_model")
    return record


def test_summary_and_report_render():
    records = [_case_record("answer"), _case_record("answer", loss="selection", reached=0, ctx=()),
               _case_record("no_answer", quality="control", ctx=()), {"id": "e", "kind": "answer", "error": "boom"}]
    records[1]["gold_drop_reasons"] = ["no_word_match"]
    summary = metrics.summarise(records)
    assert summary["cases"]["errors"] == 1 and summary["cases"]["answerable"] == 2
    assert summary["reached_model"]["all_facts"] == 0.5
    assert summary["loss"] == {"reached_model": 1, "selection": 1}
    assert summary["selection_drop_reasons"] == {"no_word_match": 1}
    assert summary["controls_empty_evidence"] == 1.0
    run = {"corpus_version": "v", "deployed_corpus_version": "v", "plan": "p",
           "cases": {"answerable": 2, "strict": 2, "no_answer_controls": 1, "excluded": {}},
           "modes": {"bm25": {"reranker_mode": "off", "summary": summary}}}
    text = render(run)
    assert "| bm25 | 1 | 0 | 1 | 0 | 0 |" in text
