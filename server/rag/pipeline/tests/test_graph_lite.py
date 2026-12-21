"""Unit tests for Graph-Lite 2-hop deterministic entity graph + RBAC enforcement."""
from types import SimpleNamespace
from pathlib import Path

from api.request_context import AcademicScope

try:
    from pipeline.retrieval.graph_lite import GraphLiteRetriever, build_entity_graph, make_node_id
except ImportError:
    from graph_lite import GraphLiteRetriever, build_entity_graph, make_node_id


def _sample_chunks():
    return [
        # Course policy chunk linking EL203 <-> Arpit Rana <-> B.Tech EVD
        {
            "chunk_id": "c_course_el203",
            "title": "EL203 Course Policy",
            "h1": "Embedded Hardware Design (EL203)",
            "h2": "Instructor",
            "course_code": "EL203",
            "faculty_name": "Dr. Arpit Rana",
            "program_name": "B.Tech. (EVD)",
            "text": "EL203 Embedded Hardware Design is taught by Dr. Arpit Rana.",
            "relative_path": "data/academics/course policies/el203.md",
            "authorization": ["public"],
        },
        # Separate faculty profile chunk with NO mention of EL203 — only reachable via 2-hop!
        {
            "chunk_id": "c_prof_research",
            "title": "Arpit Rana",
            "h1": "Faculty Profile",
            "h2": "Research Areas",
            "faculty_name": "Arpit Rana",
            "text": "Research interests include Constraint Programming, VLSI CAD, and AI Systems.",
            "relative_path": "data/faculty/regular/faculty_arpit_rana.md",
            "authorization": ["public"],
        },
        # Club page linking AI Club <-> Faculty Advisor
        {
            "chunk_id": "c_club_ai",
            "title": "AI Club DAU",
            "h1": "AI Club",
            "h2": "Faculty Advisor",
            "faculty_name": "Dr. Arpit Rana",
            "text": "AI Club hosts technical workshops and hackathons. Advisor: Dr. Arpit Rana.",
            "relative_path": "data/student_life/ai_club.md",
            "authorization": ["public"],
        },
        # Faculty-only restricted chunk linked to the same faculty — MUST NOT leak to guests!
        {
            "chunk_id": "c_prof_private",
            "title": "Faculty Appraisal",
            "h1": "Internal",
            "faculty_name": "Arpit Rana",
            "text": "Confidential faculty-only HR note.",
            "relative_path": "data/faculty/internal_hr.md",
            "authorization": ["faculty"],
        },
    ]


def test_two_hop_course_to_faculty_research():
    chunks = _sample_chunks()
    chunks_by_id = {c["chunk_id"]: c for c in chunks}
    graph = build_entity_graph(chunks)
    retriever = GraphLiteRetriever(graph, chunks_by_id)

    # Query mentions ONLY EL203 (not the professor's name) -> Hop 2 must surface c_prof_research!
    hits = retriever.retrieve(
        "Who teaches EL203 and what are their research areas?",
        entities={"course_code": "EL203"},
        allowed_roles=["public"],
    )
    ids = [h["id"] for h in hits]
    assert "c_course_el203" in ids, f"Missing hop-1 course chunk: {ids}"
    assert "c_prof_research" in ids, f"Missing hop-2 faculty research chunk: {ids}"
    assert "c_prof_private" not in ids, f"RBAC violation: faculty-only chunk leaked to public: {ids}"

    prof_hit = next(h for h in hits if h["id"] == "c_prof_research")
    assert prof_hit["graph_hop"] == 2
    assert prof_hit["graph_path"] == "course:EL203 -> faculty:arpit rana"


def test_two_hop_club_to_course_without_planner_entities():
    chunks = _sample_chunks()
    chunks_by_id = {c["chunk_id"]: c for c in chunks}
    graph = build_entity_graph(chunks)
    retriever = GraphLiteRetriever(graph, chunks_by_id)

    # Even with empty planner entities, alias scan detects "AI Club" -> bridges to Arpit Rana
    hits = retriever.retrieve(
        "Tell me about the AI Club advisor's research",
        entities={},
        allowed_roles=["public"],
    )
    ids = [h["id"] for h in hits]
    assert "c_club_ai" in ids
    assert "c_prof_research" in ids


def test_rbac_allows_faculty_to_see_faculty_chunks():
    chunks = _sample_chunks()
    chunks_by_id = {c["chunk_id"]: c for c in chunks}
    graph = build_entity_graph(chunks)
    retriever = GraphLiteRetriever(graph, chunks_by_id)

    hits = retriever.retrieve(
        "EL203 instructor details",
        entities={"course_code": "EL203"},
        allowed_roles=["public", "student", "faculty"],
    )
    ids = [h["id"] for h in hits]
    assert "c_prof_private" in ids


def test_disk_roundtrip_and_hub_damping():
    chunks = _sample_chunks()
    # Add 60 chunks sharing a broad hub programme so it exceeds max_bridge_degree
    for i in range(60):
        chunks.append({
            "chunk_id": f"c_hub_{i}",
            "title": f"Generic BTech Doc {i}",
            "program_name": "B.Tech. (ICT)",
            "text": f"General curriculum note {i}",
            "relative_path": f"data/academics/doc_{i}.md",
            "authorization": ["public"],
        })
    chunks_by_id = {c["chunk_id"]: c for c in chunks}
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "entity_graph.json"
        build_entity_graph(chunks, output_path=out)
        assert out.is_file()
        retriever = GraphLiteRetriever.from_bundle(Path(tmp), chunks_by_id)
        hits = retriever.retrieve("B.Tech. (ICT)", entities={"program_name": "B.Tech. (ICT)"}, allowed_roles=["public"])
        # Hub seed should only return bounded hop-1 chunks (no hop-2 explosion)
        assert all(h["graph_hop"] == 1 for h in hits)
        assert len(hits) <= 6




def test_academic_scope_prevents_cross_programme_hop():
    chunks = _sample_chunks() + [
        {
            "chunk_id": "c_mtech_only",
            "title": "MTech Curriculum",
            "h1": "MTech Electives",
            "faculty_name": "Arpit Rana",
            "applicability_scope": "curriculum",
            "programme_id": "mtech-ict",
            "text": "MTech-only seminar course.",
            "relative_path": "data/academics/mtech_ict.md",
            "authorization": ["public"],
        },
    ]
    chunks_by_id = {c["chunk_id"]: c for c in chunks}
    graph = build_entity_graph(chunks)
    retriever = GraphLiteRetriever(graph, chunks_by_id)
    btech_scope = SimpleNamespace(programme_id="btech-ict")

    hits = retriever.retrieve(
        "EL203 instructor courses",
        entities={"course_code": "EL203"},
        allowed_roles=["public", "student"],
        academic_scope=btech_scope,
    )
    ids = [h["id"] for h in hits]
    assert "c_mtech_only" not in ids, f"Cross-programme chunk leaked: {ids}"
    assert "c_prof_research" in ids


def test_document_is_eligible_blocks_admission_year_and_degree_mismatch():
    chunks = _sample_chunks() + [
        {
            "chunk_id": "c_old_cohort",
            "title": "Old ICT Cohort",
            "faculty_name": "Arpit Rana",
            "applicability_scope": "curriculum",
            "programme_id": "btech-ict",
            "degree_level": "UG",
            "admission_year_from": 2018,
            "admission_year_to": 2020,
            "text": "Legacy curriculum note.",
            "relative_path": "data/academics/legacy_ict.md",
            "authorization": ["public"],
        },
        {
            "chunk_id": "c_curr_cohort",
            "title": "2024 ICT Cohort",
            "faculty_name": "Arpit Rana",
            "applicability_scope": "curriculum",
            "programme_id": "btech-ict",
            "degree_level": "UG",
            "admission_year_from": 2024,
            "admission_year_to": 2026,
            "text": "Current curriculum note.",
            "relative_path": "data/academics/current_ict.md",
            "authorization": ["public"],
        },
    ]
    for c in chunks[:3]:
        c["applicability_scope"] = "global"
    chunks_by_id = {c["chunk_id"]: c for c in chunks}
    retriever = GraphLiteRetriever(build_entity_graph(chunks), chunks_by_id)
    scope = AcademicScope(
        erp_id="202501001",
        identity_version=1,
        programme_id="btech-ict",
        degree_level="UG",
        branch_id="ict",
        department_id=None,
        profile_version=1,
        admission_year=2025,
        academic_status="active",
        expected_graduation_year=2029,
        curriculum_version=None,
        regulation_version=None,
        enrollment_snapshot_id=None,
        current_semester=3,
        registered_course_codes=(),
        elective_course_codes=(),
        profile_stale=False,
        enrollment_stale=False,
    )
    hits = retriever.retrieve(
        "EL203 instructor curriculum",
        entities={"course_code": "EL203"},
        allowed_roles=["public", "student"],
        academic_scope=scope,
    )
    ids = [h["id"] for h in hits]
    assert "c_old_cohort" not in ids, f"Stale cohort chunk leaked: {ids}"
    assert "c_curr_cohort" in ids


def test_ignored_course_prefixes_not_detected_as_seeds():
    chunks = _sample_chunks() + [
        {
            "chunk_id": "c_iso",
            "title": "ISO 9001 Certification",
            "course_code": "ISO9001",
            "text": "ISO 9001 quality standard.",
            "relative_path": "data/admin/iso.md",
            "authorization": ["public"],
        },
    ]
    retriever = GraphLiteRetriever(build_entity_graph(chunks), {c["chunk_id"]: c for c in chunks})
    assert retriever.detect_seed_nodes("ISO 9001 and PIN 382007") == []


def test_dual_path_fuses_graph_lite_only_when_enabled(monkeypatch):
    from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline

    chunks = _sample_chunks()
    chunks_by_id = {c["chunk_id"]: c for c in chunks}
    graph_ret = GraphLiteRetriever(build_entity_graph(chunks), chunks_by_id)

    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = SimpleNamespace(
        bm25=None,
        index=None,
        retrieve=lambda **kwargs: [],
    )
    pipeline.graph_retriever = graph_ret

    plan = {"entities": {"course_code": "EL203"}, "top_k": 5}

    monkeypatch.setenv("AURA_GRAPH_LITE_ENABLED", "false")
    assert pipeline._retrieve_dual_path_impl(
        "Who teaches EL203 and what are their research areas?",
        plan,
        allowed_roles=["public"],
    ) == []

    monkeypatch.setenv("AURA_GRAPH_LITE_ENABLED", "true")
    results = pipeline._retrieve_dual_path_impl(
        "Who teaches EL203 and what are their research areas?",
        plan,
        allowed_roles=["public"],
    )
    ids = [r["id"] for r in results]
    assert "c_course_el203" in ids
    assert "c_prof_research" in ids
    assert "c_prof_private" not in ids
    assert all("rrf_score" in r and "cosine_score" in r for r in results)


def test_planned_retrieval_fuses_graph_lite_when_enabled(monkeypatch, tmp_path):
    import json
    import hashlib
    from pipeline.retrieval import planned_retrieval
    from pipeline.retrieval.bm25_retriever import BM25Retriever
    from pipeline.retrieval.retrieval_pipeline import RetrievalPipeline

    chunks = [
        {**c, "applicability_scope": "global", "chunk_index": 0, "total_chunks": 1, "document_id": c["chunk_id"]}
        for c in _sample_chunks()
    ]
    chunks[1]["relative_path"] = "data/faculty/regular/faculty_arpit_rana.md"
    (tmp_path / "metadata.json").write_text(json.dumps(chunks), encoding="utf-8")
    (tmp_path / "entity_index.json").write_text("{}", encoding="utf-8")
    sha = {
        name: hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
        for name in ("metadata.json", "entity_index.json")
    }
    (tmp_path / "manifest.json").write_text(json.dumps({"sha256": sha}), encoding="utf-8")
    monkeypatch.setenv("AURA_RETRIEVAL_ARTIFACT_DIR", str(tmp_path))
    monkeypatch.setenv("RERANKER_MODE", "off")
    monkeypatch.setenv("AURA_GRAPH_LITE_ENABLED", "true")

    bm25 = BM25Retriever(str(tmp_path / "metadata.json"))
    chunks_by_id = {c["chunk_id"]: c for c in chunks}
    pipeline = RetrievalPipeline.__new__(RetrievalPipeline)
    pipeline.retriever = SimpleNamespace(bm25=bm25, index=None)
    pipeline.entity_retriever = SimpleNamespace(_chunk_map=chunks_by_id, retrieve_by_entities=lambda *a, **kw: [])
    pipeline.graph_retriever = GraphLiteRetriever(build_entity_graph(chunks), chunks_by_id)
    pipeline.chunk_by_coordinate = {}
    pipeline.builder = SimpleNamespace(
        build=lambda *a, **kw: {"context": "", "citations": [], "citation_objects": []}
    )
    pipeline._multi_executor = lambda: SimpleNamespace(
        submit=lambda fn, *a, **kw: SimpleNamespace(result=lambda: fn(*a, **kw)),
        map=lambda fn, it: [fn(x) for x in it],
    )
    plan = {
        "sub_queries": [{
            "query": "Who teaches EL203 and what are their research areas?",
            "folders": ["faculty"],
            "entities": {"course_code": "EL203"},
        }],
    }
    result = planned_retrieval.retrieve_planned(pipeline, plan, user_role="public")
    stage_graph_ids = [c["id"] for c in result["retrieval_stages"]["queries"][0]["graph"]]
    assert "c_prof_research" in stage_graph_ids
    assert "c_prof_private" not in stage_graph_ids


if __name__ == "__main__":
    test_two_hop_course_to_faculty_research()
    test_two_hop_club_to_course_without_planner_entities()
    test_rbac_allows_faculty_to_see_faculty_chunks()
    test_disk_roundtrip_and_hub_damping()
    test_academic_scope_prevents_cross_programme_hop()
    print("ALL 5 GRAPH-LITE TESTS PASSED!")
