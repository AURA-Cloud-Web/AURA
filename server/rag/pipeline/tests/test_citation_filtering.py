# Tests for citation-filtered sources.
#
# The bug this guards: every retrieved chunk was returned as a source pill
# regardless of whether the answer cited it. An ungrounded answer ("the
# retrieved documents do not provide information about him") still rendered a
# source card, so a hallucination arrived dressed as a grounded fact.
#
# Two halves:
#   ContextBuilder      — builds the doc_id → source-index map.
#   filter_sources_*    — narrows sources to the ids the answer actually cited.

import sys
from pathlib import Path

RAG_DIR = Path(__file__).resolve().parent.parent.parent  # server/rag
for p in (str(RAG_DIR),):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest
from pipeline.retrieval.context_builder import ContextBuilder
from pipeline.generation.answer_generator import (
    extract_cited_ids,
    filter_sources_by_citations,
)


def _chunk(title, url=None, path=None, text="body text"):
    return {
        "metadata": {
            "title": title,
            "url": url,
            "relative_path": path,
            "text": text,
        }
    }


# ---------------------------------------------------------------------------
# ContextBuilder.citation_map
# ---------------------------------------------------------------------------

def test_citation_map_is_identity_when_no_duplicates():
    built = ContextBuilder().build([
        _chunk("A", url="https://dau.ac.in/a"),
        _chunk("B", url="https://dau.ac.in/b"),
        _chunk("C", url="https://dau.ac.in/c"),
    ])
    assert len(built["sources"]) == 3
    assert built["citation_map"] == {1: 0, 2: 1, 3: 2}


def test_citation_map_collapses_duplicate_sources():
    # Two chunks from the same document dedup to one source entry, but each
    # still gets its own <doc id>. This is exactly the case where mapping a
    # cited id to sources[id - 1] would return the wrong document.
    built = ContextBuilder().build([
        _chunk("A", url="https://dau.ac.in/a", text="first chunk"),
        _chunk("A", url="https://dau.ac.in/a", text="second chunk"),
        _chunk("B", url="https://dau.ac.in/b"),
    ])
    assert len(built["sources"]) == 2
    assert built["citation_map"] == {1: 0, 2: 0, 3: 1}

    # Citing doc 3 must yield source B, not the out-of-range positional guess.
    kept = filter_sources_by_citations(
        built["sources"], built["citation_map"], "Answer.\n\n[Sources: 3]"
    )
    assert [s["title"] for s in kept] == ["B"]


def test_citation_map_falls_back_to_path_then_title():
    # Internal markdown has no public URL; it must still be citeable.
    built = ContextBuilder().build([
        _chunk("A", path="data/policies/a.md"),
        _chunk("B"),
    ])
    assert len(built["sources"]) == 2
    assert built["citation_map"] == {1: 0, 2: 1}


def test_citation_map_preserves_distinct_line_locations_on_same_page():
    first = _chunk("A", url="https://dau.ac.in/a")
    second = _chunk("A", url="https://dau.ac.in/a")
    first["metadata"].update(start_line=1, end_line=10)
    second["metadata"].update(start_line=11, end_line=20)
    built = ContextBuilder().build([first, second])
    assert len(built["sources"]) == 2
    assert built["citation_map"] == {1: 0, 2: 1}


def test_citation_map_keeps_distinct_files_with_one_url_and_span():
    url = "https://dau.ac.in/programmes"
    first = _chunk("Undergraduate", url=url, path="data/academics/undergraduate.md")
    second = _chunk("Doctoral", url=url, path="data/academics/doctoral.md")
    for chunk in (first, second):
        chunk["metadata"].update(start_line=11, end_line=14)

    built = ContextBuilder().build([first, second])
    kept = filter_sources_by_citations(built["sources"], built["citation_map"], "Answer.\n\n[Sources: 2]")

    assert [item["path"] for item in kept] == ["data/academics/doctoral.md"]


def test_public_single_line_legacy_span_includes_unique_prose(tmp_path, monkeypatch):
    from pipeline.retrieval import table_citations

    monkeypatch.setattr(table_citations, "_DATA_ROOT", tmp_path)
    paragraph = "**Specialization Electives III/IV:** Next Generation Communication Systems."
    (tmp_path / "curriculum.md").write_text(
        f"# Curriculum\nSpecialization Electives III/IV\n\n{paragraph}\n", encoding="utf-8"
    )
    chunk = _chunk("Curriculum", path="data/curriculum.md", text=paragraph)
    chunk["metadata"].update(start_line=2, end_line=2, authorization=["public"])

    source, = ContextBuilder().build([chunk])["sources"]

    assert (source["start_line"], source["end_line"]) == (2, 4)


def test_legacy_source_placeholder_is_removed_from_answer_context():
    chunk = _chunk("Course file", text="Source: [Download PDF]({ORIGINAL_URL})")
    context = ContextBuilder().build([chunk])["context"]
    assert "{ORIGINAL_URL}" not in context
    assert "PDF URL unavailable" in context


@pytest.mark.parametrize("chunk_id,start,end,expected", [
    ("aed4f68e-2490-50ae-a5aa-249319d82b42", 101, 103, 104),
    ("2cb04585-75fe-5b68-a941-e3c838cdf3cd", 43, 60, 61),
    ("2cb04585-75fe-5b68-a941-e3c838cdf3cd", 43, 65, 65),
    ("another-chunk", 43, 60, 60),
])
def test_existing_policy_citation_ranges(chunk_id, start, end, expected):
    chunk = _chunk("Policy", path="data/policies/policy.md")
    chunk["metadata"].update(chunk_id=chunk_id, start_line=start, end_line=end)
    source, = ContextBuilder().build([chunk])["sources"]
    assert (source["start_line"], source["end_line"]) == (start, expected)


# ---------------------------------------------------------------------------
# extract_cited_ids
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "answer,expected",
    [
        ("Fees are 2 lakh.\n\n[Sources: 1]", {1}),
        ("Text.\n\n[Sources: 1, 3, 7]", {1, 3, 7}),
        ("Text.\n\n[Sources:2,4]", {2, 4}),
        ("No citations at all.", set()),
        ("", set()),
    ],
)
def test_extract_cited_ids(answer, expected):
    assert extract_cited_ids(answer) == expected


# ---------------------------------------------------------------------------
# filter_sources_by_citations
# ---------------------------------------------------------------------------

SOURCES = [{"title": "A"}, {"title": "B"}, {"title": "C"}]
CMAP = {1: 0, 2: 1, 3: 2}


def test_uncited_answer_returns_no_sources():
    # The reported bug: an answer that explicitly says the documents contain
    # nothing must not carry a source pill.
    answer = (
        "Donald Trump is a former U.S. president. The retrieved documents do "
        "not provide information about him."
    )
    assert filter_sources_by_citations(SOURCES, CMAP, answer) == []


def test_only_cited_sources_are_kept():
    kept = filter_sources_by_citations(SOURCES, CMAP, "Text.\n\n[Sources: 1, 3]")
    assert [s["title"] for s in kept] == ["A", "C"]


def test_source_order_is_preserved():
    # Retrieval rank order must survive filtering — the top-ranked source
    # stays first regardless of the order ids appear in the marker.
    kept = filter_sources_by_citations(SOURCES, CMAP, "Text.\n\n[Sources: 3, 1]")
    assert [s["title"] for s in kept] == ["A", "C"]


def test_out_of_range_citation_is_ignored():
    # A model that invents [9] must not crash the turn or leak a wrong pill.
    kept = filter_sources_by_citations(SOURCES, CMAP, "Text.\n\n[Sources: 1, 9]")
    assert [s["title"] for s in kept] == ["A"]


def test_empty_sources_short_circuits():
    assert filter_sources_by_citations([], {}, "Text.\n\n[Sources: 1]") == []


def test_missing_citation_map_falls_back_to_position():
    # ERP-only turns and older callers pass no map; positional resolution is
    # correct there because no dedup has occurred.
    kept = filter_sources_by_citations(SOURCES, {}, "Text.\n\n[Sources: 2]")
    assert [s["title"] for s in kept] == ["B"]
