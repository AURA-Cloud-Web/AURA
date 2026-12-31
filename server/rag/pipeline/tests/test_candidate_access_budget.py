from types import SimpleNamespace

from pipeline.retrieval.entity_retriever import EntityRetriever
from pipeline.retrieval import planned_retrieval as planned


def test_filtered_entries_do_not_consume_entity_or_global_budget():
    engine = object.__new__(EntityRetriever)
    hidden = [str(i) for i in range(20)]
    engine._entity_index = {"faculty_name": {"A": [*hidden, "wrong", "a", "b"], "B": ["c"]}}
    engine._entity_index_lower = {}
    engine._chunk_map = {cid: {"authorization": ["staff"]} for cid in hidden}
    engine._chunk_map.update({cid: {"authorization": ["public"], "name": cid}
                              for cid in ("wrong", "a", "b", "c")})
    scope = SimpleNamespace(document_is_eligible=lambda row: row["name"] != "wrong")
    rows = engine.retrieve_by_entities({"faculty_name": ["A", "B"]}, max_chunks_per_field=2,
                                       max_chunks_total=2, allowed_roles=["public"], academic_scope=scope)
    assert [hit["id"] for hit in rows] == ["a", "c"]


def test_stale_index_keeps_known_hits_and_reports_drift(monkeypatch):
    signals = []
    monkeypatch.setattr(planned, "record_degraded", signals.append)
    rows = planned._hydrate_dense({"matches": [{"id": "old"}, {"id": "current"}]}, {"current": {}})
    assert [hit["id"] for hit in rows] == ["current"]
    assert signals == ["retrieval.index_mismatch"]
