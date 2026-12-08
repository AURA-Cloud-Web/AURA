"""Unit tests for Graph-Lite 2-hop deterministic entity graph + RBAC enforcement."""
import json
from pathlib import Path
from types import SimpleNamespace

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
            "relative_path": "data/faculty/faculty_arpit_rana.md",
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


if __name__ == "__main__":
    test_two_hop_course_to_faculty_research()
    test_two_hop_club_to_course_without_planner_entities()
    test_rbac_allows_faculty_to_see_faculty_chunks()
    test_disk_roundtrip_and_hub_damping()
    test_academic_scope_prevents_cross_programme_hop()
    print("ALL 5 GRAPH-LITE TESTS PASSED!")
