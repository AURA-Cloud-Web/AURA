"""Compare directory lookups against the original, exhaustive metadata predicate."""
import pytest

from pipeline.retrieval.bm25_retriever import BM25Retriever


def row(path, role="public", year=2025):
    return {"cluster": path.split("/")[0], "authorization": [role],
            "relative_path": "data/" + path, "year": year}


@pytest.fixture
def lexical():
    engine = BM25Retriever.__new__(BM25Retriever)
    engine._corpus_view = None
    engine.chunks = [
        row("events/talks/one.md"), row("events/talks_old/other.md"),
        row("events/talks/one.md"), row("events/talks/private.md", "faculty"),
        row("events/talks/series/news.md", year=2024), row("student_faculty/arts/info.md"),
    ]
    return engine


@pytest.mark.parametrize("condition", [
    {"relative_path": "data/events/talks/one.md"},
    {"relative_path": {"$eq": "data/events/talks/one.md"}},
    {"relative_path": {"$in": ["data/events/talks/private.md", "data/events/talks/one.md"]}},
    {"cluster": {"$in": ["student_faculty", "events", "events"]}},
    {"cluster": {"$ne": "events"}},
    {"cluster": {"$in": []}},
    {"$or": [{"cluster": "events"}, {"year": 2025}]},
    {"$not": {"cluster": "student_faculty"}},
])
def test_index_is_only_a_prefilter(lexical, condition):
    filters = {"$and": [{"authorization": {"$in": ["public"]}}, condition]}
    expected = [i for i, c in enumerate(lexical.chunks) if lexical._matches_filter(c, filters, _check_env=False)]
    assert lexical._candidates(filters).tolist() == expected


def test_nested_lookup_respects_boundaries_roles_year_and_reload(lexical):
    folders = ["data/Events/talks/series", "events/talks", "student&faculty/arts"]
    public = {"authorization": {"$in": ["public"]}}
    assert lexical._candidates(public, folders).tolist() == [0, 2, 4, 5]
    assert lexical._candidates({**public, "year": 2025}, folders).tolist() == [0, 2, 5]
    assert lexical._candidates({"authorization": {"$in": ["faculty"]}}, folders).tolist() == [3]
    assert not lexical._candidates(public, ["events/../events"]).size
    lexical.chunks = [row("events/talks/one.md", "faculty")]
    assert not lexical._candidates(public, folders).size


def test_file_filter_checks_only_target_rows(lexical, monkeypatch):
    calls = []
    matches = lexical._matches_filter

    def count(chunk, *args, **kwargs):
        calls.append(chunk)
        return matches(chunk, *args, **kwargs)

    monkeypatch.setattr(lexical, "_matches_filter", count)
    lexical._candidates({"relative_path": "data/events/talks/one.md"})
    assert calls == [lexical.chunks[0], lexical.chunks[2]]


def test_nested_search_recovers_source_below_parent_cutoff(tmp_path):
    import json
    rows = [
        {**row(f"events/conferences/{i}.md"), "chunk_id": str(i), "text": "robotics seminar"}
        for i in range(25)
    ]
    rows.extend([
        {**row("events/talks/hidden.md", "faculty"), "chunk_id": "private", "text": "robotics seminar"},
        {**row("events/talks/public.md"), "chunk_id": "target", "text": "robotics seminar"},
    ])
    rows.extend({**row(f"other/{i}.md"), "chunk_id": f"other{i}", "text": "cafeteria"}
                for i in range(40))
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps(rows))
    engine = BM25Retriever(path)
    filters = {"authorization": {"$in": ["public"]}, "cluster": "events"}
    general = engine.retrieve("robotics seminar", top_k=20, metadata_filter=filters)
    assert len(general) == 20 and not any(h["id"] == "target" for h in general)
    focused = engine.retrieve("robotics seminar", top_k=20, metadata_filter=filters, folders=["events/talks"])
    assert [hit["id"] for hit in focused] == ["target"]
