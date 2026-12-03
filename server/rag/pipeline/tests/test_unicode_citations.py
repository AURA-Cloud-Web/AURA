"""Reproduce the hosted model's numeric Unicode citations without provider calls."""

import pytest

from pipeline.generation.answer_generator import (
    AnswerGenerator, _StreamSanitizer, _extract_inline_cited_ids,
    extract_cited_ids, filter_sources_by_citations, strip_sources_marker,
)


@pytest.mark.parametrize("text", [
    "A fact【1】【2】.",
    "A fact【1, 2】.",
    "A fact[1]【2】.",
    "A fact【1†1812】【2†The 1.5x Switch Option (Category II Only)】.",
    "A fact【1†L31-L33】【2†core】.",
])
def test_buffered_unicode_citations_keep_only_cited_source_links(monkeypatch, text):
    monkeypatch.setenv("AURA_UNICODE_CITATIONS", "true")
    generator = AnswerGenerator.__new__(AnswerGenerator)
    answer = generator._clean_citations(text)
    sources = [{"url": f"https://example.org/{i}"} for i in range(3)]
    assert strip_sources_marker(answer) == "A fact."
    assert extract_cited_ids(answer) == _extract_inline_cited_ids(text) == {1, 2}
    assert filter_sources_by_citations(sources, {1: 0, 2: 1, 3: 2}, answer) == sources[:2]


@pytest.mark.parametrize("text", [
    "A fact【1, 2】.",
    "A fact【1†L31-L33】【2†The 1.5x Switch Option】.",
])
def test_streaming_unicode_citations_survive_every_chunk_boundary(monkeypatch, text):
    monkeypatch.setenv("AURA_UNICODE_CITATIONS", "true")
    for split in range(len(text) + 1):
        sanitizer = _StreamSanitizer()
        visible = sanitizer.feed(text[:split]) + sanitizer.feed(text[split:]) + sanitizer.flush()
        assert visible == "A fact.", split
        assert extract_cited_ids(visible + sanitizer.sources_tail()) == {1, 2}, split


def test_decorated_citation_suffix_cannot_select_a_source(monkeypatch):
    monkeypatch.setenv("AURA_UNICODE_CITATIONS", "true")
    generator = AnswerGenerator.__new__(AnswerGenerator)
    text = "A fact【9†L1-L2】."
    assert generator._clean_citations(text, allowed_ids={1, 2}) == "A fact."
    assert _extract_inline_cited_ids(text) == {9}
    assert filter_sources_by_citations([{"url": "https://example.org/1"}], {1: 0}, text) == []
    sanitizer = _StreamSanitizer(allowed_ids={1, 2})
    visible = "".join(sanitizer.feed(char) for char in text) + sanitizer.flush()
    assert visible == "A fact."
    assert not sanitizer.sources_tail()


def test_unicode_prose_is_preserved_and_reasoning_cannot_add_citations(monkeypatch):
    monkeypatch.setenv("AURA_UNICODE_CITATIONS", "true")
    sanitizer = _StreamSanitizer()
    text = "<think>Hidden【9】</think>Visible【note】 and 【3】."
    visible = "".join(sanitizer.feed(char) for char in text) + sanitizer.flush()
    assert visible == "Visible【note】 and."
    assert sanitizer.cited == {3}


def test_unicode_citations_remain_opt_in(monkeypatch):
    monkeypatch.delenv("AURA_UNICODE_CITATIONS", raising=False)
    generator = AnswerGenerator.__new__(AnswerGenerator)
    assert generator._clean_citations("Fact【1】.") == "Fact【1】."
    sanitizer = _StreamSanitizer()
    assert sanitizer.feed("Fact【1】.") + sanitizer.flush() == "Fact【1】."
    assert not sanitizer.cited
