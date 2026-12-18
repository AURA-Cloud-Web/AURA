"""Offline provider-shaped answers exercise the Phase 5 candidate guards."""
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from pipeline import india_time
from pipeline.generation import answer_generator as ag
from pipeline.generation.grounding_notices import (
    MISSING_CITATIONS_NOTICE, UNSUPPORTED_FIGURES_NOTICE, unsupported_amounts, unsupported_dates,
)
from pipeline.memory.response_cache import ResponseCache
from pipeline.retrieval.context_builder import ContextBuilder

CONTEXT = ('<context><doc id="1" scraped_date="2026-11-14">'
           'Resource Centre capacity: 450 users. Fee: Rs. 1,85,000. '
           'Holiday: 15 November 2026.</doc></context>')


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("raw,notice,ids", [
    ("Capacity is 450 users. [1]", "", {1}),
    ("Capacity is 450 users.", MISSING_CITATIONS_NOTICE, set()),
    ("Capacity is 450 users. [99]", MISSING_CITATIONS_NOTICE, set()),
    ("Fee is Rs. 2,10,000. [1]", UNSUPPORTED_FIGURES_NOTICE, {1}),
    ("Deadline is 14 November 2026. [1]", UNSUPPORTED_FIGURES_NOTICE, {1}),
    ("Holiday: 16 November 2026. [1]", UNSUPPORTED_FIGURES_NOTICE, {1}),
    ("Holiday: 2026-11-15. [1]", "", {1}),
    ("Fee is Rs. 185000. [1]", "", {1}),
    ("I could not find that information in the available university data.", "", set()),
    ("Which programme do you mean?", "", set()),
])
def test_grounding_notice_and_citations_match_buffered_and_streaming(monkeypatch, streaming, raw, notice, ids):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("AURA_TOKENIZE_ENABLED", "0")
    captured = []
    def create(**kwargs):
        captured.append(kwargs)
        if kwargs.get("stream"):
            return [NS(choices=[NS(delta=NS(content=c), finish_reason=None)]) for c in raw]
        return NS(choices=[NS(message=NS(content=raw), finish_reason="stop")])
    client = NS(chat=NS(completions=NS(create=create)), base_url="https://provider.invalid")
    monkeypatch.setattr(ag.InferenceRouter, "call_with_rotation", lambda fn, **kw: fn(client))
    gen = ag.AnswerGenerator()
    monkeypatch.setattr(gen, "_budget_max_tokens", lambda *a, **kw: 256)
    deltas = []
    answer = gen.generate("Capacity and fees?", CONTEXT, None,
                          on_delta=deltas.append if streaming else None)
    assert len(captured) == 1  # Diagnostics cannot consume a third completion.
    assert ag.extract_cited_ids(answer) == ids
    if notice:
        assert notice in answer
    else:
        assert "Caution:" not in answer
    if streaming:
        assert "".join(deltas) == ag.strip_sources_marker(answer)
        assert "[Sources:" not in "".join(deltas)


def test_current_date_is_ist_and_next_holiday_prompt_is_grounded(monkeypatch):
    fixed = datetime(2026, 11, 14, 20, 0, tzinfo=timezone.utc).astimezone(india_time.IST)
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setattr(ag, "now_ist", lambda: fixed)
    captured = {}
    def create(**kwargs):
        captured.update(kwargs)
        return NS(choices=[NS(message=NS(content="Holiday: 15 November 2026. [1]"))])
    client = NS(chat=NS(completions=NS(create=create)), base_url="https://provider.invalid")
    monkeypatch.setattr(ag.InferenceRouter, "call_with_rotation", lambda fn, **kw: fn(client))
    gen = ag.AnswerGenerator()
    monkeypatch.setattr(gen, "_budget_max_tokens", lambda *a, **kw: 256)
    gen.generate("When is the next holiday?", CONTEXT, None)
    prompt = captured["messages"][-1]["content"]
    assert "2026-11-15 (Sunday, IST / UTC+05:30)" in prompt
    assert "no future date is found" in prompt
    assert prompt.index("Resource Centre capacity: 450") < prompt.index("QUESTION:") < prompt.index("Before finishing")


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("guards", ["true", "false"])
def test_undated_capacity_conflict_keeps_fetch_dates_only_in_note(monkeypatch, streaming, guards):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", guards)
    chunks = [{"metadata": {"title": title, "relative_path": title + ".md", "text": text,
                            "document_year": 2026, "scraped_date": date}} for title, text, date in [
        ("Resource Centre", "Capacity is 450 users.", "2026-06-01"),
        ("Faculty Handbook", "Capacity is about 300 users.", "2026-05-31"),
    ]]
    context = ContextBuilder().build(chunks)["context"]
    assert "rule_year=" not in context
    raw = "The Resource Centre lists 450 users [1]. The handbook lists about 300 [2]."
    def create(**kwargs):
        prompt = kwargs["messages"][-1]["content"]
        assert "2026-06-01" not in prompt and "2026-05-31" not in prompt
        assert "450 users" in prompt and "300 users" in prompt
        if streaming:
            return [NS(choices=[NS(delta=NS(content=raw), finish_reason="stop")])]
        return NS(choices=[NS(message=NS(content=raw), finish_reason="stop")])
    client = NS(chat=NS(completions=NS(create=create)), base_url="https://provider.invalid")
    monkeypatch.setattr(ag.InferenceRouter, "call_with_rotation", lambda fn, **kw: fn(client))
    generator = ag.AnswerGenerator()
    monkeypatch.setattr(generator, "_budget_max_tokens", lambda *args, **kw: 256)
    answer = generator.generate("Capacity?", context, None, on_delta=(lambda delta: None) if streaming else None)
    assert ag.extract_cited_ids(answer) == {1, 2}
    assert "sources fetched as of 2026-06-01, 2026-05-31" in answer
    assert "Caution:" not in answer


@pytest.mark.parametrize("fields,expected", [
    ({"title": "Admissions 2026"}, "2026"),
    ({"title": "Report 2024–2025"}, "2024-2025"),
    ({"relative_path": "reports/annual_report_24_25.md"}, "2024-25"),
    ({"academic_year": "2023-24"}, "2023-24"),
    ({"title": "Handbook", "text": "The building opened in 2026."}, ""),
])
@pytest.mark.parametrize("guards", ["true", "false"])
def test_rule_year_matching_fetch_year_needs_a_source_label(monkeypatch, fields, expected, guards):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", guards)
    metadata = {"document_year": 2026, "scraped_date": "2026-05-30", **fields}
    assert ContextBuilder._rule_year_from_metadata(metadata) == expected


def test_verified_source_year_without_fetch_date_is_labelled_correctly(monkeypatch):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    assert ag.build_data_period_note('<doc id="1" rule_year="2025">x</doc>', {1}) == "Data period: source year 2025."


def test_india_clock_crosses_year_before_utc(monkeypatch):
    class Clock:
        @staticmethod
        def now(tz):
            return datetime(2026, 12, 31, 20, 0, tzinfo=timezone.utc).astimezone(tz)
    monkeypatch.setattr(india_time, "datetime", Clock)
    assert india_time.now_ist().date().isoformat() == "2027-01-01"


def test_guards_are_opt_in_and_do_not_claim_to_recover_missing_citations(monkeypatch):
    monkeypatch.delenv("AURA_RAG_QUALITY_GUARDS", raising=False)
    gen = ag.AnswerGenerator()
    assert gen._clean_citations("Capacity is 450 users.") == "Capacity is 450 users."


def test_buffered_comma_whitespace_matches_stream_sanitizer():
    text = "A fact [1 , 2]."
    sanitizer = ag._StreamSanitizer()
    visible = "".join(sanitizer.feed(c) for c in text) + sanitizer.flush()
    buffered = ag.AnswerGenerator.__new__(ag.AnswerGenerator)._clean_citations(text)
    assert ag.extract_cited_ids(buffered) == {1, 2} == sanitizer.cited
    assert ag.strip_sources_marker(buffered) == visible


@pytest.mark.parametrize("start,end", [(8, 8), (8, 12), (None, None)])
def test_builder_uses_ingested_locations_without_file_reads(monkeypatch, start, end):
    metadata = {"title": "Resource Centre", "relative_path": "data/infrastructure/resource_centre.md",
                "text": "Resource Centre capacity is 450 users.", "start_line": start, "end_line": end}
    original = dict(metadata)
    # Token-budget construction is completed before forbidding source reads.
    builder = ContextBuilder()
    from pipeline.token_budget import TokenBudget
    TokenBudget.from_env(discover=False)
    monkeypatch.setattr("builtins.open", Mock(side_effect=AssertionError("Source scan")))
    built = builder.build([{"metadata": metadata}])
    assert built["sources"][0]["start_line"] == start
    assert built["sources"][0]["end_line"] == end
    assert metadata == original


def test_figure_caution_uses_cited_body_not_fetch_dates_or_uncited_documents():
    context = CONTEXT + '<doc id="2">Capacity: 999 users.</doc>'
    gen = ag.AnswerGenerator.__new__(ag.AnswerGenerator)
    assert gen._grounding_notice("Capacity: 999 users.", context, {1}, True) == UNSUPPORTED_FIGURES_NOTICE
    assert gen._grounding_notice("Deadline: 14 November 2026.", context, {1}, True) == UNSUPPORTED_FIGURES_NOTICE
    assert gen._grounding_notice("Rephrased answer.", context, set(), False) == ""


@pytest.mark.parametrize("answer,evidence,missing", [
    ("15 Nov 2026", "2026-11-15", False),
    ("November 15, 2026", "15 November 2026", False),
    ("16/11/2026", "15/11/2026", True),
    ("15 November", "16 November", True),
])
def test_dates_compare_complete_values(answer, evidence, missing):
    assert unsupported_dates(answer, evidence) is missing


@pytest.mark.parametrize("answer,evidence,missing", [
    ("Fee: Rs. 60", "Fee: Rs. 50", True),
    ("Fee: 2 lakh", "Fee: 1.85 lakh", True),
    ("Fee: ₹185000", "Fee: Rs. 1,85,000", False),
    ("Total: 3.7 lakh", "Tuition: 1.85 lakh", True),
])
def test_small_fees_and_derived_amounts_are_warned_without_blocking(answer, evidence, missing):
    assert unsupported_amounts(answer, evidence) is missing


def test_mixed_uncited_answer_still_gets_caution():
    gen = ag.AnswerGenerator.__new__(ag.AnswerGenerator)
    assert gen._grounding_notice("Capacity: 450 users. Hostel fees are not available.", CONTEXT, set(), True) == MISSING_CITATIONS_NOTICE


def test_uncited_answer_caution_is_excluded_from_history_and_durable_capture():
    from pipeline.memory.history_hygiene import safe_history
    from api.routes.chat_routes import _capture_success
    answer = "Capacity is 450 users." + MISSING_CITATIONS_NOTICE
    history = [{"role": "user", "content": "Capacity?"}, {"role": "assistant", "content": answer}]
    assert safe_history(history) == ([], [])
    store = Mock()
    _capture_success(store, {"role": "guest"}, NS(), NS(), {"answer": answer, "sources": []})
    store.merge.assert_not_called()


def test_cache_isolates_quality_candidate_and_rolls_at_ist_midnight(monkeypatch):
    from pipeline.memory import response_cache as rc
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "false")
    old = ResponseCache()._key("Next holiday?")
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    cache = ResponseCache()
    monkeypatch.setattr(rc, "now_ist", lambda: datetime(2026, 11, 14, 23, 59, tzinfo=india_time.IST))
    first = cache._key("Next holiday?")
    monkeypatch.setattr(rc, "now_ist", lambda: datetime(2026, 11, 15, 0, 0, tzinfo=india_time.IST))
    assert len({old, first, cache._key("Next holiday?")}) == 3


def test_fee_answer_prompt_instructs_fee_types_and_split_parts(monkeypatch):
    monkeypatch.setenv("AURA_RAG_QUALITY_GUARDS", "true")
    monkeypatch.setenv("AURA_TOKENIZE_ENABLED", "0")
    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return NS(choices=[NS(message=NS(content="The counselling fee is Rs. 1,80,000 [1]."))])

    client = NS(chat=NS(completions=NS(create=create)), base_url="https://provider.invalid")
    monkeypatch.setattr(ag.InferenceRouter, "call_with_rotation", lambda fn, **kw: fn(client))
    gen = ag.AnswerGenerator()
    monkeypatch.setattr(gen, "_budget_max_tokens", lambda *a, **kw: 256)
    context = (
        '<context><doc id="1" title="M.Sc. Data Science">'
        'At the time of counselling an amount of Rs. 1,80,000 '
        '(Rs. 1,50,000 towards Tuition Fee, Rs. 5,000 Value Added Courses, '
        'and Rs. 25,000 Caution Deposit).</doc></context>'
    )
    gen.generate("What is the counselling fee for M.Sc. (Data Science)?", context, None)
    prompt = captured["messages"][-1]["content"].lower()
    for fee_type in ("application", "counselling", "tuition", "deposit"):
        assert fee_type in prompt
    assert "each fee type" in prompt
    assert "splits a total" in prompt
    assert "focused on the requested fee" in prompt

